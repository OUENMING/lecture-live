// 昵称判据：`GET / PUT /v1/web/me` + Passes `/ai/nick` + `normalizeNick`（2026-12-14，docs/API-web-v0-20261117.md §3.13）。
// 直接 import 真源码；DO 用真 PassCore / WebSessions + 内存 storage 与内存 R2，上游一条都不碰。
//
//   cd server/asr-worker && node --test test-web-me.mjs
//
// 钉住什么：
//   1. 归一（全角 / 空白 / 不可见字符 / 截长 / 组合 emoji）
//   2. 只动自己那条：A 设了，B 读到的还是自己的；管理端 list 看得到
//   3. 清空 = 删字段；非字符串 / 坏 JSON / 超 1 KiB → 400 / 413；吊销 → 403
//   4. 不占设备名额：读昵称不登记网页设备
//   5. DELETE /v1/web/data 后昵称跟着没了
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { NICK_MAX, PassCore, normalizeNick } from "./src/passes-core.js";
import { QuotaCore } from "./src/quota-core.js";
import { WebSessions } from "./src/web-session.js";

const ORIGIN = "https://web.example.test";
const INSTALL = "0123456789abcdef0123456789abcdef";
const T0 = Date.UTC(2026, 11, 14, 9);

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
    list: async ({ prefix = "", limit = 1000, cursor } = {}) => {
      const all = [...m.keys()].filter((k) => k.startsWith(prefix)).sort();
      const from = cursor ? all.indexOf(cursor) + 1 : 0;
      const page = all.slice(from, from + limit);
      const truncated = from + limit < all.length;
      return { objects: page.map((key) => ({ key })), truncated, cursor: truncated ? page.at(-1) : undefined };
    },
  };
}

