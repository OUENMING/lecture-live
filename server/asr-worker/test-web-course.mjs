// 按内容认课（2026-12-08，PLAN-web-course-match P2）判据：
//   PUT /v1/web/session/:id/sig（≤ 16 KiB）、GET /v1/web/sigs（最近 50 节）、
//   PUT /v1/web/session/:id/course-meta、PUT /v1/web/course-neg、DELETE /v1/web/data 一并删。
// 直接 import 真源码；DO 用真 WebSessions 类 + 内存 storage / R2，上游一条都不碰。
//
//   cd server/asr-worker && node --test test-web-course.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { PassCore } from "./src/passes-core.js";
import { QuotaCore } from "./src/quota-core.js";
import { WebSessions } from "./src/web-session.js";
import {
  codeHashHex, checkSig, checkCourseMeta, courseNegKey,
  SIG_BODY_MAX, SIG_LIST_LIMIT, SIG_TERMS_MAX,
} from "./src/web-session-core.js";

const ORIGIN = "https://web.example.test";
const INSTALL = "0123456789abcdef0123456789abcdef";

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
    delete: async (keys) => { for (const k of [].concat(keys)) m.delete(k); },
    list: async ({ prefix = "" } = {}) => ({ objects: [...m.keys()].filter((k) => k.startsWith(prefix)).map((key) => ({ key })) }),
  };
}

function webDo(env) {
  const instances = new Map();
  return {
    idFromName: (n) => n,
    get: (n) => {
      if (!instances.has(n)) instances.set(n, new WebSessions({ storage: memStorage() }, env));
      return instances.get(n);
    },
    instances,
  };
}

const doStub = (core) => ({
  idFromName: (n) => n,
  get: () => ({ fetch: async (u, init) => core.handle(new Request(u, init)) }),
});

function harness() {
  const pass = new PassCore(memStorage(), () => Date.now());
  const quota = new QuotaCore(memStorage(), () => Date.now());
  const env = {
    CLIENT_TOKEN: "tok-public", ADMIN_TOKEN: "adm", WEB_ORIGIN: ORIGIN,
    PER_INSTALL: { limit: async () => ({ success: true }) },
    PER_IP: { limit: async () => ({ success: true }) },
    QUOTA: doStub(quota), PASSES: doStub(pass), WEB_DATA: memR2(),
  };
  env.WEB_SESSIONS = webDo(env);
  const pending = [];
  const ctx = { waitUntil: (p) => pending.push(p) };
  const send = (req) => worker.fetch(req, env, ctx);
  const req = (path, { method = "POST", headers = {}, body } = {}) => new Request(`https://asr.bldcam.page${path}`, {
    method, headers, body: method === "GET" || method === "OPTIONS" ? undefined : body,
  });
  const web = (path, { code, method = "POST", body, install = INSTALL, origin = ORIGIN, client = "web" } = {}) =>
    req(path, {
      method,
      headers: {
        authorization: code ? `Bearer ${code}` : undefined,
        "x-classlive-install": install, origin, "x-classlive-client": client, "content-type": "application/json",
      },
      body: body === undefined ? undefined : (typeof body === "string" ? body : JSON.stringify(body)),
    });
  const addCode = async (name = "amy") =>
    (await (await send(req("/v1/admin/add", {
      headers: { authorization: "Bearer adm", "content-type": "application/json" },
      body: JSON.stringify({ name }),
    }))).json()).code;
  const open = async (code, course, started_at) =>
    (await (await send(web("/v1/web/session", { code, body: { course, started_at } }))).json()).session_id;
  const settle = () => Promise.all(pending.splice(0));
  return { env, req, send, web, addCode, open, settle };
}

