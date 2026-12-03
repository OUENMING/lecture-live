// 网页只读调试通道 `/v1/admin/web/tail`（admin-tail.js）：游标推进、首轮只回最近几批、不回明文码、只读令牌放行。
import { test } from "node:test";
import assert from "node:assert/strict";
import { adminTail, mergeLineBatches, tailTelemetry } from "./src/admin-tail.js";
import { codeHashHex } from "./src/web-session-core.js";
import { ADMIN_RO_PATHS } from "./src/handler.js";

// 内存 R2：带 uploaded（按写入顺序递增）与 startAfter
function memR2() {
  const m = new Map();
  let clock = Date.UTC(2026, 11, 3, 3, 0, 0);
  return {
    m,
    put(k, v) { m.set(k, { v: String(v), uploaded: new Date(clock += 1000) }); },
    get: async (k) => (m.has(k) ? { text: async () => m.get(k).v } : null),
    list: async ({ prefix = "", limit = 1000, cursor, startAfter } = {}) => {
      let all = [...m.keys()].filter((k) => k.startsWith(prefix)).sort();
      if (startAfter) all = all.filter((k) => k > startAfter);
      const from = cursor ? all.indexOf(cursor) + 1 : 0;
      const page = all.slice(from, from + limit);
      const truncated = from + limit < all.length;
      return { objects: page.map((key) => ({ key, uploaded: m.get(key).uploaded })), truncated, cursor: truncated ? page.at(-1) : undefined };
    },
  };
}
const nd = (rows) => rows.map((r) => JSON.stringify(r)).join("\n") + "\n";
const NOW = Date.UTC(2026, 11, 3, 3, 30, 0);

async function setup() {
  const r2 = memR2();
  const codes = [{ name: "amy", code: "cl-amy-secret-1" }, { name: "bob", code: "cl-bob-secret-2" }];
  const hash = await codeHashHex("cl-amy-secret-1", 16);
  const sid = "s_0123456789ab";
  const live = [{ hash, session_id: sid, course: "ECON10770", started_at: "2026-12-03T03:00:00Z",
    last_line_at: "2026-12-03T03:20:00Z", high_water: 30, stale: false }];
  for (let i = 0; i < 10; i++) {
    r2.put(`web/${hash}/sessions/${sid}/lines-${i * 3 + 1}.json`,
      nd([1, 2, 3].map((k) => ({ seq: i * 3 + k, t: 0, en: `en ${i * 3 + k}`, zh: `中 ${i * 3 + k}` }))));
  }
  const tsid = "web-20261203-030000-aaaaaa";
  for (let i = 0; i < 30; i++) {
    r2.put(`telemetry/2026-12-03/amy/${tsid}/${1796260000000 + i * 1000}-ab${String(i).padStart(2, "0")}.ndjson`,
      nd([{ type: "zh", n: i, name: "amy", country: "IE", colo: "DUB" }]));
  }
  return { r2, codes, live, hash, sid, env: { WEB_DATA: r2 } };
}
const call = async (env, body, ctx) => (await adminTail(env, body, { ...ctx, now: NOW })).json();

test("T1 不给 name → live 表带码名、不带明文码", async () => {
  const s = await setup();
  const j = await call(s.env, {}, s);
  assert.equal(j.live.length, 1);
  assert.equal(j.live[0].name, "amy");
  assert.ok(!JSON.stringify(j).includes("secret"), "不许回明文通行码");
});

test("T2 首轮只回最近几批；带游标再拉只回新的；新写入的批下一轮能看到", async () => {
  const s = await setup();
  const a = await call(s.env, { name: "amy" }, s);
  assert.equal(a.session.session_id, s.sid);
  assert.deepEqual(a.lines.map((l) => l.seq), [13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30],
    "首轮 = 最近 6 批");
  assert.equal(a.events.length, 20, "遥测首轮 = 最近 20 批");
  assert.equal(a.events.at(-1).n, 29);
  assert.equal(a.events[0].name, undefined, "码名 / 机房这些重复字段去掉");
  const b = await call(s.env, { name: "amy", lines_since: a.lines_next, tel_after: a.tel_next }, s);
  assert.deepEqual([b.lines.length, b.events.length], [0, 0], "没有新的 → 空");
  s.r2.put(`web/${s.hash}/sessions/${s.sid}/lines-31.json`, nd([{ seq: 31, en: "new", zh: "新" }, { seq: 30, en: "fix", zh: "改" }]));
  s.r2.put(`telemetry/2026-12-03/amy/web-20261203-030000-aaaaaa/1796260099000-ffff.ndjson`, nd([{ type: "tr", n: 99 }]));
  const c = await call(s.env, { name: "amy", lines_since: b.lines_next, tel_after: b.tel_next }, s);
  assert.deepEqual(c.lines.map((l) => [l.seq, l.zh]), [[30, "改"], [31, "新"]], "改写过的旧句也会再出现");
  assert.deepEqual(c.events.map((e) => e.n), [99]);
});

