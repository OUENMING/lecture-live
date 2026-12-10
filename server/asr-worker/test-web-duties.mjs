// 2026-12-08 判据：网页侧两条新路由（docs/PLAN-web-recap-duties-20261208.md）——
//   PUT /v1/web/session/:id/duties {id, action}（id 必须在本节 summary 的 duties 里；按 id 合并写 duties.json）
//   GET  /v1/web/recap?course=（同码同课名最近一节有 recap.json 的；没有 404 not_ready）
// 鉴权走现有 webRoute 那一族（通行码 + Origin + install + 查码）；全链路真源码 + 内存 R2。
// W3 钉住：DELETE /v1/web/data 之后这些对象一个不剩（前缀 web/<hash>/ 覆盖新对象）。
//   cd server/asr-worker && node --test test-web-duties.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { PassCore } from "./src/passes-core.js";
import { QuotaCore } from "./src/quota-core.js";
import { WebSessions } from "./src/web-session.js";
import { codeHashHex } from "./src/web-session-core.js";

const ORIGIN = "https://web.example.test";
const INSTALL = "0123456789abcdef0123456789abcdef";
const TOKEN = `rn_${"b".repeat(32)}`;
const T0 = Date.UTC(2026, 11, 8, 9);

function memStorage() {
  const m = new Map();
  return {
    get: async (k) => (m.has(k) ? structuredClone(m.get(k)) : undefined),
    put: async (k, v) => { m.set(k, structuredClone(v)); },
    delete: async (k) => { for (const kk of [].concat(k)) m.delete(kk); },
    list: async ({ prefix = "" } = {}) => new Map([...m].filter(([k]) => k.startsWith(prefix))),
  };
}
function memR2() {
  const m = new Map();
  return {
    map: m,
    put: async (k, v) => { m.set(k, String(v)); },
    get: async (k) => (m.has(k) ? { body: m.get(k), text: async () => m.get(k) } : null),
    delete: async (keys) => { for (const k of [].concat(keys)) m.delete(k); },
    list: async ({ prefix = "", limit = 1000 } = {}) =>
      ({ objects: [...m.keys()].filter((k) => k.startsWith(prefix)).sort().map((key) => ({ key })) }),
  };
}
const doStub = (core) => ({
  idFromName: () => 0,
  get: () => ({ fetch: async (u, init) => core.handle(new Request(u, init)) }),
});
const doNS = (Cls, env) => {
  const instances = new Map();
  return {
    idFromName: (n) => n,
    get: (n) => {
      if (!instances.has(n)) instances.set(n, new Cls({ storage: memStorage() }, env));
      return instances.get(n);
    },
  };
};

