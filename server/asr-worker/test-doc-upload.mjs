// BLDdoc 大文件上传（doc-upload.js，2026-12-14）。真 handler + 真 PassCore；R2 分片是内存替身（照 R2 的规矩：
// 除最后一片外 ≥5 MiB、uploadId 对不上 / 已完成 → NoSuchUpload）。
//
//   cd server/asr-worker && node --test test-doc-upload.mjs
//
// 钉住：认码（无码 401 / 吊销 403 / 60 s 缓存）、键归属（别的码拿到键也用不了）、分片号与单片上限、
// 分片体以流交给 R2（不读进内存）、complete 的大小核对、取原件 Range 续拉（206 / 416）、服务令牌、CORS 放 PUT。
import { test } from "node:test";
import assert from "node:assert/strict";
import worker from "./src/handler.js";
import { PassCore, UPLOAD_CREATE_PER_DAY } from "./src/passes-core.js";
import { PART_MAX, _resetWhoCache, parseKey, safeName } from "./src/doc-upload.js";

const TOKEN = "doc-service-token-0123456789";
const MiB = 1024 * 1024;

function memStorage() {
  const m = new Map();
  return {
    get: async (k) => (m.has(k) ? structuredClone(m.get(k)) : undefined),
    put: async (k, v) => {
      if (typeof k === "object") for (const [kk, vv] of Object.entries(k)) m.set(kk, structuredClone(vv));
      else m.set(k, structuredClone(v));
    },
    delete: async (k) => { for (const kk of [].concat(k)) m.delete(kk); },
    list: async ({ prefix = "" } = {}) => new Map([...m].filter(([k]) => k.startsWith(prefix)).sort()),
  };
}

function memR2() {
  const objs = new Map(), ups = new Map();
  const seen = { streams: 0, buffers: 0 };
  let n = 0;
  const puts = [];
  const handle = (key, uploadId) => ({
    async uploadPart(part, body) {
      if (uploadId === "boom") throw new Error("uploadPart: We encountered an internal error (10001)");
      const u = ups.get(uploadId);
      if (!u || u.key !== key) throw new Error("uploadPart: NoSuchUpload (10024)");
      if (body instanceof ReadableStream) seen.streams++; else seen.buffers++;
      const buf = new Uint8Array(await new Response(body).arrayBuffer());
      u.parts.set(part, buf);
      return { partNumber: part, etag: `e${part}-${buf.length}` };
    },
    async complete(list) {
      const u = ups.get(uploadId);
      if (!u || u.key !== key) throw new Error("complete: NoSuchUpload (10024)");
      const bufs = list.map((p, i) => {
        const b = u.parts.get(p.partNumber);
        if (!b || p.etag !== `e${p.partNumber}-${b.length}`) throw new Error("complete: InvalidPart (10025)");
        if (i < list.length - 1 && b.length < 5 * MiB) throw new Error("complete: EntityTooSmall (10011)");
        return b;
      });
      const all = new Uint8Array(bufs.reduce((s, b) => s + b.length, 0));
      let o = 0;
      for (const b of bufs) { all.set(b, o); o += b.length; }
      objs.set(key, all);
      ups.delete(uploadId);
      return { key, size: all.length };
    },
    async abort() { ups.delete(uploadId); },
  });
  return {
    objs, ups, seen, puts,
    async createMultipartUpload(key) { const id = `up${++n}`; ups.set(id, { key, parts: new Map() }); return { uploadId: id }; },
    resumeMultipartUpload: handle,
    async head(key) { const b = objs.get(key); return b ? { size: b.length } : null; },
    async get(key, opt = {}) {
      const b = objs.get(key);
      if (!b) return null;
      const off = opt.range?.offset ?? 0;
      return { body: new Response(b.slice(off)).body };
    },
    async delete(key) { objs.delete(key); },
    async put(k, v) { puts.push([k, v]); },
    async list({ prefix = "", cursor } = {}) {   // 一页 2 条，逼着调用方按 cursor 翻
      const keys = [...objs.keys()].filter((k) => k.startsWith(prefix)).sort();
      const at = cursor ? Number(cursor) : 0;
      const page = keys.slice(at, at + 2);
      const truncated = at + 2 < keys.length;
      return { objects: page.map((k) => ({ key: k, size: objs.get(k).length })), truncated, cursor: truncated ? String(at + 2) : undefined };
    },
  };
}

