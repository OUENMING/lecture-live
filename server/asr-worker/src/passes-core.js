// 一人一码（通行码）状态机 —— 纯逻辑，不 import 任何 cloudflare:*，Node 测试能直接跑。
// 由 passes.js 里的 Durable Object 壳包一层；storage 只要有 async get / put / list({prefix})。
// 设计：docs/PLAN-passkey.md §2–§6（Owen 2026-10-11 拍板：默认不限额、设备 2 台、有效期 120 天）。
//
// 键（DO 的 KV 接口；SQLite 后端的 DO 同样支持，免费档可用）：
//   code:<码>              {name, created, expires, revoked, max_devices,
//                           daily_asr_s, daily_tokens, daily_rt_s, daily_web_rt_s, nick?}
//                          nick：用户自己起的昵称（2026-12-14），只做显示；认人一律按码（RFC 8266 §6.1）
//   dev:<码>               {<install_id>: {first, last}}                    （桌面）
//   devweb:<码>            {<install_id>: {first, last}}                    （网页；老码没有这键 -> 空）
//   chat-routes            {<调用类|*>: deepseek|cc|opencode}（对话上游路由表，2026-11-17；`cl_admin.py route` 写）
//   use:<YYYY-MM-DD>:<码>  {asr_s, asr_reqs, llm_reqs, tokens_in, tokens_out, cache_hit, jev_reqs, jev_q,
//                           models:{v3|turbo|qwen|other: 段数}, vers:{<客户端版本>: 次数},
//                           rt_s, rt_reqs, rt_web_s}
//                          ⚠️ rt_s / rt_reqs（实时转写：Soniox 音频秒 / 会话数）是 2026-10-17 加的，
//                             **老记录没有这两键**，读的一律过 num() 兜（见 check / #addRt）；老码也没有
//                             daily_rt_s，当「不限」（见 check 里那条 ?? null）。
//                          ⚠️ rt_web_s（网页领的临时 key 那部分，2026-11-17）同理：老记录没有这键，一律 num() 兜。
//                             分账靠 client_reference_id 的后缀（`<码名>-web`，见 soniox-core.webRef / splitRef）。
//                          ⚠️ models / vers 是 2026-10-14 加的。**老记录没有这两键**，读的时候按空对象兜。
//                          mins:{<UTC 当日第几分钟 0–1439>: [转写段, 转写秒, 翻译次, token 进+出, Jev 次]}
//                          ⚠️ mins 是 2026-10-14 晚加的（作者：「面板能不能精确到分钟」）。键是当天分钟号，
//                             **天然封顶 1440 个**（最坏约 45 KB，DO 单值上限 128 KiB）；`stats` 不回它（太大），
//                             要看走 `/admin/minutes`。老记录没有这键。
//   aim:<YYYY-MM>:<码>     {fen, by:{doc:{fen, pages, ocr_pages, refine_pages, tokens_in, tokens_out}, ask?:{…}}}
//                          AI 钱包（2026-12-13，总筹 R6，docs/PLAN-ai-hub-20261213.md）：**一个码一个月一个钱包**，
//                          by 下按产品分账（doc = BLDdoc 文档翻译；以后课后问答加 ask）—— by 的键不写死，
//                          新产品来了直接多一格。fen 是整数分（BLDdoc 只报整分，零头自己结转）。上限看
//                          code:<码>.monthly_ai_fen；**老码没有这字段 → env AI_DEFAULT_FEN（默认 1000 = ¥10）**，
//                          绝不当「不限」（钱是 Owen 付的）。月份按 UTC。
//   aid:<YYYY-MM-DD>:<码>  形状同 aim:（UTC 日）。**按天的闸**（Owen 2026-12-13：「根据当天的额度分配或实时更新」）：
//                          当天上限 = floor(AI_DAY_FACTOR × 今天开始时本月还剩的钱 ÷ 本月还剩几天（含今天）)，
//                          AI_DAY_FACTOR 默认 2（读书是一阵一阵的，允许某天用到平均的两倍）；今天多用了，
//                          后面每天的份额自动变少，少用了自动变多 —— 不设单码的 daily 字段，月额度是唯一的旋钮。
//                          ai/check 的 fen_left = min(月剩, 今天剩)，limit 说是哪个先卡住（month / day）。
// ⚠️ `/admin/delete` 把上面几种键一起删掉；它只认完整码 + `yes:true`（见 #remove）。
// ⚠️ 只记数字 + **客户端自报的版本号**（`vers`，形状受限、个数封顶，见 VER_RE / VER_MAX_KEYS）：
//    不记文本、音频、IP。日志里也只出现码的「名字段」。
//
// 2026-10-17 加「实时转写」（kind = "rt"：客户端拿 Worker 发的 Soniox 临时 key 自己连 WebSocket，
// 音频不经 Worker）。Worker 看不到音频流，所以 rt_s **不是**请求时记的，而是 Cron 每小时从 Soniox 的
// 用量日志回收（按 client_reference_id = 码名）补进 use:<日>:<码>，见 handler.js 的 scheduled 与下面的
// /admin/rt/* 两条路由。两条路由只给 Worker 自己（和 ADMIN_TOKEN 面板）用，不给客户端。
//
// ⚠️「哪些区合法」的唯一定义点在 `soniox-core.REGIONS`（这里 import REGION_NAMES，**别再抄一份 us/jp**）。

import { REGION_NAMES, splitRef, webRef } from "./soniox-core.js";
import { UPSTREAMS, normalizeUpstream, CLASS_RE } from "./routes.js";
import { codeHashHex } from "./web-session-core.js";

