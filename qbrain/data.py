"""数据层：加密货币（Binance 现货 K 线 / 资金费率，Bybit 兜底）+ 黄金（Yahoo GC=F，PAXG 兜底）。

设计要点
- 所有请求走标准库 requests，自动尊重 HTTP(S)_PROXY 环境变量（本机代理 / GitHub Actions 直连都可用）。
- 每次抓取后落地 CSV 缓存（data/cache/），默认 6 小时内不重复请求。
- 主源失败时自动切换备用源；全部失败时退回已有旧缓存（若有）。
- 不依赖任何 API Key。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from .config import CACHE_DIR, ensure_dirs, load_config

BINANCE_SPOT = "https://api.binance.com/api/v3/klines"
BINANCE_VISION = "https://data-api.binance.vision/api/v3/klines"   # 官方只读行情镜像（美国 IP 也可访问）
BINANCE_FAPI = "https://fapi.binance.com/fapi/v1/fundingRate"
BYBIT_SPOT = "https://api.bybit.com/v5/market/kline"
HEADERS = {"User-Agent": "quant-brain/0.1 (research; contact: local)"}

KLINE_COLS = ["open_time", "open", "high", "low", "close", "volume", "close_time",
              "quote_volume", "trades", "taker_buy_base", "taker_buy_quote", "ignore"]
OHLCV = ["open", "high", "low", "close", "volume", "quote_volume"]


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    return s


def _ms(date_str: str) -> int:
    dt = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _cache_file(name: str) -> Path:
    ensure_dirs()
    return CACHE_DIR / name


def _fresh(path: Path, ttl_hours: float) -> bool:
    if not path.exists() or path.stat().st_size < 50:
        return False
    age_h = (time.time() - path.stat().st_mtime) / 3600
    return age_h <= ttl_hours


# --------------------------------------------------------------------------- #
# 加密货币 K 线
# --------------------------------------------------------------------------- #
def _fetch_binance_klines(session: requests.Session, symbol: str, interval: str, start_ms: int,
                          base: str = BINANCE_SPOT) -> pd.DataFrame:
    rows: list = []
    start = start_ms
    while True:
        r = session.get(base, params={"symbol": symbol, "interval": interval,
                                      "startTime": start, "limit": 1000}, timeout=30)
        r.raise_for_status()
        page = r.json()
        if not isinstance(page, list) or not page:
            break
        rows.extend(page)
        if len(page) < 1000:
            break
        start = page[-1][0] + 1
        time.sleep(0.12)
    if not rows:
        raise RuntimeError(f"binance 返回空数据: {symbol} {interval}")
    df = pd.DataFrame(rows, columns=KLINE_COLS)
    df["open_time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True).dt.tz_localize(None)
    for c in OHLCV:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.set_index("open_time")[OHLCV].sort_index()
    return df[~df.index.duplicated(keep="last")].dropna(subset=["close"])


def _fetch_bybit_klines(session: requests.Session, symbol: str, interval: str, start_ms: int) -> pd.DataFrame:
    """Bybit 现货 K 线兜底（interval: 1d -> D, 4h -> 240）。按 1000 根分段翻页。"""
    bybit_interval = {"1d": "D", "4h": "240", "1h": "60"}[interval]
    step_ms = {"1d": 86_400_000, "4h": 14_400_000, "1h": 3_600_000}[interval]
    rows: list = []
    end = int(time.time() * 1000)
    cursor = start_ms
    while cursor < end:
        r = session.get(BYBIT_SPOT, params={"category": "spot", "symbol": symbol, "interval": bybit_interval,
                                             "start": cursor, "end": min(cursor + step_ms * 999, end), "limit": 1000},
                        timeout=30)
        r.raise_for_status()
        page = r.json().get("result", {}).get("list") or []
        if not page:
            cursor += step_ms * 999 + 1
            continue
        page = sorted(page, key=lambda x: int(x[0]))
        for x in page:
            rows.append([int(x[0]), x[1], x[2], x[3], x[4], x[5], x[6]])
        cursor = int(page[-1][0]) + step_ms
        time.sleep(0.15)
    if not rows:
        raise RuntimeError(f"bybit 返回空数据: {symbol} {interval}")
    df = pd.DataFrame(rows, columns=["open_time", "open", "high", "low", "close", "volume", "quote_volume"])
    df["open_time"] = pd.to_datetime(df["open_time"], unit="ms", utc=True).dt.tz_localize(None)
    for c in OHLCV:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.set_index("open_time")[OHLCV].sort_index()
    return df[~df.index.duplicated(keep="last")].dropna(subset=["close"])


def load_crypto(symbol: str, interval: str, start: str, cfg: dict, refresh: bool = False) -> tuple[pd.DataFrame, str]:
    """返回 (OHLCV DataFrame, 数据源名)。优先 Binance，失败用 Bybit，再失败读旧缓存。"""
    ttl = cfg["cache_ttl_hours"]
    path = _cache_file(f"binance_{symbol}_{interval}.csv")
    if not refresh and _fresh(path, ttl):
        return pd.read_csv(path, index_col=0, parse_dates=True), "cache:binance"
    s = _session()
    start_ms = _ms(start)
    errors = []
    for name, fn in (
        ("binance", lambda s, sym, iv, st: _fetch_binance_klines(s, sym, iv, st, BINANCE_SPOT)),
        ("binance-vision", lambda s, sym, iv, st: _fetch_binance_klines(s, sym, iv, st, BINANCE_VISION)),
        ("bybit", _fetch_bybit_klines),
    ):
        try:
            df = fn(s, symbol, interval, start_ms)
            df.to_csv(path)
            return df, name
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc!r}")
    if path.exists():
        print(f"[data] {symbol} {interval} 主备源均失败，使用旧缓存 | {' | '.join(errors)}")
        return pd.read_csv(path, index_col=0, parse_dates=True), "stale-cache"
    raise RuntimeError(f"{symbol} {interval} 数据获取失败: {' | '.join(errors)}")


# --------------------------------------------------------------------------- #
# 资金费率（币安永续）
# --------------------------------------------------------------------------- #
def _fetch_binance_funding(session: requests.Session, symbol: str, start_ms: int) -> list:
    rows: list = []
    cursor = start_ms
    while True:
        r = session.get(BINANCE_FAPI, params={"symbol": symbol, "startTime": cursor, "limit": 1000}, timeout=30)
        r.raise_for_status()
        page = r.json()
        if not isinstance(page, list) or not page:
            break
        rows.extend(page)
        if len(page) < 1000:
            break
        cursor = page[-1]["fundingTime"] + 1
        time.sleep(0.12)
    return [(int(x["fundingTime"]), float(x["fundingRate"])) for x in rows]


def _fetch_bybit_funding(session: requests.Session, symbol: str, start_ms: int) -> list:
    """Bybit 永续资金费率兜底（币安 fapi 在部分地区 / 美国 IP 不可用时）。"""
    out: list = []
    cursor = start_ms
    while True:
        r = session.get("https://api.bybit.com/v5/market/funding/history",
                        params={"category": "linear", "symbol": symbol, "startTime": cursor, "limit": 200}, timeout=30)
        r.raise_for_status()
        lst = (r.json().get("result") or {}).get("list") or []
        if not lst:
            break
        lst = sorted(lst, key=lambda x: int(x["fundingRateTimestamp"]))
        out.extend((int(x["fundingRateTimestamp"]), float(x["fundingRate"])) for x in lst)
        last = int(lst[-1]["fundingRateTimestamp"])
        if len(lst) < 200 or last <= cursor:
            break
        cursor = last + 1
        time.sleep(0.15)
    return out


def load_funding(symbol: str, start: str, cfg: dict, refresh: bool = False) -> pd.DataFrame | None:
    """返回按日汇总的资金费率（DataFrame: funding_rate），无永续合约或失败时返回 None。"""
    ttl = cfg["cache_ttl_hours"]
    path = _cache_file(f"funding_{symbol}.csv")
    if not refresh and _fresh(path, ttl):
        df = pd.read_csv(path, index_col=0, parse_dates=True)
        return df if len(df) else None
    s = _session()
    start_ms = _ms(start)
    rows: list = []
    errors = []
    for name, fn in (("binance-fapi", _fetch_binance_funding), ("bybit", _fetch_bybit_funding)):
        try:
            rows = fn(s, symbol, start_ms)
            if rows:
                break
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc!r}")
    if not rows:
        print(f"[data] funding {symbol} 获取失败，跳过: {' | '.join(errors)}")
        if path.exists():
            return pd.read_csv(path, index_col=0, parse_dates=True)
        return None
    df = pd.DataFrame(rows, columns=["ts_ms", "funding_rate"])
    df["ts"] = pd.to_datetime(df["ts_ms"], unit="ms", utc=True).dt.tz_localize(None)
    daily = df.set_index("ts")["funding_rate"].resample("1D").sum().dropna().to_frame()
    daily = daily[~daily.index.duplicated(keep="last")]
    daily.to_csv(path)
    return daily


# --------------------------------------------------------------------------- #
# 黄金（Yahoo GC=F；PAXG/USDT 兜底）
# --------------------------------------------------------------------------- #
def _load_gold_yahoo(symbol: str, interval: str) -> pd.DataFrame:
    import warnings

    import yfinance as yf

    warnings.filterwarnings("ignore")
    t = yf.Ticker(symbol)
    if interval == "1d":
        hist = t.history(period="8y", interval="1d", auto_adjust=False)
        if hist is None or hist.empty:
            raise RuntimeError("yfinance 日线为空")
        idx = pd.to_datetime(hist.index.date)
        df = pd.DataFrame({
            "open": hist["Open"].to_numpy(float), "high": hist["High"].to_numpy(float),
            "low": hist["Low"].to_numpy(float), "close": hist["Close"].to_numpy(float),
            "volume": hist["Volume"].to_numpy(float),
        }, index=idx)
        df.index.name = "date"
        return df[~df.index.duplicated(keep="last")].dropna(subset=["close"])
    # 4h：由 1h 重采样
    hist = t.history(period="730d", interval="1h", auto_adjust=False)
    if hist is None or hist.empty:
        raise RuntimeError("yfinance 小时线为空")
    h = hist[["Open", "High", "Low", "Close", "Volume"]].copy()
    h.columns = ["open", "high", "low", "close", "volume"]
    h.index = h.index.tz_convert("UTC").tz_localize(None)
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    df = h.resample("4h", label="left", closed="left").agg(agg).dropna(subset=["close"])
    df.index.name = "datetime"
    return df


def load_gold(interval: str, cfg: dict, refresh: bool = False) -> tuple[pd.DataFrame, str]:
    """黄金行情。日线：GC=F；4h：GC=F 1h 重采样。失败时退回 PAXG/USDT（币安现货黄金代币）。"""
    ttl = cfg["cache_ttl_hours"]
    symbol = cfg["gold_symbol"]
    path = _cache_file(f"yahoo_{symbol.replace('=', '')}_{interval}.csv")
    if not refresh and _fresh(path, ttl):
        return pd.read_csv(path, index_col=0, parse_dates=True), f"cache:{symbol}"
    try:
        df = _load_gold_yahoo(symbol, interval)
        df.to_csv(path)
        return df, f"yahoo:{symbol}"
    except Exception as exc:  # noqa: BLE001
        print(f"[data] 黄金 {symbol} {interval} Yahoo 获取失败: {exc!r}")
        if path.exists():
            return pd.read_csv(path, index_col=0, parse_dates=True), f"stale-cache:{symbol}"
        proxy_sym = cfg["gold_spot_proxy_symbol"]
        proxy_iv = "1d" if interval == "1d" else "4h"
        df, src = load_crypto(proxy_sym, proxy_iv, cfg["crypto_daily_start"], cfg, refresh=refresh)
        return df[["open", "high", "low", "close", "volume"]], f"fallback:{src}:{proxy_sym}"


# --------------------------------------------------------------------------- #
# 打包
# --------------------------------------------------------------------------- #
@dataclass
class DataBundle:
    cfg: dict
    crypto_daily: dict = field(default_factory=dict)   # symbol -> OHLCV df
    crypto_4h: dict = field(default_factory=dict)
    funding_daily: dict = field(default_factory=dict)  # symbol -> daily funding df
    gold_daily: pd.DataFrame | None = None
    gold_4h: pd.DataFrame | None = None
    sources: dict = field(default_factory=dict)        # 描述数据来源与行数，供报告/记忆库使用

    @property
    def crypto_symbols(self) -> list[str]:
        return list(self.crypto_daily.keys())


def load_bundle(cfg: dict | None = None, refresh: bool = False, with_4h: bool = True) -> DataBundle:
    cfg = cfg or load_config()
    ensure_dirs()
    bundle = DataBundle(cfg=cfg)
    for sym in cfg["crypto_symbols"]:
        try:
            df, src = load_crypto(sym, "1d", cfg["crypto_daily_start"], cfg, refresh)
            bundle.crypto_daily[sym] = df
            bundle.sources[sym] = {"interval": "1d", "source": src, "rows": len(df),
                                   "start": str(df.index.min().date()), "end": str(df.index.max().date())}
        except Exception as exc:  # noqa: BLE001
            print(f"[data] 跳过 {sym} 日线: {exc!r}")
    for sym in list(bundle.crypto_daily):
        fnd = load_funding(sym, cfg["funding_start"], cfg, refresh)
        if fnd is not None and len(fnd):
            bundle.funding_daily[sym] = fnd
    if with_4h:
        for sym in bundle.crypto_symbols:
            try:
                df, src = load_crypto(sym, "4h", cfg["crypto_4h_start"], cfg, refresh)
                bundle.crypto_4h[sym] = df
                bundle.sources[f"{sym}@4h"] = {"interval": "4h", "source": src, "rows": len(df),
                                               "start": str(df.index.min()), "end": str(df.index.max())}
            except Exception as exc:  # noqa: BLE001
                print(f"[data] 跳过 {sym} 4h: {exc!r}")
    try:
        bundle.gold_daily, src = load_gold("1d", cfg, refresh)
        bundle.sources["GOLD@1d"] = {"interval": "1d", "source": src, "rows": len(bundle.gold_daily),
                                     "start": str(bundle.gold_daily.index.min().date()),
                                     "end": str(bundle.gold_daily.index.max().date())}
    except Exception as exc:  # noqa: BLE001
        print(f"[data] 黄金日线获取失败: {exc!r}")
    if with_4h:
        try:
            bundle.gold_4h, src = load_gold("4h", cfg, refresh)
            bundle.sources["GOLD@4h"] = {"interval": "4h", "source": src, "rows": len(bundle.gold_4h),
                                         "start": str(bundle.gold_4h.index.min()), "end": str(bundle.gold_4h.index.max())}
        except Exception as exc:  # noqa: BLE001
            print(f"[data] 黄金 4h 获取失败: {exc!r}")
    return bundle


def build_panels(bundle: DataBundle, interval: str = "1d") -> dict:
    """把 dict[symbol -> OHLCV] 拼成宽表面板：{字段: DataFrame(index=时间, columns=symbol)}。"""
    data = bundle.crypto_daily if interval == "1d" else bundle.crypto_4h
    out: dict[str, pd.DataFrame] = {}
    for col in OHLCV:
        out[col] = pd.DataFrame({sym: df[col] for sym, df in data.items()}).sort_index()
    close = out["close"]
    # 前瞻收益（下一期）
    out["fwd_ret"] = close.shift(-1) / close - 1
    out["ret"] = close.pct_change(fill_method=None)
    # 资金费率面板（日线才有；4h 用 8h 费率按 4h 求和）
    if bundle.funding_daily:
        fnd = pd.DataFrame({sym: df["funding_rate"] for sym, df in bundle.funding_daily.items()}).sort_index()
        if interval != "1d":
            fnd = fnd.resample("4h").sum(min_count=1)
        out["funding"] = fnd.reindex(close.index)
    return out