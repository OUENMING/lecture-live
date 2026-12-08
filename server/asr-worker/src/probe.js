// 亚洲供应商测速（2026-12-08 作者定：「中国区上课时同时测，但不发用户原文」）。
//
// 做法：中国区（PROBE_COUNTRIES）的实时翻译请求，按 PROBE_RATE 抽样；**真请求流完以后**，把它的 messages
// 过一遍 `shapeText`（每个英文词换成同长度的固定英文词、每个汉字换成固定汉字、数字换成 5，标点 / 空白 / 换行原样）
// —— 长度、中英比例、结构都跟真的一样，内容一个字不剩 —— 同时发给 PROBE_ARMS 里每一家，量首字 / 读完 / 缓存命中，
// 每家一条 AE 事件（path=/probe），和那条真请求共用配对号 `pair`。
//
// 为什么这样测才算数（设计依据见 docs/experiments/probe_asia_20261208/README.md）：
//   · 同机房同时刻：测速和真请求在同一次 Worker 调用里发（同一出口 → 同一个 OpenRouter 边缘节点），只晚 1–3 s。
//   · 对照臂：PROBE_ARMS 里必须有现役主力（or:inference-net/fp8）。它和真请求逐条配对 → 量出「合成句」本身的偏差；
//     别家只跟对照臂比（同一条合成句、同一时刻），偏差两边抵消。
//   · 不许改派：OpenRouter 臂一律 `order:[那一家] + allow_fallbacks:false`，回包里的 provider 字段记下来核对。
//   · 不中途掐：读完整条流（OpenRouter 文档：掐断的流拿不到缓存命中数、还按未命中计费）；max_tokens 取真请求的实际输出数。
//   · 合成系统提示对同一节课是同一串（真系统提示不变 → 合成的也不变）→ 前缀缓存的冷热跟真的一样走。
// 关：PROBE_ARMS 置空，或过了 PROBE_UNTIL（ISO 日期）自动停。

const COUNTRIES_DEFAULT = "CN,HK,MO";
const RATE_DEFAULT = 0.25;
const ARM_TIMEOUT_MS = 10_000;

/** 这条要不要测：开着、没过期、国家对、是实时翻译（流式小预算）、抽中。 */
export function probeWanted(env, ev, body, rnd = Math.random, now = Date.now()) {
  const arms = parseArms(env.PROBE_ARMS);
  if (!arms.length) return false;
  const until = Date.parse(String(env.PROBE_UNTIL || ""));
  if (!(until > now)) return false;
  const cc = String(ev?.country || "").toUpperCase();
  const list = String(env.PROBE_COUNTRIES || COUNTRIES_DEFAULT).split(",").map((s) => s.trim().toUpperCase());
  if (!cc || !list.includes(cc)) return false;
  if (body?.stream !== true || !(Number(body?.max_tokens) <= 400)) return false;
  const rate = Number(env.PROBE_RATE);
  return rnd() < (rate > 0 && rate <= 1 ? rate : RATE_DEFAULT);
}

/** "or:inference-net/fp8,or:alibaba,deepseek" → 合法的臂名（去重、最多 6 个）。 */
export function parseArms(raw) {
  const out = [];
  for (const s of String(raw || "").split(",").map((x) => x.trim().toLowerCase())) {
    if ((s === "deepseek" || /^or:[a-z0-9._/-]{2,60}$/.test(s)) && !out.includes(s)) out.push(s);
  }
  return out.slice(0, 6);
}

// 固定词表（按长度）：选常见词，分词数接近真讲课英文；只用来占位，不承载任何意思。
const WORDS = {
  1: ["a", "I"], 2: ["of", "to", "in", "is", "we", "it", "on", "as"],
  3: ["the", "and", "for", "you", "can", "are", "not", "but", "how", "one"],
  4: ["that", "this", "with", "have", "will", "they", "what", "from", "when", "more"],
  5: ["which", "there", "their", "about", "would", "these", "other", "price", "where", "first"],
  6: ["market", "should", "people", "number", "really", "change", "little", "public", "income", "second"],
  7: ["because", "between", "example", "another", "company", "general", "problem", "however", "results", "control"],
  8: ["question", "consider", "economic", "together", "although", "products", "interest", "positive", "evidence", "industry"],
  9: ["important", "different", "something", "therefore", "following", "available", "government", "structure", "community", "situation"],
  10: ["particular", "individual", "understand", "production", "investment", "difference", "throughout", "management", "especially", "regulation"],
  11: ["information", "development", "competition", "environment", "performance", "probability", "contractual", "measurement", "significant", "consumption"],
  12: ["relationship", "particularly", "distribution", "organization", "independence", "conservation", "contribution", "productivity", "intervention", "construction"],
};
const ZH = "我们今天来看一下这个问题的基本情况市场价格需求供给企业政府经济学理论模型数据分析结果说明因为所以如果那么但是还有就是可以需要重要部分方面关系变化影响作用条件时候时间这里那里什么怎么为什么已经开始然后最后其实比较一般";