// ---------- 1. 纯逻辑 ----------
test("C1 纯逻辑：checkSig 形状判据（空签名收、超条数 too_large、坏值 bad_body）", () => {
  assert.deepEqual(checkSig({}), { sig: {} });                    // 没命中池词的节，空签名也收
  assert.deepEqual(checkSig({ curve: 2.5, "real gdp": 1.1 }), { sig: { curve: 2.5, "real gdp": 1.1 } });
  const full = {};
  for (let i = 0; i < SIG_TERMS_MAX; i++) full[`t${i}`] = 1;
  assert.equal(checkSig(full).error, undefined);
  full.overflow = 1;
  assert.equal(checkSig(full).error, "too_large");
  for (const bad of ["x", [], 42, null]) assert.equal(checkSig(bad).error, "bad_body", String(bad));
  assert.equal(checkSig({ ["x".repeat(65)]: 1 }).error, "bad_body");       // 术语太长
  assert.equal(checkSig({ "a\u0000b": 1 }).error, "bad_body");           // 控制字符
  for (const bad of [0, -1, NaN, Infinity, "2", null]) assert.equal(checkSig({ t: bad }).error, "bad_body");
});

test("C2 纯逻辑：checkCourseMeta 只收给出的字段；courseNegKey 与课名同一套归一", () => {
  assert.deepEqual(checkCourseMeta({ course_suggest: [" FE ", "IE3"] }), { meta: { course_suggest: ["FE", "IE3"] } });
  assert.deepEqual(checkCourseMeta({ lecture: " L10.1 " }), { meta: { lecture: "L10.1" } });
  assert.equal(checkCourseMeta({ no_such_field: true }).detail, "empty", "不认识的字段整个忽略——自动归课标记已删，跳过后永不归课");
  assert.equal(checkCourseMeta({ course_suggest: ["a", "b", "c", "d"] }).detail, "course_suggest");
  assert.equal(checkCourseMeta({ course_suggest: [""] }).detail, "course_suggest");
  assert.equal(checkCourseMeta({ lecture: "x".repeat(41) }).detail, "lecture");
  assert.equal(checkCourseMeta({}).detail, "empty");               // 一个字段都不带，这次 PUT 什么都不是
  assert.equal(checkCourseMeta(null).error, "bad_body");
  assert.deepEqual(courseNegKey("s_000000000001", " FE "), { key: "neg:s_000000000001:FE", course: "FE" });
  assert.equal(courseNegKey("s_000000000001", "").error, "bad_body");
});

// ---------- 2. HTTP：签名存取 ----------
test("C3 PUT sig → GET /v1/web/sigs 读回：course / 签名原样；新节在前", async () => {
  const h = harness();
  const code = await h.addCode();
  const older = await h.open(code, "SOC10020", "2026-12-07T09:00:00Z");
  const newer = await h.open(code, "ECON10740", "2026-12-08T09:00:00Z");
  await h.settle();

  const put = await h.send(h.web(`/v1/web/session/${newer}/sig`, { code, method: "PUT", body: { sig: { curve: 2, gdp: 1 } } }));
  assert.equal(put.status, 200);
  assert.deepEqual(await put.json(), { session_id: newer, terms: 2 });

  const got = await (await h.send(h.web("/v1/web/sigs", { code, method: "GET" }))).json();
  assert.deepEqual(got.sigs, [
    { session_id: newer, course: "ECON10740", sig: { curve: 2, gdp: 1 } },
  ], "只有存过签名的节才出现在 /sigs；没签名的 older 不算");
});

test("C4 签名幂等覆盖：同一节再 PUT 换掉旧签名；体积超 16 KiB → 413；超 200 条 → 413", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "FE", "2026-12-08T09:00:00Z");
  await h.settle();
  const put = (sig) => h.send(h.web(`/v1/web/session/${sid}/sig`, { code, method: "PUT", body: { sig } }));

  assert.equal((await put({ old: 1 })).status, 200);
  assert.equal((await put({ brand: 3, new: 2 })).status, 200);
  const got = await (await h.send(h.web("/v1/web/sigs", { code, method: "GET" }))).json();
  assert.deepEqual(got.sigs[0].sig, { brand: 3, new: 2 }, "后写覆盖先写，不合并");

  // 16 KiB 护栏：一条超长术语把重序列化字节数顶过 SIG_BODY_MAX（Content-Length 靠真字节判，不受谎报影响）
  const fat = { big: "x".repeat(SIG_BODY_MAX) };
  assert.equal((await put(fat)).status, 413);
  const many = {};
  for (let i = 0; i <= SIG_TERMS_MAX; i++) many[`t${i}`] = 1;
  assert.equal((await put(many)).status, 413);
  const got2 = await (await h.send(h.web("/v1/web/sigs", { code, method: "GET" }))).json();
  assert.deepEqual(got2.sigs[0].sig, { brand: 3, new: 2 }, "被拒的两次一个字都没写进去");
});

