// 课件文字上云（2026-12-08，docs/PLAN-web-notes-materials-20261208.md）：浏览器「开课前的准备」
// 抽出的课件文字，一份课件一个对象存 R2；runner 领到笔记任务后 GET /v1/runner/context 拉走，
// 写进本任务工作目录的 courses/<课名>/materials/ —— 网页课的笔记从此有课件可对（复习层不再走退化档）。
// 键：web/<hash16>/materials/<courseKey>/<sha256(name) 前 16 位>.json，值 {name, course, text, at}；
// 同名覆盖（幂等）。鉴权 / 来源 / 查码 / CORS 全在 handler.webRoute（与 /v1/web/terms 同一条），这里只认形状。
// ⚠️ 课名键 materialsCourseKey：课号与共享池的 courseKeyOf 同一套归一（去全部空白转大写，
//    ECON 10770 → ECON10770）；自由文字课名（微观经济学 / FE L10.1）也收 —— encodeURIComponent
//    之后照样当键，不因含 / . 撞别人的前缀。GET /v1/runner/context 用同一段代码拼前缀，两边不会漂。
import { MAX_BODY_BYTES, normalizeCourse } from "./web-session-core.js";

/** 一份课件文字的字符上限（超 → 413）；网页端 prepare.ts 同步截到这个数 */
export const MATERIALS_TEXT_MAX = 200000;
/** 同一门课最多存几份（第 31 份 → 409 too_many）；覆盖旧的不占新名额 */
export const MATERIALS_PER_COURSE = 30;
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

/** 课名 → R2 键里的课名段（见文件头：课号同 courseKeyOf，自由文字兜底编码） */
export function materialsCourseKey(course) {
  return encodeURIComponent(String(course ?? "").replace(/\s+/g, "").toUpperCase());
}

/** 该课课件对象的 R2 前缀（runner context 与本文件的 list 共用） */
export function materialsPrefix(hash, course) {
  return `web/${hash}/materials/${materialsCourseKey(course)}/`;
}

/** 课件名 → 对象键的最后一段：sha256 前 16 位 hex（同名同键 → 覆盖幂等） */
const sha16 = async (s) => {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("").slice(0, 16);
};

// 读 body 并核**实际字节数**（Content-Length 可以谎报）：与 web-terms.js 那条同立场 ——
// handler 会 import 本文件，从那边反向借就成环了，这里留一份小的。
async function readJson(request) {
  const len = Number(request.headers.get("content-length"));
  if (len > MAX_BODY_BYTES) return { error: "too_large" };
  const text = await request.text().catch(() => "");
  if (new TextEncoder().encode(text).byteLength > MAX_BODY_BYTES) return { error: "too_large" };
  if (!text) return { json: {} };
  try { return { json: JSON.parse(text) }; } catch { return { json: null }; }
}

/** 该课全部课件 → [{name, text, at}] 按 name 升序；R2 出错抛给调用方（context 那边接住给 []）。 */
export async function listCourseMaterials(env, hash, course) {
  const page = await env.WEB_DATA.list({ prefix: materialsPrefix(hash, course), limit: 1000 });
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
  if (!env.WEB_DATA) return err("upstream", 503, "web_data");
  const url = new URL(request.url);
  if (request.method === "PUT") return putMaterial(request, env, hash);
  return listMaterials(env, hash, url);
}

// PUT：一次一份。text ≤ 200 000 字符（413）；同一门课最多 30 份（409 too_many）；
// 同名（同 sha16）覆盖不占新名额 —— prep 重跑整批上传时不会因为先满 30 份而 409。
async function putMaterial(request, env, hash) {
  const body = await readJson(request);
  if (body.error) return err(body.error, 413);
  const b = body.json;
  const course = normalizeCourse(b?.course);
  if (course === null) return err("bad_body", 400, "course");
  const name = typeof b?.name === "string" ? b.name.trim() : "";
  if (!name || name.length > NAME_MAX) return err("bad_body", 400, "name");
  if (typeof b?.text !== "string") return err("bad_body", 400, "text");
  if (b.text.length > MATERIALS_TEXT_MAX) return err("too_large", 413);

  const prefix = materialsPrefix(hash, course);
  const key = `${prefix}${await sha16(name)}.json`;
  if (!(await env.WEB_DATA.get(key))) {
    const page = await env.WEB_DATA.list({ prefix, limit: 1000 });
    if ((page.objects || []).length >= MATERIALS_PER_COURSE) return err("too_many", 409);
  }
  await env.WEB_DATA.put(key,
    JSON.stringify({ name, course, text: b.text, at: new Date().toISOString() }),
    { httpMetadata: { contentType: "application/json" } });
  return new Response(null, { status: 204 });
}

// GET ?course=：给界面以后显示用 —— 只回元数据（name / chars / at），不带正文。
async function listMaterials(env, hash, url) {
  const course = normalizeCourse(url.searchParams.get("course") || "");
  if (course === null) return err("bad_body", 400, "course");
  const files = await listCourseMaterials(env, hash, course).catch(() => null);
  if (!files) return err("upstream", 502);
  return json({ files: files.map((f) => ({ name: f.name, chars: f.text.length, at: f.at })) });
}
