// 对话上游路由表（deepseek / cc / opencode）与 OpenCode Go 通道的判据 —— 直接 import src 真源码，
// 所有上游（OpenCode / CommandCode / DeepSeek / Passes DO）都换成假 fetch，**不连外网、不用任何 key**。
//
//   cd server/asr-worker && node --test test-routes.mjs
//
// 钉住什么（对应 Owen 2026-11-17 那张单子）：
//   1. 默认表与改动前**逐类等价**（note/polish/prep → cc，其余 → deepseek，老客户端 ≥4000 当 note）
//   2. 来源优先级 DO 表 > env.CHAT_ROUTES > 默认；`*` 管这一层全部类；非法值 → deepseek
//   3. 流式 + 表里写 opencode → 不走 opencode
//   4. opencode 成功：`ev.up = opencode:200`、请求带 `x-opencode-session`、model 换成 Go 的 id、thinking 原样转发（缺省补 disabled）
//   5. opencode 坏 JSON / 402 / 超时 → 退回 DeepSeek；402 之后冷却期内不再白试
//   6. 没配 OPENCODE_GO_KEY → deepseek
//   7. admin set 拒绝非法上游
import { test } from "node:test";
import assert from "node:assert/strict";
import worker, {
  _leaseForTests, _resetCmdChat, _resetFastLlm, _resetOpenCode, _resetRoutes,
  openCodeSession, openCodeHeaderMs, backupUpstream, client150, declaredDeadlineS,
  testProbe, cmdHeaderMs, cmdChatBody, orChatBody,
} from "./src/handler.js";
import { defaultRoutes, mergeRoutes, parseRoutes, resolveRoute } from "./src/routes.js";
import { PassCore } from "./src/passes-core.js";

const CODE = "cl-amy-0123456789abcdef";
const INSTALL = "0123456789abcdef0123456789abcdef";
const UA = "ClassLive/0.0 (+https://github.com/OUENMING/lecture-live)";

const J = (status, obj) => new Response(JSON.stringify(obj), {
  status, headers: { "content-type": "application/json" },
});

const completion = (text = "内容", p = 111, c = 22) => J(200, {
  choices: [{ index: 0, message: { role: "assistant", content: text }, finish_reason: "stop" }],
  usage: { prompt_tokens: p, completion_tokens: c },
});

const BODY = (extra = {}) => ({
  model: "deepseek-flash",
  messages: [{ role: "user", content: "x" }],
  max_tokens: 3000,
  stream: false,
  thinking: { type: "enabled" },
  reasoning_effort: "low",
  ...extra,
});

// ---- Passes DO：真的 PassCore 跑在内存 storage 上（路由表的校验就是它管的）----
function memStorage(seed = {}) {
  const m = new Map(Object.entries(seed));
  return {
    map: m,
    get: async (k) => (m.has(k) ? structuredClone(m.get(k)) : undefined),
    put: async (k, v) => { m.set(k, structuredClone(v)); },
    delete: async (k) => { for (const kk of [].concat(k)) m.delete(kk); },
    list: async ({ prefix = "" } = {}) => new Map([...m].filter(([k]) => k.startsWith(prefix))),
  };
}