function harness(envExtra = {}) {
  _resetWhoCache();
  const storage = memStorage();
  const env = { DOC_SERVICE_TOKEN: TOKEN, WEB_DATA: memR2(), WEB_ORIGIN: "https://class.bldcam.page", ...envExtra };
  const core = new PassCore(storage, () => Date.UTC(2026, 11, 14, 12), env);
  const doCalls = [];
  env.PASSES = { idFromName: (x) => x, get: () => ({ fetch: async (u, init) => { doCalls.push(new URL(u).pathname); return core.handle(new Request(u, init)); } }) };
  const req = async (method, path, { auth, body, headers = {} } = {}) => {
    const init = { method, headers: { ...headers, ...(auth ? { authorization: auth } : {}) } };
    if (body !== undefined) {
      if (body instanceof Uint8Array) { init.body = body; init.headers["content-length"] = String(body.length); init.duplex = "half"; }
      else { init.body = JSON.stringify(body); init.headers["content-type"] = "application/json"; }
    }
    return worker.fetch(new Request(`https://w${path}`, init), env, { waitUntil() {} });
  };
  const admin = (path, body) => core.handle(new Request(`https://passes${path}`, { method: "POST", body: JSON.stringify(body) })).then((r) => r.json());
  return { env, req, admin, doCalls, core };
}

const bytes = (n, seed) => { const b = new Uint8Array(n); for (let i = 0; i < n; i++) b[i] = (i * 31 + seed) & 255; return b; };

async function upload(h, code, file, partSize, order) {
  const c = await (await h.req("POST", "/v1/doc/upload/create", { auth: `Bearer ${code}`, body: { name: "讲义 第3章.pdf", size: file.length } })).json();
  const n = Math.ceil(file.length / partSize);
  const done = [];
  for (const i of order ?? [...Array(n).keys()]) {
    const r = await h.req("PUT", `/v1/doc/upload/part?key=${encodeURIComponent(c.key)}&uploadId=${c.uploadId}&part=${i + 1}`,
      { auth: `Bearer ${code}`, body: file.slice(i * partSize, (i + 1) * partSize) });
    assert.equal(r.status, 200, await r.clone().text());
    done.push(await r.json());
  }
  return { ...c, done };
}

test("整条：create → 乱序分片 → complete → 后端整取 / Range 续拉 → 删", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "alice" });
  const file = bytes(12 * MiB + 123, 7);
  const u = await upload(h, code, file, 5 * MiB, [2, 0, 1]);
  assert.match(u.key, /^uploads\/alice\/\d{8}\/[0-9a-f]{16}-12583035\/讲义 第3章\.pdf$/);
  assert.equal(h.env.WEB_DATA.seen.streams, 3);           // 分片体是流，没被 Worker 读成 buffer
  assert.equal(h.env.WEB_DATA.seen.buffers, 0);
  const fin = await h.req("POST", "/v1/doc/upload/complete", { auth: `Bearer ${code}`, body: { key: u.key, uploadId: u.uploadId, parts: u.done } });
  assert.deepEqual(await fin.json(), { key: u.key, size: file.length });

  const full = await h.req("GET", `/v1/doc/blob?key=${encodeURIComponent(u.key)}`, { auth: `Bearer ${TOKEN}` });
  assert.equal(full.status, 200);
  assert.equal(full.headers.get("content-length"), String(file.length));
  assert.deepEqual(new Uint8Array(await full.arrayBuffer()), file);

  const off = 9 * MiB + 5;
  const part = await h.req("GET", `/v1/doc/blob?key=${encodeURIComponent(u.key)}`, { auth: `Bearer ${TOKEN}`, headers: { range: `bytes=${off}-` } });
  assert.equal(part.status, 206);
  assert.equal(part.headers.get("content-range"), `bytes ${off}-${file.length - 1}/${file.length}`);
  assert.deepEqual(new Uint8Array(await part.arrayBuffer()), file.slice(off));
  const past = await h.req("GET", `/v1/doc/blob?key=${encodeURIComponent(u.key)}`, { auth: `Bearer ${TOKEN}`, headers: { range: `bytes=${file.length}-` } });
  assert.equal(past.status, 416);

  assert.equal((await h.req("GET", `/v1/doc/blob?key=${encodeURIComponent(u.key)}`, { auth: `Bearer ${code}` })).status, 401);  // 通行码取不了原件
  assert.equal((await h.req("POST", "/v1/doc/blob/delete", { auth: `Bearer ${TOKEN}`, body: { key: u.key } })).status, 200);
  assert.equal(h.env.WEB_DATA.objs.size, 0);
  assert.equal((await h.req("GET", `/v1/doc/blob?key=${encodeURIComponent(u.key)}`, { auth: `Bearer ${TOKEN}` })).status, 404);
});