function webDo(env) {
  const instances = new Map();
  return {
    idFromName: (n) => n,
    get: (n) => {
      if (!instances.has(n)) {
        const ctx = { storage: memStorage() };
        instances.set(n, new WebSessions(ctx, env));
      }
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
  const now = T0;
  const pass = new PassCore(memStorage(), () => now);
  const quota = new QuotaCore(memStorage(), () => now);
  const env = {
    CLIENT_TOKEN: "tok-public", ADMIN_TOKEN: "adm", WEB_ORIGIN: ORIGIN,
    PER_INSTALL: { limit: async () => ({ success: true }) },
    PER_IP: { limit: async () => ({ success: true }) },
    QUOTA: doStub(quota), PASSES: doStub(pass),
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
  const web = (path, { code, method = "POST", body, install = INSTALL, origin = ORIGIN, client = "web" } = {}) =>
    req(path, {
      method,
      headers: {
        authorization: code ? `Bearer ${code}` : undefined,
        "x-classlive-install": install, origin, "x-classlive-client": client,
        "content-type": "application/json",
      },
      body: body === undefined ? undefined : (typeof body === "string" ? body : JSON.stringify(body)),
    });
  const addCode = async (name = "amy") =>
    (await (await send(req("/v1/admin/add", {
      headers: { authorization: "Bearer adm", "content-type": "application/json" },
      body: JSON.stringify({ name }),
    }))).json()).code;
  const settle = () => Promise.all(pending.splice(0));
  return { env, pass, req, send, web, addCode, settle };
}

const admin = (h, path, body = {}) =>
  h.send(h.req(path, { headers: { authorization: "Bearer adm", "content-type": "application/json" }, body: JSON.stringify(body) }));
const getNick = async (h, code) => h.send(h.web("/v1/web/me", { code, method: "GET" }));
const putNick = (h, code, body) => h.send(h.web("/v1/web/me", { code, method: "PUT", body }));

test("N1 归一：全角、空白、不可见字符、截长、组合 emoji", () => {
  assert.equal(normalizeNick("ＡＢＣ"), "ABC");
  assert.equal(normalizeNick("  小\u3000明  "), "小 明");
  assert.equal(normalizeNick("a\u202Eb\u2066c\u200Bd\uFEFFe"), "abcde");
  assert.equal(normalizeNick("x\ty\nz"), "x y z");
  assert.equal(normalizeNick("🍍菠萝"), "🍍菠萝");
  assert.equal(normalizeNick("👨\u200d👩\u200d👧"), "👨\u200d👩\u200d👧");
  assert.equal(normalizeNick("一".repeat(NICK_MAX + 1)), "一".repeat(NICK_MAX));
  assert.equal(normalizeNick("a".repeat(NICK_MAX - 1) + " b"), "a".repeat(NICK_MAX - 1));   // 截完再去尾空格
  assert.equal(normalizeNick("   "), "");
  assert.equal(normalizeNick("a\u2028b\u2029c"), "a b c");                          // 行 / 段分隔符也当空格
  assert.equal(normalizeNick("a".repeat(NICK_MAX - 1) + "👨\u200d👩"), "a".repeat(NICK_MAX - 1) + "👨"); // 截在 ZWJ 上不留尾巴
});

test("N2 读写只动自己的那条；管理端 list 带着昵称", async () => {
  const h = harness();
  const a = await h.addCode("amy");
  const b = await h.addCode("bob");
  let r = await getNick(h, a);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { nick: null });
  r = await putNick(h, a, { nick: "  小明  " });
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { nick: "小明" });
  assert.deepEqual(await (await getNick(h, a)).json(), { nick: "小明" });
  assert.deepEqual(await (await getNick(h, b)).json(), { nick: null }, "B 读不到 A 的");
  const rows = (await (await admin(h, "/v1/admin/list")).json()).codes;
  assert.equal(rows.find((c) => c.name === "amy").nick, "小明");
  assert.equal(rows.find((c) => c.name === "bob").nick, undefined);
});

test("N3 清空删字段；坏输入 400 / 413；吊销 403", async () => {
  const h = harness();
  const a = await h.addCode("amy");
  await putNick(h, a, { nick: "小明" });
  let r = await putNick(h, a, { nick: " \u200B " });
  assert.deepEqual(await r.json(), { nick: null });
  assert.equal("nick" in (await h.env.PASSES.get().fetch("https://passes/admin/list", { method: "POST", body: "{}" }).then((x) => x.json())).codes[0], false);
  for (const bad of [{ nick: 123 }, {}, "not json"]) {
    r = await putNick(h, a, bad);
    assert.equal(r.status, 400, JSON.stringify(bad));
    assert.equal((await r.json()).error, "bad_body");
  }
  r = await putNick(h, a, { nick: "x".repeat(2000) });
  assert.equal(r.status, 413);
  await admin(h, "/v1/admin/revoke", { code: a });
  r = await getNick(h, a);
  assert.equal(r.status, 403);
  assert.equal((await r.json()).error, "revoked");
  r = await putNick(h, a, { nick: "还想改" });
  assert.equal(r.status, 403);
});

test("N4 读昵称不登记网页设备；没带码 401、不是网页 403", async () => {
  const h = harness();
  const a = await h.addCode("amy");
  for (const install of ["1".repeat(32), "2".repeat(32), "3".repeat(32)]) {
    const r = await h.send(h.web("/v1/web/me", { code: a, method: "GET", install }));
    assert.equal(r.status, 200, "第三台也能读：不占名额");
  }
  const row = (await (await admin(h, "/v1/admin/list")).json()).codes[0];
  assert.equal(row.web_devices, 0);
  assert.equal((await h.send(h.web("/v1/web/me", { method: "GET" }))).status, 401);
  assert.equal((await h.send(h.web("/v1/web/me", { code: a, method: "GET", client: "desktop" }))).status, 403);
  assert.equal((await h.send(h.web("/v1/web/me", { code: a, method: "POST", body: { nick: "x" } }))).status, 404);
});

test("N5 DELETE /v1/web/data 后昵称跟着没了", async () => {
  const h = harness();
  const a = await h.addCode("amy");
  await putNick(h, a, { nick: "小明" });
  const r = await h.send(h.web("/v1/web/data", { code: a, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  assert.equal(r.status, 200);
  await h.settle();
  assert.deepEqual(await (await getNick(h, a)).json(), { nick: null });
});