const DAY_MS = 86400000;
export const DEFAULT_DAYS = 120;
export const DEFAULT_DEVICES = 2;          // 桌面
// 网页设备不再单独设名额：与桌面**合计** max_devices 台（Owen 2026-11-20 定）。网页的「设备」= 一个浏览器的安装号，
// 清缓存 / 无痕 / 换浏览器都会算新设备 —— 被拦了由 Owen 在面板里清设备或调 `limit max_devices`。
// 设备描述（handler 的 deviceOf 拼的）：只收这几个短字段，别的丢 —— DO 存储形状归这里管。
function devInfo(dev) {
  if (!dev || typeof dev !== "object") return null;
  const str = (v, n) => String(v ?? "").replace(/[\u0000-\u001f]/g, "").slice(0, n);
  const o = { os: str(dev.os, 20), br: str(dev.br, 24), mobile: dev.mobile === true, ver: str(dev.ver, 16), country: str(dev.country, 2) };
  return o.os || o.br || o.ver || o.country ? o : null;
}
export const WEB_DEVICE_PREFIX = "devweb:";  // 键的唯一拼法（check() 写，devices 读）
// 网页领的实时转写每天默认多少秒（Owen 2026-11-17 定：5 h）。env `WEB_DAILY_RT_S` 可改全局默认，
// 配成 `none` = 不限；单个码的 `daily_web_rt_s` 覆盖它（null / 缺省 = 跟随全局）。
export const DEFAULT_WEB_RT_S = 18000;
export function webRtS(env) {
  const raw = env?.WEB_DAILY_RT_S;
  if (raw === undefined || raw === null || String(raw).trim() === "") return DEFAULT_WEB_RT_S;
  if (String(raw).trim().toLowerCase() === "none") return null;      // 不限
  const n = Number(raw);
  return Number.isFinite(n) && n >= 0 ? n : DEFAULT_WEB_RT_S;          // 写错就回默认，别把整条路打死
}
// AI 钱包每月默认多少分（Owen 2026-12-13：¥10）。env `AI_DEFAULT_FEN` 改全局；单码 `monthly_ai_fen` 覆盖。
// ⚠️ 没有「不限」这一档：配错 / 没配一律回默认，别把老码静默放成无底洞。
export const DEFAULT_AI_FEN = 1000;
export const TEL_PER_MIN = 6;   // BLDdoc 浏览器遥测：每码每分钟最多几批（前端 60 s 一批 + 藏页面时补一批，6 很宽）
export const UPLOAD_CREATE_PER_DAY = 20;   // BLDdoc 每码每天最多开几次分片上传（没传完的分片 R2 list 看不到，只能数次数）
export const ASK_PER_MIN = 6;   // 课后问答：每码每分钟最多几问（总筹 12-16 ④；超了 429 rate_limited）
export function aiDefaultFen(env) {
  const n = Number(String(env?.AI_DEFAULT_FEN ?? "").trim() || NaN);
  return Number.isFinite(n) && n >= 0 ? Math.floor(n) : DEFAULT_AI_FEN;
}
const AI_PRODUCT_RE = /^[a-z][a-z_]{1,15}$/;
// 每个产品那一格只收这几个计数（形状由这里管，调用方多给的字段丢掉）
// ask = 课后 AI 中心问答（2026-12-16）：一问一笔，cache_hit = 输入里命中前缀缓存的 token。
const AI_FIELDS = {
  doc: ["fen", "pages", "ocr_pages", "refine_pages", "tokens_in", "tokens_out"],
  ask: ["fen", "asks", "tokens_in", "tokens_out", "cache_hit"],
  // 问答对冲输掉、被取消的那一路（ai-ask.js hedgeBill）：拿不到真用量，按输入估
  ask_hedge: ["fen", "calls", "tokens_in"],
  // 问答首问预热（ai-ask.js ③'）：max_tokens 1 那一次的真用量
  ask_warm: ["fen", "calls", "tokens_in", "cache_hit"],
  // 课后笔记（2026-12-17 P2a）：runner 代用户跑的每次调用（handler 按 X-ClassLive-Bill-To 记），fen 按市场价折算
  note: ["fen", "calls", "tokens_in", "tokens_out", "cache_hit"],
};
// 只记账、不扣钱包的产品：by.<产品> 照记（fen 也记），但不进月 / 日总账 `fen`，所以不占 fen_left。
// note：Owen 12-17 D1②，测试期笔记只记账（cc 是订阅额度）；要开始扣就从这里删掉。
const AI_LEDGER_ONLY = new Set(["note"]);
const month = (now) => new Date(now).toISOString().slice(0, 7);
const day = (now) => new Date(now).toISOString().slice(0, 10);
export const DEFAULT_AI_DAY_FACTOR = 2;
export function aiDayFactor(env) {
  const n = Number(String(env?.AI_DAY_FACTOR ?? "").trim() || NaN);
  return Number.isFinite(n) && n >= 1 ? n : DEFAULT_AI_DAY_FACTOR;    // <1 会让月额度花不完，当配错
}
// 当天上限（分）。monthCap 月上限，usedBeforeToday 今天之前本月已用，now 现在（UTC）。纯函数，单测直接打。
export function aiDayCap(monthCap, usedBeforeToday, now, factor = DEFAULT_AI_DAY_FACTOR) {
  const d = new Date(now);
  const daysInMonth = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 0)).getUTCDate();
  const daysLeft = daysInMonth - d.getUTCDate() + 1;
  return Math.floor(factor * Math.max(0, monthCap - usedBeforeToday) / daysLeft);
}
export const CODE_RE = /^cl-[a-z0-9]{1,16}-[0-9a-f]{16}$/;
const NAME_RE = /^[a-z0-9]{1,16}$/;

// 昵称归一（照 RFC 8266 Nickname 档的映射规则，外加删不可见字符）：
// NFKC（全角 → 半角）→ 换行制表当空格 → 删控制 / 格式字符（零宽、双向覆盖这类能把面板排版搞乱或冒充别人的）→
// 各种空白（含行 / 段分隔符 U+2028 / U+2029）换成普通空格 → 去首尾、连续空格并一个 → 按码点截到 NICK_MAX
// （截断正好落在组合 emoji 的 U+200D 上时，把挂在尾巴上的 ZWJ 去掉）。中文、emoji 照留。可能得到空串。
export const NICK_MAX = 20;
export function normalizeNick(s) {
  const t = String(s ?? "").normalize("NFKC")
    .replace(/[\t\n\r\v\f]/g, " ")                 // 换行 / 制表当空格，别把两个词粘成一个
    .replace(/(?!\u200d)[\p{Cc}\p{Cf}]/gu, "")       // 留 U+200D：组合 emoji（👨‍👩‍👧）靠它连着
    .replace(/[\p{Zs}\p{Zl}\p{Zp}]/gu, " ")
    .replace(/ +/g, " ")
    .trim();
  return Array.from(t).slice(0, NICK_MAX).join("").replace(/\u200d+$/u, "").trim();
}
const INSTALL_RE = /^[0-9a-f]{32}$/;

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });

const num = (v) => (Number.isFinite(v) && v >= 0 ? v : 0);
const limitOrNull = (v) => (v === null || v === undefined ? null : Number.isFinite(v) && v >= 0 ? v : undefined);
// 网页实时转写的日额度多一个状态（2026-11-17）：
//   null / 缺省 = **跟随全局**（env `WEB_DAILY_RT_S`）；数字 = 这个码自己的上限；`"none"` = **不限**。
// ⚠️ 不把 `"none"` 塞给 limitOrNull：那三个额度只有「数字 / null=不限」两态，混在一起会把
//    「跟随全局」和「不限」这两件事消成同一个值（全局默认一改，所有码就偷偷变成不限了）。
const webRtLimit = (v) => {
  if (v === null || v === undefined) return null;
  if (typeof v === "string" && ["none", "unlimited", "不限"].includes(v.trim().toLowerCase())) return "none";
  return Number.isFinite(v) && v >= 0 ? v : undefined;
};

