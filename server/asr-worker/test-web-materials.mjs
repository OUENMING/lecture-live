// 2026-12-08 判据：课件文字上云 PUT/GET /v1/web/materials（docs/PLAN-web-notes-materials-20261208.md）。
// 真源码全链路：worker.fetch → 鉴权 / 查码（真 PassCore）→ web-materials.js → 内存 R2；
// 会话账本用真 WebSessions DO（DELETE /v1/web/data 那组要用）。
//   cd server/asr-worker && node --test test-web-materials.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { PassCore } from "./src/passes-core.js";
import { QuotaCore } from "./src/quota-core.js";
import { WebSessions } from "./src/web-session.js";
import { MATERIALS_PER_COURSE, MATERIALS_TEXT_MAX, materialsCourseKey } from "./src/web-materials.js";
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

// 内存 R2（同 test-runner-routes 那份：带 get —— materials 的读回 / 409 判重要数对象）。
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
  const put = (code, course, name, text) =>
    send(web("/v1/web/materials", { code, method: "PUT", body: { course, name, text } }));
  const list = (code, course) =>
    send(web(`/v1/web/materials?course=${encodeURIComponent(course)}`, { code, method: "GET" }));
  const settle = () => Promise.all(pending.splice(0).map((p) => p.catch(() => {})));
  return { env, send, req, web, addCode, put, list, settle };
}

test("M1 PUT 一份 → GET 列出 name/chars；R2 键在 web/<hash>/materials/<课名键>/ 下", async () => {
  const h = harness();
  const code = await h.addCode();
  const r = await h.put(code, "ECON10770", "wk1.pdf", "chapter 1 text");
  assert.equal(r.status, 204);
  const hash = await codeHashHex(code, 16);
  const keys = [...h.env.WEB_DATA.map.keys()];
  assert.equal(keys.length, 1);
  assert.match(keys[0], new RegExp(`^web/${hash}/materials/${materialsCourseKey("ECON 10770")}/[0-9a-f]{16}\\.json$`),
    "课名键与 PUT 一致（去空白转大写）");
  const got = await (await h.list(code, "econ10770")).json();
  assert.deepEqual(got.files.map((f) => f.name), ["wk1.pdf"]);
  assert.equal(got.files[0].chars, 14);
  assert.ok(got.files[0].at, "记录上传时刻");
});

test("M2 同名覆盖幂等：再 PUT 同名不占名额、正文换新；自由文字课名也能存取", async () => {
  const h = harness();
  const code = await h.addCode();
  await h.put(code, "微观经济学", "讲义", "第一版");
  await h.put(code, "微观经济学", "讲义", "第二版（覆盖）");
  const got = await (await h.list(code, "微观经济学")).json();
  assert.equal(got.files.length, 1, "同名同键，覆盖不堆第二个对象");
  assert.equal(got.files[0].chars, "第二版（覆盖）".length, "正文是新那份");
});

test("M3 text 超 200 000 字符 → 413 too_large；形状不对 → 400", async () => {
  const h = harness();
  const code = await h.addCode();
  assert.equal((await h.put(code, "ECON10770", "big", "x".repeat(MATERIALS_TEXT_MAX + 1))).status, 413);
  for (const body of [{ course: "", name: "a", text: "t" }, { course: "ECON10770", name: "", text: "t" },
  { course: "ECON10770", name: "a" }, { course: "ECON10770", name: "a", text: 1 }]) {
    const r = await h.send(h.web("/v1/web/materials", { code, method: "PUT", body }));
    assert.equal(r.status, 400, JSON.stringify(body));
  }
});

test("M4 同一门课最多 30 份：第 31 份 409 too_many；覆盖旧的不占新名额", async () => {
  const h = harness();
  const code = await h.addCode();
  for (let i = 1; i <= MATERIALS_PER_COURSE; i++) {
    const r = await h.put(code, "ECON10770", `wk${i}.pdf`, `t${i}`);
    assert.equal(r.status, 204, `第 ${i} 份该收`);
  }
  assert.equal((await h.put(code, "ECON10770", "wk31.pdf", "t")).status, 409);
  const full = await (await h.put(code, "ECON10770", "wk31.pdf", "t")).json();
  assert.equal(full.error, "too_many", "409 带错码");
  assert.equal((await h.put(code, "ECON10770", "wk1.pdf", "overwrite")).status, 204, "覆盖已存的不 409");
  assert.equal((await h.put(code, "ECON10771", "wk1.pdf", "t")).status, 204, "别的课不受影响");
});

test("M5 DELETE /v1/web/data 连 materials 一起删（前缀 web/<hash>/ 覆盖 materials/）", async () => {
  const h = harness();
  const code = await h.addCode();
  const hash = await codeHashHex(code, 16);
  const { session_id } = await (await h.send(
    h.web("/v1/web/session", { code, body: { course: "ECON10770" } }))).json();
  await h.put(code, "ECON10770", "wk1.pdf", "chapter 1 text");
  await h.put(code, "微观经济学", "讲义", "文字");
  assert.ok([...h.env.WEB_DATA.map.keys()].some((k) => k.includes("/materials/")));

  const del = await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  assert.equal(del.status, 200);
  await h.settle();
  assert.equal([...h.env.WEB_DATA.map.keys()].filter((k) => k.startsWith(`web/${hash}/`)).length, 0,
    "materials 前缀随 web/<hash>/ 一起删干净");
  const got = await (await h.list(code, "ECON10770")).json();
  assert.deepEqual(got.files, []);
});
