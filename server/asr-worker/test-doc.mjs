// BLDdoc 三条服务接口 + AI 钱包（2026-12-13）。直接 import 真源码；Passes 用真 PassCore + 内存 storage，R2 是内存替身。
//
//   cd server/asr-worker && node --test test-doc.mjs
//
// 钉住什么：
//   1. 鉴权 fail-closed：没配 DOC_SERVICE_TOKEN / 令牌不对 / 拿通行码当令牌 → 401
//   2. 老码没有 monthly_ai_fen → 回 AI_DEFAULT_FEN（默认 1000），绝不当「不限」；env 配错也回 1000
//   3. usage 只加不减、取整、记进 aim:<月>:<码>.by.doc；fen_left 是整个钱包（含别的产品）剩多少
//   4. 吊销 / 过期 / 不认识的码：check 拒；跨月重新算
//   5. limit 写 monthly_ai_fen（整数 / null=跟随默认），拒「不限」和小数；list 带本月用量；delete 连 aim: 一起删
//   7. 按天的闸（aid:）：当天上限随月剩与剩余天数实时算；fen_left = min(月, 日)；limit 标谁先卡住
//   6. telemetry：写 R2 同网页的键形状，行里带 app:"blddoc"、name 是码名；开关 off 不写
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { PassCore, aiDayCap, aiDayFactor, aiDefaultFen } from "./src/passes-core.js";

const TOKEN = "doc-service-token-0123456789";
const T0 = Date.UTC(2026, 11, 13, 12);

function memStorage() {
  const m = new Map();
  return {
    m,
    get: async (k) => (m.has(k) ? structuredClone(m.get(k)) : undefined),
    put: async (k, v) => {                     // DO 的两种写法：put(k, v) 和 put({k: v, …})
      if (typeof k === "object") for (const [kk, vv] of Object.entries(k)) m.set(kk, structuredClone(vv));
      else m.set(k, structuredClone(v));
    },
    delete: async (k) => { for (const kk of [].concat(k)) m.delete(kk); },
    list: async ({ prefix = "" } = {}) => new Map([...m].filter(([k]) => k.startsWith(prefix)).sort()),
  };
}
function memR2() {
  const m = new Map();
  return { map: m, put: async (k, v) => { m.set(k, typeof v === "string" ? v : await v.text()); } };
}

function harness(envExtra = {}) {
  let now = T0;
  const storage = memStorage();
  // 月度那几条用例不想被「按天」卡住：默认把日系数放大（按天的闸单独一条用例，用真默认值）
  const env = { DOC_SERVICE_TOKEN: TOKEN, WEB_DATA: memR2(), AI_DAY_FACTOR: "40", ...envExtra };
  const core = new PassCore(storage, () => now, env);
  env.PASSES = { idFromName: (n) => n, get: () => ({ fetch: async (u, init) => core.handle(new Request(u, init)) }) };
  const call = async (path, body, auth = `Bearer ${TOKEN}`) => {
    const res = await worker.fetch(new Request(`https://w${path}`, {
      method: "POST", headers: { "content-type": "application/json", ...(auth ? { authorization: auth } : {}) },
      body: typeof body === "string" ? body : JSON.stringify(body),
    }), env, { waitUntil() {} });
    const t = await res.text();
    return { status: res.status, body: t ? JSON.parse(t) : null, headers: res.headers };
  };
  const admin = (path, body) => core.handle(new Request(`https://passes${path}`, { method: "POST", body: JSON.stringify(body) })).then((r) => r.json());
  return { env, storage, core, call, admin, tick: (ms) => { now += ms; } };
}

test("鉴权：没配令牌 / 令牌不对 / 拿通行码当令牌 一律 401", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "alice" });
  assert.equal((await h.call("/v1/doc/check", { code }, "Bearer wrong-token-0000000000")).status, 401);
  assert.equal((await h.call("/v1/doc/check", { code }, `Bearer ${code}`)).status, 401);
  assert.equal((await h.call("/v1/doc/check", { code }, null)).status, 401);
  const bare = harness({ DOC_SERVICE_TOKEN: undefined });
  assert.equal((await bare.call("/v1/doc/check", { code }, "Bearer undefined")).status, 401);
  const short = harness({ DOC_SERVICE_TOKEN: "x" });
  assert.equal((await short.call("/v1/doc/check", { code }, "Bearer x")).status, 401);
});

