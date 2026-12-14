// 真运行时冒烟：Worker 按 wrangler.toml 起得来；发码（Passes DO）→ 网页开课（WebSessions DO，
// 顺带 RunnerHub 通知）→ 列表读回来，全程走真 DO 存储。网络上游（Soniox / DeepSeek）一个都不碰。
import { exports } from "cloudflare:workers";
import { describe, expect, it } from "vitest";

const BASE = "https://asr.example";
const ORIGIN = "https://class.bldcam.page"; // = wrangler.toml [vars] WEB_ORIGIN
const INSTALL = "0123456789abcdef0123456789abcdef";

const call = (path, init = {}) => exports.default.fetch(`${BASE}${path}`, init);
const admin = (path, body) =>
  call(path, { method: "POST", headers: { authorization: "Bearer test-admin-token", "content-type": "application/json" }, body: JSON.stringify(body) });
const web = (code, path, init = {}) =>
  call(path, {
    ...init,
    headers: { authorization: `Bearer ${code}`, "x-classlive-client": "web", origin: ORIGIN, "x-classlive-install": INSTALL, "content-type": "application/json", ...init.headers },
  });

describe("asr-worker 在 workerd 里", () => {
  it("管理接口没令牌 → 401", async () => {
    const r = await call("/v1/admin/list", { method: "POST", body: "{}" });
    expect(r.status).toBe(401);
  });

  it("发码 → 列表里有（Passes DO 真存储往返）", async () => {
    const add = await admin("/v1/admin/add", { name: "zztest", days: 1 });
    expect(add.status).toBe(200);
    const { code } = await add.json();
    expect(code).toMatch(/^cl-zztest-[0-9a-f]{16}$/);
    const list = await (await admin("/v1/admin/list", {})).json();
    expect(JSON.stringify(list)).toContain(code);
  });

  it("网页开课：新建 201、同一幂等键重放 200 同一节、列表读得回来", async () => {
    const { code } = await (await admin("/v1/admin/add", { name: "zztest", days: 1 })).json();
    const open = (idem) =>
      web(code, "/v1/web/session", { method: "POST", headers: { "idempotency-key": idem }, body: JSON.stringify({ course: "ZZTEST101", started_at: new Date().toISOString() }) });
    const a = await open("idem-1");
    expect(a.status).toBe(201);
    const { session_id } = await a.json();
    expect(session_id).toMatch(/^s_[0-9a-f]{12}$/);
    const b = await open("idem-1");
    expect(b.status).toBe(200);
    expect((await b.json()).session_id).toBe(session_id);
    const list = await web(code, "/v1/web/sessions", { method: "GET" });
    expect(list.status).toBe(200);
    expect(JSON.stringify(await list.json())).toContain(session_id);
  });

  it("网页接口：来源不对 → 403，没码 → 401", async () => {
    const { code } = await (await admin("/v1/admin/add", { name: "zztest", days: 1 })).json();
    expect((await web(code, "/v1/web/sessions", { method: "GET", headers: { origin: "https://evil.example" } })).status).toBe(403);
    expect((await call("/v1/web/sessions")).status).toBe(401);
  });

  it("BLDdoc：AI 钱包查 / 记账走真 Passes DO 存储，遥测落真 R2", async () => {
    const doc = (path, body) =>
      call(path, { method: "POST", headers: { authorization: "Bearer test-doc-service-token", "content-type": "application/json" }, body: JSON.stringify(body) });
    const { code } = await (await admin("/v1/admin/add", { name: "docsmoke" })).json();
    expect((await doc("/v1/doc/check", { code })).status).toBe(200);
    // 按天的闸跟真实日期走（今天几号决定 day_fen），所以只钉关系：fen_left = min(月剩, 日剩)，记 7 分少 7 分
    const c0 = await (await doc("/v1/doc/check", { code })).json();
    expect(c0).toMatchObject({ ok: true, name: "docsmoke", month_fen: 1000, used_fen: 0, day_used_fen: 0 });
    expect(c0.fen_left).toBe(Math.min(1000, c0.day_fen));
    const u = await (await doc("/v1/doc/usage", { code, fen: 7, pages: 2 })).json();
    expect(u).toEqual({ ok: true, fen_left: c0.fen_left - 7, limit: c0.limit });
    const row = (await (await admin("/v1/admin/list", {})).json()).codes.find((c) => c.code === code);
    expect(row.ai_used_fen).toBe(7);
    expect(row.ai_by.doc.pages).toBe(2);
    const t = await doc("/v1/doc/telemetry", { name: "docsmoke", session_id: "doc-20261213-120000-abcdef", events: [{ t: 1, type: "doc_open" }] });
    expect(t.status).toBe(204);
    const r = await call("/v1/doc/check", { method: "POST", headers: { authorization: `Bearer ${code}` }, body: JSON.stringify({ code }) });
    expect(r.status).toBe(401);
  });
});