test("认码：无码 401、吊销 403、不认识 401；同码 60 s 内只问一次 DO", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "bob" });
  const create = (auth) => h.req("POST", "/v1/doc/upload/create", { auth, body: { name: "a.pdf", size: 10 } });
  assert.equal((await create(null)).status, 401);
  assert.equal((await create("Bearer cl-nobody-0123456789abcdef")).status, 401);
  assert.equal((await create(`Bearer ${code}`)).status, 200);
  assert.equal((await create(`Bearer ${code}`)).status, 200);
  assert.equal(h.doCalls.filter((p) => p === "/ai/who").length, 2);   // 不认识的码 1 次 + bob 第一次；bob 第二次走缓存
  const { code: c2 } = await h.admin("/admin/add", { name: "carol" });
  await h.admin("/admin/revoke", { code: c2 });
  assert.equal((await create(`Bearer ${c2}`)).status, 403);
  assert.equal([...h.doCalls].some((p) => p === "/ai/tel-gate" || p === "/ai/check"), false);   // 不走遥测限流、不登记设备
});

test("键归属与边界：别人的键 403、分片号越界 400、单片超限 413、超过单文件上限 413", async () => {
  const h = harness({ DOC_UPLOAD_MAX_BYTES: String(20 * MiB) });
  const { code: a } = await h.admin("/admin/add", { name: "alice" });
  const { code: b } = await h.admin("/admin/add", { name: "bob" });
  const c = await (await h.req("POST", "/v1/doc/upload/create", { auth: `Bearer ${a}`, body: { name: "x.pdf", size: 6 * MiB } })).json();
  const put = (who, part, body) => h.req("PUT", `/v1/doc/upload/part?key=${encodeURIComponent(c.key)}&uploadId=${c.uploadId}&part=${part}`, { auth: `Bearer ${who}`, body });
  assert.equal((await put(b, 1, bytes(10, 1))).status, 403);
  assert.equal((await h.req("POST", "/v1/doc/upload/complete", { auth: `Bearer ${b}`, body: { key: c.key, uploadId: c.uploadId, parts: [{ part: 1, etag: "x" }] } })).status, 403);
  assert.equal((await put(a, 3, bytes(10, 1))).status, 400);          // 6 MiB 最多 2 片
  assert.equal((await put(a, 0, bytes(10, 1))).status, 400);
  assert.equal((await put(a, 1, bytes(PART_MAX + 1, 1))).status, 413);
  assert.equal((await h.req("POST", "/v1/doc/upload/create", { auth: `Bearer ${a}`, body: { name: "y.pdf", size: 20 * MiB + 1 } })).status, 413);
  const bogus = await h.req("PUT", `/v1/doc/upload/part?key=${encodeURIComponent(c.key)}&uploadId=nope&part=1`, { auth: `Bearer ${a}`, body: bytes(10, 1) });
  assert.equal(bogus.status, 410);                                     // uploadId 过期 / 不对：让浏览器从头传
});

test("complete：拼出来的大小和 create 时说的不一样 → 409 且删掉；太小的中间片 → 400", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "dave" });
  const c = await (await h.req("POST", "/v1/doc/upload/create", { auth: `Bearer ${code}`, body: { name: "z.pdf", size: 8 * MiB } })).json();
  const p = await (await h.req("PUT", `/v1/doc/upload/part?key=${encodeURIComponent(c.key)}&uploadId=${c.uploadId}&part=1`, { auth: `Bearer ${code}`, body: bytes(6 * MiB, 3) })).json();
  const r = await h.req("POST", "/v1/doc/upload/complete", { auth: `Bearer ${code}`, body: { key: c.key, uploadId: c.uploadId, parts: [p] } });
  assert.equal(r.status, 409);
  assert.equal(h.env.WEB_DATA.objs.size, 0);

  const d = await (await h.req("POST", "/v1/doc/upload/create", { auth: `Bearer ${code}`, body: { name: "w.pdf", size: 3 * MiB } })).json();
  const put = async (n, len) => (await h.req("PUT", `/v1/doc/upload/part?key=${encodeURIComponent(d.key)}&uploadId=${d.uploadId}&part=${n}`, { auth: `Bearer ${code}`, body: bytes(len, n) })).json();
  const parts = [await put(1, 2 * MiB), await put(2, 1 * MiB)];
  assert.equal((await h.req("POST", "/v1/doc/upload/complete", { auth: `Bearer ${code}`, body: { key: d.key, uploadId: d.uploadId, parts } })).status, 400);
});

