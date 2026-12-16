// 长调用主通道（CommandCode）判据 —— 直接 import src 真源码；CC / OpenRouter / DeepSeek 换成假 fetch。
//
//   node --test server/asr-worker/test-cmdchat.mjs
//
// 钉的是 Worker 自己的选路 / 退回 / 记账，不验证 CommandCode 的真实响应（2026-11-05 手工实测过：
// OpenAI 兼容端收 thinking / reasoning_effort / response_format / max_tokens=16384，首字约 1.3 s）。
import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { _leaseForTests, _resetFastLlm, _resetCmdChat, _resetRoutes, useCmdChat, cmdHeaderMs, cmdReasoningFor } from "./src/handler.js";

const CODE = "cl-amy-0123456789abcdef";
const INSTALL = "0123456789abcdef0123456789abcdef";

const J = (status, obj) => new Response(JSON.stringify(obj), {
  status, headers: { "content-type": "application/json" },
});

const sse = (text = "译") => new Response([
  `data: {"choices":[{"delta":{"content":"${text}"}}]}`,
  `data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":2}}`,
  "data: [DONE]",
  "",
].join("\n\n"), { status: 200, headers: { "content-type": "text/event-stream" } });

const completion = (text = "笔记", p = 1000, c = 200) => J(200, {
  choices: [{ index: 0, message: { role: "assistant", content: text }, finish_reason: "stop" }],
  usage: { prompt_tokens: p, completion_tokens: c },
});

const BODY = (extra = {}) => ({
  model: "deepseek-flash",
  messages: [{ role: "user", content: "x" }],
  max_tokens: 3000,           // > FAST_LLM_MAX_TOKENS（400）→ 长调用
  stream: false,
  thinking: { type: "enabled" },
  reasoning_effort: "low",
  ...extra,
});

function harness({ cc, deepseek, openrouter, env: extraEnv = {} } = {}) {
  _leaseForTests(0);
  _resetFastLlm();
  _resetCmdChat();
  const calls = { cc: [], openrouter: [], deepseek: [], usage: [], ae: [] };
  const passesFetch = async (u, init = {}) => {
    const path = new URL(String(u)).pathname;
    if (path === "/check") return J(200, { ok: true });
    if (path === "/usage") { calls.usage.push(JSON.parse(init.body)); return J(200, {}); }
    return J(200, {});
  };
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init = {}) => {
    const u = String(url);
    const body = init.body && typeof init.body === "string" ? JSON.parse(init.body) : null;
    if (u.startsWith("https://api.commandcode.ai/")) {
      calls.cc.push({ headers: init.headers, body, signal: init.signal });
      return cc ? cc(body, calls.cc.length, init.signal) : completion("cc");
    }
    if (u.startsWith("https://openrouter.ai/")) {
      calls.openrouter.push({ headers: init.headers, body });
      return openrouter ? openrouter(body) : completion("or");
    }
    if (u.startsWith("https://api.deepseek.com/")) {
      calls.deepseek.push({ headers: init.headers, body, signal: init.signal });
      return deepseek ? deepseek(body, calls.deepseek.length)
        : (body.stream ? sse("深") : completion("ds"));
    }
    throw new Error("unexpected upstream " + u);
  };
  const env = {
    CLIENT_TOKEN: "tok-public", DEEPSEEK_KEY: "sk-owen",
    PASSES: { idFromName: (n) => n, get: () => ({ fetch: passesFetch }) },
    AE: { writeDataPoint: (dp) => calls.ae.push(structuredClone(dp)) },
    ...extraEnv,
  };
  const pending = [];
  const ctx = { waitUntil: (p) => pending.push(p) };
  // ⭐ 调用类走显式 header（2026-11-07 起 Worker 按它选路，不再看 max_tokens）。
  //    默认 "note"；传 "" 模拟不发 header 的老客户端。第三个参数是 country。
  const call = (body, country = "IE", cls = "note", extra = {}) => {
    const headers = { authorization: `Bearer ${CODE}`, "x-classlive-install": INSTALL, "content-type": "application/json", ...extra };
    if (cls) headers["x-classlive-call"] = cls;
    const r = new Request("https://asr.bldcam.page/v1/chat/completions", {
      method: "POST", headers, body: JSON.stringify(body),
    });
    if (country) Object.defineProperty(r, "cf", { value: { country, colo: "DUB" } });
    return worker.fetch(r, env, ctx);
  };
  const settle = () => Promise.all(pending.splice(0));
  const restore = () => { globalThis.fetch = origFetch; };
  return { calls, call, settle, restore };
}

