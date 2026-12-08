// 实时翻译的「首字对冲」（2026-12-08 作者定）。
//
// 为什么：OpenRouter 偶尔慢（InferenceNet 失手 → OpenRouter 改派 Crusoe，中国区首字 0.9–1.2 s + 路由 0.27 s），
// 老做法是**干等 1.5 s 才换 DeepSeek**，那几句首字 2.1–2.2 s。对冲 = 主路 `hedgeMs`（默认 800 ms）还没出**正文首字**
// 就同时发备路，谁先出首字用谁，另一路立刻掐掉。出处：Dean & Barroso, "The Tail at Scale", CACM 2013
// （等到接近 p95 再发第二份，多花几个百分点的请求换掉长尾）；800 ms ≈ 香港这条线的 p97（近 8 天 >800 ms 3.16%）。
//
// ⚠️ 比的是**正文首字**，不是响应头：Crusoe 会先回头、过一百多毫秒才出字；DeepSeek 官方也是先回头。
//    按响应头比，备路会白白赢、把更快出字的主路掐掉（2026-12-08 都柏林实测 crusoe hdr 156 / first 235 ms）。
//    所以每一路都先 `peekFirst`：读到第一块带正文的 delta（或流结束）才算「到了」，已读的块原样回放给客户端。

/** 读到首字为止，返回一个能**从头回放**的 Response。首字前就出错（`data: {"error":…}`）→ 抛，让另一路赢。 */
export async function peekFirst(resp) {
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  const held = [];
  let buf = "", ended = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) { ended = true; break; }
    held.push(value);
    buf += dec.decode(value, { stream: true });
    let i, hit = false;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i).trim();
      buf = buf.slice(i + 1);
      if (!line.startsWith("data:")) continue;          // ": OPENROUTER PROCESSING" 之类的注释行
      const data = line.slice(5).trim();
      if (data === "[DONE]") { hit = true; break; }
      let o;
      try { o = JSON.parse(data); } catch { continue; }
      if (o?.error) throw Object.assign(new Error("stream_error"), { name: "StreamError" });
      const c = o?.choices?.[0];
      if (c?.delta?.content || c?.finish_reason) { hit = true; break; }
    }
    if (hit) break;
  }
  const stream = new ReadableStream({
    start(ctl) {
      for (const v of held) ctl.enqueue(v);
      if (ended) ctl.close();
    },
    async pull(ctl) {
      if (ended) return;
      const { value, done } = await reader.read();
      if (done) { ended = true; ctl.close(); } else ctl.enqueue(value);
    },
    cancel(reason) { return reader.cancel(reason); },
  });
  return new Response(stream, { status: resp.status, headers: resp.headers });
}

/**
 * 主路先发；`hedgeMs` 内主路没出首字（或已经失败）就发备路；谁先出首字用谁，输家 abort。
 * `primary(signal)` / `backup(signal)` 返回 fetch 的 Promise<Response>。
 * 返回 `{ up, winner: "primary"|"backup"|null, hedged, primaryStatus, backupStatus }`：
 *   up = 赢家已回放好的 Response；两路都失败 / 到了 `capMs` → up=null（调用方照旧退 DeepSeek）。
 *   *Status：数字 = 非 2xx 的状态码；"timeout" = 到 cap 被掐；"err" = 网络错 / 流内错；"" = 没发或被对方赢了掐掉。
 */
export function raceFirst({ primary, backup, hedgeMs, capMs }) {
  return new Promise((resolve) => {
    const st = { primary: "", backup: "" };
    const acs = {};
    let done = false, live = 0, hedged = false, timer = null, cap = null;
    const finish = (winner, up) => {
      if (done) return;
      done = true;
      clearTimeout(timer); clearTimeout(cap);
      for (const [k, ac] of Object.entries(acs)) if (k !== winner) ac.abort();
      resolve({ up, winner, hedged, primaryStatus: st.primary, backupStatus: st.backup });
    };
    const launch = (name, send) => {
      const ac = new AbortController();
      acs[name] = ac;
      live++;
      (async () => {
        const r = await send(ac.signal);
        if (!r.ok || !r.body) {
          st[name] = r.status;
          try { await r.body?.cancel(); } catch { /* 错误体不要了 */ }
          throw new Error("not_ok");
        }
        return peekFirst(r);
      })().then(
        (up) => { if (done) { try { up.body?.cancel(); } catch { /* 输了 */ } return; } finish(name, up); },
        (e) => {
          if (done) return;
          if (!st[name]) st[name] = e?.name === "AbortError" ? "timeout" : "err";
          live--;
          if (name === "primary" && !hedged) startBackup();
          else if (live === 0) finish(null, null);
        },
      );
    };
    const startBackup = () => {
      if (hedged || done) return;
      hedged = true;
      launch("backup", backup);
    };
    launch("primary", primary);
    timer = setTimeout(startBackup, hedgeMs);
    cap = setTimeout(() => {
      for (const k of Object.keys(acs)) if (!st[k]) st[k] = "timeout";
      finish(null, null);
    }, capMs);
  });
}
