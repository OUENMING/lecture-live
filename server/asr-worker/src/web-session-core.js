// 网页版会话账本的**纯逻辑**：不 import cloudflare:*、不碰 R2 / storage，Node 直接测得动。
// 对外：codeHashHex() / normalizeCourse() / checkLines() / newSession() / newId() / SessionLedger / endDecision()
//      / renameCourse()（课后改课名，W18）/ marksUpdate()、clientSidOf()（F2：课上同步标记、本机会话号）。
// 判据全在这里（幂等、confirmed_seq、seq_too_far、批大小、状态机），DO 壳（web-session.js）只负责
// 「读账本 → 调这里 → 写回 + 写 R2」，改规则只改这一处。契约：docs/API-web-v0-20261117.md §3.1–3.5、§5。
// ⚠️ 两处偏离契约，**待 Owen 确认**：① `course` 放宽成 trim 后 1–80 字（网页让用户随手写课名）；
//    ② R2 用独立绑定 WEB_DATA（见 wrangler.toml）。

export const MAX_LINES_PER_BATCH = 200;        // 契约 §2 上限
export const MAX_BODY_BYTES = 256 * 1024;      // 对齐 handler.js:LLM_MAX_BYTES
export const MAX_SEQ_AHEAD = 500;              // seq > high_water + 500 -> 409 seq_too_far
export const MAX_SESSION_S = 10800;            // 单节课 3 h（与 Soniox 单流上限一致）
export const COURSE_MAX = 80;
export const SESSION_ID_RE = /^s_[0-9a-f]{12}$/;
export const DEFAULT_LIST_LIMIT = 20;
export const MAX_LIST_LIMIT = 50;
// 控制字符（C0 + DEL + C1）—— 课名来自用户随手输入，别让它们进账本 / JSON key。
const CONTROL = /[\u0000-\u001f\u007f-\u009f]/g;
// `.test()` 用的那份不能带 /g（带 /g 会推进 lastIndex，跨调用串状态）；replace 仍用 CONTROL。
const CONTROL_TEST = /[\u0000-\u001f\u007f-\u009f]/;

// 通行码 -> 路径 / DO 名字里唯一和「人」相关的部分（同 upload-worker 的 hash16 形状）。
// 明文码**永远不进** DO 名字、R2 键、日志。
export async function codeHashHex(code, n = 16) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(code)));
  return [...new Uint8Array(buf)].slice(0, n / 2).map((x) => x.toString(16).padStart(2, "0")).join("");
}

export function newId(prefix) {
  const b = new Uint8Array(6);
  crypto.getRandomValues(b);
  return `${prefix}${[...b].map((x) => x.toString(16).padStart(2, "0")).join("")}`;
}

// ⚠️ **偏离契约**（待 Owen 确认）：契约写 `^[A-Z0-9]{2,16}$`，网页版让用户随手写课名
// （"微观经济" / "ECON 10740" / "CS-101" 都该收下）。这里只保证：去控制字符、trim 后 1–80 字。
export function normalizeCourse(raw) {
  const s = String(raw ?? "").replace(CONTROL, "").trim();
  return s.length >= 1 && s.length <= COURSE_MAX ? s : null;
}

// 课名「宽松相等」键（2026-12-08 课前回顾）：去空白、不分大小写 —— 同码同课名串起前后两节课，
// 只比对不落盘；课号那套严格的 courseKeyOf 是术语共享池用的，别混。
export function looseCourseKey(raw) {
  return String(raw ?? "").replace(/\s+/g, "").toLowerCase();
}

// 一批逐句的形状 / 大小。返回稳定的错误码（null = 收）。体积判在 handler（要真字节数）。
export function checkLines(lines) {
  if (!Array.isArray(lines) || lines.length === 0) return "bad_body";
  if (lines.length > MAX_LINES_PER_BATCH) return "too_large";
  for (const l of lines) {
    if (!l || typeof l !== "object" || Array.isArray(l)) return "bad_body";
    if (!Number.isInteger(l.seq) || l.seq < 1) return "bad_body";
    if (l.state !== "draft" && l.state !== "final") return "bad_body";
    if (typeof l.en !== "string" || typeof l.zh !== "string") return "bad_body";
    if (l.t !== undefined && !Number.isFinite(l.t)) return "bad_body";
  }
  return null;
}