function harness({ oc, cc, deepseek, openrouter, env: extraEnv = {}, stored = {}, routesFail = false, routesRaw } = {}) {
  _leaseForTests(0);
  _resetFastLlm();
  _resetCmdChat();
  _resetOpenCode();
  _resetRoutes();
  const calls = { oc: [], cc: [], deepseek: [], or: [], usage: [], ae: [], out: [], routesGet: 0 };
  const core = new PassCore(memStorage(stored && Object.keys(stored).length ? { "chat-routes": stored } : {}));
  const passesFetch = async (u, init = {}) => {
    const path = new URL(String(u)).pathname;
    if (path.startsWith("/admin/routes")) {
      if (path === "/admin/routes/get") calls.routesGet += 1;
      if (routesFail) throw new Error("DO down");                       // 模拟路由表那条读挂掉
      if (routesRaw !== undefined) return J(200, routesRaw);            // 模拟 DO 回了坏形状
      return core.handle(new Request(`https://passes${path}`, { method: "POST", body: init.body || "{}" }));
    }
    if (path === "/check") return J(200, { ok: true });
    if (path === "/usage") { calls.usage.push(JSON.parse(init.body)); return J(200, {}); }
    return J(200, {});
  };
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init = {}) => {
    const u = String(url);
    const body = init.body && typeof init.body === "string" ? JSON.parse(init.body) : null;
    if (u.startsWith("https://opencode.ai/")) {
      calls.oc.push({ headers: init.headers, body, signal: init.signal });
      return oc ? oc(body, calls.oc.length, init.signal) : completion("oc");
    }
    if (u.startsWith("https://api.commandcode.ai/")) {
      calls.cc.push({ headers: init.headers, body, signal: init.signal });
      return cc ? cc(body, calls.cc.length, init.signal) : completion("cc");
    }
    if (u.startsWith("https://openrouter.ai/")) {
      calls.or.push({ headers: init.headers, body, signal: init.signal });
      return openrouter ? openrouter(body, calls.or.length, init.signal) : completion("or");
    }
    if (u.startsWith("https://api.deepseek.com/")) {
      calls.deepseek.push({ headers: init.headers, body, signal: init.signal });
      return deepseek ? deepseek(body, calls.deepseek.length) : completion("ds");
    }
    throw new Error("unexpected upstream " + u);
  };
  const env = {
    CLIENT_TOKEN: "tok-public", DEEPSEEK_KEY: "sk-owen", ADMIN_TOKEN: "adm",
    PASSES: { idFromName: (n) => n, get: () => ({ fetch: passesFetch }) },
    AE: { writeDataPoint: (dp) => calls.ae.push(structuredClone(dp)) },
    ...extraEnv,
  };
  const pending = [];
  const ctx = { waitUntil: (p) => pending.push(p) };
  const call = (body, { cls = "note", install = INSTALL, country = "IE", code = CODE, route = "", extra = {} } = {}) => {
    const headers = { authorization: `Bearer ${code}`, "x-classlive-install": install, "content-type": "application/json", ...extra };
    if (cls) headers["x-classlive-call"] = cls;
    if (route) headers["x-classlive-route"] = route;
    const r = new Request("https://asr.bldcam.page/v1/chat/completions", {
      method: "POST", headers, body: JSON.stringify(body),
    });
    if (country) Object.defineProperty(r, "cf", { value: { country, colo: "DUB" } });
    return worker.fetch(r, env, ctx);
  };
  // 管理接口：只走 admin()（鉴权 = ADMIN_TOKEN），请求不进事件。
  const admin = async (name, body = {}) => {
    const r = new Request(`https://asr.bldcam.page/v1/admin/${name}`, {
      method: "POST", headers: { authorization: "Bearer adm", "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    const res = await worker.fetch(r, env, ctx);
    return { status: res.status, json: await res.json() };
  };
  const settle = () => Promise.all(pending.splice(0));
  const restore = () => { globalThis.fetch = origFetch; };
  return { calls, call, admin, core, settle, restore };
}

// ---------- 1. 纯函数：默认表与改动前逐类等价 ----------
test("1 默认表 = 现状逐类：note/polish/prep/recap-ref/recap → cc，其余 → deepseek", () => {
  const d = defaultRoutes({});
  for (const c of ["note", "polish", "prep", "recap-ref", "recap"]) assert.equal(resolveRoute(d, c, {}), "cc", `${c} 应走 cc`);
  for (const c of ["atom", "chapter", "classify", "seal", "merge", "term", "note-build",
                   "keyentry", "live", "glossary"]) {
    assert.equal(resolveRoute(d, c, {}), "deepseek", `${c} 必须回 deepseek`);
  }
});

test("1b 老客户端不发调用类：max_tokens ≥ 4000 当 note，其余 → deepseek（缺失 ≠ 16384）", () => {
  const d = defaultRoutes({});
  assert.equal(resolveRoute(d, "", { max_tokens: 4000 }), "cc", "≥4000 兜底当 note");
  assert.equal(resolveRoute(d, "", { max_tokens: 16384 }), "cc");
  assert.equal(resolveRoute(d, "", { max_tokens: 3000 }), "deepseek", "<4000 = legacy");
  assert.equal(resolveRoute(d, "", { max_tokens: undefined }), "deepseek", "缺字段不能 fail-open");
  assert.equal(resolveRoute(d, undefined, undefined), "deepseek", "没有 body 也回 deepseek");
});

test("1c env.CMD_CHAT_CLASSES 改默认白名单", () => {
  const d = defaultRoutes({ CMD_CHAT_CLASSES: "atom, chapter" });
  assert.equal(resolveRoute(d, "atom", {}), "cc");
  assert.equal(resolveRoute(d, "chapter", {}), "cc");
  assert.equal(resolveRoute(d, "note", {}), "deepseek", "改过之后 note 不再默认走 cc");
});

// ---------- 2. 优先级 / `*` / 非法值 ----------
test("2 env.CHAT_ROUTES > 默认；`*` 管这一层全部类", () => {
  const one = mergeRoutes(defaultRoutes({}), parseRoutes("atom=cc"));
  assert.equal(resolveRoute(one, "atom", {}), "cc", "env 点名的类");
  assert.equal(resolveRoute(one, "note", {}), "cc", "默认表照旧");
  assert.equal(resolveRoute(one, "chapter", {}), "deepseek");
  const star = mergeRoutes(defaultRoutes({}), parseRoutes("*=opencode"));
  assert.equal(resolveRoute(star, "atom", {}), "opencode");
  assert.equal(resolveRoute(star, "note", {}), "opencode", "上层 `*` 必须管到下层点名过的类");
});

test("3 DO 表 > env > 默认（三层同场）", () => {
  const t = mergeRoutes(defaultRoutes({}), parseRoutes("chapter=cc"), parseRoutes({ note: "opencode" }));
  assert.equal(resolveRoute(t, "note", {}), "opencode", "DO 表最高");
  assert.equal(resolveRoute(t, "chapter", {}), "cc", "env 次之");
  assert.equal(resolveRoute(t, "polish", {}), "cc", "默认最后");
  assert.equal(resolveRoute(t, "atom", {}), "deepseek", "谁都没说 → deepseek");
  const star = mergeRoutes(defaultRoutes({}), parseRoutes("note=cc"), parseRoutes({ "*": "opencode", note: "cc" }));
  assert.equal(resolveRoute(star, "polish", {}), "opencode", "DO 的 `*` 盖掉默认表");
  assert.equal(resolveRoute(star, "note", {}), "cc", "同层点名的类赢过同层 `*`");
});

test("3b 非法值 → deepseek；大小写 / 空格归一；没有表 = 默认", () => {
  assert.equal(resolveRoute({ note: "gemini" }, "note", {}), "deepseek", "值不在三家 → fail-safe");
  assert.equal(resolveRoute({ note: " CC " }, "note", {}), "cc");
  assert.equal(resolveRoute(null, "note", {}), "deepseek");
  assert.equal(resolveRoute([], "note", {}), "deepseek", "数组不是表");
  assert.equal(resolveRoute({ note: "x" }, "note", {}), "deepseek");
});

test("3c parseRoutes：形状不合的项丢掉", () => {
  assert.deepEqual(parseRoutes("note=cc, *=opencode ,bad,=cc,x=y"),
    { note: "cc", "*": "opencode", x: "deepseek" });
  assert.equal(parseRoutes(""), null);
  assert.equal(parseRoutes({}), null);
  assert.equal(parseRoutes("nope"), null, "没有 = 的项不成表");
});

// ---------- 4. chat 路径：opencode 成功 ----------
test("4a opencode 成功：真的只调了一次 opencode，别的上游不动", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "oc-key", CHAT_ROUTES: "*=opencode" } });
  try {
    const res = await h.call(BODY({ thinking: { type: "enabled" }, reasoning: { enabled: true } }));
    assert.equal(res.status, 200);
    const out = await res.json();
    await h.settle();
    assert.equal(out.choices[0].message.content, "oc");
    assert.equal(h.calls.oc.length, 1);
    assert.equal(h.calls.deepseek.length, 0);
    assert.equal(h.calls.cc.length, 0);
    const c = h.calls.oc[0];
    assert.equal(c.headers.authorization, "Bearer oc-key");
    assert.equal(c.headers["content-type"], "application/json");
    assert.equal(c.headers["user-agent"], UA, "官方要求自报 UA，别用通用库名");
    assert.match(c.headers["x-opencode-session"], /^classlive-note-[0-9a-f]{8}$/, "session 必带");
    assert.equal(c.body.model, "deepseek-v4.1-flash", "模型 ID 换成 Go 的");
    assert.deepEqual(c.body.thinking, { type: "enabled" }, "thinking 原样转发（Go 认它）");
    assert.equal("reasoning" in c.body, false, "不发 reasoning");
    assert.equal(c.body.messages[0].content, "x");
    assert.equal(h.calls.ae[0].blobs[3], "opencode:200");
    assert.equal(h.calls.usage.length, 1);
    assert.equal(h.calls.usage[0].tokens_in, 111, "用量按 opencode 的数字记");
  } finally { h.restore(); }
});

test("4b session 稳定：同一安装同一类两次相同；换类 / 换安装 / 无安装都变", async () => {
  const a = await openCodeSession(INSTALL, "note");
  const b = await openCodeSession(INSTALL, "note");
  assert.equal(a, b, "同一安装同一调用类必须稳定（官方：对路由与缓存有利）");
  assert.notEqual(a, await openCodeSession(INSTALL, "polish"), "换类要换 session");
  assert.notEqual(a, await openCodeSession("f".repeat(32), "note"), "换安装要换 session");
  assert.equal(await openCodeSession("", "note"), "classlive-note-anon");
  assert.equal(await openCodeSession("not-a-uuid", "note"), "classlive-note-anon", "形状不合当 anon");
  assert.equal(await openCodeSession(INSTALL, ""), `classlive-legacy-${a.slice(-8)}`);
  assert.match(a, /^classlive-note-[0-9a-f]{8}$/, "8 位 = sha256 前 4 字节");
});

