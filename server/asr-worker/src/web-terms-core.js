// 术语上云（W19/W24）的**纯规则**：拆行去重 / 校验 / 课号判定 / 三层共享池汇总排序。
// 对外：checkPut() · parseTermsText() · normalizeCourse（转出 web-session-core）· courseKeyOf() ·
//       subjectOf() · fieldOf() · termKey() · sharedTerms() · mergeTiers()
// 契约：docs/API-web-v0-20261117.md §3.9（W19 同课 / W24 加了 subject + field 两层）。不 import cloudflare:*，
// Node 直接测得动；存储与网络在 web-terms.js（DO 壳 + handler 侧转发），改规则只改这一处。

import { COURSE_MAX, normalizeCourse } from "./web-session-core.js";

export { normalizeCourse };

export const TERMS_MAX_CHARS = 20000;   // 一门课的正文上限（字符）
export const TERMS_MAX_LINES = 500;     // 去重后的条数上限（契约 §个人术语）
export const TERM_MAX_LEN = 80;         // 单条上限（与课名同一个数量级：一个是词、一个是课名）
export const SHARED_MAX = 200;          // course 层一次最多回多少条（W19 原行为，不变）
export const SHARED_SUBJECT_MAX = 100;  // subject 层上限（同前缀的**其它**课）
export const SHARED_FIELD_MAX = 60;     // field 层上限（同大类的**其它**前缀）—— 最远的一层，最严
export const SHARED_TOTAL_MAX = 300;    // 三层相加的总闸（客户端 context.terms 也只吃 300 条）
// 三层门槛：越远的池越杂，进门的码数就要越多（Soniox context 会把识别往这些词上拉，杂词=误听）。
//: ⭐ 2026-12-03：seed 层 = 作者从**已同意的**测试转录里提的「本课 ≥2 节出现」的词（`seed:<课号>:v1`）。
//:    排在 course 层后、subject 层前；本身已过「≥2 节」门槛，所以 minUsers=1。
//:    为什么只按**课号**、不按学科：留一节实测（docs/PLAN-shared-terms-20261203.md §C），
//:    同学科**别的课**的词只有 6–19% 在这节原文里出现，同课别的节是 19–34%。
export const SHARED_SEED_MAX = 120;
export const SHARED_MIN_USERS = 2;       // course / subject：≥2 枚码写过
//: 只有「课号」进共享池：`ECON10770` / `CS1010` / `ECON10770A` / `ECS170`。
//: ⭐ 2026-12-03：数字段 4–5 → 3–5 位。美国课号（`CHE002A`、`ECS170`）是 3 位，原来整门课进不了池。
export const COURSE_KEY_RE = /^[A-Z]{2,5}\d{3,5}[A-Z]?$/;

/**
 * 学科前缀 → 大类。**来源 = UCD 课号前缀**（BSc Economics 等专业的课号首字母段），不是随便编的缩写。
 * 只收这几个前缀：未知前缀 → null → 既不进 subject 池，也不进 field 池（宁可少共享，不可乱拉）。
 */
export const FIELD_PREFIXES = {
  stem: ["MATH", "STAT", "PHYS", "CHEM", "COMP", "EEEN", "MEEN", "CVEN", "CHEN", "BMOL", "BIOL", "BIOC",
    "GEOL", "ENVB", "ACM", "MST", "EGEN"],
  business: ["ECON", "ACC", "FIN", "MKT", "MGT", "BMGT", "BUS", "BANL", "MIS", "IB", "ENT", "HRM"],
  health: ["MDSA", "PHPS", "NMHS", "PHAR", "RDGY", "PHYC", "VET"],
  social: ["SOC", "PSY", "POL", "HIS", "PHIL", "LAW", "ARCH", "GEOG"],
};

// 前缀 → 大类（反查表，从上面的常量生成，只有一处真源）
const PREFIX_FIELD = new Map();
for (const [field, prefixes] of Object.entries(FIELD_PREFIXES)) {
  for (const p of prefixes) PREFIX_FIELD.set(p, field);
}

/**
 * 一次 GET 最多 list 多少个课号池（course 1 + subject 1 + field 的其它前缀）。现在最大的大类是 business（12 个），
 * 整张表全部前缀 44 个 —— 80 是给未来加前缀留出的余量，到不了。
 * ⚠️ 超了按字母序截断并打一行日志（course 层不受影响）：这是成本闸，不是正确性；
 *    真要撞上，说明大类表该重新设计了，不是把数字调大。
 */