export function newSession({ session_id, course, now, tz, install }) {
  return {
    session_id, course, created_at: now, ended_at: null, tz: tz || "",
    install: install || "", state: "live", confirmed_seq: 0, high_water: 0,
    lines_total: 0, job_id: null,
  };
}

// 一节课的账本在内存里的那一份。`known` = seq -> "draft" | "final"（DO 从 storage 读出来传进来）。
// 读-改-写之间没有 await：DO 的 input gate 保证同一实例串行（同 passes-core / quota-core）。
export class SessionLedger {
  constructor(meta, known = new Map()) {
    this.meta = meta;
    this.known = known;
    this.write = [];      // 要落 R2 的 final 行（draft 不落，契约 §6.1）
    // 存储里要改的 seq：新出现的 + draft -> final 的。⚠️ 不能由调用方自己对比 —— `known` 就是
    // `this.known`（同一个对象，append 会就地改），对比恒为相等，seq 水位永远落不下去。
    this.changed = [];
  }

  // 先到先得：同 seq 再来、内容不管相不相同 -> ignored；唯一例外是 draft -> final 覆盖**一次**。
  // confirmed_seq 只从 1 连续往前推（乱序到达不会跳号）；high_water = 见过的最大 seq。
  append(lines) {
    const m = this.meta;
    if (m.state === "deleted") return { error: "session_deleted" };
    if (m.state === "ended") return { error: "session_ended" };
    const bad = checkLines(lines);
    if (bad) return { error: bad };
    const limit = m.high_water + MAX_SEQ_AHEAD;
    if (lines.some((l) => l.seq > limit)) return { error: "seq_too_far" };
    let ignored = 0, high = m.high_water;
    for (const l of lines) {
      const prev = this.known.get(l.seq);
      if (prev === undefined) {
        this.known.set(l.seq, l.state);
        this.changed.push([l.seq, l.state]);
        if (l.state === "final") this.write.push(l);
      } else if (prev === "draft" && l.state === "final") {
        this.known.set(l.seq, "final");
        this.changed.push([l.seq, "final"]);
        this.write.push(l);            // 只覆盖一次；之后再来 final 一律 ignored
      } else {
        ignored += 1;
      }
      if (l.seq > high) high = l.seq;
    }
    m.high_water = high;
    while (this.known.has(m.confirmed_seq + 1)) m.confirmed_seq += 1;
    m.lines_total = this.known.size;
    return {
      confirmed_seq: m.confirmed_seq, high_water: m.high_water,
      received: lines.length, ignored,
    };
  }
}

// 改名（课后页改课名）：course 与开课**同一套**校验（normalizeCourse），不另起规则。
// 不看 state —— 进行中 / 已下课的都能改（开课没填课名时账本里是「未命名」，下课后才改）。
// deleted 与「没这个 meta」由调用方按 GET 的判据先挡（DO 里都是 `#gone()`）；这里只做最后一层防御。
// 返回新的 meta（不改入参）或 { error, detail }，不做 I/O。
// 为什么返回整份 meta：调用方要原样写回 storage，rename 之外的字段（seq 水位 / job_id）一个都不能丢。
export function renameCourse(meta, rawCourse) {
  if (!meta) return { error: "not_found" };
  if (meta.state === "deleted") return { error: "session_deleted" };
  const course = normalizeCourse(rawCourse);
  if (course === null) return { error: "bad_body", detail: "course" };
  return { meta: { ...meta, course } };
}

