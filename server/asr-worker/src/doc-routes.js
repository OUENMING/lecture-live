// BLDdoc（双语文档阅读，独立私有仓库 blddoc）用的三条服务接口（2026-12-13）。
// 通行码与 ClassLive 共用：码表 / AI 钱包都在 Passes DO（passes-core.js 的 aiCheck / aiUsage，键 aim:）。
//   POST /v1/doc/check      {code, turnstile?}                                  -> {ok, name, fen_left, month_fen, reason?}
//   POST /v1/doc/usage      {code, fen, pages, ocr_pages, refine_pages, tokens_in, tokens_out}（只加不减） -> {ok, fen_left}
//   POST /v1/doc/telemetry  {name, session_id, app:"blddoc", events}            -> 204（开关 WEB_TELEMETRY，同网页）
// 鉴权：只认 `Bearer <DOC_SERVICE_TOKEN>`（BLDdoc 服务器拿着，浏览器拿不到）。**fail-closed**：secret 没配 = 谁都不认。
// 为什么码不让浏览器直连：BLDdoc 的服务器才知道每页实际花了多少钱；浏览器报的用量不可信。
// fen_left 是**整个钱包**剩多少（以后课后问答也从这里扣），不是 doc 单项。
// turnstile 字段现在只是透传占位：校验由总筹那边接（见 docs/PLAN-ai-hub-20261213.md），这里不读。

import { TELEMETRY_LIMITS, dataOff, readCapped, writeTelemetry } from "./web-telemetry.js";

const PASSES_NAME = "passes-v1";
const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });

export const DOC_PATHS = Object.freeze(["/v1/doc/check", "/v1/doc/usage", "/v1/doc/telemetry"]);

function authed(request, env) {
  const tok = env?.DOC_SERVICE_TOKEN;
  return typeof tok === "string" && tok.length >= 16 && request.headers.get("authorization") === `Bearer ${tok}`;
}

async function passes(env, path, payload) {
  const stub = env.PASSES.get(env.PASSES.idFromName(PASSES_NAME));
  return stub.fetch(`https://passes${path}`, { method: "POST", body: JSON.stringify(payload) });
}

export async function docRoute(request, env, path) {
  if (request.method !== "POST" || !DOC_PATHS.includes(path)) return json({ error: "not_found" }, 404);
  if (!authed(request, env)) return json({ ok: false, reason: "service" }, 401);
  if (path === "/v1/doc/telemetry") return telemetry(request, env);
  let body;
  try { body = await request.json(); } catch { return json({ ok: false, reason: "bad_body" }, 400); }
  if (!body || typeof body !== "object") return json({ ok: false, reason: "bad_body" }, 400);
  if (!env.PASSES) return json({ ok: false, reason: "unavailable" }, 503);
  let out;
  try {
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
    return json({ ok: true, name: out.name, fen_left: out.fen_left, month_fen: out.month_fen });
  }
  if (!out.ok) return json({ ok: false, reason: out.reason || "unknown" }, out.reason === "unknown" ? 404 : 400);
  return json({ ok: true, fen_left: out.fen_left });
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
