// BLDdoc（双语文档阅读，独立私有仓库 blddoc）用的三条服务接口（2026-12-13）。
// 通行码与 ClassLive 共用：码表 / AI 钱包都在 Passes DO（passes-core.js 的 aiCheck / aiUsage，键 aim:）。
//   POST /v1/doc/check      {code, turnstile?}
//        -> {ok, name, fen_left, limit, month_fen, used_fen, day_fen, day_used_fen, reason?}
//   POST /v1/doc/usage      {code, fen, pages, ocr_pages, refine_pages, tokens_in, tokens_out}（只加不减）
//        -> {ok, fen_left, limit}
//   POST /v1/doc/telemetry  {name, session_id, app:"blddoc", events}            -> 204（开关 WEB_TELEMETRY，同网页）
//        ↑ 服务器自己的事件（翻译花了多少、OCR 耗时），DOC_SERVICE_TOKEN。
//   POST /v1/doc/client-telemetry  {session_id: doc-…, events}                -> 204
//        ↑ **读者浏览器**直发的阅读遥测（不经过 InstaBox 上的后端，免得把它一直叫醒）。鉴权是通行码
//          Bearer，只过 passes 的 /ai/tel-gate：码在、没吊销、没过期；不登记设备、不看额度；每码每分钟 ≤6 批。
//          CORS 同网页（cors.js 白名单里有这条）。
//   /v1/doc/check 带 login:true 时先过 Turnstile（verifyTurnstile，action "doc-login"）；不带的照旧（后端定期查额度）。
// 鉴权（除 client-telemetry）：只认 `Bearer <DOC_SERVICE_TOKEN>`（BLDdoc 服务器拿着，浏览器拿不到）。**fail-closed**：secret 没配 = 谁都不认。
// 为什么码不让浏览器直连：BLDdoc 的服务器才知道每页实际花了多少钱；浏览器报的用量不可信。
// fen_left 是**整个钱包**剩多少（以后课后问答也从这里扣），不是 doc 单项；= min(本月剩, 今天剩)，
// limit 说哪个先卡住（month / day），BLDdoc 据此提示「本月用完」还是「今天用完、明天恢复」。按天的口径见 passes-core 的 aid:。
// turnstile 字段现在只是透传占位：Turnstile 由总筹在 turnstile-20261213 分支接，这里不读。

import { TELEMETRY_LIMITS, dataOff, readCapped, writeTelemetry } from "./web-telemetry.js";
import { verifyTurnstile } from "./turnstile.js";
import { BLOB_PATHS, UPLOAD_PATHS, blobRoute, uploadRoute } from "./doc-upload.js";

const PASSES_NAME = "passes-v1";
const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });

export const DOC_PATHS = Object.freeze(["/v1/doc/check", "/v1/doc/usage", "/v1/doc/telemetry", "/v1/doc/client-telemetry"]);
const CLIENT_SESSION = /^doc-\d{8}-\d{6}-[0-9a-f]{6}$/;
const CODE_SHAPE = /^cl-[a-z0-9]{1,16}-[0-9a-f]{16}$/;

