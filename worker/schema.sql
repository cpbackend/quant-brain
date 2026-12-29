-- Cloudflare D1（SQLite 兼容）表结构：与 qbrain/memory.py 的 SQLite 表一致
-- 在 Cloudflare 控制台 D1 的 Console 里粘贴执行，或：npx wrangler d1 execute quant-brain --remote --file=schema.sql

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, started_at TEXT, finished_at TEXT, mode TEXT, status TEXT, summary TEXT, meta_json TEXT
);
CREATE TABLE IF NOT EXISTS reports (
    report_date TEXT PRIMARY KEY, path TEXT, title TEXT, summary TEXT, content TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY, created_at TEXT, run_id TEXT, kind TEXT, title TEXT, content TEXT, tags TEXT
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
CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);
CREATE INDEX IF NOT EXISTS idx_memories_kind ON memories(kind);
CREATE INDEX IF NOT EXISTS idx_factor_stats_factor ON factor_stats(factor);
CREATE INDEX IF NOT EXISTS idx_backtests_strategy ON backtests(strategy);