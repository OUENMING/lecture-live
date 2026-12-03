// 网页端**只读调试通道**（2026-12-03，作者要；测试用户已授权）：在作者电脑上实时看某个网页用户正在上的课。
// 桌面那条是本机 Unix socket（debug_ctl.py），网页用户在自己浏览器里，只能经 Worker 看服务器已经收到的东西：
//   · 逐句（en / zh 正文）：网页每 10 句或 30 s 才传一批（live/sync.ts）→ 比用户屏幕**晚 ≤30 s**
//   · 遥测事件（延迟 / 断线 / 电平 / 同步状态，不带正文）：约每秒一批 → 近实时
//     其中 `zh` 事件逐句带延迟拆分：seal_ms（说完 → 英文封口）、zh_ms（封口 → 中文首字）、total_ms
//   · 录音段（网页本来就在传，60 s 一段 webm，30 天删）：只回键名清单，正文用 `/v1/admin/web/get` 下
// **只看、不控制**：不往用户浏览器发任何东西。回包不带明文通行码。
// 调用：`POST /v1/admin/web/tail`（只读令牌可调）；客户端 tools/clweb.py 每几秒轮询一次，带上回包里的游标。
import { SESSION_ID_RE, codeHashHex } from "./web-session-core.js";

const NAME_RE = /^[a-z0-9]{1,16}$/;
const HASH_RE = /^[0-9a-f]{16}$/;
const LIST_PAGES_MAX = 5;      // 一次轮询最多 list 几页（每页 1000 个对象）—— 子请求预算
const LINE_OBJS_MAX = 40;      // 一次最多 get 几个逐句批
const TEL_OBJS_MAX = 120;      // 一次最多 get 几个遥测批
const FIRST_LINE_OBJS = 6;     // 第一次轮询（没游标）只回最近几批，别把整节课倒出来
const FIRST_TEL_OBJS = 20;

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });

/** UTC 日 `YYYY-MM-DD`（遥测键按它分目录，同 web-telemetry.js 的 day()）。 */
export function utcDay(ms) {
  return new Date(ms).toISOString().slice(0, 10);
}

/** 逐句批（ndjson）→ 按 seq 合并：同 seq 后到的批赢（同 runner-routes.linesRoute 的语义）。 */
export function mergeLineBatches(texts) {
  const rows = new Map();
  for (const text of texts) {
    for (const line of String(text || "").split("\n")) {
      if (!line.trim()) continue;
      let row;
      try { row = JSON.parse(line); } catch { continue; }
      if (Number.isInteger(row?.seq)) rows.set(row.seq, row);
    }
  }
  return [...rows.keys()].sort((a, b) => a - b).map((k) => rows.get(k));
}

/** 遥测批 → 事件（去掉每条都一样的字段：码名 / 机房 / 国家）。 */
export function flattenTelemetry(texts) {
  const out = [];
  for (const text of texts) {
    for (const line of String(text || "").split("\n")) {
      if (!line.trim()) continue;
      let e;
      try { e = JSON.parse(line); } catch { continue; }
      if (!e || typeof e !== "object") continue;
      const { name: _n, country: _c, colo: _k, ...rest } = e;
      out.push(rest);
    }
  }
  return out;
}

async function listAll(r2, opts) {
  const objs = [];
  let cursor;
  for (let i = 0; i < LIST_PAGES_MAX; i++) {
    const page = await r2.list({ ...opts, limit: 1000, cursor });
    objs.push(...page.objects);
    if (!page.truncated || !page.cursor) break;
    cursor = page.cursor;
  }
  return objs;
}

async function getTexts(r2, keys) {
  const texts = [];
  for (let i = 0; i < keys.length; i += 16) {
    texts.push(...await Promise.all(keys.slice(i, i + 16).map(async (k) => {
      const o = await r2.get(k);
      return o ? o.text() : "";
    })));
  }
  return texts;
}

const upMs = (o) => (o?.uploaded ? new Date(o.uploaded).getTime() : 0);

/** 逐句：该课的批里 uploaded > since 的（没游标 → 最近 FIRST_LINE_OBJS 批）。回 `{lines, next}`。 */
export async function tailLines(r2, hash, sid, since) {
  const objs = (await listAll(r2, { prefix: `web/${hash}/sessions/${sid}/lines-` }))
    .sort((a, b) => upMs(a) - upMs(b));
  let pick = since > 0 ? objs.filter((o) => upMs(o) > since) : objs.slice(-FIRST_LINE_OBJS);
  pick = pick.slice(0, LINE_OBJS_MAX);   // 按上传顺序取最早的一段，剩下的下一次轮询再拿（游标只推到这里）
  const next = pick.length ? Math.max(...pick.map(upMs)) : since;
  return { lines: mergeLineBatches(await getTexts(r2, pick.map((o) => o.key))), next };
}

