// Durable Object 壳 `WebSessions`：**每个通行码一个实例**（idFromName(codeHash16)，明文码不当名字）。
// 账本元数据 / seq 水位 / 任务队列表存 DO storage；逐句正文按批写 R2（绑定 `WEB_DATA`）。
// 路由全是内部接口（只有 handler.js 转发进来，鉴权在上面那层 —— DO 自己谁都信，别从别处暴露）：
//   POST /open   {hash, course, started_at, tz, install, idem}
//   PUT  /lines  {session_id, lines}                         -> 只写 final（draft 留在浏览器）
//   POST /end    {session_id, ended_at, lines_total, level}   -> 只入队（status=queued），不跑笔记
//   POST /marks  {session_id, marks}                          -> 课上标记全量覆盖（F2；只收 live，同一份不写）
//   POST /rename {session_id, course}                         -> 课后改课名（W18），账本只改 course 一个字段
//   GET  /state?session_id=…   /  GET /list?limit=&before=
//   GET  /recap                                                     -> 同课会话列表（findRecap 用）
//   GET  /recent                                                    -> 最近 50 节的账本投影（跨课一些事儿用，2026-12-09）
//   GET  /sigs                                                    -> 有签名的最近 50 节（按内容认课，2026-12-08）
//   POST /sig    {session_id, sig}                                  -> 存这节的签名（幂等覆盖，≤ 16 KiB 在 handler 判）
//   POST /cmeta  {session_id, course_suggest?, lecture?} -> 课元数据，只改给出的字段
//   POST /neg    {session_id, course}                               -> 否定对（这节不是这门课）追加
//   POST /delete {hash}                                       -> 先删账本（标 deleted），再按前缀删 R2
//   POST /job_update {session_id, job_id, status, attempt, objects?, reason?}（W22）
//      —— RunnerHub 回写任务终态；只改这几个字段，#state 里的 note.state 随之变（规则在 core 的 jobUpdate）
// 规则全在 web-session-core.js（幂等 / confirmed_seq / seq_too_far / 批大小 / 状态机），这里只做 I/O。
// ⚠️ 30 天生命周期配在桶上（`wrangler r2 bucket lifecycle add …`），代码里不删 —— 未部署。
import {
  SessionLedger, endDecision, NOTE_RETRY_MAX, jobUpdate, newSession, newId, normalizeMarks, marksUpdate, clientSidOf, renameCourse, DEFAULT_LIST_LIMIT, MAX_LIST_LIMIT, looseCourseKey,
  checkSig, checkCourseMeta, courseNegKey, SIG_LIST_LIMIT, NEG_MAX_PER_SESSION,
} from "./web-session-core.js";

// ⚠️ **动态** import 而不是静态：本文件的测试（test-web-session.mjs）要直接 new 这个类、喂内存 storage
// 与内存 R2，而 `cloudflare:workers` 在 Node 里解析不了（ERR_UNSUPPORTED_ESM_URL_SCHEME）。
// wrangler 打包时这一段照常解析成内置模块；Node 下退化成普通 class（只用到 ctx.storage 与 env）。
let DurableObjectBase = class {};
try {
  ({ DurableObject: DurableObjectBase } = await import("cloudflare:workers"));
} catch { /* Node 测试：没这个内置模块 */ }

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });
const DAY_MS = 86400000;

// /recap 最多回几节课（也 = Worker 找 recap.json 最多 get 几次）：子请求预算友好，
// 超过 = 这门课 50 节内都没有回顾，再翻也没意义。
const RECAP_SCAN_MAX = 50;

// R2 10058 = 同一对象并发写过快。只对它重试；别的错照旧抛。
const R2_SAME_OBJECT = /\(10058\)/;
const R2_RETRY_MS = [250, 1000];
async function putRetry(bucket, key, body, sleep = (ms) => new Promise((r) => setTimeout(r, ms))) {
  for (let i = 0; ; i++) {
    try {
      return await bucket.put(key, body, { httpMetadata: { contentType: "application/x-ndjson" } });
    } catch (e) {
      if (i >= R2_RETRY_MS.length || !R2_SAME_OBJECT.test(String(e?.message || e))) throw e;
      await sleep(R2_RETRY_MS[i]);
    }
  }
}
const TOMBSTONE_READ_MS = 12 * 3600000;   // 12 h 内回 tombstone，之后一律 410（契约 §3.4、§6.3）

