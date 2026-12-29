"""向量化回测基础件：净值/绩效指标、带手续费调仓的权重回测。"""
from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np
import pandas as pd


def perf_metrics(ret: pd.Series, ppy: float = 365.0) -> dict:
    """由单期收益序列计算绩效指标（超额收益均按无风险利率 0 处理）。"""
    r = pd.Series(ret, dtype="float64").replace([np.inf, -np.inf], np.nan).dropna()
    if r.empty:
        return dict(total_return=0.0, cagr=0.0, ann_vol=0.0, sharpe=0.0, maxdd=0.0,
                    calmar=0.0, win_rate=0.0, n_periods=0, start=None, end=None)
    nav = (1 + r).cumprod()
    years = len(r) / ppy
    total = float(nav.iloc[-1] - 1)
    cagr = float((1 + total) ** (1 / years) - 1) if years > 0 and (1 + total) > 0 else float("nan")
    std = float(r.std(ddof=1))
    ann_vol = std * np.sqrt(ppy)
    sharpe = float(r.mean() / std * np.sqrt(ppy)) if std > 0 else 0.0
    dd = nav / nav.cummax() - 1
    maxdd = float(dd.min())
    calmar = float(cagr / abs(maxdd)) if maxdd < 0 else 0.0
    return dict(total_return=total, cagr=cagr, ann_vol=float(ann_vol), sharpe=sharpe, maxdd=maxdd,
                calmar=calmar, win_rate=float((r > 0).mean()), n_periods=int(len(r)),
                start=str(r.index[0].date()) if hasattr(r.index[0], "date") else str(r.index[0]),
                end=str(r.index[-1].date()) if hasattr(r.index[-1], "date") else str(r.index[-1]))


@dataclass
class BacktestResult:
    name: str
    net_ret: pd.Series          # 扣除手续费后的单期收益
    nav: pd.Series              # 净值曲线
    turnover: pd.Series         # 单期换手（双边 |Δw| 之和）
    metrics: dict

    def to_dict(self) -> dict:
        return dict(name=self.name, metrics=self.metrics,
                    turnover_avg=float(self.turnover.replace([np.inf, -np.inf], np.nan).fillna(0).mean()))


def run_weight_backtest(weights: pd.DataFrame, asset_ret: pd.DataFrame, fee_bps: float,
                        name: str = "strategy", ppy: float = 365.0) -> BacktestResult:
    """按给定权重回测。

    weights: 在第 t 期收盘决定的权重（index 为决策时点，columns 为标的）；会在 t+1 期收益上生效。
    asset_ret: 单期简单收益（t 相对 t-1）。允许做空（负权重）。
    fee_bps: 单边手续费（基点），换手成本 = Σ|w_t - w_{t-1}| × fee。
    """
    w = weights.astype("float64").reindex_like(asset_ret).fillna(0.0)
    w_eff = w.shift(1).fillna(0.0)                       # 第 t 期实际持仓 = 上期决定的权重
    gross = (w_eff * asset_ret.fillna(0.0)).sum(axis=1)
    d = w_eff.diff()
    d.iloc[0] = w_eff.iloc[0]
    turnover = d.abs().sum(axis=1)
    cost = turnover * (fee_bps / 10000.0)
    net = (gross - cost).astype("float64")
    net.iloc[0] = net.iloc[0]                            # 首期无持仓跨越，自然为 0
    nav = (1 + net).cumprod()
    return BacktestResult(name=name, net_ret=net, nav=nav, turnover=turnover,
                          metrics=perf_metrics(net, ppy))


def equal_weight_benchmark(asset_ret: pd.DataFrame, fee_bps: float = 0.0, ppy: float = 365.0) -> BacktestResult:
    """等权持有全部标的（每日再平衡）基准。"""
    valid = asset_ret.notna()
    n = valid.sum(axis=1).replace(0, np.nan)
    w = valid.astype(float).div(n, axis=0)
    return run_weight_backtest(w, asset_ret, fee_bps=fee_bps, name="equal_weight", ppy=ppy)


def buy_and_hold(asset_ret: pd.Series, name: str = "buy_and_hold", ppy: float = 365.0) -> BacktestResult:
    r = asset_ret.fillna(0.0)
    return BacktestResult(name=name, net_ret=r, nav=(1 + r).cumprod(),
                          turnover=pd.Series(0.0, index=r.index), metrics=perf_metrics(r, ppy))