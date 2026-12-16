// 课后 AI 中心 v0：问一节课（POST /v1/ai/ask，docs/PLAN-ai-hub-v0-slice-20261216.md）。
//
// 对外只有 `askRoute(request, env, ctx, ev, who, deps)`（handler.webRoute 鉴权 / 查码过了才调）；其余导出给测试用。
// 一次问答 = 钱包与限流一道闸（Passes /ai/ask-gate）→ 读整节 EN（R2，结课后缓存成一个对象）→
//   一次结构化调用（cc 优先、OpenRouter 唯一备用，deps.callModel 由 handler 注入）→ 核引文 → 记账 → SSE。
//
// 回包：
//   200 text/event-stream，每行 `data: <JSON>`：start{id} → (text{text} cite{refs})* → data-meta{…} → done；
//       上游失败：start → error{code:"upstream"} → done（不扣钱）。
//   问之前就知道的失败回普通 JSON：400 bad_body · 402 wallet_empty · 404 session_not_found · 410 session_deleted ·
//       413 too_long（整节太长，v0 一次读不完）· 429 rate_limited（每码每分钟 ASK_PER_MIN 问）· 502/503 upstream。
//
// 引文核对（plan §2）：模型给 {seq, quote}，quote 必须是那句里逐字抄的英文 ——
//   原位（或与相邻一句拼起来）找到 → verified；原位找不到、±ASK_MOVE_S 秒内别处找到 → moved（改指那里）；
//   规整后逐字找不到、但 quote 的词 ≥ FUZZY_MIN 出现在原句里 → verified（记进 cites_fuzzy，ASR 标点 / 大小写差异）；
//   都不行 → 丢掉（cites_dropped）。一段引文全丢 → 这段 verified:false，前端灰显「未核实」。
//   发出去的 Ref.quote 是按句号从原文重造的（quoteFor，同 web/src/lib/record/ref.ts），不是模型抄的那几个词。
//
// 前缀缓存（总筹 12-16 ⑤）：system = 固定说明 + 整节 `[seq] EN`，只由缓存对象决定 —— 同一节课每问逐字相同；
//   历史与问题在后面。改 ASK_SYSTEM / contextText 会让缓存全部失效一次，记得量 cache_hit。

import { SESSION_ID_RE } from "./web-session-core.js";
import { fetchLinesPage } from "./runner-routes.js";
import { sessionState } from "./web-materials.js";

export const ASK_Q_MAX = 500;
export const ASK_HISTORY_MAX = 4;
const ASK_HISTORY_TEXT_MAX = 2000;
const ASK_BODY_MAX = 16 * 1024;
export const ASK_MAX_TOKENS = 1500;
//: 整节最多读几个 R2 批对象：免费档一次调用 ≤1000 个子请求，留出 Passes / 账本 / 模型 / 记账的余量。
//  网页客户端 10 句一批 → 约 9000 句；老会话碎批（3 句一批）约 2700 句。超了回 413 too_long（v0 不分次读）。
export const ASK_MAX_OBJECTS = 900;
const ASK_PAGE = 450;
export const ASK_MOVE_S = 180;
const FUZZY_MIN = 0.8;
const FUZZY_WORDS = 4;
const CITES_PER_SEG = 3;
const SEGS_MAX = 6;
const CTX_V = 1;
//: 总截止（从进 askRoute 起）：前端 15 s 判超时，这里留 1 s 余量。cc 先试，剩下的给 OpenRouter。
const ASK_DEADLINE_MS = 14_000;
const ASK_CC_MS = 9_000;
const ASK_OR_MIN_MS = 3_000;

//: 计价（分 / 百万 token）。钱包按市场价扣、不按 cc 实际成本（总筹 12-16 ③）。
//  ⚠️ 下面三个是**保守占位**（按 OpenRouter deepseek/deepseek-v4.1-flash 标价往上取整）——**上线前现查**，
//  用 env AI_ASK_FEN_PER_MTOK_IN / _OUT / _CACHED 覆盖，不用改代码。
const FEN_PER_MTOK_IN = 200;
const FEN_PER_MTOK_CACHED = 50;
const FEN_PER_MTOK_OUT = 800;

