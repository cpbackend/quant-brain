"""报告生成：把 pipeline 的结果渲染成 Markdown + 自包含 HTML（含图表）。"""
from __future__ import annotations

import base64
import math
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.font_manager as _fm  # noqa: E402

from .config import ASSET_DIR, DAILY_REPORT_DIR, ROOT  # noqa: E402


def _setup_cjk_font() -> None:
    """让图表在 Windows / Linux（Actions 安装 fonts-noto-cjk 后）都能正常显示中文。"""
    candidates = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
                  "WenQuanYi Zen Hei", "PingFang SC", "Arial Unicode MS"]
    available = {f.name for f in _fm.fontManager.ttflist}
    chosen = [c for c in candidates if c in available]
    plt.rcParams["font.sans-serif"] = chosen + ["DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False


_setup_cjk_font()


# --------------------------------------------------------------------------- #
# 格式化
# --------------------------------------------------------------------------- #
def _ok(x) -> bool:
    return x is not None and not (isinstance(x, float) and (math.isnan(x) or math.isinf(x)))


def pct(x, d: int = 2) -> str:
    return f"{x * 100:.{d}f}%" if _ok(x) else "—"


def spct(x, d: int = 2) -> str:
    return f"{x * 100:+.{d}f}%" if _ok(x) else "—"


def num(x, d: int = 2) -> str:
    return f"{x:.{d}f}" if _ok(x) else "—"


def price(x) -> str:
    if not _ok(x):
        return "—"
    return f"{x:,.2f}" if abs(x) >= 100 else f"{x:,.4f}"


# --------------------------------------------------------------------------- #
# 图表
# --------------------------------------------------------------------------- #
def make_charts(ctx: dict, date_str: str) -> dict[str, Path]:
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    charts: dict[str, Path] = {}
    navs = ctx.get("_navs", {})

    # 1) 净值曲线（左：加密货币策略，右：黄金）
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 4.8), dpi=130)
    for ax, key, title in ((axes[0], "crypto_equity", "Crypto (daily): strategy NAV"),
                           (axes[1], "gold_equity", "Gold GC=F (daily): strategy NAV")):
        for label, s in navs.get(key, {}).items():
            ax.plot(s.index, s.values, label=label, linewidth=1.35)
        ax.set_title(title, fontsize=10)
        ax.grid(alpha=0.28)
        ax.legend(fontsize=7.5, loc="upper left")
        ax.tick_params(labelsize=7.5)
    fig.tight_layout()
    p1 = ASSET_DIR / f"equity_{date_str}.png"
    fig.savefig(p1)
    plt.close(fig)
    charts["equity"] = p1

    # 2) 因子 RankIC 均值条形图
    items = ctx.get("crypto_factors", [])[:12]
    if items:
        items_sorted = sorted(items, key=lambda d: (d.get("ic_mean") if _ok(d.get("ic_mean")) else 0))
        labels = [f"{d['label']} ({d['factor']})" for d in items_sorted]
        vals = [(d.get("ic_mean") or 0) * 100 for d in items_sorted]
        colors = ["#2f7d5b" if v >= 0 else "#c0504d" for v in vals]
        fig, ax = plt.subplots(figsize=(9.2, max(3.2, 0.38 * len(items_sorted) + 1.2)), dpi=130)
        ax.barh(labels, vals, color=colors)
        ax.axvline(0, color="#333", linewidth=0.8)
        ax.set_xlabel("Mean RankIC (%) · direction-adjusted (higher = more bullish)", fontsize=8.5)
        ax.set_title("Crypto daily factors: mean RankIC vs next-day return", fontsize=10)
        ax.tick_params(labelsize=8)
        ax.grid(axis="x", alpha=0.25)
        fig.tight_layout()
        p2 = ASSET_DIR / f"factor_ic_{date_str}.png"
        fig.savefig(p2)
        plt.close(fig)
        charts["factor_ic"] = p2
    return charts