// 下课：一节课只对应一条笔记任务。返回要做什么，不做 I/O。
// job 存在 -> dedupe（参数与首次不一致只报告，不改账本）；不存在 -> 让 DO 新建 queued 任务。
// level "none"（2026-12-02 Owen：下课问一句要不要笔记）= 只收尾、不建任务（skip）；之后再来一次 std
// （课后页「生成笔记」）照常建任务。已有任务时 none 也走 dedupe —— 笔记已经在排了，不撤。
// 2026-12-17（Owen 定 P2a，笔记点了才生成）：任务已 failed、再来 std = 课后页「再试一次」→ retry（换一条新任务），
// 每节最多 NOTE_RETRY_MAX 次（`meta.note_retries` 计数）；用完了照旧 dedupe，回那条 failed。
export const NOTE_RETRY_MAX = 2;
export function endDecision(meta, job, { lines_total, level } = {}) {
  if (meta.state === "deleted") return { error: "session_deleted" };
  if (level !== undefined && level !== null && level !== "std" && level !== "none") return { error: "bad_body" };
  if (job) {
    if (job.status === "failed" && level === "std" && (Number(meta.note_retries) || 0) < NOTE_RETRY_MAX) {
      return { dedupe: false, retry: true };
    }
    return { dedupe: true, conflict: Number.isFinite(lines_total) && lines_total !== job.lines_total };
  }
  if (level === "none") return { skip: true };
  return { dedupe: false };
}

// 课上「没听懂」标记（2026-12-08）：网页下课时带服务端句号，runner 出笔记时写进 ❓ 那一节。
// undefined / null = 没带（不改账本里已有的）；不是数组 -> bad_body；元素只留 1..1e6 的整数，去重升序，封 MAX_MARKS 条。
export const MAX_MARKS = 500;
export function normalizeMarks(raw) {
  if (raw === undefined || raw === null) return { marks: null };
  if (!Array.isArray(raw)) return { error: "bad_body" };
  const ok = [...new Set(raw.filter((x) => Number.isInteger(x) && x >= 1 && x <= 1e6))].sort((a, b) => a - b);
  return { marks: ok.slice(0, MAX_MARKS) };
}

// 课上同步标记（F2，2026-12-15）：PUT /v1/web/session/:id/marks 每次带**全量**，整份覆盖 —— 网页防抖约 3 s 发一次、
// 页面隐藏补一次，重放同一份不写 storage（幂等）。只收 live 的课：下课时 /end 带的那份是最终版，
// 下课后才到的迟到请求回 session_ended，不许改它（runner 出笔记读的就是账本这份）。
// 返回 {error} 或 {meta, changed, marks}；不做 I/O。
export function marksUpdate(meta, raw) {
  if (meta.state === "deleted") return { error: "session_deleted" };
  if (meta.state !== "live") return { error: "session_ended" };
  if (raw === undefined || raw === null) return { error: "bad_body" };   // 全量接口：不带 = 请求坏了，不当「清空」
  const mk = normalizeMarks(raw);
  if (mk.error) return mk;
  const prev = Array.isArray(meta.marks) ? meta.marks : [];
  const same = prev.length === mk.marks.length && prev.every((x, i) => x === mk.marks[i]);
  return { meta: same ? meta : { ...meta, marks: mk.marks }, changed: !same, marks: mk.marks };
}

// 本机会话号（网页开课时造：`web-YYYYMMDD-HHMMSS-xxxxxx`）。开课的 Idempotency-Key 就是它，
// #open 把它当 `client_sid` 记进账本（F2），列表 / 单节读回去 —— 换浏览器、清了本机映射也能把两边对上。
// ⚠️ 与 web/src/lib/store/session-id.ts 的 LOCAL_SID 是同一条，test-web-session 逐字比对着；
//    形状不对（老网页的 UUID 键、别的客户端）一律不记，不拿随便什么串当会话号。
export const LOCAL_SID_RE = /^web-\d{8}-\d{6}-[0-9a-f]{6}$/;
export const clientSidOf = (idem) => (LOCAL_SID_RE.test(String(idem ?? "")) ? String(idem) : "");

