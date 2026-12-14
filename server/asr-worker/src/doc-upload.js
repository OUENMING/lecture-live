// BLDdoc 大文件上传：浏览器 → 本 Worker → R2（WEB_DATA 桶的 uploads/ 前缀），分片续传（2026-12-14，总筹定）。
// 为什么经 Worker 不走预签名直连：中国大陆直连 *.r2.cloudflarestorage.com 时通时断（GreatFire / linux.do 实测），
// asr.bldcam.page 国内用户已在用；也省掉 R2 的 S3 密钥和桶 CORS。单请求体上限 100 MB（免费档），分片 8–16 MiB 够。
//
// 浏览器（通行码 Bearer，CORS 同 WEB_ORIGIN）：
//   POST /v1/doc/upload/create   {name, size}                      -> {key, uploadId}
//   PUT  /v1/doc/upload/part?key=&uploadId=&part=N   body=分片       -> {part, etag}
//   POST /v1/doc/upload/complete {key, uploadId, parts:[{part, etag}]} -> {key, size}
//   POST /v1/doc/upload/abort    {key, uploadId}                    -> {ok}
// BLDdoc 后端（DOC_SERVICE_TOKEN，见 doc-routes.authed）：
//   GET  /v1/doc/blob?key=       支持 Range: bytes=N-（断了从 N 续拉）  -> 200 / 206 流
//   POST /v1/doc/blob/delete     {key}                              -> {ok}（后端确认能打开就删，不等生命周期）
//
// 不在 DO 里记任何上传状态（DO 写额度要省）：
//   - 键里带码名和声明大小：uploads/<码名>/<YYYYMMDD>/<16hex>-<size>/<安全文件名>。part / complete / abort 只认
//     「键的码名 = 当前码的码名」，别人的 uploadId 拿到也用不了；分片号 ≤ ceil(size / 5 MiB)，单片 ≤ PART_MAX。
//   - 续传状态在浏览器（localStorage 按文件指纹存 {key, uploadId, 已完成分片}）；R2 绑定没有 listParts。
// 没传完的分片靠桶的生命周期规则 1 天丢；uploads/ 下的对象 2 天兜底删（DEPLOY.md，Owen 在后台设）。
// 码校验：Passes 的 /ai/who（码在 / 没吊销 / 没过期；不登记设备、不看额度、不写存储），同一 isolate 里缓存 60 s，
// 一个 1 GB 文件 64 片不至于打 64 次 DO。
// CPU：分片体直接把 request.body（定长流）交给 uploadPart，不读进内存（见 test-doc-upload.mjs 与 README 的实测）。

import { dataOff, writeTelemetry } from "./web-telemetry.js";

export const UPLOAD_PATHS = Object.freeze(["/v1/doc/upload/create", "/v1/doc/upload/part", "/v1/doc/upload/complete", "/v1/doc/upload/abort"]);
export const BLOB_PATHS = Object.freeze(["/v1/doc/blob", "/v1/doc/blob/delete"]);
const MIN_PART = 5 * 1024 * 1024;           // R2：除最后一片外每片 ≥ 5 MiB、且等长
export const PART_MAX = 16 * 1024 * 1024;   // 我们的上限：电脑 16 MiB、手机 8 MiB
const DEFAULT_MAX_BYTES = 2 * 1024 ** 3;    // 单文件 2 GB（env DOC_UPLOAD_MAX_BYTES 可调）
const DEFAULT_CODE_BYTES = 4 * 1024 ** 3;   // 每码在 R2 uploads/ 下合计 4 GB（env DOC_UPLOAD_CODE_BYTES）：桶里还有课堂录音，免费档 10 GB
const CODE_SHAPE = /^cl-[a-z0-9]{1,16}-[0-9a-f]{16}$/;
const KEY_RE = /^uploads\/([a-z0-9]{1,16})\/\d{8}\/[0-9a-f]{16}-(\d{1,13})\/[^/]{1,120}$/;
const WHO_TTL_MS = 60_000;
const whoCache = new Map();   // 码 -> {name, until}；isolate 级，丢了就再问一次

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });

const codeBytes = (env) => {
  const n = Number(env?.DOC_UPLOAD_CODE_BYTES);
  return Number.isFinite(n) && n > 0 ? n : DEFAULT_CODE_BYTES;
};

// 这个码在 uploads/<码名>/ 下已有对象的大小之和（list 一页 ≤1000 条，按 cursor 翻）。没传完的分片 list 看不到 → 另有每天次数闸。
async function storedBytes(env, name) {
  let total = 0, cursor;
  do {
    const page = await env.WEB_DATA.list({ prefix: `uploads/${name}/`, cursor });
    for (const o of page.objects) total += o.size;
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor);
  return total;
}