function harness() {
  const env = {
    CLIENT_TOKEN: "tok-public", ADMIN_TOKEN: "adm", WEB_ORIGIN: ORIGIN, RUNNER_TOKEN: TOKEN,
    PER_INSTALL: { limit: async () => ({ success: true }) },
    PER_IP: { limit: async () => ({ success: true }) },
    QUOTA: doStub(new QuotaCore(memStorage(), () => T0)),
    PASSES: doStub(new PassCore(memStorage(), () => T0)),
    WEB_DATA: memR2(),
  };
  env.WEB_SESSIONS = doNS(WebSessions, env);
  const pending = [];
  const ctx = { waitUntil: (p) => pending.push(p) };
  const send = (req) => worker.fetch(req, env, ctx);
  const req = (path, { method = "POST", headers = {}, body } = {}) => {
    const h = {};
    for (const [k, v] of Object.entries(headers)) if (v !== undefined && v !== null) h[k] = v;
    return new Request(`https://asr.bldcam.page${path}`, {
      method, headers: h, body: method === "GET" || body === undefined ? undefined : body,
    });
  };
  const web = (path, { code, method = "POST", body, origin = ORIGIN, client = "web", install = INSTALL } = {}) =>
    req(path, {
      method,
      headers: {
        authorization: code ? `Bearer ${code}` : undefined,
        "x-classlive-install": install, origin, "x-classlive-client": client,
        "content-type": "application/json",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  const addCode = async (name = "amy") =>
    (await (await send(req("/v1/admin/add", {
      headers: { authorization: "Bearer adm", "content-type": "application/json" },
      body: JSON.stringify({ name }),
    }))).json()).code;
  const open = async (code, course) =>
    (await (await send(web("/v1/web/session", { code, body: { course } }))).json()).session_id;
  const runner = async (path, { method = "PUT", body } = {}) =>
    send(req(path, { method, headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" }, body }));
  const putSummary = async (code, sid, doc) =>
    runner(`/v1/runner/summary?hash=${await codeHashHex(code, 16)}&session_id=${sid}`, { body: JSON.stringify(doc) });
  const putRecap = async (code, sid, doc) =>
    runner(`/v1/runner/recap?hash=${await codeHashHex(code, 16)}&session_id=${sid}`, { body: JSON.stringify(doc) });
  const putDuty = (code, sid, body, opts = {}) =>
    send(web(`/v1/web/session/${sid}/duties`, { code, method: "PUT", body, ...opts }));
  const getRecap = (code, course, opts = {}) =>
    send(web(`/v1/web/recap?course=${encodeURIComponent(course)}`, { code, method: "GET", ...opts }));
  return { env, send, req, web, addCode, open, runner, putSummary, putRecap, putDuty, getRecap };
}

const DUTY = (id, over = {}) => ({
  id, type: "考试", title: "期中下周五", quote: "midterm next Friday", quote_kind: "verbatim",
  date: "2026-12-15", time: "", inferred: true, phrase: "next Friday", undecided: false, ...over,
});

test("W1 PUT duties：id 在本节 summary 里才收；按 id 合并、后写覆盖；鉴权同其它 /v1/web/*", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const hash = await codeHashHex(code, 16);

  // 还没 summary → 404（id 没处对账）
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep" })).status, 404);

  const duties = [DUTY("abc123def456"), DUTY("bbb222ccc333")];
  await h.putSummary(code, sid, { session_id: sid, updated_at: "x", final: false, chapters: [], duties });

  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep" })).status, 204);
  assert.equal((await h.putDuty(code, sid, { id: "bbb222ccc333", action: "ignore" })).status, 204);
  // 后写覆盖：同一条改主意，duties.json 只留最后一份
  assert.equal((await h.putDuty(code, sid, { id: "bbb222ccc333", action: "keep" })).status, 204);
  const raw = await h.env.WEB_DATA.map.get(`web/${hash}/sessions/${sid}/duties.json`);
  const dec = JSON.parse(raw);
  assert.deepEqual(Object.keys(dec).sort(), ["abc123def456", "bbb222ccc333"]);
  assert.equal(dec.abc123def456.action, "keep");
  assert.ok(dec.abc123def456.at, "时间戳在");
  assert.equal(dec.bbb222ccc333.action, "keep", "后写覆盖");

  // id 不在本节 summary 的 duties 里 → 404；形状不对 → 400
  assert.equal((await h.putDuty(code, sid, { id: "fff999fff999", action: "keep" })).status, 404);
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "maybe" })).status, 400);
  assert.equal((await h.putDuty(code, sid, { id: "short", action: "keep" })).status, 400);
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456" })).status, 400);

  // 鉴权那一族：没码 401、桌面 client 403、错 Origin 403
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep" }, { code: null })).status, 401);
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep" }, { client: "macos" })).status, 403);
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep" }, { origin: "https://evil.test" })).status, 403);
});

test("W2 GET recap：同课（去空白不分大小写）最近一节有回顾的；没有 404 not_ready", async () => {
  const h = harness();
  const code = await h.addCode();
  const a1 = await h.open(code, "ECON 10770");
  await h.putRecap(code, a1, { course: "ECON 10770", date: "2026-12-01", stars: ["无数字结论"] });
  const b1 = await h.open(code, "econ10770");       // 本节还没回顾 → 回 a1
  const other = await h.open(code, "SOC10020");

  let r = await h.getRecap(code, "ECON10770");
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), {
    session_id: a1, date: "2026-12-01",
    recap: { course: "ECON 10770", date: "2026-12-01", stars: ["无数字结论"] },
  });

  // 本节出了回顾 → 更近的一节赢
  await h.putRecap(code, b1, { course: "econ10770", date: "2026-12-08", points: [] });
  r = await h.getRecap(code, " econ 10770 ");
  const body = await r.json();
  assert.equal(r.status, 200);
  assert.equal(body.session_id, b1, "最近一节优先");

  // 不同课 / 没回顾的课名 → 404 not_ready
  r = await h.getRecap(code, "SOC10020");
  assert.equal(r.status, 404);
  assert.equal((await r.json()).error, "not_ready");
  r = await h.getRecap(code, "");
  assert.equal(r.status, 404, "没课名不弹回顾（界面侧也不该调）");
});