export const ASK_SYSTEM = `你是课后学习助手。下面是一节课的逐句转录（语音识别，可能有错字），每行开头方括号里是句号，例如 [123]。
回答学生关于这节课的问题，规则：
1. 只根据转录回答，不用课外知识补充课上没讲的内容。
2. 回答分成 1–4 段，每段一个要点。每段的 cites 列出最直接支撑这段的句子，最多 3 条，只列你确定的：seq 是句号；quote 是从那一句里逐字照抄的 4–15 个英文词（不改写、不翻译、不跨句）。
3. 转录里没讲到这个问题（或只顺口提了一个词、没讲内容），found 设为 false，只给一段直说「这节课没讲到」，cites 留空，不要编。
4. 用简体中文回答，简洁，先给结论；公式、数字照原话。
只输出 JSON：{"found": true, "segments": [{"text": "...", "cites": [{"seq": 123, "quote": "..."}]}]}

课堂转录：
`;

// ---------------------------------------------------------------- 纯函数

const squash = (s) => String(s ?? "").normalize("NFKC").replace(/\s+/g, " ").trim();
/** 核对用的规整：NFKC、小写、非字母数字一律当空格（ASR 标点 / 大小写差异不算不同） */
export const fold = (s) => ` ${String(s ?? "").normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim()} `;
const words = (s) => fold(s).trim().split(" ").filter(Boolean);

/** 整节上下文（system 的后半）：只放有 EN 的句，按 seq 升序。同一份 lines → 逐字相同。 */
export function contextText(lines) {
  return lines.filter((l) => l.en && l.en.trim()).map((l) => `[${l.seq}] ${squash(l.en)}`).join("\n");
}

/** 消息：system（固定说明 + 整节，稳定前缀）→ 历史（交替）→ 问题。 */
export function buildMessages(lines, history, q) {
  const msgs = [{ role: "system", content: ASK_SYSTEM + contextText(lines) }];
  for (const h of history) msgs.push({ role: h.role, content: h.text });
  msgs.push({ role: "user", content: q });
  return msgs;
}

/** 请求体 → {sid, q, history} 或 {error}。 */
export function parseAskBody(b) {
  if (!b || typeof b !== "object" || b.v !== 1) return { error: "bad_body" };
  const sc = b.scope;
  if (!sc || sc.kind !== "session" || !SESSION_ID_RE.test(String(sc.session_id || ""))) return { error: "bad_body", detail: "scope" };
  const q = typeof b.q === "string" ? b.q.trim() : "";
  if (!q) return { error: "bad_body", detail: "q" };
  if (q.length > ASK_Q_MAX) return { error: "bad_body", detail: "q_too_long" };
  const raw = b.history === undefined ? [] : b.history;
  if (!Array.isArray(raw) || raw.length > ASK_HISTORY_MAX) return { error: "bad_body", detail: "history" };
  const history = [];
  for (const h of raw) {
    if (!h || (h.role !== "user" && h.role !== "assistant") || typeof h.text !== "string") return { error: "bad_body", detail: "history" };
    history.push({ role: h.role, text: h.text.slice(0, ASK_HISTORY_TEXT_MAX) });
  }
  return { sid: sc.session_id, q, history };
}

/** 模型正文 → {found, segments:[{text, cites:[{seq, quote}]}]}；形状不对回 null。 */
export function parseAnswer(content) {
  let o;
  try { o = JSON.parse(String(content || "").trim()); } catch { return null; }
  if (!o || typeof o !== "object" || !Array.isArray(o.segments)) return null;
  const segments = [];
  for (const s of o.segments.slice(0, SEGS_MAX)) {
    const text = typeof s?.text === "string" ? s.text.trim() : "";
    if (!text) continue;
    const cites = [];
    for (const c of Array.isArray(s.cites) ? s.cites : []) {
      const seq = Number(c?.seq);
      if (Number.isInteger(seq) && seq >= 1) cites.push({ seq, quote: typeof c?.quote === "string" ? c.quote : "" });
    }
    segments.push({ text, cites });
  }
  return { found: o.found !== false && segments.length > 0, segments };
}

