// 2026-12-08 判据：GET /v1/runner/context（docs/PLAN-web-notes-materials-20261208.md）—— runner 出笔记前
// 拉本课术语（个人 + 共享，与上课时同口径）与课件文字。真源码全链路（真 WebSessions / WebTerms /
// WebTermsPool DO + 内存 R2），runner 侧只有 Bearer 鉴权（同 linesRoute）。
//   cd server/asr-worker && node --test test-runner-context.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { PassCore } from "./src/passes-core.js";
import { QuotaCore } from "./src/quota-core.js";
import { WebSessions } from "./src/web-session.js";
import { WebTerms, WebTermsPool } from "./src/web-terms.js";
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
  env.WEB_TERMS = doNS(WebTerms, env);
  env.WEB_TERMS_POOL = doNS(WebTermsPool, env);
  const pending = [];
  const ctx = { waitUntil: (p) => pending.push(p) };
  const send = (req) => worker.fetch(req, env, ctx);
  const req = (path, { method = "POST", headers = {}, body } = {}) => {
    const h = {};
    for (const [k, v] of Object.entries(headers)) if (v !== undefined && v !== null) h[k] = v;
    return new Request(`https://asr.bldcam.page${path}`, {
      method, headers: h, body: method === "GET" || method === "OPTIONS" ? undefined : body,
    });
  };
  const web = (path, { code, method = "POST", body } = {}) =>
    req(path, {
      method,
      headers: {
        authorization: code ? `Bearer ${code}` : undefined,
        "x-classlive-install": INSTALL, origin: ORIGIN, "x-classlive-client": "web",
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
  // runner 侧：Bearer RUNNER_TOKEN，hash = 该码的 codeHashHex
  const context = async (code, sid) => {
    const hash = await codeHashHex(code, 16);
    const r = await send(req(`/v1/runner/context?hash=${hash}&session_id=${sid}`, {
      method: "GET", headers: { authorization: `Bearer ${TOKEN}` },
    }));
    return { status: r.status, body: await r.json().catch(() => ({})) };
  };
  return { env, send, req, web, addCode, open, context };
}

test("C1 个人术语 + 课件文字都回；课名以账本为准（改名后用新名）", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  await h.send(h.web("/v1/web/terms/ECON10770", { code, method: "PUT", body: { text: "price elasticity\nmarginal cost", share: false } }));
  await h.send(h.web("/v1/web/materials", { code, method: "PUT", body: { session_id: sid, name: "wk1.pdf", text: "chapter 1" } }));
  // 课后改名（W18）：课件按 session_id 存 —— 课名怎么改，context 都拿得到这份课件
  await h.send(h.web(`/v1/web/session/${sid}`, { code, method: "PATCH", body: { course: "econ 10770" } }));

  const { status, body } = await h.context(code, sid);
  assert.equal(status, 200);
  assert.equal(body.course, "econ 10770", "课名以会话账本为准（大小写随改名）");
  assert.deepEqual(body.terms.personal, ["price elasticity", "marginal cost"], "个人术语拆行回");
  assert.deepEqual(body.materials, [{ name: "wk1.pdf", text: "chapter 1" }], "课件正文回给 runner（改名后照在）");
});

test("C1b context 的 personal 仍是合并口径（返工 C：/all 拆手写 + auto，这里合回来）", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  await h.send(h.web("/v1/web/terms/ECON10770", { code, method: "PUT", body: { text: "手写词", share: true } }));
  const hash = await codeHashHex(code, 16);
  const r = await h.send(h.req(
    `/v1/runner/session-terms?hash=${hash}&session_id=${sid}`,
    { method: "PUT", headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" },
      body: JSON.stringify({ course: "ECON10770", terms: [{ en: "Auto Word", zh: "自动词" }] }) }));
  assert.equal(r.status, 204);
  const { status, body } = await h.context(code, sid);
  assert.equal(status, 200);
  assert.deepEqual(body.terms.personal, ["手写词", "Auto Word"],
    "runner 预写 glossary 用合并口径：手写在前、auto 补在后（DO /all 已只回手写原文）");
});

test("C2 共享池与上课时同口径：≥2 码写过的词进 shared；自由文字课名不进池", async () => {
  const h = harness();
  const a = await h.addCode("amy");
  const b = await h.addCode("bob");
  const sid = await h.open(a, "ECON10770");
  await h.send(h.web("/v1/web/terms/ECON10770", { code: a, method: "PUT", body: { text: "deadweight loss\nown word", share: true } }));
  await h.send(h.web("/v1/web/terms/ECON10770", { code: b, method: "PUT", body: { text: "Deadweight Loss", share: true } }));

  const { status, body } = await h.context(a, sid);
  assert.equal(status, 200);
  assert.ok(body.terms.shared.includes("Deadweight Loss") || body.terms.shared.includes("deadweight loss"),
    "两枚码写过的词过门槛");
  assert.ok(!body.terms.shared.includes("own word"), "只一枚码写的词不进 shared");
});

test("C3 术语 DO / 共享池没绑：personal / shared 都给空数组，照样 200（fail-soft）", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  await h.send(h.web("/v1/web/materials", { code, method: "PUT", body: { session_id: sid, name: "wk1.pdf", text: "t" } }));
  delete h.env.WEB_TERMS;
  delete h.env.WEB_TERMS_POOL;

  const { status, body } = await h.context(code, sid);
  assert.equal(status, 200, "加分项缺了不拦任务");
  assert.deepEqual(body.terms, { personal: [], shared: [] });
  assert.deepEqual(body.materials.map((m) => m.name), ["wk1.pdf"], "课件不依赖术语 DO");
});

test("C4 会话不在 404 / 已删 410 / token 不对 401（同 linesRoute 的语义）", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const hash = await codeHashHex(code, 16);
  const run = (q, token = TOKEN) =>
    h.send(h.req(`/v1/runner/context?${q}`, { method: "GET", headers: { authorization: `Bearer ${token}` } }));
  assert.equal((await run(`hash=${hash}&session_id=s_000000000000`)).status, 404);
  assert.equal((await run(`hash=${hash}&session_id=${sid}`, "rn_wrong")).status, 401);
  assert.equal((await run(`hash=zz&session_id=${sid}`)).status, 400, "hash 形状不对");
  await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  assert.equal((await run(`hash=${hash}&session_id=${sid}`)).status, 410, "删了不再长回来");
});