export class WebSessions extends DurableObjectBase {
  constructor(ctx, env) {
    super(ctx, env);
    // 显式存一份：真 DO 的基类会设 this.env / this.ctx，Node 下的替身类不会（见文件头那段）——
    // 两边都写一次比依赖基类行为稳。
    this.ctx = ctx;
    this.env = env;
    this.storage = ctx.storage;
  }

  async fetch(request) {
    const url = new URL(request.url);
    let body = {};
    if (request.method !== "GET") {
      try { body = await request.json(); } catch { return json({ error: "bad_body" }, 400); }
    }
    switch (url.pathname) {
      case "/open": return this.#open(body);
      case "/lines": return this.#lines(body);
      case "/end": return this.#end(body);
      case "/marks": return this.#marks(body);
      case "/rename": return this.#rename(body);
      case "/state": return this.#state(url.searchParams.get("session_id"));
      case "/list": return this.#list(url.searchParams);
      case "/recap": return this.#recapList(url.searchParams);
      case "/recent": return this.#recent();
      case "/sig": return this.#sig(body);
      case "/sigs": return this.#sigs();
      case "/cmeta": return this.#cmeta(body);
      case "/neg": return this.#neg(body);
      case "/job_update": return this.#jobUpdate(body);
      case "/delete": return this.#delete(body);
      default: return json({ error: "not_found" }, 404);
    }
  }

