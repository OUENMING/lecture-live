// 2026-12-09 判据（HTTP 全链路）：PUT /v1/runner/session-terms（runner 鉴权同 recap）·
// 无课名只存不并 · PATCH 改课后并入 · POST /v1/web/terms/auto-del · DELETE /v1/web/data 删 sessterms。
// 纯规则在 test-web-terms-auto.mjs、DO 层在 test-web-terms-auto-do.mjs。
//   cd server/asr-worker && node --test test-web-terms-auto-http.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { termKey } from "./src/web-terms-core.js";
import { PassCore } from "./src/passes-core.js";
import { QuotaCore } from "./src/quota-core.js";
import { WebSessions } from "./src/web-session.js";
import { WebTerms, WebTermsPool } from "./src/web-terms.js";
import { codeHashHex } from "./src/web-session-core.js";

const ORIGIN = "https://web.example.test";
const INSTALL = "0123456789abcdef0123456789abcdef";
const TOKEN = `rn_${"b".repeat(32)}`;
const T0 = Date.UTC(2026, 11, 9, 9);

function memStorage() {
  const m = new Map();
  return {
    map: m,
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
    instances,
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
  const drain = async () => { while (pending.length) await pending.shift().catch?.(() => {}); };
  const send = (req) => worker.fetch(req, env, ctx);
  const req = (path, { method = "POST", headers = {}, body } = {}) => {
    const h = {};
    for (const [k, v] of Object.entries(headers)) if (v !== undefined && v !== null) h[k] = v;
    return new Request(`https://asr.bldcam.page${path}`, {
      method, headers: h, body: method === "GET" ? undefined : body,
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
  const runner = (path, { method = "PUT", body } = {}) =>
    req(path, { method, headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body) });
  const addCode = async (name = "amy") =>
    (await (await send(req("/v1/admin/add", {
      headers: { authorization: "Bearer adm", "content-type": "application/json" },
      body: JSON.stringify({ name }),
    }))).json()).code;
  const open = async (code, course) =>
    (await (await send(web("/v1/web/session", { code, body: { course } }))).json()).session_id;
  const sessterms = (code, sid, body) => {
    const base = `/v1/runner/session-terms?hash=${harness.hashes.get(code)}&session_id=${sid}`;
    return send(runner(base, { body }));
  };
  const all = async (code) => (await (await send(web("/v1/web/terms", { code, method: "GET" })))).json();
  return { env, send, req, web, runner, addCode, open, all, drain, sessterms };
}
// code → hash16（runner 路由要它拼键）：测试里自己算好挂上
harness.hashes = new Map();
const hashOf = async (code) => await codeHashHex(code, 16);

test("PUT session-terms：有课名 → 存 R2 + 并入 auto 层 + 进共享池贡献", async () => {
  const h = harness();
  const code = await h.addCode();
  const hash = await hashOf(code);
  harness.hashes.set(code, hash);
  const sid = await h.open(code, "ECON10770");
  const r = await h.sessterms(code, sid, {
    course: "ECON10770", terms: [{ en: "Shutdown Price", zh: "停业价格" }, { en: "边际效用" }],
  });
  assert.equal(r.status, 204);
  const raw = JSON.parse(h.env.WEB_DATA.map.get(`web/${hash}/sessterms/${sid}.json`));
  assert.deepEqual(raw, { course: "ECON10770", terms: [{ en: "Shutdown Price", zh: "停业价格" }, { en: "边际效用" }] });
  const a = await h.all(code);
  assert.equal(a.courses["ECON10770"].text, "", "返工 C：text 只回手写原文（没写过就是空）");
  assert.deepEqual(a.courses["ECON10770"].auto,
    [{ en: "Shutdown Price", zh: "停业价格", n: 1 }, { en: "边际效用", zh: "", n: 1 }]);
  // 共享池贡献：照个人术语同一条路（share:<课号>:<hash>），增量不覆盖
  const poolMap = h.env.WEB_TERMS_POOL.instances.get("terms-pool-v1").storage.map;
  assert.equal(poolMap.get(`share:ECON10770:${hash}`).text, "Shutdown Price\n边际效用");
});

test("无课名（空 / 未命名）→ 只存 R2，不并；改课名后 PATCH 补并（n 不双计）", async () => {
  const h = harness();
  const code = await h.addCode();
  const hash = await hashOf(code);
  harness.hashes.set(code, hash);
  const sid = await h.open(code, "未命名");
  for (const course of ["", "未命名"]) {
    const r = await h.sessterms(code, sid, { course, terms: [{ en: "Deadweight Loss", zh: "无谓损失" }] });
    assert.equal(r.status, 204, JSON.stringify(course));
    assert.ok(h.env.WEB_DATA.map.has(`web/${hash}/sessterms/${sid}.json`), "照存");
  }
  assert.deepEqual((await h.all(code)).courses, {}, "不并进任何课");
  const rr = await h.send(h.web(`/v1/web/session/${sid}`, { code, method: "PATCH", body: { course: "ECON10740" } }));
  assert.equal(rr.status, 200);
  await h.drain();
  const a = await h.all(code);
  assert.deepEqual(a.courses["ECON10740"].auto, [{ en: "Deadweight Loss", zh: "无谓损失", n: 1 }],
    "改名后并进新课名");
  // 同一节重复 PATCH（改名幂等重发）：auto_sids 挡住，n 不双计
  await h.send(h.web(`/v1/web/session/${sid}`, { code, method: "PATCH", body: { course: "ECON10740" } }));
  await h.drain();
  assert.equal((await h.all(code)).courses["ECON10740"].auto[0].n, 1);
});

test("auto-del：删掉自动词 → 不再回来；手写 text 不受影响", async () => {
  const h = harness();
  const code = await h.addCode();
  harness.hashes.set(code, await hashOf(code));
  const sid = await h.open(code, "ECON10770");
  await h.sessterms(code, sid, { course: "ECON10770",
    terms: [{ en: "Shutdown Price", zh: "停业价格" }, { en: "Beta", zh: "贝塔" }] });
  const d = await h.send(h.web("/v1/web/terms/auto-del", { code, body: { course: "ECON10770", en: "beta" } }));
  assert.deepEqual(await d.json(), { course: "ECON10770", deleted: 1 });
  const a = await h.all(code);
  assert.ok(!a.courses["ECON10770"].auto.some((x) => termKey(x.en) === "beta"), "删掉的不再出现在 auto 里");
  // 下一节又抽到同一个词：墓碑挡住，不复活
  const sid2 = await h.open(code, "ECON10770");
  await h.sessterms(code, sid2, { course: "ECON10770", terms: [{ en: "Beta", zh: "新译" }, { en: "Gamma" }] });
  assert.ok(!(await h.all(code)).courses["ECON10770"].auto.some((x) => termKey(x.en) === "beta"));
  // 手写层照旧能写（PUT 行为不变）；text 只有手写词 —— 自动词不会被升格
  await h.send(h.web("/v1/web/terms/ECON10770", { code, method: "PUT", body: { text: "手写词", share: true } }));
  const a2 = await h.all(code);
  assert.equal(a2.courses["ECON10770"].text, "手写词", "自动词不升格进手写 text");
  assert.ok(a2.courses["ECON10770"].auto.some((x) => x.en === "Gamma"), "PUT 不抹 auto 层");
});

// ---- 码级 share 开关管 auto 层（2026-12-09 返工 B：隐私 —— 关了「共享术语」自动词不许进池）----

test("码级 share 关着：auto 只进个人层，不进共享池", async () => {
  const h = harness();
  const code = await h.addCode();
  const hash = await hashOf(code);
  harness.hashes.set(code, hash);
  const sid = await h.open(code, "ECON10770");
  await h.send(h.web("/v1/web/terms/ECON10770", { code, method: "PUT", body: { text: "手写词", share: false } }));
  const r = await h.sessterms(code, sid, { course: "ECON10770", terms: [{ en: "Auto Word", zh: "自动词" }] });
  assert.equal(r.status, 204);
  const poolMap = h.env.WEB_TERMS_POOL.instances.get("terms-pool-v1").storage.map;
  assert.ok(!poolMap.has(`share:ECON10770:${hash}`), "关着 → 这枚码在池里没有贡献");
  const a = await h.all(code);
  assert.ok((a.courses["ECON10770"].auto || []).some((x) => x.en === "Auto Word"), "个人 auto 层照并");
});

test("开→关：PUT share=false 把这枚码在池里的贡献（含 auto 一路加的）整条撤掉", async () => {
  const h = harness();
  const code = await h.addCode();
  const hash = await hashOf(code);
  harness.hashes.set(code, hash);
  const sid = await h.open(code, "ECON10770");
  await h.send(h.web("/v1/web/terms/ECON10770", { code, method: "PUT", body: { text: "手写词", share: true } }));
  const poolMap = h.env.WEB_TERMS_POOL.instances.get("terms-pool-v1").storage.map;
  await h.sessterms(code, sid, { course: "ECON10770", terms: [{ en: "Auto Word" }] });
  assert.equal(poolMap.get(`share:ECON10770:${hash}`).text, "手写词\nAuto Word");
  // 关掉：照手写那条 share=false → text:"" 的口径，整条撤（含 auto 加进去的行）
  await h.send(h.web("/v1/web/terms/ECON10770", { code, method: "PUT", body: { text: "手写词", share: false } }));
  assert.ok(!poolMap.has(`share:ECON10770:${hash}`), "开→关 → 贡献整条撤掉");
});

test("关→开：关着期间来的 auto 不补进池，重开后新来的才进", async () => {
  const h = harness();
  const code = await h.addCode();
  const hash = await hashOf(code);
  harness.hashes.set(code, hash);
  await h.send(h.web("/v1/web/terms/ECON10770", { code, method: "PUT", body: { text: "手写词", share: false } }));
  const poolMap = h.env.WEB_TERMS_POOL.instances.get("terms-pool-v1").storage.map;
  const sid1 = await h.open(code, "ECON10770");
  await h.sessterms(code, sid1, { course: "ECON10770", terms: [{ en: "Closed Word" }] });
  assert.ok(!poolMap.has(`share:ECON10770:${hash}`), "关着时进不了池");
  // 重开：池里从此只有重开**之后**新来的自动词（Closed Word 不补）
  await h.send(h.web("/v1/web/terms/ECON10770", { code, method: "PUT", body: { text: "手写词", share: true } }));
  const sid2 = await h.open(code, "ECON10770");
  await h.sessterms(code, sid2, { course: "ECON10770", terms: [{ en: "Reopened Word" }] });
  assert.equal(poolMap.get(`share:ECON10770:${hash}`).text, "手写词\nReopened Word",
    "重开后新来的 auto 才进，关着期间的 Closed Word 不补");
});

test("bad body / 鉴权 / 课不在：401 · 400 · 413 · 404 一层不漏", async () => {
  const h = harness();
  const code = await h.addCode();
  harness.hashes.set(code, await hashOf(code));
  const sid = await h.open(code, "ECON10770");
  assert.equal((await h.send(h.req(`/v1/runner/session-terms?hash=${harness.hashes.get(code)}&session_id=${sid}`,
    { method: "PUT", headers: { authorization: "Bearer rn_wrong" } }))).status, 401);
  const base = `/v1/runner/session-terms?hash=${harness.hashes.get(code)}&session_id=${sid}`;
  assert.equal((await h.send(h.req(base, { method: "PUT", headers: { authorization: `Bearer ${TOKEN}` } }))).status, 400); // body 空
  assert.equal((await h.send(h.runner(base, { body: { course: "X", terms: [] } }))).status, 400);
  assert.equal((await h.send(h.runner(base, { body: { course: "X", terms: "A" } }))).status, 400);
  assert.equal((await h.send(h.runner(base, {
    body: { course: "X", terms: Array.from({ length: 61 }, (_, i) => ({ en: `t${i}` })) },
  }))).status, 413);
  assert.equal((await h.send(h.runner(
    `/v1/runner/session-terms?hash=${harness.hashes.get(code)}&session_id=s_ffffffffffff`,
    { body: { course: "X", terms: [{ en: "A" }] } }))).status, 404);
});

test("DELETE /v1/web/data：sessterms 一起没了（前缀 web/<hash>/ 覆盖，钉住）", async () => {
  const h = harness();
  const code = await h.addCode();
  const hash = await hashOf(code);
  harness.hashes.set(code, hash);
  const sid = await h.open(code, "未命名");
  await h.sessterms(code, sid, { course: "未命名", terms: [{ en: "A", zh: "甲" }] });
  assert.ok(h.env.WEB_DATA.map.has(`web/${hash}/sessterms/${sid}.json`));
  const r = await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  assert.equal(r.status, 200);
  assert.equal(h.env.WEB_DATA.map.has(`web/${hash}/sessterms/${sid}.json`), false, "sessterms 随前缀删掉");
});