test("老码没有 monthly_ai_fen：回默认 1000，不是不限；env 可改、配错回 1000", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "old" });
  const rec = h.storage.m.get(`code:${code}`);
  assert.equal("monthly_ai_fen" in rec, false);   // 新发的码也不写这格 = 跟随默认
  const r = await h.call("/v1/doc/check", { code });
  assert.deepEqual(r.body, { ok: true, name: "old", fen_left: 1000, limit: "month", month_fen: 1000, used_fen: 0,
                             day_fen: 2105, day_used_fen: 0 });   // 40 × 1000 ÷ 19 天（12-13 到月底含当天）
  const h2 = harness({ AI_DEFAULT_FEN: "500" });
  const { code: c2 } = await h2.admin("/admin/add", { name: "x" });
  assert.equal((await h2.call("/v1/doc/check", { code: c2 })).body.month_fen, 500);
  for (const bad of ["none", "-5", "abc", ""]) assert.equal(aiDefaultFen({ AI_DEFAULT_FEN: bad }), 1000);
});

test("usage 只加不减、按产品分格、fen_left 是整个钱包", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "bob" });
  let r = await h.call("/v1/doc/usage", { code, fen: 12, pages: 3, ocr_pages: 1, refine_pages: 2, tokens_in: 900, tokens_out: 1100 });
  assert.deepEqual(r.body, { ok: true, fen_left: 988, limit: "month" });
  r = await h.call("/v1/doc/usage", { code, fen: -50, pages: 2.7, tokens_in: "x", product: "ask", evil: 9 });
  assert.equal(r.body.fen_left, 988);              // 负数不退钱；product 由路由定成 doc，改不了
  const a = h.storage.m.get(`aim:2026-12:${code}`);
  assert.deepEqual(a, { fen: 12, by: { doc: { fen: 12, pages: 5, ocr_pages: 1, refine_pages: 2, tokens_in: 900, tokens_out: 1100 } } });
  // 以后的产品（问答）记在同一个钱包：doc 那边看到的剩余也跟着少
  await h.admin("/ai/usage", { code, product: "doc", fen: 0 });
  a.by.ask = { fen: 100 }; a.fen += 100; h.storage.m.set(`aim:2026-12:${code}`, a);
  assert.equal((await h.call("/v1/doc/check", { code })).body.fen_left, 888);
  // 下个月重新算
  h.tick(25 * 86400000);
  assert.equal((await h.call("/v1/doc/check", { code })).body.fen_left, 1000);
});

test("码不能用：check 拒（不认识 404 / 吊销 403），usage 不给不认识的码记账", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "carol" });
  const ghost = "cl-ghost-0123456789abcdef";
  assert.deepEqual((await h.call("/v1/doc/check", { code: ghost })).body, { ok: false, reason: "unknown" });
  assert.equal((await h.call("/v1/doc/check", { code: ghost })).status, 404);
  assert.equal((await h.call("/v1/doc/usage", { code: ghost, fen: 5 })).status, 404);
  await h.admin("/admin/revoke", { code });
  const r = await h.call("/v1/doc/check", { code });
  assert.equal(r.status, 403);
  assert.equal(r.body.reason, "revoked");
  assert.equal((await h.call("/v1/doc/check", "not json")).status, 400);
});