test("4c OPENCODE_GO_MODEL 可覆盖模型 id", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "k", CHAT_ROUTES: "note=opencode", OPENCODE_GO_MODEL: "deepseek-v4.1-flash-x" } });
  try {
    const res = await h.call(BODY());
    await res.text();
    await h.settle();
    assert.equal(h.calls.oc[0].body.model, "deepseek-v4.1-flash-x");
  } finally { h.restore(); }
});

// ---------- 5. 退回 DeepSeek ----------
test("5 opencode 402 -> 退回 DeepSeek，记 opencode:402>deepseek:200，冷却期内不再白试", async () => {
  const h = harness({
    oc: () => J(402, { error: "Insufficient Balance" }),
    env: { OPENCODE_GO_KEY: "oc-key", CHAT_ROUTES: "note=opencode" },
  });
  try {
    const r1 = await h.call(BODY());
    assert.equal(r1.status, 200);
    assert.equal((await r1.json()).choices[0].message.content, "ds", "退回 DeepSeek 的内容");
    await h.settle();
    assert.equal(h.calls.oc.length, 1);
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.deepseek[0].body.model, "deepseek-flash", "退回必须用原 body");
    assert.equal(h.calls.ae[0].blobs[3], "opencode:402>deepseek:200");

    const r2 = await h.call(BODY());
    await r2.text();
    await h.settle();
    assert.equal(h.calls.oc.length, 1, "402 之后 10 分钟冷却，不许再打 opencode");
    assert.equal(h.calls.ae[1].blobs[3], "deepseek:200");
  } finally { h.restore(); }
});

test("5b opencode 200 但 JSON 坏 -> 退回 DeepSeek：opencode:200:bad>deepseek:200", async () => {
  const h = harness({
    oc: () => new Response("<html>nope</html>", { status: 200, headers: { "content-type": "text/html" } }),
    env: { OPENCODE_GO_KEY: "k", CHAT_ROUTES: "note=opencode" },
  });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "opencode:200:bad>deepseek:200");
  } finally { h.restore(); }
});

test("5c opencode 200 但 content 空（要 json_object）-> 当失败", async () => {
  const h = harness({
    oc: () => J(200, { choices: [{ message: { role: "assistant", content: "" }, finish_reason: "stop" }] }),
    env: { OPENCODE_GO_KEY: "k", CHAT_ROUTES: "note=opencode" },
  });
  try {
    const res = await h.call(BODY({ response_format: { type: "json_object" } }));
    await res.text();
    await h.settle();
    assert.equal(h.calls.ae[0].blobs[3], "opencode:200:nocontent>deepseek:200");
  } finally { h.restore(); }
});

test("5d opencode 响应头超时 -> 退回 DeepSeek：opencode:timeout>deepseek:200", async () => {
  const h = harness({
    oc: (body, n, signal) => new Promise((resolve, reject) => {
      signal?.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" })), { once: true });
    }),
    env: { OPENCODE_GO_KEY: "k", CHAT_ROUTES: "note=opencode", OPENCODE_HEADER_MS: "30" },
  });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "opencode:timeout>deepseek:200");
  } finally { h.restore(); }
});

// ---------- 6. key 缺失 ----------
test("6 没配 OPENCODE_GO_KEY -> 直接 DeepSeek，一次都不打 opencode", async () => {
  const h = harness({ env: { CHAT_ROUTES: "note=opencode" } });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.oc.length, 0);
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "deepseek:200");
  } finally { h.restore(); }
});

test("6b 表里写 opencode，但走的是 cc 那类（note 默认 cc）-> 只打 cc", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "k", CMD_CHAT_KEY: "cc-key", CHAT_ROUTES: "atom=opencode" } });
  try {
    const res = await h.call(BODY());
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1);
    assert.equal(h.calls.oc.length, 0);
  } finally { h.restore(); }
});

// ---------- 7. 流式永远不走 cc / opencode ----------
test("7 流式 + 表里写 opencode -> 不走 opencode（DeepSeek 直连）", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "k", CHAT_ROUTES: "*=opencode" } });
  try {
    const res = await h.call(BODY({ stream: true, max_tokens: 220 }), { cls: "" });
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.oc.length, 0, "流式（实时翻译 / 草稿）等不起，绝不走 opencode");
    assert.equal(h.calls.deepseek.length, 1);
  } finally { h.restore(); }
});

test("7c 流式根本不读路由表（别为实时首字去问 DO）", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "k", CHAT_ROUTES: "*=opencode" } });
  try {
    const res = await h.call(BODY({ stream: true, max_tokens: 220 }));
    await res.text();
    await h.settle();
    assert.equal(h.calls.routesGet, 0, "流式走不到 cc / opencode，读表纯属白花一个来回");
  } finally { h.restore(); }
});

test("7d 非流式读表按 isolate 缓存 60 s（两次调用只问一次 DO）", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cc-key" } });
  try {
    const a = await h.call(BODY());
    await a.text();
    const b = await h.call(BODY());
    await b.text();
    await h.settle();
    assert.equal(h.calls.routesGet, 1, "第二次必须吃缓存");
    assert.equal(h.calls.cc.length, 2);
  } finally { h.restore(); }
});

test("7b 流式 + 表里写 cc -> 也不走 cc", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cc-key", CHAT_ROUTES: "*=cc" } });
  try {
    const res = await h.call(BODY({ stream: true, max_tokens: 220 }), { cls: "" });
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 0);
    assert.equal(h.calls.deepseek.length, 1);
  } finally { h.restore(); }
});

// ---------- 8. admin：路由表存取 ----------
test("8 admin routes/set 拒绝非法上游，整批不写", async () => {
  const h = harness();
  try {
    const bad = await h.admin("routes/set", { routes: { note: "gemini" } });
    assert.ok(bad.json.error, "非法值必须报错");
    assert.match(bad.json.error, /deepseek \/ cc \/ opencode/);
    assert.deepEqual((await h.core.routesGet()).routes, {}, "拒掉之后一个字也没写");
    const badKey = await h.admin("routes/set", { routes: { "Not A Class": "cc" } });
    assert.ok(badKey.json.error, "调用类名形状不合也要拒");
    const arr = await h.admin("routes/set", { routes: [] });
    assert.ok(arr.json.error, "数组不是表");
  } finally { h.restore(); }
});

