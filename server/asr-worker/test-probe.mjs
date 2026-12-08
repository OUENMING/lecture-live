// 亚洲供应商测速（probe.js）判据：抹内容留形状、开关 / 抽样闸、合成请求体、每臂一条配对事件、整条链从 chat 触发。
//   node --test server/asr-worker/test-probe.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { measureArm, parseArms, probeWanted, runProbe, shapeText, syntheticBody } from "./src/probe.js";
import worker, { _leaseForTests, _resetFastLlm } from "./src/handler.js";

const sse = (text, usage, prov = "Alibaba") => new Response([
  `data: {"provider":"${prov}","choices":[{"delta":{"content":"${text}"}}]}`,
  `data: {"choices":[],"usage":${JSON.stringify(usage)}}`, "data: [DONE]", "",
].join("\n\n"), { status: 200, headers: { "content-type": "text/event-stream" } });

const REAL = "Today Professor Lee discusses IFRS 18 and the 2026 exam on January 14. 期末考试在一月十四号。";

test("p1 shapeText：长度 / 中英位置 / 标点不变；原文的词、数字、汉字一个不剩；同输入同输出", () => {
  const s = shapeText(REAL);
  assert.equal(s.length, REAL.length);
  for (const w of ["Professor", "Lee", "IFRS", "exam", "January", "discusses"]) assert.ok(!s.includes(w), w);
  for (const d of ["18", "2026", "14"]) assert.ok(!s.includes(d), d);
  for (const z of ["期末", "考试", "一月"]) assert.ok(!s.includes(z), z);
  assert.equal(s, shapeText(REAL), "确定性：真系统提示不变 → 合成的也不变（前缀缓存才跟真的一样走）");
  const isZh = (c) => /[㐀-鿿]/.test(c);
  for (let i = 0; i < REAL.length; i++) {
    assert.equal(isZh(s[i]), isZh(REAL[i]), `第 ${i} 位中英类别要一致`);
    if (!/[A-Za-z0-9㐀-鿿]/.test(REAL[i])) assert.equal(s[i], REAL[i], "标点 / 空白原样");
  }
  assert.match(s, /^[A-Z]/, "首字母大写保留");
});

test("p2 开关：没臂 / 过期 / 国家不对 / 非实时翻译 / 没抽中 -> 不测", () => {
  const env = { PROBE_ARMS: "or:inference-net/fp8,or:alibaba", PROBE_UNTIL: "2026-12-22", PROBE_RATE: "0.25" };
  const now = Date.parse("2026-12-10");
  const body = { stream: true, max_tokens: 220 };
  const cn = { country: "CN" };
  assert.equal(probeWanted(env, cn, body, () => 0.1, now), true);
  assert.equal(probeWanted({ ...env, PROBE_ARMS: "" }, cn, body, () => 0.1, now), false);
  assert.equal(probeWanted(env, cn, body, () => 0.1, Date.parse("2026-12-23")), false, "过期自动停");
  assert.equal(probeWanted({ ...env, PROBE_UNTIL: "" }, cn, body, () => 0.1, now), false, "没写截止 = 不开");
  assert.equal(probeWanted(env, { country: "IE" }, body, () => 0.1, now), false);
  assert.equal(probeWanted(env, cn, { stream: true, max_tokens: 4000 }, () => 0.1, now), false);
  assert.equal(probeWanted(env, cn, { stream: false, max_tokens: 220 }, () => 0.1, now), false);
  assert.equal(probeWanted(env, cn, body, () => 0.3, now), false, "0.3 ≥ 0.25 没抽中");
  assert.deepEqual(parseArms("or:alibaba, DEEPSEEK ,bogus,or:alibaba,or:"), ["or:alibaba", "deepseek"]);
});

test("p3 合成请求体：messages 全抹、max_tokens = 真请求实际输出数（≥8、≤原上限）、读 usage", () => {
  const body = { model: "deepseek-flash", stream: true, max_tokens: 220, messages: [{ role: "system", content: "Glossary: IFRS" }, { role: "user", content: REAL }] };
  const b = syntheticBody(body, { completion_tokens: 31 });
  assert.equal(b.max_tokens, 31);
  assert.equal(syntheticBody(body, { completion_tokens: 2 }).max_tokens, 8);
  assert.equal(syntheticBody(body, null).max_tokens, 220);
  assert.deepEqual(b.stream_options, { include_usage: true });
  assert.ok(!JSON.stringify(b.messages).includes("IFRS"));
  assert.equal(body.messages[1].content, REAL, "不许改到原 body");
});