test("limit / list / delete：monthly_ai_fen 整数或 null；list 带本月用量；delete 连钱包一起删", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "dave" });
  assert.match((await h.admin("/admin/limit", { code, monthly_ai_fen: "none" })).error, /非负整数/);
  assert.match((await h.admin("/admin/limit", { code, monthly_ai_fen: 2.5 })).error, /非负整数/);
  assert.equal((await h.admin("/admin/limit", { code, monthly_ai_fen: 3000 })).monthly_ai_fen, 3000);
  await h.call("/v1/doc/usage", { code, fen: 40, pages: 10 });
  let row = (await h.admin("/admin/list", {})).codes.find((c) => c.code === code);
  assert.equal(row.monthly_ai_fen, 3000);
  assert.equal(row.ai_fen_own, 3000);
  assert.equal(row.ai_used_fen, 40);
  assert.equal(row.ai_by.doc.pages, 10);
  await h.admin("/admin/limit", { code, monthly_ai_fen: null });    // 回到跟随默认
  row = (await h.admin("/admin/list", {})).codes.find((c) => c.code === code);
  assert.equal(row.monthly_ai_fen, 1000);
  assert.equal(row.ai_fen_own, null);
  // 只改别的限额不碰钱包
  await h.admin("/admin/limit", { code, monthly_ai_fen: 700 });
  await h.admin("/admin/limit", { code, daily_tokens: 5 });
  assert.equal(h.storage.m.get(`code:${code}`).monthly_ai_fen, 700);
  const del = await h.admin("/admin/delete", { code, yes: true });
  assert.equal(del.ok, true);
  assert.equal([...h.storage.m.keys()].some((k) => k.startsWith("aim:") || k.startsWith("aid:")), false);
});

test("按天的闸：今天上限 = 2 × 今天开始时月剩 ÷ 剩余天数；fen_left 取小的、limit 说是谁；昨天多用今天就少", async () => {
  const h = harness({ AI_DAY_FACTOR: undefined });            // 用真默认 2
  const { code } = await h.admin("/admin/add", { name: "erin" });
  let r = (await h.call("/v1/doc/check", { code })).body;
  assert.equal(r.day_fen, 105);                               // floor(2 × 1000 ÷ 19)
  assert.equal(r.fen_left, 105);
  assert.equal(r.limit, "day");
  r = (await h.call("/v1/doc/usage", { code, fen: 100, pages: 30 })).body;
  assert.deepEqual(r, { ok: true, fen_left: 5, limit: "day" });
  r = (await h.call("/v1/doc/usage", { code, fen: 20 })).body;  // 预留估少了照记：日剩 0，不是负数
  assert.equal(r.fen_left, 0);
  assert.deepEqual(h.storage.m.get(`aid:2026-12-13:${code}`).by.doc.pages, 30);
  assert.equal(h.storage.m.get(`aim:2026-12:${code}`).fen, 120);
  h.tick(86400000);                                           // 第二天：月剩 880、剩 18 天 → floor(2×880/18)=97
  r = (await h.call("/v1/doc/check", { code })).body;
  assert.equal(r.day_fen, 97);
  assert.equal(r.day_used_fen, 0);
  assert.equal(r.fen_left, 97);
  // 月底最后一天：日上限 = 2 × 月剩，但月剩更少 → 月先卡住
  await h.admin("/admin/limit", { code, monthly_ai_fen: 150 });
  h.tick(17 * 86400000);                                      // 12-31
  r = (await h.call("/v1/doc/check", { code })).body;
  assert.equal(r.fen_left, 30);
  assert.equal(r.limit, "month");
  for (const bad of ["0.5", "abc", "-1"]) assert.equal(aiDayFactor({ AI_DAY_FACTOR: bad }), 2);
  assert.equal(aiDayCap(1000, 0, Date.UTC(2026, 1, 1), 1), 35);  // 二月 28 天：floor(1000/28)
});