test("9 admin routes/set 写入 + routes/get 回三层全貌，DO 表立即生效", async () => {
  const h = harness({ env: { CHAT_ROUTES: "chapter=cc", OPENCODE_GO_KEY: "oc-key" } });
  try {
    const set = await h.admin("routes/set", { routes: { note: "opencode", " * ": "CC" } });
    assert.equal(set.status, 200);
    assert.deepEqual(set.json.routes, { note: "opencode", "*": "cc" }, "值归一 + 键修剪");

    const snap = await h.admin("routes/get");
    assert.deepEqual(snap.json.stored, { note: "opencode", "*": "cc" });
    assert.deepEqual(snap.json.env, { chapter: "cc" });
    assert.deepEqual(snap.json.defaults, { note: "cc", polish: "cc", prep: "cc", "recap-ref": "cc", recap: "cc", ask: "cc" });
    assert.equal(snap.json.effective.note, "opencode", "DO 表赢");
    assert.equal(snap.json.effective.chapter, "cc", "env 次之");
    assert.deepEqual(snap.json.upstreams, ["deepseek", "cc", "opencode"]);

    // 写完之后选路就变了（同一个 isolate 里 set 会作废缓存）
    const r = await h.call(BODY(), { cls: "note" });
    await r.text();
    await h.settle();
    assert.equal(h.calls.oc.length, 1, "刚写进 DO 的表立刻生效");
  } finally { h.restore(); }
});

test("9b admin routes/set {} = 清空回默认；鉴权缺 token 401", async () => {
  const h = harness({ stored: { note: "opencode" }, env: { CMD_CHAT_KEY: "cc-key" } });
  try {
    assert.deepEqual((await h.admin("routes/get")).json.stored, { note: "opencode" });
    const clr = await h.admin("routes/set", { routes: {} });
    assert.deepEqual(clr.json.routes, {});
    assert.deepEqual((await h.core.routesGet()).routes, {}, "storage 里那格也删了");
    const snap = await h.admin("routes/get");
    assert.equal(snap.json.effective.note, "cc", "回默认表");

    const res = await worker.fetch(new Request("https://asr.bldcam.page/v1/admin/routes/get", {
      method: "POST", headers: { "content-type": "application/json" }, body: "{}",
    }), {
      ADMIN_TOKEN: "adm",
      PASSES: { idFromName: (n) => n, get: () => ({ fetch: async () => J(200, { routes: {} }) }) },
    }, { waitUntil: () => {} });
    assert.equal(res.status, 401, "没带 ADMIN_TOKEN 一律 401");
  } finally { h.restore(); }
});

test("9c 只读令牌 ADMIN_RO_TOKEN：读路径放行，写路径 403，没配 secret 就 401", async () => {
  const seen = [];
  const passesFetch = async (url) => { seen.push(new URL(url).pathname); return J(200, { ok: true, codes: [] }); };
  const mk = (extra) => ({ ADMIN_TOKEN: "adm", PASSES: { idFromName: (n) => n, get: () => ({ fetch: passesFetch }) }, ...extra });
  const hit = (name, env, tok) => worker.fetch(new Request(`https://asr.bldcam.page/v1/admin/${name}`, {
    method: "POST", headers: { authorization: `Bearer ${tok}`, "content-type": "application/json" }, body: "{}",
  }), env, { waitUntil: () => {} });
  const env = mk({ ADMIN_RO_TOKEN: "ro" });
  for (const n of ["list", "stats", "minutes", "devices"]) assert.equal((await hit(n, env, "ro")).status, 200, `${n} 只读应放行`);
  const before = seen.length;
  for (const n of ["add", "revoke", "unrevoke", "renew", "limit", "delete", "routes/set", "rt/import", "rt/cursor"]) {
    assert.equal((await hit(n, env, "ro")).status, 403, `${n} 只读令牌必须 403`);
  }
  assert.equal(seen.length, before, "403 的请求一条都没进 DO");
  assert.equal((await hit("revoke", env, "adm")).status, 200, "完整令牌照旧能写");
  assert.equal((await hit("list", mk({}), "ro")).status, 401, "没配 ADMIN_RO_TOKEN 时 ro 不认");
  assert.equal((await hit("list", mk({ ADMIN_RO_TOKEN: "" }), "")).status, 401, "空 secret + 空令牌不能撞上");
});

// ---------- 10. 表是坏的 / 读表挂了，都不能把调用打没 ----------
test("10 读路由表挂了 -> 用 env + 默认兜住（默认 note 仍走 cc）", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cc-key" }, routesFail: true });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200, "DO 挂了照常服务");
    assert.equal((await res.json()).choices[0].message.content, "cc");
    await h.settle();
    assert.equal(h.calls.cc.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200");
  } finally { h.restore(); }
});

test("10b DO 回的表形状坏 -> 当没有（legal 值才认；坏值 → deepseek），不抛", async () => {
  const h = harness({ routesRaw: { routes: { note: 123, "*-bad": "opencode" } }, env: { CMD_CHAT_KEY: "cc-key" } });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 0, "note=123 是坏值 -> deepseek（不能猜成 cc）");
    assert.equal(h.calls.deepseek.length, 1);
  } finally { h.restore(); }
});

test("10c 调用类里带大写 / 空格也认（客户端头不保证干净）", async () => {
  const h = harness({ env: { CHAT_ROUTES: "atOm=opencode", OPENCODE_GO_KEY: "k" } });
  try {
    const res = await h.call(BODY(), { cls: "  ATOM " });
    await res.text();
    await h.settle();
    assert.equal(h.calls.oc.length, 1);
  } finally { h.restore(); }
});


// ---------- 11. 单请求指定上游：只给测试码（A/B 不动全局表）----------
const TEST1 = "cl-test1-0123456789abcdef";

test("11 test1 带 X-ClassLive-Route: opencode -> 走 opencode（全局表没动）", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "oc-key" } });
  try {
    const res = await h.call(BODY(), { cls: "chapter", code: TEST1, route: "opencode" });
    assert.equal(res.status, 200);
    await h.settle();
    assert.equal(h.calls.oc.length, 1);
    assert.equal(h.calls.deepseek.length, 0);
  } finally { h.restore(); }
});

test("11b 普通用户带同一个头 -> 不认，照表走（chapter 默认 deepseek）", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "oc-key" } });
  try {
    const res = await h.call(BODY(), { cls: "chapter", route: "opencode" });
    assert.equal(res.status, 200);
    await h.settle();
    assert.equal(h.calls.oc.length, 0, "真用户不能自己换上游");
    assert.equal(h.calls.deepseek.length, 1);
  } finally { h.restore(); }
});

test("11c test1 指定 cc 但没配 cc key -> 503、不打直连（12-16）；指定未知值 -> 不算点名，照旧 deepseek", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "oc-key" } });
  try {
    const r = await h.call(BODY(), { cls: "chapter", code: TEST1, route: "cc" });
    assert.equal(r.status, 503);
    await r.text();
    await h.call(BODY(), { cls: "chapter", code: TEST1, route: "openai" });
    await h.settle();
    assert.equal(h.calls.cc.length, 0);
    assert.equal(h.calls.oc.length, 0);
    assert.equal(h.calls.deepseek.length, 1, "只有未知值那次");
  } finally { h.restore(); }
});

