// 2026-12-09 判据：网页读逐句 GET /v1/web/session/:id/lines?after=&limit=（开课台「下载字幕和翻译」
// 的服务端半边）。复用 runner /v1/runner/lines 的分页读法（fetchLinesPage）；四条硬判据：
//   ① after/limit 两页拼回原样（含 t→t_ms 字段映射、最后一页不带 next_after）
//   ② 别的码 404   ③ DELETE 后 410   ④ 空节 {lines:[]}（没有 next_after）
// 鉴权同其它 /v1/web/*；全链路真源码 + 内存 R2（list 支持 cursor 分页语义）。
//   cd server/asr-worker && node --test test-web-lines.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { PassCore } from "./src/passes-core.js";
import { QuotaCore } from "./src/quota-core.js";
import { WebSessions } from "./src/web-session.js";
import { codeHashHex } from "./src/web-session-core.js";

const ORIGIN = "https://web.example.test";
const INSTALL = "0123456789abcdef0123456789abcdef";

function memStorage() {
  const m = new Map();
  return {
    get: async (k) => (m.has(k) ? structuredClone(m.get(k)) : undefined),
    put: async (k, v) => { m.set(k, structuredClone(v)); },
    delete: async (k) => { for (const kk of [].concat(k)) m.delete(kk); },
    list: async ({ prefix = "" } = {}) => new Map([...m].filter(([k]) => k.startsWith(prefix))),
  };
}
// 内存 R2：list 要有真分页语义（limit / cursor / truncated），lines 那条才测得出翻页。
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
    CLIENT_TOKEN: "tok-public", ADMIN_TOKEN: "adm", WEB_ORIGIN: ORIGIN,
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
  const putLines = (code, sid, lines) =>
    send(web(`/v1/web/session/${sid}/lines`, { code, method: "PUT", body: { lines } }));
  const getLines = (code, sid, qs = "", opts = {}) =>
    send(web(`/v1/web/session/${sid}/lines${qs}`, { code, method: "GET", ...opts }));
  return { env, send, req, web, addCode, open, putLines, getLines };
}

// 第 i 句：t 用 0.5 的倍数，顺带验 t→t_ms 的映射
const L = (i) => ({ seq: i, t: (i - 1) * 0.5, en: `line ${i}`, zh: `第 ${i} 句`, state: "final" });

test("① after/limit 两页拼回原样；t→t_ms 映射；最后一页不带 next_after", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  // 两批 → 两个 R2 批对象（翻页才有的翻）
  assert.equal((await h.putLines(code, sid, [L(1), L(2), L(3), L(4)])).status, 200);
  assert.equal((await h.putLines(code, sid, [L(5), L(6), L(7)])).status, 200);

  const p1 = await h.getLines(code, sid, "?limit=3");
  assert.equal(p1.status, 200);
  const b1 = await p1.json();
  assert.deepEqual(b1, { lines: [
    { seq: 1, en: "line 1", zh: "第 1 句", t_ms: 0 },
    { seq: 2, en: "line 2", zh: "第 2 句", t_ms: 500 },
    { seq: 3, en: "line 3", zh: "第 3 句", t_ms: 1000 },
  ], next_after: 3 });

  const p2 = await h.getLines(code, sid, "?after=3&limit=3");
  const b2 = await p2.json();
  assert.deepEqual(b2.lines.map((x) => x.seq), [4, 5, 6]);
  assert.equal(b2.next_after, 6);

  const p3 = await h.getLines(code, sid, `?after=${b2.next_after}`);
  const b3 = await p3.json();
  assert.deepEqual(b3, { lines: [{ seq: 7, en: "line 7", zh: "第 7 句", t_ms: 3000 }] });

  // 两页拼回原样
  const whole = [...b1.lines, ...b2.lines, ...b3.lines];
  assert.deepEqual(whole, [1, 2, 3, 4, 5, 6, 7].map((i) => ({
    seq: i, en: `line ${i}`, zh: `第 ${i} 句`, t_ms: (i - 1) * 500,
  })));

  // 鉴权那族 + 非法参数
  assert.equal((await h.getLines(null, sid, "", { code: null })).status, 401);
  assert.equal((await h.getLines(code, sid, "", { client: "macos" })).status, 403);
  assert.equal((await h.getLines(code, sid, "?limit=abc")).status, 400);
  assert.equal((await h.getLines(code, sid, "?after=-1")).status, 400);
  assert.equal((await h.getLines(code, sid, "?limit=0")).status, 400);
});

test("② 只能读本码的节：别的码 404", async () => {
  const h = harness();
  const a = await h.addCode("amy");
  const b = await h.addCode("bob");
  const sid = await h.open(a, "ECON10770");
  await h.putLines(a, sid, [L(1)]);
  // B 码下同形状的 id 不存在 → 404（不是 410 也不是空列表）
  assert.equal((await h.getLines(b, sid)).status, 404);
  assert.equal((await h.getLines(a, sid)).status, 200);
});

test("③ DELETE /v1/web/data 后 410（删了不再长回来）", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  await h.putLines(code, sid, [L(1)]);
  assert.equal((await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }))).status, 200);
  assert.equal((await h.getLines(code, sid)).status, 410);
});

test("④ 空节（一句没有）回 {lines:[]}，没有 next_after", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const r = await h.getLines(code, sid);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { lines: [] });
});