export const SHARED_LIST_MAX = 80;

// 控制字符（C0 + DEL + C1）—— 术语来自用户随手输入 / 课件抽取，别让它们进账本与 JSON。
const CONTROL = /[\u0000-\u001f\u007f-\u009f]/g;

/**
 * 正文 → 归一后的行。按行拆、去控制字符、trim、去空行、**精确去重**（保留首次写法与顺序）。
 * 单条超 80 / 条数超 500 / 整段超 20000 字符 → `{error:"bad_body", detail}`（调用方回 400）。
 * ⚠️ 个人术语按**精确字面**去重（`Linear` 与 `linear` 是两条，用户自己管大小写）；
 *    共享池才按「小写 + 折叠空白」合并 —— 那一层要跨码对齐，见 sharedTerms()。
 */
export function parseTermsText(text) {
  if (typeof text !== "string") return { error: "bad_body", detail: "text" };
  if (text.length > TERMS_MAX_CHARS) return { error: "bad_body", detail: "text" };
  const seen = new Set();
  const lines = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.replace(CONTROL, "").trim();
    if (!line) continue;
    if (line.length > TERM_MAX_LEN) return { error: "bad_body", detail: "term" };
    if (seen.has(line)) continue;
    seen.add(line);
    lines.push(line);
  }
  if (lines.length > TERMS_MAX_LINES) return { error: "bad_body", detail: "lines" };
  return { lines, text: lines.join("\n") };
}

/**
 * PUT 的整体校验：body 形状 + 课名（**与开课同一套** normalizeCourse，不另起规则）+ 正文。
 * 返回 `{course, share, text, lines}` 或 `{error:"bad_body", detail}`；不做 I/O。
 * `share` 缺省当 false（保守：没说要不要共享就不进池）。
 */
export function checkPut(body, rawCourse) {
  if (!body || typeof body !== "object" || Array.isArray(body)) return { error: "bad_body", detail: "body" };
  const course = normalizeCourse(rawCourse);
  if (course === null) return { error: "bad_body", detail: "course" };
  if (typeof body.text !== "string") return { error: "bad_body", detail: "text" };
  if (body.share !== undefined && typeof body.share !== "boolean") return { error: "bad_body", detail: "share" };
  const parsed = parseTermsText(body.text);
  if (parsed.error) return parsed;
  return { course, share: body.share === true, text: parsed.text, lines: parsed.lines };
}

/** 课名 → 池键（去**全部**空白后转大写）；不是课号 → null（自由文字课名不进池）。 */
export function courseKeyOf(rawCourse) {
  const s = String(rawCourse ?? "").replace(/\s+/g, "").toUpperCase();
  return COURSE_KEY_RE.test(s) ? s : null;
}

/** 课号 → 学科前缀（`ECON10770` → `ECON`）；不是课号 → null。 */
export function subjectOf(courseKey) {
  const k = courseKeyOf(courseKey);
  return k ? k.replace(/\d.*$/, "") : null;
}

/** 学科前缀 → 大类（`ECON` → `business`）；不在 FIELD_PREFIXES 里 → null（不进大类池）。 */
export function fieldOf(subject) {
  return PREFIX_FIELD.get(String(subject ?? "").toUpperCase()) ?? null;
}

/** 共享池的比较键：小写 + 折叠空白（`Game  Theory` 与 `game theory` 算同一个词）。 */
export function termKey(term) {
  return String(term ?? "").trim().toLowerCase().replace(/\s+/g, " ");
}

const byUsersThenKey = (a, b) =>
  (b.users.size - a.users.size) || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0);

/**
 * 共享池视图：`[{hash, text}]`（每个码一条贡献）→ `[{term, users}]`。
 * 只留 users ≥ minUsers，按 users 降序、同数按字母序，最多 max 条；不返回谁贡献的，只返回人数。
 * term 按 termKey 合并，返回**第一次出现**的写法：按调用方给的顺序扫（DO 里是 codeHash 升序，确定性）。
 */
export function sharedTerms(contributions, { minUsers = SHARED_MIN_USERS, max = SHARED_MAX } = {}) {
  const byKey = new Map();
  for (const c of contributions || []) {
    const hash = String(c?.hash ?? "");
    if (!hash) continue;
    const parsed = parseTermsText(typeof c.text === "string" ? c.text : "");
    const seen = new Set();   // 同一个码重复写的词只算一次
    for (const term of parsed.lines || []) {
      const k = termKey(term);
      if (seen.has(k)) continue;
      seen.add(k);
      const hit = byKey.get(k);
      if (hit) hit.users.add(hash);
      else byKey.set(k, { term, key: k, users: new Set([hash]) });
    }
  }
  return [...byKey.values()]
    .filter((x) => x.users.size >= minUsers)
    .sort(byUsersThenKey)
    .slice(0, max)
    .map((x) => ({ term: x.term, users: x.users.size }));
}