// 模型名 -> 统计用的桶。名字由 Worker 自己挑（不是客户端给的），兜底 other 让新模型上线不炸。
const modelBucket = (m) => {
  const s = String(m);
  if (s.includes("turbo")) return "turbo";
  if (s.startsWith("whisper")) return "v3";
  if (s.startsWith("qwen")) return "qwen";
  return "other";
};
// 版本头是**客户端可控**的 —— 形状不合就不记（存储不变量归这个模块管）。
const VER_RE = /^[0-9][0-9A-Za-z.-]{0,15}$/;
// ⚠️ `Date.parse` 对 "2026-1"（非补零）也给 NaN，而 `new Date(NaN).toISOString()` **抛 RangeError**
//    -> DO 里逃出去就是 500。凡是从外面传进来的日期，一律先过 isDay()。
const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const isDay = (v) => typeof v === "string" && DAY_RE.test(v) && !Number.isNaN(Date.parse(`${v}T00:00:00Z`));
const addDays = (d, n) =>
  new Date(Date.parse(`${d}T00:00:00Z`) + n * DAY_MS).toISOString().slice(0, 10);

// vers 的键**由客户端决定**（handler.js 只砍到 16 字符）。只限长度不限个数 = 一个持码的人
// 每请求加一个新键，把 use:<日>:<码> 这一格撑大；那个 put 一旦失败，reportUsage 的
// catch 会把它吞掉 -> 当天的 asr_s / tokens 全部静默停更。所以这里限最多 VER_MAX_KEYS 个键。
const VER_MAX_KEYS = 8;

// ---- 对话上游路由表（`cl_admin.py route …` 写，handler.chatRoutes 读）----
// 只存「用户显式改过的那些类」，没写的类回落到 env / 默认（见 routes.js）。
// 键名与值的校验权都在这里（存储不变量归这个模块管，同 VER_RE 的理由）；`{}` = 清空回默认。
const ROUTES_KEY = "chat-routes";
const ROUTE_CLASS_RE = CLASS_RE;   // ⚠️ 唯一定义点在 routes.js（OCR 11-17：两份正则会静默分叉）

// ---- 实时转写（rt）的用量回收：窗口与去重 ----
// Worker 看不到音频流，用量只能从 Soniox 的日志事后回收（日志是**请求完成**才有，见官方 usage-logs 指南）。
const RT_OVERLAP_MS = 3 * 3600 * 1000;   // 每轮窗口回退 3 h 重拉：日志有延迟 + 上一轮可能漏，重叠段靠 uuid 去重
const RT_FIRST_MS = 24 * 3600 * 1000;    // 从没拉过（刚部署 / 换了 DO 名）只看最近 24 h，别去够官方 91 天的上限
const RT_KEEP_MS = 6 * 3600 * 1000;      // seen 保留窗口 = 2 × OVERLAP：比这更老的记录再也不会被重拉
const RT_MAX_SEEN = 1000;                // seen 条数上限（1000 条约 55 KB，DO 单值上限 128 KiB）

// 一天一格的用量记录的初始形状。⚠️ 只用来当**底板**，上面的 get 结果会整个盖上去 —— 老记录没有
// 后加的键（rt_s / rt_reqs / models / vers）时，读的一律 num() 兜，别写 `u.x += ...`（undefined 上加法变 NaN，
// JSON 里 NaN 会写成 null，那一格用量就废了）。
const USE0 = () => ({
  asr_s: 0, asr_reqs: 0, llm_reqs: 0, tokens_in: 0, tokens_out: 0, cache_hit: 0,
  jev_reqs: 0, jev_q: 0, rt_s: 0, rt_reqs: 0, rt_web_s: 0, models: {}, vers: {},
});