// ---------- 选路判据 ----------
test("useCmdChat：按调用类选路，不按 max_tokens 上限", () => {
  assert.equal(useCmdChat({}, { max_tokens: 3000 }, "note"), false, "没 key 不走");
  assert.equal(useCmdChat({ CMD_CHAT_KEY: "k" }, { max_tokens: 3000 }, "note"), true);
  assert.equal(useCmdChat({ JEV_CC_KEY: "k" }, { max_tokens: 3000 }, "note"), true, "没有单独 key 时复用 Jev 那把");
  // ⭐ 这条是 11-06 事故的要害：atom / 章节 预算小、必须严格 JSON，不能在会偷偷开思考的通道上跑。
  assert.equal(useCmdChat({ CMD_CHAT_KEY: "k" }, { max_tokens: 700 }, "atom"), false, "atom 回 DeepSeek");
  assert.equal(useCmdChat({ CMD_CHAT_KEY: "k" }, { max_tokens: 1400 }, "chapter"), false, "章节回 DeepSeek");
  assert.equal(useCmdChat({ CMD_CHAT_KEY: "k" }, { max_tokens: 400, stream: true }, "note"), false,
    "短翻译不动（流式一律不走）");
  // 老客户端不发 header：只有 ≥4000 才兜底当 note，其余一律 legacy → DeepSeek（fail-safe）
  assert.equal(useCmdChat({ CMD_CHAT_KEY: "k" }, { max_tokens: 4000 }), true, "老客户端 ≥4000 当 note");
  assert.equal(useCmdChat({ CMD_CHAT_KEY: "k" }, { max_tokens: 3000 }), false, "老客户端 <4000 → legacy");
  assert.equal(useCmdChat({ CMD_CHAT_KEY: "k" }, { max_tokens: 4000, stream: true }, "note"), false,
    "实时类（讲解 1400 也是流式）不走 CC");
  assert.equal(useCmdChat({ CMD_CHAT_KEY: "k", CMD_CHAT_CLASSES: "note,atom" }, { max_tokens: 700 }, "atom"), true,
    "白名单可配（出事时能一键把某类挪回去）");
});

// ---------- a. 长调用命中：只调 CC，模型 ID 换成 CC 的 ----------
test("a 长调用 + CMD_CHAT_KEY -> 只调 CC 一次，model 映射，DeepSeek 不动", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cmd-key" } });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1);
    assert.equal(h.calls.deepseek.length, 0);
    const c = h.calls.cc[0];
    assert.equal(c.headers.authorization, "Bearer cmd-key");
    assert.equal(c.headers["user-agent"], "ClassLive/0.0 (+https://github.com/OUENMING/lecture-live)");
    assert.equal(c.body.model, "deepseek/deepseek-v4.1-flash");
    assert.deepEqual(c.body.thinking, { type: "enabled" }, "思考参数原样带过去");
    assert.equal(c.body.reasoning_effort, "low");
    assert.equal(c.body.max_tokens, 3000);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200");
  } finally { h.restore(); }
});