/**
 * 三层合并：把各层的贡献**先按层裁到各自上限**再服务器侧排序，最后按 tier（course → subject → field）
 * 再按 users 降序、同数按字母序，跨层去重（termKey 同词算一个，**保留更近的层**），总数 ≤ SHARED_TOTAL_MAX。
 * （2026-12-03 加 seed 层后单层上限之和超过总闸：近的层先占名额，远的层先被挤掉。）
 *
 * 入参 `tiers: [{tier, contributions, minUsers, max}]`，`contributions` 是该层**所有课号池**的贡献合并。
 * 为什么先裁再跨层去重：否则视每层返回顺序，同词在两层都可能挤进 200 名里。
 * 返回值不带「谁」，只有 `{term, users, tier}`。
 */
export function mergeTiers(tiers) {
  const out = [];
  const seen = new Set();   // 跨层去重：更近的层先扫，远的层撞上就丢
  let total = 0;
  for (const t of tiers || []) {
    if (!t || !Array.isArray(t.contributions)) continue;
    const rows = sharedTerms(t.contributions, { minUsers: t.minUsers, max: t.max });
    for (const r of rows) {
      if (total >= SHARED_TOTAL_MAX) return out;
      const k = termKey(r.term);
      if (seen.has(k)) continue;
      seen.add(k);
      out.push({ term: r.term, users: r.users, tier: t.tier });
      total++;
    }
  }
  return out;
}

/** seed 存储键：`seed:<课号>:v1`；不是课号 → null（seed 只按课号存）。 */
export function seedKeyOf(rawCourse) {
  const k = courseKeyOf(rawCourse);
  return k ? `seed:${k}:v1` : null;
}

/**
 * 管理看板（只读）：共享池全部贡献 `[{key: "share:<课号>:<hash>", text}]` → 规模统计。**纯函数。**
 * 不返回 hash（谁写的），只有人数；每门课附前 `top` 个词（按人数）给作者抽看。
 * ⚠️ 只看得见**进了池**的：自由文字课名 / 没开共享的个人术语在各码自己的 DO 里，枚举不到。
 */
export function poolStats(entries, { top = 8 } = {}) {
  const byCourse = new Map();
  const codes = new Set();
  for (const e of entries || []) {
    const m = /^share:([^:]+):(.+)$/.exec(String(e?.key ?? ""));
    if (!m) continue;
    const [, course, hash] = m;
    codes.add(hash);
    if (!byCourse.has(course)) byCourse.set(course, []);
    byCourse.get(course).push({ hash, text: typeof e.text === "string" ? e.text : "" });
  }
  const all = [];
  const courses = [];
  const fields = {};
  for (const [course, contribs] of [...byCourse].sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
    all.push(...contribs);
    const terms = sharedTerms(contribs, { minUsers: 1, max: Infinity });
    const subject = subjectOf(course);
    const field = fieldOf(subject);
    courses.push({
      course, subject, field: field ?? "—",
      users: contribs.length,
      terms: terms.length,
      shared: terms.filter((t) => t.users >= SHARED_MIN_USERS).length,
      top: terms.slice(0, top),
    });
    const f = (fields[field ?? "未分类"] ||= { courses: 0, users: new Set(), terms: 0 });
    f.courses++; contribs.forEach((c) => f.users.add(c.hash)); f.terms += terms.length;
  }
  const distinct = sharedTerms(all, { minUsers: 1, max: Infinity });
  return {
    contributions: all.length,
    codes: codes.size,
    courses: courses.length,
    distinct_terms: distinct.length,
    cross_code_terms: distinct.filter((t) => t.users >= SHARED_MIN_USERS).length,
    fields: Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, { courses: v.courses, users: v.users.size, terms: v.terms }])),
    by_course: courses,
  };
}

/**
 * 全部通行码的个人术语汇总（只读管理接口 `/v1/admin/terms/all`，2026-12-03：给共享词库做统计 + 种子）。
 * 输入每码一行 `{name, code_hash, revoked, courses?: {课名: {text, updated_at}}, error?}`（已经去掉明文码），
 * 输出 `{codes: [...], totals}`；课按名字排序、码按名字排序。`n_terms` = 非空行数。
 * ⚠️ 不收明文码：调用方先把 `code` 换成 `code_hash` 再交进来，这里也不回任何别的字段。
 */
