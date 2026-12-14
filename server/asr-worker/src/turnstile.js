// Cloudflare Turnstile（人机验证）服务端校验：整个 Worker 只有这一个出口（2026-12-14，总筹）。
//   verifyTurnstile(env, token, {ip, action, fetch}) -> {ok: true, skipped?: true} | {ok: false, reason, codes?}
// 用在「登录那一下」（BLDdoc 输码登录；以后 ClassLive 网页输码若要也走这里），不用在每次请求上：
// token 5 分钟有效、只能用一次（官方 server-side-validation 页，12-14 回源核过）。
//
// 开关：env.TURNSTILE_SECRET 没配 = 功能关，一律放行（skipped）——本机 / 测试 / 还没在后台建挂件时不挡人。
// 配了以后 **fail-closed**：Cloudflare 校验接口连不上、超时、回的不是 JSON，都算不通过（reason "unavailable"），
// 因为它挡的就是暴力试码，放行等于没装。
// hostname / action：配了 TURNSTILE_HOSTNAMES（逗号分隔）就核 hostname；调用方传了 action 就核 action。
// 官方测试 secret（1x/2x/3x 开头那三把）校验成功时 hostname 固定回 example.com、不回 action → 用测试 secret 时这两项不核。
// 文档：https://developers.cloudflare.com/turnstile/get-started/server-side-validation/ 、/troubleshooting/testing/

export const SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify";
const TOKEN_MAX = 2048;
const TIMEOUT_MS = 5000;
const TEST_SECRET = /^[123]x0{30,}AA$/;

export async function verifyTurnstile(env, token, { ip, action, fetch: fetchImpl = globalThis.fetch } = {}) {
  const secret = env?.TURNSTILE_SECRET;
  if (!secret) return { ok: true, skipped: true };
  if (typeof token !== "string" || !token || token.length > TOKEN_MAX) return { ok: false, reason: "missing" };

  const body = { secret, response: token, idempotency_key: crypto.randomUUID() };
  if (ip) body.remoteip = String(ip).slice(0, 64);
  let out = null;
  // 网络错重试一次（同一个 idempotency_key，官方允许；不会把一次性 token 记成「用过两次」）
  for (let attempt = 0; attempt < 2 && !out; attempt++) out = await siteverify(fetchImpl, body);
  if (!out) return { ok: false, reason: "unavailable" };

  const codes = Array.isArray(out["error-codes"]) ? out["error-codes"].map(String).slice(0, 5) : [];
  if (out.success !== true) {
    // 只有这两种是「我们自己配错了」，其余都算用户那边的 token 不行
    const misconfig = codes.some((c) => c === "missing-input-secret" || c === "invalid-input-secret");
    return { ok: false, reason: misconfig ? "misconfigured" : "rejected", codes };
  }
  if (TEST_SECRET.test(secret)) return { ok: true };
  const hosts = String(env.TURNSTILE_HOSTNAMES || "").split(",").map((h) => h.trim()).filter(Boolean);
  if (hosts.length && !hosts.includes(out.hostname)) return { ok: false, reason: "hostname" };
  if (action && out.action !== action) return { ok: false, reason: "action" };
  return { ok: true };
}

async function siteverify(fetchImpl, body) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), TIMEOUT_MS);
  try {
    const r = await fetchImpl(SITEVERIFY, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
      signal: ctl.signal,
    });
    const j = await r.json();
    return j && typeof j === "object" ? j : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