/** 遥测：`telemetry/<日>/<码名>/` 下 key > after 的（键 = 会话目录 + rx_at，字典序即时间序）。回 `{events, next}`。 */
export async function tailTelemetry(r2, name, after, now) {
  const days = [...new Set([utcDay(now - 86400e3), utcDay(now)])];
  let keys = [];
  for (const d of days) {
    const prefix = `telemetry/${d}/${name}/`;
    const startAfter = after && after.startsWith(prefix) ? after : undefined;
    if (after && !startAfter && after > prefix) continue;   // 游标已经在这天之后
    const objs = await listAll(r2, startAfter ? { prefix, startAfter } : { prefix });
    keys.push(...objs.map((o) => o.key));
  }
  keys = keys.filter((k) => !after || k > after).sort();
  if (!after) keys = keys.slice(-FIRST_TEL_OBJS);
  keys = keys.slice(0, TEL_OBJS_MAX);
  return { events: flattenTelemetry(await getTexts(r2, keys)), next: keys.length ? keys.at(-1) : (after || "") };
}

/** 录音段：`audio/<码名>/` 下 key > after 的（键 = 会话目录 + 补零段号，字典序即时间序）。首轮只回最新 1 段。 */
export async function tailAudio(r2, name, after) {
  const prefix = `audio/${name}/`;
  const startAfter = after && after.startsWith(prefix) ? after : undefined;
  const objs = await listAll(r2, startAfter ? { prefix, startAfter } : { prefix });
  let pick = objs.filter((o) => !startAfter || o.key > startAfter);
  if (!startAfter) pick = pick.slice(-1);
  return {
    audio: pick.map((o) => ({ key: o.key, size: o.size ?? null, uploaded: o.uploaded ? new Date(o.uploaded).toISOString() : null })),
    next: pick.length ? pick.at(-1).key : (after || ""),
  };
}

/**
 * 主入口。`codes` = Passes `/admin/list` 的 codes（带明文 code，只在这里换 hash、不往外回）；`live` = hub 的 live 表。
 * body：
 *   `{}`                         → `{live: [{name, hash, session_id, course, started_at, last_line_at, high_water, stale}]}`
 *   `{name, lines_since, tel_after, audio_after, session_id?}`
 *     → `{name, session, lines, lines_next, events, tel_next, audio, audio_next}`
 *     （不给 session_id → 用这个码 live 表里那节；没在上课 → session=null、lines 空，遥测照回）
 */
export async function adminTail(env, body, { codes, live, now = Date.now() }) {
  if (!env?.WEB_DATA) return json({ error: "upstream", detail: "web_data" }, 503);
  const byHash = new Map();
  for (const c of Array.isArray(codes) ? codes : []) {
    if (!c?.code || !NAME_RE.test(String(c.name || ""))) continue;
    byHash.set(await codeHashHex(c.code, 16), String(c.name));
  }
  const liveRows = (Array.isArray(live) ? live : []).map((v) => ({
    name: byHash.get(v.hash) ?? null, hash: v.hash, session_id: v.session_id, course: v.course,
    started_at: v.started_at, last_line_at: v.last_line_at, high_water: v.high_water, stale: !!v.stale,
  }));
  const name = String(body?.name || "");
  if (!name) return json({ live: liveRows });
  if (!NAME_RE.test(name)) return json({ error: "bad_body", detail: "name" }, 400);
  const hash = [...byHash].find(([, n]) => n === name)?.[0];
  if (!hash || !HASH_RE.test(hash)) return json({ error: "not_found", detail: "name" }, 404);

  const wantSid = String(body?.session_id || "");
  if (wantSid && !SESSION_ID_RE.test(wantSid)) return json({ error: "bad_body", detail: "session_id" }, 400);
  const session = wantSid
    ? (liveRows.find((v) => v.session_id === wantSid) || { name, hash, session_id: wantSid })
    : (liveRows.filter((v) => v.hash === hash).sort((a, b) => (a.started_at < b.started_at ? 1 : -1))[0] || null);

  const since = Number(body?.lines_since) || 0;
  const tl = session ? await tailLines(env.WEB_DATA, hash, session.session_id, since) : { lines: [], next: since };
  const tt = await tailTelemetry(env.WEB_DATA, name, String(body?.tel_after || ""), now);
  const ta = await tailAudio(env.WEB_DATA, name, String(body?.audio_after || ""));
  return json({
    name, session, lines: tl.lines, lines_next: tl.next, events: tt.events, tel_next: tt.next,
    audio: ta.audio, audio_next: ta.next,
  });
}