/** 给 [a, b] 造引文（同 web/src/lib/record/ref.ts quoteFor；contracts/record-ref.cases.json 钉着）。 */
export function quoteFor(lines, a, b) {
  const i = lines.findIndex((l) => l.seq >= a);
  if (i < 0 || lines[i].seq > b) return null;
  let j = i;
  while (j + 1 < lines.length && lines[j + 1].seq <= b) j++;
  const q = { exact: squash(lines.slice(i, j + 1).map((l) => l.en).join(" ")).slice(0, 300) };
  if (i > 0) q.prefix = squash(lines[i - 1].en).slice(-32);
  if (j + 1 < lines.length) q.suffix = squash(lines[j + 1].en).slice(0, 32);
  return q;
}

// 一条引文 → {i, j, how}（how: exact / fuzzy / moved）或 null。lines 按 seq 升序。
function locate(lines, idx, cite) {
  const i0 = idx.get(cite.seq);
  const want = fold(cite.quote);
  if (i0 === undefined || want.trim().length === 0) return null;
  const has = (i, j) => fold(lines.slice(i, j + 1).map((l) => l.en).join(" ")).includes(want);
  if (has(i0, i0)) return { i: i0, j: i0, how: "exact" };
  // 跨到相邻一句（模型抄过了句界）：只认真跨的 —— 整段都在邻句里 = 句号指错了，交给下面的挪位
  if (i0 + 1 < lines.length && has(i0, i0 + 1) && !has(i0 + 1, i0 + 1)) return { i: i0, j: i0 + 1, how: "exact" };
  if (i0 > 0 && has(i0 - 1, i0) && !has(i0 - 1, i0 - 1)) return { i: i0 - 1, j: i0, how: "exact" };
  const t0 = Number(lines[i0].t);
  let best = null;
  for (let k = 0; k < lines.length; k++) {
    if (Number.isFinite(t0) && Math.abs(Number(lines[k].t) - t0) > ASK_MOVE_S) continue;
    if (!has(k, k)) continue;
    if (!best || Math.abs(k - i0) < Math.abs(best - i0)) best = k;
  }
  if (best !== null) return { i: best, j: best, how: "moved" };
  const qw = words(cite.quote);
  if (qw.length >= FUZZY_WORDS) {
    const lw = new Set(words(lines[i0].en));
    if (qw.filter((w) => lw.has(w)).length / qw.length >= FUZZY_MIN) return { i: i0, j: i0, how: "fuzzy" };
  }
  return null;
}

/** 核引文 → {segments:[{text, verified, refs:[Ref+status]}], stats}。 */
export function verifyCites(segments, lines, sid) {
  const idx = new Map(lines.map((l, i) => [l.seq, i]));
  const stats = { total: 0, dropped: 0, moved: 0, fuzzy: 0 };
  const out = segments.map((s) => {
    const refs = [];
    const seen = new Set();
    for (const c of s.cites) {
      stats.total++;
      const hit = locate(lines, idx, c);
      if (!hit) { stats.dropped++; continue; }
      const a = lines[hit.i].seq, b = lines[hit.j].seq;
      if (seen.has(`${a}-${b}`) || refs.length >= CITES_PER_SEG) continue;
      seen.add(`${a}-${b}`);
      if (hit.how === "moved") stats.moved++;
      if (hit.how === "fuzzy") stats.fuzzy++;
      const ref = { kind: "session", sid, seq: [a, b], status: hit.how === "moved" ? "moved" : "verified" };
      const ta = Number(lines[hit.i].t), tb = Number(lines[hit.j].t);
      if (Number.isFinite(ta) && Number.isFinite(tb) && ta >= 0 && tb >= ta) ref.t = [ta, tb];
      const q = quoteFor(lines, a, b);
      if (q) ref.quote = q;
      refs.push(ref);
    }
    return { text: s.text, verified: refs.length > 0, refs };
  });
  return { segments: out, stats };
}

/** 这一问扣几分（向上取整：宁可多扣一分也不白送）。cached 是 tokens_in 里命中缓存的那部分。 */
export function priceFen(env, { tokens_in = 0, tokens_out = 0, cache_hit = 0 }) {
  const p = (k, d) => { const v = Number(env?.[k]); return Number.isFinite(v) && v >= 0 ? v : d; };
  const hit = Math.min(cache_hit, tokens_in);
  const fen = ((tokens_in - hit) * p("AI_ASK_FEN_PER_MTOK_IN", FEN_PER_MTOK_IN)
    + hit * p("AI_ASK_FEN_PER_MTOK_CACHED", FEN_PER_MTOK_CACHED)
    + tokens_out * p("AI_ASK_FEN_PER_MTOK_OUT", FEN_PER_MTOK_OUT)) / 1e6;
  return Math.ceil(fen);
}