// ---------- b. CC 402 -> 退回 DeepSeek，body 是客户端原样 ----------
test("b CC 402 -> DeepSeek 接住；记录 cmd:402>deepseek:200", async () => {
  const h = harness({
    cc: () => J(402, { error: "Insufficient Balance" }),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1);
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.deepseek[0].body.model, "deepseek-flash", "退回必须用原 body");
    assert.equal(h.calls.ae[0].blobs[3], "cmd:402>deepseek:200");
  } finally { h.restore(); }
});

// ---------- c. CC 响应头超时 -> 退回 DeepSeek ----------
test("c CC 超时 -> DeepSeek 接住；记录 cmd:timeout>deepseek:200", async () => {
  const h = harness({
    cc: (body, n, signal) => new Promise((resolve, reject) => {
      const onAbort = () => reject(Object.assign(new Error("aborted"), { name: "AbortError" }));
      signal?.addEventListener("abort", onAbort, { once: true });
    }),
    env: { CMD_CHAT_KEY: "cmd-key", CMD_CHAT_HEADER_MS: "30" },
  });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:timeout>deepseek:200");
  } finally { h.restore(); }
});

// ---------- d. 短翻译不碰 CC ----------
test("d 短翻译（max_tokens 220）不调 CC：IE 仍走 OpenRouter", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cmd-key", OPENROUTER_KEY: "or-key" } });
  try {
    const res = await h.call(BODY({ max_tokens: 220, stream: true }));
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 0, "短翻译不许走 CC（首字慢 0.9 s）");
    assert.equal(h.calls.openrouter.length, 1);
  } finally { h.restore(); }
});

// ---------- d2. 流式长调用（讲解 1400）也不碰 CC ----------
test("d2 流式长调用（讲解 max_tokens 1400）不调 CC，退回 DeepSeek", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cmd-key", OPENROUTER_KEY: "or-key" } });
  try {
    const res = await h.call(BODY({ max_tokens: 1400, stream: true }));
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 0, "实时（流式）一律不走 CC");
    assert.equal(h.calls.openrouter.length, 0, ">400 不命中快速通道");
    assert.equal(h.calls.deepseek.length, 1);
  } finally { h.restore(); }
});

// ---------- e. 没配 CMD key：行为与改动前一致 ----------
test("e 没配 CMD key -> 长调用直接 DeepSeek，不碰 CC", async () => {
  const h = harness();
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 0);
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "deepseek:200");
  } finally { h.restore(); }
});

// ---------- f. 只有 JEV_CC_KEY 也能用 ----------
test("f 只有 JEV_CC_KEY -> 长调用走 CC，用的就是那把 key", async () => {
  const h = harness({ env: { JEV_CC_KEY: "jev-cc-key" } });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1);
    assert.equal(h.calls.cc[0].headers.authorization, "Bearer jev-cc-key");
  } finally { h.restore(); }
});

// ---------- g. CC 200 但不是 JSON -> 当失败退回 ----------
test("g CC 200 非 JSON -> 退回 DeepSeek；记账 cmd:200:bad>deepseek:200", async () => {
  const h = harness({
    cc: () => new Response("<html>oops</html>", { status: 200, headers: { "content-type": "text/html" } }),
    deepseek: () => completion("ds", 7, 3),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200:bad>deepseek:200");
    assert.equal(h.calls.usage.length, 1, "用量只按成功那次记一次");
    assert.equal(h.calls.usage[0].tokens_in, 7);
  } finally { h.restore(); }
});

// ---------- h. CC 200 之后正文断流 -> 退回 ----------
test("h CC 200 正文断流 -> 退回 DeepSeek；记账 cmd:200:body>deepseek:200", async () => {
  const h = harness({
    cc: () => new Response(new ReadableStream({ start(c) { c.error(new Error("boom")); } }),
      { status: 200, headers: { "content-type": "application/json" } }),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY());
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200:body>deepseek:200");
  } finally { h.restore(); }
});

// ---------- i. CC 429 -> 退回 + 10 分钟冷却 ----------
test("i CC 429 -> 退回 DeepSeek，冷却期内下一次不再白打 CC", async () => {
  const h = harness({
    cc: () => J(429, { error: "rate_limited" }),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const r1 = await h.call(BODY());
    await r1.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:429>deepseek:200");

    const r2 = await h.call(BODY());
    await r2.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1, "冷却期内不许再打 CC");
    assert.equal(h.calls.ae[1].blobs[3], "deepseek:200");
  } finally { h.restore(); }
});

// ---------- j. 没传 max_tokens：**不许**被 clamp 成 16384 再当 note（fail-open） ----------
test("j 老客户端没传 max_tokens -> legacy -> DeepSeek（缺失 ≠ 16384）", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cmd-key" } });
  try {
    const b = BODY(); delete b.max_tokens;
    const res = await h.call(b, "IE", "");            // "" = 不发 X-ClassLive-Call
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 0, "缺字段不能推成 note");
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.deepseek[0].body.max_tokens, 16384, "发给上游的仍是 clamp 后的值");
  } finally { h.restore(); }
});