test("11d test1 + 流式 + 指定 opencode -> 不走 opencode", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "oc-key" } });
  try {
    const res = await h.call(BODY({ stream: true, max_tokens: 220 }), { cls: "translate", code: TEST1, route: "opencode", country: "CN" });
    assert.equal(res.status, 200, "流式 + 指定 opencode 不能把请求打挂");
    await h.settle();
    assert.equal(h.calls.oc.length, 0);
    assert.equal(h.calls.deepseek.length, 1, "真的落到 DeepSeek 直连");
  } finally { h.restore(); }
});

test("11e opencode：客户端没写 thinking -> 补 disabled（Go 默认开推理会吃光 max_tokens）", async () => {
  const h = harness({ env: { OPENCODE_GO_KEY: "oc-key", CHAT_ROUTES: "*=opencode" } });
  try {
    const b = BODY(); delete b.thinking;
    await h.call(b);
    await h.settle();
    assert.deepEqual(h.calls.oc[0].body.thinking, { type: "disabled" });
  } finally { h.restore(); }
});

test("11f test1 点名 openrouter（非流式）-> 只打 OpenRouter 一次、回 openrouter:200；require_parameters 合并进 Worker 的 provider", async () => {
  const h = harness({ env: { OPENROUTER_KEY: "or-key", CMD_CHAT_KEY: "cc-key" } });
  try {
    const want = { ...BODY({ response_format: { type: "json_schema", json_schema: { name: "x", strict: true, schema: {} } } }),
      provider: { require_parameters: true, order: ["somebody-else"] } };
    const r = await h.call(want, { cls: "visual", code: TEST1, route: "openrouter", extra: { "x-classlive-effort": "off" } });
    assert.equal(r.status, 200);
    assert.equal(r.headers.get("x-classlive-up"), "openrouter:200");
    await r.text();
    const r2 = await h.call(BODY(), { cls: "visual", code: TEST1, route: "openrouter" });
    assert.equal(r2.status, 200);
    await h.settle();
    assert.equal(h.calls.or.length, 2);
    assert.equal(h.calls.cc.length, 0);
    assert.equal(h.calls.deepseek.length, 0, "点名 openrouter 不碰 DeepSeek 直连");
    const [a, b] = h.calls.or.map((c) => c.body);
    assert.deepEqual(a.provider.order, ["inference-net/fp8", "crusoe/fp8", "together"], "顺序照 Worker 的，客户端的 order 不认");
    assert.equal(a.provider.allow_fallbacks, true);
    assert.equal(a.provider.require_parameters, true, "测试码带的 require_parameters 合并进来");
    assert.deepEqual(a.response_format.type, "json_schema", "response_format 原样过");
    assert.deepEqual(a.reasoning, { enabled: false }, "X-ClassLive-Effort: off 照认");
    assert.equal("require_parameters" in b.provider, false, "body 没带就不加");
  } finally { h.restore(); }
});

test("11g test1 点名 openrouter：OR 挂 -> 原状态回、不退直连；没配 key -> 503；测试失败不让真用户的 cc 兜底进冷却", async () => {
  let h = harness({ env: { OPENROUTER_KEY: "or-key", CMD_CHAT_KEY: "cc-key" }, cc: () => J(500, {}),
    openrouter: (_b, n) => (n <= 3 ? J(500, {}) : completion("or")) });
  try {
    for (const route of ["openrouter", "openrouter", "openrouter"]) {
      const r = await h.call(BODY(), { cls: "visual", code: TEST1, route });
      assert.equal(r.status, 500);
      assert.equal(r.headers.get("x-classlive-up"), "openrouter:500");
      await r.text();
    }
    assert.equal(h.calls.deepseek.length, 0, "点名 openrouter 失败不退 DeepSeek");
    // 真用户 note：cc 500 → 兜底 OpenRouter 照打（没被上面三次测试失败关进冷却）
    const u = await h.call(BODY(), { cls: "note" });
    assert.equal(u.status, 200);
    assert.equal(u.headers.get("x-classlive-up"), "cmd:500>openrouter:200");
    await h.settle();
    assert.equal(h.calls.or.length, 4);
    assert.equal(h.calls.deepseek.length, 0);
  } finally { h.restore(); }

  h = harness({ env: { CMD_CHAT_KEY: "cc-key" } });
  try {
    const r = await h.call(BODY(), { cls: "visual", code: TEST1, route: "openrouter" });
    assert.equal(r.status, 503);
    assert.equal(r.headers.get("x-classlive-up"), "openrouter:unavailable");
    await r.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length + h.calls.cc.length + h.calls.or.length, 0, "一家都不打");
  } finally { h.restore(); }
});

test("11h 真用户带 X-ClassLive-Route: openrouter + provider.require_parameters -> 都不认：照表走，兜底 OR 的 provider 不变", async () => {
  const h = harness({ env: { OPENROUTER_KEY: "or-key", CMD_CHAT_KEY: "cc-key" }, cc: () => J(500, {}) });
  try {
    const body = () => ({ ...BODY(), provider: { require_parameters: true } });
    const r1 = await h.call(body(), { cls: "chapter", route: "openrouter" });
    assert.equal(r1.status, 200);
    assert.equal(h.calls.or.length, 0, "chapter 默认 deepseek：真用户点名无效");
    assert.equal(h.calls.deepseek.length, 1);
    const r2 = await h.call(body(), { cls: "note", route: "openrouter" });
    assert.equal(r2.headers.get("x-classlive-up"), "cmd:500>openrouter:200", "note 照表 cc → 兜底 OR");
    await h.settle();
    assert.deepEqual(h.calls.or[0].body.provider, { order: ["inference-net/fp8", "crusoe/fp8", "together"], allow_fallbacks: true },
      "真用户的 provider 与改前逐字相同");
  } finally { h.restore(); }
});

test("11i test1 + 流式 + 点名 openrouter -> 不算点名（同 cc），照旧走快速通道判据，不回 503", async () => {
  const h = harness({ env: { OPENROUTER_KEY: "or-key" } });
  try {
    const res = await h.call(BODY({ stream: true, max_tokens: 220 }), { cls: "translate", code: TEST1, route: "openrouter", country: "CN" });
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 1, "CN 流式照旧 DeepSeek 直连（与改前一致）");
  } finally { h.restore(); }
});

test("12 admin routes/get：DO 读失败 -> 502，绝不装成空表（cl_admin 读改写会抹掉整张表）", async () => {
  const h = harness({ routesFail: true });
  try {
    const r = await h.admin("routes/get");
    assert.equal(r.status, 502);
    assert.ok(r.json.error);
    assert.equal("stored" in r.json, false);
  } finally { h.restore(); }
});


