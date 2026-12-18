// ClassLive 定稿 ASR 代理：POST /v1/transcribe（audio/ogg Opus）-> {text, provider, model, ms, tried}
//
// 链：Groq 主力（v3 有额度用 v3，没有用 turbo —— 两个独立的每日桶，由 DO /plan 选；2.5 s）；
// 1.2 s 还没回就对冲启动千问（一次性免费额度，三个模型轮换，每个 3.5 s）；
// v3 当主力且两路都没拿到结果、预算还有剩 -> turbo 最后一道。
// 整条链总预算 5 s，客户端 6 s 截止前一定有回包。
// 日志只记供应商 / 模型 / 状态码 / 毫秒 —— **不记文本、不记音频**。
// 设计与出处：docs/PLAN-r2-cloud-final-asr.md §W、docs/RESEARCH-cloud-asr.md。
//
// 2026-10-17 另加两条独立的路（都不碰音频）：
//   POST /v1/soniox/key   实时转写：只发一把 Soniox 临时 key（查码 kind="rt"），客户端自己连 WebSocket。
//                         可选 body `{region:"us|jp|eu", purpose:"probe"}`：region 只在配了那个区的 key 时才听
//                         （没配 = 忽略回默认）；purpose=probe 发 15 s 会话上限的探测 key（事件里带 :probe，
//                         便于把探测与真上课的花费分开看）。
//                         `X-ClassLive-Client: web` 的请求另算一笔日额度（默认 5 h，`WEB_DAILY_RT_S` /
//                         码记录的 `daily_web_rt_s` 可调）：client_reference_id 带 `-web` 后缀回收进
//                         `rt_web_s`，领 key 时 max_session_duration 压到今日剩余，`web_rt_left_s` 回给网页（2026-11-17）。
//   POST /v1/jev          Jev 打分代付（通行码专属）。**中国区访客（国家 CN/HK/MO 或时区 Asia/Shanghai
//                         那一族）默认走 CommandCode**（secret `JEV_CC_KEY`），其余与换道失败一律回官方
//                         `JEV_KEY`；`ev.up` 记成 `jev-cc:200` / `jev-cc:403,jev:200`（2026-11-04）。
//   scheduled()           Cron（每小时）：把 Soniox 用量日志的音频秒按码名回收进 Passes 的 rt_s
//                         （网页领的 key 带 `-web` 后缀，那部分另记进 rt_web_s）

// ⚠️ **CHAIN 只在这里定义一处**；DO 从 /plan 请求里收，避免两处列表漂移。
// 前提（2026-10-11 用 Owen 的 key 实测）：这三个能调通；带日期的快照 404；fun-asr-flash 要 format 参数没调通 -> 不进链。
// 2026-11-19：`qwen3-asr-flash` 国际站免费额度用完（403 FreeTierOnly，11-17 07:11Z 起），移出链；
//   3.1 / 3.0 同日实测 200。DO 的 qwen_exhausted 早已跳过它，这里删掉是为了 DO 不可用的兜底路径也不白打一次。
const CHAIN = ["qwen-audio-3.1-asr-flash", "qwen-audio-3.0-asr-flash"];
const DO_NAME = "quota-v1";   // 要重置额度状态就改这个名字再部署

const MAX_BYTES = 512 * 1024;                 // 12 s 段约 42 KB
const INSTALL_OK = /^[0-9a-f]{32}$/;
// 每次上游调用的超时 = min(供应商上限, 剩余总预算)；总预算从进入 handler 那一刻算（含读 body、问 DO）。
const T = { groq: 2500, qwen: 3500, hedge: 1200, total: 5000 };   // ms
const SECONDS_DEFAULT = 12, SECONDS_MAX = 60;   // X-Audio-Seconds 缺失 / 非法时按 12 s 段计

const GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions";
// 新加坡（国际站）而非北京：上课时段北京网关 2.8–5.9 s，新加坡同模型网关 0.34 s、总 p50 1.5 s（RESEARCH §15.2）。
// 三个模型在国际站同样能调通、请求体不变、错误码同一份（官方 error-code 页）。
const QWEN_URL = "https://dashscope-intl.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation";

const NO_SPEECH = 0.6;        // 全段高于它 -> 静音，Groq 会幻觉 "Thank you."
const DEGENERATE_CR = 2.4;    // 压缩比高于它 -> 重复退化
const FREE_TIER_ONLY = "AllocationQuota.FreeTierOnly";   // 唯一算「额度用完」的 code（官方 error-code 页）
const NO_WORDS = "ASR_RESPONSE_HAVE_NO_WORDS";

class Skip extends Error {}

// ---- 本 isolate 的短租（2026-10-15）----
// 两个 DO 都在欧洲：中国用户落 HKG，问一次约 210 ms（70 条 trace 的 p50）。查码与选路已经并行，
// 但上游仍要等两者里慢的那个。这里让「本 isolate 60 s 内问过」的请求不等：
//   选路：拿上次的 plan 直接起跑，同时照常发 /plan（照常预扣额度、刷新租约）—— 记账不变，决定最多旧 60 s。
//         任何会改选路的 report（冷却 / 额度用完 / 国家被拦）当场作废；作废之后才回来的旧 /plan 不写回（gen）。
//   查码：本 isolate 60 s 内放行过的（码, 设备）不等查码就起上游，但**回包前**仍等查码结果，被拒照拒、不记用量。
//         代价：刚吊销的码最多再花掉一次上游调用。没放行过的码照旧先查后调 —— 随机码刷不动上游。
// isolate 回收就全丢，最坏退回原来的「并行两个来回」。
const lease = { plan: new Map(), pass: new Map(), ms: 60_000, gen: 0 };
// 测试用：清空并设租期（0 = 关掉，退回逐次问 DO）。
export function _leaseForTests(ms) { lease.plan.clear(); lease.pass.clear(); lease.ms = ms; lease.gen += 1; }
const fresh = (at) => at !== undefined && Date.now() - at < lease.ms;

function planFor(env, ctx, seconds, country) {
  const gen = lease.gen;
  // ℹ️ 2026-12-02 审查核过：记账不欠 —— 下面的 getPlan 每次都按**这一次的 seconds** 真发（命中租约时放 waitUntil），
  // 租约只省「等回包」那一下；按 country 复用的只是选路结果。
  const asked = getPlan(env, seconds, country).then((p) => {
    if (!p.fallback && gen === lease.gen) lease.plan.set(country, { plan: p, at: Date.now() });
    return p;
  });
  const hit = lease.plan.get(country);
  if (hit && fresh(hit.at)) { ctx?.waitUntil?.(asked); return Promise.resolve(hit.plan); }
  return asked;
}
   // 这条路没拿到可用结果，交给另一条

const json = (status, obj, headers = {}) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json", ...headers } });

// 带超时的 fetch：超时 / 父信号 abort 都会中断；响应体也在超时覆盖范围内读完。
async function timedFetch(url, init, cap, parent, deadline) {
  const ms = Math.min(cap, deadline - Date.now());
  if (ms <= 0) throw new Error("budget exhausted");
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), ms);
  if (parent.aborted) ac.abort();
  const onParent = () => ac.abort();
  parent.addEventListener("abort", onParent, { once: true });
  try {
    const res = await fetch(url, { ...init, signal: ac.signal });
    const text = await res.text();
    let body = null;
    try { body = JSON.parse(text); } catch { /* 非 JSON */ }
    return { status: res.status, headers: res.headers, body };
  } finally {
    clearTimeout(timer);
    parent.removeEventListener("abort", onParent);
  }
}