// ---------- t. DeepSeek 4xx -> CC 救援（预算 ×2） ----------
test("t DeepSeek 402 -> 用 CC 救一次，预算 ×2", async () => {
  const h = harness({
    deepseek: () => J(402, { error: "Insufficient Balance" }),
    cc: () => completion("cc", 10, 5),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY({ max_tokens: 700 }), "IE", "atom");
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.cc.length, 1, "atom 平时不走 CC，但 402 时必须有救援");
    assert.equal(h.calls.cc[0].body.max_tokens, 1400, "救援那次要翻倍");
    assert.equal(h.calls.ae[0].blobs[3], "deepseek:402>cmd:200");
  } finally { h.restore(); }
});

// ---------- v. 流式 402 -> 不许去救（救了也一定空转） ----------
test("v 流式 DeepSeek 402 -> 不试 CC，原样回 402（CN 直连）", async () => {
  const h = harness({
    deepseek: () => J(402, { error: "Insufficient Balance" }),
    // 就算 CC 忽略 stream 回一把 200 JSON，也不许被拿去当流式正文
    cc: () => completion("cc"),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY({ stream: true, max_tokens: 220 }), "CN", "");
    assert.equal(res.status, 402, "流式请求救不了，就老实回 402");
    assert.deepEqual(await res.json(), { error: "Insufficient Balance" });
    await h.settle();
    assert.equal(h.calls.cc.length, 0, "SSE 一定判 cmd:200:bad，白烧一次 CC 没意义");
    assert.equal(h.calls.ae[0].blobs[3], "deepseek:402");
  } finally { h.restore(); }
});

// ---------- v2. 流式标记是 truthy 非布尔（stream: 1）-> 同样不救 ----------
// 下游按 `if (body.stream)` 判流式；救援判据必须用同一口径，否则 `stream: 1`
// 会走进「把 CC 的 JSON 当 SSE」那条路（2026-11-09 OCR 审查抓到）。
test("v2 流式标记 truthy 非布尔 -> 不试 CC", async () => {
  const h = harness({
    deepseek: () => J(402, { error: "Insufficient Balance" }),
    cc: () => completion("cc"),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY({ stream: 1, max_tokens: 220 }), "CN", "");
    assert.equal(res.status, 402);
    await h.settle();
    assert.equal(h.calls.cc.length, 0);
  } finally { h.restore(); }
});

// ---------- u. 救援也失败 -> 原样回 DeepSeek 的 402 ----------
test("u DeepSeek 402 且 CC 也挂 -> 原样回 DeepSeek 的错误体", async () => {
  const h = harness({
    deepseek: () => J(402, { error: "Insufficient Balance" }),
    cc: () => J(402, { error: "no credit" }),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY({ max_tokens: 700 }), "IE", "atom");
    assert.equal(res.status, 402);
    assert.deepEqual(await res.json(), { error: "Insufficient Balance" }, "客户端要看到最初那个错");
    await h.settle();
    assert.equal(h.calls.ae[0].blobs[3], "deepseek:402>cmd:402");
  } finally { h.restore(); }
});