// ---------- 12. 2026-12-05：少花 DeepSeek 直连 —— 订阅通道互为备用 + opencode 大预算等 75 s ----------
test("12a2 客户端自报上限：留 10%（5–40 s）、封顶 160 s；没报 / 报坏了照旧按版本；小预算不受影响", () => {
  assert.equal(openCodeHeaderMs({}, { max_tokens: 14000 }, "3.15.1", 200), 160_000, "runner 报 200 s → 160 s");
  assert.equal(openCodeHeaderMs({}, { max_tokens: 14000 }, "3.15.1", 600), 160_000, "封顶");
  assert.equal(openCodeHeaderMs({}, { max_tokens: 14000 }, "3.14.0", 150), 135_000, "报 150 → 135（不看版本）");
  assert.equal(openCodeHeaderMs({}, { max_tokens: 14000 }, "", 45), 40_000, "短上限按比例：45 → 40（至少留 5 s）");
  assert.equal(openCodeHeaderMs({}, { max_tokens: 14000 }, "", 300), 160_000, "300 → 260 → 封顶 160");
  assert.equal(openCodeHeaderMs({}, { max_tokens: 900 }, "3.15.1", 200), 10_000, "小预算不变");
  assert.equal(openCodeHeaderMs({ OPENCODE_LONG_MAX_MS: "120000" }, { max_tokens: 14000 }, "", 200), 120_000);
  assert.equal(declaredDeadlineS("200"), 200);
  for (const bad of ["", "abc", "20", "99999", "200.5", "-200", null]) assert.equal(declaredDeadlineS(bad), 0, String(bad));
});

test("12a openCodeHeaderMs：大预算新客户端 135 s / 老客户端 75 s，小预算 10 s，env 可覆盖", () => {
  assert.equal(openCodeHeaderMs({}, { max_tokens: 14000 }, "3.15.1"), 135_000);
  assert.equal(openCodeHeaderMs({}, { max_tokens: 4000 }, "3.14.1"), 135_000);
  assert.equal(openCodeHeaderMs({}, { max_tokens: 14000 }, "3.14.0"), 75_000, "3.14.0 客户端只等 90 s");
  assert.equal(openCodeHeaderMs({}, { max_tokens: 14000 }, ""), 75_000, "版本未知按老的算");
  assert.equal(openCodeHeaderMs({}, { max_tokens: 3999 }, "3.15.1"), 10_000);
  assert.equal(openCodeHeaderMs({}, {}), 10_000);
  assert.equal(openCodeHeaderMs({ OPENCODE_LONG_HEADER_MS: "90000" }, { max_tokens: 14000 }, "3.15.1"), 90_000);
  assert.equal(openCodeHeaderMs({ OPENCODE_HEADER_MS: "30" }, { max_tokens: 900 }), 30);
  assert.equal(client150("4.0.0"), true);
  assert.equal(client150("3.14.10"), true);
  assert.equal(client150("3.9.9"), false);
  assert.equal(client150("web-1.3.1"), false);
});

test("12b backupUpstream：opencode→cc 只给大预算；cc→OpenRouter（不再换 opencode，12-16）；没 key 不换", () => {
  _resetCmdChat(); _resetOpenCode();
  const both = { OPENCODE_GO_KEY: "o", CMD_CHAT_KEY: "c" };
  assert.equal(backupUpstream(both, "opencode", { max_tokens: 14000 }), "cc");
  assert.equal(backupUpstream(both, "opencode", { max_tokens: 900 }), "");
  assert.equal(backupUpstream(both, "cc", { max_tokens: 900 }), "", "opencode 已到期，不再当 cc 的备用");
  assert.equal(backupUpstream({ ...both, OPENROUTER_KEY: "r" }, "cc", { max_tokens: 900 }), "openrouter");
  assert.equal(backupUpstream({ CMD_CHAT_KEY: "c" }, "cc", { max_tokens: 14000 }), "");
  assert.equal(backupUpstream({ OPENCODE_GO_KEY: "o" }, "opencode", { max_tokens: 14000 }), "");
  assert.equal(backupUpstream(both, "deepseek", { max_tokens: 14000 }), "");
});

test("12c 大预算 opencode 429（额度用完）→ 换 cc，不碰 DeepSeek；冷却期内直接走 cc", async () => {
  const h = harness({
    oc: () => J(429, { error: { type: "GoUsageLimitError" } }),
    env: { OPENCODE_GO_KEY: "k", CMD_CHAT_KEY: "c", CHAT_ROUTES: "note=opencode" },
  });
  try {
    const r1 = await h.call(BODY({ max_tokens: 14000 }));
    assert.equal(r1.status, 200);
    assert.equal((await r1.json()).choices[0].message.content, "cc");
    await h.settle();
    assert.equal(h.calls.deepseek.length, 0, "订阅通道能用就不许花 DeepSeek 的钱");
    assert.equal(h.calls.ae[0].blobs[3], "opencode:429>cmd:200");
    const r2 = await h.call(BODY({ max_tokens: 14000 }));
    await r2.text();
    await h.settle();
    assert.equal(h.calls.oc.length, 1, "429 冷却期内不再打 opencode");
    assert.equal(h.calls.cc.length, 2);
    assert.equal(h.calls.ae[1].blobs[3], "cmd:200");
  } finally { h.restore(); }
});

test("12d 小预算 opencode 429 → 不换 cc（cc 关不掉思考），退 DeepSeek", async () => {
  const h = harness({
    oc: () => J(429, {}),
    env: { OPENCODE_GO_KEY: "k", CMD_CHAT_KEY: "c", CHAT_ROUTES: "chapter=opencode" },
  });
  try {
    const r = await h.call(BODY({ max_tokens: 2000 }), { cls: "chapter" });
    await r.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 0);
    assert.equal(h.calls.ae[0].blobs[3], "opencode:429>deepseek:200");
  } finally { h.restore(); }
});

test("12e 大预算 opencode 超时 + cc 可用 → 回 504 让客户端重试，不碰 DeepSeek；重试落到 cc", async () => {
  const h = harness({
    oc: (body, n, signal) => new Promise((resolve, reject) => {
      signal?.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" })), { once: true });
    }),
    env: { OPENCODE_GO_KEY: "k", CMD_CHAT_KEY: "c", CHAT_ROUTES: "note=opencode",
           OPENCODE_LONG_HEADER_MS: "30", OPENCODE_LONG_HEADER_OLD_MS: "30" },
  });
  try {
    const r1 = await h.call(BODY({ max_tokens: 14000 }));
    assert.equal(r1.status, 504);
    await r1.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 0, "这一次不在请求里再等 cc");
    assert.equal(h.calls.deepseek.length, 0, "也不退 DeepSeek");
    assert.equal(h.calls.ae[0].blobs[3], "opencode:timeout>retry-cc");
    assert.equal(h.calls.usage.length, 0, "504 不记用量");
    const r2 = await h.call(BODY({ max_tokens: 21000 }));
    assert.equal((await r2.json()).choices[0].message.content, "cc", "重试：opencode 短冷却中 → 备用 cc");
    await h.settle();
    assert.equal(h.calls.oc.length, 1);
    assert.equal(h.calls.ae[1].blobs[3], "cmd:200");
  } finally { h.restore(); }
});