# --------------------------------------------------------------------------- #
# 规则模板叙事（没有 LLM key 时的备用）
# --------------------------------------------------------------------------- #
def rule_narrative(ctx: dict) -> str:
    snaps = ctx.get("snapshot", [])
    lines: list[str] = []
    if snaps:
        g = snaps[0]
        parts = [f"{s['name']} {price(s['last'])}（日 {spct(s.get('chg_1d'))}，20期 {spct(s.get('chg_20'))}）" for s in snaps[:5]]
        lines.append("① 市场概况：" + "；".join(parts) + "。")
    cf = ctx.get("crypto_factors", [])
    if cf:
        good = sorted([d for d in cf if _ok(d.get("ic_ir"))], key=lambda d: -d["ic_ir"])[:3]
        bad = sorted([d for d in cf if _ok(d.get("ic_ir"))], key=lambda d: d["ic_ir"])[:1]
        txt = "；".join(f"{d['label']} IC均值 {d['ic_mean']*100:+.2f}%、ICIR {d['ic_ir']:.2f}、多空年化 {pct(d.get('ls_cagr'))}" for d in good)
        lines.append("② 因子表现（加密货币日线，按 ICIR 排序）：表现靠前的是 " + txt + "。")
        if bad and bad[0]["ic_ir"] < 0:
            d = bad[0]
            lines.append(f"   表现最弱的是 {d['label']}（ICIR {d['ic_ir']:.2f}），暂不建议单独使用。")
    strat = {d["key"]: d for d in ctx.get("crypto_strategies", [])}
    if strat:
        key = "crypto_rotate_best" if "crypto_rotate_best" in strat else next(iter(strat))
        s = strat[key]
        b = strat.get("crypto_btc") or strat.get("crypto_ew")
        extra = ""
        if b:
            extra = f"，同期 {b['label']} 年化 {pct(b['metrics'].get('cagr'))}、最大回撤 {pct(b['metrics'].get('maxdd'))}"
        lines.append(f"③ 策略与信号：{s['label']} 年化 {pct(s['metrics'].get('cagr'))}、夏普 {num(s['metrics'].get('sharpe'))}、最大回撤 {pct(s['metrics'].get('maxdd'))}{extra}。")
        sig = ctx.get("signals") or {}
        if sig.get("long"):
            lines.append(f"   最新交易日（{sig.get('date')}）{sig.get('label')} 最强：" + "、".join(x["symbol"] for x in sig["long"]) + "。")
    lines.append("④ 风险与局限：以上为历史数据回测（已按单边 " + str(ctx.get("config", {}).get("fee_bps", 10)) + " bp 计手续费），"
                 "未计滑点、资金费率成本与容量限制；样本内统计不代表未来收益。仅供研究，不构成投资建议。")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# 内容块
# --------------------------------------------------------------------------- #
STRAT_HEADERS = ["策略", "区间年化", "年化波动", "夏普", "最大回撤", "Calmar", "胜率", "平均换手"]
FACTOR_HEADERS = ["因子", "分类", "RankIC均值", "ICIR", "IC胜率", "t值", "多空年化", "多空夏普", "多空回撤", "多空换手"]


def _strategy_rows(items: list[dict]) -> list[list[str]]:
    rows = []
    for d in items:
        m = d.get("metrics", {})
        rows.append([d["label"], pct(m.get("cagr")), pct(m.get("ann_vol")), num(m.get("sharpe")),
                     pct(m.get("maxdd")), num(m.get("calmar")), pct(m.get("win_rate")), pct(d.get("turnover"))])
    return rows


def _factor_rows(items: list[dict]) -> list[list[str]]:
    rows = []
    for d in items:
        rows.append([f"{d['label']} ({d['factor']})", d.get("group", ""), spct(d.get("ic_mean")), num(d.get("ic_ir")),
                     pct(d.get("ic_win")), num(d.get("t_stat")), pct(d.get("ls_cagr")), num(d.get("ls_sharpe")),
                     pct(d.get("ls_maxdd")), pct(d.get("ls_turnover"))])
    return rows