test("键与文件名：斜杠 / 点开头 / 控制字符清掉；parseKey 只认我们造的形状", () => {
  const evil = safeName("../../etc/passwd");
  assert.ok(!evil.includes("/") && !evil.startsWith("."), evil);
  assert.equal(safeName("a\u0000b/c.pdf"), "a_b_c.pdf");
  assert.equal(safeName(""), "file");
  assert.equal(parseKey("uploads/alice/20261214/0123456789abcdef-42/a.pdf").size, 42);
  assert.equal(parseKey("uploads/alice/20261214/0123456789abcdef-42/a/b.pdf"), null);
  assert.equal(parseKey("telemetry/x"), null);
});

test("CORS：上传那族预检放 POST / PUT；来源不对不放；blob 不给浏览器", async () => {
  const h = harness();
  const pre = (path, origin) => worker.fetch(new Request(`https://w${path}`, { method: "OPTIONS", headers: { origin, "access-control-request-method": "PUT" } }), h.env, { waitUntil() {} });
  const ok = await pre("/v1/doc/upload/part", "https://class.bldcam.page");
  assert.equal(ok.status, 204);
  assert.match(ok.headers.get("access-control-allow-methods"), /PUT/);
  assert.equal((await pre("/v1/doc/upload/part", "https://evil.example")).headers.get("access-control-allow-origin"), null);
  assert.equal((await pre("/v1/doc/blob", "https://class.bldcam.page")).headers.get("access-control-allow-origin"), null);
});


test("每码 R2 占用上限：已有 3.9 GB 再开 200 MB → 413 code_quota；别的码的不算；翻页加总", async () => {
  const h = harness();
  const { code: a } = await h.admin("/admin/add", { name: "alice" });
  const { code: b } = await h.admin("/admin/add", { name: "bob" });
  const GB = 1024 ** 3;
  for (let i = 0; i < 3; i++) h.env.WEB_DATA.objs.set(`uploads/alice/20261214/000000000000000${i}-1/x${i}.pdf`, { length: 1.3 * GB });
  h.env.WEB_DATA.objs.set("uploads/bob/20261214/0000000000000009-1/y.pdf", { length: 3 * GB });
  h.env.WEB_DATA.objs.set("web/hash/sessions/s/audio.webm", { length: 3 * GB });   // 桶里别的前缀不算进谁
  const create = (code, size) => h.req("POST", "/v1/doc/upload/create", { auth: `Bearer ${code}`, body: { name: "n.pdf", size } });
  const r = await create(a, 200 * 1024 ** 2);
  assert.equal(r.status, 413);
  assert.equal((await r.json()).reason, "code_quota");
  assert.equal((await create(a, 50 * 1024 ** 2)).status, 200);    // 3.9 GB + 50 MB 还在 4 GB 内
  assert.equal((await create(b, 200 * 1024 ** 2)).status, 200);    // bob 3 GB + 200 MB
});

test("每码每天开上传次数：第 21 次 → 429；隔天重置", async () => {
  let now = Date.UTC(2026, 11, 14, 12);
  const h = harness();
  h.core.now = () => now;
  const { code } = await h.admin("/admin/add", { name: "carol", days: 30 });
  const create = () => h.req("POST", "/v1/doc/upload/create", { auth: `Bearer ${code}`, body: { name: "n.pdf", size: 10 } });
  for (let i = 0; i < UPLOAD_CREATE_PER_DAY; i++) assert.equal((await create()).status, 200);
  const r = await create();
  assert.equal(r.status, 429);
  assert.equal((await r.json()).reason, "rate");
  now += 86400000;
  assert.equal((await create()).status, 200);
});

test("R2 认不出的报错：503，并记一条遥测（不只 console）", async () => {
  const h = harness();
  const { code } = await h.admin("/admin/add", { name: "erin" });
  const c = await (await h.req("POST", "/v1/doc/upload/create", { auth: `Bearer ${code}`, body: { name: "z.pdf", size: 10 } })).json();
  const r = await h.req("PUT", `/v1/doc/upload/part?key=${encodeURIComponent(c.key)}&uploadId=boom&part=1`, { auth: `Bearer ${code}`, body: bytes(10, 1) });
  assert.equal(r.status, 503);
  const tel = h.env.WEB_DATA.puts.filter(([k]) => k.startsWith("telemetry/"));
  assert.equal(tel.length, 1);
  assert.match(tel[0][1], /"event":"doc_upload_r2_error".*internal error/);
  assert.match(tel[0][0], /\/erin\//);
});