test("12e2 opencode 超时但 cc 不可用（没 key）→ 照旧退 DeepSeek", async () => {
  const h = harness({
    oc: (body, n, signal) => new Promise((resolve, reject) => {
      signal?.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" })), { once: true });
    }),
    env: { OPENCODE_GO_KEY: "k", CHAT_ROUTES: "note=opencode", OPENCODE_LONG_HEADER_OLD_MS: "30" },
  });
  try {
    const r = await h.call(BODY({ max_tokens: 14000 }));
    assert.equal(r.status, 200);
    await r.text();
    await h.settle();
    assert.equal(h.calls.ae[0].blobs[3], "opencode:timeout>deepseek:200");
  } finally { h.restore(); }
});

test("12e3 小预算 opencode 超时 → 照旧退 DeepSeek（不回 504）", async () => {
  const h = harness({
    oc: (body, n, signal) => new Promise((resolve, reject) => {
      signal?.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" })), { once: true });
    }),
    env: { OPENCODE_GO_KEY: "k", CMD_CHAT_KEY: "c", CHAT_ROUTES: "chapter=opencode", OPENCODE_HEADER_MS: "30" },
  });
  try {
    const r = await h.call(BODY({ max_tokens: 2000 }), { cls: "chapter" });
    assert.equal(r.status, 200);
    await r.text();
    await h.settle();
    assert.equal(h.calls.ae[0].blobs[3], "opencode:timeout>deepseek:200");
  } finally { h.restore(); }
});

test("12f cc 402 → OpenRouter 同款接住：cmd:402>openrouter:200，不碰 DeepSeek / opencode（12-16）", async () => {
  const h = harness({
    cc: () => J(402, {}),
    env: { OPENCODE_GO_KEY: "k", CMD_CHAT_KEY: "c", OPENROUTER_KEY: "r", CHAT_ROUTES: "atom=cc" },
  });
  try {
    const r = await h.call(BODY({ max_tokens: 900 }), { cls: "atom" });
    assert.equal((await r.json()).choices[0].message.content, "or");
    await h.settle();
    assert.equal(h.calls.deepseek.length, 0);
    assert.equal(h.calls.oc.length, 0);
    assert.equal(h.calls.or[0].body.model, "deepseek/deepseek-v4.1-flash", "同款模型");
    assert.equal(h.calls.or[0].body.stream, false);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:402>openrouter:200");
  } finally { h.restore(); }
});

test("12f2 cc 超时 / 坏内容也换 OpenRouter；OpenRouter 也坏 → 502，不退 DeepSeek 直连", async () => {
  const h = harness({
    cc: () => J(200, { choices: [{ message: { content: "" }, finish_reason: "stop" }] }),
    openrouter: () => J(503, {}),
    env: { CMD_CHAT_KEY: "c", OPENROUTER_KEY: "r", CHAT_ROUTES: "note=cc" },
  });
  try {
    const r = await h.call(BODY({ max_tokens: 14000 }));
    assert.equal(r.status, 502);
    await r.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 0, "一次直连都不打");
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200:nocontent>openrouter:503");
  } finally { h.restore(); }
});

test("12f3 cc 冷却中 → 直接打 OpenRouter（不先试 cc、不打直连）", async () => {
  const h = harness({
    cc: () => J(402, {}),
    env: { CMD_CHAT_KEY: "c", OPENROUTER_KEY: "r", CHAT_ROUTES: "note=cc" },
  });
  try {
    await (await h.call(BODY({ max_tokens: 14000 }))).text();   // 402 → cc 长冷却
    await (await h.call(BODY({ max_tokens: 14000 }))).text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1, "冷却期内不再白试 cc");
    assert.equal(h.calls.or.length, 2);
    assert.equal(h.calls.deepseek.length, 0);
    assert.equal(h.calls.ae[1].blobs[3], "openrouter:200");
  } finally { h.restore(); }
});

test("12h 测试码点名 cc、cc 回 length → 502 原样失败，响应里没有 deepseek，api.deepseek.com 0 次（12-16 Owen：测试期 DeepSeek 官方 0 次）", async () => {
  const h = harness({
    cc: () => J(200, { choices: [{ message: { content: "{\"a\":" }, finish_reason: "length" }] }),
    env: { CMD_CHAT_KEY: "c", OPENROUTER_KEY: "r" },
  });
  try {
    const r = await h.call(BODY({ max_tokens: 900 }), { cls: "atom", code: TEST1, route: "cc" });
    assert.equal(r.status, 502);
    assert.equal(r.headers.get("x-classlive-up"), "cmd:200:length");
    assert.doesNotMatch(await r.text(), /deepseek/);
    await h.settle();
    assert.equal(h.calls.deepseek.length, 0);
    assert.equal(h.calls.or.length, 0, "点名就是只测那一家，也不换 OpenRouter");
    // 超时 → 504；4xx 原样；点名 deepseek 照常
    const h2 = harness({ cc: () => J(429, {}), env: { CMD_CHAT_KEY: "c" } });
    try {
      assert.equal((await h2.call(BODY(), { cls: "atom", code: TEST1, route: "cc" })).status, 429);
      assert.equal((await h2.call(BODY(), { cls: "atom", code: TEST1, route: "deepseek" })).status, 200);
      await h2.settle();
      assert.equal(h2.calls.deepseek.length, 1, "只有点名 deepseek 那次");
    } finally { h2.restore(); }
  } finally { h.restore(); }
});

test("12f4 orChatBody：思考档跟 cc 那次一致；off → enabled:false；去掉 DeepSeek 专用字段", () => {
  const b = BODY();   // 客户端带 thinking enabled + reasoning_effort low
  assert.deepEqual(orChatBody({}, b, "note").reasoning, { effort: "low" }, "客户端的档");
  assert.deepEqual(orChatBody({}, b, "chapter").reasoning, { enabled: false }, "CMD_REASONING 表 chapter:off 压过客户端");
  assert.deepEqual(orChatBody({}, b, "note", { effort: "max" }).reasoning, { effort: "high" }, "测试码点名 max → high");
  assert.equal(orChatBody({}, b, "note", { effort: "none" }).reasoning, undefined, "none = 不发");
  assert.deepEqual(orChatBody({}, BODY({ reasoning_effort: undefined, thinking: { type: "disabled" } }), "x").reasoning,
    { enabled: false });
  const o = orChatBody({}, b, "note");
  assert.equal(o.thinking, undefined);
  assert.equal(o.reasoning_effort, undefined);
  assert.equal(o.model, "deepseek/deepseek-v4.1-flash");
  assert.ok(o.provider.order.length > 0);
});

