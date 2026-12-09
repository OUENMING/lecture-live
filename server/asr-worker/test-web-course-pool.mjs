// 认课词池（2026-12-09，PLAN-web-course-match「留给页面的三件事」①）判据：
//   GET /v1/web/course-pool 计数口径：共享池每条「码×课」贡献一份（含 seed 层每门课一份）
//   + 本码每门 WebTerms 一份（text∪auto−auto_del）+ 本码每节 sessterms 一份；术语小写折叠空白；
//   df 只回前 5000 条（df 降序再字母序）；DELETE /v1/web/data 后本码 sessterms 那部分消失。
//   cd server/asr-worker && node --test test-web-course-pool.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { PassCore } from "./src/passes-core.js";
import { QuotaCore } from "./src/quota-core.js";
import { WebSessions } from "./src/web-session.js";
import { WebTerms, WebTermsPool } from "./src/web-terms.js";
import { coursePoolDf } from "./src/web-terms-core.js";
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
    put: async (k, v) => { m.set(k, String(v)); },
    get: async (k) => (m.has(k) ? { text: async () => m.get(k) } : null),
    delete: async (keys) => { for (const k of [].concat(keys)) m.delete(k); },
    list: async ({ prefix = "", limit = 1000 } = {}) =>
      ({ objects: [...m.keys()].filter((k) => k.startsWith(prefix)).sort().slice(0, limit).map((key) => ({ key })) }),
  };
}
const doStub = (core) => ({ idFromName: () => 0, get: () => ({ fetch: async (u, i) => core.handle(new Request(u, i)) }) });
const doNS = (Cls, env) => {
  const inst = new Map();
  return { idFromName: (n) => n, get: (n) => (inst.has(n) || inst.set(n, new Cls({ storage: memStorage() }, env)), inst.get(n)), instances: inst };
};

function harness() {
  const env = {
    CLIENT_TOKEN: "tok-public", ADMIN_TOKEN: "adm", WEB_ORIGIN: ORIGIN, RUNNER_TOKEN: TOKEN,
    PER_INSTALL: { limit: async () => ({ success: true }) }, PER_IP: { limit: async () => ({ success: true }) },
    QUOTA: doStub(new QuotaCore(memStorage())), PASSES: doStub(new PassCore(memStorage())),
    WEB_DATA: memR2(),
  };
  env.WEB_SESSIONS = doNS(WebSessions, env);
  env.WEB_TERMS = doNS(WebTerms, env);
  env.WEB_TERMS_POOL = doNS(WebTermsPool, env);
  const pending = [];
  const ctx = { waitUntil: (p) => pending.push(p) };
  const send = (req) => worker.fetch(req, env, ctx);
  const req = (path, { method = "POST", headers = {}, body } = {}) => new Request(`https://asr.bldcam.page${path}`, {
    method, headers, body: method === "GET" ? undefined : body });
  const web = (path, { code, method = "POST", body } = {}) => req(path, { method, body: body === undefined ? undefined : JSON.stringify(body),
    headers: { authorization: `Bearer ${code}`, "x-classlive-install": INSTALL, origin: ORIGIN, "x-classlive-client": "web", "content-type": "application/json" } });
  const addCode = async (name = "amy") =>
    (await (await send(req("/v1/admin/add", { headers: { authorization: "Bearer adm", "content-type": "application/json" },
      body: JSON.stringify({ name }) }))).json()).code;
  const open = async (code, course) => (await (await send(web("/v1/web/session", { code, body: { course } }))).json()).session_id;
  const pool = async (code) => (await (await send(web("/v1/web/course-pool", { code, method: "GET" }))).json());
  return { env, send, req, web, addCode, open, pool, settle: async () => { while (pending.length) await pending.shift().catch?.(() => {}); } };
}

