"""因子库：量价 + 流动性 + 加密特有（资金费率）。

约定：compute_factors 输出原始值；FACTOR_DIRECTION 表示方向（+1 数值越大越看多，-1 反向）。
所有因子只用 t 期及之前的数据，不含未来函数。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# name -> (中文名, 分类, 方向, 说明)
FACTOR_META: dict[str, dict] = {
    "mom_5":          dict(label="5期动量",        group="动量",   direction=+1, desc="close/close.shift(5)-1"),
    "mom_20":         dict(label="20期动量",       group="动量",   direction=+1, desc="close/close.shift(20)-1"),
    "mom_60":         dict(label="60期动量",       group="动量",   direction=+1, desc="close/close.shift(60)-1"),
    "mom_sharpe_20":  dict(label="风险调整动量20", group="动量",   direction=+1, desc="mom_20 / 20期年化波动"),
    "breakout_20":    dict(label="20期突破",       group="趋势",   direction=+1, desc="close/过去20期最高价(不含当期)-1"),
    "ma_gap_20":      dict(label="均线乖离20",     group="趋势",   direction=+1, desc="close/MA20-1"),
    "reversal_1":     dict(label="1期反转",        group="反转",   direction=+1, desc="-1期收益"),
    "rsi_14":         dict(label="RSI(14)",        group="反转",   direction=-1, desc="Wilder RSI，越高越超买"),
    "vol_20":         dict(label="20期波动率",     group="波动",   direction=-1, desc="收益率滚动标准差(年化)"),
    "vol_ratio_20_60": dict(label="波动比20/60",   group="波动",   direction=-1, desc="20期波动/60期波动"),
    "hl_range_20":    dict(label="20期振幅",       group="波动",   direction=-1, desc="(high-low)/close 的20期均值"),
    "liq_trend":      dict(label="流动性趋势",     group="流动性", direction=+1, desc="log(成交额) MA5-MA20"),
    "funding_7d":     dict(label="7日资金费率",    group="情绪",   direction=-1, desc="永续合约资金费率7期均值（拥挤度反向）"),
}

FACTOR_ORDER = list(FACTOR_META.keys())


def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    loss = (-delta.clip(upper=0.0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    rs = gain / loss.replace(0.0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(loss > 0, 100.0).where(gain.notna())


def compute_factors(df: pd.DataFrame, funding: pd.Series | None = None, ppy: float = 365.0) -> pd.DataFrame:
    """对单个标的的 OHLCV 数据计算因子面板（index 与 df 对齐）。"""
    close = df["close"].astype("float64")
    high = df["high"].astype("float64")
    low = df["low"].astype("float64")
    if "quote_volume" in df.columns:
        qv = df["quote_volume"].astype("float64")
    else:
        qv = (df["volume"].astype("float64") * close).replace(0.0, np.nan)
    ret = close.pct_change(fill_method=None)

    vol_20 = ret.rolling(20).std() * np.sqrt(ppy)
    vol_60 = ret.rolling(60).std() * np.sqrt(ppy)
    mom_20 = close.pct_change(20, fill_method=None)
    f = pd.DataFrame(index=df.index)
    f["mom_5"] = close.pct_change(5, fill_method=None)
    f["mom_20"] = mom_20
    f["mom_60"] = close.pct_change(60, fill_method=None)
    f["mom_sharpe_20"] = mom_20 / vol_20.replace(0.0, np.nan)
    f["breakout_20"] = close / close.rolling(20).max().shift(1) - 1
    f["ma_gap_20"] = close / close.rolling(20).mean() - 1
    f["reversal_1"] = -ret
    f["rsi_14"] = _rsi(close, 14)
    f["vol_20"] = vol_20
    f["vol_ratio_20_60"] = vol_20 / vol_60.replace(0.0, np.nan)
    f["hl_range_20"] = ((high - low) / close).rolling(20).mean()
    logq = np.log(qv.replace(0.0, np.nan))
    f["liq_trend"] = logq.rolling(5).mean() - logq.rolling(20).mean()
    if funding is not None:
        fr = funding.reindex(df.index)
        f["funding_7d"] = fr.rolling(7).mean()
    return f.replace([np.inf, -np.inf], np.nan)


def build_factor_panels(data_by_symbol: dict[str, pd.DataFrame],
                        funding_by_symbol: dict[str, pd.DataFrame] | None = None,
                        ppy: float = 365.0) -> dict[str, pd.DataFrame]:
    """多标的：返回 {factor_name: DataFrame(index=时间, columns=symbol)}（原始方向）。"""
    per_symbol: dict[str, pd.DataFrame] = {}
    for sym, df in data_by_symbol.items():
        fnd = None
        if funding_by_symbol and sym in funding_by_symbol:
            fnd = funding_by_symbol[sym]["funding_rate"]
        per_symbol[sym] = compute_factors(df, fnd, ppy=ppy)
    out: dict[str, pd.DataFrame] = {}
    names = list(next(iter(per_symbol.values())).columns) if per_symbol else []
    for name in names:
        out[name] = pd.DataFrame({sym: f[name] for sym, f in per_symbol.items()}).sort_index()
    return out


def apply_direction(panels: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """按 FACTOR_META.direction 统一为“数值越大越看多”。"""
    return {k: (v * FACTOR_META[k]["direction"] if k in FACTOR_META else v) for k, v in panels.items()}