test("T3 别的码的遥测不串；没在上课的码 session=null 但遥测照回", async () => {
  const s = await setup();
  s.r2.put("telemetry/2026-12-03/bob/web-20261203-040000-bbbbbb/1796260000000-0000.ndjson", nd([{ type: "pulse", n: 1 }]));
  const j = await call(s.env, { name: "bob" }, s);
  assert.equal(j.session, null);
  assert.deepEqual(j.lines, []);
  assert.deepEqual(j.events.map((e) => e.type), ["pulse"]);
  const a = await call(s.env, { name: "amy" }, s);
  assert.ok(a.events.every((e) => e.type === "zh"));
});

test("T4 坏输入：不认识的码名 404、非法名 / session_id 400", async () => {
  const s = await setup();
  assert.equal((await adminTail(s.env, { name: "nobody" }, s)).status, 404);
  assert.equal((await adminTail(s.env, { name: "A B" }, s)).status, 400);
  assert.equal((await adminTail(s.env, { name: "amy", session_id: "../x" }, s)).status, 400);
  assert.equal((await adminTail({}, { name: "amy" }, s)).status, 503);
});

test("T5 跨 UTC 零点：昨天目录里的游标之后，今天目录的新批也能拿到", async () => {
  const r2 = memR2();
  r2.put("telemetry/2026-12-02/amy/web-20261202-235900-cccccc/1796255990000-0001.ndjson", nd([{ n: 1 }]));
  r2.put("telemetry/2026-12-03/amy/web-20261202-235900-cccccc/1796256010000-0002.ndjson", nd([{ n: 2 }]));
  const first = await tailTelemetry(r2, "amy", "", NOW);
  assert.deepEqual(first.events.map((e) => e.n), [1, 2]);
  const again = await tailTelemetry(r2, "amy", "telemetry/2026-12-02/amy/web-20261202-235900-cccccc/1796255990000-0001.ndjson", NOW);
  assert.deepEqual(again.events.map((e) => e.n), [2]);
});

test("T5b 录音段：首轮只回最新 1 段，带游标只回新的，别的码的不串", async () => {
  const s = await setup();
  for (let n = 1; n <= 3; n++) s.r2.put(`audio/amy/web-20261203-030000-aaaaaa/${String(n).padStart(4, "0")}.webm`, "x");
  s.r2.put("audio/bob/web-20261203-030000-bbbbbb/0001.webm", "y");
  const a = await call(s.env, { name: "amy" }, s);
  assert.deepEqual(a.audio.map((o) => o.key.split("/").at(-1)), ["0003.webm"]);
  s.r2.put("audio/amy/web-20261203-030000-aaaaaa/0004.webm", "z");
  const b = await call(s.env, { name: "amy", audio_after: a.audio_next }, s);
  assert.deepEqual(b.audio.map((o) => o.key.split("/").at(-1)), ["0004.webm"]);
  const c = await call(s.env, { name: "amy", audio_after: b.audio_next }, s);
  assert.deepEqual(c.audio, []);
});

test("T6 mergeLineBatches：同 seq 后到的赢、坏行跳过", () => {
  assert.deepEqual(mergeLineBatches(['{"seq":2,"zh":"a"}\nxx\n', '{"seq":1,"zh":"b"}\n{"seq":2,"zh":"c"}\n'])
    .map((r) => [r.seq, r.zh]), [[1, "b"], [2, "c"]]);
});

test("T7 只读令牌可调 /v1/admin/web/tail", () => {
  assert.ok(ADMIN_RO_PATHS.has("/v1/admin/web/tail"));
});
