// 本机跑 /v1/ai/ask（部署前验收用，2026-12-16）：**真 askRoute 代码**，只换三样依赖 ——
//   · 逐句：读本机 ~/.classlive/eval/ai_hub_20261216/sessions/<stem>.json，按 ai_hub_seed.json 映到服务器 s_…
//     （内存 R2 + 假账本「已结课」；句号与服务器上那份逐字相同，灌课时抽查过）；
//   · 钱包 / 限流：放行（这两样有 test-ai-ask.mjs 钉着）；
//   · 模型：上游链用线上同一份 askUpstream（cc → 截断加倍重试 → OpenRouter），cc 那一跳经线上 Worker 的
//     /v1/chat/completions（test key、调用类 ask、点名 cc + 档位 off），**每问花 1–2 次 test1 的 cc 调用**；
//     本机没有 OpenRouter 那一跳（见 localTransport）。
// 不碰线上 R2 / 账本，不写任何文件。
//
//   node scripts/ask-local.mjs [端口=8787]
//   CLASSLIVE_AI_ASK_URL=http://127.0.0.1:8787/v1/ai/ask python3 scripts/ai_hub_eval.py run --backend hub --name …
import http from "node:http";
import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { askRoute, askUpstream } from "../src/ai-ask.js";

const PORT = Number(process.argv[2] || 8787);
const EVAL = `${homedir()}/.classlive/eval`;
const WORKER = process.env.CL_WORKER || "https://asr.bldcam.page";
const KEY = readFileSync(`${homedir()}/.classlive/test-key`, "utf8").trim();
const INSTALL = readFileSync(`${homedir()}/.classlive/install-id`, "utf8").trim();   // 同本机桌面 / 基线跑量器，不多占设备名额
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
  const cc = async (body, ms) => {
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), ms + 15_000);   // 本机量真耗时：多等 15 s，不让本机先断
    try {
      const r = await fetch(`${WORKER}/v1/chat/completions`, {
        method: "POST", signal: ac.signal,
        headers: {
          authorization: `Bearer ${KEY}`, "content-type": "application/json", "x-classlive-install": INSTALL,
          "x-classlive-call": "ask", "x-classlive-route": "cc", "x-classlive-effort": EFFORT, "x-classlive-header-ms": "30000",
        },
        body: JSON.stringify({ ...body, reasoning_effort: EFFORT }),
      });
      const up = r.headers.get("x-classlive-up") || `http:${r.status}`;
      const tag = up.split(">")[0];                              // 只认 cc 那一段；后面退到哪家都不采用
      if (!r.ok || up !== "cmd:200") {
        await r.body?.cancel();
        if (up !== tag) console.error(`[ask-local] Worker 老链在 cc 之后还试了：${up}（不采用）`);
        return { ok: false, tag };
      }
      return { ok: true, json: await r.json(), tag };
    } catch (e) {
      return { ok: false, tag: `local:${e.name}` };
    } finally {
      clearTimeout(timer);
    }
  };
  return { forcedCc: false, headerMs: 0, ccReady: () => true, orReady: () => false, cc, or: async () => ({ ok: false, tag: "or:local-none" }) };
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
}).listen(PORT, "127.0.0.1", () => console.log(`ask-local: http://127.0.0.1:${PORT}/v1/ai/ask（${Object.keys(seed).length} 节，effort=${EFFORT}）`));
