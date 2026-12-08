// 2026-12-08 判据：课件文字按**会话**存 PUT/GET /v1/web/materials（返工，docs/PLAN-web-notes-materials-20261208.md）。
// 真源码全链路：worker.fetch → 鉴权 / 查码（真 PassCore）→ web-materials.js → 内存 R2；
// 会话账本用真 WebSessions DO（PUT 查账本 / DELETE /v1/web/data 那组要用）。
//   cd server/asr-worker && node --test test-web-materials.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { PassCore } from "./src/passes-core.js";
import { QuotaCore } from "./src/quota-core.js";
import { WebSessions } from "./src/web-session.js";
import { MATERIALS_PER_SESSION, MATERIALS_TEXT_MAX, materialsPrefix } from "./src/web-materials.js";
import { codeHashHex } from "./src/web-session-core.js";

const ORIGIN = "https://web.example.test";
const INSTALL = "0123456789abcdef0123456789abcdef";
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
  idFromName: (n) => n,
  get: () => ({ fetch: async (u, init) => core.handle(new Request(u, init)) }),
});
function webDo(env) {
  const instances = new Map();
  return {
    idFromName: (n) => n,
    get: (n) => {
      if (!instances.has(n)) instances.set(n, new WebSessions({ storage: memStorage() }, env));
      return instances.get(n);
    },
  };
}

function harness() {
  const env = {
    CLIENT_TOKEN: "tok-public", ADMIN_TOKEN: "adm", WEB_ORIGIN: ORIGIN,
    PER_INSTALL: { limit: async () => ({ success: true }) },
    PER_IP: { limit: async () => ({ success: true }) },
    QUOTA: doStub(new QuotaCore(memStorage(), () => T0)),
    PASSES: doStub(new PassCore(memStorage(), () => T0)),
    WEB_DATA: memR2(),
  };
  env.WEB_SESSIONS = webDo(env);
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
  const web = (path, { code, method = "POST", body, install = INSTALL, origin = ORIGIN } = {}) =>
    req(path, {
      method,
      headers: {
        authorization: code ? `Bearer ${code}` : undefined,
        "x-classlive-install": install, origin, "x-classlive-client": "web",
        "content-type": "application/json",
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  const addCode = async (name = "amy") =>
    (await (await send(req("/v1/admin/add", {
      headers: { authorization: "Bearer adm", "content-type": "application/json" },
      body: JSON.stringify({ name }),
    }))).json()).code;
  // 开一节课（course 是账本要的 1–80 字；空课名时界面发占位「未命名」，课后再 PATCH 改）
  const open = async (code, course = "未命名") =>
    (await (await send(web("/v1/web/session", { code, body: { course } }))).json()).session_id;
  const put = (code, sid, name, text) =>
    send(web("/v1/web/materials", { code, method: "PUT", body: { session_id: sid, name, text } }));
  const list = (code, sid) =>
    send(web(`/v1/web/materials?session_id=${sid}`, { code, method: "GET" }));
  const rename = (code, sid, course) =>
    send(web(`/v1/web/session/${sid}`, { code, method: "PATCH", body: { course } }));
  const settle = () => Promise.all(pending.splice(0).map((p) => p.catch(() => {})));
  return { env, send, req, web, addCode, open, put, list, rename, settle };
}

test("M1 空课名占位的会话也能存取；R2 键在 web/<hash>/materials/<sid>/ 下，值带 session_id", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "未命名");        // ① 开课没填真课名
  const r = await h.put(code, sid, "wk1.pdf", "chapter 1 text");
  assert.equal(r.status, 204);
  const hash = await codeHashHex(code, 16);
  const keys = [...h.env.WEB_DATA.map.keys()];
  assert.equal(keys.length, 1);
  assert.match(keys[0], new RegExp(`^web/${hash}/materials/${sid}/[0-9a-f]{16}\\.json$`), "键按会话存");
  assert.equal(JSON.parse(h.env.WEB_DATA.map.get(keys[0])).session_id, sid);
  const got = await (await h.list(code, sid)).json();
  assert.deepEqual(got.files.map((f) => f.name), ["wk1.pdf"]);
  assert.equal(got.files[0].chars, 14);
  assert.ok(got.files[0].at, "记录上传时刻");
});

test("M2 课后改名：课件照在（键里没有课名，随便改都不影响）", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "未命名");
  await h.put(code, sid, "讲义", "第一版");
  assert.equal((await h.rename(code, sid, "微观经济学")).status, 200);   // ② 改名
  await h.put(code, sid, "讲义", "第二版（覆盖）");
  const got = await (await h.list(code, sid)).json();
  assert.equal(got.files.length, 1, "同名同键，覆盖不堆第二个对象");
  assert.equal(got.files[0].chars, "第二版（覆盖）".length, "改名后照样存取、正文是新那份");
});

