// 真运行时里的大文件上传（doc-upload.js）：Miniflare 的真 R2 分片接口，16 MiB 一片的请求体以流交给 uploadPart。
// node 那边的内存替身管不到的：R2 绑定真接受 request.body（定长流）、真拼接、真 Range 读。
// CPU 时间本机量不了（workerd 里计时器只在 I/O 处前进）；线上 `wrangler tail` 每条事件带 cpuTime，部署后看那里（DEPLOY.md）。
import { exports } from "cloudflare:workers";
import { describe, expect, it } from "vitest";

const BASE = "https://asr.example";
const SERVICE = "Bearer test-doc-service-token";
const MiB = 1024 * 1024;
const call = (path, init = {}) => exports.default.fetch(`${BASE}${path}`, init);

function bytes(n, seed) {
  const b = new Uint8Array(n);
  for (let i = 0; i < n; i += 4096) b[i] = (i / 4096 + seed) & 255;
  return b;
}

describe("BLDdoc 分片上传在 workerd 里", () => {
  it("16 MiB + 16 MiB + 尾片 → complete → Range 续拉 → 删", async () => {
    const add = await call("/v1/admin/add", { method: "POST", headers: { authorization: "Bearer test-admin-token" }, body: JSON.stringify({ name: "zzup", days: 1 }) });
    const { code } = await add.json();
    const auth = { authorization: `Bearer ${code}` };
    const size = 32 * MiB + 777;
    const c = await (await call("/v1/doc/upload/create", { method: "POST", headers: { ...auth, "content-type": "application/json" }, body: JSON.stringify({ name: "big.pdf", size }) })).json();
    expect(c.key).toMatch(/^uploads\/zzup\//);
    const parts = [];
    const t0 = Date.now();
    for (const [i, len] of [[1, 16 * MiB], [2, 16 * MiB], [3, 777]]) {
      const r = await call(`/v1/doc/upload/part?key=${encodeURIComponent(c.key)}&uploadId=${encodeURIComponent(c.uploadId)}&part=${i}`,
        { method: "PUT", headers: { ...auth, "content-length": String(len) }, body: bytes(len, i) });
      expect(r.status).toBe(200);
      parts.push(await r.json());
    }
    console.log(`[doc-upload] 3 片 32 MiB 本机墙钟 ${Date.now() - t0} ms（含本机 R2 落盘，不是 CPU 时间）`);
    const fin = await call("/v1/doc/upload/complete", { method: "POST", headers: { ...auth, "content-type": "application/json" }, body: JSON.stringify({ key: c.key, uploadId: c.uploadId, parts }) });
    expect(await fin.json()).toEqual({ key: c.key, size });

    const off = 16 * MiB + 1;
    const r = await call(`/v1/doc/blob?key=${encodeURIComponent(c.key)}`, { headers: { authorization: SERVICE, range: `bytes=${off}-` } });
    expect(r.status).toBe(206);
    expect(r.headers.get("content-range")).toBe(`bytes ${off}-${size - 1}/${size}`);
    const got = new Uint8Array(await r.arrayBuffer());
    expect(got.length).toBe(size - off);
    expect(got[4096 - 1]).toBe(bytes(16 * MiB, 2)[4096]);   // off 落在第 2 片第 1 字节，got[4095] = 第 2 片下标 4096

    expect((await call("/v1/doc/blob/delete", { method: "POST", headers: { authorization: SERVICE }, body: JSON.stringify({ key: c.key }) })).status).toBe(200);
    expect((await call(`/v1/doc/blob?key=${encodeURIComponent(c.key)}`, { headers: { authorization: SERVICE } })).status).toBe(404);
  });
});