test("P1 三种来源各算一份 + 大小写折叠；本码 WebTerms 只算本码的", async () => {
  const h = harness();
  const amy = await h.addCode("amy");
  const bob = await h.addCode("bob");
  const ha = await codeHashHex(amy, 16);
  // 种子（admin）：每门课一份
  await h.send(h.req("/v1/admin/terms/seed", { headers: { authorization: "Bearer adm", "content-type": "application/json" },
    body: JSON.stringify({ course: "ECON10730", text: "Seed Term" }) }));
  // 共享池：两枚码各一条「码×课」贡献（amy 的 "Game  Theory" 与 bob 的 "game theory" 折叠后同词）
  await h.send(h.web("/v1/web/terms/ECON10770", { code: amy, method: "PUT", body: { text: "Game  Theory", share: true } }));
  await h.send(h.web("/v1/web/terms/ECON10770", { code: bob, method: "PUT", body: { text: "game theory\nBeta", share: true } }));
  // 本码 sessterms：每节一份；有课名时还并进 amy 的 auto 层与池贡献（同一条 share 键，不另算一份）
  const sid = await h.open(amy, "ECON10770");
  const st = await h.send(h.req(`/v1/runner/session-terms?hash=${ha}&session_id=${sid}`, {
    method: "PUT", headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" },
    body: JSON.stringify({ course: "ECON10770", terms: [{ en: "Shutdown Price", zh: "停业价格" }] }) }));
  assert.equal(st.status, 204);
  await h.settle();
  const j = await h.pool(amy);
  // 份：seed 1 + shareAmy 1 + shareBob 1 + amy 个人 ECON10770 1 + amy sessterms 1 = 5
  assert.equal(j.n_docs, 5, `n_docs 按份计，实际 ${JSON.stringify(j)}`);
  assert.equal(j.df["game theory"], 3, "Game  Theory / game theory 折叠成一个词：shareAmy + shareBob + amy 个人");
  assert.equal(j.df["shutdown price"], 2, "只有 amy 写过：池贡献那份被隐私闸挡掉（<2 枚码），剩个人 auto + sessterms");
  assert.equal(j.df["seed term"], 1);
  assert.equal(j.df.beta, undefined, "只有 bob 写过的词不许经词池发给 amy（隐私闸：≥2 枚码才放）");
});

test("P2 DELETE /v1/web/data：本码 sessterms 那部分消失；个人层 / 池贡献不动", async () => {
  const h = harness();
  const amy = await h.addCode("amy");
  const ha = await codeHashHex(amy, 16);
  const sid = await h.open(amy, "未命名");
  const st = await h.send(h.req(`/v1/runner/session-terms?hash=${ha}&session_id=${sid}`, {
    method: "PUT", headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" },
    body: JSON.stringify({ course: "未命名", terms: [{ en: "Solo Term" }] }) }));
  assert.equal(st.status, 204);
  assert.deepEqual(await h.pool(amy), { n_docs: 1, df: { "solo term": 1 } }, "未命名只存 R2，不并任何层");
  await h.send(h.web("/v1/web/data", { code: amy, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  assert.deepEqual(await h.pool(amy), { n_docs: 0, df: {} }, "删后本码的 sessterms 份没了");
});

test("P3 纯逻辑 coursePoolDf：5000 上限（df 降序再字母序）；空集合不计数；base 计数照搬", () => {
  const docs = Array.from({ length: 5001 }, (_, i) => [`t${String(i).padStart(4, "0")}`]);
  docs.push(["keep"], ["keep"], []);
  const j = coursePoolDf({}, docs);
  assert.equal(j.n_docs, 5003, "空集合那一份不计数");
  assert.equal(Object.keys(j.df).length, 5000);
  assert.equal(j.df.keep, 2, "df 高的稳进");
  assert.ok(!("t4999" in j.df) && "t4998" in j.df, "平手里字母序靠后的被截掉（keep 占 1 席，t 带只留 4999 个）");
  const base = coursePoolDf({}, [["a"], ["a"]]);
  assert.deepEqual(coursePoolDf(base, [["b"]]), { n_docs: 3, df: { a: 2, b: 1 } }, "池 DO 那份计数原样并入");
});

test("P4 没绑 WEB_SESSIONS 也照答（词池不碰会话账本）；没绑 WEB_TERMS_POOL → 503", async () => {
  const h = harness();
  const amy = await h.addCode("amy");
  delete h.env.WEB_SESSIONS;
  assert.equal((await h.send(h.web("/v1/web/course-pool", { code: amy, method: "GET" }))).status, 200);
  const saved = h.env.WEB_TERMS_POOL;
  delete h.env.WEB_TERMS_POOL;
  const no = await h.send(h.web("/v1/web/course-pool", { code: amy, method: "GET" }));
  assert.equal(no.status, 503);
  assert.equal((await no.json()).error, "upstream");
  h.env.WEB_TERMS_POOL = saved;
  assert.equal((await h.send(h.web("/v1/web/course-pool", { method: "GET" }))).status, 401, "鉴权同其它 /v1/web/*");
});
