// 课前回顾 + 一些事儿的服务端共用件（docs/PLAN-web-recap-duties-20261208.md）。
// 对外：findRecap（同码同课名最近一节的 recap.json；runner context 与 GET /v1/web/recap 同一条找法）、
//       contextDuties（summary.json 的 duties + duties.json 的决定 → 每条带 decision）、
//       attachSessionTitles（GET /v1/web/sessions 每条加 title = summary 第一章标题）、
//       dutiesListRoute（GET /v1/web/duties 跨课「一些事儿」列表，按决定过滤）。
// R2 键：web/<hash>/sessions/<sid>/recap.json（runner 收尾写）、…/duties.json（网页「记下 / 忽略」按 id 合并）。
// 全 fail-soft：找不到 / R2 坏 → null / []，绝不拦笔记任务或开课页。
// ⚠️ DELETE /v1/web/data 按前缀 web/<hash>/ 删 —— 这两个对象天然在覆盖范围里（测试钉住）。
import { looseCourseKey } from "./web-session-core.js";

export const recapKey = (hash, sid) => `web/${hash}/sessions/${sid}/recap.json`;
export const dutiesKey = (hash, sid) => `web/${hash}/sessions/${sid}/duties.json`;

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });
const err = (code, status, detail) => json(detail ? { error: code, detail } : { error: code }, status);

/** body 上限（字节）：决定只有 id / action 两个字，64 KiB 是故意给宽的闸门 */
const DUTIES_BODY_MAX = 64 * 1024;
/** duties.json 里 id 的形状 = summary 那头定的 sha1 前 12 位 */
const DUTY_ID_RE = /^[0-9a-f]{12}$/;