test("p4 runProbe：每臂一条 /probe 事件，带配对号、真请求首字、供应商名；超时记 timeout", async () => {
  const events = [];
  const ev = { name: "boluo", ver: "1.3.1", country: "CN", colo: "HKG", tz: "Asia/Shanghai", pair: "abc123", first_ms: 640, tokens_in: 700, cache_hit: 512 };
  const seen = [];
  const sendArm = (arm, b, signal) => {
    seen.push({ arm, b });
    if (arm === "deepseek") return new Promise((_, rej) => signal.addEventListener("abort", () => rej(Object.assign(new Error("x"), { name: "AbortError" }))));
    return Promise.resolve(sse("译", { prompt_tokens: 690, completion_tokens: 9, prompt_tokens_details: { cached_tokens: 512 } }, arm === "or:alibaba" ? "Alibaba" : "InferenceNet"));
  };
  // DeepSeek 臂永不回 → measureArm 到点记 timeout（真超时 10 s 太长，这里给 30 ms）。
  const r = await measureArm((b, signal) => sendArm("deepseek", b, signal), {}, 30);
  assert.equal(r.status, "timeout");
  const env2 = { PROBE_ARMS: "or:inference-net/fp8,or:alibaba" };
  await runProbe(env2, { stream: true, max_tokens: 220, messages: [{ role: "user", content: REAL }] }, ev, { completion_tokens: 9 }, (e, x) => events.push(x), sendArm);
  assert.equal(events.length, 2);
  assert.deepEqual(events.map((e) => e.up), ["probe:or:inference-net/fp8:200", "probe:or:alibaba:200"]);
  for (const e of events) {
    assert.equal(e.path, "/probe"); assert.equal(e.pair, "abc123"); assert.equal(e.pair_first, 640);
    assert.equal(e.cache_hit, 512); assert.ok(e.first_ms >= 0 && e.done_ms >= e.first_ms);
  }
  assert.equal(events[1].or_prov, "Alibaba", "核对没被改派");
  assert.ok(seen.every((s) => !JSON.stringify(s.b).includes("Professor")), "发出去的没有原文");
});

test("p5 整条链：中国区实时翻译 -> 真请求照常回、事件带配对号；流完以后每臂一条测速，发出去的不含原文", async () => {
  _leaseForTests(0); _resetFastLlm();
  const calls = { or: [], ds: [], ae: [] };
  const orig = globalThis.fetch;
  globalThis.fetch = async (url, init = {}) => {
    const u = String(url);
    const body = init.body ? JSON.parse(init.body) : null;
    if (u.startsWith("https://openrouter.ai/")) { calls.or.push(body); return sse("译", { prompt_tokens: 50, completion_tokens: 6 }, body.provider.order[0] === "alibaba" ? "Alibaba" : "InferenceNet"); }
    if (u.startsWith("https://api.deepseek.com/")) { calls.ds.push(body); return sse("深", { prompt_tokens: 50, completion_tokens: 6, prompt_cache_hit_tokens: 0 }, ""); }
    throw new Error("unexpected " + u);
  };
  const J = (o) => new Response(JSON.stringify(o), { status: 200, headers: { "content-type": "application/json" } });
  const env = {
    CLIENT_TOKEN: "t", DEEPSEEK_KEY: "sk", OPENROUTER_KEY: "or", FAST_LLM_SKIP: "",
    PROBE_ARMS: "or:inference-net/fp8,or:alibaba,deepseek", PROBE_UNTIL: "2099-01-01", PROBE_RATE: "1",
    PASSES: { idFromName: (n) => n, get: () => ({ fetch: async (u) => (new URL(String(u)).pathname === "/check" ? J({ ok: true }) : J({})) }) },
    AE: { writeDataPoint: (dp) => calls.ae.push(structuredClone(dp)) },
  };
  const pending = [];
  try {
    const r = new Request("https://asr.bldcam.page/v1/chat/completions", {
      method: "POST",
      headers: { authorization: "Bearer cl-amy-0123456789abcdef", "x-classlive-install": "0123456789abcdef0123456789abcdef", "content-type": "application/json" },
      body: JSON.stringify({ model: "deepseek-flash", stream: true, max_tokens: 220, messages: [{ role: "system", content: "Course IFRS" }, { role: "user", content: REAL }] }),
    });
    Object.defineProperty(r, "cf", { value: { country: "CN", colo: "HKG" } });
    const res = await worker.fetch(r, env, { waitUntil: (p) => pending.push(p) });
    assert.match(await res.text(), /译/);
    while (pending.length) await Promise.all(pending.splice(0));
    const real = calls.ae.find((e) => e.blobs[0] === "/v1/chat/completions");
    const probes = calls.ae.filter((e) => e.blobs[0] === "/probe");
    assert.equal(probes.length, 3);
    assert.ok(real.blobs[13], "真请求带配对号");
    assert.ok(probes.every((p) => p.blobs[13] === real.blobs[13]));
    assert.equal(calls.or.length, 3, "1 条真请求 + 2 个 OpenRouter 臂");
    assert.deepEqual(calls.or[2].provider, { order: ["alibaba"], allow_fallbacks: false });
    assert.equal(calls.ds.length, 1);
    for (const b of [...calls.or.slice(1), ...calls.ds]) assert.ok(!JSON.stringify(b).includes("Professor") && !JSON.stringify(b).includes("IFRS"));
    assert.ok(JSON.stringify(calls.or[0]).includes("Professor"), "真请求本身不受影响");
  } finally { globalThis.fetch = orig; }
});