let wordCounter = 0;   // 只在一次 shapeText 里用，开头清零 → 同一输入永远得到同一输出
function fillWord(len, upper) {
  let w = "";
  while (w.length < len) {
    const L = Math.min(12, len - w.length);
    const list = WORDS[L];
    w += list[wordCounter++ % list.length];
  }
  return upper ? w[0].toUpperCase() + w.slice(1) : w;
}

/** 抹掉内容、留下形状：英文词 → 同长度固定词；汉字 → 固定汉字（按出现序号轮换）；数字 → 5。确定性。 */
export function shapeText(s) {
  wordCounter = 0;
  let zi = 0;
  return String(s ?? "").replace(/[A-Za-zÀ-ɏ]+|[㐀-鿿豈-﫿]|\d/g, (m) => {
    if (/\d/.test(m)) return "5";
    if (/[㐀-鿿豈-﫿]/.test(m)) return ZH[zi++ % ZH.length];
    return fillWord(m.length, m[0] !== m[0].toLowerCase());
  });
}

/** 合成请求体：messages 全部 shapeText；max_tokens = 真请求的实际输出数（至少 8，不超过原上限）。 */
export function syntheticBody(body, realUsage) {
  const out = Number(realUsage?.completion_tokens) || 0;
  const cap = Number(body?.max_tokens) || 120;
  return {
    ...body,
    messages: (body?.messages || []).map((m) => ({ role: m.role, content: shapeText(typeof m.content === "string" ? m.content : "") })),
    max_tokens: Math.max(8, Math.min(cap, out || cap)),
    stream: true,
    stream_options: { include_usage: true },
  };
}

/** 发一臂、读完整条流：头 / 正文首字 / 读完的毫秒，供应商名，usage。超时 → status "timeout"。 */
export async function measureArm(send, b, timeoutMs = ARM_TIMEOUT_MS) {
  const ac = new AbortController();
  const t0 = Date.now();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  const out = { status: "", hdr: 0, first: 0, done: 0, prov: "", usage: null };
  try {
    const r = await send(b, ac.signal);
    out.hdr = Date.now() - t0;
    out.status = String(r.status);
    if (!r.ok || !r.body) { try { await r.body?.cancel(); } catch { /* 不要了 */ } return out; }
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += value;
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line.startsWith("data:")) continue;
        try {
          const o = JSON.parse(line.slice(5));
          if (o.provider && !out.prov) out.prov = String(o.provider).slice(0, 32);
          if (o.usage) out.usage = o.usage;
          if (o.error) out.status = "streamerr";
          if (!out.first && o.choices?.[0]?.delta?.content) out.first = Date.now() - t0;
        } catch { /* [DONE] */ }
      }
    }
    out.done = Date.now() - t0;
  } catch (e) {
    out.status = e?.name === "AbortError" ? "timeout" : "err";
  } finally {
    clearTimeout(timer);
  }
  return out;
}

/**
 * 跑一组测速。`sendArm(arm, body, signal)` 由 handler 给（OpenRouter 钉死一家 / DeepSeek 原样）；
 * `track(env, ev)` 写 AE。所有臂同时发。
 */
export async function runProbe(env, body, ev, realUsage, track, sendArm) {
  const arms = parseArms(env.PROBE_ARMS);
  if (!arms.length || !sendArm) return [];
  const b = syntheticBody(body, realUsage);
  const res = await Promise.all(arms.map((arm) => measureArm((bb, signal) => sendArm(arm, bb, signal), b)));
  res.forEach((r, i) => {
    const u = r.usage;
    track(env, {
      path: "/probe", name: ev.name, model: "probe", up: `probe:${arms[i]}:${r.status}`,
      ver: ev.ver, country: ev.country, colo: ev.colo, tz: ev.tz, finish: "", call_class: "probe", bill_to: "",
      or_prov: r.prov, hedge: "", pair: ev.pair || "",
      status: Number(r.status) || 0, ms: r.hdr, audio_s: 0,
      tokens_in: u?.prompt_tokens ?? 0, tokens_out: u?.completion_tokens ?? 0,
      cache_hit: u?.prompt_cache_hit_tokens ?? u?.prompt_tokens_details?.cached_tokens ?? 0,
      jev_q: 0, words: 0, first_ms: r.first, done_ms: r.done, max_tok: b.max_tokens, visible_chars: 0, reasoning_tok: 0,
      pair_first: ev.first_ms || 0, pair_tin: ev.tokens_in || 0, pair_hit: ev.cache_hit || 0,
    });
  });
  return res;
}
