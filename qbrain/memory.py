"""共享记忆库（SQLite）：每次运行的因子统计、回测记录、报告摘要、文字记忆。

所有分析脚本都通过本模块读写同一个库文件（默认 memory/quant_brain.sqlite），
实现“同一份大脑”：今天的结论能被明天的脚本 / Worker / 大模型取用。
表结构与 Cloudflare D1 兼容，可用 scripts/export_d1.py 导出为 D1 可导入的 SQL。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, started_at TEXT, finished_at TEXT, mode TEXT, status TEXT, summary TEXT, meta_json TEXT
);
CREATE TABLE IF NOT EXISTS datasets (
    run_id TEXT, symbol TEXT, interval TEXT, source TEXT, rows INTEGER, start TEXT, "end" TEXT, last_close REAL, updated_at TEXT,
    PRIMARY KEY (run_id, symbol, interval)
);
CREATE TABLE IF NOT EXISTS factor_stats (
    run_id TEXT, market TEXT, factor TEXT, label TEXT, group_name TEXT, direction INTEGER,
    n INTEGER, ic_mean REAL, ic_std REAL, ic_ir REAL, ic_win REAL, t_stat REAL,
    ls_cagr REAL, ls_sharpe REAL, ls_maxdd REAL, ls_turnover REAL,
    PRIMARY KEY (run_id, market, factor)
);
CREATE TABLE IF NOT EXISTS backtests (
    run_id TEXT, market TEXT, strategy TEXT, label TEXT, params TEXT,
    total_return REAL, cagr REAL, ann_vol REAL, sharpe REAL, maxdd REAL, calmar REAL,
    win_rate REAL, turnover REAL, start TEXT, "end" TEXT,
    PRIMARY KEY (run_id, market, strategy)
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, run_id TEXT, kind TEXT, title TEXT, content TEXT, tags TEXT
);
CREATE TABLE IF NOT EXISTS reports (
    report_date TEXT PRIMARY KEY, path TEXT, title TEXT, summary TEXT, content TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);
CREATE INDEX IF NOT EXISTS idx_factor_stats_factor ON factor_stats(factor);
CREATE INDEX IF NOT EXISTS idx_backtests_strategy ON backtests(strategy);
"""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _f(v):
    try:
        v = float(v)
        return None if pd.isna(v) or v in (float("inf"), float("-inf")) else v
    except (TypeError, ValueError):
        return None


class MemoryStore:
    def __init__(self, db_path: str | Path | None = None):
        self.path = Path(db_path) if db_path else DB_PATH
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    # ---------------- 运行与数据集 ----------------
    def start_run(self, run_id: str, mode: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO runs(run_id, started_at, mode, status) VALUES (?,?,?,?)",
                          (run_id, _now(), mode, "running"))
        self.conn.commit()

    def finish_run(self, run_id: str, status: str, summary: str, meta: dict | None = None) -> None:
        self.conn.execute("UPDATE runs SET finished_at=?, status=?, summary=?, meta_json=? WHERE run_id=?",
                          (_now(), status, summary, json.dumps(meta or {}, ensure_ascii=False), run_id))
        self.conn.commit()

    def save_dataset(self, run_id: str, symbol: str, interval: str, source: str, df: pd.DataFrame) -> None:
        last_close = _f(df["close"].iloc[-1]) if len(df) else None
        self.conn.execute(
            'INSERT OR REPLACE INTO datasets(run_id, symbol, interval, source, rows, start, "end", last_close, updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
            (run_id, symbol, interval, source, int(len(df)), str(df.index.min()), str(df.index.max()), last_close, _now()))
        self.conn.commit()

    # ---------------- 因子 / 回测 ----------------
    def save_factor_stat(self, run_id: str, market: str, factor: str, st: dict, direction: int = 1,
                         ls_metrics: dict | None = None, ls_turnover: float | None = None) -> None:
        meta = st.get("meta", {}) or {}
        m = ls_metrics or {}
        self.conn.execute(
            """INSERT OR REPLACE INTO factor_stats(run_id, market, factor, label, group_name, direction, n, ic_mean, ic_std,
               ic_ir, ic_win, t_stat, ls_cagr, ls_sharpe, ls_maxdd, ls_turnover) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, market, factor, meta.get("label", factor), meta.get("group", ""), int(direction),
             int(st.get("n") or 0), _f(st.get("ic_mean")), _f(st.get("ic_std")), _f(st.get("ic_ir")), _f(st.get("ic_win")),
             _f(st.get("t_stat")), _f(m.get("cagr")), _f(m.get("sharpe")), _f(m.get("maxdd")), _f(ls_turnover)))
        self.conn.commit()

    def save_backtest(self, run_id: str, market: str, strategy: str, label: str, metrics: dict,
                      params: dict | None = None, turnover: float | None = None) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO backtests(run_id, market, strategy, label, params, total_return, cagr, ann_vol, sharpe,
               maxdd, calmar, win_rate, turnover, start, "end") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, market, strategy, label, json.dumps(params or {}, ensure_ascii=False), _f(metrics.get("total_return")),
             _f(metrics.get("cagr")), _f(metrics.get("ann_vol")), _f(metrics.get("sharpe")), _f(metrics.get("maxdd")),
             _f(metrics.get("calmar")), _f(metrics.get("win_rate")), _f(turnover), metrics.get("start"), metrics.get("end")))
        self.conn.commit()

    # ---------------- 文字记忆 ----------------
    def add_memory(self, kind: str, title: str, content: str, tags: str = "", run_id: str | None = None) -> int:
        cur = self.conn.execute("INSERT INTO memories(created_at, run_id, kind, title, content, tags) VALUES (?,?,?,?,?,?)",
                                (_now(), run_id, kind, title, content, tags))
        self.conn.commit()
        return int(cur.lastrowid)

    def list_memories(self, limit: int = 20, kind: str | None = None) -> list[dict]:
        sql = "SELECT * FROM memories"
        args: list = []
        if kind:
            sql += " WHERE kind=?"
            args.append(kind)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def search_memories(self, q: str, limit: int = 10) -> list[dict]:
        like = f"%{q}%"
        rows = self.conn.execute(
            "SELECT * FROM memories WHERE title LIKE ? OR content LIKE ? OR tags LIKE ? ORDER BY id DESC LIMIT ?",
            (like, like, like, limit)).fetchall()
        return [dict(r) for r in rows]

    # ---------------- 报告 ----------------
    def save_report(self, report_date: str, path: str, title: str, summary: str, content: str = "") -> None:
        self.conn.execute("INSERT OR REPLACE INTO reports(report_date, path, title, summary, content, created_at) VALUES (?,?,?,?,?,?)",
                          (report_date, path, title, summary, content, _now()))
        self.conn.commit()

    def latest_reports(self, limit: int = 5) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT report_date, path, title, summary, created_at FROM reports ORDER BY report_date DESC LIMIT ?", (limit,)).fetchall()]

    def query(self, sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def close(self) -> None:
        self.conn.close()