test("12g opencode 主通道（表里点名）两家都坏 → 才退 DeepSeek，tag 按尝试顺序", async () => {
  const h = harness({
    oc: () => J(429, {}), cc: () => J(402, {}),
    env: { OPENCODE_GO_KEY: "k", CMD_CHAT_KEY: "c", CHAT_ROUTES: "note=opencode" },
  });
  try {
    const r = await h.call(BODY({ max_tokens: 14000 }));
    await r.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "opencode:429>cmd:402>deepseek:200");
  } finally { h.restore(); }
});


// ---------- 12. 测试码点名 CC 档位 / 头等待（2026-12-16 任务 A/C/E 的 A/B 用）----------
test("12 testProbe 纯函数：只认测试码、只认合法值", () => {
  const get = (m) => (k) => m[k];
  assert.deepEqual(testProbe({}, "test1", get({ "x-classlive-effort": "Medium", "x-classlive-header-ms": "180000" })),
    { effort: "medium", headerMs: 180000 });
  assert.deepEqual(testProbe({}, "test1", get({ "x-classlive-effort": "none" })), { effort: "none" });
  assert.deepEqual(testProbe({}, "amy", get({ "x-classlive-effort": "low", "x-classlive-header-ms": "180000" })), {}, "真用户一律忽略");
  assert.deepEqual(testProbe({}, "test1", get({ "x-classlive-effort": "turbo", "x-classlive-header-ms": "999999" })), {}, "写错的值当没写");
  assert.equal(cmdHeaderMs({}, { max_tokens: 14000 }, { headerMs: 200000 }), 200000);
  assert.equal(cmdHeaderMs({}, { max_tokens: 14000 }), 75000, "不点名 = 生产值不变");
});

test("12b cmdChatBody：点名档压过表；none 去掉客户端带来的档；不点名逐字照旧", () => {
  const b = { model: "deepseek-chat", reasoning_effort: "low", max_tokens: 14000 };
  assert.equal(cmdChatBody({}, b, "note", { effort: "medium" }).reasoning_effort, "medium");
  assert.equal("reasoning_effort" in cmdChatBody({}, b, "note", { effort: "none" }), false);
  assert.equal(cmdChatBody({}, b, "note").reasoning_effort, "low", "note 不在表里：客户端的 low 原样过");
  assert.equal(cmdChatBody({}, b, "chapter").reasoning_effort, "off", "表里的类照旧补 off");
  assert.equal(cmdChatBody({}, b, "chapter", { effort: "low" }).reasoning_effort, "low");
});

test("12c 端到端：test1 带档位头 -> cc 收到该档 + 回 x-classlive-up；真用户带同样的头 -> 档位照旧不认（上游 tag 12-16 起照回）", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cc-key", CHAT_ROUTES: "chapter=cc" } });
  try {
    const body = () => BODY({ max_tokens: 14000, reasoning_effort: "low" });
    const r1 = await h.call(body(), { cls: "chapter", code: TEST1, extra: { "x-classlive-effort": "medium" } });
    assert.equal(r1.status, 200);
    assert.equal(r1.headers.get("x-classlive-up"), "cmd:200");
    const r2 = await h.call(body(), { cls: "chapter", extra: { "x-classlive-effort": "medium" } });
    assert.equal(r2.status, 200);
    assert.equal(r2.headers.get("x-classlive-up"), "cmd:200", "12-16 起真用户也回上游 tag（runner 记产物「谁写的」）；档位头照旧不认");
    await h.settle();
    assert.equal(h.calls.cc.length, 2);
    assert.equal(h.calls.cc[0].body.reasoning_effort, "medium");
    assert.equal(h.calls.cc[1].body.reasoning_effort, "off", "真用户：表里的 chapter:off 照旧");
  } finally { h.restore(); }
});

test("12d 测试码 + 点名 cc + X-ClassLive-Stream:1 + 流式 -> cc 收到 stream:true 并原样流回；真用户 / 不带头 -> 照旧不走 cc", async () => {
  const sse = () => new Response("data: {\"choices\":[{\"delta\":{\"content\":\"你\"}}]}\n\ndata: [DONE]\n\n",
    { status: 200, headers: { "content-type": "text/event-stream" } });
  const h = harness({ env: { CMD_CHAT_KEY: "cc-key" }, cc: () => sse() });
  try {
    const body = () => BODY({ stream: true, max_tokens: 220 });
    const r1 = await h.call(body(), { cls: "", code: TEST1, route: "cc",
      extra: { "x-classlive-stream": "1", "x-classlive-effort": "off" } });
    assert.equal(r1.status, 200);
    assert.equal(r1.headers.get("x-classlive-up"), "cmd-stream:200");
    assert.match(await r1.text(), /\[DONE\]/);
    await h.call(body(), { cls: "", route: "cc", extra: { "x-classlive-stream": "1" } });
    await h.call(body(), { cls: "", code: TEST1, route: "cc" });
    await h.settle();
    assert.equal(h.calls.cc.length, 1, "只有测试码 + 带头那一次走 cc");
    assert.equal(h.calls.cc[0].body.stream, true);
    assert.equal(h.calls.cc[0].body.reasoning_effort, "off");
  } finally { h.restore(); }
});

test("12e 测试码点名档位的 cc 失败不进共享冷却：之后真用户照样走 cc", async () => {
  let n = 0;
  const h = harness({ env: { CMD_CHAT_KEY: "cc-key", CHAT_ROUTES: "chapter=cc" },
    cc: () => (++n === 1 ? new Response("{}", { status: 429 }) : completion("cc")) });
  try {
    await h.call(BODY(), { cls: "chapter", code: TEST1, extra: { "x-classlive-effort": "none" } });
    const r = await h.call(BODY(), { cls: "chapter" });
    await h.settle();
    assert.equal(r.status, 200);
    assert.equal(h.calls.cc.length, 2, "429 是测试请求吃的，真用户不该被冷却挡到 deepseek");
  } finally { h.restore(); }
});

test("12f 测试码只点名上游（X-ClassLive-Route: cc、不带档位头）连坏两次也不进共享长冷却", async () => {
  let n = 0;
  const h = harness({ env: { CMD_CHAT_KEY: "cc-key", CHAT_ROUTES: "chapter=cc" },
    cc: () => (++n <= 2 ? J(200, { choices: [{ message: { content: "" }, finish_reason: "length" }] }) : completion("cc")) });
  try {
    await h.call(BODY(), { cls: "chapter", code: TEST1, route: "cc" });
    await h.call(BODY(), { cls: "chapter", code: TEST1, route: "cc" });
    const r = await h.call(BODY(), { cls: "chapter" });
    await h.settle();
    assert.equal(r.status, 200);
    assert.equal(h.calls.cc.length, 3, "两次坏内容是测试请求吃的，真用户照样走 cc");
  } finally { h.restore(); }
});