  async #open({ hash, course, started_at, tz, install, idem }) {
    // 幂等键 24 h 内回同一节课（契约 §3.1）；过期的 key 顺手清掉，别一直留着。
    if (idem) {
      const hit = await this.storage.get(`idem:${idem}`);
      if (hit && Date.now() - hit.at < DAY_MS && await this.storage.get(`meta:${hit.sid}`)) {
        return json({ session_id: hit.sid, dedupe: true }, 200);
      }
      await this.storage.delete(`idem:${idem}`);
    }
    const session_id = newId("s_");
    const meta = { ...newSession({ session_id, course, now: started_at || new Date().toISOString(), tz, install }), hash: String(hash || "") };
    // F2：幂等键是本机会话号时记进账本（形状不对就不记）；只在新建时写，之后不改
    const client_sid = clientSidOf(idem);
    if (client_sid) meta.client_sid = client_sid;
    await this.storage.put(`meta:${session_id}`, meta);
    if (idem) await this.storage.put(`idem:${idem}`, { sid: session_id, at: Date.now() });
    return json({ session_id, created_at: meta.created_at }, 201);
  }

  async #lines({ session_id, lines }) {
    const meta = await this.storage.get(`meta:${session_id}`);
    if (!meta) return this.#gone();
    const known = new Map();
    for (const [k, v] of await this.storage.list({ prefix: `seq:${session_id}:` })) {
      known.set(Number(k.slice(k.lastIndexOf(":") + 1)), v);
    }
    const led = new SessionLedger(meta, known);
    const res = led.append(lines);
    // 账本拒收时一个字节都不写（含 R2）。
    if (res.error) return json({ error: res.error }, res.error === "session_deleted" ? 410 : 409);
    if (led.write.length) await this.#putBatch(meta, led.write);
    for (const [seq, state] of led.changed) await this.storage.put(`seq:${session_id}:${seq}`, state);
    await this.storage.put(`meta:${session_id}`, led.meta);
    return json(res);
  }

  // 一批 final 存成一个对象，键里带**起始 seq**：同一批重放落在同一个键，覆盖而不是堆垃圾。
  async #putBatch(meta, rows) {
    const sorted = [...rows].sort((a, b) => a.seq - b.seq);
    const nd = sorted
      .map((l) => JSON.stringify({ seq: l.seq, t: l.t ?? 0, en: l.en, zh: l.zh, src: l.src || "asr" }))
      .join("\n") + "\n";
    const key = `web/${meta.hash}/sessions/${meta.session_id}/lines-${sorted[0].seq}.json`;
    // 同一键在本实例里串行写：R2 对同一对象并发写回 10058（2026-11-20 01:21:23 UTC，同批重放 95 个 PUT
    // 撞上 → Worker 抛异常记 500）。一个通行码只有一个 DO 实例，这条队列看得见这个码的全部写。
    // 跨实例（极少：DO 迁移瞬间）仍可能撞，所以 10058 再退避重试两次（250 ms → 1 s）。
    const prev = this.#r2q.get(key) || Promise.resolve();
    const run = prev.catch(() => {}).then(() => putRetry(this.env.WEB_DATA, key, nd));
    this.#r2q.set(key, run);
    try { await run; } finally { if (this.#r2q.get(key) === run) this.#r2q.delete(key); }
  }

  #r2q = new Map();   // R2 键 → 正在写的那个 promise（同键串行）

  async #end({ session_id, ended_at, lines_total, level, idle, marks: rawMarks }) {
    const meta = await this.storage.get(`meta:${session_id}`);
    if (!meta) return this.#gone();
    const job = await this.storage.get(`job:${session_id}`);
    // idle = cron 发现这课 3 h 没新句子（关页没下课）。只处理还在 live 的；已下课 / 已删的不动。
    // 一句都没有 -> 只标已结束、不建笔记任务（空壳课不值得跑笔记）。
    if (idle) {
      if (meta.state !== "live") return json({ skipped: true, state: meta.state }, 200);
      if (!meta.lines_total) {
        await this.storage.put(`meta:${session_id}`, { ...meta, state: "ended", ended_at: ended_at || new Date().toISOString(), abandoned: true });
        return json({ abandoned: true }, 200);
      }
    }
    const d = endDecision(meta, job, { lines_total, level });
    if (d.error) return json({ error: d.error }, d.error === "session_deleted" ? 410 : 400);
    const mk = normalizeMarks(rawMarks);
    if (mk.error) return json({ error: mk.error }, 400);
    // 只在建任务 / 只收尾这两条路记标记（dedupe 时任务已在排，不改）；没带就保留账本里原来的
    const withMarks = (m) => (mk.marks === null ? m : { ...m, marks: mk.marks });
    // 一节课只对应一条任务：job:<session_id> 写一次，之后重复 /end 走 dedupe（不产生第二份笔记）。
    if (d.dedupe) {
      return json({ job_id: job.job_id, status: job.status, dedupe: true, conflict: d.conflict }, 200);
    }
    const ended = ended_at || new Date().toISOString();
    if (d.skip) {
      // 不要笔记：只标已下课（重复 none 不改第一次的下课时间）
      if (meta.state === "live") await this.storage.put(`meta:${session_id}`, withMarks({ ...meta, state: "ended", ended_at: ended, note_skipped: true }));
      else if (mk.marks !== null) await this.storage.put(`meta:${session_id}`, withMarks(meta));
      return json({ job_id: "", status: "skipped", dedupe: false }, 200);
    }
    const task = {
      job_id: newId("j_"), session_id, kind: "note", status: "queued", attempts: 0,
      lines_total: Number.isFinite(lines_total) ? lines_total : meta.lines_total,
      queued_at: ended,
    };
    await this.storage.put(`job:${session_id}`, task);
    // 先选了不要、后来在课后页补要：下课时间沿用第一次的；live 表那时已删，课名 / 时区随回包交给 hub 入队
    const endedAt = meta.state === "ended" && meta.ended_at ? meta.ended_at : ended;
    const { note_skipped: _skipped, ...rest } = meta;
    const retries = (Number(meta.note_retries) || 0) + (d.retry ? 1 : 0);   // 「再试一次」用了几次（P2a，上限在 core）
    await this.storage.put(`meta:${session_id}`, withMarks({
      ...rest, state: "ended", ended_at: endedAt, job_id: task.job_id, ...(retries ? { note_retries: retries } : {}),
    }));
    return json({
      job_id: task.job_id, status: task.status, dedupe: false,
      fallback: { course: meta.course, tz: meta.tz, started_at: meta.created_at, ended_at: endedAt },
    }, 202);
  }

  // 课上标记（F2）：规则全在 core.marksUpdate；不存在 / 已删同 GET 的判据。同一份不写 storage。
  async #marks({ session_id, marks }) {
    const meta = await this.storage.get(`meta:${session_id}`);
    if (!meta) return this.#gone();
    const r = marksUpdate(meta, marks);
    if (r.error) return json({ error: r.error }, r.error === "session_deleted" ? 410 : r.error === "session_ended" ? 409 : 400);
    if (r.changed) await this.storage.put(`meta:${session_id}`, r.meta);
    return json({ session_id, marks: r.marks.length, dedupe: !r.changed });
  }

  // 改名：不存在 / 不属于这枚码 → 404；已删 → 410（同 GET 的 #gone）；body 不合法 → 400。
  // 幂等：同名再改回 200（写回同一份 meta 也只会发生一次实质变化）。
  async #rename({ session_id, course }) {
    const meta = await this.storage.get(`meta:${session_id}`);
    if (!meta) return this.#gone();
    const r = renameCourse(meta, course);
    if (r.error) {
      const status = r.error === "session_deleted" ? 410 : r.error === "not_found" ? 404 : 400;
      return json({ error: r.error, detail: r.detail }, status);
    }
    // 同名不写 storage：一次 rename 要么什么都不动，要么只动 course。
    if (r.meta.course !== meta.course) await this.storage.put(`meta:${session_id}`, r.meta);
    return json({ session_id, course: r.meta.course });
  }

  async #state(session_id) {
    const meta = await this.storage.get(`meta:${session_id}`);
    if (!meta) return this.#gone();
    const job = await this.storage.get(`job:${session_id}`);
    return json({
      session_id: meta.session_id, course: meta.course, state: meta.state,
      created_at: meta.created_at, ended_at: meta.ended_at, lines_confirmed: meta.confirmed_seq,
      // queued / running 时 note_md 为 null（前端要显示「排队中」，M6）；笔记本身由 runner 写，W12 不做。
      // P2a（12-17）：retries_left = 课后页「再试一次」还能点几次（0 就不给按钮）；queued_at = 这条任务什么时候排上的（页上「已等 N 分钟」）
      note: job ? {
        job_id: job.job_id, state: job.status, attempt: job.attempts || 0,
        retries_left: Math.max(0, NOTE_RETRY_MAX - (Number(meta.note_retries) || 0)), queued_at: job.queued_at || null,
      } : null,
      note_skipped: !job && !!meta.note_skipped,
      marks: Array.isArray(meta.marks) ? meta.marks : [],
      client_sid: meta.client_sid || "",
    });
  }

  // W22：全局 RunnerHub 回写任务状态（done / failed / 回 queued）。会话不在 / 已删 -> 同 GET 的判据；
  // job 不在 -> 404；job_id 不是这节课那条任务 -> 409（谁也不能拿别节课的 job_id 改这条账）。
  async #jobUpdate({ session_id, job_id, status, attempt, objects, reason }) {
    const meta = await this.storage.get(`meta:${session_id}`);
    if (!meta) return this.#gone();
    const job = await this.storage.get(`job:${session_id}`);
    const r = jobUpdate(job, { job_id, status, attempt, objects, reason });
    if (r.error) {
      return json({ error: r.error, ...(r.detail ? { detail: r.detail } : {}) },
        r.error === "not_found" ? 404 : r.error === "job_mismatch" ? 409 : 400);
    }
    await this.storage.put(`job:${session_id}`, r.job);
    return json({ ok: true });
  }

  // 删过之后：12 h 内回 tombstone 时间（前端能解释「刚删的」），之后一律 410。
  async #gone() {
    const t = await this.storage.get("tombstone");
    if (!t) return json({ error: "not_found" }, 404);
    if (Date.now() - t.at > TOMBSTONE_READ_MS) return json({ error: "session_deleted" }, 410);
    return json({ error: "session_deleted", tombstone: new Date(t.at).toISOString() }, 410);
  }

  async #list(params) {
    const raw = Number(params.get("limit"));
    const limit = Number.isFinite(raw) && raw > 0 ? Math.min(raw, MAX_LIST_LIMIT) : DEFAULT_LIST_LIMIT;
    const before = params.get("before") || "";
    const metas = [...(await this.storage.list({ prefix: "meta:" })).values()]
      .filter(Boolean)
      .sort((a, b) => (String(a.created_at) < String(b.created_at) ? 1 : -1));
    // `before` 是**上一页最后那节的 session_id**：从它之后接着取（契约 §3.5）。
    const from = before ? metas.findIndex((m) => m.session_id === before) + 1 : 0;
    const page = metas.slice(from, from + limit);
    const out = [];
    for (const m of page) {
      const job = await this.storage.get(`job:${m.session_id}`);
      // 课后课元数据（2026-12-10）：跳过起名时存的候选课（笔记库「一键归到 X」用）+ 第几讲；没有就 [] / ""。
      const cm = (await this.storage.get(`cmeta:${m.session_id}`)) || {};
      out.push({
        session_id: m.session_id, course: m.course, state: m.state,
        created_at: m.created_at, lines_confirmed: m.confirmed_seq,
        note: job ? { job_id: job.job_id, state: job.status } : null,
        course_suggest: Array.isArray(cm.course_suggest) ? cm.course_suggest : [],
        lecture: typeof cm.lecture === "string" ? cm.lecture : "",
        client_sid: m.client_sid || "",   // F2：开课那台浏览器的本机会话号；老课 / 别的客户端开的 = ""
      });
    }
    const more = from + limit < metas.length;
    return json({ sessions: out, next_before: more ? page.at(-1).session_id : null });
  }

  // 同课名会话列表（2026-12-08 课前回顾，GET /v1/web/recap 与 runner context 共用）：
  // 去空白不分大小写比对课名，按开课时间倒序；exclude = 排除某节课（context 找「上一节」时传当前节）。
  // 只回元数据 —— 有没有 recap.json 由 Worker 去 R2 看（每节一次 get，取回前 RECAP_SCAN_MAX 个封顶）。
  async #recapList(params) {
    const key = looseCourseKey(params.get("course") || "");
    const exclude = String(params.get("exclude") || "");
    if (!key) return json({ sessions: [] });
    const metas = [...(await this.storage.list({ prefix: "meta:" }))].filter(Boolean)
      .filter(([, m]) => m.session_id !== exclude && looseCourseKey(m.course) === key)
      .map(([, m]) => m)
      .sort((a, b) => (String(a.created_at) < String(b.created_at) ? 1 : -1))
      .slice(0, RECAP_SCAN_MAX);
    return json({ sessions: metas.map((m) => ({ session_id: m.session_id, course: m.course, created_at: m.created_at })) });
  }

  // 最近 RECAP_SCAN_MAX 节的账本投影（2026-12-09 跨课「一些事儿」列表用）：开课倒序，只回列表要的字段
  // —— course 是账本当前值（改过名用新名）；tz 拿去算开课日（会话时区）。别的用途别加字段，另开一条。
  async #recent() {
    const metas = [...(await this.storage.list({ prefix: "meta:" })).values()]
      .filter(Boolean)
      .sort((a, b) => (String(a.created_at) < String(b.created_at) ? 1 : -1))
      .slice(0, RECAP_SCAN_MAX);
    return json({ sessions: metas.map((m) => ({
      session_id: m.session_id, course: m.course, created_at: m.created_at, tz: m.tz || "",
    })) });
  }

  // ---- 按内容认课（2026-12-08，P2）：签名 / 课元数据 / 否定表，全存 DO storage，不碰 R2 ----

  // PUT /v1/web/session/:id/sig：幂等覆盖同一节的签名；不存在 / 已删同 GET 的判据。
  async #sig({ session_id, sig }) {
    const meta = await this.storage.get(`meta:${session_id}`);
    if (!meta) return this.#gone();
    const r = checkSig(sig);
    if (r.error) return json({ error: r.error, ...(r.detail ? { detail: r.detail } : {}) }, r.error === "too_large" ? 413 : 400);
    await this.storage.put(`sig:${session_id}`, { sig: r.sig });
    return json({ session_id, terms: Object.keys(r.sig).length });
  }

  // GET /v1/web/sigs：有签名的节按开课时间倒序，最多 SIG_LIST_LIMIT 节；
  // course 取自账本，签名原样回（页面拿去逐节算相似度 + 三档判定）。
  // 2026-12-09：否定表随这包一起回（本码全部）—— 否定对本来就在同一个 DO 里，不单独开 GET；
  // 浏览器只拿本节那一组，别节的留着没坏处（每节 ≤ NEG_MAX_PER_SESSION 对，毫秒级）。
  async #sigs() {
    const withSig = new Set([...(await this.storage.list({ prefix: "sig:" })).keys()].map((k) => k.slice(4)));
    const metas = [...(await this.storage.list({ prefix: "meta:" })).values()]
      .filter(Boolean)
      .filter((m) => withSig.has(m.session_id))
      .sort((a, b) => (String(a.created_at) < String(b.created_at) ? 1 : -1))
      .slice(0, SIG_LIST_LIMIT);
    const out = [];
    for (const m of metas) {
      const sig = (await this.storage.get(`sig:${m.session_id}`))?.sig ?? {};
      out.push({ session_id: m.session_id, course: m.course, sig });
    }
    const negatives = {};
    for (const k of (await this.storage.list({ prefix: "neg:" })).keys()) {
      // 键 neg:<sid>:<course>；sid 固定 14 字（s_ + 12 hex），课名含冒号也不受影响（位置切分）
      (negatives[k.slice(4, 18)] ??= []).push(k.slice(19));
    }
    for (const sid of Object.keys(negatives)) negatives[sid].sort();   // 显式排：不赌 storage list 的键序
    return json({ sigs: out, negatives });
  }

  // PUT /v1/web/session/:id/course-meta：只改给出的字段，合并进已有那一份（设过的不会被后面的省略抹掉）。
  async #cmeta(body) {
    const meta = await this.storage.get(`meta:${body?.session_id}`);
    if (!meta) return this.#gone();
    const r = checkCourseMeta(body);
    if (r.error) return json({ error: r.error, detail: r.detail }, 400);
    const cur = (await this.storage.get(`cmeta:${meta.session_id}`)) || {};
    const next = { ...cur, ...r.meta };
    await this.storage.put(`cmeta:${meta.session_id}`, next);
    return json({ session_id: meta.session_id, ...next });
  }

  // PUT /v1/web/course-neg：否定对（这节不是这门课）追加；同对再发不重复写。上限 NEG_MAX_PER_SESSION 护栏。
  async #neg({ session_id, course }) {
    const meta = await this.storage.get(`meta:${session_id}`);
    if (!meta) return this.#gone();
    const r = courseNegKey(session_id, course);
    if (r.error) return json({ error: r.error, detail: r.detail }, 400);
    if (await this.storage.get(r.key)) return json({ ok: true, dedupe: true });
    const n = (await this.storage.list({ prefix: `neg:${session_id}:` })).size;
    if (n >= NEG_MAX_PER_SESSION) return json({ error: "neg_limit" }, 409);
    await this.storage.put(r.key, { at: new Date().toISOString() });
    return json({ ok: true, course: r.course });
  }

  // 先账本后对象（契约 §6.3）：先把元数据 / seq 水位 / 任务删掉并落 tombstone —— 之后 lines 一律 410，
  // 不会「删了又被写回来」；再按前缀把 R2 删干净。R2 失败回 502（**不回 200**）。
  async #delete({ hash }) {
    const metas = [...(await this.storage.list({ prefix: "meta:" })).keys()];
    const jobs = [...(await this.storage.list({ prefix: "job:" })).keys()];
    const seqs = [...(await this.storage.list({ prefix: "seq:" })).keys()];
    const ids = [...(await this.storage.list({ prefix: "idem:" })).keys()];
    // 认课那三族（2026-12-08）：签名 / 课元数据 / 否定表也全在这枚码的 DO 里，一并删 ——
    // 「删了不再长回来」对它们同样成立（DELETE 后 GET /v1/web/sigs 应当为空，测试钉着）。
    const sigs = [...(await this.storage.list({ prefix: "sig:" })).keys()];
    const cmetas = [...(await this.storage.list({ prefix: "cmeta:" })).keys()];
    const negs = [...(await this.storage.list({ prefix: "neg:" })).keys()];
    // DO 的多键 delete 一次最多 128 个，超了直接抛（OCR D2）—— 一节课的 seq: 就有几百个，分片删
    const all = [...metas, ...jobs, ...seqs, ...ids, ...sigs, ...cmetas, ...negs, "tombstone"];
    for (let i = 0; i < all.length; i += 128) await this.storage.delete(all.slice(i, i + 128));
    await this.storage.put("tombstone", { at: Date.now() });
    try {
      const objects = await this.#purge(`web/${String(hash || "")}/`);
      return json({ deleted: { sessions: metas.length, jobs: jobs.length, objects } });
    } catch {
      return json({ error: "upstream" }, 502);
    }
  }

  // 分页删（1000/批）。⚠️ 删完再 list 会前移，所以每批都从 cursor=undefined 重新列一页
  // （不靠上一批的 cursor —— 那会跳对象）。
  async #purge(prefix) {
    let n = 0;
    for (;;) {
      const page = await this.env.WEB_DATA.list({ prefix, limit: 1000 });
      if (!page.objects?.length) return n;
      await this.env.WEB_DATA.delete(page.objects.map((o) => o.key));
      n += page.objects.length;
    }
  }
}
