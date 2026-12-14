// Turnstile 服务端校验（src/turnstile.js）：开关、fail-closed、错误分类、hostname / action、测试 secret、重试同一个幂等键。
import { test } from "node:test";
import assert from "node:assert/strict";
import { verifyTurnstile, SITEVERIFY } from "./src/turnstile.js";

const REAL = "0x4AAAAAAAreal-secret-for-tests";
const PASS = "1x0000000000000000000000000000000AA";

// 假的 siteverify：按顺序吐预设回复（对象 = JSON；Error = 网络错），记下每次请求体
function fake(...replies) {
  const calls = [];
  const fn = async (url, init) => {
    calls.push({ url, body: JSON.parse(init.body) });
    const r = replies[Math.min(calls.length - 1, replies.length - 1)];
    if (r instanceof Error) throw r;
    return { json: async () => r };
  };
  fn.calls = calls;
  return fn;
}

test("没配 secret = 功能关，放行且不打 Cloudflare", async () => {
  const f = fake({ success: false });
  assert.deepEqual(await verifyTurnstile({}, "", { fetch: f }), { ok: true, skipped: true });
  assert.equal(f.calls.length, 0);
});

test("配了 secret：没 token / 超长 token 直接拒，不打 Cloudflare", async () => {
  const f = fake({ success: true });
  const env = { TURNSTILE_SECRET: REAL };
  assert.equal((await verifyTurnstile(env, "", { fetch: f })).reason, "missing");
  assert.equal((await verifyTurnstile(env, "x".repeat(2049), { fetch: f })).reason, "missing");
  assert.equal(f.calls.length, 0);
});

test("成功：请求体带 secret / token / ip / 幂等键，打的是官方地址", async () => {
  const f = fake({ success: true, hostname: "class.bldcam.page", action: "doc-login" });
  const env = { TURNSTILE_SECRET: REAL, TURNSTILE_HOSTNAMES: "class.bldcam.page" };
  assert.deepEqual(await verifyTurnstile(env, "tok", { ip: "1.2.3.4", action: "doc-login", fetch: f }), { ok: true });
  const c = f.calls[0];
  assert.equal(c.url, SITEVERIFY);
  assert.equal(c.body.secret, REAL);
  assert.equal(c.body.response, "tok");
  assert.equal(c.body.remoteip, "1.2.3.4");
  assert.match(c.body.idempotency_key, /^[0-9a-f-]{36}$/);
});

test("fail-closed：两次都连不上 → unavailable；第一次网络错、第二次成功 → 通过且两次幂等键相同", async () => {
  const env = { TURNSTILE_SECRET: REAL };
  const down = fake(new Error("net"), new Error("net"));
  assert.equal((await verifyTurnstile(env, "tok", { fetch: down })).reason, "unavailable");
  assert.equal(down.calls.length, 2);
  const flaky = fake(new Error("net"), { success: true });
  assert.equal((await verifyTurnstile(env, "tok", { fetch: flaky })).ok, true);
  assert.equal(flaky.calls[0].body.idempotency_key, flaky.calls[1].body.idempotency_key);
});

test("失败分类：token 不行 = rejected（带错误码）；secret 配错 = misconfigured", async () => {
  const env = { TURNSTILE_SECRET: REAL };
  const dup = await verifyTurnstile(env, "tok", { fetch: fake({ success: false, "error-codes": ["timeout-or-duplicate"] }) });
  assert.deepEqual(dup, { ok: false, reason: "rejected", codes: ["timeout-or-duplicate"] });
  const bad = await verifyTurnstile(env, "tok", { fetch: fake({ success: false, "error-codes": ["invalid-input-secret"] }) });
  assert.equal(bad.reason, "misconfigured");
});

test("真 secret：hostname 不在名单 / action 对不上 → 拒；没配名单就不核 hostname", async () => {
  const ok = { success: true, hostname: "evil.example", action: "doc-login" };
  const strict = { TURNSTILE_SECRET: REAL, TURNSTILE_HOSTNAMES: "class.bldcam.page, localhost" };
  assert.equal((await verifyTurnstile(strict, "tok", { fetch: fake(ok) })).reason, "hostname");
  assert.equal((await verifyTurnstile({ TURNSTILE_SECRET: REAL }, "tok", { action: "doc-login", fetch: fake(ok) })).ok, true);
  assert.equal((await verifyTurnstile({ TURNSTILE_SECRET: REAL }, "tok", { action: "web-login", fetch: fake(ok) })).reason, "action");
});

test("官方测试 secret：回 example.com、不回 action 也算通过（照官方 testing 页）", async () => {
  const env = { TURNSTILE_SECRET: PASS, TURNSTILE_HOSTNAMES: "class.bldcam.page" };
  const r = await verifyTurnstile(env, "XXXX.DUMMY.TOKEN.XXXX", { action: "doc-login", fetch: fake({ success: true, hostname: "example.com" }) });
  assert.equal(r.ok, true);
});