function randomHex(bytes) {
  const b = new Uint8Array(bytes);
  crypto.getRandomValues(b);
  return [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
}

export class PassCore {
  constructor(storage, now = () => Date.now(), env = undefined) {
    this.storage = storage;
    this.now = now;
    // DO 实例的 env（passes.js 传进来的）：现在只用到 `WEB_DAILY_RT_S`（网页实时转写的全局日默认）。
    // 不传 = 用内置默认（5 h）—— Node 测试与 ?env` 缺失的路径都走这条。
    this.env = env;
  }

  async handle(request) {
    const path = new URL(request.url).pathname;
    let body;
    try { body = await request.json(); } catch { return json({ error: "bad body" }, 400); }
    // 读-改-写之间没有别的 await 以外的让出：DO 的 input gate 保证同一实例串行（同 quota-core）。
    switch (path) {
      case "/check": return json(await this.check(body));
      case "/usage": await this.usage(body); return json({ ok: true });
      // AI 钱包（BLDdoc 先用，见文件头 aim:）。鉴权在 handler（DOC_SERVICE_TOKEN），这里只管账。
      case "/ai/check": return json(await this.aiCheck(body));
      case "/ai/usage": return json(await this.aiUsage(body));
      case "/ai/tel-gate": return json(await this.aiTelGate(body));
      case "/ai/who": return json(await this.aiWho(body));
      case "/ai/nick": return json(await this.aiNick(body));
      case "/ai/upload-gate": return json(await this.aiUploadGate(body));
      case "/ai/ask-gate": return json(await this.aiAskGate(body));
      case "/admin/add": return json(await this.add(body));
      case "/admin/list": return json(await this.list());
      case "/admin/revoke": return json(await this.#edit(body, (c) => { c.revoked = true; }));
      case "/admin/unrevoke": return json(await this.#edit(body, (c) => { c.revoked = false; }));
      case "/admin/renew": return json(await this.#edit(body, (c, now) => {
        c.expires = Math.max(c.expires, now) + num(body.days || DEFAULT_DAYS) * DAY_MS;
      }));
      case "/admin/limit": return json(await this.#limit(body));
      case "/admin/delete": return json(await this.#remove(body));
      case "/admin/stats": return json(await this.stats(body));
      case "/admin/minutes": return json(await this.minutes(body));
      case "/admin/devices": return json(await this.devices(body));
      // 实时转写的用量回收：游标读 / 一批日志落账（handler.js 的 scheduled 调，面板也能只读地看进度）
      case "/admin/rt/cursor": return json(await this.#rtCursor(body));
      case "/admin/rt/import": return json(await this.#rtImport(body));
      // 对话上游路由表（2026-11-17）：一个 key-value 小格子，跟用量不相干
      case "/admin/routes/get": return json(await this.routesGet());
      case "/admin/routes/set": return json(await this.routesSet(body));
      default: return json({ error: "not found" }, 404);
    }
  }

  // 能不能用：码在、没吊销、没过期、设备没超、当日额度没超（null = 不限）。新设备在名额内就登记。
  // 返回 {ok:true, name, web_rt_left_s?} 或 {ok:false, reason: unknown|revoked|expired|devices|quota}。
  // `client: "web"`（只有这个值算）-> 登记进 `devweb:<码>` 键；名额与桌面合计 `max_devices`。
  // `web_rt_left_s` 只在 kind="rt" 时回（网页那把临时 key 的会话上限要压到它，handler.sonioxKey 读）。
  async check({ code, install, kind, client, dev }) {
    if (!CODE_RE.test(code || "")) return { ok: false, reason: "unknown" };
    const c = await this.storage.get(`code:${code}`);
    if (!c) return { ok: false, reason: "unknown" };
    const now = this.now();
    if (c.revoked) return { ok: false, reason: "revoked", name: c.name };
    if (now >= c.expires) return { ok: false, reason: "expired", name: c.name };
    // ⚠️⚠️ **额度先判、设备后记**（2026-10-12 全仓审查，核实过）：顺序反过来的话，
    //    被额度拒掉的请求**照样**会登记一台新设备、并刷新它的 `last` ——
    //      · 管理端的 `last_seen` 被拒请求污染（看起来"刚用过"，其实一次都没成）；
    //      · 设备名额被一次注定失败的请求消耗掉（用户在额度恢复后白白少一台额度）。
    //    判完再记才自洽：只有**真的放行**的请求才配登记设备。
    const u = (await this.storage.get(`use:${day(now)}:${code}`)) || {};
    if (kind === "asr" && c.daily_asr_s !== null && num(u.asr_s) >= c.daily_asr_s) {
      return { ok: false, reason: "quota", name: c.name };
    }
    if (kind === "llm" && c.daily_tokens !== null
        && num(u.tokens_in) + num(u.tokens_out) >= c.daily_tokens) {
      return { ok: false, reason: "quota", name: c.name };
    }
    // 实时转写：额度按**已回收的**秒数判。⚠️ 是软闸 —— 用量由 Cron 每小时补记（还叠加 Soniox 日志自身的延迟），
    // 所以「刚开的课」在记上账之前是拦不住的；这里挡的是「今天已经明显超了还接着开」。
    // 老码没有 daily_rt_s -> 当「不限」（?? null）；老记录没有 rt_s -> num() 当 0。
    // ⚠️ 桌面与网页**先叠加判**，再把网页那一档单独判一遭（2026-11-17）：网页是后加的闸，
    //    不叠加的话网页会成桌面额度的一个后门（两边各自 4 h / 5 h，一天就能上 9 h）。
    //    「叠加」与「逐字不变」不矛盾：桌面只要 rt_s 没超就照旧放行，多出来的网页秒数拦不住桌面。
    const rtCap = c.daily_rt_s ?? null;
    if (kind === "rt" && rtCap !== null && num(u.rt_s) >= num(rtCap)) {
      return { ok: false, reason: "quota", name: c.name };
    }
    // 网页日额度（默认 5 h）：`daily_web_rt_s` 缺省 / null = 跟随全局 `WEB_DAILY_RT_S`（配成 none = 不限）。
    let webLeft;
    if (kind === "rt" && client === "web") {
      const cap = webRtLimit(c.daily_web_rt_s) === null ? webRtS(this.env)
        : c.daily_web_rt_s === "none" ? null
        : c.daily_web_rt_s;
      const used = num(u.rt_web_s);
      if (cap !== null && used >= cap) return { ok: false, reason: "quota", name: c.name };
      webLeft = cap === null ? null : Math.max(0, cap - used);
    }
    if (INSTALL_RE.test(install || "")) {
      const web = client === "web";
      const devKey = web ? `${WEB_DEVICE_PREFIX}${code}` : `dev:${code}`;
      // 名额：**桌面 + 网页合计** `max_devices` 台（Owen 2026-11-20：「一个码最多两个设备，合计」）。
      // 两张表分开存（面板分开显示），判名额时加起来；已登记的设备永远照用，只拦新的。
      const other = web ? `dev:${code}` : `${WEB_DEVICE_PREFIX}${code}`;
      const cap = c.max_devices;
      const devs = (await this.storage.get(devKey)) || {};
      if (!devs[install]) {
        const n = Object.keys(devs).length + Object.keys((await this.storage.get(other)) || {}).length;
        if (cap !== null && cap !== undefined && n >= cap) {
          return { ok: false, reason: "devices", name: c.name };
        }
        devs[install] = { first: now, last: now };
      } else {
        devs[install].last = now;
      }
      const info = devInfo(dev);
      if (info) devs[install].info = info;          // 这台是什么（最近一次看到的样子）
      await this.storage.put(devKey, devs);
    }
    return webLeft === undefined ? { ok: true, name: c.name } : { ok: true, name: c.name, web_rt_left_s: webLeft };
  }

  async usage({ code, asr_s, tokens_in, tokens_out, cache_hit, jev_q, model, ver }) {
    if (!CODE_RE.test(code || "")) return;
    const k = `use:${day(this.now())}:${code}`;
    const u = { ...USE0(), ...(await this.storage.get(k)) };
    if (asr_s !== undefined) {
      u.asr_s += num(asr_s); u.asr_reqs += 1;
      if (model) { const b = modelBucket(model); u.models[b] = num(u.models[b]) + 1; }
    }
    if (jev_q !== undefined) { u.jev_reqs += 1; u.jev_q += num(jev_q); }
    if (tokens_in !== undefined || tokens_out !== undefined) {
      u.llm_reqs += 1;
      u.tokens_in += num(tokens_in); u.tokens_out += num(tokens_out); u.cache_hit += num(cache_hit);
    }
    // 逐分钟（UTC 当日第几分钟）。只记这次请求真带来的数：没有转写也没有翻译 / Jev 的空记账不占格。
    const isAsr = asr_s !== undefined, isLlm = tokens_in !== undefined || tokens_out !== undefined;
    if (isAsr || isLlm || jev_q !== undefined) {
      const m = String(Math.floor((this.now() % DAY_MS) / 60000));
      u.mins = u.mins && typeof u.mins === "object" ? u.mins : {};
      const c = Array.isArray(u.mins[m]) ? u.mins[m] : [0, 0, 0, 0, 0];
      if (isAsr) { c[0] += 1; c[1] = Math.round((c[1] + num(asr_s)) * 10) / 10; }
      if (isLlm) { c[2] += 1; c[3] += num(tokens_in) + num(tokens_out); }
      if (jev_q !== undefined) c[4] = num(c[4]) + 1;
      u.mins[m] = c;
    }
    if (VER_RE.test(ver || "")) {
      if (ver in u.vers) u.vers[ver] = num(u.vers[ver]) + 1;
      else if (Object.keys(u.vers).length < VER_MAX_KEYS) u.vers[ver] = 1;
      else u.vers["+"] = num(u.vers["+"]) + 1;          // 满了就并进「+」（VER_RE 不收 "+"，撞不了）
    }
    await this.storage.put(k, u);
  }

  // 钱包剩多少：{ok, name, fen_left, limit, month_fen, used_fen, day_fen, day_used_fen, by}
  // 或 {ok:false, reason: unknown|revoked|expired}。fen_left = min(月剩, 今天剩)；limit = 先卡住的那个（month / day）。
  // 钱用完了仍回 ok:true + fen_left:0（码本身是好的；「这月没钱了」由调用方告诉用户哪天恢复）。不登记设备。
  async aiCheck({ code }) {
    if (!CODE_RE.test(code || "")) return { ok: false, reason: "unknown" };
    const c = await this.storage.get(`code:${code}`);
    if (!c) return { ok: false, reason: "unknown" };
    const now = this.now();
    if (c.revoked) return { ok: false, reason: "revoked", name: c.name };
    if (now >= c.expires) return { ok: false, reason: "expired", name: c.name };
    const a = (await this.storage.get(`aim:${month(now)}:${code}`)) || {};
    const t = (await this.storage.get(`aid:${day(now)}:${code}`)) || {};
    return { ok: true, name: c.name, ...this.#aiLeft(c, num(a.fen), num(t.fen), now), by: a.by || {} };
  }

  #aiLeft(c, used, today, now) {
    const cap = this.#aiCap(c);
    const dayCap = aiDayCap(cap, used - today, now, aiDayFactor(this.env));
    const m = Math.max(0, cap - used), d = Math.max(0, dayCap - today);
    return { fen_left: Math.min(m, d), limit: m <= d ? "month" : "day", month_fen: cap, used_fen: used, day_fen: dayCap, day_used_fen: today };
  }

  // BLDdoc 浏览器发阅读遥测前过的闸（/v1/doc/client-telemetry）：只看码在不在、吊没吊销、过没过期；
  // **不登记设备、不看转写 / AI 额度**（遥测不该受上课那几道闸限制，总筹 12-14）。
  // 限流：每码每分钟 ≤ TEL_PER_MIN 批。计数只放内存（这个 DO 只有一个实例；被驱逐就清零，最多多放几批，可接受），
  // 不写 storage：一批遥测本来就要过这一次 DO，不再多花一次写。
  async aiTelGate({ code }) {
    const w = await this.aiWho({ code });
    if (!w.ok) return w;
    const now = this.now();
    const minute = Math.floor(now / 60000);
    if (this.telMinute !== minute) { this.telMinute = minute; this.telCount = new Map(); }
    const n = (this.telCount.get(code) || 0) + 1;
    this.telCount.set(code, n);
    if (n > TEL_PER_MIN) return { ok: false, reason: "rate" };
    return w;
  }

  // 课后问答前过的闸（2026-12-16）：码能用 + 每码每分钟 ≤ ASK_PER_MIN 问 + 钱包剩多少（同 aiCheck 的口径）。
  // 一次 DO 往返把三件事办完；计数只放内存，同 aiTelGate（被驱逐就清零、最多多放几问，可接受）。
  // 被限流的那一问也算进计数（狂点不会因为被拒就不算）。钱用完照样 ok:true + fen_left:0，由调用方回 402。
  async aiAskGate({ code }) {
    const c = await this.aiCheck({ code });
    if (!c.ok) return c;
    const minute = Math.floor(this.now() / 60000);
    if (this.askMinute !== minute) { this.askMinute = minute; this.askCount = new Map(); }
    const n = (this.askCount.get(code) || 0) + 1;
    this.askCount.set(code, n);
    if (n > ASK_PER_MIN) return { ok: false, reason: "rate" };
    return c;
  }

  // BLDdoc 开一次分片上传前过的闸：码能用 + 每码每天 ≤ UPLOAD_CREATE_PER_DAY 次（UTC 日）。
  // 计数只放内存，同 aiTelGate（DO 被驱逐就清零、最多多放几次，可接受；不为它花一次存储写）。
  async aiUploadGate({ code }) {
    const w = await this.aiWho({ code });
    if (!w.ok) return w;
    const today = Math.floor(this.now() / 86400000);
    if (this.upDay !== today) { this.upDay = today; this.upCount = new Map(); }
    const n = (this.upCount.get(code) || 0) + 1;
    this.upCount.set(code, n);
    if (n > UPLOAD_CREATE_PER_DAY) return { ok: false, reason: "rate" };
    return w;
  }

  // 这个码现在能不能用：在、没吊销、没过期 → {ok, name}。只读，不登记设备、不看额度、不写存储。
  // 给 BLDdoc 大文件上传认码用（doc-upload.js，Worker 那边再缓存 60 s）。
  async aiWho({ code }) {
    if (!CODE_RE.test(code || "")) return { ok: false, reason: "unknown" };
    const c = await this.storage.get(`code:${code}`);
    if (!c) return { ok: false, reason: "unknown" };
    if (c.revoked) return { ok: false, reason: "revoked" };
    if (this.now() >= c.expires) return { ok: false, reason: "expired" };
    return { ok: true, name: c.name };
  }

  // 昵称（2026-12-14）：只读 / 改这枚码自己的那条。nick 不传 = 读；字符串 = 归一后写（空 = 清掉）。
  // 不登记设备、不看额度：读自己的昵称不该占设备名额，也不该被当日额度挡住。
  async aiNick({ code, nick }) {
    if (!CODE_RE.test(code || "")) return { ok: false, reason: "unknown" };
    const k = `code:${code}`;
    const c = await this.storage.get(k);
    if (!c) return { ok: false, reason: "unknown" };
    if (c.revoked) return { ok: false, reason: "revoked" };
    if (this.now() >= c.expires) return { ok: false, reason: "expired" };
    if (nick === undefined) return { ok: true, nick: c.nick ?? null };
    if (typeof nick !== "string") return { ok: false, reason: "bad_nick" };
    const n = normalizeNick(nick);
    if (n) c.nick = n; else delete c.nick;
    await this.storage.put(k, c);
    return { ok: true, nick: n || null };
  }

  #aiCap(c) {
    const v = c.monthly_ai_fen;
    return Number.isFinite(v) && v >= 0 ? v : aiDefaultFen(this.env);
  }

  // 记一笔：只加不减（负数 / 非数当 0），计数取整。product 缺省 doc。码不能用照样拒（别给吊销的码记账也别报错吞掉）。
  // 不给 code、给 hash（码的 sha256 前 16 hex，runner 的 X-ClassLive-Bill-To）也行：在码表里反查（P2a 笔记记账）。
  async aiUsage(body) {
    const product = body?.product ?? "doc";
    if (!AI_PRODUCT_RE.test(product) || !AI_FIELDS[product]) return { ok: false, reason: "product" };
    const code = body?.code !== undefined ? body.code : await this.#codeOfHash(body?.hash);
    if (!CODE_RE.test(code || "")) return { ok: false, reason: "unknown" };
    const c = await this.storage.get(`code:${code}`);
    if (!c) return { ok: false, reason: "unknown" };
    const now = this.now();
    const add = (rec) => {                                // 月账和日账同一个形状、同一笔加法
      const by = rec.by && typeof rec.by === "object" ? rec.by : {};
      const cell = by[product] && typeof by[product] === "object" ? by[product] : {};
      for (const f of AI_FIELDS[product]) cell[f] = num(cell[f]) + Math.floor(num(Number(body[f])));
      by[product] = cell;
      rec.by = by;
          if (!AI_LEDGER_ONLY.has(product)) rec.fen = num(rec.fen) + Math.floor(num(Number(body.fen)));
      return rec;
    };
    const km = `aim:${month(now)}:${code}`, kd = `aid:${day(now)}:${code}`;
    const a = add((await this.storage.get(km)) || {});
    const t = add((await this.storage.get(kd)) || {});
    await this.storage.put({ [km]: a, [kd]: t });
    return { ok: true, ...this.#aiLeft(c, num(a.fen), num(t.fen), now) };
  }

  // hash -> 码：先查内存表；没有就扫一遍码表重建（码表几十条，一次 list + 几十次 sha256）。
  // 内存表只放这个 DO 实例里（被驱逐就清空、下次再扫），不写 storage：明文码不进任何新键。
  async #codeOfHash(hash) {
    if (!/^[0-9a-f]{16}$/.test(hash || "")) return null;
    if (!this.hashCode?.has(hash)) {
      this.hashCode = new Map();
      for (const k of (await this.storage.list({ prefix: "code:" })).keys()) {
        const c = k.slice(5);
        this.hashCode.set(await codeHashHex(c, 16), c);
      }
    }
    return this.hashCode.get(hash) ?? null;
  }

  async add({ name, days, max_devices }) {
    const n = String(name || "").toLowerCase();
    if (!NAME_RE.test(n)) return { error: "name: 1–16 位小写字母或数字" };
    const now = this.now();
    const code = `cl-${n}-${randomHex(8)}`;
    const rec = {
      name: n, created: now, expires: now + num(days || DEFAULT_DAYS) * DAY_MS, revoked: false,
      max_devices: Number.isInteger(max_devices) && max_devices > 0 ? max_devices : DEFAULT_DEVICES,
      daily_asr_s: null, daily_tokens: null, daily_rt_s: null, daily_web_rt_s: null,
    };
    await this.storage.put(`code:${code}`, rec);
    return { code, ...rec };
  }

  async list() {
    const out = [];
    const today = day(this.now());
    for (const [k, c] of await this.storage.list({ prefix: "code:" })) {
      const code = k.slice(5);
      const devs = (await this.storage.get(`dev:${code}`)) || {};
      // 今日网页实时转写已用秒（面板 / cl_admin list 要看得见那个 “软闸” 离上限还有多远）。
      // 老记录没这键 -> num() 当 0。
      const u = (await this.storage.get(`use:${today}:${code}`)) || {};
      // 网页设备另算（2026-11-20：只在网页上课的码，面板曾显示「0 台 · 从没用过」）。
      // `devices` / `last_seen` 仍只数桌面 —— cl_admin list 与老面板按这个口径读，别改它的含义。
      const webDevs = (await this.storage.get(`${WEB_DEVICE_PREFIX}${code}`)) || {};
      const aim = (await this.storage.get(`aim:${month(this.now())}:${code}`)) || {};
      out.push({ code, ...c, devices: Object.keys(devs).length,
                 last_seen: Math.max(0, ...Object.values(devs).map((d) => d.last)),
                 web_devices: Object.keys(webDevs).length,
                 web_last_seen: Math.max(0, ...Object.values(webDevs).map((d) => d.last)),
                 rt_web_s: num(u.rt_web_s), rt_s: num(u.rt_s),
                 // AI 钱包（本月）：上限是生效值（老码 = 全局默认），ai_fen_own 才是这个码自己写的（null = 跟随默认）
                 monthly_ai_fen: this.#aiCap(c), ai_fen_own: Number.isFinite(c.monthly_ai_fen) ? c.monthly_ai_fen : null,
                 ai_used_fen: num(aim.fen), ai_by: aim.by || {} });
    }
    return { codes: out };
  }

  // 用量查询。请求侧收三种写法（`{day}` 单日 / `{days:N}` 最近 N 天 / `{from,to}` 闭区间），  // 但**返回形状只有一个**：{days: [{day, rows}], from, to} —— 单日就是长度 1 的数组。
  // ⚠️ 2026-10-14 起统一（原来单日回 `{day, rows}`）；两个调用方（cl_admin.py / test-passes.mjs）同步改过。
  async stats({ day: d, days, from, to }) {
    const today = day(this.now());
    const bad = [d, from, to].find((v) => v !== undefined && v !== null && !isDay(v));
    if (bad !== undefined) return { error: "bad_day", got: String(bad), expect: "YYYY-MM-DD" };
    let to0 = to || today;
    let from0;
    if (d) { from0 = d; to0 = d; }                      // 显式单日优先
    else if (from) from0 = from;
    else {
      const n = Math.min(Math.max(Number.isInteger(days) ? days : 7, 1), 366);
      from0 = addDays(to0, 1 - n);
    }
    if (from0 > to0) return { error: "bad_range", from: from0, to: to0 };
    // `days` 上面夹过，但 `from` / `to` 是调用方随便给的 —— 这里才是真正的封顶（否则要 1990 年
    // 就是一万多条）。2026-10-14 全仓审查抓到：原来那句封顶根本没写进去。
    const floor = addDays(to0, -365);
    if (from0 < floor) from0 = floor;
    const byDay = new Map();
    for (const [k, u] of await this.storage.list({ prefix: "use:" })) {
      const rest = k.slice(4);                          // <YYYY-MM-DD>:<码>
      const dd = rest.slice(0, 10);
      if (dd < from0 || dd > to0) continue;
      const code = rest.slice(11);
      const c = await this.storage.get(`code:${code}`);
      if (!byDay.has(dd)) byDay.set(dd, []);
      const { mins, ...rest2 } = u;                     // 逐分钟太大，不随 stats 回（走 /admin/minutes）
      // rt_web_s 也要显式给个 0：老记录没这键，...rest2 里就什么都没有，面板 / cl_admin stats 会拿到 undefined。
      byDay.get(dd).push({ name: c?.name ?? "?", code, ...rest2,
                           rt_web_s: num(u.rt_web_s),
                           active_min: mins ? Object.keys(mins).length : null });
    }
    // **区间里每一天都出现**（没记录的给空数组）—— 面板画趋势时不用自己补零。
    const out = [];
    for (let cur = from0; cur <= to0; cur = addDays(cur, 1)) out.push({ day: cur, rows: byDay.get(cur) || [] });
    return { days: out, from: from0, to: to0 };
  }

  // 某码某天的逐分钟。只认完整码 + 合法日期；没有记录回空对象（不是错）。
  async minutes({ code, day: d }) {
    if (!CODE_RE.test(code || "")) return { error: "minutes 只认完整码" };
    const dd = d === undefined ? day(this.now()) : d;
    if (!isDay(dd)) return { error: "bad_day", got: String(dd), expect: "YYYY-MM-DD" };
    const u = (await this.storage.get(`use:${dd}:${code}`)) || {};
    return { code, day: dd, mins: u.mins || {} };
  }

  // 某码的设备：**只回 install_id 前 6 位**（够区分两台，不把完整 id 交出去）+ 首次 / 最近（毫秒）。
  // 桌面与网页分开回两张表（键不同，见 WEB_DEVICE_PREFIX）。
  async devices({ code }) {
    if (!CODE_RE.test(code || "")) return { error: "devices 只认完整码" };
    const pick = async (key) => Object.entries((await this.storage.get(key)) || {})
      .map(([id, d]) => ({ id: id.slice(0, 6), first: d.first, last: d.last, ...(d.info ? { info: d.info } : {}) }))
      .sort((a, b) => b.last - a.last);
    return { code, devices: await pick(`dev:${code}`), web_devices: await pick(`${WEB_DEVICE_PREFIX}${code}`) };
  }

  // 按码或名字找到唯一一条再改；名字对应多条（同名重发过）时要求给码。
  async #find({ code, name }) {
    if (code) {
      const c = await this.storage.get(`code:${code}`);
      return c ? { code, c } : { error: "unknown code" };
    }
    const hits = [];
    for (const [k, c] of await this.storage.list({ prefix: "code:" })) {
      if (c.name === String(name || "").toLowerCase()) hits.push({ code: k.slice(5), c });
    }
    if (hits.length === 1) return hits[0];
    return { error: hits.length ? "同名有多条，请给 code" : "unknown name" };
  }

  async #edit(body, fn) {
    const f = await this.#find(body);
    if (f.error) return f;
    fn(f.c, this.now());
    await this.storage.put(`code:${f.code}`, f.c);
    return { code: f.code, ...f.c };
  }

  // 删码。⚠️ 三条闸，因为**这一步不可逆**（DO 没有回收站）：
  //   ① 必须给**完整码**（名字会歧义：同名可以有多条，删错了没法查）；
  //   ② 必须显式 `yes:true`（隔开「手滑点到」与「真想删」）；
  //   ③ 连设备与用量一起删 —— 只删 code: 的话，stats 里会留下 name 为 "?" 的孤儿行。
  async #remove({ code, yes }) {
    if (!CODE_RE.test(code || "")) return { error: "delete 只认完整码（code），不认名字" };
    if (yes !== true) return { error: "delete 要带 yes:true 才动手（不可逆）" };
    const c = await this.storage.get(`code:${code}`);
    if (!c) return { error: "unknown code" };
    const keys = [`code:${code}`, `dev:${code}`, `${WEB_DEVICE_PREFIX}${code}`];
    let days = 0;
    for (const prefix of ["aim:", "aid:"]) {
      for (const [k] of await this.storage.list({ prefix })) {
        if (k.endsWith(`:${code}`)) keys.push(k);        // AI 钱包按月 / 按天的账一起删（同 use: 的理由）
      }
    }
    for (const [k] of await this.storage.list({ prefix: "use:" })) {
      // 冒号是分隔符。⚠️ 实测过：这里换成 `k.includes(code)` 在**当前**的键形状下是等价的
      //   （码必是 `cl-名字-16hex`，名字不含 `-`，所以任何别的键都不可能把另一个码当子串包住）——
      //   写 endsWith 是把意图钉死，不是因为已知反例。键形状一变（比如名字允许 `-`）这条就要重看。
      if (k.endsWith(`:${code}`)) { keys.push(k); days += 1; }
    }
    for (let i = 0; i < keys.length; i += 128) await this.storage.delete(keys.slice(i, i + 128));   // DO 多键 delete 上限 128
    return { ok: true, code, name: c.name, removed: keys.length, usage_days: days };
  }

  async #limit(body) {
    const a = limitOrNull(body.daily_asr_s), t = limitOrNull(body.daily_tokens), r = limitOrNull(body.daily_rt_s);
    const w = webRtLimit(body.daily_web_rt_s);
    // AI 钱包：非负整数分，或 null = 跟随全局 AI_DEFAULT_FEN。**没有「不限」**（见 aiDefaultFen）。
    const ai = !("monthly_ai_fen" in body) || body.monthly_ai_fen === null ? null
      : Number.isInteger(body.monthly_ai_fen) && body.monthly_ai_fen >= 0 ? body.monthly_ai_fen : undefined;
    if (ai === undefined) return { error: "monthly_ai_fen 要么是非负整数（分），要么是 null（跟随全局 AI_DEFAULT_FEN）" };
    if (a === undefined || t === undefined || r === undefined || w === undefined) {
      return { error: "限额要么是非负数，要么是 null（网页日额度 null = 跟随全局 WEB_DAILY_RT_S，\"none\" = 不限）" };
    }
    return this.#edit(body, (c) => {
      if ("daily_asr_s" in body) c.daily_asr_s = a;
      if ("daily_tokens" in body) c.daily_tokens = t;
      if ("daily_rt_s" in body) c.daily_rt_s = r;
      if ("daily_web_rt_s" in body) c.daily_web_rt_s = w;
      if ("monthly_ai_fen" in body) c.monthly_ai_fen = ai;
      if (Number.isInteger(body.max_devices) && body.max_devices > 0) c.max_devices = body.max_devices;
    });
  }

  // 路由表：`chat-routes` = `{<调用类|*>: deepseek|cc|opencode}`，**只存显式改过的类**。
  // 没写过的类由 Worker 回落到 env.CHAT_ROUTES / 默认表（routes.js），所以这里不写默认值 ——
  // 写下来就等于把当时那份默认冻结了，换 `CMD_CHAT_CLASSES` 也改不动。
  async routesGet() {
    const r = await this.storage.get(ROUTES_KEY);
    return { routes: r && typeof r === "object" ? r : {}, upstreams: [...UPSTREAMS] };
  }

  // 整体覆盖（不是逐条合并）：调用方先 get、改一条、再 set —— 这样「清空」与「只改一条」是同一个动作。
  // 校验全在这里：类名形状 + 值必须在三家里。看到不合法的就整批拒，**不半写**。
  async routesSet({ routes }) {
    if (!routes || typeof routes !== "object" || Array.isArray(routes)) {
      return { error: "routes 必须是 {调用类: 上游} 对象（{} = 清空回默认）" };
    }
    const out = {};
    for (const [k, v] of Object.entries(routes)) {
      const c = String(k).trim().toLowerCase();
      if (!ROUTE_CLASS_RE.test(c)) return { error: `调用类名不合法：${String(k).slice(0, 32)}` };
      const u = String(v ?? "").trim().toLowerCase();
      if (!UPSTREAMS.includes(u)) {
        return { error: `上游只能是 ${UPSTREAMS.join(" / ")}，收到「${String(v).slice(0, 32)}」` };
      }
      out[c] = normalizeUpstream(u);
    }
    if (Object.keys(out).length) await this.storage.put(ROUTES_KEY, out);
    else await this.storage.delete(ROUTES_KEY);
    return { ok: true, routes: out };
  }

  // ---- 实时转写的用量回收（见文件头）----

  // 游标：`soniox:<区>` = {since_ms, last_ms, seen:{uuid: end_ms}}。
  // 只认 `REGION_NAMES`（soniox-core 的地区表）里的区，别的直接报错 —— 别在 storage 里长野键。
  async #rtState(region) {
    if (!REGION_NAMES.includes(region)) return null;
    const raw = (await this.storage.get(`soniox:${region}`)) || {};
    const st = { since_ms: num(raw.since_ms), last_ms: num(raw.last_ms), seen: raw.seen };
    if (!st.seen || typeof st.seen !== "object" || Array.isArray(st.seen)) st.seen = {};
    return st;
  }

  // 下一轮该拉的窗口：{from_ms, since_ms, last_ms, seen}。from 只是**起点**（游标回退 OVERLAP_MS），
  // 正确性不靠它 —— 同一条日志会不会被记两次由 uuid 去重决定。
  async #rtCursor({ region }) {
    const st = await this.#rtState(region);
    if (!st) return { error: "bad_region" };
    return {
      region, since_ms: st.since_ms, last_ms: st.last_ms, seen: Object.keys(st.seen).length,
      from_ms: st.since_ms > 0 ? Math.max(0, st.since_ms - RT_OVERLAP_MS) : this.now() - RT_FIRST_MS,
    };
  }

  // 一批用量日志落账。入参 records = [{uuid, name, end_ms, ms}]（soniox-core.collectUsage 规范化过）。
  // ⚠️ `name` 可能是网页领的 key 的回参（`<码名>-web`）：先用 splitRef() 拆回码名，再按是否网页分账
  //    （桌面 -> rt_s，网页 -> rt_web_s）。拆不回来（不在码表里的后缀）就当成一个普通名字 —— 结局一样是记不下。
  // 一个调用里做完四件事 —— 去重 / 找码 / 按天累加 / 推游标。DO 的 input gate 保证同一实例串行，
  // 所以要么整批生效、要么整批不动：崩在中间不会落半个账，也不会把游标推过去把数据甩掉。
  // 回 {ok, region, since_ms, seen, new_n, new_s, dup_n, lost:[{name, s, n}]}；lost = 去重后仍记不下的
  // （名字对不上唯一一条码：没发过 / 已被删 / 同名多条）。
  async #rtImport({ region, until_ms, records }) {
    const st = await this.#rtState(region);
    if (!st) return { error: "bad_region" };
    const until = Number(until_ms);
    if (!Number.isFinite(until) || until <= 0) return { error: "bad_until" };
    if (!Array.isArray(records)) return { error: "bad_records" };
    let dup_n = 0, new_n = 0;
    const per = new Map();   // `${网页?1:0}|${名字}\n${日}` -> {name, web, dd, ms, n}：**按天**分桶（会话可以跨 UTC 午夜）
    for (const rec of records) {
      const uuid = rec && typeof rec.uuid === "string" ? rec.uuid : "";
      const end = Number(rec?.end_ms);
      // 形状不合的跳过：没 uuid 去重不了，没 end_ms 归不了天。（soniox-core 已经滤过一道，这里只兜底。）
      if (!uuid || !Number.isFinite(end)) continue;
      if (uuid in st.seen) { dup_n += 1; continue; }     // ⭐ 同一条日志只记一次：重叠窗口全靠这里兜
      st.seen[uuid] = end;                               // 立刻标上 —— 同一批里重复出现的也只会算一次
      const ms = Number(rec?.ms);
      const { name, web } = splitRef(rec?.name);
      const dd = day(end);
      const k = `${web ? 1 : 0}|${name}\n${dd}`;
      const a = per.get(k) || { name, web, dd, ms: 0, n: 0 };
      a.ms += Number.isFinite(ms) && ms > 0 ? ms : 0;
      a.n += 1;
      per.set(k, a);
      new_n += 1;
    }
    // 名字 -> 码，一个名字只查一次。`#find` 不认重名（同名多条 = 报错）—— 记到哪条都是猜，宁可不记并报出来。
    const codeOf = new Map();
    const lost = [];
    let new_s = 0;
    for (const a of per.values()) {
      if (!codeOf.has(a.name)) codeOf.set(a.name, (await this.#find({ name: a.name })).code ?? null);
      const code = codeOf.get(a.name);
      // ⚠️ lost 的形状不改（name / s / n）：网页那部分是靠 name 上的 `-web` 后缀看出来的，
      //    多一个 `web` 键会把老断言（deepEqual）静默打破。
      // ⚠️ lost 的形状不改（name / s / n）：名字回**原来的引用**（网页那条带着 `-web`），
      //    面板 / 人去 Soniox 日志里 grep 时才找得到。
      if (!code) { lost.push({ name: a.web ? webRef(a.name) : a.name, s: Math.round(a.ms / 100) / 10, n: a.n }); continue; }
      new_s += a.ms / 1000;
      await this.#addRt(code, a.dd, a.ms, a.n, a.web);
    }
    // 游标：只许往前走，但也不许跳进未来 —— 一次坏 until 会让中间那段永远落在窗口外（再也没人拉它）。
    st.since_ms = Math.min(Math.max(st.since_ms, until), this.now() + 60000);
    st.last_ms = this.now();
    this.#rtPrune(st);
    await this.storage.put(`soniox:${region}`, st);
    return { ok: true, region, since_ms: st.since_ms, seen: Object.keys(st.seen).length,
             new_n, new_s: Math.round(new_s * 10) / 10, dup_n, lost };
  }

  // seen 只留「还可能被重拉」的那段（窗口回退 OVERLAP，留 2× 余量），再卡一个条数上限。
  // ⚠️ 条数上限真要撞上（> 1000 条 / 6 h ≈ 每小时 167 条会话），丢的是最老的几条；其中若有还落在重叠窗口里的，
  //    下一轮会**多记一次**。那个量级下先保「不把 DO 的单值撑爆」。
  #rtPrune(st) {
    const keep = st.since_ms - RT_KEEP_MS;
    for (const [u, e] of Object.entries(st.seen)) if (!(e > keep)) delete st.seen[u];
    const ent = Object.entries(st.seen);
    if (ent.length <= RT_MAX_SEEN) return;
    ent.sort((a, b) => a[1] - b[1]);
    for (const [u] of ent.slice(0, ent.length - RT_MAX_SEEN)) delete st.seen[u];
  }

  // 按天记 rt 用量。键与 usage() 完全相同（use:<日>:<码>），所以 stats / 面板 / 限额一眼就能看到。
  // ⚠️ rt_s 走 num() 兜老记录（`u.rt_s += x` 在 undefined 上会变 NaN）。ms -> 秒后按 0.1 s 归档，
  //    免得面板上出现 1234.5670000000001。
  // ⚠️ 桌面与网页**都累加**进 rt_s（防两头凑，见 check），网页那部分**另外**再记进 rt_web_s。
  //    网页这一格是老记录里没有的新键，同样 num() 兜。
  async #addRt(code, dd, ms, n, web = false) {
    const k = `use:${dd}:${code}`;
    const u = { ...USE0(), ...(await this.storage.get(k)) };
    u.rt_s = Math.round((num(u.rt_s) + ms / 1000) * 10) / 10;
    u.rt_reqs = num(u.rt_reqs) + num(n);
    if (web) u.rt_web_s = Math.round((num(u.rt_web_s) + ms / 1000) * 10) / 10;
    await this.storage.put(k, u);
  }
}