test("W4 PUT duties 可选 date（2026-12-10）：keep 带合法 YYYY-MM-DD 才收，写 {action, at, date}", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const hash = await codeHashHex(code, 16);
  await h.putSummary(code, sid, { session_id: sid, updated_at: "x", final: false, chapters: [],
    duties: [DUTY("abc123def456", { date: "2026-12-18", alt_date: "2026-12-11" })] });

  // keep + 合法 date → 204；duties.json 里存 {action, at, date}
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep", date: "2026-12-11" })).status, 204);
  const dec = JSON.parse(await h.env.WEB_DATA.map.get(`web/${hash}/sessions/${sid}/duties.json`));
  assert.equal(dec.abc123def456.action, "keep");
  assert.ok(dec.abc123def456.at);
  assert.equal(dec.abc123def456.date, "2026-12-11");

  // 没带 date → 旧形状 {action, at}（没有 date 键）
  await h.putDuty(code, sid, { id: "abc123def456", action: "ignore" });
  const dec2 = JSON.parse(await h.env.WEB_DATA.map.get(`web/${hash}/sessions/${sid}/duties.json`));
  assert.equal(dec2.abc123def456.action, "ignore");
  assert.equal(dec2.abc123def456.date, undefined, "没带就不写 date 键");

  // 非法 date 一律 400 bad_body detail "date"：真实日历没有的那天 / 形状不对 / 非字串 / ignore 带date
  for (const body of [
    { id: "abc123def456", action: "keep", date: "2026-02-30" },   // 2 月没有 30 号
    { id: "abc123def456", action: "keep", date: "2026-13-01" },   // 没有 13 月
    { id: "abc123def456", action: "keep", date: "2026-2-11" },    // 不是 YYYY-MM-DD
    { id: "abc123def456", action: "keep", date: "12/11/2026" },
    { id: "abc123def456", action: "keep", date: 1211 },           // 非字串
    { id: "abc123def456", action: "ignore", date: "2026-12-11" }, // ignore 不许改日期
  ]) {
    const r = await h.putDuty(code, sid, body);
    assert.equal(r.status, 400, JSON.stringify(body));
    assert.equal((await r.json()).detail, "date", JSON.stringify(body));
  }
  // date 空串 / null 当没带，不 400
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep", date: "" })).status, 204);
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep", date: null })).status, 204);
});

test("W3 DELETE /v1/web/data：duties.json / recap.json / summary.json 一个不剩，路由全 404/410", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const hash = await codeHashHex(code, 16);
  await h.putSummary(code, sid, { session_id: sid, updated_at: "x", final: false, chapters: [], duties: [DUTY("abc123def456")] });
  await h.putDuty(code, sid, { id: "abc123def456", action: "keep" });
  await h.putRecap(code, sid, { course: "ECON10770", date: "2026-12-08" });

  const r = await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  assert.equal(r.status, 200);

  // R2 前缀下全没了（duties / recap / summary 都在 web/<hash>/ 里）
  assert.equal([...h.env.WEB_DATA.map.keys()].filter((k) => k.startsWith(`web/${hash}/`)).length, 0);
  // 网页侧：id 没处对账 → 404；回顾 → 404
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep" })).status, 404);
  assert.equal((await h.getRecap(code, "ECON10770")).status, 404);
  // runner 侧：删了不再长回来（410）
  assert.equal((await h.putRecap(code, sid, {})).status, 410);
});
