// 本机跑 /v1/web/ask（部署前验收用，2026-12-16）：**真 askRoute 代码**，只换三样依赖 ——
//   · 逐句：读本机 ~/.classlive/eval/ai_hub_20261216/sessions/<stem>.json，按 ai_hub_seed.json 映到服务器 s_…
//     （内存 R2 + 假账本「已结课」；句号与服务器上那份逐字相同，灌课时抽查过）；
//   · 钱包 / 限流：放行（这两样有 test-ai-ask.mjs 钉着）；
//   · 模型：经线上 Worker 的 /v1/chat/completions，test key、调用类 ask、点名 cc + 档位 off（同基线的发法），
//     所以**每问花一次 test1 的 cc 调用**；Worker 不会退 DeepSeek（点名上游不换备用通道）。
// 不碰线上 R2 / 账本，不写任何文件。
//
//   node scripts/ask-local.mjs [端口=8787]
//   CLASSLIVE_AI_ASK_URL=http://127.0.0.1:8787/v1/web/ask python3 scripts/ai_hub_eval.py run --backend hub --name …
import http from "node:http";
import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { askRoute } from "../src/ai-ask.js";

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

async function callModel(_env, body, { deadline }) {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), Math.max(1000, deadline - Date.now()) + 15_000);   // 本机量真耗时：多等 15 s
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
    if (!r.ok) return { ok: false, up };
    const j = await r.json();
    return { ok: /^cmd:200/.test(up), content: j.choices?.[0]?.message?.content, usage: j.usage, up };
  } catch (e) {
    return { ok: false, up: `local:${e.name}` };
  } finally {
    clearTimeout(timer);
  }
}

http.createServer(async (req, res) => {
  const chunks = [];
  for await (const c of req) chunks.push(c);
  const request = new Request(`http://127.0.0.1:${PORT}${req.url}`, {
    method: req.method, headers: req.headers, body: req.method === "POST" ? Buffer.concat(chunks) : undefined,
  });
  if (req.method !== "POST" || !req.url.startsWith("/v1/web/ask")) { res.writeHead(404); res.end(); return; }
  const ev = { name: "test1", up: "" };
  const out = await askRoute(request, env, { waitUntil: () => {} }, ev, { hash: HASH, code: "local" }, { passes, callModel });
  res.writeHead(out.status, Object.fromEntries(out.headers));
  res.end(Buffer.from(await out.arrayBuffer()));
}).listen(PORT, "127.0.0.1", () => console.log(`ask-local: http://127.0.0.1:${PORT}/v1/web/ask（${Object.keys(seed).length} 节，effort=${EFFORT}）`));