function toBase64(buf) {
  const bytes = new Uint8Array(buf);
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

import { gitMirror, isGitPath } from "./git-mirror.js";
import { raceFirst } from "./fast-race.js";
import { probeWanted, runProbe } from "./probe.js";
import { TURBO, V3 } from "./quota-core.js";
import { CODE_RE } from "./passes-core.js";
import { preflight, withCors } from "./cors.js";
import { checkWebPrompt } from "./prompt-guard.js";
import {
  MAX_BODY_BYTES, MAX_LINES_PER_BATCH, MAX_SESSION_S, SESSION_ID_RE, codeHashHex, normalizeCourse, SIG_BODY_MAX,
} from "./web-session-core.js";
import { UPSTREAMS, defaultRoutes, mergeRoutes, parseRoutes, resolveRoute } from "./routes.js";
import { adminTail } from "./admin-tail.js";
import { TERMS_KINDS, adminTermsAll, adminTermsSeed, adminTermsStats, coursePoolRoute, matchTermsPath, mergeSessionTerms, termsRoute } from "./web-terms.js";
import { DATA_KINDS, adminWeb, dataRoute, matchDataPath, purgeTestData } from "./web-telemetry.js";
import { docRoute } from "./doc-routes.js";
import { askRoute, askUpstream, _resetAskWarm, priceFen } from "./ai-ask.js";
import { MATERIALS_KINDS, matchMaterialsPath, materialsRoute } from "./web-materials.js";
import { RECAP_KINDS, attachSessionTitles, matchRecapPath, webRecapRoute } from "./web-recap.js";
import { artifactRoute, hubSend, hubFetch, matchArtifactPath, runnerRoute, webLinesGetRoute, withTimeout } from "./runner-routes.js";
import { KEY_TTL_S, PROBE_MAX_SESSION_S, REGION_NAMES, STT_RT_MODEL, configuredRegions, collectUsage,
         maxSessionS, mintTempKey, pickRegion, regionKey, webRef, wsUrl } from "./soniox-core.js";

// ---- 一人一码（docs/PLAN-passkey.md）----
const PASSES_NAME = "passes-v1";
const DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions";

// ---- 翻译上游：OpenRouter 快速通道（2026-10-17 实测）----
// 同一模型直连 DeepSeek 官方，都柏林首字 p50 0.97 s；经 OpenRouter 落到 InferenceNet / Crusoe / Together
// 只要 0.40–0.46 s。只把「实时翻译 / 草稿」（stream + max_tokens ≤ 400）送过去：课后精修一次几千 token，
// 快这几百毫秒没意义，还多一个可能挂的中间商。
// 中国用户离 DeepSeek 近（HKG），绕美国反而慢，所以 FAST_LLM_SKIP 默认 CN,HK,MO。
// 快速上游不配合（抛错 / 响应头超时 / 非 2xx）就静默用**原 body** 走 DeepSeek；已经开始往客户端流的不再退。
// key 错 / 额度用完（401/402/403）在本 isolate 冷却 10 分钟，免得每句都白试一次。
const OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions";
const FAST_LLM_MODEL_DEFAULT = "deepseek/deepseek-v4.1-flash";
const FAST_LLM_ORDER_DEFAULT = "inference-net/fp8,crusoe/fp8,together";
const FAST_LLM_SKIP_DEFAULT = "CN,HK,MO";
const FAST_LLM_MAX_TOKENS = 400;             // 实时翻译 / 草稿；精修 4000 不绕道
// 网页版只做实时翻译：`X-ClassLive-Client: web` 的请求 max_tokens 封顶到这里（桌面仍是 LLM_MAX_TOKENS）。
const PREP_MAX_TOKENS = 4000;                  // 课件→候选术语（桌面 prep 同口径）；网页只有过了 prep 白名单的请求才拿得到
const maxTokensCap = (web, callClass = "") =>
  (web ? (callClass === "prep" ? PREP_MAX_TOKENS : FAST_LLM_MAX_TOKENS) : LLM_MAX_TOKENS);
const FAST_LLM_HEADER_MS = 1500;             // 只等响应头（OpenRouter 等供应商首字节才回头）；实测 max 0.78–2.8 s
const FAST_LLM_COOLDOWN_MS = 10 * 60_000;
const FAST_LLM_COOLDOWN_STATUS = new Set([401, 402, 403]);
// ⭐ 首字对冲（2026-12-08，见 fast-race.js）：`FAST_LLM_HEDGE` = "deepseek" 或 "or:<供应商 slug>"（如 or:wafer/us）；
//    不配 = 老行为（等头 FAST_LLM_HEADER_MS 再退 DeepSeek）。配了以后主路不再 1.5 s 掐头，而是 HEDGE_MS 起备路、
//    谁先出正文首字用谁；两路都没首字到 FIRST_CAP_MS 才算失败（照旧退 DeepSeek）。
const FAST_LLM_HEDGE_MS = 800;
const FAST_LLM_FIRST_CAP_MS = 8000;
let fastLlmDownUntil = 0;                    // 本 isolate 内存：跟 lease 一样，回收就丢
// 测试用：清掉冷却。
export function _resetFastLlm() { fastLlmDownUntil = 0; }

// ---- 长文生成通道：CommandCode（2026-11-05 作者定；2026-11-07 收窄到「笔记类」；2026-11-17 变成可切）----
// **只有生成式长文**（课后笔记 / 精修 / prep）默认先走 CommandCode 的 OpenAI 兼容端
// （`/provider/v1/chat/completions`，同一把 CMD key，模型钉死 `deepseek/deepseek-v4.1-flash`）；
// 非 2xx / 响应头超时 / 断流 → **退回原来的 DeepSeek 直连**。
// ⭐ 2026-11-17 起「哪个调用类走哪家」由**路由表**决定（唯一定义点 `routes.js`，三家：deepseek / cc / opencode）：
//    一条命令就能切（`scripts/cl_admin.py route note opencode`），不用改代码、不用重新部署。
// 为什么要这条：2026-11-05 06:59Z DeepSeek 余额归零，直连长调用全 402（笔记 / 章节 / atom 全灭），
// 而短翻译有 OpenRouter 兜着。这条给长调用也加一条独立记账的上游。
// ⚠️ 短翻译（stream 且 ≤400 tokens）**不走这里**：CC 首字实测 1.3 s，OpenRouter 只要 ~0.46 s。
// ⚠️ body 不用改，只把 `model` 换成 CC 的 ID（两家模型 ID 不通用）—— **但"收"不等于"照做"**：
//    CC 会忽略 `thinking:{"type":"disabled"}`（其 issue #697，2026-09-09 复测仍未修），DeepSeek
//    V4.1-Flash 因此默认开思考；推理 token 计入 `completion_tokens` 并吃 `max_tokens`。
//    `response_format` 也不保证生效（issue #685 曾直接 400，仍 open）。所以走这条通道的调用
//    **必须能在预算被吃掉时重来**，见 `routes.js` 的路由表与 `cmdContentTag`。
//    2026-12-15 起：CC 认 `reasoning_effort:"off"`，按调用类补在 `cmdChatBody`（表 `CMD_REASONING`，默认只有 chapter / merge）。
const CMD_CHAT_URL = "https://api.commandcode.ai/provider/v1/chat/completions";
const CMD_CHAT_MODEL_DEFAULT = "deepseek/deepseek-v4.1-flash";
const CMD_CHAT_HEADER_MS = 10_000;           // 只等响应头；正文另有「断流 = 失败」兜底（见 cmdChatAttempt）
//: ⭐ 2026-11-30：**大预算**（max_tokens ≥ CMD_CHAT_LONG_TOKENS，= 课后笔记的复习块 12000–16384）等得更久。
//    CC 是非流式、**写完才回响应头**：11-30 实测 4 次 14000 预算 31 / 44 / 47 / 57 s 才回头，全是 200 + stop，
//    而 10 s 的头预算让 11-23~11-30 的 99 次大预算笔记调用 **全部** `cmd:timeout` 再退 DeepSeek（每次白等 10 s）。
//    小预算（atom 900 / chapter 2000 / verify 2000）照旧 10 s：CC 开着思考，小预算多半被推理吃光（同日实测 2000 预算
//    16–20 s 回 502「whole output spent on reasoning」），等久了只是更晚失败；atom/chapter 客户端只给 20 s。
//    ⚠️ 上限受客户端单次 `NOTE_DEADLINE_S`（3.14.0 及以前 = 90 s）约束：75 s 内回不来还剩一点时间退 DeepSeek，
//       不够的话客户端那次重试会因为 CC 冷却直接走 DeepSeek，不会整块丢。作者 11-30 定：笔记可以写久一点。
const CMD_CHAT_LONG_HEADER_MS = 75_000;
const CMD_CHAT_LONG_TOKENS = 4000;
export function cmdHeaderMs(env, body, probe = {}) {
  if (probe.headerMs) return probe.headerMs;   // 测试码 A/B 专用（见 testProbe）
  const big = (Number(body?.max_tokens) || 0) >= (Number(env?.CMD_CHAT_LONG_TOKENS) || CMD_CHAT_LONG_TOKENS);
  return big ? (Number(env?.CMD_CHAT_LONG_HEADER_MS) || CMD_CHAT_LONG_HEADER_MS)
             : (Number(env?.CMD_CHAT_HEADER_MS) || CMD_CHAT_HEADER_MS);
}
const CMD_CHAT_UA = "ClassLive/0.0 (+https://github.com/OUENMING/lecture-live)";
//: **按调用类路由，不按 token 上限路由**（2026-11-07）。
//    ⚠️ 原来的判据是 `max_tokens > 400`，把 700 的 atom / 1400 的章节也送进了 CC。而 CC 不认
//       `thinking:{"type":"disabled"}`（其 issue #697，2026-09-09 复测仍未修）—— DeepSeek V4.1-Flash
//       默认开思考，推理 token 计入 `completion_tokens` 并吃掉 `max_tokens`：
//       700 的预算被吃穿 → content 空（JSON mode 洗成空格）或半截 JSON。
//       11-06 实测：44 次 CC 调用 25 次 content 坏；同一 prompt 直连 DeepSeek 最大只用 564 token、0 失败。
//    只有"生成式长文、能容忍一次重来"的调用适合 CC（思考对它反而是加分）。
//: 走长调用主通道的默认调用类 —— **表本身在 `routes.js` 的 `defaultRoutes`**（唯一定义点），
//    这里只留注释：**必须和 `llm_client.headers(call_class=…)` 传的名字对得上**：
//    note = 课后笔记链（`obsidian_writer` 三个出口）；polish = 整课精修；prep = 课前准备。
//    其余（atom / chapter / classify / seal / merge / term / note-build / recap / keyentry）
//    默认一律 DeepSeek 直连 —— 更快，且 DeepSeek 4xx 时下面的救援会兜住。
//    要改就 `cl_admin.py route note opencode`（或 env `CHAT_ROUTES`），别改这张默认表。
//: 401/402/403/429 冷却 10 分钟 —— CC 下线时别让每次笔记 / 每个窗口都先白打一次（同 fastLLM 的理由）。
const CMD_CHAT_COOLDOWN_MS = 10 * 60_000;
//: 超时 / 5xx 只短冷却：这两种多半是抖动，10 分钟太长会把好通道一起关掉。
//    ⚠️ 不冷却的话，章节那种"每次白等 10 s"的失败会一节重复十几次（11-06 实测 10/10）。
const CMD_CHAT_SHORT_COOLDOWN_MS = 60_000;
//: content 连续坏到这个次数 → 按长冷却处理（说明这条通道的输出契约已经不成立）。
const CMD_CHAT_BAD_STREAK = 2;
//: 正文预算（响应头已经到了之后）。⚠️ 只有响应头超时的话，慢滴流能把正文无限拖住。
const CMD_CHAT_BODY_MS = 30_000;
const CMD_CHAT_COOLDOWN_STATUS = new Set([401, 402, 403, 429]);
//: DeepSeek 回这些状态 = 这条通道当下不可用（余额 / 额度 / key），用 CC 救一次。
const DS_RESCUE_STATUS = new Set([401, 402, 403, 429]);
//: 每家长调用上游一份冷却状态（本 isolate 内存，回收就丢）。`down` = 冷却到哪个时刻，`bad` = content 连坏几次。
const cmdState = { down: 0, bad: 0 };
const ocState = { down: 0, bad: 0 };
const orChatState = { down: 0, bad: 0 };   // cc 的兜底 OpenRouter（非流式长调用；实时翻译那条另记 fastLlmDownUntil）
//: 测试码能点名的上游（`X-ClassLive-Route`）= 路由表的三家 + openrouter（12-18，只给测试码，见 chat()）
const FORCE_UPSTREAMS = new Set([...UPSTREAMS, "openrouter"]);
export function _resetCmdChat() { cmdState.down = 0; cmdState.bad = 0; orChatState.down = 0; orChatState.bad = 0; }
export function _resetOpenCode() { ocState.down = 0; ocState.bad = 0; }

// ---- 第三家上游：OpenCode Go（2026-11-17 作者定；`cl_admin route note opencode` 才会用上）----
// 同一套体量：OpenAI 兼容端、模型 `deepseek-v4.1-flash`（2026-11-17 实查 `/zen/go/v1/models` 有这个 id）。
// ⚠️ **必须带 `x-opencode-session`**（不带回 400 MissingSessionID）：官方说稳定的 session 有利于路由与缓存，
//    所以取 `classlive-<调用类>-<install 头前 8 位 sha256 或 "anon">` —— 同一安装同一调用类稳定。
// ⚠️ `user-agent` 用 `CMD_CHAT_UA`（官方要求自报 UA，别用通用库名）。
// ⚠️ **只走非流式**（与 cc 同一条闸，见 `pickChatUpstream`）：实时翻译 / 草稿首字等不起。
// ⭐ 与 cc 不同：Go **认** `thinking`（实测 disabled → 推理 0），所以原样转发、缺省补 disabled（见 `openCodeBody`）。
const OPENCODE_URL = "https://opencode.ai/zen/go/v1/chat/completions";
const OPENCODE_MODEL_DEFAULT = "deepseek-v4.1-flash";
//: 口径同 CC：先等响应头，再换正文预算；超时 / 断流都算失败（退回 DeepSeek）。
const OPENCODE_HEADER_MS = 10_000;
const OPENCODE_BODY_MS = 30_000;
//: ⭐ 2026-12-05（作者定：笔记优先 opencode，给足时间，不行再换 cc）：大预算（≥ CMD_CHAT_LONG_TOKENS）等得久 ——
//    Go 也是非流式、写完才回头，11-30 实测 14000 预算 p50 约 36 s。
//    客户端单次上限 `NOTE_DEADLINE_S`：3.14.1 起 150 s → 等 135 s（12-08 作者定，原 110）；更老的 90 s → 只等 75 s（再久客户端先断）。
const OPENCODE_LONG_HEADER_MS = 135_000;
const OPENCODE_LONG_HEADER_OLD_MS = 75_000;
//: 客户端版本 ≥ 3.14.1（单次笔记上限 150 s 的第一版）？版本串取不到 / 形状不合 → 当老客户端（保守）。
export function client150(ver) {
  const m = /^(\d+)\.(\d+)\.(\d+)/.exec(String(ver || ""));
  if (!m) return false;
  const [a, b, c] = m.slice(1).map(Number);
  return a > 3 || (a === 3 && (b > 14 || (b === 14 && c >= 1)));
}
//: ⭐ 2026-12-08（作者定：opencode 再给长点，160 s）：客户端在 `X-ClassLive-Deadline` 里**自己报**单次上限（秒），
//    Worker 留出上限的 10%（至少 5 s、至多 40 s）再等、封顶 OPENCODE_LONG_MAX_MS —— 504 一定比客户端先到，重试才接得上。
//    runner 报 200 s → 160 s；报 150 s → 135 s（与不报头的 3.14.1+ 桌面一致）；碎句合并这类短上限（几十秒）→ 按比例短等。
const OPENCODE_LONG_MAX_MS = 160_000;
const deadlineMarginS = (d) => Math.min(40, Math.max(5, d * 0.1));
export function declaredDeadlineS(raw) {
  const s = String(raw || "").trim();
  if (!/^\d{1,4}$/.test(s)) return 0;
  const n = Number(s);
  return n >= 30 && n <= 1800 ? n : 0;
}
export function openCodeHeaderMs(env, body, ver = "", deadlineS = 0) {
  const big = (Number(body?.max_tokens) || 0) >= (Number(env?.CMD_CHAT_LONG_TOKENS) || CMD_CHAT_LONG_TOKENS);
  if (!big) return Number(env?.OPENCODE_HEADER_MS) || OPENCODE_HEADER_MS;
  if (deadlineS > 0) {
    const cap = Number(env?.OPENCODE_LONG_MAX_MS) || OPENCODE_LONG_MAX_MS;
    return Math.round(Math.min(cap, (deadlineS - deadlineMarginS(deadlineS)) * 1000));
  }
  return client150(ver) ? (Number(env?.OPENCODE_LONG_HEADER_MS) || OPENCODE_LONG_HEADER_MS)
                        : (Number(env?.OPENCODE_LONG_HEADER_OLD_MS) || OPENCODE_LONG_HEADER_OLD_MS);
}
const openCodeHashes = new Map();   // install -> sha256 前 8 位（isolate 内复用，别每个请求算一遍）

// ---- 上游路由表（唯一定义点是 routes.js；这里只负责「表从哪来」和「闸在哪」）----
// 来源优先级：Passes DO 里存的表（`cl_admin route …` 写）> env.CHAT_ROUTES > 默认表（routes.defaultRoutes）。
// isolate 缓存 60 s：DO 在欧洲，一次来回约 200 ms，不能让每个请求都先垫上它。
// ⚠️ 宁可旧 60 s 也不能把选路搬到请求路径上阻塞（同文件头「短租」的理由）。
const ROUTES_TTL_MS = 60_000;
const ROUTES_FAIL_TTL_MS = 5_000;
let routesCache = { at: 0, table: null };
export function _resetRoutes() { routesCache = { at: 0, table: null }; }

const envRoutes = (env) => parseRoutes(env?.CHAT_ROUTES);

async function chatRoutes(env) {
  if (routesCache.table && Date.now() - routesCache.at < ROUTES_TTL_MS) return routesCache.table;
  let stored = null, failed = false;
  try {
    const r = await passes(env, "/admin/routes/get", {});
    if (r.ok) stored = parseRoutes((await r.json())?.routes);   // 形状不合 -> 当没有（回 env / 默认）
    else failed = true;
  } catch { failed = true; }
  const table = mergeRoutes(defaultRoutes(env), envRoutes(env), stored);
  // DO 读失败：兜底表只缓存 5 s（OCR 11-17：缓存满 60 s = 刚设的路由被一次抖动压一分钟）
  routesCache = { at: Date.now() - (failed ? ROUTES_TTL_MS - ROUTES_FAIL_TTL_MS : 0), table };
  return table;
}

//: 表里说哪家 + 三道闸（流式 / key / 冷却）。**纯函数**：表从参数来，方便判据直接喂。
//  任何一条不满足都回 deepseek —— 表写错、key 没配、上游在冷却，都只是「这条路不通」，不是错误。
export function chatUpstream(env, routes, body, callClass = "", rawMaxTok = undefined, { backup = true } = {}) {
  if (body?.stream) return "deepseek";      // 流式（实时翻译 / 草稿）永远不走 cc / opencode
  const want = resolveRoute(routes, callClass, { max_tokens: rawMaxTok === undefined ? body?.max_tokens : rawMaxTok });
  if (want === "cc") {
    if (ccReady(env)) return "cc";
    return (backup && backupUpstream(env, "cc", body)) || "deepseek";
  }
  if (want === "opencode") {
    if (ocReady(env)) return "opencode";
    return (backup && backupUpstream(env, "opencode", body)) || "deepseek";
  }
  return "deepseek";
}

const ccReady = (env) => !!(env.CMD_CHAT_KEY || env.JEV_CC_KEY) && Date.now() >= cmdState.down;
const ocReady = (env) => !!env.OPENCODE_GO_KEY && Date.now() >= ocState.down;
const orChatReady = (env) => !!env.OPENROUTER_KEY && Date.now() >= orChatState.down;

//: ⭐ 2026-12-05（作者定：尽量少花 DeepSeek 官方直连的钱）：cc / opencode 是**订阅额度**，DeepSeek 直连按量扣钱。
//    主通道不可用（冷却 / 额度用完 / 很快就失败）时，先换另一家订阅通道，两家都不行才退 DeepSeek。
//    · opencode → cc：**只给大预算**（≥ CMD_CHAT_LONG_TOKENS）。cc 关不掉思考，小预算会被推理吃光（见 cmdHeaderMs 注释）。
//    · cc → ~~opencode~~ **OpenRouter 同款模型**（2026-12-16 Owen 定）：opencode 12-14 到期；OpenRouter 也失败 → 回 502，
//      不退 DeepSeek 直连（见 chat() 的 `noDirect`）。没配 OPENROUTER_KEY 才照旧退直连（防配置缺失整层全灭）。
//    · 主通道**超时**之后不换（见 handler 里的调用处）：大预算一次就等了 75 s，客户端单次 150 s，不够再等一家。
//    回上游名，或 "" = 没有可换的。
export function backupUpstream(env, primary, body) {
  if (primary === "opencode") {
    const big = (Number(body?.max_tokens) || 0) >= (Number(env?.CMD_CHAT_LONG_TOKENS) || CMD_CHAT_LONG_TOKENS);
    return big && ccReady(env) ? "cc" : "";
  }
  // 2026-12-16（Owen 定）：cc 的备用只剩 OpenRouter 同款模型，不再换 opencode（订阅 12-14 到期，备用链里白打 403）
  if (primary === "cc") return orChatReady(env) ? "openrouter" : "";
  return "";
}

//: 生产路径：等一下表（60 s 一次），再过闸。
//   ⚠️ 流式在**读表之前**就短路：实时翻译 / 草稿一个字都不用表（永远不走 cc / opencode），
//      没必要为首字去问一次 DO（同文件头「短租」的理由）。
async function pickChatUpstream(env, body, callClass, rawMaxTok) {
  if (body?.stream) return "deepseek";
  return chatUpstream(env, await chatRoutes(env), body, callClass, rawMaxTok);
}

//: 哪些码能用 `X-ClassLive-Route` 单请求指定上游（只给测试码；真用户不行）。
export function routeOverrideAllowed(env, name) {
  const allow = String(env?.ROUTE_OVERRIDE_PASSES ?? "test1")
    .split(",").map((x) => x.trim().toLowerCase()).filter(Boolean);
  return !!name && allow.includes(String(name).toLowerCase());
}

//: install 头 -> session 里的那 8 位（sha256 前 4 字节；缺失 / 形状不合就是 "anon"）。
async function openCodeInstallTag(install) {
  const s = String(install || "");
  if (!INSTALL_OK.test(s)) return "anon";
  const hit = openCodeHashes.get(s);
  if (hit) return hit;
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  const tag = [...new Uint8Array(buf).slice(0, 4)].map((x) => x.toString(16).padStart(2, "0")).join("");
  if (openCodeHashes.size >= 512) openCodeHashes.clear();   // isolate 长命时不无限长
  openCodeHashes.set(s, tag);
  return tag;
}

//: `classlive-<调用类>-<install 前 8 位 | anon>`：同一安装同一调用类稳定（官方说对路由与缓存有利）。
export async function openCodeSession(install, callClass) {
  // 只留 [a-z0-9._-]：调用类来自客户端 header，带空格 / 中文会让 fetch 的 header 校验抛错
  const cls = String(callClass || "").trim().toLowerCase().replace(/[^a-z0-9._-]/g, "_").slice(0, 20) || "legacy";
  return `classlive-${cls}-${await openCodeInstallTag(install)}`;
}

// 走 CC 吗 = `chatUpstream` 的同步视图（**不含 DO 那张表**，因为这里不能 await）。
// 生产路径走 `pickChatUpstream`；这个只为旧判据与「本机快速自检」留一个纯同步的入口。
// ⚠️ 路由规则（哪个类走哪家）只在 `routes.resolveRoute` 里定义一处，这里不重复。
// ⚠️ `rawMaxTok` 是 **clamp 之前**的值（`chat()` 里 `Number(x) || 16384` 会把缺失 / 非数字
//    变成 16384，按它判“这是笔记”是 fail-open —— 缺字段的老客户端会被推进 CC）。
export function useCmdChat(env, body, callClass = "", rawMaxTok = undefined) {
  return chatUpstream(env, mergeRoutes(defaultRoutes(env), envRoutes(env)), body, callClass, rawMaxTok) === "cc";
}

// 内容级合格判定（`response_format=json_object` 时）：坏形状**不许当成功记账** ——
//   11-06 的 25 次坏响应过去全记成 `cmd:200`、照扣额度、面板看不见。
// 返回空串 = 合格；否则是 `ev.up` 的后缀。
export function cmdContentTag(body, j) {
  const c = j?.choices?.[0];
  const content = c?.message?.content;
  if (typeof content !== "string" || !content.trim()) return "nocontent";
  if (c?.finish_reason === "length") return "length";
  if (body?.response_format?.type === "json_object") {
    const s = content.trim();
    if (!s.startsWith("{")) return "notjson";
    try { JSON.parse(s); } catch { return "content"; }
  }
  return "";
}

//: ⭐ 2026-12-15（Owen 定：实时总结改走 CommandCode）：**按调用类**给 CC 补 `reasoning_effort`。
//    CC 不认 `thinking:{"type":"disabled"}`（issue #697），但认 `reasoning_effort:"off"`：12-15 直连实测
//    reasoning_tokens = 0（经 magpie 转发时 off 会被吞掉；Worker 这里是直连，不受影响）。
//    只给表里的类补；**不在表里的类一个字都不改**（note / note-build / polish / prep / recap / atom 的质量是
//    开着思考做 A/B 验过的，要动得另跑 bench）。chapter / merge 原来走 DeepSeek 直连，本来就不思考 ——
//    换到 CC 补 off = 同一个模型、同样不思考，只换服务商；不补的话 1400 预算的 chapter 以前 10/10 卡满 10 s 头超时。
//    env `CMD_REASONING` 整串覆盖默认（格式同默认：`类:档`，逗号分隔；设成空串 = 一个都不补）。
//    档只收 CC 认的 off / low / medium / high / xhigh / max，写错的那一项当没写。
const CMD_REASONING_DEFAULT = "chapter:off,merge:off,recap-ref:off,ask:off";
const CMD_EFFORTS = new Set(["off", "low", "medium", "high", "xhigh", "max"]);
export function cmdReasoningFor(env, callClass) {
  const want = String(callClass || "").trim().toLowerCase();
  if (!want) return "";
  for (const part of String(env?.CMD_REASONING ?? CMD_REASONING_DEFAULT).split(",")) {
    const [k, v] = part.split(":").map((x) => String(x ?? "").trim().toLowerCase());
    if (k === want && CMD_EFFORTS.has(v)) return v;
  }
  return "";
}

export function cmdChatBody(env, body, callClass = "", probe = {}) {
  const out = { ...body, model: env.CMD_CHAT_MODEL || CMD_CHAT_MODEL_DEFAULT };
  // 测试码点名档位（testProbe）压过表；"none" = 一个字都不发 → CC 自己的默认档（客户端带来的也去掉）
  if (probe.effort === "none") {
    delete out.reasoning_effort;
    return out;
  }
  const effort = probe.effort || cmdReasoningFor(env, callClass);
  if (effort) out.reasoning_effort = effort;
  return out;
}

//: ⭐ 2026-12-16（任务 A / C / E：思考档位 A/B）：**只给测试码**（同 `X-ClassLive-Route` 的白名单 `ROUTE_OVERRIDE_PASSES`）
//    单请求点名 CC 的档位与响应头等待，不动全局 `CMD_REASONING` / 头超时，正在上课的真用户不受影响。
//    · `X-ClassLive-Effort`：off / low / medium / high / xhigh / max，或 none（= 不发，CC 默认档）；
//    · `X-ClassLive-Header-Ms`：1000–240000，量 CC 真实耗时用（生产 75 s 一到就退 DeepSeek，量不到长尾）。
//    真用户带这两个头 → 原样忽略。写错的值也忽略（不报错）。
export function testProbe(env, name, getHeader) {
  if (!routeOverrideAllowed(env, name)) return {};
  const out = {};
  const eff = String(getHeader("x-classlive-effort") || "").trim().toLowerCase();
  if (eff === "none" || CMD_EFFORTS.has(eff)) out.effort = eff;
  const ms = Number(getHeader("x-classlive-header-ms"));
  if (Number.isFinite(ms) && ms >= 1000 && ms <= 240_000) out.headerMs = Math.round(ms);
  // `X-ClassLive-Stream: 1`（2026-12-16 测 CC 流式能不能接实时翻译）：配合 `X-ClassLive-Route: cc` 用，见 chat()
  if (String(getHeader("x-classlive-stream") || "").trim() === "1") out.stream = true;
  return out;
}

// opencode 的 body：模型换成 Go 的 ID；**`thinking` 原样转发**（2026-11-17 用真 key 实测：
// Go 认 `{"type":"disabled"}` → reasoning_tokens 0；与 cc 不同，cc 那家会忽略它）。
// 客户端没写 `thinking` 时补成 disabled：Go 默认开推理，120 个 max_tokens 实测被推理全吃光、正文为空。
function openCodeBody(env, body) {
  const out = { ...body, model: env.OPENCODE_GO_MODEL || OPENCODE_MODEL_DEFAULT };
  if (!out.thinking) out.thinking = { type: "disabled" };
  delete out.reasoning;
  return out;
}

// 两段预算：先等响应头，拿到头之后换成正文预算。**cc / opencode 共用这一份**。
// ⚠️ 原来只有头那一段，`r.text()` 没有上限 —— 慢滴流能把整条笔记链拖死（同 `llm_client.CALL_DEADLINE_S` 的理由）。
// 回 `{ r, done, phase }`：`done()` 必须调（清定时器）；`phase()` 给 catch 用，区分是头超时还是正文超时。
// bodyMs 可以是函数：进正文阶段时现算（问答传输用「这一跳总预算还剩多少」—— OpenRouter 非流式会先回 200 头、
//   写完才给正文，固定 3 s 的正文等待会把 9.5k 输入的回答判成 bodytimeout；12-16 线上冒烟第 1 次就是这样）
/** x-classlive-up 响应头：上游 tag 链（cmd:200 / cmd:timeout>openrouter:200 …），不含密钥 / URL / 内容 */
function upHeader(up) { return String(up || "").replace(/[^a-z0-9:>,._/-]/gi, "").slice(0, 120); }
/** 会话号头 → AE blob16：只收 s_<8–32 hex>，其余空 */
export function sessionTag(v) { const s = String(v || "").trim(); return /^s_[0-9a-f]{8,32}$/.test(s) ? s : ""; }

async function fetchTwoPhase(url, headers, payload, headerMs, bodyMs, signal) {
  const ac = new AbortController();
  // 外面要取消（问答对冲输掉的那一路）：一并 abort
  if (signal) {
    if (signal.aborted) ac.abort();
    else signal.addEventListener("abort", () => ac.abort(), { once: true });
  }
  // info：这一跳的时间线（诊断用，问答失败时进 data-meta.diag）—— 头几 ms 到、正文计划等多久、是谁 abort 的
  const t0 = Date.now();
  const info = { head_ms: -1, body_wait_ms: -1, abort_by: "" };
  if (signal) signal.addEventListener("abort", () => { info.abort_by ||= "signal"; }, { once: true });
  let phase = "header";
  let timer = setTimeout(() => { phase = "header"; info.abort_by ||= "header_timer"; ac.abort(); }, headerMs);
  const done = () => clearTimeout(timer);
  const toBodyPhase = () => {
    clearTimeout(timer);
    phase = "body";
    info.head_ms = Date.now() - t0;
    info.body_wait_ms = typeof bodyMs === "function" ? bodyMs() : bodyMs;
    timer = setTimeout(() => { info.abort_by ||= "body_timer"; ac.abort(); }, info.body_wait_ms);
  };
  try {
    const r = await fetch(url, { method: "POST", headers, body: JSON.stringify(payload), signal: ac.signal });
    toBodyPhase();
    return { r, done, phase: () => phase, info };
  } catch (e) {
    done();
    throw e;
  }
}

async function fetchCmdChat(env, body, callClass = "", probe = {}) {
  return fetchTwoPhase(CMD_CHAT_URL, {
    authorization: `Bearer ${env.CMD_CHAT_KEY || env.JEV_CC_KEY}`,
    "content-type": "application/json",
    "user-agent": CMD_CHAT_UA,
  }, cmdChatBody(env, body, callClass, probe),
  cmdHeaderMs(env, body, probe),
  Number(env.CMD_CHAT_BODY_MS) || CMD_CHAT_BODY_MS);
}

//: ⭐ 2026-12-16（Owen 定）：**cc 失败的兜底 = OpenRouter 上的同款模型**（deepseek-v4.1-flash），不退 DeepSeek 直连。
//    思考档跟 cc 那次一样：测试码点名 > `CMD_REASONING` 表 > 客户端带来的 `reasoning_effort` / `thinking`；
//    off → `reasoning.enabled:false`，max / xhigh → OpenRouter 最高的 high。都没有 → 不发（OpenRouter 默认）。
//    供应商顺序同实时翻译那条（`FAST_LLM_ORDER`，美国几家；允许 OpenRouter 再改派）。
//    冷却单独一份 `orChatState`：与实时翻译的 `fastLlmDownUntil` 互不牵连（这里是长调用，判据不同）。
const OR_EFFORT = { off: null, low: "low", medium: "medium", high: "high", xhigh: "high", max: "high" };
export function orChatBody(env, body, callClass = "", probe = {}) {
  const out = { ...body, model: env.FAST_LLM_MODEL || FAST_LLM_MODEL_DEFAULT };
  const eff = probe.effort === "none" ? ""
    : (probe.effort || cmdReasoningFor(env, callClass) || String(body?.reasoning_effort || "").toLowerCase()
      || (body?.thinking?.type === "disabled" ? "off" : ""));
  delete out.thinking;
  delete out.reasoning_effort;
  if (eff in OR_EFFORT) out.reasoning = OR_EFFORT[eff] ? { effort: OR_EFFORT[eff] } : { enabled: false };
  out.provider = {
    order: String(env.FAST_LLM_ORDER || FAST_LLM_ORDER_DEFAULT).split(",").map((x) => x.trim()).filter(Boolean),
    allow_fallbacks: true,
    // 测试码 body 里带 provider.require_parameters: true（见 chat()）才合并：只让支持请求里全部参数（如 json_schema）的供应商接单
    ...(probe.requireParams ? { require_parameters: true } : {}),
  };
  return out;
}

//: AI 中心 ask 走 OpenRouter 时的模型 / 供应商（2026-12-16 Owen 批「换 1214」）—— 全在 wrangler vars，回滚只改 vars：
//    AI_ASK_OR_MODEL            主模型（不设 = 老行为：同 orChatBody，FAST_LLM_MODEL + FAST_LLM_ORDER）
//    AI_ASK_OR_ORDER            主模型的供应商顺序（逗号分隔，OpenRouter slug）
//    AI_ASK_OR_FALLBACK_MODEL   主模型整体失败时 OpenRouter 自己换的模型（`models` 数组，文档 /docs/guides/routing/model-fallbacks）
//    AI_ASK_OR_FALLBACK_ORDER   回退模型的供应商顺序（不设 = FAST_LLM_ORDER）
//    AI_ASK_OR_IGNORE           不许接单的供应商（测试期不走 DeepSeek 官方：`deepseek`）
//  ⚠️ 一个请求只有一份 `provider`（文档：order 是「for the model you're using」）：两份顺序拼成一份（主在前、去重），
//    供应商不托管当前模型就跳过 —— 所以主模型会先按 主顺序 → 回退顺序里也托管主模型的几家 → 其他家（allow_fallbacks）走完，才换回退模型。
const csv = (v) => String(v || "").split(",").map((x) => x.trim()).filter(Boolean);
export function askOrBody(env, body, probe = {}) {
  const out = orChatBody(env, body, "ask", probe);
  const model = String(env.AI_ASK_OR_MODEL || "").trim();
  if (!model) return out;
  const fb = String(env.AI_ASK_OR_FALLBACK_MODEL || "").trim();
  delete out.model;
  delete out.models;
  if (fb && fb !== model) out.models = [model, fb];
  else out.model = model;
  const order = [...new Set([...csv(env.AI_ASK_OR_ORDER),
    ...(out.models ? csv(env.AI_ASK_OR_FALLBACK_ORDER || env.FAST_LLM_ORDER || FAST_LLM_ORDER_DEFAULT) : [])])];
  const ignore = csv(env.AI_ASK_OR_IGNORE);
  out.provider = { ...(order.length ? { order } : {}), allow_fallbacks: true, ...(ignore.length ? { ignore } : {}) };
  return out;
}

async function fetchOrChat(env, body, callClass = "", probe = {}) {
  return fetchTwoPhase(OPENROUTER_URL, {
    authorization: `Bearer ${env.OPENROUTER_KEY}`,
    "content-type": "application/json",
  }, orChatBody(env, body, callClass, probe),
  cmdHeaderMs(env, body, probe),
  Number(env.CMD_CHAT_BODY_MS) || CMD_CHAT_BODY_MS);
}

async function fetchOpenCode(env, body, session, ver = "", deadlineS = 0) {
  return fetchTwoPhase(OPENCODE_URL, {
    authorization: `Bearer ${env.OPENCODE_GO_KEY}`,
    "content-type": "application/json",
    "user-agent": CMD_CHAT_UA,
    "x-opencode-session": session,
  }, openCodeBody(env, body),
  openCodeHeaderMs(env, body, ver, deadlineS),
  Number(env.OPENCODE_BODY_MS) || OPENCODE_BODY_MS);
}

// ⚠️ 取 max，不是覆盖：并发下 60 s 的短冷却会盖掉 10 分钟的长冷却（反之亦然），
//    最后写入者赢 → 冷却形同虚设。
function downFor(state, ms) { state.down = Math.max(state.down, Date.now() + ms); }

// 非流式打一次长聊天上游（cc / opencode 同一套判据）：**响应头到了不算数** ——
//   正文断流 / 不是 JSON / 没有 choices / `cmdContentTag` 不合格都当失败（退回 DeepSeek）。
// 回 `{ r, tag }`：`r === null` 表示这次别用；`tag` 进 `ev.up`（`opencode:200:bad` 这种能看出哪一段坏的）。
async function attemptLongChat({ body, prefix, state, send }) {
  let r, done = () => {}, phase = () => "header", info = null;
  const t0 = Date.now();
  try {
    ({ r, done, phase, info = null } = await send());
  } catch (e) {
    if (e?.name === "AbortError") {
      downFor(state, CMD_CHAT_SHORT_COOLDOWN_MS);        // 超时多半是抖动：短冷却，别把好通道一起关掉
      return { r: null, tag: `${prefix}:${phase() === "body" ? "bodytimeout" : "timeout"}` };
    }
    downFor(state, CMD_CHAT_SHORT_COOLDOWN_MS);
    return { r: null, tag: `${prefix}:err` };
  }
  try {
    if (!r.ok || !r.body) {
      if (CMD_CHAT_COOLDOWN_STATUS.has(r.status)) downFor(state, CMD_CHAT_COOLDOWN_MS);
      else if (r.status >= 500) downFor(state, CMD_CHAT_SHORT_COOLDOWN_MS);   // 5xx 原来永不冷却
      try { await r.body?.cancel(); } catch { /* 错误响应体不要了 */ }
      return { r: null, tag: `${prefix}:${r.status}` };
    }
    let text;
    try {
      text = await r.text();                            // 正文断流 / 正文超时都会在这里 reject
    } catch (e) {
      downFor(state, CMD_CHAT_SHORT_COOLDOWN_MS);
      return { r: null, tag: `${prefix}:${r.status}:${e?.name === "AbortError" ? "bodytimeout" : "body"}`,
        diag: info && { ...info, fail_ms: Date.now() - t0, err: `${e?.name || "?"}: ${String(e?.message || e).slice(0, 80)}` } };
    }
    let j;
    try {
      j = JSON.parse(text);
      if (!Array.isArray(j?.choices) || j.choices.length === 0) throw new Error("no choices");
    } catch {
      downFor(state, CMD_CHAT_SHORT_COOLDOWN_MS);
      return { r: null, tag: `${prefix}:${r.status}:bad` };
    }
    // ⭐ 内容级判定：外层信封对 ≠ 这次能用（11-06 的 25 次坏响应全记成了 cmd:200）。
    const bad = cmdContentTag(body, j);
    if (bad) {
      state.bad += 1;
      downFor(state, state.bad >= CMD_CHAT_BAD_STREAK ? CMD_CHAT_COOLDOWN_MS : CMD_CHAT_SHORT_COOLDOWN_MS);
      return { r: null, tag: `${prefix}:${r.status}:${bad}` };
    }
    state.bad = 0;
    return {
      provider: typeof j.provider === "string" ? j.provider.slice(0, 40) : "",   // OpenRouter 实际接单的供应商（cc 没有）
      r: new Response(text, {
        status: r.status,
        headers: { "content-type": r.headers.get("content-type") || "application/json" },
      }),
      tag: `${prefix}:${r.status}`,
    };
  } finally {
    done();
  }
}

// callClass 只用来按类补 `reasoning_effort`（见 cmdChatBody）；**每个调用处都要传**，救援那条也一样。
const cmdChatAttempt = (env, body, callClass = "", probe = {}) =>
  // 测试码点名档位 / 头等待的 A/B 请求：失败**不进**共享冷却（2026-12-16）——开思考的小预算会故意撞 length / 超时，
  //   要是记进 cmdState，同一 isolate 里真用户的 cc 会被一起关 1–10 分钟。用一份用完即扔的状态。
  attemptLongChat({ body, prefix: "cmd", state: (probe.forced || probe.effort || probe.headerMs || probe.stream) ? { down: 0, bad: 0 } : cmdState,
    send: () => fetchCmdChat(env, body, callClass, probe) });

const orChatAttempt = (env, body, callClass = "", probe = {}, state = orChatState) =>
  attemptLongChat({ body, prefix: "openrouter", state, send: () => fetchOrChat(env, body, callClass, probe) });
//: 课后问答（ai-ask.js）的上游**传输**：两家各打一次的原语；先后顺序 / 截断重试 / 预算切分在 ai-ask.askUpstream（同一份
//    代码也给本机 scripts/ask-local.mjs 用）。**只有 cc 和 OpenRouter，没有 DeepSeek 直连**（Owen 12-16 定）。
//    自己一份冷却状态：问答失败不连累笔记 / 实时总结的 cc（cmdState）；但 cmdState 冷却中也不打 cc（尊重全局判断）。
//    测试码点名档位 / 头等待照认（状态用完即扔）；点名 X-ClassLive-Route: cc 时不给 OpenRouter（A/B 要的就是 cc）。
const askCcState = { down: 0, bad: 0 };
const askOrState = { down: 0, bad: 0 };
export function _resetAsk() { askCcState.down = 0; askCcState.bad = 0; askOrState.down = 0; askOrState.bad = 0; _resetAskWarm(); }
function askTransport(env, request, ev) {
  const probe = testProbe(env, ev.name, (k) => request.headers.get(k));
  // 测试码点名上游（A/B 对照，总筹 12-16）：cc | openrouter，点了就只打那一家、不对冲、不退回；真码带这个头无效
  const routeHdr = routeOverrideAllowed(env, ev.name) ? request.headers.get("x-classlive-route") : null;
  const forcedCc = routeHdr === "cc";
  const forcedOr = routeHdr === "openrouter";
  const orState = forcedOr ? { down: 0, bad: 0 } : askOrState;
  const ccKey = env.CMD_CHAT_KEY || env.JEV_CC_KEY;
  const ccState = probe.effort || probe.headerMs || forcedCc ? { down: 0, bad: 0 } : askCcState;
  // 截断（:length）是预算给小了、不是这家坏了：不记进冷却 / 连坏计数（不然自家那次加倍重试就把 cc 关 1–10 分钟）
  // 对冲输掉、被我们自己取消的那一路也一样：不是这家坏了，冷却还原，记成 :cancel
  // 一跳的总预算 ms = 等头 + 等正文：头到了以后，正文能等的是这一跳剩下的全部时间（不是固定短值）
  const twoPhase = (url, headers, payload, ms, signal) => {
    const end = Date.now() + ms;
    return fetchTwoPhase(url, headers, payload, ms, () => Math.max(1000, end - Date.now()), signal);
  };
  const run = async (state, attempt, signal) => {
    const snap = { down: state.down, bad: state.bad };
    const a = await attempt();
    if (!a.r && signal?.aborted) {
      Object.assign(state, snap);
      return { ok: false, tag: `${a.tag.split(":")[0]}:cancel` };
    }
    if (!a.r && /:length$/.test(a.tag)) Object.assign(state, snap);
    return a.r ? { ok: true, json: await a.r.json(), tag: a.tag } : { ok: false, tag: a.tag, diag: a.diag };
  };
  return {
    forcedCc,
    forcedOr,
    headerMs: probe.headerMs,
    ccReady: () => !!ccKey && Date.now() >= cmdState.down && Date.now() >= ccState.down,
    orReady: () => !forcedCc && !!env.OPENROUTER_KEY && Date.now() >= orState.down,
    cc: (body, ms, signal) => run(ccState, () => attemptLongChat({ body, prefix: "cmd", state: ccState, send: () => twoPhase(CMD_CHAT_URL, {
      authorization: `Bearer ${ccKey}`, "content-type": "application/json", "user-agent": CMD_CHAT_UA,
    }, cmdChatBody(env, body, "ask", probe), ms, signal) }), signal),
    // 预热专用：直接要 cc 的回包和 usage（max_tokens 1 必然 length，这里不当失败、不碰冷却）
    ccRaw: async (body, ms) => {
      let ph;
      try {
        ph = await twoPhase(CMD_CHAT_URL, {
          authorization: `Bearer ${ccKey}`, "content-type": "application/json", "user-agent": CMD_CHAT_UA,
        }, cmdChatBody(env, body, "ask", probe), ms);
        const { r } = ph;
        if (!r.ok) { await r.body?.cancel(); return { ok: false, up: `cmd:${r.status}` }; }
        const j = await r.json().catch(() => null);
        return { ok: !!j, usage: j?.usage, up: "cmd:200" };
      } catch (e) {
        return { ok: false, up: `cmd:${e?.name === "AbortError" ? "timeout" : "err"}` };
      } finally {
        ph?.done();
      }
    },
    or: (body, ms, signal) => run(orState, () => attemptLongChat({ body, prefix: "or", state: orState, send: () => twoPhase(OPENROUTER_URL, {
      authorization: `Bearer ${env.OPENROUTER_KEY}`, "content-type": "application/json",
    }, askOrBody(env, body, probe), ms, signal) }), signal),
  };
}
const askModel = (env, body, opts) => askUpstream(askTransport(env, opts.request, opts.ev), body, opts);
const askWarm = async (env, body, { request, ev, ms }) => {
  const t = askTransport(env, request, ev);
  if (!t.ccReady()) return { ok: false, up: "cmd:cooldown" };
  const r = await t.ccRaw(body, ms);
  ev.up = r.up;
  return r;
};

const openCodeAttempt = (env, body, session, ver = "", deadlineS = 0) =>
  attemptLongChat({ body, prefix: "opencode", state: ocState, send: () => fetchOpenCode(env, body, session, ver, deadlineS) });

// 只放行客户端真用的模型（`main.py --cloud-model` / `keyentry` 的默认值），别让码变成任意模型的代付。
const LLM_MODELS = new Set(["deepseek-flash", "deepseek-chat"]);
const LLM_MAX_TOKENS = 16384;  // 笔记开思考（low）：实测讲解块 正文≈3964 + 推理 4483 = 7943，客户端预算 11000；留到 16384 余量（DeepSeek 上限 384K，按实用量计费，封顶不加钱）（2026-10-18）
const LLM_MAX_BYTES = 256 * 1024;
// Jev（TypeSafe System One）：通行码代付「重点句」「课务」两个打分功能。
// ⚠️ 模型钉死 —— `live_summary.DEADLINE_MIN_P` 的阈值是按这一版标定的（官方：调过阈值就钉版本）。
const JEV_URL = "https://api.typesafe.ai/v1/systemone";
const JEV_MODEL = "jev-1.13.0";
const JEV_MAX_Q = 20;            // 客户端 `keypoints.CHUNK`；多了是滥用，不是正常调用
const JEV_MAX_BYTES = 64 * 1024; // 一批 20 句的 state 实测几 KB
// 中国区访客默认改走 CommandCode 代理（Owen 2026-11-04 定）：同一模型两家都认，只是换了谁记账。
// 非中国区仍走官方 —— 官方 key 只在作者本机与默认路径用。
// ⚠️ **必须有 User-Agent**：CommandCode 缺了直接 403（`keypoints` 模块头那条实测），官方不需要但也不介意。
// ⚠️ 模型 ID 两家不通用：官方 `jev-1.13.0`，CommandCode `typesafe/jev`（拿错 400 Unknown model）。
const JEV_CC_URL = "https://api.commandcode.ai/provider/v1/systemone";
const JEV_CC_MODEL = "typesafe/jev";
const JEV_CC_UA = "ClassLive/0.0 (+https://github.com/OUENMING/lecture-live)";   // 与 `keypoints.UA` 同一串
// 判「中国区」的两层：Cloudflare 判的国家（改不了）+ 客户端自报时区（挂了 VPN 也认得出来）。
// 国家表默认同 FAST_LLM_SKIP（CN,HK,MO）；env `JEV_CC_COUNTRIES` 可改。
const JEV_CC_COUNTRIES_DEFAULT = "CN,HK,MO";
const JEV_CN_TZ = /^Asia\/(Shanghai|Chongqing|Chungking|Harbin|Urumqi|Kashgar|Hong_Kong|Macau|Macao)(\/|$)/;
const DENY = {   // 码不能用 -> HTTP 状态；客户端按「云端不可用」走现有降级
  unknown: 403, revoked: 403, expired: 403, devices: 403, quota: 429,
};

async function passes(env, path, payload) {
  const stub = env.PASSES.get(env.PASSES.idFromName(PASSES_NAME));   // 每次现取：Cloudflare 说抛过错的 stub 会「坏掉」，不许复用
  return stub.fetch(`https://passes${path}`, { method: "POST", body: JSON.stringify(payload) });
}

// DO 调用抛错时记一行诊断（原先 catch 后只回 503，原因全丢：2026-11-23 12:20Z 那次分不清瞬时还是过载）。
// Cloudflare 文档（Durable Objects · Error handling / Automatic retries，2026-11 核过）：
//   .retryable —— 瞬时错误；运行时已自动重试（默认最多 4 次、起点后 10 s 内）仍到这里，说明这么久都没连上；
//   .overloaded —— 过载，**不许重试**（重试只会更糟）。
// 所以这里不再自己加重试环：运行时那层已经退避过，叠上去会成倍放大（官方原话）；/check 也会写设备表，不是纯读。
// 只记名字 / 消息前 160 字 / 三个布尔，不带通行码、请求体。
function logPassesErr(where, e) {
  try {
    console.log(JSON.stringify({
      passes_do: "threw", where,
      name: String(e?.name ?? "").slice(0, 40),
      msg: String(e?.message ?? e).slice(0, 160),
      retryable: e?.retryable === true, overloaded: e?.overloaded === true, remote: e?.remote === true,
    }));
  } catch { /* 诊断本身不许再抛 */ }
}

// 码能不能用 -> {deny} 或 {deny:null, left}。DO 不可用 -> 503（不放行：码模式下钱是 Owen 付的）。
// `left` 只在 kind="rt" + 网页时是数字 / null（null = 不限；数字 = 今天还剩多少秒），其余情况 undefined ——
// 只有 /v1/soniox/key 要它（把临时 key 的会话上限压到剩余额度）。
async function checkPassInfo(env, code, install, kind, web = false, dev = undefined) {
  const payload = web ? { code, install, kind, client: "web" } : { code, install, kind };
  if (dev) payload.dev = dev;
  let r = null;
  try { r = await (await passes(env, "/check", payload)).json(); } catch (e) { logPassesErr("check", e); r = null; }
  if (!r) return { deny: json(503, { error: "passes_unavailable" }), left: undefined };
  if (!r.ok) {
    console.log(JSON.stringify({ pass: r.name ?? "?", denied: r.reason, kind }));
    return { deny: json(DENY[r.reason] ?? 403, { error: r.reason === "quota" ? "quota_exceeded" : r.reason }), left: undefined };
  }
  const left = kind === "rt" && web && "web_rt_left_s" in r ? r.web_rt_left_s : undefined;
  return { deny: null, left };
}

// 这条请求算不算「网页版」（`X-ClassLive-Client: web`）。只认 `web`，别的值 / 没有 = 桌面：
// 网页版登记在独立的设备键 `devweb:<码>`，名额与桌面合计 `max_devices`（Owen 11-20）。
const isWeb = (request) => request.headers.get("x-classlive-client") === "web";

// 调用类（`X-ClassLive-Call`）的解析口径 —— 提示词闸（`checkWebPrompt`）与计量（`ev.call_class`）共用，
// 别在两处各写一份 `.trim().toLowerCase().slice(0, 20)`。
const callClassOf = (request) =>
  String(request.headers.get("x-classlive-call") || "").trim().toLowerCase().slice(0, 20);

// 计费头（W22，契约 §6）：只对 runner 专用码名（env `RUNNER_PASS_NAME`，默认 "runner"）读
// `X-ClassLive-Bill-To`（16 hex，即目标用户码的 hash）；其他码一律忽略这个头（客户端伪造也无效）。
// **今天只记账**：进 AE 事件的 blob11（scripts/cl_admin_ui.py 要另同步，不在本任务改动面）；不动任何额度。
const BILL_TO_RE = /^[0-9a-f]{16}$/;
const billToOf = (request, env, name) => {
  const passName = String(env?.RUNNER_PASS_NAME || "runner").trim().toLowerCase();
  if (!name || name !== passName) return "";
  const v = String(request.headers.get("x-classlive-bill-to") || "").trim().toLowerCase();
  return BILL_TO_RE.test(v) ? v : "";
};

// 这台设备是什么（Owen 11-20：「记录这个设备是什么，并且回传」→ 管理面板 devices 里看）。
// 只取**粗粒度**：浏览器 + 大版本 / 系统 / 是否手机 / 客户端版本 / 国家 —— 不存 IP、不存完整 UA。
// 全部来自请求头（客户端可伪造），只当显示用的提示，不参与任何判定。
export function deviceOf(request) {
  const h = (k) => String(request.headers.get(k) || "");
  const ua = h("user-agent");
  const unq = (v) => v.replace(/^"|"$/g, "");
  let os = unq(h("sec-ch-ua-platform"));
  if (!os) {
    os = /iPhone/.test(ua) ? "iOS" : /iPad/.test(ua) ? "iPadOS" : /Android/.test(ua) ? "Android"
      : /Windows/.test(ua) ? "Windows" : /CrOS/.test(ua) ? "ChromeOS" : /Mac OS X|Macintosh|Darwin/.test(ua) ? "macOS"
      : /Linux/.test(ua) ? "Linux" : "";
  }
  const m = ua.match(/(Edg|OPR|SamsungBrowser|Firefox|CriOS|FxiOS|Chrome|Version)\/(\d+)/);
  let br = m ? ({ Edg: "Edge", OPR: "Opera", CriOS: "Chrome", FxiOS: "Firefox", Version: "Safari" }[m[1]] || m[1]) + " " + m[2] : "";
  if (!br && /python-httpx|python-requests|urllib/i.test(ua)) br = "桌面 app";
  const mobile = h("sec-ch-ua-mobile") === "?1" || /Mobi|iPhone|Android.+Mobile/.test(ua);
  const out = {
    os: os.slice(0, 20), br: br.slice(0, 24), mobile,
    ver: clientVer(request), country: String(request.cf?.country || "").slice(0, 2),
  };
  return out.os || out.br || out.ver || out.country ? out : undefined;
}

// 查码闸：没放行过的码先查后调（deny 非空就直接回）；租期内放行过的不等，`late` 是还在路上的查码结果，
// 调用方回包前必须 await 它（见文件头「短租」）。租约键带 kind：翻译 / 转写 / 打分的额度是分开判的。
async function passGate(env, code, install, kind, web = false, dev = undefined) {
  const key = `${code}|${install}|${kind}|${web ? "web" : "dev"}`;
  const checkP = checkPassInfo(env, code, install, kind, web, dev).then((r) => {
    if (r.deny) lease.pass.delete(key); else lease.pass.set(key, Date.now());
    return r;
  });
  // 租期内命中也照旧用缓存那个「放行」——但 `left` 是**上一次**的：可以偏大（最多旧 60 s，与查码同一句代价）。
  // 偏偏大就会多发一点余量，软闸本来就是估的；不为此加一个来回。
  if (fresh(lease.pass.get(key))) return { deny: null, late: checkP };            // late 解析出的是 {deny, left}
  const r = await checkP;
  return r.deny ? { deny: r.deny, late: null } : { deny: null, late: null, left: r.left };
}
// 晚到的拒绝：上游已经花了，但结果不给（流也掐掉）。用量由各自的 `ok` 闸挡住不记。
// `late` 现在解出 `{deny, left}`（见 passGate）：只要 deny 非空就当拒绝，其余情况照发。
async function settleGate(gate, res) {
  if (!gate.late) return res;
  const { deny } = await gate.late;
  if (!deny) return res;
  try { await res.body?.cancel(); } catch { /* 已读完 / 已关 */ }
  return deny;
}

function reportUsage(env, ctx, payload) {
  const p = passes(env, "/usage", payload).catch((e) => logPassesErr("usage", e));
  ctx?.waitUntil?.(p);
}

// 课后笔记记账（2026-12-17 P2a，Owen 定 D1②）：runner 代用户跑笔记的那几类调用，按 X-ClassLive-Bill-To
// 记进 Passes 的 by.note（市场价折分，同 ask 的 priceFen）。测试期只记账不扣钱包（passes-core AI_LEDGER_ONLY）。
// 实时总结（atom / chapter）是课上的事，不算笔记、不记；legacy = runner 补译漏译句（没带调用类）。
const NOTE_BILL_CLASSES = new Set(["note", "note-build", "merge", "polish", "recap", "recap-ref", "legacy"]);
function billNote(env, ctx, ev, u) {
  if (!ev.bill_to || !u || !NOTE_BILL_CLASSES.has(ev.call_class)) return;
  const f = usageFields(u);
  const p = passes(env, "/ai/usage", { hash: ev.bill_to, product: "note", calls: 1, ...f, fen: priceFen(env, f, ev.model) })
    .catch((e) => logPassesErr("ai_usage_note", e));
  ctx?.waitUntil?.(p);
}

// 客户端版本（3.9.4.1 起发）。⚠️ 这个头**由客户端控制**：这里先砍长度，
// 形状合法性由 passes-core.usage() 自己判 —— 存储不变量归那个模块管。
const clientVer = (request) => (request.headers.get("x-classlive-version") || "").slice(0, 16);

// 客户端自报的时区（3.10.3 起发）：IANA 名（如 `America/Los_Angeles`）。
// ⚠️ 这个头**由客户端控制**（谁都能填任意串）—— 所以只当「显示用的提示」，
// 面板按它显示这个人的本地时间；算不准也只影响「他常在几点上课」那张图，不会算错钱。
// 形状合法性：只留 `A…/B…` 这种 IANA 形状，最长 40 字符。
const clientTz = (request) => {
  const s = String(request.headers.get("x-classlive-tz") || "").slice(0, 40);
  return /^[A-Za-z_]+(\/[A-Za-z0-9_+\-]+){1,2}$/.test(s) ? s : "";
};

// ---- 逐请求事件（Analytics Engine，绑定名 AE；docs/PLAN-passkey.md §4「只记数字」）----
// 每个非管理请求写一条，**写在请求结束时**（流式翻译等 usage 到了再写）。只放：
//   index  = 码的名字段（`cl-<名字>-…` 的 <名字>；公开令牌 "public"；没认证 "-"）—— **不写完整码**
//   blobs  = [路径, 码名, 模型, 上游尝试（"groq:200,qwen3-asr-flash:timeout"）, 客户端版本, 国家两字母, 节点三字母,
//             时区（blob8，2026-10-21 加：客户端自报优先，没有就按 Cloudflare 判的 `request.cf.timezone`；
//             目的是面板按**他自己那边**的钟显示「他常在几点上课」——国家只能猜到时区，猜不细到美东/美西）,
//             finish_reason（blob9，2026-11-07 加：`length` 就是被预算截断，坏内容的主要形状）,
//             调用类（blob10，2026-11-07 加：`X-ClassLive-Call` 或 "legacy"）]
//   doubles= [状态码, 毫秒, 音频秒, 输入 token, 输出 token, 缓存命中 token, Jev 题数,
//             转写词数, 首字毫秒, 整段完成毫秒, 请求的 max_tokens,
//             可见字数, 推理 token]（后四列 2026-10-15 加：速度面板用；首字 / 完成只对翻译有。
//             末两列 2026-11-07 加：`status=200 但内容坏` 只有这两列 + blob9 分得清）
// ⚠️ 不写文本、音频、IP、完整码。列的顺序是 SQL 的 blob1… / double1…，改了要连 scripts/cl_admin_ui.py 一起改。
const AE_PATHS = new Set(["/v1/transcribe", "/v1/chat/completions", "/v1/jev", "/v1/soniox/key"]);
/** AE 的 path 维度（2026-12-10）：/v1/web/* 按路由模板记（会话 / 任务 id 换成 :id），不再一律 "other"。
 * 只认字母数字、- 和 /，最长 64；其余（含别的前缀）照旧 "other" —— 基数有界，事件条数不变（原来就每请求一条）。 */
export function aePath(path) {
  if (AE_PATHS.has(path) || path === "/v1/ai/ask") return path;
  if (!path.startsWith("/v1/web/")) return "other";
  const t = path.replace(/\/(?:s|j)_[0-9a-f]{8,32}(?=\/|$)/g, "/:id");
  return /^[a-z0-9/:_-]{1,64}$/.test(t) ? t : "other";
}
function newEvent(request, path, t0 = Date.now()) {
  return {
    path: aePath(path), name: "-", model: "", up: "", ver: clientVer(request),
    country: String(request.cf?.country || "").slice(0, 2), colo: String(request.cf?.colo || "").slice(0, 4),
    tz: clientTz(request) || String(request.cf?.timezone || "").slice(0, 40),
    status: 0, ms: 0, audio_s: 0, tokens_in: 0, tokens_out: 0, cache_hit: 0, jev_q: 0, pending: null,
    words: 0, first_ms: 0, done_ms: 0, max_tok: 0, t0,
    finish: "", visible_chars: 0, reasoning_tok: 0, call_class: "legacy", bill_to: "", session: "",
  };
}
function track(env, ev) {
  try {
    env.AE?.writeDataPoint({
      indexes: [ev.name],
      // blob12–14 / double14–16（2026-12-08 追加，只往后加、不挪老列）：OpenRouter 实际供应商、对冲结果、
      // 测速配对号；配对那条真请求的首字 / 输入 / 缓存命中（只有 /probe 事件填）。
      blobs: [ev.path, ev.name, ev.model, ev.up.slice(0, 200), ev.ver, ev.country, ev.colo, ev.tz,
              ev.finish, ev.call_class, ev.bill_to, ev.or_prov || "", ev.hedge || "", ev.pair || "",
              // blob15（2026-12-16，只往后加）：安装号的 sha256 前 12 位 —— 课后问答不占设备名额，
              // 要靠它查「一个码被几台设备拿来问」（总筹 12-16）。不写安装号原文。目前只有 /v1/ai/ask 填。
              ev.inst || "",
              // blob16（2026-12-16，只往后加）：会话号 s_<hex>（请求头 X-ClassLive-Session；runner 的总结 / 笔记 / 回顾带）——
              // 按「实际由谁写的」量真课产出（总筹 12-16）。形状不对一律空。
              ev.session || "",
              // blob17（2026-12-18，只往后加）：问答从哪一页问 —— class 上课页 / after 课后页（ai-ask.js ASK_SURFACES）；
              // 老网页不带 = 空。只有 /v1/ai/ask 填
              ev.surface || ""],
      doubles: [ev.status, ev.ms, ev.audio_s, ev.tokens_in, ev.tokens_out, ev.cache_hit, ev.jev_q,
                ev.words, ev.first_ms, ev.done_ms, ev.max_tok, ev.visible_chars, ev.reasoning_tok,
                ev.pair_first || 0, ev.pair_tin || 0, ev.pair_hit || 0],
    });
  } catch { /* 记账失败不影响请求 */ }
}

// 从 SSE 流里捞最后那块的 usage（`stream_options.include_usage` 时 DeepSeek 在末尾单独发一块）。
// onFirst：第一块带正文的 delta 到达时调一次（翻译首字）。
async function usageFromStream(stream, onFirst = () => {}, onProvider = null) {
  const reader = stream.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "", usage = null;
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
        if (o.usage) usage = o.usage;
        if (onProvider && o.provider) { onProvider(String(o.provider).slice(0, 32)); onProvider = null; }
        if (onFirst && o.choices?.[0]?.delta?.content) { onFirst(); onFirst = null; }
      } catch { /* [DONE] 等 */ }
    }
  }
  return usage;
}