export function termsAllSummary(rows) {
  const codes = [];
  let withTerms = 0, courses = 0, terms = 0;
  for (const r of rows || []) {
    const row = { name: String(r?.name ?? ""), code_hash: String(r?.code_hash ?? ""), revoked: !!r?.revoked, courses: [] };
    if (r?.error) row.error = String(r.error);
    for (const [course, v] of Object.entries(r?.courses || {}).sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
      const text = typeof v?.text === "string" ? v.text : "";
      const n = text.split(/\r?\n/).filter((l) => l.trim()).length;
      if (!n) continue;
      row.courses.push({ course, n_terms: n, updated_at: v?.updated_at ?? null, text });
      courses++; terms += n;
    }
    if (row.courses.length) withTerms++;
    codes.push(row);
  }
  codes.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  return { codes, totals: { codes: codes.length, codes_with_terms: withTerms, courses, terms } };
}

// ---- 每节课笔记术语自动存回（2026-12-09，docs/PLAN-web-terms-auto-20261209.md）--------------------
// 纯规则全在这段：isUnnamed / personalTerms / mergeAuto / checkAutoTerms。接线与存储在 web-terms.js
// （DO 的 /auto · /auto-del、池的 /auto、runner 的 PUT /v1/runner/session-terms）。
// en / zh 从哪来：runner 读 <work>/glossary/<课名>.txt 前后差 = 本节新词（en），zh 从笔记的
// 术语行 `- **en** — zh` 里捞（占位 / — 算没有）。用户手写的 `text` 永远不被这段改动。

export const AUTO_MAX = 300;          // auto 层条数上限：超了先丢 n 最小里最老的
export const AUTO_SIDS_MAX = 500;     // 记住已并过的 session_id（PUT 重试 / 改名重并都靠它幂等）
export const AUTO_ZH_MAX = 200;        // 单条 zh 上限
export const SESSION_TERMS_MAX = 60;   // 一节最多上报 / 存多少条（runner 侧同值截断）
//: 占位课名。⚠️ 与 runner-hub-core.js 的 UNNAMED_COURSE 是一对（网页开课没填课名发的占位），
//:    两处要一起改 —— 仓库里已有这种「双胞胎常量 + 互相指着」的纪律（runner-hub-core.js 头部）。
export const UNNAMED_COURSE = "未命名";

/** 占位课名（空 / 未命名）：只存本节的 sessterms，不并进任何课的 auto 层（Worker 用它判）。 */
export function isUnnamed(course) {
  const s = String(course ?? "").trim();
  return !s || s === UNNAMED_COURSE;
}

/**
 * auto 层视图（2026-12-09 返工 C，读端共用）：减 auto_del、按 n 降序（同 n 保持进层顺序）。
 * /all 的 `auto` 字段与 personalTerms 都走它 —— 排序 / 减墓碑只有这一处，别处不再各拼一遍。
 */
export function autoRows(entry) {
  const del = new Set((Array.isArray(entry?.auto_del) ? entry.auto_del : []).map(termKey));
  return (Array.isArray(entry?.auto) ? entry.auto : [])
    .filter((a) => a && typeof a.en === "string" && !del.has(termKey(a.en)))
    .slice()
    .sort((x, y) => (Number(y?.n) || 0) - (Number(x?.n) || 0));   // Node 的 sort 稳定
}

/**
 * 一门课的个人术语（**合并口径**，2026-12-09）：`text` 在前、auto 按 n 降序、
 * 减 auto_del、与 text 撞词（termKey）的不重复出现。`max` 截断到 500 条（TERMS_MAX_LINES）。
 * 读端两处：handler personalTerms（→ /v1/runner/context 的 personal，上课预写 glossary 用）；
 * 网页客户端的同名纯函数（web/src/lib/terms/personal.ts）与本函数**同口径**，表驱动测试两边
 * 同一组数（web/tests/terms/personal-cases.json）—— 改口径要连它一起改。
 */
export function personalTerms(entry, { max = TERMS_MAX_LINES } = {}) {
  const text = parseTermsText(typeof entry?.text === "string" ? entry.text : "").lines || [];
  const out = [...text];
  const seen = new Set(text.map(termKey));
  for (const a of autoRows(entry)) {
    if (out.length >= max) break;
    const k = termKey(a.en);
    if (seen.has(k)) continue;
    seen.add(k);
    out.push(a.en);
  }
  return out;
}

