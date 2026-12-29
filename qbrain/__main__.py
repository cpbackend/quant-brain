"""命令行入口：python -m qbrain <run|memory> …"""
from __future__ import annotations

import argparse
import json
import sys


def _cmd_run(args) -> int:
    from .pipeline import run_daily

    res = run_daily(refresh=args.refresh, with_4h=not args.no_4h, use_llm=not args.no_llm)
    ctx = res["ctx"]
    print("\n---- 摘要 ----")
    print(ctx["narrative"]["text"][:1200])
    print(f"\n报告：{res['md_path']}\n      {res['html_path']}")
    return 0


def _cmd_memory(args) -> int:
    from .memory import MemoryStore

    ms = MemoryStore()
    sub = args.mem_cmd or "list"
    if sub == "list":
        rows = ms.list_memories(limit=args.limit, kind=args.kind)
        for r in rows:
            print(f"#{r['id']} [{r['created_at']}] ({r['kind']}) {r['title']}  tags={r['tags']}")
        if not rows:
            print("记忆库为空，先运行 python -m qbrain run")
    elif sub == "search":
        rows = ms.search_memories(args.query, limit=args.limit)
        for r in rows:
            print(f"#{r['id']} [{r['created_at']}] ({r['kind']}) {r['title']}")
            print("    " + r["content"].replace("\n", " ")[:300])
        if not rows:
            print("没有匹配的记忆")
    elif sub == "show":
        rows = ms.query("SELECT * FROM memories WHERE id=?", (args.id,))
        if not rows:
            print("未找到该记忆"); return 1
        r = rows[0]
        print(f"#{r['id']} [{r['created_at']}] ({r['kind']}) {r['title']}  tags={r['tags']} run={r['run_id']}\n")
        print(r["content"])
    elif sub == "stats":
        counts = {t: ms.query(f"SELECT COUNT(*) AS c FROM {t}")[0]["c"]
                  for t in ("runs", "datasets", "factor_stats", "backtests", "memories", "reports")}
        print(json.dumps(counts, ensure_ascii=False, indent=2))
        runs = ms.query("SELECT run_id, started_at, status, summary FROM runs ORDER BY started_at DESC LIMIT 3")
        for r in runs:
            print(f"- {r['run_id']} {r['status']} {r['started_at']}: {(r['summary'] or '')[:120]}")
    elif sub == "latest":
        rows = ms.latest_reports(limit=1)
        if not rows:
            print("还没有报告"); return 1
        r = rows[0]
        print(f"{r['title']}  ({r['created_at']})  {r['path']}\n摘要：{r['summary']}")
        full = ms.query("SELECT content FROM reports WHERE report_date=?", (r["report_date"],))
        if full and args.full:
            print("\n" + full[0]["content"])
    ms.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="qbrain", description="Quant Brain：黄金 + 加密货币 多因子研究 / 回测 / 共享记忆库")
    sub = p.add_subparsers(dest="cmd")

    pr = sub.add_parser("run", help="运行每日流程：取数→因子→回测→记忆库→日报")
    pr.add_argument("--refresh", action="store_true", help="强制刷新数据缓存")
    pr.add_argument("--no-4h", action="store_true", help="跳过 4 小时周期分析")
    pr.add_argument("--no-llm", action="store_true", help="不调用大模型，强制使用规则模板")
    pr.set_defaults(func=_cmd_run)

    pm = sub.add_parser("memory", help="查询共享记忆库")
    msub = pm.add_subparsers(dest="mem_cmd")
    p1 = msub.add_parser("list", help="列出最近记忆"); p1.add_argument("--limit", type=int, default=20); p1.add_argument("--kind", default=None)
    p2 = msub.add_parser("search", help="关键词搜索记忆"); p2.add_argument("query"); p2.add_argument("--limit", type=int, default=10)
    p3 = msub.add_parser("show", help="查看某条记忆全文"); p3.add_argument("id", type=int)
    msub.add_parser("stats", help="记忆库统计")
    p5 = msub.add_parser("latest", help="最新报告摘要"); p5.add_argument("--full", action="store_true")
    pm.set_defaults(func=_cmd_memory)

    args = p.parse_args(argv)
    if not getattr(args, "func", None):
        p.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())