test("telemetry：同网页的 R2 键形状 + app:blddoc；名字不合法记 unknown；开关 off 不写", async () => {
  const h = harness();
  const sid = "doc-20261213-120000-abcdef";
  const r = await h.call("/v1/doc/telemetry", { name: "alice", session_id: sid, app: "evil", events: [{ t: 1, type: "doc_open", app: "x", name: "y" }, { t: 2, type: "page_view" }] });
  assert.equal(r.status, 204);
  const keys = [...h.env.WEB_DATA.map.keys()];
  assert.equal(keys.length, 1);
  assert.match(keys[0], /^telemetry\/\d{4}-\d\d-\d\d\/alice\/doc-20261213-120000-abcdef\/\d+-[0-9a-f]{4}\.ndjson$/);
  const rows = h.env.WEB_DATA.map.get(keys[0]).trim().split("\n").map((l) => JSON.parse(l));
  assert.equal(rows.length, 2);
  assert.equal(rows[0].app, "blddoc");             // 客户端写的 app / name 被服务端盖掉
  assert.equal(rows[0].name, "alice");
  assert.equal(rows[0].session_id, sid);
  await h.call("/v1/doc/telemetry", { name: "Bad Name!", session_id: "zzz", events: [] });
  assert.ok([...h.env.WEB_DATA.map.keys()].some((k) => /^telemetry\/[\d-]+\/unknown\/nosession\//.test(k)));
  assert.equal((await h.call("/v1/doc/telemetry", { name: "a", events: "no" })).status, 400);
  assert.equal((await h.call("/v1/doc/telemetry", { name: "a", events: Array(501).fill({}) })).status, 413);
  const off = harness({ WEB_TELEMETRY: "off" });
  const o = await off.call("/v1/doc/telemetry", { name: "a", events: [{}] });
  assert.equal(o.status, 204);
  assert.equal(o.headers.get("x-cl-telemetry"), "off");
  assert.equal(off.env.WEB_DATA.map.size, 0);
  assert.equal((await off.call("/v1/doc/telemetry", { name: "a", events: [{}] }, "Bearer nope-nope-nope-nope")).status, 401);
});

// ---- 浏览器阅读遥测 /v1/doc/client-telemetry（总筹 12-14：不走 checkPassInfo，不占设备名额、不看额度）----
const SID = "doc-20261214-010000-abcdef";
const tel = (h, code, body = { session_id: SID, events: [{ t: 1, type: "page_dwell", page: 3, ms: 30000 }] }) =>
  h.call("/v1/doc/client-telemetry", body, `Bearer ${code}`);

test("client-telemetry：码在、额度为 0 → 204 照写；不新增任何设备键；行带 app:blddoc + 码名", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "erin" });
  await h.admin("/admin/limit", { code, monthly_ai_fen: 0 });
  const before = [...h.storage.m.keys()].filter((k) => k.startsWith("dev"));
  const r = await tel(h, code);
  assert.equal(r.status, 204);
  assert.deepEqual([...h.storage.m.keys()].filter((k) => k.startsWith("dev")), before);
  const keys = [...h.env.WEB_DATA.map.keys()];
  assert.equal(keys.length, 1);
  assert.match(keys[0], /^telemetry\/[\d-]+\/erin\/doc-20261214-010000-abcdef\//);
  const row = JSON.parse(h.env.WEB_DATA.map.get(keys[0]).trim().split("\n")[0]);
  assert.equal(row.app, "blddoc");
  assert.equal(row.name, "erin");
});

test("client-telemetry：吊销 403、过期 403、不认识 401、码形不对 401；DOC_SERVICE_TOKEN 在这里不认", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "fay" });
  await h.admin("/admin/revoke", { code });
  assert.equal((await tel(h, code)).status, 403);
  assert.equal((await tel(h, "cl-nobody-0123456789abcdef")).status, 401);
  assert.equal((await tel(h, "garbage")).status, 401);
  assert.equal((await h.call("/v1/doc/client-telemetry", { session_id: SID, events: [] })).status, 401);   // 服务令牌
  const { code: c2 } = await h.admin("/admin/add", { name: "gus", days: 1 });
  h.tick(3 * 86400e3);
  assert.equal((await tel(h, c2)).status, 403);
  assert.equal(h.env.WEB_DATA.map.size, 0);
});