const usageFields = (u) => ({
  tokens_in: u?.prompt_tokens ?? 0, tokens_out: u?.completion_tokens ?? 0,
  // DeepSeek 用 prompt_cache_hit_tokens；OpenRouter 用 prompt_tokens_details.cached_tokens。
  cache_hit: u?.prompt_cache_hit_tokens ?? u?.prompt_tokens_details?.cached_tokens ?? 0,
});

// 快速通道只服务「实时翻译 / 草稿」：非流式 / 精修 / 中国时区都不绕美国。
function useFastLlm(env, body, country) {
  if (!env.OPENROUTER_KEY) return false;
  if (body.stream !== true || body.max_tokens > FAST_LLM_MAX_TOKENS) return false;
  if (Date.now() < fastLlmDownUntil) return false;
  const skip = String(env.FAST_LLM_SKIP ?? FAST_LLM_SKIP_DEFAULT)
    .split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
  return !skip.includes(String(country || "").toUpperCase());
}

// 在副本上改：退回 DeepSeek 时还要用原 body（thinking / model 都是 DeepSeek 的原样）。
function fastLlmBody(env, body) {
  const out = { ...body };
  out.model = env.FAST_LLM_MODEL || FAST_LLM_MODEL_DEFAULT;   // LLM_MODELS 只有 deepseek-flash / chat，都映到这一个
  delete out.thinking;
  out.reasoning = { enabled: false };
  out.provider = {
    order: String(env.FAST_LLM_ORDER || FAST_LLM_ORDER_DEFAULT)
      .split(",").map((s) => s.trim()).filter(Boolean),
    allow_fallbacks: true,
  };
  return out;
}

