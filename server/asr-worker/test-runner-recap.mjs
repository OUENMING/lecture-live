// 2026-12-08 判据：课前回顾 + 一些事儿（docs/PLAN-web-recap-duties-20261208.md）—— runner 侧两条：
//   PUT /v1/runner/recap（≤64 KiB，查账本 404/410，写 web/<hash>/sessions/<sid>/recap.json）
//   GET /v1/runner/context 多回 duties（summary 的条目 + duties.json 的决定）与 prev_recap（同课上一节）。
// 真源码全链路（真 WebSessions DO + 内存 R2）；duties.json 在这一步还没有写入路由，测试直接塞 R2。
//   cd server/asr-worker && node --test test-runner-recap.mjs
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
  const runner = (path, { method = "PUT", body } = {}) =>
    send(req(path, { method, headers: { authorization: `Bearer ${TOKEN}`, "content-type": "application/json" }, body }));
  const recapPut = async (code, sid, obj) =>
    runner(`/v1/runner/recap?hash=${await codeHashHex(code, 16)}&session_id=${sid}`, { body: JSON.stringify(obj) });
  const context = async (code, sid) => {
    const r = await runner(`/v1/runner/context?hash=${await codeHashHex(code, 16)}&session_id=${sid}`, { method: "GET" });
    return { status: r.status, body: await r.json().catch(() => ({})) };
  };
  return { env, send, req, web, addCode, open, runner, recapPut, context };
}

test("R1 recap 交回：204 落 recap.json；课不在 404 / 已删 410 / 坏 JSON 400", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const hash = await codeHashHex(code, 16);

  const ok = await h.recapPut(code, sid, { course: "ECON10770", date: "2026-12-08", points: [] });
  assert.equal(ok.status, 204);
  assert.equal(await h.env.WEB_DATA.map.get(`web/${hash}/sessions/${sid}/recap.json`),
    JSON.stringify({ course: "ECON10770", date: "2026-12-08", points: [] }));

  assert.equal((await h.runner(`/v1/runner/recap?hash=${hash}&session_id=s_000000000000`, { body: "{}" })).status, 404);
  assert.equal((await h.runner(`/v1/runner/recap?hash=zz&session_id=${sid}`, { body: "{}" })).status, 400);
  assert.equal((await h.runner(`/v1/runner/recap?hash=${hash}&session_id=${sid}`, { body: "not json" })).status, 400);
  assert.equal((await h.recapPut(code, sid, {})).status, 204, "幂等：同码覆盖再写");

  await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  assert.equal((await h.recapPut(code, sid, {})).status, 410, "删了不再长回来");
});

test("R2 recap 超 64 KiB 拒收（413）；token 不对 401", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const hash = await codeHashHex(code, 16);
  const big = JSON.stringify({ points: ["x".repeat(70 * 1024)] });
  assert.equal((await h.runner(`/v1/runner/recap?hash=${hash}&session_id=${sid}`, { body: big })).status, 413);
  const r = await h.send(h.req(`/v1/runner/recap?hash=${hash}&session_id=${sid}`, {
    method: "PUT", headers: { authorization: "Bearer rn_wrong" }, body: "{}",
  }));
  assert.equal(r.status, 401);
});

test("R3 context 的 duties：summary 条目 + duties.json 决定 → 每条带 decision；没有 / 坏了都兑底空数组", async () => {
  const h = harness();
  const code = await h.addCode();
  const sid = await h.open(code, "ECON10770");
  const hash = await codeHashHex(code, 16);

  // 还没 summary → duties []
  let { status, body } = await h.context(code, sid);
  assert.equal(status, 200);
  assert.deepEqual(body.duties, []);
  assert.equal(body.prev_recap, null);

  const duties = [
    { id: "abc123def456", type: "考试", title: "期中下周五", quote: "midterm next Friday",
      quote_kind: "verbatim", date: "2026-12-15", time: "", inferred: true, phrase: "next Friday", undecided: false },
    { id: "bbb222ccc333", type: "其他", title: "没有日期那条", quote: "at some point",
      quote_kind: "paraphrase", date: "", time: "", inferred: false, phrase: "", undecided: true },
  ];
  const sum = await h.runner(`/v1/runner/summary?hash=${hash}&session_id=${sid}`,
    { body: JSON.stringify({ session_id: sid, updated_at: "x", final: false, chapters: [], duties }) });
  assert.equal(sum.status, 204);

  // duties.json 在这一步还没有写入路由 —— 直接塞 R2 模拟用户已经按过「记下」
  await h.env.WEB_DATA.put(`web/${hash}/sessions/${sid}/duties.json`,
    JSON.stringify({ abc123def456: { action: "keep", at: "2026-12-08T10:00:00Z" } }));
  ({ status, body } = await h.context(code, sid));
  assert.equal(status, 200);
  assert.equal(body.duties.length, 2);
  assert.deepEqual(body.duties[0], { ...duties[0], decision: "keep" });
  assert.deepEqual(body.duties[1], { ...duties[1], decision: "" }, "没按过 = 空，不是 pending");
});

test("R4 context 的 prev_recap：同码同课名（去空白不分大小写）最近一节、排除本节；没有 → null", async () => {
  const h = harness();
  const code = await h.addCode();
  const a1 = await h.open(code, "ECON 10770");          // 前一节（写法还带空格）
  await h.recapPut(code, a1, { course: "ECON 10770", date: "2026-12-01", stars: ["无数字结论"] });
  const b1 = await h.open(code, "econ10770");           // 本节（大小写不同也同课）
  // 更近的一节没回顾 → 还是找到 a1（只挑「有 recap.json 的最近一节」）
  const mid = await h.open(code, "ECON10770");

  const { status, body } = await h.context(code, b1);
  assert.equal(status, 200);
  assert.deepEqual(body.prev_recap,
    { session_id: a1, date: "2026-12-01", recap: { course: "ECON 10770", date: "2026-12-01", stars: ["无数字结论"] } });
  assert.notEqual(body.prev_recap.session_id, mid, "没回顾的更近一节不算");
});

test("R5 不同课名 / 课名空 → prev_recap 为 null；DELETE 后 context 也拿不到回顾", async () => {
  const h = harness();
  const code = await h.addCode();
  const a1 = await h.open(code, "ECON10770");
  await h.recapPut(code, a1, { course: "ECON10770", date: "2026-12-01" });
  const other = await h.open(code, "SOC10020");
  let { body } = await h.context(code, other);
  assert.equal(body.prev_recap, null, "不同课名不串");
  const noCourse = await h.open(code, "占位");
  // 课名为空占位：DO /recap 对空 course 不匹配 —— 但占位课名非空且无同课 → null
  ({ body } = await h.context(code, noCourse));
  assert.equal(body.prev_recap, null);
  await h.send(h.web("/v1/web/data", { code, method: "DELETE", body: { confirm: "delete-all-my-data" } }));
  const after = await h.context(code, a1);
  assert.equal(after.status, 410);
});
