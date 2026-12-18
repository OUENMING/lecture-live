// 本机跑 /v1/ai/ask、上游直连 OpenRouter（提示词 A/B 用，2026-12-18）：真 askRoute + 线上同一份 askOrBody，
// 模型 / 供应商从 wrangler.toml 的 vars 读（AI_ASK_OR_*、CMD_REASONING）——和线上「主 = or」那一跳发的请求体一致；
// 只打 OpenRouter（点名，不退 cc），逐句 / 钱包 / 限流同 ask-local.mjs。不碰线上 R2 / 账本，不写文件。
//
//   OR_KEY=… node scripts/ask-or.mjs <端口> [src 目录=../src]     # key 只从环境变量读，从不打印
//   OR_KEY=dry …                                                   # 不调模型：打印请求体摘要（模型 / 供应商 / system 开头）
//   CLASSLIVE_AI_ASK_URL=http://127.0.0.1:<端口>/v1/ai/ask AI_HUB_ROUTE=openrouter python3 scripts/ai_hub_eval.py run --backend hub --name …
//
// 旧版提示词对照：`git archive <旧提交> server/asr-worker/src | tar -x -C /tmp/old`，再把 src 目录指过去；新旧各起一个端口、同时段并行跑。
import http from "node:http";
import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = resolve(process.argv[3] || `${HERE}/../src`);
const VER = SRC;
const { askRoute, askUpstream } = await import(pathToFileURL(`${SRC}/ai-ask.js`).href);
const { askOrBody } = await import(pathToFileURL(`${SRC}/handler.js`).href);
const TOML = readFileSync(`${HERE}/../wrangler.toml`, "utf8");
const VARS = Object.fromEntries([...TOML.matchAll(/^(CMD_REASONING|FAST_LLM_ORDER|FAST_LLM_MODEL|AI_ASK_OR_[A-Z_]+)\s*=\s*"([^"]*)"/gm)].map((m) => [m[1], m[2]]));
const OR_KEY = process.env.OR_KEY || "";
if (!OR_KEY) { console.error("缺 OR_KEY"); process.exit(2); }

const PORT = Number(process.argv[2] || 8787);
const EVAL = `${homedir()}/.classlive/eval`;
const EFFORT = process.env.AI_HUB_EFFORT || "off";
const HASH = "local";

// 内存 R2：每节课一个批对象（读法与线上同一个 fetchLinesPage）
const r2 = new Map();
const seed = JSON.parse(readFileSync(`${EVAL}/ai_hub_seed.json`, "utf8"));
const confirmed = {};
for (const [stem, sid] of Object.entries(seed)) {
  const rows = JSON.parse(readFileSync(`${EVAL}/ai_hub_20261216/sessions/${stem}.json`, "utf8"));
  const [, hms] = stem.split("_");
  const start = Number(hms.slice(0, 2)) * 3600 + Number(hms.slice(2, 4)) * 60 + Number(hms.slice(4, 6));
  const nd = rows.map((r) => {
    const [h, m, s] = String(r.t).split(":").map(Number);
    let t = h * 3600 + m * 60 + s - start;
    if (t < 0) t += 86400;
    return JSON.stringify({ seq: r.seq, t, en: r.en, zh: r.zh || "", src: "asr" });
  }).join("\n");
  r2.set(`web/${HASH}/sessions/${sid}/lines-1.json`, nd);
  confirmed[sid] = rows.length;
}
const obj = (k) => ({ text: async () => r2.get(k), json: async () => JSON.parse(r2.get(k)) });
const env = {
  WEB_DATA: {
    get: async (k) => (r2.has(k) ? obj(k) : null),
    put: async (k, v) => { r2.set(k, String(v)); },
    list: async ({ prefix }) => ({ objects: [...r2.keys()].filter((k) => k.startsWith(prefix)).sort().map((key) => ({ key })), truncated: false }),
  },
  WEB_SESSIONS: {
    idFromName: (n) => n,
    get: () => ({
      fetch: async (req) => {
        const sid = new URL(req.url).searchParams.get("session_id");
        if (!(sid in confirmed)) return new Response(JSON.stringify({ error: "not_found" }), { status: 404 });
        return new Response(JSON.stringify({ session_id: sid, state: "ended", lines_confirmed: confirmed[sid] }));
      },
    }),
  },
};

const passes = async (_env, path) => new Response(JSON.stringify(path === "/ai/ask-gate" ? { ok: true, fen_left: 1000, limit: "month" } : { ok: true }));

// 本机传输：cc 那一跳经线上 Worker 的 /v1/chat/completions（test key、调用类 ask、点名 cc、档位 off，同基线的发法）；
// 先后顺序 / 截断加倍重试 / 预算切分用的是**和线上同一份** askUpstream。
// ⚠️ 本机没有 OpenRouter 那一跳（Worker 的 OpenRouter key 不在本机）：orReady=false，cc 两次都失败就记 or:skip。
// ⚠️ 老 /v1/chat/completions 在点名 cc 失败后仍会退 DeepSeek 直连；body 里的 reasoning_effort:"off" DeepSeek 不认、
//    回 422 不出字（v0-a 的 d7 就是这样）。这种回包一律当 cc 失败，不采用。线上 /v1/ai/ask 没有这条（单测钉着 0 次）。
function localTransport() {
  const or = async (body, ms, signal) => {
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), ms + 15_000);
    if (OR_KEY === "dry") { const ob = askOrBody(VARS, body, {}); console.log("DRY", JSON.stringify({ model: ob.model, models: ob.models, provider: ob.provider, reasoning: ob.reasoning, rf: ob.response_format, temp: ob.temperature, max: ob.max_tokens, sys: ob.messages[0].content.slice(0, 90), n: ob.messages.length, chars: JSON.stringify(ob.messages).length })); clearTimeout(timer); return { ok: false, tag: "or:dry" }; }
    try {
      const r = await fetch("https://openrouter.ai/api/v1/chat/completions", {
        method: "POST", signal: ac.signal,
        headers: { authorization: `Bearer ${OR_KEY}`, "content-type": "application/json" },
        body: JSON.stringify(askOrBody(VARS, body, {})),
      });
      if (!r.ok) { await r.body?.cancel(); return { ok: false, tag: `or:${r.status}` }; }
      return { ok: true, json: await r.json(), tag: "or:200" };
    } catch (e) {
      return { ok: false, tag: `or:${e.name === "AbortError" ? "timeout" : "err"}` };
    } finally { clearTimeout(timer); }
  };
  return { forcedOr: true, forcedCc: false, headerMs: 0, ccReady: () => false, orReady: () => true, or, cc: async () => ({ ok: false, tag: "cmd:none" }) };
}
const callModel = (_env, body, opts) => askUpstream(localTransport(), body, opts);

http.createServer(async (req, res) => {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const request = new Request(`http://127.0.0.1:${PORT}${req.url}`, {
    method: req.method, headers: req.headers, body: req.method === "POST" ? Buffer.concat(chunks) : undefined,
  });
  if (req.method !== "POST" || !/^\/v1\/(ai|web)\/ask/.test(req.url)) { res.writeHead(404); res.end(); return; }
  const ev = { name: "test1", up: "" };
  const out = await askRoute(request, env, { waitUntil: () => {} }, ev, { hash: HASH, code: "local" }, { passes, callModel });
  res.writeHead(out.status, Object.fromEntries(out.headers));
  res.end(Buffer.from(await out.arrayBuffer()));
}).listen(PORT, "127.0.0.1", () => console.log(`ask-or[${VER}] ${JSON.stringify(Object.keys(VARS))}: http://127.0.0.1:${PORT}/v1/ai/ask（${Object.keys(seed).length} 节，effort=${EFFORT}）`));