// 对冲用的两种发法（signal 由 raceFirst 管）。`order` 给了就钉死那一家、不许 OpenRouter 再改派。
function sendOpenRouter(env, body, signal, order = null) {
  const b = fastLlmBody(env, body);
  if (order) b.provider = { order: [order], allow_fallbacks: false };
  return fetch(OPENROUTER_URL, {
    method: "POST",
    headers: { authorization: `Bearer ${env.OPENROUTER_KEY}`, "content-type": "application/json" },
    body: JSON.stringify(b), signal,
  });
}
function sendDeepSeek(env, body, signal) {
  return fetch(DEEPSEEK_URL, {
    method: "POST",
    headers: { authorization: `Bearer ${env.DEEPSEEK_KEY}`, "content-type": "application/json" },
    body: JSON.stringify(body), signal,   // 原 body，同退回那条
  });
}
/** `FAST_LLM_HEDGE` → 备路 { tag, send }；不认识 / 没配 → null（老行为）。 */
export function hedgeTarget(env) {
  const h = String(env.FAST_LLM_HEDGE || "").trim().toLowerCase();
  if (h === "deepseek") return { tag: "deepseek", send: (body, signal) => sendDeepSeek(env, body, signal) };
  const m = /^or:([a-z0-9._/-]{2,60})$/.exec(h);
  if (m) return { tag: `or:${m[1]}`, send: (body, signal) => sendOpenRouter(env, body, signal, m[1]) };
  return null;
}

