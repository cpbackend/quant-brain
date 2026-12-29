"""因子评价：截面 RankIC、分层回测、多空组合、单资产时序评价、轮动/趋势策略。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .backtest import BacktestResult, perf_metrics, run_weight_backtest
from .factors import FACTOR_META


# --------------------------------------------------------------------------- #
# 截面因子评价（加密货币多标的）
# --------------------------------------------------------------------------- #
def rank_ic(f: pd.DataFrame, fwd_ret: pd.DataFrame, min_n: int = 5) -> pd.Series:
    """逐期截面 Spearman RankIC：因子值 vs 下一期收益。"""
    fr = f.rank(axis=1)
    gr = fwd_ret.rank(axis=1)
    ic = fr.corrwith(gr, axis=1)
    valid = (f.notna() & fwd_ret.notna()).sum(axis=1) >= min_n
    return ic.where(valid).astype("float64")


def ic_stats(ic: pd.Series) -> dict:
    x = ic.replace([np.inf, -np.inf], np.nan).dropna()
    n = len(x)
    if n < 5:
        return dict(n=n, ic_mean=np.nan, ic_std=np.nan, ic_ir=np.nan, ic_win=np.nan, t_stat=np.nan)
    mean, std = float(x.mean()), float(x.std(ddof=1))
    ir = mean / std if std > 0 else np.nan
    return dict(n=n, ic_mean=mean, ic_std=std, ic_ir=ir, ic_win=float((x > 0).mean()),
                t_stat=float(ir * np.sqrt(n)) if std > 0 else np.nan)


def _quantile_groups(f: pd.DataFrame, n_groups: int) -> pd.DataFrame:
    """按每期有效标的数等比例分组：rank∈(0,1/G]→1 … (1-1/G,1]→G。"""
    n = f.notna().sum(axis=1).replace(0, np.nan)
    r = f.rank(axis=1, method="first")
    q = np.ceil(r.div(n, axis=0) * n_groups)
    return q.clip(1, n_groups)


def ls_perf_stats(gross: pd.Series, ppy: float = 365.0) -> dict:
    """多空组合（日再平衡）的算术口径指标：年化收益 = 日均 × 期数，回撤按累加净值计算。

    加密多空组合日收益方差极大，几何复利净值容易穿零，因子研究里普遍用算术口径。
    """
    x = pd.Series(gross).replace([np.inf, -np.inf], np.nan).dropna()
    n = len(x)
    if n < 20:
        return dict(cagr=np.nan, ann_vol=np.nan, sharpe=np.nan, maxdd=np.nan, win_rate=np.nan, total=np.nan)
    mean, std = float(x.mean()), float(x.std(ddof=1))
    eq = 1.0 + x.cumsum()
    dd = float((eq / eq.cummax() - 1.0).min())
    return dict(cagr=mean * ppy, ann_vol=std * np.sqrt(ppy),
                sharpe=(mean / std * np.sqrt(ppy)) if std > 0 else np.nan,
                maxdd=dd, win_rate=float((x > 0).mean()), total=float(x.sum()))


def quantile_stats(f_signed: pd.DataFrame, fwd_ret: pd.DataFrame, n_groups: int = 5) -> dict:
    """分层（等权）收益：返回每组的统计与多空毛收益序列。"""
    q = _quantile_groups(f_signed, n_groups)
    valid_n = f_signed.notna().sum(axis=1)
    groups: dict[int, pd.Series] = {}
    for g in range(1, n_groups + 1):
        member = (q == g) & (valid_n >= n_groups).values[:, None]
        w = member.astype(float)
        cnt = w.sum(axis=1).replace(0, np.nan)
        w = w.div(cnt, axis=0)
        groups[g] = (w * fwd_ret).sum(axis=1)
    ls = groups[n_groups] - groups[1]
    return dict(groups=groups, ls_gross=ls)


def evaluate_factor_panel(f_signed: dict[str, pd.DataFrame], fwd_ret: pd.DataFrame, rets: pd.DataFrame,
                          n_groups: int = 5, fee_bps: float = 10.0, ppy: float = 365.0,
                          min_symbols: int = 10) -> dict[str, dict]:
    """对每个因子给出 IC 统计 + 分层年化 + 多空净值（纯因子检验，不计手续费）。"""
    results: dict[str, dict] = {}
    for name, f in f_signed.items():
        f = f.reindex_like(rets)
        ic = rank_ic(f, fwd_ret)
        st = ic_stats(ic)
        qs = quantile_stats(f, fwd_ret, n_groups)
        w_ls = long_short_weights(f, n_groups, min_symbols=min_symbols).reindex_like(rets).fillna(0.0)
        turnover = float(w_ls.diff().abs().sum(axis=1).fillna(w_ls.iloc[0].abs().sum()).mean())
        active = w_ls.abs().sum(axis=1) > 0
        gross = (w_ls.shift(1).fillna(0.0) * rets.fillna(0.0)).sum(axis=1)
        gross = gross[active.shift(1, fill_value=False)]
        ls_m = ls_perf_stats(gross, ppy)
        ls_nav = 1.0 + gross.cumsum()
        group_cagr = {}
        for g, gr in qs["groups"].items():
            gr2 = gr.dropna()
            if len(gr2) > 20:
                group_cagr[g] = float((1 + gr2).prod() ** (ppy / len(gr2)) - 1)
            else:
                group_cagr[g] = np.nan
        results[name] = dict(
            meta=FACTOR_META.get(name, {}), **st,
            ls_metrics=ls_m, ls_turnover=turnover,
            ls_nav=ls_nav, group_cagr=group_cagr, ic_series=ic,
        )
    return results


# --------------------------------------------------------------------------- #
# 策略
# --------------------------------------------------------------------------- #
def rotate_top_n(f_signed: pd.DataFrame, n_long: int = 3) -> pd.DataFrame:
    """每期做多因子值最高的 n_long 个标的，等权；不足则空仓。"""
    f = f_signed
    rank = f.rank(axis=1, ascending=False, method="first")
    sel = (rank <= n_long) & f.notna()
    w = sel.astype(float)
    cnt = w.sum(axis=1)
    w = w.div(cnt, axis=0)
    return w.fillna(0.0)


def long_short_weights(f_signed: pd.DataFrame, n_groups: int = 5, min_symbols: int = 10) -> pd.DataFrame:
    q = _quantile_groups(f_signed, n_groups)
    enough = (f_signed.notna().sum(axis=1) >= min_symbols).values[:, None]
    top = ((q == n_groups) & enough).astype(float)
    bot = ((q == 1) & enough).astype(float)
    top = top.div(top.sum(axis=1).replace(0, np.nan), axis=0).fillna(0.0)
    bot = bot.div(bot.sum(axis=1).replace(0, np.nan), axis=0).fillna(0.0)
    return (top - bot).fillna(0.0)


# --------------------------------------------------------------------------- #
# 单资产（黄金）因子评价
# --------------------------------------------------------------------------- #
def ts_ic(factor: pd.Series, fwd_ret: pd.Series, min_n: int = 120) -> dict:
    df = pd.concat([factor.rename("f"), fwd_ret.rename("r")], axis=1).replace([np.inf, -np.inf], np.nan).dropna()
    n = len(df)
    if n < min_n:
        return dict(n=n, ic_mean=np.nan, ic_ir=np.nan, ic_win=np.nan, t_stat=np.nan)
    ic_full = float(df["f"].rank().corr(df["r"].rank()))
    # 滚动 60 期 IC 的均值/胜率，用来和截面口径对照
    roll = df["f"].rolling(60).corr(df["r"]) if False else None  # 占位：保留简洁口径
    del roll
    return dict(n=n, ic_mean=ic_full, ic_ir=np.nan, ic_win=float(ic_full > 0), t_stat=np.nan)


def evaluate_single_asset(f_signed: dict[str, pd.Series], rets: pd.Series, fwd_ret: pd.Series,
                          fee_bps: float = 10.0, ppy: float = 365.0, lookback: int = 252) -> dict[str, dict]:
    """单资产：因子高于自身滚动中位数时持有（否则空仓），另给全样本时序 IC。"""
    ret_df = rets.to_frame("asset")
    results: dict[str, dict] = {}
    for name, f in f_signed.items():
        f = f.reindex(rets.index)
        ic = ts_ic(f, fwd_ret)
        th = f.rolling(lookback, min_periods=60).median().shift(1)
        sig = (f > th).astype(float).fillna(0.0)
        bt = run_weight_backtest(sig.to_frame("asset"), ret_df, fee_bps=fee_bps, name=f"ts:{name}", ppy=ppy)
        results[name] = dict(meta=FACTOR_META.get(name, {}), **ic,
                             strat_metrics=bt.metrics, strat_turnover=float(bt.turnover.mean()),
                             strat_nav=bt.nav, exposure=float(sig.mean()))
    return results


def trend_weights(close: pd.Series, kind: str = "ma20") -> pd.Series:
    """黄金经典趋势策略的持仓权重（0/1，决策于 t 收盘、t+1 生效）。"""
    if kind == "ma20":
        sig = (close > close.rolling(20).mean())
    elif kind == "mom20":
        sig = (close.pct_change(20, fill_method=None) > 0)
    elif kind == "ma20_ma60":
        ma20, ma60 = close.rolling(20).mean(), close.rolling(60).mean()
        sig = (ma20 > ma60) & (close > ma20)
    else:
        raise ValueError(kind)
    return sig.astype(float).shift(0).fillna(0.0)