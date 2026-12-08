// 课前回顾 + 一些事儿的服务端共用件（docs/PLAN-web-recap-duties-20261208.md）。
// 对外：findRecap（同码同课名最近一节的 recap.json；runner context 与 GET /v1/web/recap 同一条找法）、
//       contextDuties（summary.json 的 duties + duties.json 的决定 → 每条带 decision）。
// R2 键：web/<hash>/sessions/<sid>/recap.json（runner 收尾写）、…/duties.json（网页「记下 / 忽略」按 id 合并）。
// 全 fail-soft：找不到 / R2 坏 → null / []，绝不拦笔记任务或开课页。
// ⚠️ DELETE /v1/web/data 按前缀 web/<hash>/ 删 —— 这两个对象天然在覆盖范围里（测试钉住）。
import { looseCourseKey } from "./web-session-core.js";

export const recapKey = (hash, sid) => `web/${hash}/sessions/${sid}/recap.json`;
export const dutiesKey = (hash, sid) => `web/${hash}/sessions/${sid}/duties.json`;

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