def build_blocks(ctx: dict, charts: dict[str, Path]) -> list[dict]:
    date_str = ctx["date"]
    cfg = ctx.get("config", {})
    blocks: list[dict] = []
    blocks.append({"t": "h1", "text": f"量化大脑日报 · {date_str}"})
    blocks.append({"t": "p", "text": f"生成时间 {ctx['generated_at']} ｜ run_id `{ctx['run_id']}` ｜ 市场：现货黄金（GC=F 代理）+ 加密货币（USDT 现货）｜ 周期：日线为主 + 4 小时辅助 ｜ 仅供研究，不构成投资建议"})

    blocks.append({"t": "h2", "text": "一、今日综述"})
    ntext = ctx["narrative"]["text"]
    for para in [p.strip() for p in ntext.split("\n") if p.strip()]:
        blocks.append({"t": "quote", "text": para})
    blocks.append({"t": "p", "text": f"（点评来源：{ctx['narrative']['source']}；未配置大模型时使用规则模板生成）"})

    blocks.append({"t": "h2", "text": "二、市场快照"})
    headers = ["标的", "最新收盘", "日涨跌", "20期涨跌", "20期年化波动", "区间起点 → 最新"]
    rows = [[s["name"], price(s["last"]), spct(s.get("chg_1d")), spct(s.get("chg_20")),
             pct(s.get("vol_20")), f"{s.get('start','')} → {s.get('end','')}"] for s in ctx.get("snapshot", [])]
    blocks.append({"t": "table", "headers": headers, "rows": rows})

    if "equity" in charts:
        blocks.append({"t": "img", "path": charts["equity"], "caption": "图 1：策略净值曲线（左：加密货币日线策略与基准；右：黄金趋势策略与买入持有）"})

    blocks.append({"t": "h2", "text": "三、加密货币 · 日线多因子分析"})
    blocks.append({"t": "p", "text": "口径：每期对所有币种按因子值排序（已按方向调整，数值越大越看多），计算因子值与下一期收益的 RankIC；"
                                     f"分层回测 {cfg.get('n_groups', 5)} 组等权，多空组合做多最高组、做空最低组（仅统计有效币种 ≥10 的交易日；收益为日再平衡、不计费的纯因子检验，年化按算术口径 = 日均 × 期数，换手列可作成本估算参考）；"
                                     f"下一节的策略回测才按单边 {cfg.get('fee_bps', 10)} bp 计手续费。"})
    blocks.append({"t": "table", "headers": FACTOR_HEADERS, "rows": _factor_rows(ctx.get("crypto_factors", []))})
    if "factor_ic" in charts:
        blocks.append({"t": "img", "path": charts["factor_ic"], "caption": "图 2：各因子平均 RankIC（方向调整后）"})

    blocks.append({"t": "h2", "text": "四、加密货币 · 策略回测"})
    blocks.append({"t": "table", "headers": STRAT_HEADERS, "rows": _strategy_rows(ctx.get("crypto_strategies", []))})
    blocks.append({"t": "p", "text": "轮动策略每期持有因子最强的 N 个币种（等权，每日调仓）；基准为 BTC 买入持有与全部币种等权再平衡。"})

    if ctx.get("crypto_4h_factors"):
        blocks.append({"t": "h2", "text": "五、加密货币 · 4 小时周期（辅助验证）"})
        h4 = ["因子", "RankIC均值", "ICIR", "样本期数", "多空年化", "多空夏普", "多空回撤"]
        rows4 = [[f"{d['label']} ({d['factor']})", spct(d.get("ic_mean")), num(d.get("ic_ir")), str(d.get("n") or "—"),
                  pct(d.get("ls_cagr")), num(d.get("ls_sharpe")), pct(d.get("ls_maxdd"))] for d in ctx["crypto_4h_factors"]]
        blocks.append({"t": "table", "headers": h4, "rows": rows4})
        blocks.append({"t": "p", "text": ctx.get("crypto_4h_note", "")})

    blocks.append({"t": "h2", "text": "六、黄金（GC=F）· 时序因子与趋势策略"})
    if ctx.get("gold_factors"):
        gh = ["因子", "分类", "时序IC", "高于滚动中位数时持有·年化", "夏普", "最大回撤", "持仓占比"]
        rowsg = [[f"{d['label']} ({d['factor']})", d.get("group", ""), num(d.get("ic_mean"), 3), pct(d.get("cagr")),
                  num(d.get("sharpe")), pct(d.get("maxdd")), pct(d.get("exposure"))] for d in ctx["gold_factors"]]
        blocks.append({"t": "table", "headers": gh, "rows": rowsg})
    blocks.append({"t": "p", "text": "黄金是单一标的，无法做截面排序，因此用“时序 IC + 因子高于自身滚动一年中位数时持有（否则空仓）”评估；"
                                     "另列经典趋势策略：收盘价 > MA20 持有、MA20 > MA60 且收盘 > MA20 持有、20 期动量 > 0 持有。"})
    blocks.append({"t": "table", "headers": STRAT_HEADERS, "rows": _strategy_rows(ctx.get("gold_strategies", []))})

    sig = ctx.get("signals") or {}
    blocks.append({"t": "h2", "text": "七、最新信号"})
    if sig.get("long"):
        blocks.append({"t": "p", "text": f"信号日 {sig.get('date')}，因子：{sig.get('label')}（{sig.get('factor')}，方向已调整为越大越看多）"})
        blocks.append({"t": "ul", "items": [f"做多候选（Top {len(sig['long'])}）：" + "、".join(f"{x['symbol']}（{x['value']:.2f}）" for x in sig["long"])]})
        if sig.get("all"):
            blocks.append({"t": "p", "text": "全部币种因子值：" + "；".join(f"{x['symbol']} {x['value']:.2f}" for x in sig["all"])})
    else:
        blocks.append({"t": "p", "text": "本期数据不足，未生成信号。"})

    blocks.append({"t": "h2", "text": "八、共享记忆库"})
    mem = ctx.get("memory", {})
    blocks.append({"t": "ul", "items": [
        f"本次运行已写入 SQLite 记忆库：`{mem.get('db', 'memory/quant_brain.sqlite')}`（memories id {mem.get('memory_ids', [])}）",
        f"记录内容：因子统计 {mem.get('n_factor_stats', 0)} 条、策略回测 {mem.get('n_backtests', 0)} 条、数据快照 {mem.get('n_datasets', 0)} 条、日报 {mem.get('report_date', date_str)}",
        "查询方式：`python -m qbrain memory list` / `python -m qbrain memory search <关键词>` / `python -m qbrain memory show <id>`",
    ]})

    blocks.append({"t": "h2", "text": "九、方法与数据说明"})
    rows_d = [[k, v.get("interval", ""), v.get("source", ""), str(v.get("rows", "")), f"{v.get('start','')} → {v.get('end','')}"]
              for k, v in ctx.get("data_sources", {}).items()]
    blocks.append({"t": "table", "headers": ["标的", "周期", "数据源", "行数", "范围"], "rows": rows_d})
    blocks.append({"t": "ul", "items": [
        "数据来源均为公开免费接口：Binance 现货 K 线（失败切 Bybit）、Binance 永续资金费率、Yahoo Finance GC=F（失败切 PAXG/USDT）。",
        "收益按“t 期收盘产生信号 → 持有 t+1 期”计算，调仓成本 = Σ|Δ权重| × 单边手续费；不含滑点、资金费率持仓成本、税费与容量约束。",
        "黄金数据为 COMEX 黄金期货 GC=F（现货 XAU/USD 的公开代理）；如需上金所 Au99.99 或 Dukascopy 现货 tick 可扩展 data.py。",
        "回测指标为样本内统计，存在过拟合与幸存者偏差风险，不代表未来收益；本报告仅供研究。",
    ]})
    return blocks


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def _md_escape(s: str) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def blocks_to_markdown(blocks: list[dict], img_prefix: str = "assets") -> str:
    out: list[str] = []
    for b in blocks:
        t = b["t"]
        if t == "h1":
            out.append(f"# {b['text']}\n")
        elif t == "h2":
            out.append(f"\n## {b['text']}\n")
        elif t == "h3":
            out.append(f"\n### {b['text']}\n")
        elif t == "p":
            out.append(b["text"] + "\n")
        elif t == "quote":
            out.append("\n".join("> " + line for line in str(b["text"]).split("\n")) + "\n")
        elif t == "ul":
            out.append("\n".join(f"- {x}" for x in b["items"]) + "\n")
        elif t == "ol":
            out.append("\n".join(f"{i + 1}. {x}" for i, x in enumerate(b["items"])) + "\n")
        elif t == "table":
            heads = b["headers"]
            out.append("| " + " | ".join(heads) + " |")
            out.append("|" + "|".join(["---"] * len(heads)) + "|")
            for row in b["rows"]:
                out.append("| " + " | ".join(_md_escape(c) for c in row) + " |")
            out.append("")
        elif t == "img":
            rel = f"{img_prefix}/{b['path'].name}"
            out.append(f"![{b.get('caption', '')}]({rel})\n")
            if b.get("caption"):
                out.append(f"*{b['caption']}*\n")
    return "\n".join(out)