test("M3 20 万个中文字符能存（≈600 KiB，不撞 256 KiB 那条）；body 超 1 MiB → 413", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const r = await h.put(code, sid, "big.pdf", "中".repeat(MATERIALS_TEXT_MAX));
  assert.equal(r.status, 204, "20 万中文字符在 1 MiB body 上限之内");
  const got = await (await h.list(code, sid)).json();
  assert.equal(got.files[0].chars, MATERIALS_TEXT_MAX);
  // 35 万个中文字符 ≈ 1.05 MiB：先撞本路由自己的 body 上限（text 也超 20 万，都是 413）
  assert.equal((await h.put(code, sid, "huge.pdf", "中".repeat(350001))).status, 413);
  assert.equal((await h.put(code, sid, "over.pdf", "x".repeat(MATERIALS_TEXT_MAX + 1))).status, 413,
    "超 20 万字符照旧 413");
});

test("M4 形状不对 → 400；会话不在 → 404", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  for (const body of [{ name: "a", text: "t" }, { session_id: "nope", name: "a", text: "t" },
  { session_id: sid, name: "", text: "t" }, { session_id: sid, name: "a" },
  { session_id: sid, name: "a", text: 1 }]) {
    const r = await h.send(h.web("/v1/web/materials", { code, method: "PUT", body }));
    assert.equal(r.status, 400, JSON.stringify(body));
  }
  assert.equal((await h.put(code, "s_000000000000", "a", "t")).status, 404, "④ 会话不在 404");   // ④
  assert.equal((await h.list(code, "nope")).status, 400, "GET 的 session_id 形状不对 → 400");
  assert.deepEqual((await (await h.list(code, "s_000000000000")).json()).files, [], "会话不在：GET 不查账本，回空列表");
});

test("M5 一节课最多 30 份：第 31 份 409；覆盖旧的不占新名额；别的会话不受影响", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const sid2 = await h.open(code, "ECON10771");
  for (let i = 1; i <= MATERIALS_PER_SESSION; i++) {
    const r = await h.put(code, sid, `wk${i}.pdf`, `t${i}`);
    assert.equal(r.status, 204, `第 ${i} 份该收`);
  }
  assert.equal((await h.put(code, sid, "wk31.pdf", "t")).status, 409);
  assert.equal((await (await h.put(code, sid, "wk31.pdf", "t")).json()).error, "too_many", "409 带错码");
  assert.equal((await h.put(code, sid, "wk1.pdf", "overwrite")).status, 204, "覆盖已存的不 409");
  assert.equal((await h.put(code, sid2, "wk1.pdf", "t")).status, 204, "别的会话不受影响");
});

test("M6 DELETE /v1/web/data 后课件没了（PUT 410 / R2 前缀删净）", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const hash = await codeHashHex(code, 16);
  await h.put(code, sid, "wk1.pdf", "chapter 1 text");
  assert.ok([...h.env.WEB_DATA.map.keys()].some((k) => k.startsWith(materialsPrefix(hash, sid))));

  const del = await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  assert.equal(del.status, 200);
  await h.settle();
  assert.equal([...h.env.WEB_DATA.map.keys()].filter((k) => k.startsWith(`web/${hash}/`)).length, 0,
    "materials 前缀随 web/<hash>/ 一起删干净");
  assert.equal((await h.put(code, sid, "again.pdf", "t")).status, 410, "删了不再长回来（账本 tombstone）");   // ⑤
});