// ---------- n1. 默认白名单 = 客户端真正会发的那些类名（和 llm_client 对表） ----------
test("n1 默认白名单：note / polish / prep / recap-ref / recap 进 CC，其余全回 DeepSeek", () => {
  _resetCmdChat();                                    // 前面的用例可能留了冷却（模块级状态）
  const env = { CMD_CHAT_KEY: "k" };
  for (const c of ["note", "polish", "prep", "recap-ref", "recap"]) {
    assert.equal(useCmdChat(env, { max_tokens: 4000 }, c), true, `${c} 应该在白名单里`);
  }
  for (const c of ["atom", "chapter", "note-build", "classify", "seal", "merge",
                   "term", "keyentry", "live", "glossary"]) {
    assert.equal(useCmdChat(env, { max_tokens: 4000 }, c), false, `${c} 不许进 CC`);
  }
});

// ---------- l. atom / 章节：预算小 + 必须严格 JSON -> 一律回 DeepSeek ----------
test("l atom(700) / 章节(1400) 不回 CC —— 11-06 事故的直接判据", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cmd-key" } });
  try {
    for (const [cls, mt] of [["atom", 700], ["chapter", 1400]]) {
      const res = await h.call(BODY({ max_tokens: mt }), "IE", cls);
      await res.text();
      await h.settle();
      assert.equal(h.calls.cc.length, 0, `${cls} 不许走 CC（思考会吃掉 ${mt} 的预算）`);
    }
    assert.equal(h.calls.deepseek.length, 2);
  } finally { h.restore(); }
});

// ---------- m. 老客户端（不发 header）的兼容口径 ----------
test("m 老客户端不发 header：700 回 DeepSeek，4000 当 note 走 CC", async () => {
  const h = harness({ env: { CMD_CHAT_KEY: "cmd-key" } });
  try {
    const r1 = await h.call(BODY({ max_tokens: 700 }), "IE", "");
    await r1.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 0, "小预算的老调用不许进 CC");
    const r2 = await h.call(BODY({ max_tokens: 4000 }), "IE", "");
    await r2.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1, "4000+ 仍按 note 兜底（旧版本不至于失去 402 保护）");
  } finally { h.restore(); }
});

