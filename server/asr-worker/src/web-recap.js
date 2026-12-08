// 课前回顾 + 一些事儿的服务端共用件（docs/PLAN-web-recap-duties-20261208.md）。
// 对外：findRecap（同码同课名最近一节的 recap.json；runner context 与 GET /v1/web/recap 同一条找法）、
//       contextDuties（summary.json 的 duties + duties.json 的决定 → 每条带 decision）。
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

export const RECAP_KINDS = ["duties_put", "recap_get"];

/** `/v1/web/session/:id/duties` 与 `/v1/web/recap` 的方法 + 路径 → kind（不对 → null，上层回 404）。 */
export function matchRecapPath(method, path) {
  let m = path.match(/^\/v1\/web\/session\/(s_[0-9a-f]{12})\/duties$/);
  if (m) return method === "PUT" ? { kind: "duties_put", id: m[1] } : null;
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

/** PUT /v1/web/session/:id/duties —— 用户对一条一些事儿的决定：{id, action:"keep"|"ignore"}。
 * id 必须在本节 summary 的 duties 里（否则 404 —— 别人猜不到 id，也不许给别的课写决定）；
 * 按 id 合并写 duties.json（后写覆盖，幂等）。 */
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

  // id 必须在本节 summary 的 duties 里：还没出 summary / id 不在这节课 → 404（没拿漏后台面）
  const sum = await env.WEB_DATA.get(`web/${hash}/sessions/${sid}/summary.json`);
  if (!sum) return err("not_found", 404);
  let duties = null;
  try { duties = JSON.parse(await sum.text())?.duties; } catch { /* 下面判 */ }
  if (!Array.isArray(duties) || !duties.some((d) => d && typeof d === "object" && String(d.id || "") === id)) {
    return err("not_found", 404);
  }

  // 按 id 合并（后写覆盖）：duties.json = { "<id>": {action, at} }
  const key = dutiesKey(hash, sid);
  let decisions = {};
  const cur = await env.WEB_DATA.get(key);
  if (cur) {
    try {
      const v = JSON.parse(await cur.text());
      if (v && typeof v === "object" && !Array.isArray(v)) decisions = v;
    } catch { /* 坏了就重建 */ }
  }
  decisions[id] = { action, at: new Date().toISOString() };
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

/** webRoute 那一族的分发口：hit.kind 二选一（鉴权已在上层过完）。 */
export async function webRecapRoute(request, env, hit, { hash }) {
  if (hit.kind === "duties_put") return dutiesPutRoute(request, env, hash, hit.id);
  return recapGetRoute(env, hash, new URL(request.url));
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
