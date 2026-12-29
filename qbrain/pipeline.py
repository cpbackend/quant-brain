"""每日主流程：取数 → 因子/回测 → 写入共享记忆库 → 生成日报（+可选推送）。

用法：python -m qbrain run [--refresh] [--no-4h]
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import llm
from .analysis import evaluate_factor_panel, evaluate_single_asset, long_short_weights, rotate_top_n, trend_weights
from .backtest import BacktestResult, buy_and_hold, equal_weight_benchmark, perf_metrics, run_weight_backtest
from .config import DB_PATH, ROOT, ensure_dirs, load_config
from .data import DataBundle, build_panels, load_bundle
from .factors import FACTOR_META, apply_direction, build_factor_panels, compute_factors
from .memory import MemoryStore
from .notify import push_summary
from .report import rule_narrative, save_report


def _ok(x) -> bool:
    try:
        return x is not None and not (isinstance(x, float) and (math.isnan(x) or math.isinf(x)))
    except TypeError:
        return False


def _json_safe(obj):
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (np.floating, float)):
        return None if not _ok(float(obj)) else float(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (pd.Timestamp, datetime)):
        return str(obj)
    return obj


# --------------------------------------------------------------------------- #
# 截掉尚未收盘的当期 K 线
# --------------------------------------------------------------------------- #
def trim_incomplete(bundle: DataBundle) -> None:
    now_utc = datetime.now(timezone.utc)
    today_utc = now_utc.date()
    today_ny = now_utc.astimezone(ZoneInfo("America/New_York")).date()
    for sym, df in bundle.crypto_daily.items():
        if len(df) and df.index[-1].date() >= today_utc:
            bundle.crypto_daily[sym] = df.iloc[:-1]
    for sym, df in bundle.crypto_4h.items():
        cutoff = pd.Timestamp(now_utc.replace(tzinfo=None)) - pd.Timedelta(hours=4)
        bundle.crypto_4h[sym] = df[df.index <= cutoff]
    if bundle.gold_daily is not None and len(bundle.gold_daily) and bundle.gold_daily.index[-1].date() >= today_ny:
        bundle.gold_daily = bundle.gold_daily.iloc[:-1]
    if bundle.gold_4h is not None and len(bundle.gold_4h):
        cutoff = pd.Timestamp(now_utc.replace(tzinfo=None)) - pd.Timedelta(hours=4)
        bundle.gold_4h = bundle.gold_4h[bundle.gold_4h.index <= cutoff]
    refresh_sources(bundle)


def refresh_sources(bundle: DataBundle) -> None:
    """按截断后的实际数据重算 data_sources 的行数与区间，保证报告口径一致。"""
    out: dict[str, dict] = {}

    def put(df, key: str, interval: str, fallback: str) -> None:
        if df is None or not len(df):
            return
        prev = bundle.sources.get(key, {})
        out[key] = {"symbol": prev.get("symbol", key), "interval": interval,
                    "source": prev.get("source") or fallback,
                    "rows": int(len(df)), "start": str(df.index.min()), "end": str(df.index.max())}

    for sym, df in bundle.crypto_daily.items():
        put(df, sym, "1d", "binance")
    for sym, df in bundle.crypto_4h.items():
        put(df, f"{sym}@4h", "4h", "binance")
    put(bundle.gold_daily, "GOLD@1d", "1d", "yahoo:GC=F")
    put(bundle.gold_4h, "GOLD@4h", "4h", "yahoo:GC=F")
    bundle.sources = out


# --------------------------------------------------------------------------- #
# 各市场分析
# --------------------------------------------------------------------------- #
def _strategy_dict(key: str, label: str, bt: BacktestResult, extra: dict | None = None) -> dict:
    d = {"key": key, "label": label, "metrics": bt.metrics, "turnover": float(bt.turnover.mean()),
         "nav": bt.nav, "net_ret": bt.net_ret}
    if extra:
        d.update(extra)
    return d


def analyze_crypto_daily(bundle: DataBundle, cfg: dict) -> dict:
    ppy = 365.0
    panels = build_panels(bundle, "1d")
    close, rets, fwd = panels["close"], panels["ret"], panels["fwd_ret"]
    raw = build_factor_panels(bundle.crypto_daily, bundle.funding_daily, ppy=ppy)
    signed = apply_direction(raw)
    ev = evaluate_factor_panel(signed, fwd, rets, n_groups=cfg["n_groups"], fee_bps=cfg["fee_bps"], ppy=ppy)

    rows = []
    for name, d in ev.items():
        m, lm = d["meta"], d["ls_metrics"]
        rows.append(dict(factor=name, label=m.get("label", name), group=m.get("group", ""), direction=m.get("direction", 1),
                         n=d["n"], ic_mean=d["ic_mean"], ic_std=d["ic_std"], ic_ir=d["ic_ir"], ic_win=d["ic_win"],
                         t_stat=d["t_stat"], ls_cagr=lm.get("cagr"), ls_sharpe=lm.get("sharpe"), ls_maxdd=lm.get("maxdd"),
                         ls_turnover=d["ls_turnover"]))
    rows.sort(key=lambda x: (x["ic_ir"] if _ok(x["ic_ir"]) else -99), reverse=True)

    # 最优因子：ICIR 最高且 IC 均值为正；否则退回 mom_20
    positives = [r for r in rows if _ok(r["ic_ir"]) and r["ic_ir"] > 0 and _ok(r["ic_mean"]) and r["ic_mean"] > 0]
    best = positives[0] if positives else next((r for r in rows if r["factor"] == "mom_20"), rows[0])
    best_name = best["factor"]
    n_long = int(cfg["n_long"])
    fee = float(cfg["fee_bps"])

    w_mom = rotate_top_n(signed["mom_20"], n_long)
    w_best = rotate_top_n(signed[best_name], n_long)
    w_ls = long_short_weights(signed[best_name], cfg["n_groups"])
    s1 = run_weight_backtest(w_mom, rets, fee, "rot_mom20", ppy)
    s2 = run_weight_backtest(w_best, rets, fee, "rot_best", ppy)
    s3 = run_weight_backtest(w_ls, rets, fee, "ls_best", ppy)
    btc = "BTCUSDT" if "BTCUSDT" in rets.columns else rets.columns[0]
    s4 = buy_and_hold(rets[btc], "btc_bh")
    s5 = equal_weight_benchmark(rets, fee_bps=fee)

    strategies = [
        _strategy_dict("crypto_rotate_mom20", f"动量轮动 Top{n_long}（mom_20）", s1),
        _strategy_dict("crypto_rotate_best", f"最优因子轮动 Top{n_long}（{best['label']}）", s2),
        _strategy_dict("crypto_ls_best", f"最优因子多空（{best['label']}，{cfg['n_groups']} 组）", s3),
        _strategy_dict("crypto_btc", f"基准：{btc.replace('USDT', '/USDT')} 买入持有", s4),
        _strategy_dict("crypto_ew", "基准：全部币种等权再平衡", s5),
    ]

    # 最新信号（mom_20）
    lf = signed["mom_20"].dropna(how="all")
    if len(lf):
        last = lf.iloc[-1].dropna().sort_values(ascending=False)
        signals = {"date": str(lf.index[-1].date()), "factor": "mom_20", "label": FACTOR_META["mom_20"]["label"],
                   "long": [{"symbol": s, "value": float(v)} for s, v in last.head(n_long).items()],
                   "all": [{"symbol": s, "value": float(v)} for s, v in last.items()]}
    else:
        signals = {}

    # 快照
    snapshot = []
    for sym in close.columns:
        c = close[sym].dropna()
        if len(c) < 25:
            continue
        r = rets[sym].dropna()
        snapshot.append(dict(name=sym.replace("USDT", "/USDT"), code=sym, last=float(c.iloc[-1]),
                             chg_1d=float(r.iloc[-1]), chg_20=float(c.iloc[-1] / c.iloc[-21] - 1),
                             vol_20=float(r.tail(20).std(ddof=1) * np.sqrt(ppy)),
                             start=str(c.index.min().date()), end=str(c.index.max().date())))
    return dict(rows=rows, ev=ev, strategies=strategies, signals=signals, snapshot=snapshot,
                panels=panels, best=best)


def analyze_crypto_4h(bundle: DataBundle, cfg: dict) -> dict:
    if not bundle.crypto_4h:
        return {}
    ppy = 365.0 * 6
    panels = build_panels(bundle, "4h")
    rets, fwd = panels["ret"], panels["fwd_ret"]
    fnd4 = {sym: pd.DataFrame({"funding_rate": df["funding_rate"].resample("4h").sum(min_count=1)})
            for sym, df in bundle.funding_daily.items()}
    raw = build_factor_panels(bundle.crypto_4h, fnd4, ppy=ppy)
    signed = apply_direction(raw)
    ev = evaluate_factor_panel(signed, fwd, rets, n_groups=cfg["n_groups"], fee_bps=cfg["fee_bps"], ppy=ppy)
    rows = []
    for name, d in ev.items():
        m, lm = d["meta"], d["ls_metrics"]
        rows.append(dict(factor=name, label=m.get("label", name), group=m.get("group", ""), direction=m.get("direction", 1),
                         n=d["n"], ic_mean=d["ic_mean"], ic_ir=d["ic_ir"], ic_win=d["ic_win"], t_stat=d["t_stat"],
                         ls_cagr=lm.get("cagr"), ls_sharpe=lm.get("sharpe"), ls_maxdd=lm.get("maxdd")))
    rows.sort(key=lambda x: (abs(x["ic_ir"]) if _ok(x["ic_ir"]) else -1), reverse=True)
    note = (f"4 小时周期用 {cfg['crypto_4h_start']} 以来数据（年化按 365×6 期），共 {rows[0]['n'] if rows else 0} 期；"
            "只做辅助验证，交易频率越高越受手续费与滑点影响，不宜直接照搬。")
    return dict(rows=rows, ev=ev, note=note)


def analyze_gold(bundle: DataBundle, cfg: dict) -> dict:
    if bundle.gold_daily is None or len(bundle.gold_daily) < 100:
        return {}
    ppy = 252.0  # 黄金期货每年约 252 个交易日
    g = bundle.gold_daily
    close = g["close"].astype("float64")
    rets = close.pct_change(fill_method=None)
    fwd = close.shift(-1) / close - 1
    raw = compute_factors(g, None, ppy=ppy)
    signed = {name: raw[name] * FACTOR_META.get(name, {}).get("direction", 1) for name in raw.columns}
    ev = evaluate_single_asset(signed, rets, fwd, fee_bps=cfg["fee_bps"], ppy=ppy)

    rows = []
    for name, d in ev.items():
        m = d["meta"]
        sm = d["strat_metrics"]
        rows.append(dict(factor=name, label=m.get("label", name), group=m.get("group", ""),
                         ic_mean=d["ic_mean"], n=d["n"], cagr=sm.get("cagr"), sharpe=sm.get("sharpe"),
                         maxdd=sm.get("maxdd"), exposure=d["exposure"]))
    rows.sort(key=lambda x: (x["ic_mean"] if _ok(x["ic_mean"]) else -9), reverse=True)
    best = rows[0] if rows and _ok(rows[0]["ic_mean"]) and rows[0]["ic_mean"] > 0 else next(
        (r for r in rows if r["factor"] == "mom_20"), rows[0] if rows else None)

    ret_df = rets.to_frame("gold")
    fee = float(cfg["fee_bps"])
    strategies: list[dict] = []
    for key, kind, label in (("gold_ma20", "ma20", "趋势：收盘 > MA20 持有"),
                             ("gold_ma20_ma60", "ma20_ma60", "趋势：MA20 > MA60 且收盘 > MA20 持有"),
                             ("gold_mom20", "mom20", "趋势：20 期动量 > 0 持有")):
        w = trend_weights(close, kind)
        bt = run_weight_backtest(w.to_frame("gold"), ret_df, fee, key, ppy)
        strategies.append(_strategy_dict(key, label, bt))
    if best is not None and best["factor"] in ev:
        d = ev[best["factor"]]
        strategies.append({"key": "gold_best_ts", "label": f"时序因子：{best['label']}（时序IC最高）高于一年中位数持有",
                           "metrics": d["strat_metrics"], "turnover": d["strat_turnover"],
                           "nav": d["strat_nav"], "net_ret": None})
    bh = buy_and_hold(rets, "gold_bh", ppy=ppy)
    strategies.append(_strategy_dict("gold_bh", "基准：黄金买入持有", bh))

    last = close.dropna()
    snapshot = dict(name=f"黄金（{cfg['gold_symbol']} 期货）", code=cfg["gold_symbol"], last=float(last.iloc[-1]),
                    chg_1d=float(rets.iloc[-1]), chg_20=float(last.iloc[-1] / last.iloc[-21] - 1),
                    vol_20=float(rets.tail(20).std(ddof=1) * np.sqrt(ppy)),
                    start=str(last.index.min().date()), end=str(last.index.max().date()))
    return dict(rows=rows, ev=ev, strategies=strategies, snapshot=snapshot, best=best)


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def run_daily(refresh: bool = False, with_4h: bool = True, use_llm: bool = True) -> dict:
    t0 = time.time()
    ensure_dirs()
    cfg = load_config()
    started = datetime.now(timezone.utc)
    run_id = started.strftime("%Y%m%dT%H%M%SZ")

    print(f"[run] run_id={run_id} 开始加载数据 …")
    bundle = load_bundle(cfg, refresh=refresh, with_4h=with_4h)
    trim_incomplete(bundle)
    if not bundle.crypto_daily or bundle.gold_daily is None:
        raise RuntimeError("关键数据缺失：需要至少 1 个加密货币日线 + 黄金日线")
    print(f"[run] 数据就绪：加密货币 {len(bundle.crypto_daily)} 个日线 / {len(bundle.crypto_4h)} 个4H，黄金日线 {len(bundle.gold_daily)} 行（{time.time() - t0:.1f}s）")

    crypto = analyze_crypto_daily(bundle, cfg)
    crypto4 = analyze_crypto_4h(bundle, cfg) if with_4h else {}
    gold = analyze_gold(bundle, cfg)
    print(f"[run] 因子与回测完成（{time.time() - t0:.1f}s）")

    # ---------------- 组织报告上下文 ----------------
    date_str = str(max(bundle.gold_daily.index.max(), crypto["panels"]["close"].index.max()).date())
    snapshot = ([gold["snapshot"]] if gold.get("snapshot") else []) + crypto["snapshot"]

    def _strat_rows(strats: list[dict]) -> list[dict]:
        return [{"key": s["key"], "label": s["label"], "metrics": _json_safe(s["metrics"]), "turnover": s["turnover"]} for s in strats]

    ctx: dict = {
        "run_id": run_id, "date": date_str,
        "generated_at": started.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S %Z"),
        "config": {"fee_bps": cfg["fee_bps"], "n_long": cfg["n_long"], "n_groups": cfg["n_groups"]},
        "snapshot": snapshot,
        "crypto_factors": _json_safe(crypto["rows"]),
        "crypto_4h_factors": _json_safe(crypto4.get("rows", [])[:6]),
        "crypto_4h_note": crypto4.get("note", ""),
        "crypto_strategies": _strat_rows(crypto["strategies"]),
        "gold_factors": _json_safe(gold.get("rows", [])),
        "gold_strategies": _strat_rows(gold.get("strategies", [])),
        "signals": _json_safe(crypto["signals"]),
        "data_sources": bundle.sources,
        "_navs": {
            "crypto_equity": {s["label"]: s["nav"] for s in crypto["strategies"] if s.get("nav") is not None},
            "gold_equity": {s["label"]: s["nav"] for s in gold.get("strategies", []) if s.get("nav") is not None},
        },
        "_store_result": {"crypto": crypto, "crypto4": crypto4, "gold": gold},
    }

    # ---------------- 大模型叙事（可选） ----------------
    if use_llm and llm.llm_configured():
        brief = {
            "date": date_str, "snapshot": snapshot[:5],
            "crypto_factors_top": ctx["crypto_factors"][:5],
            "crypto_factors_bottom": ctx["crypto_factors"][-2:],
            "crypto_strategies": ctx["crypto_strategies"],
            "gold_strategies": ctx["gold_strategies"],
            "signals": {"date": ctx["signals"].get("date"), "factor": ctx["signals"].get("label"),
                        "long": [x["symbol"] for x in ctx["signals"].get("long", [])]},
        }
        text, info = llm.chat(llm.build_report_prompt(brief))
        if text:
            ctx["narrative"] = {"text": text, "source": info}
        else:
            print(f"[run] LLM 调用失败，改用规则模板：{info}")
            ctx["narrative"] = {"text": rule_narrative(ctx), "source": f"rule（LLM 失败：{info[:80]}）"}
    else:
        ctx["narrative"] = {"text": rule_narrative(ctx), "source": "rule（未配置 LLM，规则模板）"}

    # ---------------- 写共享记忆库 ----------------
    ms = MemoryStore(DB_PATH)
    ms.start_run(run_id, mode="daily")
    n_ds = 0
    for sym, df in bundle.crypto_daily.items():
        src = bundle.sources.get(sym, {}).get("source", "")
        ms.save_dataset(run_id, sym, "1d", src, df); n_ds += 1
    for sym, df in bundle.crypto_4h.items():
        ms.save_dataset(run_id, sym, "4h", bundle.sources.get(f"{sym}@4h", {}).get("source", ""), df); n_ds += 1
    if bundle.gold_daily is not None:
        ms.save_dataset(run_id, "GOLD", "1d", bundle.sources.get("GOLD@1d", {}).get("source", ""), bundle.gold_daily); n_ds += 1
    if bundle.gold_4h is not None and len(bundle.gold_4h):
        ms.save_dataset(run_id, "GOLD", "4h", bundle.sources.get("GOLD@4h", {}).get("source", ""), bundle.gold_4h); n_ds += 1

    n_fs = n_bt = 0
    for r in crypto["rows"]:
        ms.save_factor_stat(run_id, "crypto_daily", r["factor"], r, r.get("direction", 1),
                            ls_metrics={"cagr": r.get("ls_cagr"), "sharpe": r.get("ls_sharpe"), "maxdd": r.get("ls_maxdd")},
                            ls_turnover=r.get("ls_turnover")); n_fs += 1
    for r in crypto4.get("rows", []):
        ms.save_factor_stat(run_id, "crypto_4h", r["factor"], r, r.get("direction", 1),
                            ls_metrics={"cagr": r.get("ls_cagr"), "sharpe": r.get("ls_sharpe"), "maxdd": r.get("ls_maxdd")},
                            ls_turnover=None); n_fs += 1
    for r in gold.get("rows", []):
        ms.save_factor_stat(run_id, "gold_daily", r["factor"], r, FACTOR_META.get(r["factor"], {}).get("direction", 1),
                            ls_metrics={"cagr": r.get("cagr"), "sharpe": r.get("sharpe"), "maxdd": r.get("maxdd")},
                            ls_turnover=None); n_fs += 1
    for s in crypto["strategies"]:
        ms.save_backtest(run_id, "crypto_daily", s["key"], s["label"], s["metrics"], turnover=s["turnover"]); n_bt += 1
    for s in gold.get("strategies", []):
        ms.save_backtest(run_id, "gold_daily", s["key"], s["label"], s["metrics"], turnover=s.get("turnover")); n_bt += 1

    summary_text = ctx["narrative"]["text"]
    mem_ids = []
    mem_content = summary_text + "\n\n【关键数据】\n" + json.dumps({
        "snapshot": snapshot,
        "crypto_factors_top": [(x["factor"], round(x["ic_mean"], 4) if _ok(x["ic_mean"]) else None,
                                round(x["ic_ir"], 3) if _ok(x["ic_ir"]) else None) for x in ctx["crypto_factors"][:5]],
        "crypto_strategies": {x["key"]: {k: x["metrics"].get(k) for k in ("cagr", "sharpe", "maxdd")} for x in ctx["crypto_strategies"]},
        "gold_strategies": {x["key"]: {k: x["metrics"].get(k) for k in ("cagr", "sharpe", "maxdd")} for x in ctx["gold_strategies"]},
        "signals": {"date": ctx["signals"].get("date"), "long": [x["symbol"] for x in ctx["signals"].get("long", [])]},
    }, ensure_ascii=False, default=str)
    mem_ids.append(ms.add_memory("daily_summary", f"{date_str} 每日简报与结论", mem_content, tags="daily,gold,crypto", run_id=run_id))
    mem_ids.append(ms.add_memory("signal", f"{date_str} 动量轮动信号",
                                 json.dumps(ctx["signals"], ensure_ascii=False), tags="signal,mom_20", run_id=run_id))

    # ---------------- 报告 ----------------
    ctx["memory"] = {"db": str(DB_PATH.relative_to(ROOT)).replace("\\", "/"), "memory_ids": mem_ids,
                     "n_factor_stats": n_fs, "n_backtests": n_bt, "n_datasets": n_ds, "report_date": date_str}
    saved = save_report(ctx)
    ms.save_report(date_str, str(saved["md_path"].relative_to(ROOT)).replace("\\", "/"),
                   f"量化大脑日报 · {date_str}", summary_text[:400], saved["markdown"])
    ms.finish_run(run_id, "success", summary_text[:400],
                  meta={"elapsed_s": round(time.time() - t0, 1), "report": str(saved["md_path"]),
                        "n_crypto": len(bundle.crypto_daily), "n_4h": len(bundle.crypto_4h)})
    ms.close()
    print(f"[run] 记忆库已更新（factor_stats {n_fs}、backtests {n_bt}、datasets {n_ds}、memories {mem_ids}）")

    # ---------------- 可选推送 ----------------
    push_text = f"【量化大脑日报 · {date_str}】\n{summary_text}\n\n完整报告：reports/daily/{date_str}.html"
    sent = push_summary(push_text)
    if sent:
        print(f"[run] 已推送: {sent}")

    print(f"[run] 完成，用时 {time.time() - t0:.1f}s → {saved['md_path']} / {saved['html_path']}")
    return {"ctx": ctx, "md_path": saved["md_path"], "html_path": saved["html_path"], "run_id": run_id}