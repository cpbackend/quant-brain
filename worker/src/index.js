/**
 * quant-brain Worker：把本地/ Actions 产出的“共享记忆库”放到云端，供任意设备查询。
 *
 * 读取（公开）：
 *   GET /                         服务说明
 *   GET /api/latest[?full=1]      最新一期日报（full=1 时带全文 Markdown）
 *   GET /api/reports?limit=7      最近若干期日报元信息
 *   GET /api/memories?q=&kind=&limit=10   搜索/列出文字记忆
 *   GET /api/memory?id=12         单条记忆全文
 *   GET /api/runs?limit=5         最近运行记录
 *   GET /api/factors?market=      最近一次运行的因子统计（market: crypto_daily / crypto_4h / gold_daily）
 *   GET /api/backtests?market=    最近一次运行的回测结果
 *   GET /api/signals              最新一期信号（kind=signal 的最新记忆）
 * 写入（需令牌）：
 *   POST /api/ingest              Authorization: Bearer <INGEST_TOKEN>，body 为 scripts/export_d1.py 的导出 JSON
 */

const CORS = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET,POST,OPTIONS",
  "access-control-allow-headers": "content-type,authorization",
};

function json(data, status = 200) {
  return new Response(JSON.stringify(data, null, 2), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...CORS },
  });
}

const clampInt = (v, def, min, max) => {
  const n = Number.parseInt(v ?? "", 10);
  return Number.isFinite(n) ? Math.min(max, Math.max(min, n)) : def;
};

const nn = (v) => (v === undefined ? null : v);

async function ingest(request, env) {
  const token = env.INGEST_TOKEN;
  if (!token) return json({ ok: false, error: "INGEST_TOKEN 未配置，写入入口已禁用" }, 503);
  const auth = request.headers.get("authorization") || "";
  if (auth !== `Bearer ${token}`) return json({ ok: false, error: "unauthorized" }, 401);

  let body;
  try {
    body = await request.json();
  } catch {
    return json({ ok: false, error: "invalid json" }, 400);
  }
  const db = env.DB;
  const stmts = [];
  const put = (sql, params) => stmts.push(db.prepare(sql).bind(...params.map(nn)));

  if (body.run && body.run.run_id) {
    const r = body.run;
    put(
      `INSERT OR REPLACE INTO runs(run_id, started_at, finished_at, mode, status, summary, meta_json)
       VALUES (?,?,?,?,?,?,?)`,
      [r.run_id, r.started_at, r.finished_at, r.mode, r.status, r.summary, r.meta_json || "{}"]
    );
  }
  if (body.report && body.report.report_date) {
    const p = body.report;
    put(
      `INSERT OR REPLACE INTO reports(report_date, path, title, summary, content, created_at)
       VALUES (?,?,?,?,?,?)`,
      [p.report_date, p.path, p.title, p.summary, p.content, p.created_at]
    );
  }
  for (const m of body.memories || []) {
    put(
      `INSERT OR REPLACE INTO memories(id, created_at, run_id, kind, title, content, tags)
       VALUES (?,?,?,?,?,?,?)`,
      [m.id, m.created_at, m.run_id, m.kind, m.title, m.content, m.tags]
    );
  }
  for (const f of body.factor_stats || []) {
    put(
      `INSERT OR REPLACE INTO factor_stats(run_id, market, factor, label, group_name, direction, n, ic_mean, ic_std,
         ic_ir, ic_win, t_stat, ls_cagr, ls_sharpe, ls_maxdd, ls_turnover)
       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`,
      [f.run_id, f.market, f.factor, f.label, f.group_name, f.direction, f.n, f.ic_mean, f.ic_std,
       f.ic_ir, f.ic_win, f.t_stat, f.ls_cagr, f.ls_sharpe, f.ls_maxdd, f.ls_turnover]
    );
  }
  for (const b of body.backtests || []) {
    put(
      `INSERT OR REPLACE INTO backtests(run_id, market, strategy, label, params, total_return, cagr, ann_vol,
         sharpe, maxdd, calmar, win_rate, turnover, start, "end")
       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`,
      [b.run_id, b.market, b.strategy, b.label, b.params, b.total_return, b.cagr, b.ann_vol,
       b.sharpe, b.maxdd, b.calmar, b.win_rate, b.turnover, b.start, b.end]
    );
  }
  if (!stmts.length) return json({ ok: false, error: "empty payload" }, 400);

  // D1 batch 单次建议 ≤ 100 条，分批提交
  let done = 0;
  for (let i = 0; i < stmts.length; i += 50) {
    await db.batch(stmts.slice(i, i + 50));
    done += Math.min(50, stmts.length - i);
  }
  return json({ ok: true, run_id: body.run?.run_id ?? null, statements: done });
}