/** usage（DeepSeek / OpenRouter 两种写法）→ {tokens_in, tokens_out, cache_hit, reasoning}。 */
export function usageOf(u) {
  const n = (x) => (Number.isFinite(Number(x)) ? Number(x) : 0);
  return {
    tokens_in: n(u?.prompt_tokens), tokens_out: n(u?.completion_tokens),
    cache_hit: n(u?.prompt_cache_hit_tokens ?? u?.prompt_tokens_details?.cached_tokens),
    reasoning: n(u?.completion_tokens_details?.reasoning_tokens),
  };
}

/** 安装号 → sha256 前 12 位（遥测用：数设备，不留原文） */
export async function installTag(install) {
  if (!install) return "";
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(install)));
  return [...new Uint8Array(d)].slice(0, 6).map((b) => b.toString(16).padStart(2, "0")).join("");
}

export const sse = (events) => events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join("");

// ---------------------------------------------------------------- 上下文（整节 EN）

export const askCtxKey = (hash, sid) => `web/${hash}/sessions/${sid}/askctx.json`;

/**
 * 整节逐句（只要 seq / t / en，按 seq 升序）。
 * - 账本 404 / 410 原样回（`/state` 同一条判据：删了的课连缓存一起读不到）。
 * - 结了课才缓存：缓存带 lines_confirmed，账本那个数变了（或版本号变了）就重建；上课中每问现读、不写缓存。
 *   缓存放在这枚码的 `web/<hash>/` 前缀下 —— DELETE /v1/web/data 按前缀删时跟着一起删。
 * 回 {status, lines?, cached, objects, ms}；status 413 = 批对象超过 ASK_MAX_OBJECTS。
 */
export async function loadAskContext(env, hash, sid) {
  const t0 = Date.now();
  const st = await sessionState(env, hash, sid);
  if (st.status === 404 || st.status === 410) { await st.body?.cancel?.(); return { status: st.status }; }
  if (st.status !== 200) { await st.body?.cancel?.(); return { status: 502 }; }
  const meta = await st.json().catch(() => null);
  if (!meta) return { status: 502 };
  const confirmed = Number(meta.lines_confirmed) || 0;
  const ended = meta.state === "ended";
  const key = askCtxKey(hash, sid);
  if (ended) {
    const obj = await env.WEB_DATA.get(key);
    const c = obj ? await obj.json().catch(() => null) : null;
    if (c && c.v === CTX_V && c.confirmed_seq === confirmed && Array.isArray(c.lines)) {
      return { status: 200, lines: c.lines.map(([seq, t, en]) => ({ seq, t, en })), cached: true, objects: 1, ms: Date.now() - t0 };
    }
  }
  const rows = new Map();
  let cursor, objects = 0;
  for (;;) {
    if (objects >= ASK_MAX_OBJECTS) return { status: 413 };
    const page = await fetchLinesPage(env, { hash, sid, after: 0, cursor, pageLimit: Math.min(ASK_PAGE, ASK_MAX_OBJECTS - objects) });
    objects += page.objects;
    for (const [k, v] of page.rows) rows.set(k, v);
    if (!page.cursor) break;
    cursor = page.cursor;
  }
  const lines = [...rows.keys()].sort((a, b) => a - b).map((k) => {
    const r = rows.get(k);
    return { seq: r.seq, t: Number.isFinite(r.t) ? r.t : null, en: String(r.en || "") };
  });
  if (ended) {
    const body = JSON.stringify({ v: CTX_V, confirmed_seq: confirmed, lines: lines.map((l) => [l.seq, l.t, l.en]) });
    await env.WEB_DATA.put(key, body, { httpMetadata: { contentType: "application/json" } }).catch(() => {});
  }
  return { status: 200, lines, cached: false, objects, ms: Date.now() - t0 };
}

// ---------------------------------------------------------------- 路由

const jres = (status, obj, headers = {}) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json", ...headers } });

async function readBody(request) {
  if (Number(request.headers.get("content-length")) > ASK_BODY_MAX) return null;
  const text = await request.text().catch(() => "");
  if (new TextEncoder().encode(text).byteLength > ASK_BODY_MAX) return null;
  try { return JSON.parse(text); } catch { return null; }
}