// 定长时间比较：两边先各算 SHA-256（长度恒为 32 字节，不泄露令牌长度），再逐字节异或累加，不提前返回。
// 不用 crypto.subtle.timingSafeEqual：workerd 有、node 没有（test-doc.mjs 在 node 下跑），这样两边同一份代码。
async function authed(request, env) {
  const tok = env?.DOC_SERVICE_TOKEN;
  if (typeof tok !== "string" || tok.length < 16) return false;
  const enc = new TextEncoder();
  const [a, b] = await Promise.all([
    crypto.subtle.digest("SHA-256", enc.encode(request.headers.get("authorization") || "")),
    crypto.subtle.digest("SHA-256", enc.encode(`Bearer ${tok}`)),
  ]);
  const x = new Uint8Array(a), y = new Uint8Array(b);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

async function passes(env, path, payload) {
  const stub = env.PASSES.get(env.PASSES.idFromName(PASSES_NAME));
  return stub.fetch(`https://passes${path}`, { method: "POST", body: JSON.stringify(payload) });
}

export async function docRoute(request, env, path) {
  // 大文件上传（浏览器、通行码）与取原件（后端、服务令牌）：方法不止 POST，排在下面那道 POST 闸之前
  if (UPLOAD_PATHS.includes(path)) return uploadRoute(request, env, path, passes);
  if (BLOB_PATHS.includes(path)) {
    if (!(await authed(request, env))) return json({ ok: false, reason: "service" }, 401);
    return blobRoute(request, env, path);
  }
  if (request.method !== "POST" || !DOC_PATHS.includes(path)) return json({ error: "not_found" }, 404);
  if (path === "/v1/doc/client-telemetry") return clientTelemetry(request, env);
  if (!(await authed(request, env))) return json({ ok: false, reason: "service" }, 401);
  if (path === "/v1/doc/telemetry") return telemetry(request, env);
  let body;
  try { body = await request.json(); } catch { return json({ ok: false, reason: "bad_body" }, 400); }
  if (!body || typeof body !== "object") return json({ ok: false, reason: "bad_body" }, 400);
  if (!env.PASSES) return json({ ok: false, reason: "unavailable" }, 503);
  let out;
  try {
    if (path === "/v1/doc/check" && body.login === true) {   // 输码登录那一下：先过人机验证（挡暴力试码）
      const t = await verifyTurnstile(env, body.turnstile, { ip: body.ip, action: "doc-login" });
      if (!t.ok) return json({ ok: false, reason: "turnstile", detail: t.reason }, 403);
    }
    const r = path === "/v1/doc/check"
      ? await passes(env, "/ai/check", { code: body.code })
      : await passes(env, "/ai/usage", { ...body, product: "doc" });   // 产品由路由定，调用方不能改记到别的格
    if (!r.ok) return json({ ok: false, reason: "unavailable" }, 503);
    out = await r.json();
  } catch (e) {
    console.log(JSON.stringify({ doc_route: "passes_threw", path, msg: String(e?.message ?? e).slice(0, 120) }));
    return json({ ok: false, reason: "unavailable" }, 503);
  }
  if (path === "/v1/doc/check") {
    if (!out.ok) return json({ ok: false, reason: out.reason || "unknown" }, out.reason === "unknown" ? 404 : 403);
    // 只回 BLDdoc 要的字段：按产品的明细给管理面板看，不出这个口
    const { name, fen_left, limit, month_fen, used_fen, day_fen, day_used_fen } = out;
    return json({ ok: true, name, fen_left, limit, month_fen, used_fen, day_fen, day_used_fen });
  }
  if (!out.ok) return json({ ok: false, reason: out.reason || "unknown" }, out.reason === "unknown" ? 404 : 400);
  return json({ ok: true, fen_left: out.fen_left, limit: out.limit });
}

async function clientTelemetry(request, env) {
  const auth = request.headers.get("authorization") || "";
  const code = auth.startsWith("Bearer ") ? auth.slice(7) : "";
  if (!CODE_SHAPE.test(code)) return json({ ok: false, reason: "unauthorized" }, 401);
  if (dataOff(env, "telemetry")) return new Response(null, { status: 204, headers: { "x-cl-telemetry": "off" } });
  if (Number(request.headers.get("content-length")) > TELEMETRY_LIMITS.bytes) return json({ error: "too_large" }, 413);
  if (!env.PASSES) return json({ ok: false, reason: "unavailable" }, 503);
  let gate;
  try {
    const r = await passes(env, "/ai/tel-gate", { code });
    if (!r.ok) return json({ ok: false, reason: "unavailable" }, 503);
    gate = await r.json();
  } catch {
    return json({ ok: false, reason: "unavailable" }, 503);
  }
  if (!gate.ok) {
    const status = gate.reason === "rate" ? 429 : gate.reason === "unknown" ? 401 : 403;
    return json({ ok: false, reason: gate.reason }, status);
  }
  const blob = await readCapped(request.body, TELEMETRY_LIMITS.bytes);
  if (!blob) return json({ error: "too_large" }, 413);
  let body;
  try { body = JSON.parse(await blob.text()); } catch { return json({ error: "bad_body", detail: "json" }, 400); }
  if (!Array.isArray(body?.events)) return json({ error: "bad_body", detail: "events" }, 400);
  if (body.events.length > TELEMETRY_LIMITS.events) return json({ error: "too_large", detail: "events" }, 413);
  if (!CLIENT_SESSION.test(String(body.session_id || ""))) return json({ error: "bad_body", detail: "session_id" }, 400);
  if (!env.WEB_DATA) return json({ ok: false, reason: "unavailable" }, 503);
  await writeTelemetry(env, {
    name: gate.name, session_id: body.session_id, events: body.events,
    country: request.cf?.country, colo: request.cf?.colo, app: "blddoc",   // 读者自己的浏览器发的：地区照记
  });
  return new Response(null, { status: 204 });
}

async function telemetry(request, env) {
  if (dataOff(env, "telemetry")) return new Response(null, { status: 204, headers: { "x-cl-telemetry": "off" } });
  const cap = TELEMETRY_LIMITS.bytes;
  if (Number(request.headers.get("content-length")) > cap) return json({ error: "too_large" }, 413);
  const blob = await readCapped(request.body, cap);
  if (!blob) return json({ error: "too_large" }, 413);
  let body;
  try { body = JSON.parse(await blob.text()); } catch { return json({ error: "bad_body", detail: "json" }, 400); }
  if (!Array.isArray(body?.events)) return json({ error: "bad_body", detail: "events" }, 400);
  if (body.events.length > TELEMETRY_LIMITS.events) return json({ error: "too_large", detail: "events" }, 413);
  // name 由 BLDdoc 服务器按通行码填（码的名字段，不是完整码）；形状不合 → 记到 unknown（同网页）。
  // 国家 / 机房：请求来自 BLDdoc 服务器，cf 信息是服务器的，不是读者的 —— 不记，免得误导。
  await writeTelemetry(env, { name: body.name, session_id: body.session_id, events: body.events, app: "blddoc" });
  return new Response(null, { status: 204 });
}