async function route(request, env) {
  const url = new URL(request.url);
  const path = url.pathname.replace(/\/+$/, "") || "/";
  const q = url.searchParams;
  const db = env.DB;

  if (path === "/") {
    return json({
      name: "quant-brain-worker",
      description: "黄金 + 加密货币 量化研究共享记忆库（只读 API + 令牌写入）",
      endpoints: [
        "GET /api/latest?full=1", "GET /api/reports?limit=7", "GET /api/memories?q=&kind=&limit=10",
        "GET /api/memory?id=12", "GET /api/runs?limit=5", "GET /api/factors?market=crypto_daily",
        "GET /api/backtests?market=", "GET /api/signals", "POST /api/ingest",
      ],
    });
  }

  if (path === "/api/latest") {
    const row = await db.prepare("SELECT * FROM reports ORDER BY report_date DESC LIMIT 1").first();
    if (!row) return json({ ok: false, error: "no reports yet" }, 404);
    if (q.get("full") !== "1") delete row.content;
    return json({ ok: true, report: row });
  }

  if (path === "/api/reports") {
    const limit = clampInt(q.get("limit"), 7, 1, 60);
    const { results } = await db
      .prepare("SELECT report_date, title, summary, path, created_at FROM reports ORDER BY report_date DESC LIMIT ?")
      .bind(limit).all();
    return json({ ok: true, reports: results });
  }

  if (path === "/api/memories") {
    const limit = clampInt(q.get("limit"), 10, 1, 60);
    const kw = (q.get("q") || "").trim();
    const kind = (q.get("kind") || "").trim();
    const where = [];
    const args = [];
    if (kw) {
      where.push("(title LIKE ? OR content LIKE ? OR tags LIKE ?)");
      args.push(`%${kw}%`, `%${kw}%`, `%${kw}%`);
    }
    if (kind) {
      where.push("kind = ?");
      args.push(kind);
    }
    const sql = `SELECT id, created_at, run_id, kind, title, tags, substr(content, 1, 600) AS snippet
                 FROM memories ${where.length ? "WHERE " + where.join(" AND ") : ""}
                 ORDER BY id DESC LIMIT ?`;
    const { results } = await db.prepare(sql).bind(...args, limit).all();
    return json({ ok: true, count: results.length, memories: results });
  }

  if (path === "/api/memory") {
    const id = clampInt(q.get("id"), 0, 0, Number.MAX_SAFE_INTEGER);
    const row = await db.prepare("SELECT * FROM memories WHERE id = ?").bind(id).first();
    if (!row) return json({ ok: false, error: "not found" }, 404);
    return json({ ok: true, memory: row });
  }

  if (path === "/api/runs") {
    const limit = clampInt(q.get("limit"), 5, 1, 30);
    const { results } = await db
      .prepare("SELECT run_id, started_at, finished_at, mode, status, summary FROM runs ORDER BY started_at DESC LIMIT ?")
      .bind(limit).all();
    return json({ ok: true, runs: results });
  }

  if (path === "/api/factors" || path === "/api/backtests") {
    const latest = await db.prepare("SELECT run_id FROM runs WHERE status='success' ORDER BY started_at DESC LIMIT 1").first();
    if (!latest) return json({ ok: false, error: "no runs yet" }, 404);
    const market = (q.get("market") || "").trim();
    const table = path === "/api/factors" ? "factor_stats" : "backtests";
    const order = path === "/api/factors" ? "ic_ir DESC" : "cagr DESC";
    const sql = `SELECT * FROM ${table} WHERE run_id = ? ${market ? "AND market = ?" : ""} ORDER BY ${order}`;
    const stmt = market ? db.prepare(sql).bind(latest.run_id, market) : db.prepare(sql).bind(latest.run_id);
    const { results } = await stmt.all();
    return json({ ok: true, run_id: latest.run_id, rows: results });
  }

  if (path === "/api/signals") {
    const row = await db.prepare("SELECT * FROM memories WHERE kind = 'signal' ORDER BY id DESC LIMIT 1").first();
    if (!row) return json({ ok: false, error: "no signals yet" }, 404);
    let parsed = null;
    try { parsed = JSON.parse(row.content); } catch { /* 保留原文 */ }
    return json({ ok: true, created_at: row.created_at, title: row.title, signal: parsed, raw: parsed ? undefined : row.content });
  }

  if (path === "/api/ingest") {
    if (request.method !== "POST") return json({ ok: false, error: "method not allowed" }, 405);
    return ingest(request, env);
  }

  return json({ ok: false, error: "not found", path }, 404);
}

export default {
  async fetch(request, env) {
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });
    try {
      const res = await route(request, env);
      Object.entries(CORS).forEach(([k, v]) => res.headers.set(k, v));
      return res;
    } catch (err) {
      return json({ ok: false, error: String(err && err.message ? err.message : err) }, 500);
    }
  },
};