test("client-telemetry：每码每分钟 ≤6 批，第 7 批 429，下一分钟恢复；会话号只认 doc-", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "hal" });
  for (let i = 0; i < 6; i++) assert.equal((await tel(h, code)).status, 204);
  assert.equal((await tel(h, code)).status, 429);
  h.tick(60e3);
  assert.equal((await tel(h, code)).status, 204);
  assert.equal((await tel(h, code, { session_id: "web-20261214-010000-abcdef", events: [] })).status, 400);
  assert.equal((await tel(h, code, { session_id: SID, events: "x" })).status, 400);
});

test("client-telemetry：开关 off → 204 + x-cl-telemetry: off、不写", async () => {
  const h = harness({ WEB_TELEMETRY: "off" });
  const { code } = await h.admin("/admin/add", { name: "ivy" });
  const r = await tel(h, code);
  assert.equal(r.status, 204);
  assert.equal(r.headers.get("x-cl-telemetry"), "off");
  assert.equal(h.env.WEB_DATA.map.size, 0);
});

test("check + login:true 过 Turnstile：坏 token 403 turnstile；不带 login 照常；没配 secret 放行", async () => {
  const h = harness({ TURNSTILE_SECRET: "real-secret-not-a-test-key" });
  const { code } = await h.admin("/admin/add", { name: "jo" });
  const real = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async () => { calls++; return new Response(JSON.stringify({ success: false, "error-codes": ["invalid-input-response"] })); };
  try {
    const bad = await h.call("/v1/doc/check", { code, login: true, turnstile: "bad-token", ip: "1.2.3.4" });
    assert.equal(bad.status, 403);
    assert.equal(bad.body.reason, "turnstile");
    assert.equal(bad.body.detail, "rejected");
    assert.equal(calls, 1);
    const none = await h.call("/v1/doc/check", { code, login: true });
    assert.equal(none.status, 403);
    assert.equal(none.body.detail, "missing");
    const plain = await h.call("/v1/doc/check", { code });          // 后端定期查额度：不过人机验证
    assert.equal(plain.status, 200);
    assert.equal(plain.body.ok, true);
    assert.equal(calls, 1);
  } finally { globalThis.fetch = real; }
  const off = harness();
  const { code: c2 } = await off.admin("/admin/add", { name: "kai" });
  const r = await off.call("/v1/doc/check", { code: c2, login: true });
  assert.equal(r.status, 200);
  assert.equal(r.body.ok, true);
});

test("client-telemetry 的 CORS：WEB_ORIGIN 预检放行、回包带 allow-origin 与 expose x-cl-telemetry；别的来源不放", async () => {
  const env = { WEB_ORIGIN: "https://class.bldcam.page" };
  const pre = await worker.fetch(new Request("https://w/v1/doc/client-telemetry", { method: "OPTIONS", headers: {
    origin: "https://class.bldcam.page", "access-control-request-method": "POST", "access-control-request-headers": "authorization,content-type" } }), env, {});
  assert.equal(pre.status, 204);
  assert.equal(pre.headers.get("access-control-allow-origin"), "https://class.bldcam.page");
  assert.match(pre.headers.get("access-control-allow-headers").toLowerCase(), /authorization/);
  const h = harness({ WEB_ORIGIN: "https://class.bldcam.page", WEB_TELEMETRY: "off" });
  const { code } = await h.admin("/admin/add", { name: "lu" });
  const res = await worker.fetch(new Request("https://w/v1/doc/client-telemetry", { method: "POST",
    headers: { origin: "https://class.bldcam.page", authorization: `Bearer ${code}`, "content-type": "application/json" },
    body: JSON.stringify({ session_id: SID, events: [] }) }), h.env, { waitUntil() {} });
  assert.equal(res.headers.get("access-control-allow-origin"), "https://class.bldcam.page");
  assert.match(res.headers.get("access-control-expose-headers") || "", /x-cl-telemetry/);
  const evil = await worker.fetch(new Request("https://w/v1/doc/client-telemetry", { method: "OPTIONS", headers: {
    origin: "https://evil.example", "access-control-request-method": "POST" } }), env, {});
  assert.equal(evil.headers.get("access-control-allow-origin"), null);
});