/** 合法日历日 YYYY-MM-DD（真实日历校验：2026-02-30 这种不认）。 */
export function validDutyDate(s) {
  if (typeof s !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
  const [y, m, d] = s.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

export const RECAP_KINDS = ["duties_put", "recap_get", "duties_list"];

/** `/v1/web/session/:id/duties` 与 `/v1/web/recap` 与 `/v1/web/duties` 的方法 + 路径 → kind（不对 → null，上层回 404）。 */
export function matchRecapPath(method, path) {
  let m = path.match(/^\/v1\/web\/session\/(s_[0-9a-f]{12})\/duties$/);
  if (m) return method === "PUT" ? { kind: "duties_put", id: m[1] } : null;
  if (path === "/v1/web/duties") return method === "GET" ? { kind: "duties_list" } : null;
  return path === "/v1/web/recap" && method === "GET" ? { kind: "recap_get" } : null;
}

/**
 * 同码同课名（去空白不分大小写）、排除 exclude、开课倒序最近一节**有** recap.json 的。
 * 回 `{session_id, date, recap}`；没有 / 课名为空 / R2 坏 → null。date 取 recap 数据自己的 date。
 */
export async function findRecap(env, hash, course, { exclude = "" } = {}) {
  if (!env.WEB_SESSIONS || !env.WEB_DATA) return null;
  if (!looseCourseKey(course)) return null;
  const stub = env.WEB_SESSIONS.get(env.WEB_SESSIONS.idFromName(hash));
  let r = null;
  try {
    r = await stub.fetch(new Request(
      `https://web-sessions/recap?course=${encodeURIComponent(course)}&exclude=${encodeURIComponent(exclude)}`));
  } catch { return null; }
  if (!r || r.status !== 200) return null;
  const { sessions } = await r.json().catch(() => ({ sessions: [] }));
  for (const s of Array.isArray(sessions) ? sessions : []) {
    const sid = String(s?.session_id || "");
    if (!sid) continue;
    let obj = null;
    try { obj = await env.WEB_DATA.get(recapKey(hash, sid)); } catch { continue; }
    if (!obj) continue;                     // 这节没回顾，看下一节
    let rec = null;
    try { rec = JSON.parse(await obj.text()); } catch { continue; }
    if (!rec || typeof rec !== "object" || Array.isArray(rec)) continue;
    return { session_id: sid, date: String(rec.date || ""), recap: rec };
  }
  return null;
}

// ---- 浏览器路由（鉴权 / 查码在 handler.webRoute 已过，这里只认形状）--------------------

/** PUT /v1/web/session/:id/duties —— 用户对一条一些事儿的决定：{id, action:"keep"|"ignore", date?}。
 * id 必须在本节 summary 的 duties 里（否则 404 —— 别人猜不到 id，也不许给别的课写决定）；
 * 可选 date（只有 keep 能带，「改成 12 月 14 日」那个按钮用）：必须真实日历上的 YYYY-MM-DD，
 * 否则 400 bad_body detail "date"；ignore 带 date → 400。按 id 合并写 duties.json
 * （后写覆盖，幂等）：{action, at, date?} —— date 只在带时写入。 */
export async function dutiesPutRoute(request, env, hash, sid) {
  if (!env.WEB_DATA) return err("upstream", 503, "web_data");
  const len = Number(request.headers.get("content-length"));
  if (len > DUTIES_BODY_MAX) return err("too_large", 413);
  const text = await request.text().catch(() => "");
  if (new TextEncoder().encode(text).byteLength > DUTIES_BODY_MAX) return err("too_large", 413);
  let b = null;
  try { b = text ? JSON.parse(text) : {}; } catch { return err("bad_body", 400, "json"); }
  const id = typeof b?.id === "string" ? b.id.trim() : "";
  const action = b?.action;
  if (!DUTY_ID_RE.test(id)) return err("bad_body", 400, "id");
  if (action !== "keep" && action !== "ignore") return err("bad_body", 400, "action");
  // 可选 date：undefined / null / "" 当没带；只有 keep 能带；真实日历校验
  let date = "";
  if (b?.date !== undefined && b?.date !== null && b?.date !== "") {
    if (action !== "keep") return err("bad_body", 400, "date");   // ignore 不许改日期
    date = String(b.date).trim();
    if (!validDutyDate(date)) return err("bad_body", 400, "date"); // 2026-02-30 这种不认
  }

  // id 必须在本节 summary 的 duties 里：还没出 summary / id 不在这节课 → 404（没拿漏后台面）
  const sum = await env.WEB_DATA.get(`web/${hash}/sessions/${sid}/summary.json`);
  if (!sum) return err("not_found", 404);
  let duties = null;
  try { duties = JSON.parse(await sum.text())?.duties; } catch { /* 下面判 */ }
  if (!Array.isArray(duties) || !duties.some((d) => d && typeof d === "object" && String(d.id || "") === id)) {
    return err("not_found", 404);
  }

  // 按 id 合并（后写覆盖）：duties.json = { "<id>": {action, at, date?} }
  const key = dutiesKey(hash, sid);
  let decisions = {};
  const cur = await env.WEB_DATA.get(key);
  if (cur) {
    try {
      const v = JSON.parse(await cur.text());
      if (v && typeof v === "object" && !Array.isArray(v)) decisions = v;
    } catch { /* 坏了就重建 */ }
  }
  const rec = { action, at: new Date().toISOString() };
  if (date) rec.date = date;                    // 只在带时写入（没带保持旧形状）
  decisions[id] = rec;
  await env.WEB_DATA.put(key, JSON.stringify(decisions),
    { httpMetadata: { contentType: "application/json" } });
  return new Response(null, { status: 204 });
}

/** GET /v1/web/recap?course= —— 同课最近一节的回顾（不排除任何一节）；没有 404 not_ready。 */
export async function recapGetRoute(env, hash, url) {
  const course = url.searchParams.get("course") || "";
  const hit = await findRecap(env, hash, course, {});
  if (!hit) return err("not_ready", 404);
  return json(hit);
}

/** webRoute 那一族的分发口：hit.kind 三选一（鉴权已在上层过完）。 */
export async function webRecapRoute(request, env, hit, { hash }) {
  if (hit.kind === "duties_put") return dutiesPutRoute(request, env, hash, hit.id);
  if (hit.kind === "duties_list") return dutiesListRoute(env, hash, new URL(request.url));
  return recapGetRoute(env, hash, new URL(request.url));
}

// ---- 开课台（2026-12-09，规格见任务交回）-----------------------------------------------

/** listSessions 每条最多读几次 R2（summary 第一章标题）：超过的给 ""，不再读。 */
export const TITLE_SCAN_MAX = 50;

/** GET /v1/web/sessions 每条加 `title` = 该节 R2 summary.json 第一章的 title。
 * 只给前 TITLE_SCAN_MAX 节读 R2，其余直接 ""；读失败 / 没 summary / 坏 JSON 都 ""，不报错不阻塞。
 * 就地改 `body.sessions`（handler 那条 relay 前调）。 */
export async function attachSessionTitles(env, hash, body) {
  const sessions = Array.isArray(body?.sessions) ? body.sessions : [];
  const toRead = sessions.slice(0, TITLE_SCAN_MAX);
  for (let i = 0; i < toRead.length; i += 16) {
    await Promise.all(toRead.slice(i, i + 16).map(async (s) => {
      if (!s || typeof s !== "object") return;
      s.title = await summaryChapterTitle(env, hash, s.session_id);
    }));
  }
  for (const s of sessions) if (s && typeof s === "object" && s.title === undefined) s.title = "";
}

async function summaryChapterTitle(env, hash, sid) {
  if (!env.WEB_DATA || !sid) return "";
  try {
    const obj = await env.WEB_DATA.get(`web/${hash}/sessions/${sid}/summary.json`);
    if (!obj) return "";
    const doc = JSON.parse(await obj.text());
    const ch = doc && Array.isArray(doc.chapters) ? doc.chapters[0] : null;
    return ch && typeof ch === "object" ? String(ch.title || "") : "";
  } catch { return ""; }
}

/** 跨课「一些事儿」：扫本码最近几节，取 decision === 参数值（keep / ignore / undecided）。 */
const DUTIES_SCAN_MAX = 50;   // 扫最近几节（DO /recent 的上限）
const DUTIES_LIST_MAX = 200;  // 回条数上限

/** ISO(UTC) → 该会话 tz 的开课日 "YYYY-MM-DD"；认不出 / 坏 tz → ""。 */
const localDay = (iso, tz) => {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return new Intl.DateTimeFormat("en-CA",
      { timeZone: String(tz || "UTC"), year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
  } catch { return ""; }
};

/** GET /v1/web/duties?decision=keep|ignore|undecided（缺省 keep，非法 400）——
 * 最近 DUTIES_SCAN_MAX 节：summary.json 的 duties[] 合成 duties.json 的决定（同 contextDuties）；
 * `course` = 账本当前课名（改过名用新名），`session_date` = 开课日（会话 tz）。
 * 每行带 `alt_date` / `phrase`（老 summary 没有就 ""）；决定里改过 `date`（keep 带的可选 date）
 * 覆盖 summary 的 date，排序也按它算。按 date 升序、没日期垫底、同日按 session_date；
 * 单节读失败跳过；上限 200 条。 */
export async function dutiesListRoute(env, hash, url) {
  if (!env.WEB_DATA || !env.WEB_SESSIONS) return err("upstream", 503, "web_data");
  const decision = url.searchParams.get("decision") || "keep";
  if (decision !== "keep" && decision !== "ignore" && decision !== "undecided") {
    return err("bad_body", 400, "decision");
  }
  let rows = [];
  try {
    const stub = env.WEB_SESSIONS.get(env.WEB_SESSIONS.idFromName(hash));
    const r = await stub.fetch(new Request("https://web-sessions/recent"));
    if (r && r.status === 200) {
      const b = await r.json().catch(() => null);
      if (b && Array.isArray(b.sessions)) rows = b.sessions.slice(0, DUTIES_SCAN_MAX);
    } else await r?.body?.cancel?.().catch?.(() => {});
  } catch { /* 账本读不到 → 空列表，不整体失败 */ }
  const out = [];
  for (let i = 0; i < rows.length; i += 8) {
    await Promise.all(rows.slice(i, i + 8).map(async (s) => {
      const sid = String(s?.session_id || "");
      if (!sid) return;
      let duties = [];
      try {
        const obj = await env.WEB_DATA.get(`web/${hash}/sessions/${sid}/summary.json`);
        if (obj) {
          const doc = JSON.parse(await obj.text());
          if (doc && Array.isArray(doc.duties)) duties = doc.duties;
        }
      } catch { return; }   // 这节读失败跳过，不整体失败
      let decisions = {};
      try {
        const dj = await env.WEB_DATA.get(dutiesKey(hash, sid));
        if (dj) {
          const v = JSON.parse(await dj.text());
          if (v && typeof v === "object" && !Array.isArray(v)) decisions = v;
        }
      } catch { /* 决定读不到 = 全当还没定 */ }
      const course = String(s.course || "");
      const sdate = localDay(s.created_at, s.tz);
      for (const d of duties) {
        if (!d || typeof d !== "object") continue;
        const id = String(d.id || "");
        if (!id) continue;
        const dec = decisions[id];
        const action = dec && typeof dec === "object" ? String(dec.action || "") : "";
        const decided = action === "keep" || action === "ignore" ? action : "";
        if (decided !== decision && !(decision === "undecided" && !decided)) continue;
        // 决定里带了改过的 date（「改成 12 月 14 日」）→ 覆盖 summary 的 date，排序也按它算
        const overridden = dec && typeof dec === "object"
          && typeof dec.date === "string" ? dec.date : "";
        out.push({
          id, type: String(d.type || ""), title: String(d.title || ""),
          quote: String(d.quote || ""), date: overridden || String(d.date || ""),
          alt_date: String(d.alt_date || ""),        // 2026-12-10：备选日期，老 summary 没有就 ""
          phrase: String(d.phrase || ""),             // 2026-12-10：推算依据，老 summary 没有就 ""
          undecided: !!d.undecided, course, session_id: sid, session_date: sdate,
        });
      }
    }));
  }
  out.sort((a, b) => {
    if ((a.date || "") !== (b.date || "")) {
      if (!a.date) return 1;            // 没日期的（undecided / 空）垫底
      if (!b.date) return -1;
      return a.date < b.date ? -1 : 1;
    }
    return (a.session_date || "") <= (b.session_date || "") ? -1 : 1;   // 同日按开课日
  });
  return json({ duties: out.slice(0, DUTIES_LIST_MAX) });
}

/**
 * context 的 duties：该会话 summary.json 里的条目，合成 duties.json 的决定 ——
 * 每条多一个 `decision: "keep" | "ignore" | ""`（"" = 还没定）。summary 没出 / 坏 → 空数组。
 */
export async function contextDuties(env, hash, sid) {
  if (!env.WEB_DATA) return [];
  try {
    const obj = await env.WEB_DATA.get(`web/${hash}/sessions/${sid}/summary.json`);
    if (!obj) return [];
    const doc = JSON.parse(await obj.text());
    if (!doc || !Array.isArray(doc.duties)) return [];
    let decisions = {};
    const dj = await env.WEB_DATA.get(dutiesKey(hash, sid));
    if (dj) {
      const v = JSON.parse(await dj.text());
      if (v && typeof v === "object" && !Array.isArray(v)) decisions = v;
    }
    const out = [];
    for (const d of doc.duties) {
      if (!d || typeof d !== "object") continue;
      const dec = decisions[String(d.id || "")];
      const action = dec && typeof dec === "object" ? String(dec.action || "") : "";
      out.push({ ...d, decision: action === "keep" || action === "ignore" ? action : "" });
    }
    return out;
  } catch { return []; }
}