const maxBytes = (env) => {
  const n = Number(env?.DOC_UPLOAD_MAX_BYTES);
  return Number.isFinite(n) && n > 0 ? n : DEFAULT_MAX_BYTES;
};

// 文件名只留安全字符（键里出现 / 会改变层级；R2 键最长 1024）。原名由后端从 create 时的 name 另存，不靠键。
export function safeName(name) {
  const s = String(name || "").normalize("NFKC").replace(/[^\p{L}\p{N}._ -]+/gu, "_").replace(/\s+/g, " ").trim();
  return (s.replace(/^\.+/, "") || "file").slice(-100);
}

function hex(n) {
  const b = crypto.getRandomValues(new Uint8Array(n));
  return [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
}

export function parseKey(key) {
  const m = KEY_RE.exec(String(key || ""));
  return m ? { name: m[1], size: Number(m[2]) } : null;
}

async function who(request, env, passes, now = Date.now()) {
  const auth = request.headers.get("authorization") || "";
  const code = auth.startsWith("Bearer ") ? auth.slice(7) : "";
  if (!CODE_SHAPE.test(code)) return { status: 401, reason: "unauthorized" };
  const hit = whoCache.get(code);
  if (hit && hit.until > now) return { name: hit.name };
  if (!env.PASSES) return { status: 503, reason: "unavailable" };
  let g;
  try {
    const r = await passes(env, "/ai/who", { code });
    if (!r.ok) return { status: 503, reason: "unavailable" };
    g = await r.json();
  } catch {
    return { status: 503, reason: "unavailable" };
  }
  if (!g.ok) return { status: g.reason === "unknown" ? 401 : 403, reason: g.reason };
  whoCache.set(code, { name: g.name, until: now + WHO_TTL_MS });
  if (whoCache.size > 5000) whoCache.clear();
  return { name: g.name };
}

// 浏览器四条：先认码，再认「这个键是不是你的」
export async function uploadRoute(request, env, path, passes) {
  const method = path === "/v1/doc/upload/part" ? "PUT" : "POST";
  if (request.method !== method) return json({ error: "not_found" }, 404);
  if (!env.WEB_DATA?.createMultipartUpload) return json({ ok: false, reason: "unavailable" }, 503);
  const w = await who(request, env, passes);
  if (w.status) return json({ ok: false, reason: w.reason }, w.status);

  if (path === "/v1/doc/upload/part") {
    const q = new URL(request.url).searchParams;
    const k = parseKey(q.get("key"));
    const part = Number(q.get("part"));
    const len = Number(request.headers.get("content-length"));
    if (!k || k.name !== w.name) return json({ ok: false, reason: "key" }, 403);
    if (!Number.isInteger(part) || part < 1 || part > Math.max(1, Math.ceil(k.size / MIN_PART))) return json({ ok: false, reason: "part" }, 400);
    if (!Number.isFinite(len) || len < 1) return json({ ok: false, reason: "length" }, 411);
    if (len > PART_MAX) return json({ ok: false, reason: "too_large" }, 413);
    try {
      const up = env.WEB_DATA.resumeMultipartUpload(q.get("key"), String(q.get("uploadId") || ""));
      const r = await up.uploadPart(part, request.body);   // 定长流直接交给 R2，不 arrayBuffer()
      return json({ part: r.partNumber, etag: r.etag });
    } catch (e) {
      return r2Error(e, env, w.name);
    }
  }

  let body;
  try { body = await request.json(); } catch { return json({ ok: false, reason: "bad_body" }, 400); }
  if (!body || typeof body !== "object") return json({ ok: false, reason: "bad_body" }, 400);

  if (path === "/v1/doc/upload/create") {
    const size = Number(body.size);
    if (!Number.isInteger(size) || size < 1) return json({ ok: false, reason: "size" }, 400);
    if (size > maxBytes(env)) return json({ ok: false, reason: "too_large", max: maxBytes(env) }, 413);
    let gate;
    try {
      const r = await passes(env, "/ai/upload-gate", { code: request.headers.get("authorization").slice(7) });
      gate = r.ok ? await r.json() : { ok: false, reason: "unavailable" };
    } catch {
      gate = { ok: false, reason: "unavailable" };
    }
    if (!gate.ok) {
      const status = gate.reason === "rate" ? 429 : gate.reason === "unavailable" ? 503 : gate.reason === "unknown" ? 401 : 403;
      return json({ ok: false, reason: gate.reason }, status);
    }
    const used = await storedBytes(env, w.name);
    if (used + size > codeBytes(env)) return json({ ok: false, reason: "code_quota", used, max: codeBytes(env) }, 413);
    const day = new Date().toISOString().slice(0, 10).replaceAll("-", "");
    const key = `uploads/${w.name}/${day}/${hex(8)}-${size}/${safeName(body.name)}`;
    const up = await env.WEB_DATA.createMultipartUpload(key, { customMetadata: { code_name: w.name } });
    return json({ key, uploadId: up.uploadId });
  }

  const k = parseKey(body.key);
  if (!k || k.name !== w.name) return json({ ok: false, reason: "key" }, 403);
  const up = env.WEB_DATA.resumeMultipartUpload(body.key, String(body.uploadId || ""));
  if (path === "/v1/doc/upload/abort") {
    try { await up.abort(); } catch { /* 已经没了：当成功 */ }
    return json({ ok: true });
  }
  // complete
  const parts = Array.isArray(body.parts) ? body.parts : [];
  if (!parts.length || parts.length > 10000) return json({ ok: false, reason: "parts" }, 400);
  const list = parts.map((p) => ({ partNumber: Number(p.part), etag: String(p.etag || "") })).sort((a, b) => a.partNumber - b.partNumber);
  let obj;
  try {
    obj = await up.complete(list);
  } catch (e) {
    return r2Error(e, env, w.name);
  }
  if (obj.size !== k.size) {   // 拼出来和 create 时说的不一样大：不收（防止拿小声明换大上传）
    await env.WEB_DATA.delete(body.key);
    return json({ ok: false, reason: "size_mismatch", got: obj.size, want: k.size }, 409);
  }
  return json({ key: body.key, size: obj.size });
}

async function r2Error(e, env, name) {
  const msg = String(e?.message ?? e);
  // R2 的错误文本带 S3 码：NoSuchUpload（过期 / 已中止）→ 410 让浏览器从头传；InvalidPart / EntityTooSmall → 400
  if (/NoSuchUpload|10024/.test(msg)) return json({ ok: false, reason: "no_upload" }, 410);
  if (/InvalidPart|EntityTooSmall|10011|10025|10048/.test(msg)) return json({ ok: false, reason: "bad_part", detail: msg.slice(0, 120) }, 400);
  // 没认出来的落 503：记进遥测（wrangler tail 不开着 console 就丢了），上线后好看到是哪类、要不要加进上面的正则
  console.log(JSON.stringify({ doc_upload: "r2_threw", msg: msg.slice(0, 160) }));
  if (!dataOff(env, "telemetry")) try {
    await writeTelemetry(env, { name, events: [{ event: "doc_upload_r2_error", msg: msg.slice(0, 200) }], app: "blddoc" });
  } catch { /* 遥测写不进去也照常回 503 */ }
  return json({ ok: false, reason: "unavailable" }, 503);
}

// 后端两条（调用方已过 DOC_SERVICE_TOKEN 鉴权）
export async function blobRoute(request, env, path) {
  if (!env.WEB_DATA) return json({ ok: false, reason: "unavailable" }, 503);
  if (path === "/v1/doc/blob/delete") {
    if (request.method !== "POST") return json({ error: "not_found" }, 404);
    let body;
    try { body = await request.json(); } catch { return json({ ok: false, reason: "bad_body" }, 400); }
    if (!parseKey(body?.key)) return json({ ok: false, reason: "key" }, 400);
    await env.WEB_DATA.delete(body.key);
    return json({ ok: true });
  }
  if (request.method !== "GET") return json({ error: "not_found" }, 404);
  const key = new URL(request.url).searchParams.get("key");
  if (!parseKey(key)) return json({ ok: false, reason: "key" }, 400);
  const m = /^bytes=(\d+)-$/.exec(request.headers.get("range") || "");
  const offset = m ? Number(m[1]) : 0;
  const head = await env.WEB_DATA.head(key);
  if (!head) return json({ ok: false, reason: "gone" }, 404);
  if (offset >= head.size && head.size > 0) return new Response(null, { status: 416, headers: { "content-range": `bytes */${head.size}` } });
  const obj = await env.WEB_DATA.get(key, offset ? { range: { offset } } : {});
  if (!obj) return json({ ok: false, reason: "gone" }, 404);
  const headers = { "content-type": "application/octet-stream", "content-length": String(head.size - offset), "accept-ranges": "bytes" };
  if (!offset) return new Response(obj.body, { status: 200, headers });
  return new Response(obj.body, { status: 206, headers: { ...headers, "content-range": `bytes ${offset}-${head.size - 1}/${head.size}` } });
}

export function _resetWhoCache() { whoCache.clear(); }