/**
 * 把一节的新词并进 auto 层（纯函数，DO /auto 的全部规则）：
 * 去重（termKey 同词算一个）、`text` 已有的不进、`auto_del`（墓碑）里的不进、
 * 同词再来 n+1 且 zh 取最新非空、超 AUTO_MAX 先丢 n 最小里最老的（同分丢 last_at 更早的）。
 * 同一节重并（runner PUT 重试 / 改名后再并）靠 `auto_sids` 幂等：sid 见过就原样返回（dupSid）。
 * 返回 `{entry, added, bumped, dupSid}`；`added`/`bumped` 都是 0 时 entry 只多一个 sid 记录 ——
 * 调用方按「有新词 / 有累加才写回」决定要不要落盘（同 /put 的「无谓不刷新」纪律）。
 */
export function mergeAuto(entry, terms, sid, now) {
  const e = entry && typeof entry === "object" ? entry : {};
  const auto = Array.isArray(e.auto) ? e.auto.map((a) => ({ ...a })) : [];
  const autoDel = Array.isArray(e.auto_del) ? [...e.auto_del] : [];
  const sids = Array.isArray(e.auto_sids) ? [...e.auto_sids] : [];
  const sidOk = typeof sid === "string" && sid;
  if (sidOk && sids.includes(sid)) return { entry: e, added: 0, bumped: 0, dupSid: true };

  const inText = new Set((parseTermsText(typeof e.text === "string" ? e.text : "").lines || []).map(termKey));
  const byKey = new Map(auto.map((a) => [termKey(a.en), a]));
  let added = 0, bumped = 0;
  for (const t of Array.isArray(terms) ? terms : []) {
    const en = String(t?.en ?? "").replace(CONTROL, "").trim();
    if (!en || en.length > TERM_MAX_LEN) continue;
    const k = termKey(en);
    if (!k || inText.has(k) || autoDel.some((d) => termKey(d) === k)) continue;
    const zh = String(t?.zh ?? "").replace(CONTROL, "").trim().slice(0, AUTO_ZH_MAX);
    const hit = byKey.get(k);
    if (hit) {
      hit.n = (Number(hit.n) || 0) + 1;
      if (zh) hit.zh = zh;                    // zh 取最新非空：没给就留着旧的
      hit.last_at = Number.isFinite(now) ? now : null;
      bumped++;
      continue;
    }
    const row = { en, zh: zh || "", n: 1, first_sid: sidOk ? sid : "", last_at: Number.isFinite(now) ? now : null };
    auto.push(row);
    byKey.set(k, row);
    added++;
  }
  while (auto.length > AUTO_MAX) {           // 淘汰：n 最小里最老的先走（新词 last_at=now，天然排在最后被保）
    let worst = 0;
    for (let i = 1; i < auto.length; i++) {
      const a = auto[i], w = auto[worst];
      if ((Number(a.n) || 0) < (Number(w.n) || 0)
        || ((Number(a.n) || 0) === (Number(w.n) || 0) && (a.last_at ?? 0) < (w.last_at ?? 0))) worst = i;
    }
    auto.splice(worst, 1);
  }
  const out = { ...e, auto, auto_del: autoDel };
  if (sidOk) {
    sids.push(sid);
    if (sids.length > AUTO_SIDS_MAX) sids.splice(0, sids.length - AUTO_SIDS_MAX);
  }
  out.auto_sids = sids;
  if (added > 0 || bumped > 0) out.updated_at = Number.isFinite(now) ? now : (e.updated_at ?? null);
  return { entry: out, added, bumped, dupSid: false };
}

/**
 * `PUT /v1/runner/session-terms` 的 body 校验（纯函数）：`{course?, terms:[{en,zh}]}` →
 * `{course, terms}`（en 清洗后 1..TERM_MAX_LEN、zh ≤ AUTO_ZH_MAX、termKey 去重、空条目丢）或 `{error, detail}`。
 * course 允许空 / 未命名 —— 存本节照存，并不并不在这判（isUnnamed 在路由里判）。
 */
