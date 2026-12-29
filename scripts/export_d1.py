#!/usr/bin/env python
"""把本地 SQLite 记忆库的最新一次运行导出为 Cloudflare Worker / D1 的导入载荷。

用法：
    python scripts/export_d1.py                               # 只导出 exports/d1_ingest.json
    python scripts/export_d1.py --push https://qbrain.xxx.workers.dev --token <INGEST_TOKEN>

导出内容：最近一次成功运行的 runs / 最新 report / 该 run 的 memories、factor_stats、backtests。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from qbrain.config import DB_PATH  # noqa: E402


def _rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def build_payload(db_path: Path, run_id: str | None = None) -> dict:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    # 合并 WAL，保证随后 git 提交的 .sqlite 是完整的
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        pass
    if run_id is None:
        r = conn.execute("SELECT run_id FROM runs WHERE status='success' ORDER BY started_at DESC LIMIT 1").fetchone()
        if r is None:
            raise SystemExit("记忆库里还没有成功完成的运行，先跑 python -m qbrain run")
        run_id = r["run_id"]
    run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if run is None:
        raise SystemExit(f"找不到 run_id={run_id}")
    run = dict(run)
    run.pop("id", None)
    rep = conn.execute("SELECT * FROM reports ORDER BY created_at DESC LIMIT 1").fetchone()
    report = dict(rep) if rep else None
    payload = {
        "run": {"run_id": run["run_id"], "started_at": run.get("started_at"), "finished_at": run.get("finished_at"),
                "mode": run.get("mode"), "status": run.get("status"), "summary": run.get("summary"),
                "meta_json": run.get("meta_json") or "{}"},
        "report": ({"report_date": report["report_date"], "title": report.get("title"), "path": report.get("path"),
                    "summary": report.get("summary"), "content": (report.get("content") or "")[:80000],
                    "created_at": report.get("created_at")} if report else None),
        "memories": [{k: m[k] for k in ("id", "created_at", "run_id", "kind", "title", "content", "tags")}
                     for m in _rows(conn, "SELECT * FROM memories WHERE run_id=? ORDER BY id", (run_id,))],
        "factor_stats": _rows(conn, "SELECT * FROM factor_stats WHERE run_id=?", (run_id,)),
        "backtests": _rows(conn, "SELECT * FROM backtests WHERE run_id=?", (run_id,)),
        "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
    }
    conn.close()
    return payload


def push(payload: dict, url: str, token: str, timeout: int = 60) -> dict:
    import requests

    endpoint = url.rstrip("/") + "/api/ingest"
    r = requests.post(endpoint, json=payload, headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
    r.raise_for_status()
    return r.json()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="导出 / 推送 quant-brain 记忆库到 Cloudflare Worker (D1)")
    ap.add_argument("--db", default=str(DB_PATH), help="SQLite 记忆库路径")
    ap.add_argument("--run-id", default=None, help="指定 run_id，默认取最近一次成功运行")
    ap.add_argument("--out", default=str(ROOT / "exports" / "d1_ingest.json"), help="导出 JSON 路径")
    ap.add_argument("--push", default=None, help="Worker 地址，例如 https://quant-brain.xxx.workers.dev")
    ap.add_argument("--token", default=None, help="Worker 的 INGEST_TOKEN")
    args = ap.parse_args(argv)

    payload = build_payload(Path(args.db), args.run_id)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[export] 已写出 {out}（run={payload['run']['run_id']}，memories={len(payload['memories'])}，"
          f"factor_stats={len(payload['factor_stats'])}，backtests={len(payload['backtests'])}）")
    if args.push:
        if not args.token:
            raise SystemExit("--push 需要同时提供 --token")
        res = push(payload, args.push, args.token)
        print(f"[push] {args.push} → {json.dumps(res, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())