// ---------- 3. HTTP：课元数据 / 否定表 ----------
test("C5 PUT course-meta：只改给出的字段、合并进已有；幂等", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10740", "2026-12-08T09:00:00Z");
  await h.settle();
  const cmeta = (body) => h.send(h.web(`/v1/web/session/${sid}/course-meta`, { code, method: "PUT", body }));

  let r = await cmeta({ course_suggest: ["FE", "IE3"], reason: "不许带的字段整个忽略" });
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { session_id: sid, course_suggest: ["FE", "IE3"] }, "没给的 lecture 不出现在回包");

  r = await cmeta({ lecture: "L10.1" });
  assert.equal(r.status, 200);
  const j = await r.json();
  assert.deepEqual(j.course_suggest, ["FE", "IE3"], "后来那次没带 course_suggest，先设的不被抹掉");
  assert.equal(j.lecture, "L10.1");

  r = await cmeta({ course_suggest: ["FE", "IE3"], lecture: "L10.1" });
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), j, "同内容再 PUT = 同一个回包");

  const got = await (await h.send(h.web("/v1/web/sigs", { code, method: "GET" }))).json();
  assert.equal(got.sigs.length, 0, "没存过签名的节：course-meta 照收，但 /sigs 不回它");

  for (const bad of [{}, { course_suggest: "FE" }, { lecture: "" }]) {
    const rr = await cmeta(bad);
    assert.equal(rr.status, 400, JSON.stringify(bad));
    assert.equal((await rr.json()).error, "bad_body");
  }
});

test("C5b GET /v1/web/sessions 每条带 course_suggest / lecture（2026-12-10，笔记库一键归课）：没设过的是 [] / \"\"", async () => {
  const h = harness();
  const code = await h.addCode();
  const a = await h.open(code, "SOC10020", "2026-12-08T09:00:00Z");
  const b = await h.open(code, "ECON10740", "2026-12-09T09:00:00Z");
  await h.settle();
  const r = await h.send(h.web(`/v1/web/session/${a}/course-meta`, { code, method: "PUT", body: { course_suggest: ["FE", "IE3"], lecture: "L3" } }));
  assert.equal(r.status, 200);
  const got = await (await h.send(h.web("/v1/web/sessions", { code, method: "GET" }))).json();
  const by = Object.fromEntries(got.sessions.map((s) => [s.session_id, s]));
  assert.deepEqual(by[a].course_suggest, ["FE", "IE3"]);
  assert.equal(by[a].lecture, "L3");
  assert.deepEqual(by[b].course_suggest, [], "没设过 → 空数组（字段一定在）");
  assert.equal(by[b].lecture, "");
});

test("C6 PUT course-neg：追加 / 同对幂等 / 坏课名 400 / 别人的节 404", async () => {
  const h = harness();
  const a = await h.addCode("amy");
  const b = await h.addCode("bob");
  const sid = await h.open(a, "FE", "2026-12-08T09:00:00Z");
  await h.settle();
  const neg = (code2, body) => h.send(h.web("/v1/web/course-neg", { code: code2, method: "PUT", body }));

  let r = await neg(a, { session_id: sid, course: " FE " });
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true, course: "FE" });
  r = await neg(a, { session_id: sid, course: "FE" });
  assert.deepEqual(await r.json(), { ok: true, dedupe: true }, "同对再发不重复写");

  const stolen = await neg(b, { session_id: sid, course: "IE3" });
  assert.equal(stolen.status, 404, "别人的码动不了这节");
  const missing = await neg(a, { session_id: "s_00000000dead", course: "IE3" });
  assert.equal(missing.status, 404);

  for (const bad of [{ session_id: sid }, { session_id: sid, course: "" }, { session_id: sid, course: "x".repeat(81) }]) {
    const rr = await neg(a, bad);
    assert.equal(rr.status, 400, JSON.stringify(bad));
    assert.equal((await rr.json()).error, "bad_body");
  }
});

