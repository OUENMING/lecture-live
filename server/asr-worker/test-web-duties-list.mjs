// 2026-12-09 判据：开课台两条读接口的服务端半边——
//   GET /v1/web/sessions 每条带 title（= 该节 R2 summary 第一章 title；无 summary / 坏 JSON 都 ""）
//   GET /v1/web/duties?decision=keep|ignore|undecided（缺省 keep、非法 400；扫最近 50 节；
//     按 date 升序、没日期垫底、同日按 session_date；course = 账本当前课名（改过名用新名）；
//     单节读失败跳过；DELETE /v1/web/data 后列表为空）
// 鉴权同其它 /v1/web/*；全链路真源码 + 内存 R2；summary 用 runner 令牌写（PUT /v1/runner/summary）。
//   cd server/asr-worker && node --test test-web-duties-list.mjs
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
    list: async ({ prefix = "", limit = 1000, cursor } = {}) => {
      const all = [...m.keys()].filter((k) => k.startsWith(prefix)).sort();
      const from = cursor ? all.indexOf(cursor) + 1 : 0;
      const page = all.slice(from, from + limit);
      const truncated = from + limit < all.length;
      return { objects: page.map((key) => ({ key })), truncated, cursor: truncated ? page.at(-1) : undefined };
    },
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
    QUOTA: doStub(new QuotaCore(memStorage(), () => Date.UTC(2026, 11, 9))),
    PASSES: doStub(new PassCore(memStorage(), () => Date.UTC(2026, 11, 9))),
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
  const web = (path, { code, method = "POST", body, origin = ORIGIN, client = "web",
    install = INSTALL, tz } = {}) =>
    req(path, {
      method,
      headers: {
        authorization: code ? `Bearer ${code}` : undefined,
        "x-classlive-install": install, origin, "x-classlive-client": client,
        "x-classlive-tz": tz, "content-type": "application/json",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  const addCode = async (name = "amy") =>
    (await (await send(req("/v1/admin/add", {
      headers: { authorization: "Bearer adm", "content-type": "application/json" },
      body: JSON.stringify({ name }),
    }))).json()).code;
  const open = async (code, course, { started_at = "2026-12-08T16:00:00Z", tz = "Asia/Shanghai" } = {}) =>
    (await (await send(web("/v1/web/session", { code, tz, body: { course, started_at } }))).json()).session_id;
  const runner = async (path, { method = "PUT", body } = {}) =>
    send(req(path, { method, headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" }, body }));
  const putSummary = async (code, sid, doc) =>
    runner(`/v1/runner/summary?hash=${await codeHashHex(code, 16)}&session_id=${sid}`, { body: JSON.stringify(doc) });
  const putDuty = (code, sid, body) =>
    send(web(`/v1/web/session/${sid}/duties`, { code, method: "PUT", body }));
  const duties = (code, qs = "", opts = {}) =>
    send(web(`/v1/web/duties${qs}`, { code, method: "GET", ...opts }));
  const sessions = (code) => send(web("/v1/web/sessions", { code, method: "GET" }));
  const rename = (code, sid, course) =>
    send(web(`/v1/web/session/${sid}`, { code, method: "PATCH", body: { course } }));
  return { env, send, req, web, addCode, open, runner, putSummary, putDuty, duties, sessions, rename };
}

const DUTY = (id, over = {}) => ({
  id, type: "作业截止", title: `事 ${id}`, quote: `quote ${id}`, quote_kind: "verbatim",
  date: "", time: "", inferred: false, phrase: "", undecided: false, ...over,
});

test("① GET /v1/web/sessions 每条带 title：有 summary → 第一章 title；无 summary / 坏 JSON → \"\"", async () => {
  const h = harness();
  const code = await h.addCode();
  const s1 = await h.open(code, "ECON10770", { started_at: "2026-12-07T02:00:00Z" });
  const s2 = await h.open(code, "ECON10740", { started_at: "2026-12-08T16:00:00Z" });
  const s3 = await h.open(code, "SOC10020", { started_at: "2026-12-09T16:00:00Z" });
  assert.equal((await h.putSummary(code, s1, {
    session_id: s1, updated_at: "x", final: true,
    chapters: [{ idx: 1, title: "需求的价格弹性", closed: true, summary: "", points: [] }], duties: [],
  })).status, 204);
  // s3 的 summary 直接塞坏 JSON（= 读失败那档）
  const hash = await codeHashHex(code, 16);
  h.env.WEB_DATA.map.set(`web/${hash}/sessions/${s3}/summary.json`, "{broken json");

  const r = await h.sessions(code);
  assert.equal(r.status, 200);
  const body = await r.json();
  const by = Object.fromEntries(body.sessions.map((s) => [s.session_id, s]));
  assert.equal(by[s1].title, "需求的价格弹性");
  assert.equal(by[s2].title, "", "没 summary → \"\"");
  assert.equal(by[s3].title, "", "坏 JSON → \"\"，不报错");
  assert.ok(body.sessions.every((s) => typeof s.title === "string"), "每条都有 title 字段");
  // 鉴权那族
  assert.equal((await h.duties(code, "", { client: "macos" })).status, 403);
  assert.equal((await h.send(h.req("/v1/web/duties", { method: "GET", headers: { origin: ORIGIN } }))).status, 401);
});

test("② GET /v1/web/duties：三种 decision 过滤、排序、改名后用新名、缺省 keep、非法 400", async () => {
  const h = harness();
  const code = await h.addCode();
  const s1 = await h.open(code, "ECON10770", { started_at: "2026-12-07T02:00:00Z" });
  const s2 = await h.open(code, "ECON 10740", { started_at: "2026-12-08T16:00:00Z" });  // → session_date 12-09
  const s3 = await h.open(code, "SOC10020", { started_at: "2026-12-01T00:30:00Z" });     // → session_date 12-01
  // s1：d1 keep（12-15）、d2 没定且没日期
  await h.putSummary(code, s1, { session_id: s1, updated_at: "x", final: false, chapters: [], duties: [
    DUTY("aaa111bbb222", { date: "2026-12-15" }), DUTY("bbb222ccc333", { undecided: true }),
  ] });
  // s2：d3 ignore（12-10）、d4 keep（12-12）
  await h.putSummary(code, s2, { session_id: s2, updated_at: "x", final: false, chapters: [], duties: [
    DUTY("ccc333ddd444", { date: "2026-12-10" }), DUTY("ddd444eee555", { date: "2026-12-12" }),
  ] });
  // s3：d5 keep 没日期、d6 keep（12-12，同日按 session_date 应排在 d4 前）
  await h.putSummary(code, s3, { session_id: s3, updated_at: "x", final: false, chapters: [], duties: [
    DUTY("eee555fff666"), DUTY("fff666aaa111", { date: "2026-12-12" }),
  ] });
  // 改名：s2 课后改课名 → duties 列表里 course 用新名
  assert.equal((await h.rename(code, s2, "微观经济学")).status, 200);
  // 决定（id → 它在哪一节）
  const where = { aaa111bbb222: s1, bbb222ccc333: s1, ccc333ddd444: s2, ddd444eee555: s2,
    eee555fff666: s3, fff666aaa111: s3 };
  for (const [id, action] of [["aaa111bbb222", "keep"], ["ccc333ddd444", "ignore"],
    ["ddd444eee555", "keep"], ["eee555fff666", "keep"], ["fff666aaa111", "keep"]]) {
    assert.equal((await h.putDuty(code, where[id], { id, action })).status, 204);
  }

  // keep（缺省）：按 date 升序、同日按 session_date、没日期垫底
  const keep = (await (await h.duties(code)).json()).duties;
  assert.deepEqual(keep.map((d) => d.id), ["fff666aaa111", "ddd444eee555", "aaa111bbb222", "eee555fff666"]);
  assert.equal(keep.find((d) => d.id === "ddd444eee555").course, "微观经济学", "改名后用新名");
  assert.deepEqual(Object.keys(keep[0]), ["id", "type", "title", "quote", "date",
    "alt_date", "phrase", "undecided", "course", "session_id", "session_date"]);
  assert.equal(keep.find((d) => d.id === "ddd444eee555").session_date, "2026-12-09", "开课日按会话 tz");
  assert.equal(keep.find((d) => d.id === "fff666aaa111").session_date, "2026-12-01");

  // 显式三种
  assert.deepEqual((await (await h.duties(code, "?decision=keep")).json()).duties.map((d) => d.id),
    keep.map((d) => d.id));
  assert.deepEqual((await (await h.duties(code, "?decision=ignore")).json()).duties.map((d) => d.id),
    ["ccc333ddd444"]);
  assert.deepEqual((await (await h.duties(code, "?decision=undecided")).json()).duties.map((d) => d.id),
    ["bbb222ccc333"], "还没定的（= 决定不在 / 没写）");
  // 非法参数 400；别的码看不到
  assert.equal((await h.duties(code, "?decision=maybe")).status, 400);
  const bob = await h.addCode("bob");
  assert.deepEqual((await (await h.duties(bob)).json()).duties, []);
});

test("④ date 改写入口（2026-12-10）：keep 带 date 覆盖 summary 的 date 并重排；alt_date / phrase 透传，老 summary 没有就 空串", async () => {
  const h = harness();
  const code = await h.addCode();
  const s1 = await h.open(code, "ECON10770", { started_at: "2026-12-07T02:00:00Z" });
  const s2 = await h.open(code, "ECON10740", { started_at: "2026-12-08T16:00:00Z" });
  // s1：next Friday 那条（summary 的 date 12-18，alt 12-11）；s2：老形状条目 12-15（没 alt_date / phrase）
  await h.putSummary(code, s1, { session_id: s1, updated_at: "x", final: false, chapters: [], duties: [
    DUTY("aaa111bbb222", { date: "2026-12-18", alt_date: "2026-12-11", phrase: "next Friday", inferred: true }),
  ] });
  await h.putSummary(code, s2, { session_id: s2, updated_at: "x", final: false, chapters: [], duties: [
    DUTY("ccc333ddd444", { date: "2026-12-15" }),
  ] });
  await h.putDuty(code, s1, { id: "aaa111bbb222", action: "keep" });
  await h.putDuty(code, s2, { id: "ccc333ddd444", action: "keep" });

  // 没改日期前：12-15 在 12-18 前；alt_date / phrase 照 summary 给，老条目兑空串
  let rows = (await (await h.duties(code)).json()).duties;
  assert.deepEqual(rows.map((r) => r.id), ["ccc333ddd444", "aaa111bbb222"]);
  assert.equal(rows[1].date, "2026-12-18");
  assert.equal(rows[1].alt_date, "2026-12-11");
  assert.equal(rows[1].phrase, "next Friday");
  assert.equal(rows[0].alt_date, "", "老 summary 没有 alt_date → 空串");
  assert.equal(rows[0].phrase, "", "老 summary 没有 phrase → 空串");

  // 「改成 12 月 11 日」：keep 带 date → 列表用改过的 date 并重排；alt_date 照原样
  assert.equal((await h.putDuty(code, s1, { id: "aaa111bbb222", action: "keep", date: "2026-12-11" })).status, 204);
  rows = (await (await h.duties(code)).json()).duties;
  assert.deepEqual(rows.map((r) => r.id), ["aaa111bbb222", "ccc333ddd444"], "date 用改过的，重排");
  assert.equal(rows[0].date, "2026-12-11");
  assert.equal(rows[0].alt_date, "2026-12-11", "alt_date 照原样返回，不跟着改");
});

test("③ DELETE /v1/web/data 后：duties 列表为空、sessions 也空", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  await h.putSummary(code, sid, { session_id: sid, updated_at: "x", final: false, chapters: [], duties: [
    DUTY("abc123def456", { date: "2026-12-15" })] });
  assert.equal((await h.putDuty(code, sid, { id: "abc123def456", action: "keep" })).status, 204);
  assert.equal((await h.duties(code)).status, 200);
  assert.equal((await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }))).status, 200);
  assert.deepEqual(await (await h.duties(code)).json(), { duties: [] });
  assert.deepEqual((await (await h.sessions(code)).json()).sessions, []);
});