// 只等响应头：FAST_LLM_HEADER_MS 内没到就 abort。头部一到就清计时器，后面的流不受影响。
async function fetchFastLlm(env, body) {
  const ms = Number(env.FAST_LLM_HEADER_MS) || FAST_LLM_HEADER_MS;
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), ms);
  try {
    return await fetch(OPENROUTER_URL, {
      method: "POST",
      headers: { authorization: `Bearer ${env.OPENROUTER_KEY}`, "content-type": "application/json" },
      body: JSON.stringify(fastLlmBody(env, body)),
      signal: ac.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

async function chat(request, env, ctx, code, ev, ok = Promise.resolve(true), web = false) {
  if (!env.DEEPSEEK_KEY) return json(503, { error: "llm_not_configured" });
  if (Number(request.headers.get("content-length")) > LLM_MAX_BYTES) return json(413, { error: "too_large" });
  const raw = await request.text();
  if (raw.length > LLM_MAX_BYTES) return json(413, { error: "too_large" });
  let body;
  try { body = JSON.parse(raw); } catch { return json(400, { error: "bad_json" }); }
  if (!body || !LLM_MODELS.has(body.model)) return json(400, { error: "model_not_allowed" });
  ev.model = body.model;
  // ⭐ 网页版才过的确定性闸（2026-11-17，OWASP LLM07：提示词不是秘密，控制放模型外）：
  //    system 必须是 prompt_core 三条之一（哈希白名单）、形状只有 [system, user]、user 段总长有上限。
  //    桌面请求一个字节都不走这里 —— 下面的分支不进，行为与改前逐字相同。
  if (web) {
    // 调用类（`prep` / `translate` …）在这里就要拿到 —— 提示词闸用**这个类别**选白名单与 user 段上限
    // （术语候选那条喂整块课件、上限自成一份，见 prompt-guard.js）；下面 649 行另有一份同值的解析。
    const v = await checkWebPrompt(body, callClassOf(request));
    if (!v.ok) {
      // 可观测：只记原因与长度，不记任何一个字的提示词内容（AE 那条事件照旧会写一行 status）。
      console.log(JSON.stringify({ web_prompt: "denied", why: v.reason, code: ev.name }));
      return json(v.status, { error: v.error });
    }
  }
  const rawMaxTok = Number(body.max_tokens);          // clamp 之前的值 —— legacy 判据要用（缺失 ≠ 16384）
  body.max_tokens = Math.min(Math.max(1, Number(body.max_tokens) || LLM_MAX_TOKENS), maxTokensCap(web, web ? callClassOf(request) : ""));
  ev.max_tok = body.max_tokens;   // 面板据此分「实时翻译」（几十）和「课后笔记 / 精修」（上千）
  if (body.stream) body.stream_options = { ...(body.stream_options || {}), include_usage: true };
  // ⭐ 调用类由客户端显式声明（`X-ClassLive-Call: atom|chapter|note|polish|prep|…`）。
  //    老客户端不发 → 按 max_tokens ≥ 4000 兜底当 note，其余回 DeepSeek。
  const callClass = callClassOf(request);
  ev.call_class = callClass || "legacy";
  ev.session = sessionTag(request.headers.get("x-classlive-session"));
  // ⭐ 选上游：表（DO > env > 默认）+ 三道闸（流式 / key / 冷却）。见 `routes.js` 与 `chatUpstream`。
  // ⭐ 单请求指定上游（2026-11-17）：只给**测试码**（默认 `test1`，env `ROUTE_OVERRIDE_PASSES` 可改）——
  //    A/B 三家时不用动全局表，正在上课的别人不受影响。三道闸（流式 / key / 冷却）照样过。
  const override = String(request.headers.get("x-classlive-route") || "").trim().toLowerCase();
  // 测试码点名上游 = A/B 要的就是**那一家**：不换备用通道（主通道不可用就照旧退 DeepSeek）。
  // ⭐ 2026-12-18（问答出图 V0，总筹定）：测试码也能点名 openrouter —— 非流式直接打 orChatAttempt（cc 的同款兜底），
  //    失败不退 DeepSeek（下面 forced 那段回 4xx/5xx/503）；用一份用完即扔的冷却状态，测试失败不让真用户的 cc 兜底进冷却。
  //    流式点名 openrouter 与点名 cc 一样不算数（target = deepseek，后面走原来的快速通道判据）。
  const forced = !!(override && FORCE_UPSTREAMS.has(override) && routeOverrideAllowed(env, ev.name));
  const probe = testProbe(env, ev.name, (k) => request.headers.get(k));
  if (forced) probe.forced = true;   // 只点名上游的测试请求也算 A/B：失败不进共享冷却（见 cmdChatAttempt）
  // 测试码 body 带 provider.require_parameters: true → 合并进 orChatBody 拼的 provider（顺序 / allow_fallbacks 照旧）
  if (routeOverrideAllowed(env, ev.name) && body.provider?.require_parameters === true) probe.requireParams = true;
  // ⭐ 2026-12-16 测试码专用：流式请求点名 cc → 原样发给 CC（stream:true）、原样流回，不对冲、不退、不记用量。
  //    生产里流式永远不走 cc（`chatUpstream` 第一道闸），这条只为量 CC 流式首字；真用户带这个头也不认。
  if (probe.stream && forced && override === "cc" && body.stream && ccReady(env)) {
    const r = await fetch(CMD_CHAT_URL, {
      method: "POST",
      headers: { authorization: `Bearer ${env.CMD_CHAT_KEY || env.JEV_CC_KEY}`, "content-type": "application/json",
        "user-agent": CMD_CHAT_UA },
      body: JSON.stringify(cmdChatBody(env, body, callClass, probe)),
    });
    ev.up = `cmd-stream:${r.status}`;
    return new Response(r.body, { status: r.status, headers: {
      "content-type": r.headers.get("content-type") || "text/event-stream", "x-classlive-up": ev.up } });
  }
  const target = !forced ? await pickChatUpstream(env, body, callClass, rawMaxTok)
    : override === "openrouter" ? (!body.stream && env.OPENROUTER_KEY ? "openrouter" : "deepseek")
    : chatUpstream(env, { "*": override }, body, callClass, rawMaxTok, { backup: false });
  let up = null, fast = "", cmd = "", oc = "";
  let noDirect = false;   // cc 那类已经退过 OpenRouter：再失败也不退 DeepSeek 直连，错误原样回（客户端自己重试）
  const chain = [];   // cc / opencode 按实际尝试顺序记 tag（主通道 → 备用），进 ev.up
  // session 只要「同一安装同一调用类稳定」，install 缺失 / 形状不合 → anon。
  const tryOc = async () => {
    const a = await openCodeAttempt(env, body,
      await openCodeSession(request.headers.get("x-classlive-install") || "", callClass), ev.ver,
      declaredDeadlineS(request.headers.get("x-classlive-deadline")));
    oc = a.tag;
    chain.push(a.tag);
    return a.r;
  };
  const tryCc = async () => {
    const a = await cmdChatAttempt(env, body, callClass, probe);
    cmd = a.tag;
    chain.push(a.tag);
    return a.r;
  };
  const tryOr = async () => {
    const a = await orChatAttempt(env, body, callClass, probe,
      forced && override === "openrouter" ? { down: 0, bad: 0 } : orChatState);
    chain.push(a.tag);
    if (a.provider) ev.or_prov = a.provider;
    noDirect = true;
    return a.r;
  };
  // cc 在冷却 → `chatUpstream` 直接给 "openrouter"（备用），这里照打
  if (target === "openrouter") up = await tryOr();
  if (target === "cc" || target === "opencode") {
    up = await (target === "cc" ? tryCc() : tryOc());
    // 主通道失败 → 换备用一次。opencode 主通道：超时不换（时间已经花掉了）。
    // cc 主通道（12-16 起备用 = OpenRouter 同款）：超时也换 —— 原来超时就退 DeepSeek 直连，等的时间一样，只换落点。
    const tag = target === "cc" ? cmd : oc;
    if (!up && !forced && (target === "cc" || !/timeout$/.test(tag))) {
      const b = backupUpstream(env, target, body);
      if (b) up = await (b === "cc" ? tryCc() : b === "openrouter" ? tryOr() : tryOc());
    }
    // ⭐ 大预算 opencode **超时**：这次的时间已经花掉，不在本次里再等 cc，也**不退 DeepSeek**（作者：少花直连的钱）——
    //    回 504，客户端按自己的重试（`note_v2.one` 一块 3 次）再来；opencode 此时在 60 s 短冷却里，
    //    重试会经 `chatUpstream` 直接落到备用 cc（满 75 s）。cc 也不可用才照旧退 DeepSeek。
    if (!up && !forced && target === "opencode" && /timeout$/.test(oc)
        && backupUpstream(env, "opencode", body) === "cc") {
      ev.up = `${chain.join(">")}>retry-cc`;
      return new Response(JSON.stringify({ error: { message: "opencode timed out; retry will use the backup channel",
        type: "upstream_timeout" } }), { status: 504, headers: { "content-type": "application/json", "x-classlive-up": upHeader(ev.up) } });
    }
  }
  const hedge = (!up && useFastLlm(env, body, ev.country)) ? hedgeTarget(env) : null;
  if (hedge) {
    const r = await raceFirst({
      primary: (signal) => sendOpenRouter(env, body, signal),
      backup: (signal) => hedge.send(body, signal),
      hedgeMs: Number(env.FAST_LLM_HEDGE_MS) || FAST_LLM_HEDGE_MS,
      capMs: Number(env.FAST_LLM_FIRST_CAP_MS) || FAST_LLM_FIRST_CAP_MS,
    });
    if (FAST_LLM_COOLDOWN_STATUS.has(r.primaryStatus)) fastLlmDownUntil = Date.now() + FAST_LLM_COOLDOWN_MS;
    ev.hedge = r.hedged ? `${hedge.tag}:${r.winner || "none"}` : "";
    if (r.winner === "primary") { up = r.up; fast = "openrouter:200"; }
    else if (r.winner === "backup") {
      up = r.up;
      // 主路先失败才发的（不是对冲赢的）→ 记法同老的「退回」，面板口径不变：openrouter:500>deepseek:200
      const pre = r.primaryStatus ? `openrouter:${r.primaryStatus}` : "openrouter:hedge";
      fast = hedge.tag === "deepseek" ? `${pre}>deepseek:200` : `${pre}>${hedge.tag}:200`;
    } else {
      fast = `openrouter:${r.primaryStatus || "timeout"}` + (r.hedged ? `>${hedge.tag}:${r.backupStatus || "timeout"}` : "");
    }
  } else if (!up && useFastLlm(env, body, ev.country)) {
    try {
      const r = await fetchFastLlm(env, body);
      fast = `openrouter:${r.status}`;
      if (r.ok && r.body) up = r;
      else {
        if (FAST_LLM_COOLDOWN_STATUS.has(r.status)) fastLlmDownUntil = Date.now() + FAST_LLM_COOLDOWN_MS;
        try { await r.body?.cancel(); } catch { /* 错误响应体不要了 */ }
      }
    } catch (e) {
      fast = `openrouter:${e?.name === "AbortError" ? "timeout" : "err"}`;
    }
  }
  // ⭐ 2026-12-16（Owen 定：AI 中心测试期间 DeepSeek 官方 0 次）：测试码点名非 deepseek 的上游 → 失败就是失败，
  //    不退 DeepSeek 直连；按失败那一家的状态回（超时 504 / 坏内容·length 502 / 4xx·5xx 原样），x-classlive-up 带 tag。
  //    点名的那家此刻不可用（冷却 / 没 key）→ chatUpstream 给的是 deepseek → 同样不打，回 503。
  if (!up && forced && override !== "deepseek" && !body.stream) {   // 流式本来就不走 cc / opencode（第一道闸），照旧
    const tag = chain.at(-1) || `${override}:unavailable`;
    const m = /^[a-z]+:(\d{3})$/.exec(tag);
    const status = m ? Number(m[1]) : /timeout$/.test(tag) ? 504 : /unavailable$/.test(tag) ? 503 : 502;
    ev.up = chain.length ? chain.join(">") : tag;
    return new Response(JSON.stringify({ error: { message: `forced upstream failed: ${tag}`, type: "forced_upstream_failed" } }),
      { status, headers: { "content-type": "application/json", "x-classlive-up": upHeader(ev.up) } });
  }
  if (!up && noDirect) {
    ev.up = chain.join(">");   // cmd:402>openrouter:502 —— 不退直连（Owen 12-16）
    const headers = { "content-type": "application/json", "x-classlive-up": upHeader(ev.up) };
    return new Response(JSON.stringify({ error: { message: "cc and its OpenRouter backup both failed; retry later",
      type: "upstream_unavailable" } }), { status: 502, headers });
  }
  if (!up) {
    up = await fetch(DEEPSEEK_URL, {
      method: "POST",
      headers: { authorization: `Bearer ${env.DEEPSEEK_KEY}`, "content-type": "application/json" },
      body: JSON.stringify(body),   // 原 body：退回必须与不配 OPENROUTER_KEY 时逐字一致
    });
    const dsStatus = up.status;
    // ⭐ 4xx 救援（2026-11-07）：DeepSeek 余额 / 额度挂了时，再用 CC 试一次，预算 ×2。
    //    ⚠️ 没有这条的话，"atom / 章节改回 DeepSeek" 等于把 11-05 的整层全灭又装回去了 ——
    //       旧代码是 >400 全先走 CC，所以那时 DeepSeek 402 也伤不到 atom。
    //    只救 4xx：5xx / 超时让客户端自己的重试处理，别在这里叠。
    // ⭐ 3.11.1：**流式请求不救**。`cmdChatAttempt` 只解析 JSON，收 SSE 一定判 `cmd:200:bad`
    //    —— 每次 402 都白烧一次 CC；更坏的是 CC 若忽略 stream 回 200 JSON，客户端拿不到
    //    `data:` 行，会把英文原文当中文正文显示。CN 直连 DeepSeek，402 就回 402。
    if (DS_RESCUE_STATUS.has(dsStatus) && !cmd && !body.stream
        && (env.CMD_CHAT_KEY || env.JEV_CC_KEY)) {
      const dsText = await up.text();
      const a = await cmdChatAttempt(env, {
        ...body,
        max_tokens: Math.min(LLM_MAX_TOKENS, body.max_tokens * 2),
      }, callClass);   // 救援也按类补 reasoning_effort（chapter / merge 被 DeepSeek 402 时同样要关思考）
      cmd = `deepseek:${dsStatus}>${a.tag}`;
      up = a.r || new Response(dsText, {
        status: dsStatus,
        headers: { "content-type": up.headers.get("content-type") || "application/json" },
      });
      ev.up = [oc, cmd].filter(Boolean).join(">");   // opencode:402>deepseek:402>cmd:200（OCR 11-17）
    } else {
      const pre = [...chain, fast].filter(Boolean).join(">");   // opencode:402>deepseek:200 / cmd:timeout>deepseek:200
      ev.up = pre ? `${pre}>deepseek:${dsStatus}` : `deepseek:${dsStatus}`;
    }
  } else {
    ev.up = [...chain, fast].filter(Boolean).join(">");   // opencode:200 / opencode:402>cmd:200 / openrouter:200
  }
  const headers = { "content-type": up.headers.get("content-type") || "application/json" };
  // 实际走了哪条（cmd:timeout>deepseek:200 …）回给客户端：runner 把它记进产物 meta.ups（「谁写的」，总筹 12-16 起所有码都回）
  headers["x-classlive-up"] = upHeader(ev.up);
  if (!up.ok || !up.body) {
    return new Response(up.body, { status: up.status, headers });   // 上游错误原样回（不记用量）
  }
  if (body.stream) {
    const [toClient, toMeter] = up.body.tee();
    let usage = null;
    const p = usageFromStream(toMeter, () => { ev.first_ms = Date.now() - ev.t0; }, (v) => { ev.or_prov = v; })
      .then(async (u) => {
        usage = u;
        Object.assign(ev, usageFields(u));
        ev.done_ms = Date.now() - ev.t0;
        billNote(env, ctx, ev, u);
        if (await ok) return passes(env, "/usage", { code, ver: clientVer(request), ...usageFields(u) });
      })
      .catch(() => {});
    ctx?.waitUntil?.(p);
    // ⭐ 亚洲供应商测速（2026-12-08，见 probe.js）：真请求流完以后，按抽样发**合成句**（不带用户原文）给几家对照。
    if (probeWanted(env, ev, body)) {
      ev.pair = crypto.randomUUID().slice(0, 12);   // 真请求那条事件也带上，分析时按它配对
      const sendArm = (arm, b, signal) => (arm === "deepseek" ? sendDeepSeek(env, b, signal) : sendOpenRouter(env, b, signal, arm.slice(3)));
      ctx?.waitUntil?.(p.then(() => runProbe(env, body, ev, usage, track, sendArm)).catch(() => {}));
    }
    ev.pending = p;   // 事件等 usage 到了再写（见 fetch 末尾）
    return new Response(toClient, { status: up.status, headers });
  }
  const text = await up.text();
  ev.first_ms = ev.done_ms = Date.now() - ev.t0;   // 非流式：整段一起到
  let u = null, jr = null;
  try { jr = JSON.parse(text); u = jr?.usage; } catch { /* 非 JSON 照样回 */ }
  Object.assign(ev, usageFields(u));
  // ⭐ 观测（2026-11-07）：只看 status 分不清"200 但内容坏了"。这三列是那条的判断依据。
  if (jr) {
    const c = jr?.choices?.[0];
    ev.finish = String(c?.finish_reason || "").slice(0, 16);
    ev.visible_chars = String(c?.message?.content ?? "").length;
  }
  ev.reasoning_tok = Number(u?.completion_tokens_details?.reasoning_tokens ?? 0) || 0;
  ctx?.waitUntil?.(ok.then((y) => { if (y) reportUsage(env, ctx, { code, ver: clientVer(request), ...usageFields(u) }); }));
  billNote(env, ctx, ev, u);
  return new Response(text, { status: up.status, headers });
}

// 中国区访客走 CommandCode 吗？—— 两层判据见 `JEV_CC_COUNTRIES_DEFAULT` / `JEV_CN_TZ`。
// ⚠️ 没配 `JEV_CC_KEY` 就**永远不走**（fail-safe：secret 缺了不能让选路炸掉，同 Soniox 的分区那条）。
export function useCommandCodeJev(env, ev) {
  if (!env.JEV_CC_KEY) return false;
  const cc = String(ev?.country || "").toUpperCase();
  const list = String(env.JEV_CC_COUNTRIES ?? JEV_CC_COUNTRIES_DEFAULT)
    .split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
  if (cc && list.includes(cc)) return true;
  return JEV_CN_TZ.test(String(ev?.tz || ""));
}

// 一次上游调用。`ua` 为空就不带那个头（官方不需要）。
function askJev(url, model, key, ua, body) {
  const headers = { authorization: `Bearer ${key}`, "content-type": "application/json" };
  if (ua) headers["user-agent"] = ua;
  return fetch(url, { method: "POST", headers,
    body: JSON.stringify({ model, state: body.state, questions: body.questions }) });
}

async function jev(request, env, ctx, code, ev, ok = Promise.resolve(true)) {
  if (!env.JEV_KEY && !env.JEV_CC_KEY) return json(503, { error: "jev_not_configured" });
  if (Number(request.headers.get("content-length")) > JEV_MAX_BYTES) return json(413, { error: "too_large" });
  const raw = await request.text();
  if (raw.length > JEV_MAX_BYTES) return json(413, { error: "too_large" });
  let body;
  try { body = JSON.parse(raw); } catch { return json(400, { error: "bad_json" }); }
  const q = body && typeof body.questions === "object" && body.questions ? Object.keys(body.questions).length : 0;
  if (!body || typeof body.state !== "string" || q < 1 || q > JEV_MAX_Q) return json(400, { error: "bad_request" });
  // 尝试过哪几家 —— `ev.up` 里按顺序记（`jev-cc:403,jev:200`），面板能看出「换了道又退回来了」。
  const tried = [];
  let up = null;
  if (useCommandCodeJev(env, ev)) {
    up = await askJev(JEV_CC_URL, JEV_CC_MODEL, env.JEV_CC_KEY, JEV_CC_UA, body);
    tried.push(`jev-cc:${up.status}`);
    ev.model = JEV_CC_MODEL;
    // CommandCode 不配合（403 / 429 / 断流）→ **同一请求退回官方**，不能让中国区用户因为换道反而没有 Jev。
    // ⚠️ 只有 2xx 才认；其余一律退（多发一次比整块功能哑掉便宜）。
    if (up.ok) {
      ev.up = tried.join(",");
    } else if (!env.JEV_KEY) {
      ev.up = tried.join(",");
    } else {
      up = null;
    }
  }
  if (!up) {
    // ⚠️ 2026-12-02：只配了 JEV_CC_KEY 而这条请求不走 CC（国家/时区不在名单）时，上面会落到这里 ——
    // 不判就等于拿 `Bearer undefined` 打官方端点（上游 401），客户端会当成「上游拒绝」而不是契约里的
    // 503 `jev_not_configured`，降级判定走错分支。fail-closed 要落到契约上。
    if (!env.JEV_KEY) return json(503, { error: "jev_not_configured" });
    up = await askJev(JEV_URL, JEV_MODEL, env.JEV_KEY, "", body);
    tried.push(`jev:${up.status}`);
    ev.model = JEV_MODEL;
    ev.up = tried.join(",");
  }
  const text = await up.text();
  ev.jev_q = q;
  if (up.ok) ctx?.waitUntil?.(ok.then((y) => { if (y) reportUsage(env, ctx, { code, jev_q: q, ver: clientVer(request) }); }));   // 上游错误不记用量（同 chat）
  return new Response(text, { status: up.status, headers: { "content-type": up.headers.get("content-type") || "application/json" } });
}

// ---- 实时转写（Soniox WebSocket）：只发一把临时 key，客户端拿了自己连，**Worker 不碰音频** ----
// 认证与转写同路：只认通行码（公开令牌在 route 里就被 401 掉了）；查码走 passGate（kind="rt"，
// 额度按已回收的 rt_s 判）；晚到的拒绝照 settleGate 的语义 —— key 已经发出来了但**不给**，上游最多白花一把。
// 上游不配合（非 2xx / 超时 / 回包没 key）一律 502，客户端按「云端不可用」降级。出处见 soniox-core.js 文件头。
async function sonioxKey(env, code, install, ev, request, web = false) {
  const gate = await passGate(env, code, install, "rt", web, deviceOf(request));
  if (gate.deny) return gate.deny;
  if (!env.SONIOX_KEY) return json(503, { error: "soniox_not_configured" });   // fail-closed：没配就谁都不给
  // 可参数（客户端探测 / 联调用；老客户端不发 body，逐字退回改前行为）：
  //   region  只在**那个区配了 key** 时才生效（没配 / 拼错 -> 忽略回默认 —— 与 pickRegion 同一条 fail-safe）；
  //   purpose=probe -> 15 s 会话上限的探测 key；事件里带 `:probe`，便于把探测与真上课的花费分开看。
  const body = await request.json().catch(() => ({}));
  const b = body && typeof body === "object" ? body : {};
  const probe = b.purpose === "probe";
  const want = typeof b.region === "string" ? b.region.trim().toLowerCase() : "";
  const explicit = REGION_NAMES.includes(want) && regionKey(env, want) ? want : "";
  const region = explicit || pickRegion(ev.country, env, request.cf?.continent);
  let max_session_s = probe ? PROBE_MAX_SESSION_S : maxSessionS(env);
  // 网页路径要「今日剩余额度」这个数，而短租命中时它只在 late 里（见 passGate）—— 领 key 是低频动作
  // （一节课一次），多等一次 DO 不妨。桌面 / 探测 key 不进这个分支，逐字不变。
  if (web && !probe && gate.left === undefined && gate.late) {
    const r = await gate.late;
    if (r.deny) return r.deny;
    gate.left = r.left;
  }
  // 网页的日额度是**软闸**（用量靠 Cron 每小时回收），所以领 key 时还要把会话上限压到「今天还剩多少」，
  // 否则今天已用 4 h 59 m 的人领一把 3 h 的 key，今天就能上 8 h。剩余 <= 0 的那个码已经在 passGate 的
  // check 里被拒了（reason=quota），这里只需要「压」，不需要再判。
  // 老 DO（没有 web_rt_left_s 这个字段）/ 桌面（不传 client=web）-> 逐字不变。
  if (web && !probe && Number.isFinite(gate.left)) max_session_s = Math.max(1, Math.min(max_session_s, Math.floor(gate.left)));
  ev.model = STT_RT_MODEL;
  const mint = await mintTempKey({
    region, name: code.split("-")[1], ref: web ? webRef(code.split("-")[1]) : undefined,
    maxSessionS: max_session_s, apiKey: regionKey(env, region),
  });
  ev.up = `soniox-${region}:${mint.status || "timeout"}${probe ? ":probe" : ""}`;   // ⚠️ 只记状态码，**key 本身绝不进日志 / 事件**
  // 上游挂了要留一行（不然 502 风暴在日志里看不见）；仍然只记状态码。
  if (!mint.api_key) console.log(JSON.stringify({ soniox: "mint_failed", region, probe, status: mint.status || "timeout" }));
  const res = mint.api_key
    ? json(200, { api_key: mint.api_key, ws_url: wsUrl(region), region,
                  expires_in_seconds: KEY_TTL_S, max_session_s,
                  // 网页要显示「今天还剩 X 小时」；null = 不限。桌面 / 探测 key 不带这个字段（逐字不变）。
                  ...(web && !probe && gate.left !== undefined ? { web_rt_left_s: gate.left } : {}) })
    : json(502, { error: "soniox_upstream" });
  return settleGate(gate, res);
}

// ---- 用量回收（Cron，每小时）----
// Worker 看不到音频流（客户端直连 Soniox），用量的**唯一**记录是 Soniox 的用量日志：每条带
// client_reference_id（桌面的码名 / 网页的 `<码名>-web`，见 soniox-core.splitRef）。这里把音频秒补进
// Passes 的 rt_s（键与 usage() 同一格），网页那部分另记 rt_web_s。
// ⚠️ 去重与游标都在 Passes 里（passes-core 的 /admin/rt/*）：一个 DO 调用里完成「去重 + 找码 + 落账 + 推游标」，
//    所以同一条日志不会记两次、也不会记一半；窗口起点由 DO 按 OVERLAP 回退，重叠段靠 uuid 去重。
// ⚠️ 每个配置了 key 的区各拉各的（`configuredRegions`，加区不改这里）；没配 key 的区整个跳过。
async function reclaimUsage(env, region, nowMs) {
  const apiKey = regionKey(env, region);
  if (!apiKey) return;
  const cur = await passes(env, "/admin/rt/cursor", { region }).then((r) => r.json()).catch(() => null);
  if (!cur || cur.error) {
    console.log(JSON.stringify({ soniox: "cursor_unavailable", region, err: cur?.error ?? null }));
    return;
  }
  if (!(nowMs > cur.from_ms)) return;   // 窗口是空的（同一分钟跑了两次 / 时钟倒着走）：什么都不做
  const { records, bad, error, more } = await collectUsage({ region, apiKey, sinceMs: cur.from_ms, untilMs: nowMs });
  if (error !== null) {   // 上游不配合：游标**不动**，下轮整个窗口重来（真重复了由 uuid 去重兜住）
    console.log(JSON.stringify({ soniox: "usage_failed", region, status: error }));
    return;
  }
  // 拉满页数还有下一页：游标只推到**已拉到的最后一条**，别把没拉到的那些甩在窗口外。
  const until = more && records.length ? records.reduce((m, r) => Math.max(m, r.end_ms), 0) : nowMs;
  const out = await passes(env, "/admin/rt/import", { region, until_ms: until, records })
    .then((r) => r.json()).catch(() => null);
  console.log(JSON.stringify({ soniox: "usage", region, got: records.length, bad, more, out }));
}

// 管理接口：只认 ADMIN_TOKEN（fail-closed：没配就谁都不认）。路径 /v1/admin/x -> DO 的 /admin/x。
// ⚠️ 路由表那两条（routes/get|set）：set 原样转给 DO 校验/落盘，get 由 Worker 拼上「默认表 / env 表」
//    —— 只在 Worker 里知道的 `CMD_CHAT_CLASSES` / `CHAT_ROUTES` 得跟 DO 表一起回，否则 `cl_admin route`
//    只能看到半张表，标不出「这条来自哪里」。
// 只读令牌 ADMIN_RO_TOKEN（2026-11-22，给 VPS 上的远程只读面板 / Muse 用）：只放行下面这些**读**路径，
// 写操作（add / revoke / renew / limit / delete / routes/set / rt/*）一律 403。没配这个 secret = 不认只读令牌。
export const ADMIN_RO_PATHS = new Set([
  "/v1/admin/list", "/v1/admin/stats", "/v1/admin/quota", "/v1/admin/minutes", "/v1/admin/devices",
  "/v1/admin/web/list", "/v1/admin/web/get", "/v1/admin/runner/state", "/v1/admin/routes/get", "/v1/admin/terms/stats",
  "/v1/admin/terms/all", "/v1/admin/web/tail",
]);
async function admin(request, env, path) {
  const got = request.headers.get("authorization") || "";
  const full = env.ADMIN_TOKEN && got === `Bearer ${env.ADMIN_TOKEN}`;
  const ro = !full && env.ADMIN_RO_TOKEN && got === `Bearer ${env.ADMIN_RO_TOKEN}`;
  if (!full && !ro) return new Response("unauthorized", { status: 401 });
  if (ro && !ADMIN_RO_PATHS.has(path)) return new Response("read-only token", { status: 403 });
  const body = await request.json().catch(() => ({}));
  // 测试数据（W20）：遥测 / 录音存在 R2（WEB_DATA），不进 Passes DO —— 直接在这一层读。
  if (path === "/v1/admin/web/list" || path === "/v1/admin/web/get") return adminWeb(env, path, body);
  // 笔记 / 实时总结任务队列的现状（看板用，Claude 11-20）：job 计数 + 最近任务 + 正在上的课
  if (path === "/v1/admin/runner/state") {
    const r = await hubFetch(env, "/admin_state", { limit: body?.limit });
    if (!r) return json(503, { error: "runner_hub_missing" });
    return json(r.status, await r.json().catch(() => ({ error: "upstream" })));
  }
  // 术语共享池规模（只读，2026-11-22）：多少码、多少课、多少词、跨码重合的有几个
  if (path === "/v1/admin/terms/stats") {
    const st = await adminTermsStats(env);
    return st ? json(200, st) : json(503, { error: "web_terms_pool_missing" });
  }
  // 全部码的个人术语（只读，2026-12-03：共享词库统计 / 种子）。码清单从 Passes 拿，明文码只在 Worker 里换 hash。
  if (path === "/v1/admin/terms/all") {
    if (!env.WEB_TERMS) return json(503, { error: "web_terms_missing" });
    const lr = await passes(env, "/admin/list", {});
    if (!lr.ok) return json(502, { error: "passes_list", status: lr.status });
    const { codes } = await lr.json();
    return json(200, await adminTermsAll(env, codes));
  }
  // 网页只读调试通道（2026-12-03，测试用户已授权）：live 表 + 某码的逐句（晚 ≤30 s）+ 遥测（近实时）。见 admin-tail.js
  if (path === "/v1/admin/web/tail") {
    const lr = await passes(env, "/admin/list", {});
    if (!lr.ok) return json(502, { error: "passes_list", status: lr.status });
    const { codes } = await lr.json();
    const hr = await hubFetch(env, "/admin_state", { limit: 1 });
    const live = hr && hr.ok ? ((await hr.json().catch(() => ({}))).live || []) : [];
    return adminTail(env, body, { codes, live });
  }
  // 本课种子词（**写**，不在 ADMIN_RO_PATHS 里 → 只读令牌 403）。2026-12-03，见 docs/PLAN-shared-terms-20261203.md
  if (path === "/v1/admin/terms/seed") {
    const r = await adminTermsSeed(env, body);
    return json(r.status, r.body);
  }
  if (path === "/v1/admin/routes/get") { const snap = await routesSnapshot(env); return json(snap.error ? 502 : 200, snap); }
  // 额度快照住在另一个 DO 上（Passes 那边没有这些计数），所以这一条单独分流。
  const res = path === "/v1/admin/quota"
    ? await quota(env, "/admin/state", body)
    : await passes(env, path.slice(3), body);
  // 写了一新张表就作废本 isolate 的缓存（其余 isolate 仍要等 ~60 s，这就是 cl_admin 提示那句的来源）。
  if (path === "/v1/admin/routes/set" && res.ok) _resetRoutes();
  return new Response(res.body, { status: res.status, headers: { "content-type": "application/json" } });
}

// 生效表的全貌：默认（env.CMD_CHAT_CLASSES）< env.CHAT_ROUTES < DO 存的那张。
// `effective` 是马上就要用的那张；前三个字段给 `cl_admin route` 标「来自哪里」。
async function routesSnapshot(env) {
  // ⚠️ DO 读不到就**报错**，不能装成「stored 是空的」（OCR 11-17）：`cl_admin route <类> <上游>`
  //    是「读 stored → 改一条 → 整张写回」，把空表当真会把线上已设的整张表抹掉。
  let stored;
  try {
    const r = await passes(env, "/admin/routes/get", {});
    if (!r.ok) return { error: `DO 读路由表失败（${r.status}）` };
    stored = (await r.json())?.routes || {};
  } catch (e) {
    return { error: `DO 读路由表失败（${String(e?.message || e).slice(0, 80)}）` };
  }
  const envTable = envRoutes(env) || {};
  const defaults = defaultRoutes(env);
  return { upstreams: [...UPSTREAMS], stored, env: envTable, defaults,
           effective: mergeRoutes(defaults, envTable, stored) };
}

// ---- Quota DO ----
async function quota(env, path, payload) {
  const stub = env.QUOTA.get(env.QUOTA.idFromName(DO_NAME));
  return stub.fetch(`https://quota${path}`, { method: "POST", body: JSON.stringify(payload) });
}
async function getPlan(env, seconds, country = "") {
  try {
    const res = await quota(env, "/plan", { chain: CHAIN, seconds, country });
    if (res.ok) return await res.json();
  } catch { /* 落到下面 */ }
  // DO 不可用：开放而不是挂掉（Groq 429 / 千问 403 自己会兜住），只是少了主动降级。
  // ⚠️ 此时 R17 的千问每日 3000 段上限、R18 的 Groq 音频秒上限也一并失效 —— 接受（DO 免费档超限才会走到这）。
  console.log(JSON.stringify({ quota: "unavailable" }));
  return { groq: V3, qwen: CHAIN, fallback: true };   // fallback：不进租约
}
async function takeTurbo(env, seconds) {
  try {
    const res = await quota(env, "/plan", { chain: CHAIN, seconds, model: TURBO });
    if (res.ok) return (await res.json()).groq === true;
  } catch { /* 落到下面 */ }
  return true;   // DO 不可用：同 getPlan，开放（Groq 自己 429 会兜住）
}

// ---- Groq ----
// Groq 每次回包带的剩余额度（2026-10-14 实测头名）；缺任何一个就当没有。
function groqHdr(h) {
  const g = (k) => h?.get?.(`x-ratelimit-${k}`);
  const v = [g("remaining-requests"), g("remaining-audio-seconds"), g("limit-requests"), g("limit-audio-seconds")];
  if (v.some((x) => x == null || x === "")) return null;
  const [req, aud, req_lim, aud_lim] = v.map(Number);
  return [req, aud, req_lim, aud_lim].every(Number.isFinite) ? { req, aud, req_lim, aud_lim } : null;
}

// run = {env, audio, sig, deadline, tried, report}：一次请求内各供应商共用的上下文。
async function tryGroq(run, model = V3) {
  const { env, audio, sig, deadline, tried, report, country } = run;
  const tag = model === V3 ? "groq" : "turbo";
  const form = new FormData();
  form.append("file", new Blob([audio], { type: "audio/ogg" }), "audio.ogg");
  form.append("model", model);
  form.append("language", "en");
  form.append("response_format", "verbose_json");
  form.append("temperature", "0");
  // ⚠️ 故意不传 prompt：喂术语 WER 10.1 -> 15.2% 并编造整句（RESEARCH §13.3）。
  let r;
  try {
    r = await timedFetch(GROQ_URL, { method: "POST", headers: { authorization: `Bearer ${env.GROQ_KEY}` }, body: form }, T.groq, sig, deadline);
  } catch {
    tried.push(`${tag}:` + (sig.aborted ? "cancelled" : "timeout"));
    throw new Skip();
  }
  tried.push(`${tag}:${r.status}`);
  // Groq 按**访客国家**拦（Cloudflare 把原访客国家带进子请求）：2026-10-15 CN 访客 739/739 groq:403；
  // 探针 Worker 放在 HKG / SIN 跑、访客 GB 时都是 200 —— 跟机房无关，换 placement 也绕不开。
  // 报给 DO：这个国家 6 h 内不再试 Groq、不预扣 Groq 额度（quota-core 的 groq_blocked）。
  if (r.status === 403) {
    run.blocked = true;
    console.log(JSON.stringify({ groq403: country, msg: String(r.body?.error?.message ?? "").slice(0, 120) }));
    if (country) report({ groq_blocked: country });
  }
  const hdr = groqHdr(r.headers);   // 200 与 429 都带；有就报给 DO（见 quota-core.js 的 hdr）
  if (hdr && r.status !== 429) report(model === V3 ? { groq_hdr: hdr } : { groq_hdr: hdr, model });
  if (r.status === 429) {
    const cd = parseInt(r.headers.get("retry-after"), 10) || 60;
    report({ groq_cooldown_s: cd, ...(hdr ? { groq_hdr: hdr } : {}), ...(model === V3 ? {} : { model }) });
    throw new Skip();
  }
  const b = r.body;
  if (r.status !== 200 || !b || typeof b.text !== "string") throw new Skip();
  const segs = Array.isArray(b.segments) ? b.segments : [];
  if (segs.length && segs.every((s) => s.no_speech_prob > NO_SPEECH)) {
    return { text: "", model };   // 静音：当空返回，不升级千问
  }
  if (segs.some((s) => s.compression_ratio > DEGENERATE_CR)) throw new Skip();   // 退化 -> 千问
  return { text: b.text.trim(), model };
}

// ---- 千问 ----（请求体照 docs/experiments/cloud_asr_20261010/qcn.py 的 call()，已实测）
function qwenBody(model, b64) {
  const uri = `data:audio/ogg;base64,${b64}`;
  if (model.startsWith("qwen-audio")) {
    return {
      model,
      input: { messages: [{ role: "user", content: [{ type: "input_audio", input_audio: { data: uri } }] }] },
      parameters: { format: "opus", sample_rate: "16000", language_hints: ["en"] },
    };
  }
  return {
    model,
    input: { messages: [{ role: "user", content: [{ audio: uri }] }] },
    parameters: { asr_options: { language: "en", enable_itn: false } },
  };
}
const qwenText = (b) => b?.output?.choices?.[0]?.message?.content?.[0]?.text ?? b?.output?.text;

async function tryQwen({ env, audio, sig, deadline, tried, report }, models) {
  const b64 = toBase64(audio);
  report({ qwen_used: 1 });   // R17：每段只计一次（不是每个模型一次）
  for (const model of models) {
    if (sig.aborted) throw new Skip();
    let r;
    try {
      r = await timedFetch(QWEN_URL, {
        method: "POST",
        headers: { authorization: `Bearer ${env.QWEN_KEY}`, "content-type": "application/json", "x-dashscope-sse": "disable" },
        body: JSON.stringify(qwenBody(model, b64)),
      }, T.qwen, sig, deadline);
    } catch {
      tried.push(`${model}:${sig.aborted ? "cancelled" : "timeout"}`);
      continue;
    }
    tried.push(`${model}:${r.status}`);
    const code = r.body?.code;
    if (r.status === 200) {
      const text = qwenText(r.body);
      if (typeof text === "string") return { text: text.trim(), model };
    } else if (r.status === 400 && (code === NO_WORDS || r.body?.message === NO_WORDS)) {
      // ⚠️ 实测（2026-11-19 国际站）：静音回 `{code:"CLIENT_ERROR", message:"ASR_RESPONSE_HAVE_NO_WORDS"}`，
      //    只比 code 会把静音当失败 → 再试 3.0（静音回 400 {}）→ 整段 503。
      return { text: "", model };
    } else if (r.status === 403) {
      if (code === FREE_TIER_ONLY) { report({ exhausted: model }); continue; }   // 额度用完：永久跳过
      report({ qwen_cooldown_s: 3600 });   // 欠费 / 权限：整组歇一小时，别再烧
      throw new Skip();
    }
    // 429 / 5xx / 其他：试下一个模型，不报 DO
  }
  throw new Skip();
}

async function transcribe(env, ctx, audio, seconds, t0, planP = null, country = "") {
  const deadline = t0 + T.total;
  const tried = [];
  const budget = new AbortController();
  const budgetTimer = setTimeout(() => budget.abort(), Math.max(0, deadline - Date.now()));
  let hedgeTimer;
  const report = (r) => {
    if (r.groq_cooldown_s || r.qwen_cooldown_s || r.exhausted || r.groq_blocked) { lease.plan.clear(); lease.gen += 1; }
    const p = quota(env, "/report", r).catch(() => {});
    ctx?.waitUntil?.(p);
  };
  try {
    const run = { env, audio, sig: budget.signal, deadline, tried, report, country };
    const plan = await (planP ?? getPlan(env, seconds, country));
    const models = env.QWEN_KEY ? plan.qwen : [];
    const primary = env.GROQ_KEY ? plan.groq : null;   // V3 | TURBO | null
    const groqP = primary ? tryGroq(run, primary) : Promise.reject(new Skip());
    // 千问何时起跑：Groq 失败的当下，或 Groq 发出 1.2 s 还没回（对冲），取早者。
    const qwenP = models.length
      ? (async () => {
          const groqFailed = groqP.then(() => new Promise(() => {}), () => {});
          const hedge = new Promise((res) => { hedgeTimer = setTimeout(res, T.hedge); });
          await Promise.race([groqFailed, hedge]);
          return tryQwen(run, models);
        })()
      : Promise.reject(new Skip());
    let won = null;
    try { won = await Promise.any([groqP, qwenP]); } catch { /* 全部失败 */ }
    // 最后一道：主力是 v3、它与千问都没拿到（额度满 / 冷却 / 都挂了）且预算还够一次 Groq -> turbo。
    // 主力已经是 turbo / null（turbo 桶已问过）就不再问。
    // Groq 刚因国家回 403 -> turbo 同样会 403，不问。
    if (!won && primary === V3 && !run.blocked && deadline - Date.now() > 500 && await takeTurbo(env, seconds)) {
      try { won = await tryGroq(run, TURBO); } catch { /* 也没拿到 */ }
    }
    const ms = Date.now() - t0;
    if (!won) {
      console.log(JSON.stringify({ result: "all_failed", ms, tried }));
      return { res: json(503, { error: "all_failed", tried: [...tried] }), model: null, tried };
    }
    const provider = won.model.startsWith("whisper") ? "groq" : "qwen";
    console.log(JSON.stringify({ provider, model: won.model, ms, tried }));
    const words = won.text ? won.text.split(/\s+/).filter(Boolean).length : 0;   // 只记个数，不记文本
    return { res: json(200, { text: won.text, provider, model: won.model, ms, tried: [...tried] }), model: won.model, tried, words };
  } finally {
    clearTimeout(budgetTimer);
    clearTimeout(hedgeTimer);
    budget.abort();   // 落败的一路（Groq 或千问）在这里被掐掉
  }
}

export default {
  async fetch(request, env, ctx) {
    const t0 = Date.now();
    const path = new URL(request.url).pathname;
    // CORS 预检必须在鉴权**之前**（否则浏览器永远看到 401）；名单外的预检仍然是原来的 404（cors.js）。
    const pre = preflight(request, env);
    if (pre) return pre;
    if (request.method === "POST" && path.startsWith("/v1/admin/")) return admin(request, env, path);   // 管理调用不进事件
    const ev = newEvent(request, path, t0);
    // ⭐ 中国区更新镜像（2026-11-18）：git 只读协议转发 GitHub，见 git-mirror.js 文件头。不走下面的认证 / 查码。
    const res = isGitPath(path) ? await gitMirror(request, env, ev)
      : await route(request, env, ctx, ev, path, t0);
    ev.status = res.status;
    ev.ms = Date.now() - t0;   // 流式翻译：到响应头为止（首包），不是整段流
    if (ev.pending) ctx?.waitUntil?.(ev.pending.then(() => track(env, ev)));
    else track(env, ev);
    // 成功与错误（4xx / 5xx）一律补头；名单外路径原样返回（cors.js 自己判路径与来源）。
    return withCors(request, env, res);
  },

  // Cron（wrangler.toml 的 [triggers]）：每个配置了 key 的区各拉各的用量日志，回收进 Passes。
  // 用 event.scheduledTime 当窗口末尾 —— 定时的语义就是「拉到这一刻」，顺带给测试一个确定的时钟。
  // 一个区挂了不影响另一个；这里自己吞掉异常并**记一行**（cron 没有重试，抛出去也只是多一条 invocation 报错）。
  async scheduled(event, env) {
    const nowMs = Number(event?.scheduledTime) || Date.now();
    await Promise.all(configuredRegions(env).map((region) =>
      reclaimUsage(env, region, nowMs).catch((e) =>
        console.log(JSON.stringify({ soniox: "reclaim_threw", region, msg: String(e).slice(0, 120) })))));
    // W22（契约 §2）：顺手扫一遍全局 hub —— 超 3 h 没逐句的 live 删掉、租约过期的任务回收。
    // 同 cron 自己的立场：挂了只记一行，不抛。
    try {
      await withTimeout(hubFetch(env, "/sweep", {}), 5000);
    } catch (e) {
      console.log(JSON.stringify({ runner_hub: "sweep_failed", msg: String(e).slice(0, 120) }));
    }
  },
};

async function route(request, env, ctx, ev, path, t0) {
  // 网页版会话账本（/v1/web/*，docs/API-web-v0-20261117.md §3）：方法不止 POST，所以排在白名单之前。
  // ⚠️ 老的四条路由与「未知路径 404」逐字不变（那一行白名单一个字都没动）。
  // /v1/ai/*（课后 AI 中心，PLAN-ai-hub §4）：同一套网页鉴权（通行码 + 网页客户端 + 来源白名单 + install），见 webRoute
  if (path === "/v1/web/" || path.startsWith("/v1/web/") || path === "/v1/ai/ask") return webRoute(request, env, ctx, ev, path);
  // runner 接口（W22，契约 CONTRACT-runner-20261120.md §3）：只认 RUNNER_TOKEN，不吃通行码、不进 passGate。
  if (path.startsWith("/v1/runner/")) return runnerRoute(request, env, path);
  // BLDdoc 服务接口（2026-12-13）：只认 DOC_SERVICE_TOKEN，不吃通行码头、不进 passGate。见 doc-routes.js。
  if (path.startsWith("/v1/doc/")) return docRoute(request, env, path);
  if (request.method !== "POST"
      || !(path === "/v1/transcribe" || path === "/v1/chat/completions" || path === "/v1/jev"
           || path === "/v1/soniox/key")) {
    return new Response("not found", { status: 404 });
  }
  // 认证：公开令牌（只能转写）或通行码 `cl-<名字>-<随机>`（转写 + 翻译，记到人名下）。
  // ⚠️ fail-closed：secret 没配时 "Bearer undefined" 不能放行（同上传 Worker）。
  const auth = request.headers.get("authorization") || "";
  const code = auth.startsWith("Bearer cl-") ? auth.slice(7) : null;
  if (code !== null && (!CODE_RE.test(code) || !env.PASSES)) {
    return json(403, { error: "unknown" });
  }
  const expected = env.CLIENT_TOKEN ? `Bearer ${env.CLIENT_TOKEN}` : null;
  if (code === null && (!expected || auth !== expected)) {
    return new Response("unauthorized", { status: 401 });
  }
  ev.name = code === null ? "public" : code.split("-")[1];   // 码已过 CODE_RE：中间段就是名字
  // 计费头（W22 契约 §6）：chat / jev 两条代付路径都走这里 —— 只对 runner 码名认 X-ClassLive-Bill-To。
  if (path === "/v1/chat/completions" || path === "/v1/jev") ev.bill_to = billToOf(request, env, ev.name);
  if ((path === "/v1/chat/completions" || path === "/v1/jev" || path === "/v1/soniox/key") && code === null) {
    return new Response("unauthorized", { status: 401 });   // 公开令牌不代付翻译 / 打分 / 实时转写的 key
  }
  const install = request.headers.get("x-classlive-install") || "";
  if (!INSTALL_OK.test(install)) return new Response("bad install id", { status: 400 });
  const web = isWeb(request);

  // 翻译：只有通行码能走到这；不过下面那两道限流 —— 码是个人的、能吊销、能限额，
  // 而一节课的翻译请求（定稿 + 草稿译文）每分钟会超过转写那套 30 / 60 的限。
  // 翻译首字：中国用户落 HKG，查码那一趟 DO 约 210 ms，原来全压在首字前面（10-15：CN p50 395 ms vs IE 343 ms）。
  if (path === "/v1/chat/completions" || path === "/v1/jev") {
    const kind = path === "/v1/jev" ? "jev" : "llm";
    const gate = await passGate(env, code, install, kind, web, deviceOf(request));
    if (gate.deny) return gate.deny;
    const ok = gate.late ? gate.late.then((r) => !r.deny) : Promise.resolve(true);
    const res = kind === "llm" ? await chat(request, env, ctx, code, ev, ok, web) : await jev(request, env, ctx, code, ev, ok);
    return settleGate(gate, res);
  }

  // 令牌公开、install_id 客户端随便造 -> 按 install 限流挡不住，所以再按 IP 限一道（R17，同上传 Worker）。
  const ip = request.headers.get("cf-connecting-ip") || "0.0.0.0";
  if (!(await env.PER_IP.limit({ key: ip })).success) {
    return new Response("rate limited", { status: 429, headers: { "retry-after": "60" } });
  }
  const { success } = await env.PER_INSTALL.limit({ key: install });
  if (!success) return new Response("rate limited", { status: 429, headers: { "retry-after": "60" } });

  // 实时转写：只发一把临时 key（客户端拿了自己连 Soniox），所以这里没有音频 body 要读
  // （`sonioxKey` 自己读那个可选的 `{region, purpose}` —— 别的路一个字节都不读）。
  if (path === "/v1/soniox/key") return sonioxKey(env, code, install, ev, request, web);

  // R20：先看 Content-Length，超了不读；但它可以谎报，所以读完仍按**实际字节数**再判一次。
  if (Number(request.headers.get("content-length")) > MAX_BYTES) return new Response("too large", { status: 413 });
  const audio = await request.arrayBuffer();
  if (audio.byteLength === 0) return new Response("empty body", { status: 400 });
  if (audio.byteLength > MAX_BYTES) return new Response("too large", { status: 413 });

  const raw = parseFloat(request.headers.get("x-audio-seconds"));
  const seconds = Number.isFinite(raw) ? Math.min(Math.max(raw, 0), SECONDS_MAX) : SECONDS_DEFAULT;
  // 查码（Passes DO）与选路（Quota DO）一起问：两个 DO 都在欧洲，从香港节点串着问是两个来回。
  // 2026-10-15 实测中国用户（HKG）70 条 trace：查码 p50 210 ms、选路 213 ms，占 Worker 耗时的 38%。
  // 代价：被拒的码也会在 Quota 里占一次 Groq 额度（getPlan 会预扣）—— 拒绝很少见，接受。
  // 两者在租期内还能连这一个来回也不等（见文件头「短租」）。
  const planP = planFor(env, ctx, seconds, ev.country);   // 永不 reject（DO 不可用时自己退回开放）
  let gate = { deny: null, late: null };
  if (code !== null) {
    gate = await passGate(env, code, install, "asr", web, deviceOf(request));
    if (gate.deny) return gate.deny;
  }
  ev.audio_s = seconds;
  const { res, model, tried, words = 0 } = await transcribe(env, ctx, audio, seconds, t0, planP, ev.country);
  ev.words = words;
  ev.model = model ?? "";
  ev.up = tried.join(",");
  if (gate.late && (await gate.late).deny) return settleGate(gate, res);   // 上游已花掉，但结果不给、不记用量
  if (code !== null && res.status === 200) {
    reportUsage(env, ctx, { code, asr_s: seconds, model, ver: clientVer(request) });
  }
  return res;
}

// ---- 网页版会话账本（W12）：POST /v1/web/session · PUT …/:id/lines · POST …/:id/end · GET …/:id · GET …/sessions · DELETE /v1/web/data ----
// W18 新增：PATCH /v1/web/session/:id 改课名（鉴权与 GET 同一套，规则在 web-session-core.renameCourse）。
// 规则与状态机在 web-session-core.js，存储与 R2 在 web-session.js（DO）。这里只管：路由 / 鉴权 / 体积 / 错误码形状。
// 与老路由的三处差别（契约 §2）：只收 `X-ClassLive-Client: web`；错误一律 JSON `{error}`；Origin 必须命中 WEB_ORIGIN。
const WEB_ONE = /^\/v1\/web\/session\/(s_[0-9a-f]{12})$/;
const WEB_LINES = /^\/v1\/web\/session\/(s_[0-9a-f]{12})\/lines$/;
const WEB_END = /^\/v1\/web\/session\/(s_[0-9a-f]{12})\/end$/;
const WEB_MARKS = /^\/v1\/web\/session\/(s_[0-9a-f]{12})\/marks$/;   // F2：课上标记全量覆盖
const WEB_SIG = /^\/v1\/web\/session\/(s_[0-9a-f]{12})\/sig$/;
const WEB_CMETA = /^\/v1\/web\/session\/(s_[0-9a-f]{12})\/course-meta$/;
const WEB_GONE_MS = 12 * 3600000;   // tombstone 可读窗口（契约 §3.4）

function webMatch(method, path) {
  if (path === "/v1/web/session") return method === "POST" ? { kind: "open" } : null;
  if (path === "/v1/web/sessions") return method === "GET" ? { kind: "list" } : null;
  // 课后 AI 中心 v0（2026-12-16）：问一节课，ai-ask.js。路径在 /v1/ai/* 下（PLAN-ai-hub §4：AI 调用统一挂这一层），
  // 鉴权复用 webRoute 这一套
  if (path === "/v1/ai/ask") return method === "POST" ? { kind: "ask" } : null;
  // 按内容认课（2026-12-08，P2）：签名存 / 全量读 / 课元数据 / 否定表；2026-12-09 加认课词池
  if (path === "/v1/web/sigs") return method === "GET" ? { kind: "sigs" } : null;
  if (path === "/v1/web/course-neg") return method === "PUT" ? { kind: "neg" } : null;
  if (path === "/v1/web/course-pool") return method === "GET" ? { kind: "course_pool" } : null;
  if (path === "/v1/web/data") return method === "DELETE" ? { kind: "delete" } : null;
  // 昵称（2026-12-14）：GET 读 / PUT 改，只动这枚码自己的
  if (path === "/v1/web/me") return method === "GET" ? { kind: "me" } : method === "PUT" ? { kind: "me_put" } : null;
  // 术语上云（W19，契约 CONTRACT-terms.md / 文档 §3.9）：路径匹配在 web-terms.matchTermsPath（"shared" 排前）。
  // 它不碰 WebSessions（个人术语走 WEB_TERMS），所以排在「这个 DO 有没有绑」那道检查之前。
  const t = matchTermsPath(method, path);
  if (t) return { kind: t };
  // 课件文字（2026-12-08）：PUT 存 / GET 列，鉴权同其它 /v1/web/*，只碰 R2 不碰会话账本。
  const mat = matchMaterialsPath(method, path);
  if (mat) return { kind: mat };
  // 测试数据（W20）：遥测事件 + 课堂录音分段，处理函数在 web-telemetry.js。
  // 浏览器读产物（W22，契约 §4）：note / summary，鉴权同其他 /v1/web/*。
  const a = matchArtifactPath(method, path);   // 已是 {kind, id}（terms 返回字符串才要包一层）
  if (a) return a;
  // 课前回顾 + 一些事儿（2026-12-08）：duties 决定 / 同课上一节回顾，鉴权同其它 /v1/web/*。
  const rc = matchRecapPath(method, path);
  if (rc) return rc;
  return matchDataPath(method, path) || matchSessionPath(method, path);
}

function matchSessionPath(method, path) {
  let m = path.match(WEB_LINES);
  if (m) {
    // PUT = 上课推送；GET = 网页读逐句（2026-12-09，下载字幕用；实现在 runner-routes 的 webLinesGetRoute）
    if (method === "PUT") return { kind: "lines", id: m[1] };
    if (method === "GET") return { kind: "lines_get", id: m[1] };
    return null;
  }
  m = path.match(WEB_END);
  if (m) return method === "POST" ? { kind: "end", id: m[1] } : null;
  m = path.match(WEB_MARKS);
  if (m) return method === "PUT" ? { kind: "marks", id: m[1] } : null;
  m = path.match(WEB_SIG);
  if (m) return method === "PUT" ? { kind: "sig", id: m[1] } : null;
  m = path.match(WEB_CMETA);
  if (m) return method === "PUT" ? { kind: "cmeta", id: m[1] } : null;
  m = path.match(WEB_ONE);
  if (m) {
    if (method === "GET") return { kind: "state", id: m[1] };
    if (method === "PATCH") return { kind: "rename", id: m[1] };
  }
  return null;
}

const DO_ERROR_STATUS = {
  not_found: 404, session_deleted: 410, session_ended: 409, seq_too_far: 409,
  too_large: 413, bad_body: 400, upstream: 502, neg_limit: 409,
};

async function webRoute(request, env, ctx, ev, path) {
  const hit = webMatch(request.method, path);
  if (!hit) return new Response("not found", { status: 404 });
  // 浏览器读产物（W22 §4）：只读 R2，不碰会话账本 —— 但鉴权 / 查码照全套过。
  // ① 通行码（**不接受**公开令牌 / runner 令牌）
  const auth = request.headers.get("authorization") || "";
  const code = auth.startsWith("Bearer cl-") ? auth.slice(7) : null;
  if (code === null || !CODE_RE.test(code) || !env.PASSES) return json(401, { error: "unauthorized" });
  // ② 必须是网页客户端；桌面发来的这几个路径一律 403（桌面没有这些接口，行为不变）
  if (!isWeb(request)) return json(403, { error: "forbidden", detail: "client" });
  // ③ 来源白名单（E6）：没配 = 一个都不放行。放行与否不影响服务，但契约要求 403。
  const want = String(env.WEB_ORIGIN || "").trim();
  if (!want || request.headers.get("origin") !== want) return json(403, { error: "forbidden", detail: "origin" });
  // ④ install_id 形状（同老路由的 32 hex；网页版存自己那一枚）
  const install = request.headers.get("x-classlive-install") || "";
  if (!INSTALL_OK.test(install)) return json(400, { error: "bad_body", detail: "install" });
  // 昵称（2026-12-14）：不过 checkPassInfo —— 读 / 改自己的昵称不该占设备名额、不该被当日额度挡住；
  // 码在不在 / 吊销 / 过期由 Passes 的 /ai/nick 自己判，只碰这枚码自己那条记录。
  if (hit.kind === "me" || hit.kind === "me_put") {
    ev.name = code.split("-")[1];
    ev.call_class = "web-me";
    return meRoute(request, env, code, hit.kind === "me_put");
  }
  // `hash` 就是这枚码在存储里的身份（不明文进键，同 web-session 的分片方式）
  const hash = await codeHashHex(code, 16);
  // 问答（2026-12-16）：不过 checkPassInfo —— 下课后问问题不该被「今天实时转写额度用完」挡住；
  // 码在不在 / 吊销 / 过期 / 每分钟限流 / 钱包由 Passes 的 /ai/ask-gate 一次判完（ai-ask.js）。
  if (hit.kind === "ask") {
    ev.name = code.split("-")[1];
    return askRoute(request, env, ctx, ev, { hash, code, install }, { passes, callModel: askModel, warmModel: askWarm });
  }
  const terms = TERMS_KINDS.includes(hit.kind);
  const data = DATA_KINDS.includes(hit.kind);
  const mats = MATERIALS_KINDS.includes(hit.kind);
  const recap = RECAP_KINDS.includes(hit.kind);
  const coursePool = hit.kind === "course_pool";
  const artifact = hit.kind === "note" || hit.kind === "summary";
  // 测试数据只写 R2（WEB_DATA），不碰会话账本：没绑 WEB_SESSIONS 也照收（它不影响上课，少收才是损失）。
  if (!terms && !data && !mats && !artifact && !recap && !coursePool && hit.kind !== "lines_get" && !env.WEB_SESSIONS) return json(503, { error: "upstream", detail: "web_sessions" });
  if ((data || artifact || mats || recap || hit.kind === "lines_get") && !env.WEB_DATA) return json(503, { error: "upstream", detail: "web_data" });
  ev.name = code.split("-")[1];
  ev.call_class = terms ? "web-terms" : data ? "web-data" : mats ? "web-materials"
    : recap ? "web-recap" : coursePool ? "web-course" : "web-session";

  // 码能不能用（吊销 / 过期 / 网页设备名额 / 当日额度）：复用老路的查码，只是 kind=rt + client=web。
  // ⚠️ 用哪个 kind 判额度**待 Owen 确认**：这里按「网页上课 = 实时转写那档」判（与 /v1/soniox/key 同一把闸）。
  const gate = await checkPassInfo(env, code, install, "rt", true);
  if (gate.deny) {
    const b = await gate.deny.clone().json().catch(() => ({}));
    return json(gate.deny.status, { error: b.error === "passes_unavailable" ? "upstream" : (b.error || "forbidden") });
  }

  // 浏览器读产物（W22）：鉴权与查码已过，这里只读 R2（未出 -> 404 not_ready）。
  if (artifact) return artifactRoute(env, hash, hit, new URL(request.url).searchParams);

  // 课前回顾 + 一些事儿（2026-12-08）：duties.json 合并写 / 同课最近一节 recap.json。
  if (recap) return webRecapRoute(request, env, hit, { hash });

  // 网页读逐句（2026-12-09）：鉴权 / 查码已过，只读 R2 + 问一下账本在不在（runner-routes 那条）。
  if (hit.kind === "lines_get") {
    return webLinesGetRoute(env, hash, hit.id, new URL(request.url).searchParams);
  }

  // 测试数据（W20）：判完码就直接落 R2（不碰会话账本、不需要 WEB_SESSIONS 绑定）。
  if (data) return dataRoute(request, env, hit, ev.name);

  // 术语上云（W19，契约 CONTRACT-terms.md / 文档 §3.9）：路径匹配在 web-terms.matchTermsPath（"shared" 排前），
  // 存储与规则都在那一族里（个人术语不碰 WebSessions）。
  if (terms) return termsRoute(request, env, ev, path, { hash });

  // 认课词池（2026-12-09，§3.11⑤）：不碰会话账本，只读池 DO + 本码的个人层 / sessterms。
  if (coursePool) return coursePoolRoute(env, hash);

  // 课件文字（2026-12-08）：鉴权 / 查码已过，存取全在 web-materials.js（不碰会话账本）。
  if (mats) return materialsRoute(request, env, path, { hash });

  const stub = env.WEB_SESSIONS.get(env.WEB_SESSIONS.idFromName(hash));
  // ⚠️ 传 `Request` 而不是 (url, init)：DO 的 fetch 签名两种都收，但测试里的假 DO 只接 Request
  //    （同 passes.js 的写法）。
  const call = (p, payload) => stub.fetch(new Request(`https://web-sessions${p}`, {
    method: payload === undefined ? "GET" : "POST",
    body: payload === undefined ? undefined : JSON.stringify(payload),
  }));
  const relay = async (r) => {
    const body = await r.json().catch(() => ({ error: "upstream" }));
    if (body.error) return json(DO_ERROR_STATUS[body.error] ?? 502, body);
    return json(r.status, body);
  };

  if (hit.kind === "open") {
    const body = await readWebBody(request);
    if (body.error) return json(413, { error: body.error });
    const course = normalizeCourse(body.json?.course);
    if (course === null) return json(400, { error: "bad_body", detail: "course" });   // 待 Owen 确认：契约是 ^[A-Z0-9]{2,16}$
    const idem = (request.headers.get("idempotency-key") || "").trim().slice(0, 64);
    // 网页把时区放在 X-ClassLive-TZ 头里、不在 body（Claude 11-20 runner 上线时发现笔记全按 UTC 记时间）
    const tz = String(body.json?.tz || request.headers.get("x-classlive-tz") || "").slice(0, 40);
    const r = await relay(await call("/open", {
      hash, course, started_at: body.json?.started_at, tz, install, idem,
    }));
    if (r.status !== 201 && r.status !== 200) return r;
    const { session_id } = await r.json();
    // hub 通知点①（契约 §2 表）：**新建**开课成功才通知（幂等重放的 200 不算），不阻塞。
    if (r.status === 201) {
      ctx?.waitUntil?.(hubSend(env, "/register", {
        hash, session_id, course, tz, started_at: body.json?.started_at,
      }));
    }
    // 幂等命中回 200（契约 §3.1），新建回 201
    return json(r.status, {
      session_id, server_time: new Date().toISOString(),
      limits: { max_session_s: MAX_SESSION_S, lines_batch: MAX_LINES_PER_BATCH, body_bytes: MAX_BODY_BYTES },
    });
  }

  if (hit.kind === "lines") {
    const body = await readWebBody(request);
    if (body.error) return json(413, { error: body.error });
    if (!Array.isArray(body.json?.lines)) return json(400, { error: "bad_body" });
    const dr = await call("/lines", { session_id: hit.id, lines: body.json.lines });
    const jb = await dr.json().catch(() => ({ error: "upstream" }));
    if (jb.error) return json(DO_ERROR_STATUS[jb.error] ?? 502, jb);
    // hub 通知点②（§2 表）：逐句写成功就 touch（实时总结 runner 靠 live 表知道这课还活着），不阻塞。
    ctx?.waitUntil?.(hubSend(env, "/touch", { hash, session_id: hit.id, high_water: jb.high_water }));
    return json(dr.status, jb);
  }

  if (hit.kind === "end") {
    const body = await readWebBody(request);
    if (body.error) return json(413, { error: body.error });
    // 钱包门槛（2026-12-17 P2a，Owen 定 D1②）：要笔记（level 不是 none）先看 AI 钱包还有没有余额（fen_left > 0，同 ask）。
    // 空了照样下课（改成 none：只收尾、标「只要字幕」），回 402 wallet_empty —— 老网页下课时带 std 也不会卡在没下课。
    // 已有任务（dedupe）照常回；查不到钱包（Passes 出错）放行：测试期笔记只记账，不为它挡下课。
    let level = body.json?.level;
    let wallet = null;
    if (level !== "none") {
      wallet = await passes(env, "/ai/check", { code }).then((r) => r.json()).catch((e) => { logPassesErr("ai_check_note", e); return null; });
      if (wallet?.ok && !(wallet.fen_left > 0)) level = "none";
      else wallet = null;
    }
    const dr = await call("/end", {
      session_id: hit.id, ended_at: body.json?.ended_at,
      lines_total: body.json?.lines_total, level, marks: body.json?.marks,
    });
    const jb = await dr.json().catch(() => ({ error: "upstream" }));
    if (jb.error) return json(DO_ERROR_STATUS[jb.error] ?? 502, jb);
    if (wallet && (jb.status === "skipped" || jb.status === "failed")) {
      return json(402, { error: "wallet_empty", limit: wallet.limit || "month" });
    }
    // hub 通知点③（§2 表）：**新建**了任务（202）才入队 + 删 live（dedupe 的 200 不动）。
    // await 最多 2 s；失败只记日志，照常回 202 —— cron 的 /sweep 只补 live，丢 enqueue 的补救不做（记账）。
    if (dr.status === 202) {
      try {
        await withTimeout(hubFetch(env, "/enqueue", {
          hash, session_id: hit.id, job_id: jb.job_id,
          ended_at: jb.fallback?.ended_at || body.json?.ended_at, lines_total: body.json?.lines_total, level: "std",
          fallback: jb.fallback,
        }), 2000);
      } catch (e) {
        console.log(JSON.stringify({ runner_hub: "enqueue_failed", session_id: hit.id, msg: String(e).slice(0, 120) }));
      }
    }
    // 不要笔记（level none）：照样「下课就不再算正在上的课」，删 live（不然 3 h 后 cron 当关页没下课处理）
    if (jb.status === "skipped") ctx?.waitUntil?.(hubSend(env, "/unregister", { hash, session_id: hit.id }));
    const { fallback: _fb, ...pub } = jb;
    return json(dr.status, pub);
  }

  // F2：课上标记（全量、幂等）。体积由 readWebBody 封顶；元素规则在 core.normalizeMarks（≤ 500 条）。
  if (hit.kind === "marks") {
    const body = await readWebBody(request);
    if (body.error) return json(413, { error: body.error });
    return relay(await call("/marks", { session_id: hit.id, marks: body.json?.marks }));
  }

  if (hit.kind === "state") {
    return relay(await call(`/state?session_id=${hit.id}`));
  }

  if (hit.kind === "rename") {
    const body = await readWebBody(request);
    if (body.error) return json(413, { error: body.error });
    // course 校验与开课同一套（normalizeCourse），这里只挑出一层 400 的 detail，不另写规则。
    const course = normalizeCourse(body.json?.course);
    if (course === null) return json(400, { error: "bad_body", detail: "course" });
    const rr = await call("/rename", { session_id: hit.id, course });
    // hub 通知点⑤（Claude 11-20）：课名「下课再起」，排队中的笔记要用新名字；不阻塞，丢了 claim 时还会从账本补
    if (rr.status === 200) ctx?.waitUntil?.(hubSend(env, "/rename", { hash, session_id: hit.id, course }));
    // 2026-12-09：这节交过的笔记术语并进新课名的 auto 层（没课名时存着的那批在这里补并）；
    // 后台跑、失败只记日志 —— 改名本身不许被加分项挡住。
    if (rr.status === 200) ctx?.waitUntil?.(mergeSessionTerms(env, hash, hit.id, course));
    return relay(rr);
  }

  // ---- 按内容认课（2026-12-08，P2）：签名 / 课元数据 / 否定表。鉴权 / 查码上面已过，这里只搬运。 ----
  if (hit.kind === "sig") {
    const body = await readWebBody(request);
    if (body.error) return json(413, { error: body.error });
    // 体积用真字节数判（Content-Length 可以谎报，同 readWebBody 的立场）：重序列化 sig 部分，
    // 上限 SIG_BODY_MAX = 16 KiB（P0 口径：80 条约 2 KB，这里是护栏）。
    const bytes = new TextEncoder().encode(JSON.stringify(body.json?.sig ?? null)).byteLength;
    if (bytes > SIG_BODY_MAX) return json(413, { error: "too_large" });
    return relay(await call("/sig", { session_id: hit.id, sig: body.json?.sig }));
  }

  if (hit.kind === "sigs") {
    return relay(await call("/sigs"));
  }

  if (hit.kind === "cmeta") {
    const body = await readWebBody(request);
    if (body.error) return json(413, { error: body.error });
    // session_id 以路径为准，body 里带了也只当没带（谁也不能改别节的元数据）
    return relay(await call("/cmeta", { ...body.json, session_id: hit.id }));
  }

  if (hit.kind === "neg") {
    const body = await readWebBody(request);
    if (body.error) return json(413, { error: body.error });
    return relay(await call("/neg", body.json));
  }

  if (hit.kind === "list") {
    const q = new URL(request.url).searchParams;
    const dr = await call(`/list?limit=${encodeURIComponent(q.get("limit") || "")}`
      + `&before=${encodeURIComponent(q.get("before") || "")}`);
    const jb = await dr.json().catch(() => ({ error: "upstream" }));
    if (jb.error) return json(DO_ERROR_STATUS[jb.error] ?? 502, jb);
    // 2026-12-09 开课台：每条加 title = 该节 summary 第一章标题（只前 50 节读 R2，
    // 读失败 / 没 summary 都 ""，不报错不阻塞列表）。没绑 WEB_DATA 也照样回列表，只是 title 全空。
    await attachSessionTitles(env, hash, jb);
    return json(dr.status, jb);
  }

  // DELETE /v1/web/data：立即删除。确认串必须照抄（契约 §3.7）。
  const raw = await readWebBody(request);
  if (raw.error) return json(413, { error: raw.error });
  if (raw.json?.confirm !== "delete-all-my-data") return json(400, { error: "bad_body", detail: "confirm" });
  const r = await relay(await call("/delete", { hash }));
  if (r.status !== 200) return r;
  // hub 通知点④（§2 表）：删掉该 hash 的 live 与未完成的 job（对齐「删了不再长回来」）；失败只记日志。
  try {
    await withTimeout(hubFetch(env, "/purge", { hash }), 2000);
  } catch (e) {
    console.log(JSON.stringify({ runner_hub: "purge_failed", hash, msg: String(e).slice(0, 120) }));
  }
  // 昵称存在 Passes 的码记录里，也算「这枚码名下的数据」：一并清掉（失败只记日志，不挡删除结果）
  try { await passes(env, "/ai/nick", { code, nick: "" }); } catch (e) { logPassesErr("nick_purge", e); }
  // 测试数据（遥测 / 录音）按码名存，不在 web/<hash>/ 下 —— 一并删（OCR D）；对象可能上百个，放后台
  ctx?.waitUntil?.(purgeTestData(env, ev.name));
  const { deleted } = await r.json();
  return json(200, { deleted, tombstone_until: new Date(Date.now() + WEB_GONE_MS).toISOString() });
}

// GET / PUT /v1/web/me（2026-12-14）：{nick}。归一规则在 passes-core.normalizeNick；PUT 的 body ≤ 1 KiB。
const NICK_BODY_MAX = 1024;
async function meRoute(request, env, code, put) {
  const payload = { code };
  if (put) {
    const body = await readWebBody(request, NICK_BODY_MAX);
    if (body.error) return json(413, { error: body.error });
    if (typeof body.json?.nick !== "string") return json(400, { error: "bad_body", detail: "nick" });
    payload.nick = body.json.nick;
  }
  let r;
  try { r = await (await passes(env, "/ai/nick", payload)).json(); }
  catch (e) { logPassesErr("nick", e); return json(503, { error: "upstream" }); }
  if (!r?.ok) {
    if (r?.reason === "bad_nick") return json(400, { error: "bad_body", detail: "nick" });
    // 认得的拒绝（码不存在 / 吊销 / 过期…）照 DENY；认不得的回包当上游异常，别让客户端说成「这个码不能用」
    return DENY[r?.reason] ? json(DENY[r.reason], { error: r.reason }) : json(503, { error: "upstream" });
  }
  return json(200, { nick: r.nick });
}

// 读 body 并核**实际字节数**（Content-Length 可以谎报，同 handler 里那条 R20 的立场）。
// 超限返回 {error:"too_large"}，调用方回 413；其余情况返回 {json}。
async function readWebBody(request, max = MAX_BODY_BYTES) {
  const len = Number(request.headers.get("content-length"));
  if (len > max) return { error: "too_large" };
  const text = await request.text().catch(() => "");
  if (new TextEncoder().encode(text).byteLength > max) return { error: "too_large" };
  if (!text) return { json: {} };
  try { return { json: JSON.parse(text) }; } catch { return { json: null }; }
}