// ---------- 4. 身份 / 删除 ----------
test("C8a /sigs 回包带本码全部否定表（2026-12-09）：按节分组；没点过「不是」的节是空组不在表里", async () => {
  const h = harness();
  const code = await h.addCode();
  const a = await h.open(code, "FE", "2026-12-08T09:00:00Z");
  const b = await h.open(code, "ECON10740", "2026-12-08T10:00:00Z");
  await h.settle();
  const neg = (sid, course) => h.send(h.web("/v1/web/course-neg", { code, method: "PUT", body: { session_id: sid, course } }));
  await neg(a, "IE3");
  await neg(a, "ECON10770");
  await neg(b, "SOC10020");
  const got = await (await h.send(h.web("/v1/web/sigs", { code, method: "GET" }))).json();
  assert.deepEqual(got.negatives, { [a]: ["ECON10770", "IE3"], [b]: ["SOC10020"] },
    "每组按课名字母序（storage list 的键序）；没点过的节不在表里");
  assert.equal(got.sigs.length, 0, "签名与否定表互不管：没存过签名照样回它的否定");
});

test("C7 鉴权同其它 /v1/web/*：缺码 401、非 web 客户端 403、来源不对 403", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "FE", "2026-12-08T09:00:00Z");
  await h.settle();

  assert.equal((await h.send(h.web("/v1/web/sigs", { method: "GET" }))).status, 401);
  assert.equal((await h.send(h.web(`/v1/web/session/${sid}/sig`, { method: "PUT", body: { sig: {} } }))).status, 401);
  assert.equal((await h.send(h.web(`/v1/web/session/${sid}/sig`, { code, client: "desktop", method: "PUT", body: { sig: {} } }))).status, 403);
  assert.equal((await h.send(h.web("/v1/web/sigs", { code, origin: "https://evil.example", method: "GET" }))).status, 403);
});

test("C8 DELETE /v1/web/data：签名 / 课元数据 / 否定表一并删（存储里一个键都不剩）；再 PUT → 410", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "FE", "2026-12-08T09:00:00Z");
  await h.settle();
  await h.send(h.web(`/v1/web/session/${sid}/sig`, { code, method: "PUT", body: { sig: { a: 1 } } }));
  await h.send(h.web(`/v1/web/session/${sid}/course-meta`, { code, method: "PUT", body: { course_suggest: ["IE3"] } }));
  await h.send(h.web("/v1/web/course-neg", { code, method: "PUT", body: { session_id: sid, course: "IE3" } }));

  const hash = await codeHashHex(code, 16);
  const before = h.env.WEB_SESSIONS.instances.get(hash);
  const hadKeys = [...before.ctx.storage.map.keys()].filter((k) => /^(sig|cmeta|neg):/.test(k));
  assert.equal(hadKeys.length, 3, `写入真的落了：${hadKeys.join(" ")}`);

  const del = await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  assert.equal(del.status, 200);
  await h.settle();

  const after = [...h.env.WEB_SESSIONS.instances.get(hash).ctx.storage.map.keys()];
  assert.equal(after.filter((k) => /^(sig|cmeta|neg):/.test(k)).length, 0, "三族键删干净，一个不剩");

  const got = await (await h.send(h.web("/v1/web/sigs", { code, method: "GET" }))).json();
  assert.deepEqual(got, { sigs: [], negatives: {} }, "删后 /sigs 为空，否定表也没了");
  const put = await h.send(h.web(`/v1/web/session/${sid}/sig`, { code, method: "PUT", body: { sig: { a: 1 } } }));
  assert.equal(put.status, 410, "tombstone 窗口内与 GET 同判据");
  assert.equal((await put.json()).error, "session_deleted");
});

test("C9 老路由不变：/v1/web/sigs 只认 GET；sig 路径方法不对 → 404；路径形状不对不进 DO", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "FE", "2026-12-08T09:00:00Z");
  await h.settle();
  assert.equal((await h.send(h.web("/v1/web/sigs", { code, method: "PUT", body: {} }))).status, 404);
  assert.equal((await h.send(h.web(`/v1/web/session/${sid}/sig`, { code, method: "GET" }))).status, 404);
  assert.equal((await h.send(h.web("/v1/web/session/s_NOTHEX/sig", { code, method: "PUT", body: {} }))).status, 404);
});
