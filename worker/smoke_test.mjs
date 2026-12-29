// 零依赖冒烟测试：用假 D1 跑一遍 Worker 的路由与 ingest 写入流程
// 运行：node worker/smoke_test.mjs
import worker from "./src/index.js";

const calls = [];
const stmt = (sql, args = []) => ({
  sql, args,
  bind(...a) { return stmt(sql, a); },
  async all() { calls.push(["all", sql, args]); return { results: [{ ok_mock: 1, sql: sql.slice(0, 60) }] }; },
  async first() { calls.push(["first", sql, args]); return sql.includes("FROM reports") ? { report_date: "2026-12-27", title: "t", content: "全文" } : { run_id: "r1" }; },
});
const env = {
  INGEST_TOKEN: "secret-token",
  DB: {
    prepare: (sql) => stmt(sql),
    batch: async (stmts) => { calls.push(["batch", stmts.length]); return stmts.map(() => ({ success: true })); },
  },
};

let failed = 0;
const check = (name, cond) => { console.log(`${cond ? "PASS" : "FAIL"}  ${name}`); if (!cond) failed++; };

// 1) 只读路由
for (const p of ["/", "/api/latest", "/api/memories?q=eth&kind=signal&limit=3", "/api/memory?id=5",
                 "/api/runs?limit=2", "/api/factors?market=crypto_daily", "/api/backtests", "/api/signals"]) {
  const r = await worker.fetch(new Request(`https://w.test${p}`), env);
  check(`GET ${p} → ${r.status}`, r.status === 200);
  const j = await r.json();
  check(p === "/" ? "  返回服务说明" : "  ok=true", p === "/" ? j.name === "quant-brain-worker" : j.ok === true);
}

// 2) 未知路由
let r = await worker.fetch(new Request("https://w.test/nope"), env);
check("GET /nope → 404", r.status === 404);

// 3) ingest：无令牌 / 错令牌被拒
r = await worker.fetch(new Request("https://w.test/api/ingest", { method: "POST", body: "{}" }), env);
check("POST /api/ingest 无令牌 → 401", r.status === 401);
r = await worker.fetch(new Request("https://w.test/api/ingest", { method: "POST", headers: { authorization: "Bearer wrong" }, body: "{}" }), env);
check("POST /api/ingest 错令牌 → 401", r.status === 401);

// 4) ingest：正确令牌写入（1 run + 1 report + 3 memories + 2 factors + 1 backtest = 8 条语句）
const payload = {
  run: { run_id: "r1", started_at: "2026-12-28 15:00:00", finished_at: "2026-12-28 15:00:10", mode: "daily", status: "success", summary: "s", meta_json: "{}" },
  report: { report_date: "2026-12-27", path: "reports/daily/2026-12-27.md", title: "日报", summary: "s", content: "md", created_at: "2026-12-28 15:00:10" },
  memories: [1, 2, 3].map((i) => ({ id: i, created_at: "t", run_id: "r1", kind: "signal", title: `m${i}`, content: "c", tags: "signal" })),
  factor_stats: [1, 2].map((i) => ({ run_id: "r1", market: "crypto_daily", factor: `f${i}`, label: "L", group_name: "G", direction: 1, n: 100,
    ic_mean: 0.01, ic_std: 0.1, ic_ir: 0.1, ic_win: 0.5, t_stat: 1, ls_cagr: 0.1, ls_sharpe: 0.5, ls_maxdd: -0.2, ls_turnover: 0.3 })),
  backtests: [{ run_id: "r1", market: "crypto_daily", strategy: "s1", label: "L", params: "{}", total_return: 1, cagr: 0.3,
    ann_vol: 0.5, sharpe: 0.6, maxdd: -0.4, calmar: 0.7, win_rate: 0.5, turnover: 0.2, start: "a", end: "b" }],
};
calls.length = 0;
r = await worker.fetch(new Request("https://w.test/api/ingest", {
  method: "POST", headers: { authorization: "Bearer secret-token", "content-type": "application/json" }, body: JSON.stringify(payload),
}), env);
const j = await r.json();
check(`POST /api/ingest → 200, statements=${j.statements}`, r.status === 200 && j.statements === 8);
const nullArgs = calls.filter((c) => c[0] === "batch").length;
check(`D1 batch 调用次数 ≥1 (${nullArgs})`, nullArgs >= 1);

console.log(failed ? `\n${failed} 项失败` : "\n全部通过");
process.exit(failed ? 1 : 0);