export function checkAutoTerms(body) {
  if (!body || typeof body !== "object" || Array.isArray(body)) return { error: "bad_body", detail: "body" };
  const course = body.course === undefined || body.course === null ? "" : String(body.course);
  if (course.length > COURSE_MAX) return { error: "bad_body", detail: "course" };
  if (!Array.isArray(body.terms) || body.terms.length === 0) return { error: "bad_body", detail: "terms" };
  if (body.terms.length > SESSION_TERMS_MAX) return { error: "too_large", detail: "terms" };
  const terms = [];
  const seen = new Set();
  for (const t of body.terms) {
    if (!t || typeof t !== "object") return { error: "bad_body", detail: "terms" };
    const en = String(t.en ?? "").replace(CONTROL, "").trim();
    if (!en || en.length > TERM_MAX_LEN) continue;
    const k = termKey(en);
    if (seen.has(k)) continue;
    seen.add(k);
    const zh = String(t.zh ?? "").replace(CONTROL, "").trim().slice(0, AUTO_ZH_MAX);
    terms.push(zh ? { en, zh } : { en });
  }
  if (!terms.length) return { error: "bad_body", detail: "terms" };
  return { course, terms };
}

// ---- 认课词池（2026-12-09，PLAN-web-course-match-20261208「留给页面的三件事」①）----
// 文档 = 一份术语集合，与 P0 口径一致（eval_sigs.py 的 pool_docs）：共享池每条「码×课」贡献一份、
// 每门课种子一份；本码每节 sessterms 一份、WebTerms 每门课一份（text ∪ auto − auto_del，personalTerms）。
// 浏览器端 idf = log(1 + n_docs / df)，与 eval_sigs.py 同式 —— df 只给计数，idf 不在服务端算。
export const COURSE_POOL_MAX = 5000;   // 回包 df 条数上限（按 df 降序再字母序；体积护栏）
export const SESSTERMS_POOL_MAX = 40;  // course-pool 最多读几节的 sessterms（子请求预算：免费档 50/请求）

/**
 * df 合并 + 截断（纯函数，GET /v1/web/course-pool 的口径；池 DO /pool 与 handler 共用）。
 * base = 共享池那份 {n_docs, df}（每条贡献 / 每门课种子各一份，术语已折叠）；docs = 本码的份
 * （每门 WebTerms 一份、每节 sessterms 一份），术语按 termKey 折叠（小写 + 折空白）。
 * 空集合的份不计数：对 df 无贡献，计进 n_docs 只会把全部 idf 虚抬一截。
 * 只回 df ≥ 1 的前 COURSE_POOL_MAX 条（df 降序、平手字母序）。n_docs 不受截断影响。
 */
export function coursePoolDf(base, docs) {
  const df = new Map();
  for (const [k, c] of Object.entries(base?.df ?? {})) {
    const v = Math.floor(Number(c));
    if (k && Number.isFinite(v) && v >= 1) df.set(String(k), v);
  }
  let n = Math.floor(Number(base?.n_docs)) || 0;
  if (n < 0) n = 0;
  for (const terms of Array.isArray(docs) ? docs : []) {
    const set = new Set();
    for (const t of Array.isArray(terms) ? terms : []) {
      const k = termKey(t);
      if (k) set.add(k);
    }
    if (!set.size) continue;
    n += 1;
    for (const k of set) df.set(k, (df.get(k) || 0) + 1);
  }
  const top = [...df.entries()]
    .sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0))
    .slice(0, COURSE_POOL_MAX);
  return { n_docs: n, df: Object.fromEntries(top) };
}

/**
 * 词池出口的隐私闸（2026-12-09，Claude 审 end-match 时加）：共享池里**别人**的贡献只放出
 * 「≥ SHARED_MIN_USERS 枚码都写过」的词 —— 与 `sharedTerms` 的共享口径一致；seed 层（作者从已同意的转录里提的）照放。
 * 不过闸的话 `/v1/web/course-pool` 会把只有一个人写过的词（人名、私事）原样发给任何一枚码。
 * 入：`[{hash|null, lines}]`（hash=null 表示 seed）；出：每份过闸后的词表（份数不变，空份由 coursePoolDf 跳过）。
 */
export function poolDocsShareable(docs, minUsers = SHARED_MIN_USERS) {
  const who = new Map();
  for (const d of docs) {
    for (const t of d.lines || []) {
      const k = termKey(t);
      if (!k) continue;
      if (!who.has(k)) who.set(k, { seed: false, hashes: new Set() });
      const w = who.get(k);
      if (d.hash === null) w.seed = true; else w.hashes.add(d.hash);
    }
  }
  const ok = (t) => { const w = who.get(termKey(t)); return !!w && (w.seed || w.hashes.size >= minUsers); };
  return docs.map((d) => (d.lines || []).filter(ok));
}