// 任务状态同步（W22，契约 CONTRACT-runner-20261120.md §2）：全局 RunnerHub 在 complete / 变 failed 时
// 回写每码账本。只改列出的这几个字段，别的一个都不动（queued_at / lines_total 不许被覆盖）；
// job_id 不符（这枚码下没有这条任务）-> 409。不做 I/O，返回新 job 或 {error}。
export const JOB_STATUS = new Set(["queued", "running", "done", "failed"]);
export function jobUpdate(job, { job_id, status, attempt, objects, reason } = {}) {
  if (!job) return { error: "not_found" };
  if (job.job_id !== job_id) return { error: "job_mismatch" };
  if (!JOB_STATUS.has(status)) return { error: "bad_body", detail: "status" };
  const next = { ...job, status };
  if (Number.isInteger(attempt)) next.attempts = attempt;
  if (objects !== undefined) next.objects = Array.isArray(objects) ? objects : null;
  if (reason !== undefined) next.reason = typeof reason === "string" ? reason : null;
  return { job: next };
}

// ---- 按内容认课（2026-12-08，docs/PLAN-web-course-match-20261208.md P2）----
// 签名 / 课元数据 / 否定表的形状判据全在这里；DO 壳只做 I/O。阈值与 P0 对齐：
// lib 侧只发 ≤ 80 条（SIG_MAX），这里容忍到 SIG_TERMS_MAX；体积由 handler 用真字节数判（SIG_BODY_MAX）。
export const SIG_TERMS_MAX = 200;
export const SIG_TERM_MAX = 64;
export const SIG_BODY_MAX = 16 * 1024;
export const SIG_LIST_LIMIT = 50;        // GET /v1/web/sigs 最多回几节（与 MAX_LIST_LIMIT 同值但各管各的）
export const SUGGEST_MAX = 3;            // course_suggest 候选课数（产品：2–3 个）
export const LECTURE_MAX = 40;           // 讲次副标题长度护栏
export const NEG_MAX_PER_SESSION = 64;    // 每节否定对上限（护栏，不是产品预期值）

// 节签名：{术语: idf}。术语 1–64 字无控制字符；权重是有限正数。空签名也收（没命中池词的节）。
export function checkSig(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return { error: "bad_body" };
  const keys = Object.keys(raw);
  if (keys.length > SIG_TERMS_MAX) return { error: "too_large" };
  for (const k of keys) {
    if (typeof k !== "string" || k.length < 1 || k.length > SIG_TERM_MAX || CONTROL_TEST.test(k)) return { error: "bad_body" };
    const v = raw[k];
    if (typeof v !== "number" || !Number.isFinite(v) || v <= 0) return { error: "bad_body" };
  }
  return { sig: { ...raw } };
}

// 课后课元数据：{course_suggest?, lecture?}——至少带一个字段，否则这次 PUT 什么都不是。
// 只收给出的字段（合并进已有那一份），设过的不会被后来的省略抹掉。
export function checkCourseMeta(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return { error: "bad_body" };
  const out = {};
  if (raw.course_suggest !== undefined) {
    if (!Array.isArray(raw.course_suggest) || raw.course_suggest.length > SUGGEST_MAX) {
      return { error: "bad_body", detail: "course_suggest" };
    }
    const cs = [];
    for (const c of raw.course_suggest) {
      const n = normalizeCourse(c);
      if (n === null) return { error: "bad_body", detail: "course_suggest" };
      cs.push(n);
    }
    out.course_suggest = cs;
  }
  if (raw.lecture !== undefined) {
    const l = String(raw.lecture).replace(CONTROL, "").trim();
    if (l.length < 1 || l.length > LECTURE_MAX) return { error: "bad_body", detail: "lecture" };
    out.lecture = l;
  }
  if (Object.keys(out).length === 0) return { error: "bad_body", detail: "empty" };
  return { meta: out };
}

// 否定表存储键：`neg:<session_id>:<course>`。course 与课名同一套归一（1–80 字、无控制字符）。
export function courseNegKey(session_id, rawCourse) {
  const course = normalizeCourse(rawCourse);
  if (course === null) return { error: "bad_body", detail: "course" };
  return { key: `neg:${session_id}:${course}`, course };
}