def _html_table(headers: list[str], rows: list[list[str]]) -> str:
    th = "".join(f"<th>{x}</th>" for x in headers)
    trs = "".join("<tr>" + "".join(f"<td>{x}</td>" for x in r) + "</tr>" for r in rows)
    return f'<div class="tw"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'


def _img_data_uri(path: Path) -> str:
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def blocks_to_html(blocks: list[dict], title: str) -> str:
    from html import escape

    body: list[str] = []
    for b in blocks:
        t = b["t"]
        if t == "h1":
            body.append(f"<h1>{escape(b['text'])}</h1>")
        elif t == "h2":
            body.append(f"<h2>{escape(b['text'])}</h2>")
        elif t == "h3":
            body.append(f"<h3>{escape(b['text'])}</h3>")
        elif t == "p":
            text = escape(b["text"]).replace("`", "")
            body.append(f"<p>{text}</p>")
        elif t == "quote":
            paras = "".join(f"<p>{escape(x)}</p>" for x in str(b["text"]).split("\n") if x.strip())
            body.append(f"<blockquote>{paras}</blockquote>")
        elif t == "ul":
            body.append("<ul>" + "".join(f"<li>{escape(str(x)).replace('`', '')}</li>" for x in b["items"]) + "</ul>")
        elif t == "ol":
            body.append("<ol>" + "".join(f"<li>{escape(str(x)).replace('`', '')}</li>" for x in b["items"]) + "</ol>")
        elif t == "table":
            body.append(_html_table(b["headers"], b["rows"]))
        elif t == "img":
            body.append(f'<figure><img src="{_img_data_uri(b["path"])}" alt="chart"><figcaption>{escape(b.get("caption", ""))}</figcaption></figure>')
    css = """
    :root{--ink:#1c2430;--muted:#667085;--line:#e4e7ec;--bg:#f5f6f8;--card:#fff;--accent:#0f5c4a;}
    *{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.7 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei","PingFang SC",sans-serif;}
    main{max-width:1080px;margin:28px auto 60px;padding:0 18px}
    h1{font-size:26px;margin:0 0 6px;letter-spacing:.5px}
    h2{font-size:19px;margin:34px 0 10px;padding-left:10px;border-left:4px solid var(--accent)}
    p{margin:8px 0}
    blockquote{margin:12px 0;padding:12px 16px;background:var(--card);border:1px solid var(--line);border-left:4px solid #c9a227;border-radius:6px}
    blockquote p{margin:4px 0}
    .tw{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:8px;margin:10px 0}
    table{border-collapse:collapse;width:100%;font-size:13px;white-space:nowrap}
    th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:left}
    th{background:#f0f4f3;color:#344054;font-weight:600}
    tr:last-child td{border-bottom:none}
    figure{margin:16px 0;text-align:center}
    img{max-width:100%;border:1px solid var(--line);border-radius:8px;background:#fff}
    figcaption{color:var(--muted);font-size:12.5px;margin-top:6px}
    code{background:#eef1f4;padding:1px 5px;border-radius:4px;font-size:13px}
    .foot{color:var(--muted);font-size:12px;margin-top:28px;text-align:center}
    """
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title><style>{css}</style></head>
<body><main>{''.join(body)}
<div class="foot">quant-brain · 量化大脑日报 · 仅供研究，不构成投资建议</div></main></body></html>"""


def save_report(ctx: dict) -> dict:
    """生成图表并写出 md / html / latest 副本。返回路径与内容。"""
    date_str = ctx["date"]
    DAILY_REPORT_DIR.mkdir(parents=True, exist_ok=True)
    charts = make_charts(ctx, date_str)
    blocks = build_blocks(ctx, charts)
    md = blocks_to_markdown(blocks)
    md_path = DAILY_REPORT_DIR / f"{date_str}.md"
    md_path.write_text(md, encoding="utf-8")
    html_text = blocks_to_html(blocks, f"量化大脑日报 · {date_str}")
    html_path = DAILY_REPORT_DIR / f"{date_str}.html"
    html_path.write_text(html_text, encoding="utf-8")
    (DAILY_REPORT_DIR.parent / "latest.md").write_text(md, encoding="utf-8")
    (DAILY_REPORT_DIR.parent / "latest.html").write_text(html_text, encoding="utf-8")
    return {"md_path": md_path, "html_path": html_path, "markdown": md, "blocks": blocks}