/**
 * @param who  {hash, code, install}（webRoute 鉴权后的身份；install 只进遥测，不占设备名额）
 * @param deps {passes(env, path, payload) → Response, callModel(env, body, opts) → {ok, content, usage, up}, now?}
 */
export async function askRoute(request, env, ctx, ev, who, deps) {
  const now = deps.now || Date.now;
  const t0 = now();
  ev.call_class = "ask";
  ev.inst = await installTag(who.install);
  const b = parseAskBody(await readBody(request));
  if (b.error) return jres(400, b);

  // ① 钱包 + 每分钟限流（一次 DO 往返）
  let gate;
  try {
    gate = await (await deps.passes(env, "/ai/ask-gate", { code: who.code })).json();
  } catch {
    return jres(503, { error: "upstream", detail: "passes" });
  }
  if (!gate?.ok) {
    if (gate?.reason === "rate") return jres(429, { error: "rate_limited" }, { "retry-after": "60" });
    return jres(403, { error: gate?.reason || "forbidden" });
  }
  if (!(gate.fen_left > 0)) return jres(402, { error: "wallet_empty", limit: gate.limit || "month" });

  // ② 整节 EN
  if (!env.WEB_DATA || !env.WEB_SESSIONS) return jres(503, { error: "upstream", detail: "web_data" });
  const c = await loadAskContext(env, who.hash, b.sid);
  if (c.status === 404) return jres(404, { error: "session_not_found" });
  if (c.status === 410) return jres(410, { error: "session_deleted" });
  if (c.status === 413) return jres(413, { error: "too_long" });
  if (c.status !== 200) return jres(502, { error: "upstream", detail: "lines" });

  // ③ 一次结构化调用
  const id = `a_${crypto.randomUUID().replace(/-/g, "").slice(0, 16)}`;
  const body = {
    model: "deepseek-chat", temperature: 0, max_tokens: ASK_MAX_TOKENS,
    response_format: { type: "json_object" }, messages: buildMessages(c.lines, b.history, b.q),
  };
  const res = await deps.callModel(env, body, { deadline: t0 + ASK_DEADLINE_MS, ccMs: ASK_CC_MS, orMinMs: ASK_OR_MIN_MS, request, ev });
  ev.up = String(res.up || "");
  const ans = res.ok ? parseAnswer(res.content) : null;
  const meta = { ctx_ms: c.ms, ctx_objects: c.objects, ctx_cached: c.cached, lines: c.lines.length };
  if (!ans) {
    return new Response(sse([{ type: "start", id }, { type: "error", code: "upstream" },
      { type: "data-meta", upstream: ev.up, ms: now() - t0, ...meta }, { type: "done" }]),
      { status: 200, headers: { "content-type": "text/event-stream", "cache-control": "no-store" } });
  }

  // ④ 核引文
  const v = verifyCites(ans.segments, c.lines, b.sid);
  const u = usageOf(res.usage);
  Object.assign(ev, { tokens_in: u.tokens_in, tokens_out: u.tokens_out, cache_hit: u.cache_hit, reasoning_tok: u.reasoning });
  const fen = priceFen(env, u);
  // ⑤ 记账（不等它：记账失败不该让已经答出来的回答丢掉；失败只记日志）
  const bill = deps.passes(env, "/ai/usage", { code: who.code, product: "ask", fen, asks: 1, ...u })
    .then((r) => r.body?.cancel?.()).catch((e) => console.log(JSON.stringify({ ask: "usage_failed", msg: String(e).slice(0, 120) })));
  ctx?.waitUntil?.(bill);

  const events = [{ type: "start", id }];
  for (const s of v.segments) {
    events.push({ type: "text", text: s.text, verified: s.verified });
    events.push({ type: "cite", refs: s.refs });
  }
  events.push({
    type: "data-meta", found: ans.found, cites_total: v.stats.total, cites_dropped: v.stats.dropped,
    cites_moved: v.stats.moved, cites_fuzzy: v.stats.fuzzy, upstream: ev.up,
    tokens_in: u.tokens_in, tokens_out: u.tokens_out, cache_hit: u.cache_hit, fen, ms: now() - t0, ...meta,
  });
  events.push({ type: "done" });
  return new Response(sse(events), { status: 200, headers: { "content-type": "text/event-stream", "cache-control": "no-store" } });
}
