// 课件文字上云（2026-12-08，docs/PLAN-web-notes-materials-20261208.md；同日返工：**按会话存**）。
// 浏览器「开课前的准备」抽出的课件文字，一份课件一个对象存 R2；runner 领到笔记任务后
// GET /v1/runner/context 拉走。键：web/<hash16>/materials/<session_id>/<sha256(name) 前 16 位>.json，
// 值 {name, session_id, text, at}；同名覆盖（幂等）。鉴权 / 来源 / 查码 / CORS 全在 handler.webRoute，
// 这里只认形状。
// 为什么按 session_id 存（返工根因）：课名开课前常常是空占位、下课后才改名 —— 按课名键会在
// 课名不合形状时 PUT 回 400、改名后 context 按新课名找不到旧课件。课件跟着**这一节课**走，
// 课名怎么改都不影响。PUT 查会话账本：不在 404、已删 410（防「删了又长回来」）。
// body 上限是本路由自己的 MATERIALS_BODY_MAX（1 MiB）：通用 readJson 的 256 KiB 会在约
// 8.5 万个中文字符处先 413，而 text 允许 20 万字符（UTF-8 ≈ 600 KiB）。仍按真实字节数核。
import { SESSION_ID_RE } from "./web-session-core.js";

/** 一份课件文字的字符上限（超 → 413）；网页端 prepare.ts 同步截到这个数 */
export const MATERIALS_TEXT_MAX = 200000;
/** 一节课最多存几份（第 31 份 → 409 too_many）；覆盖旧的不占新名额 */
export const MATERIALS_PER_SESSION = 30;
/** 本路由自己的 body 上限（字节）：text 20 万字符 ≈ 600 KiB，留出 JSON 外壳与余量 */
export const MATERIALS_BODY_MAX = 1024 * 1024;
export const MATERIALS_KINDS = ["materials_put", "materials_list"];

const MATERIALS_PATH = "/v1/web/materials";
const NAME_MAX = 200;   // 课件名的长度上限（只当文件名用，不该有更长的）

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });
const err = (code, status, detail) => json(detail ? { error: code, detail } : { error: code }, status);

/** `/v1/web/materials` 的方法 + 路径 → kind（不在这一族 / 方法不对 → null，调用方回 404）。 */
export function matchMaterialsPath(method, path) {
  if (path !== MATERIALS_PATH) return null;
  return method === "PUT" ? "materials_put" : method === "GET" ? "materials_list" : null;
}

/** 该会话课件对象的 R2 前缀（runner context 与本文件的 list 共用）。sid 形状固定 s_+12hex，直接当段。 */
export const materialsPrefix = (hash, sid) => `web/${hash}/materials/${sid}/`;

/** 课件名 → 对象键的最后一段：sha256 前 16 位 hex（同名同键 → 覆盖幂等） */
const sha16 = async (s) => {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 16);
};

// 查会话账本（/state 的 404 / 410 / 200 语义）：原是 runner-routes.js 里那份私有函数，材料路由
// 也要查 —— 挪来这里导出共用（runner-routes 从本文件 import，全仓库只有这一份）。
export async function sessionState(env, hash, sid) {
  const stub = env.WEB_SESSIONS.get(env.WEB_SESSIONS.idFromName(hash));
  return stub.fetch(new Request(`https://web-sessions/state?session_id=${sid}`));
}

// 读 body 并核**实际字节数**（Content-Length 可以谎报）：与 handler.readWebBody 同立场，
// 但用本路由自己的 MATERIALS_BODY_MAX。
async function readJson(request) {
  const len = Number(request.headers.get("content-length"));
  if (len > MATERIALS_BODY_MAX) return { error: "too_large" };
  const text = await request.text().catch(() => "");
  if (new TextEncoder().encode(text).byteLength > MATERIALS_BODY_MAX) return { error: "too_large" };
  if (!text) return { json: {} };
  try { return { json: JSON.parse(text) }; } catch { return { json: null }; }
}

/** 该会话全部课件 → [{name, text, at}] 按 name 升序；R2 出错抛给调用方（context 那边接住给 []）。 */
export async function listSessionMaterials(env, hash, sid) {
  const page = await env.WEB_DATA.list({ prefix: materialsPrefix(hash, sid), limit: 1000 });
  const out = [];
  for (const o of page.objects || []) {
    const obj = await env.WEB_DATA.get(o.key);
    if (!obj) continue;                       // 刚被 DELETE /v1/web/data 删掉：跳过
    let v = null;
    try { v = JSON.parse(await obj.text()); } catch { continue; }
    if (v && typeof v.name === "string" && typeof v.text === "string") {
      out.push({ name: v.name, text: v.text, at: typeof v.at === "string" ? v.at : "" });
    }
  }
  return out.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
}

export async function materialsRoute(request, env, path, { hash }) {
  if (!env.WEB_DATA || !env.WEB_SESSIONS) return err("upstream", 503, env.WEB_DATA ? "web_sessions" : "web_data");
  const url = new URL(request.url);
  if (request.method === "PUT") return putMaterial(request, env, hash);
  return listMaterials(env, hash, url);
}

// PUT：一次一份。session_id 过 SESSION_ID_RE（400）并查账本（不在 404 / 已删 410）；
// text ≤ 200 000 字符（413）；同一节课最多 30 份（409 too_many）；同名（同 sha16）覆盖
// 不占新名额 —— prep 重跑整批上传时不会因为先满 30 份而 409。
async function putMaterial(request, env, hash) {
  const body = await readJson(request);
  if (body.error) return err(body.error, 413);
  const b = body.json;
  const sid = typeof b?.session_id === "string" ? b.session_id : "";
  if (!SESSION_ID_RE.test(sid)) return err("bad_body", 400, "session_id");
  const name = typeof b?.name === "string" ? b.name.trim() : "";
  if (!name || name.length > NAME_MAX) return err("bad_body", 400, "name");
  if (typeof b?.text !== "string") return err("bad_body", 400, "text");
  if (b.text.length > MATERIALS_TEXT_MAX) return err("too_large", 413);
  const st = await sessionState(env, hash, sid);
  if (st.status === 404) return err("not_found", 404);
  if (st.status === 410) return err("session_deleted", 410);
  if (st.status !== 200) return err("upstream", 502);
  await st.body?.cancel?.();

  const prefix = materialsPrefix(hash, sid);
  const key = `${prefix}${await sha16(name)}.json`;
  if (!(await env.WEB_DATA.get(key))) {
    const page = await env.WEB_DATA.list({ prefix, limit: 1000 });
    if ((page.objects || []).length >= MATERIALS_PER_SESSION) return err("too_many", 409);
  }
  await env.WEB_DATA.put(key,
    JSON.stringify({ name, session_id: sid, text: b.text, at: new Date().toISOString() }),
    { httpMetadata: { contentType: "application/json" } });
  return new Response(null, { status: 204 });
}

// GET ?session_id=：给界面以后显示用 —— 只回元数据（name / chars / at），不带正文。
// 不查账本（同返工前）：会话不在 / 已删时 R2 里本来就没有，回空列表即可。
async function listMaterials(env, hash, url) {
  const sid = url.searchParams.get("session_id") || "";
  if (!SESSION_ID_RE.test(sid)) return err("bad_body", 400, "session_id");
  const files = await listSessionMaterials(env, hash, sid).catch(() => null);
  if (!files) return err("upstream", 502);
  return json({ files: files.map((f) => ({ name: f.name, chars: f.text.length, at: f.at })) });
}