// ---------- n. content 空 -> 当失败（原来是记成 cmd:200 的成功） ----------
test("n CC 200 但 content 空 -> cmd:200:nocontent>deepseek:200", async () => {
  const h = harness({
    cc: () => J(200, { choices: [{ message: { role: "assistant", content: "" }, finish_reason: "stop" }],
                       usage: { prompt_tokens: 900, completion_tokens: 700 } }),
    deepseek: () => completion("ds", 7, 3),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY({ response_format: { type: "json_object" } }));
    await res.text();
    await h.settle();
    assert.equal(h.calls.deepseek.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200:nocontent>deepseek:200");
  } finally { h.restore(); }
});

// ---------- o. finish_reason=length -> 当失败（截断的 JSON 不许往下走） ----------
test("o CC 200 但 finish_reason=length -> cmd:200:length>deepseek:200", async () => {
  const h = harness({
    cc: () => J(200, { choices: [{ message: { role: "assistant", content: '{"points":[{"text":"被截' },
                            finish_reason: "length" }], usage: { prompt_tokens: 900, completion_tokens: 700 } }),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY({ response_format: { type: "json_object" } }));
    await res.text();
    await h.settle();
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200:length>deepseek:200");
    // ⚠️ blob9 记的是**最终服务的那家**的 finish_reason（这里是 DeepSeek 的 stop）——
    //    CC 那次的 length 只能从 `ev.up` 的标签看出来（上面那条断言就是它）。
  } finally { h.restore(); }
});

// ---------- p. 要 json_object 却回了散文 -> 当失败 ----------
test("p CC 200 但 content 不是 JSON（要了 json_object）-> cmd:200:notjson>deepseek:200", async () => {
  const h = harness({
    cc: () => completion("好的，以下是这段课的要点：……"),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY({ response_format: { type: "json_object" } }));
    await res.text();
    await h.settle();
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200:notjson>deepseek:200");
  } finally { h.restore(); }
});

// ---------- q. 5xx -> 短冷却（原来永不冷却，章节每次白等 10 s） ----------
test("q CC 5xx -> 退回 + 短冷却，下一次不再白打 CC", async () => {
  const h = harness({
    cc: () => J(502, { error: "bad gateway" }),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const r1 = await h.call(BODY());
    await r1.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:502>deepseek:200");
    const r2 = await h.call(BODY());
    await r2.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1, "5xx 之后必须进冷却");
  } finally { h.restore(); }
});

// ---------- r. AE 新列：finish / 可见字数 / 推理 token / 调用类 ----------
test("r AE 记 finish_reason、可见字数、推理 token、调用类", async () => {
  const h = harness({
    cc: () => J(200, {
      choices: [{ message: { role: "assistant", content: '{"points":[]}' }, finish_reason: "stop" }],
      usage: { prompt_tokens: 900, completion_tokens: 700,
               completion_tokens_details: { reasoning_tokens: 512 } },
    }),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY({ response_format: { type: "json_object" } }));
    await res.text();
    await h.settle();
    const dp = h.calls.ae[0];
    assert.equal(dp.blobs[8], "stop");
    assert.equal(dp.blobs[9], "note");
    assert.equal(dp.doubles[11], '{"points":[]}'.length, "可见字数 = 12");
    assert.equal(dp.doubles[12], 512, "推理 token 要能看见");
  } finally { h.restore(); }
});

// ---------- k. 成功路径的用量按 CC 的数字记 ----------
test("k CC 成功：/usage 记一次，token 数来自 CC", async () => {
  const h = harness({
    cc: () => completion("cc", 111, 22),
    env: { CMD_CHAT_KEY: "cmd-key" },
  });
  try {
    const res = await h.call(BODY());
    await res.text();
    await h.settle();
    assert.equal(h.calls.usage.length, 1);
    assert.equal(h.calls.usage[0].tokens_in, 111);
    assert.equal(h.calls.usage[0].tokens_out, 22);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200");
  } finally { h.restore(); }
});

test("CC 头预算按 max_tokens 分档：大预算笔记等 75 s，小预算仍 10 s，env 可覆盖", () => {
  assert.equal(cmdHeaderMs({}, { max_tokens: 14000 }), 75_000);
  assert.equal(cmdHeaderMs({}, { max_tokens: 4000 }), 75_000);
  assert.equal(cmdHeaderMs({}, { max_tokens: 3999 }), 10_000);
  assert.equal(cmdHeaderMs({}, { max_tokens: 900 }), 10_000);
  assert.equal(cmdHeaderMs({}, {}), 10_000);
  assert.equal(cmdHeaderMs({ CMD_CHAT_LONG_HEADER_MS: "120000" }, { max_tokens: 14000 }), 120_000);
  assert.equal(cmdHeaderMs({ CMD_CHAT_HEADER_MS: "30" }, { max_tokens: 900 }), 30);
});

test("大预算 CC 50 ms 才回头：小预算档会超时，大预算档等得到", async () => {
  const slow = (ms) => (body, n, signal) => new Promise((resolve, reject) => {
    const t = setTimeout(() => resolve(completion("长笔记")), ms);
    signal?.addEventListener("abort", () => { clearTimeout(t); reject(Object.assign(new Error("aborted"), { name: "AbortError" })); }, { once: true });
  });
  const env = { CMD_CHAT_KEY: "cmd-key", CMD_CHAT_HEADER_MS: "10", CMD_CHAT_LONG_HEADER_MS: "500" };
  let h = harness({ cc: slow(50), env });
  try {
    const res = await h.call(BODY({ max_tokens: 14000 }));
    assert.equal(res.status, 200);
    await res.text(); await h.settle();
    assert.equal(h.calls.deepseek.length, 0);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200");
  } finally { h.restore(); }
  h = harness({ cc: slow(50), env });
  try {
    const res = await h.call(BODY({ max_tokens: 2000 }));
    await res.text(); await h.settle();
    assert.equal(h.calls.ae[0].blobs[3], "cmd:timeout>deepseek:200");
  } finally { h.restore(); }
});

// ---------- w. 按调用类给 CC 补 reasoning_effort（2026-12-15：实时总结改走 CC，chapter / merge 补 off） ----------
// chapter / merge 默认走 DeepSeek；这里用 env CHAT_ROUTES 把它们切到 cc（同 `cl_admin route chapter cc` 的效果）。
const CC_ROUTES = "chapter=cc,merge=cc";
const viaCc = async (cls, env = {}) => {
  _resetRoutes();
  const h = harness({ env: { CMD_CHAT_KEY: "cmd-key", CHAT_ROUTES: CC_ROUTES, ...env } });
  try {
    const res = await h.call(BODY({ max_tokens: 1400, reasoning_effort: undefined }), "IE", cls);
    assert.equal(res.status, 200);
    await res.text();
    await h.settle();
    assert.equal(h.calls.cc.length, 1, `${cls} 应走 cc`);
    assert.equal(h.calls.deepseek.length, 0);
    return h.calls.cc[0].body;
  } finally { h.restore(); _resetRoutes(); }
};

test("w1 chapter / merge 走 cc：body 带 reasoning_effort:off；note 走 cc：一个字不加", async () => {
  assert.equal((await viaCc("chapter")).reasoning_effort, "off");
  assert.equal((await viaCc("merge")).reasoning_effort, "off");
  const note = await viaCc("note");
  assert.equal("reasoning_effort" in note, false, "note 不在表里：不补");
  assert.deepEqual(note.thinking, { type: "enabled" }, "其余字段照旧原样带过去");
  // 客户端自己带了 reasoning_effort 的不在表里的类：原样，不改不删
  _resetRoutes();
  const h = harness({ env: { CMD_CHAT_KEY: "cmd-key" } });
  try {
    await (await h.call(BODY(), "IE", "note")).text();
    await h.settle();
    assert.equal(h.calls.cc[0].body.reasoning_effort, "low");
  } finally { h.restore(); _resetRoutes(); }
});

test("w2 env CMD_REASONING 盖掉默认：换档 / 换类 / 空串 = 一个都不补", async () => {
  assert.equal((await viaCc("chapter", { CMD_REASONING: "chapter:low" })).reasoning_effort, "low");
  assert.equal("reasoning_effort" in (await viaCc("merge", { CMD_REASONING: "chapter:low" })), false, "env 整串覆盖，merge 不再补");
  assert.equal((await viaCc("note", { CMD_REASONING: "note:off" })).reasoning_effort, "off");
  assert.equal("reasoning_effort" in (await viaCc("chapter", { CMD_REASONING: "" })), false);
  // 纯函数：大小写 / 空格容忍；写错的档当没写；没有调用类不补
  assert.equal(cmdReasoningFor({}, "chapter"), "off");
  assert.equal(cmdReasoningFor({}, " Merge "), "off");
  assert.equal(cmdReasoningFor({}, "recap-ref"), "off", "课前回顾挑原句（12-16）：默认也关");
  assert.equal(cmdReasoningFor({}, "ask"), "off", "课后问答（12-16）：默认也关（基线 off：错指 0、召回 84%）");
  assert.equal(cmdReasoningFor({}, "atom"), "");
  assert.equal(cmdReasoningFor({}, ""), "");
  assert.equal(cmdReasoningFor({ CMD_REASONING: " chapter : OFF , merge:none" }, "chapter"), "off");
  assert.equal(cmdReasoningFor({ CMD_REASONING: "merge:none" }, "merge"), "", "none 不是 CC 认的档");
});

test("w3 DeepSeek 402 救援也按类补：chapter 救援带 off，atom 救援不带", async () => {
  const rescue = async (cls) => {
    _resetRoutes();
    const h = harness({
      deepseek: () => J(402, { error: "Insufficient Balance" }),
      cc: () => completion("cc", 10, 5),
      env: { CMD_CHAT_KEY: "cmd-key" },
    });
    try {
      const res = await h.call(BODY({ max_tokens: 700, reasoning_effort: undefined }), "IE", cls);
      assert.equal(res.status, 200);
      await res.text();
      await h.settle();
      assert.equal(h.calls.deepseek.length, 1, `${cls} 默认走 DeepSeek`);
      assert.equal(h.calls.cc.length, 1, "402 时用 CC 救一次");
      assert.equal(h.calls.ae[0].blobs[3], "deepseek:402>cmd:200");
      return h.calls.cc[0].body;
    } finally { h.restore(); _resetRoutes(); }
  };
  assert.equal((await rescue("chapter")).reasoning_effort, "off");
  assert.equal((await rescue("merge")).reasoning_effort, "off");
  assert.equal("reasoning_effort" in (await rescue("atom")), false);
});

// ---------- 「实际由谁写的」（总筹 12-16）：所有码、所有出口都回 x-classlive-up；会话号进 AE blob16；OR 供应商进 blob12 ----------
test("w 真码也回 x-classlive-up（成功 / 退回 / 两家都挂）；会话号 s_<hex> 进 AE blob16，形状不对留空", async () => {
  const sid = "s_0123456789ab";
  let h = harness({ env: { CMD_CHAT_KEY: "cmd-key" } });
  try {
    const res = await h.call(BODY(), "IE", "note", { "x-classlive-session": sid });
    await res.text(); await h.settle();
    assert.equal(res.headers.get("x-classlive-up"), "cmd:200");
    assert.equal(h.calls.ae[0].blobs[15], sid);
    assert.equal(h.calls.ae[0].blobs[3], "cmd:200");
    assert.equal(h.calls.ae[0].blobs[9], "note");
  } finally { h.restore(); }

  // cc 超时 → OpenRouter 接住：头里是完整退回链，OpenRouter 实际供应商进 blob12
  h = harness({
    cc: () => J(500, {}),
    openrouter: () => J(200, { provider: "InferenceNet", choices: [{ message: { content: "ok" }, finish_reason: "stop" }], usage: { prompt_tokens: 10, completion_tokens: 2 } }),
    env: { CMD_CHAT_KEY: "cmd-key", OPENROUTER_KEY: "or-key" },
  });
  try {
    const res = await h.call(BODY(), "IE", "note", { "x-classlive-session": "../etc" });
    await res.text(); await h.settle();
    assert.equal(res.headers.get("x-classlive-up"), "cmd:500>openrouter:200");
    assert.equal(h.calls.ae[0].blobs[15], "", "形状不对的会话号不记");
    assert.equal(h.calls.ae[0].blobs[11], "InferenceNet");
  } finally { h.restore(); }

  // 两家都挂（不退直连）：502 也带头
  h = harness({ cc: () => J(500, {}), openrouter: () => J(500, {}), env: { CMD_CHAT_KEY: "cmd-key", OPENROUTER_KEY: "or-key" } });
  try {
    const res = await h.call(BODY());
    await res.text(); await h.settle();
    assert.equal(res.status, 502);
    assert.equal(res.headers.get("x-classlive-up"), "cmd:500>openrouter:500");
    assert.equal(h.calls.deepseek.length, 0);
  } finally { h.restore(); }
});
