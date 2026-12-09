// 2026-12-09 判据（续 test-web-terms-auto.mjs）：WebTerms / WebTermsPool 两个 DO 的 auto 层。
// 直接 new 真类 + 内存 storage（同 test-web-terms.mjs 的路子），不走 HTTP —— 路由用例在
// test-web-terms-auto-http.mjs。
//   cd server/asr-worker && node --test test-web-terms-auto-do.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { WebTerms, WebTermsPool } from "./src/web-terms.js";

const T0 = Date.UTC(2026, 11, 9, 9);
const call = (core, p, payload) =>
  core.fetch(new Request(`https://do${p}`, payload === undefined ? undefined : {
    method: "POST", body: JSON.stringify(payload),
  }));
const j = async (r) => ({ status: r.status, body: await r.json() });

function memStorage() {
  const m = new Map();
  return {
    map: m,
    get: async (k) => (m.has(k) ? structuredClone(m.get(k)) : undefined),
    put: async (k, v) => { m.set(k, structuredClone(v)); },
    delete: async (k) => { for (const kk of [].concat(k)) m.delete(kk); },
    list: async ({ prefix = "" } = {}) => new Map([...m].filter(([k]) => k.startsWith(prefix))),
  };
}

test("DO /auto → /all：merged text = text ∪ auto；updated_at 只在真变化时动", async () => {
  const d = new WebTerms({ storage: memStorage() }, {});
  await call(d, "/put", { course: "ECON10770", text: "边际效用", share: true, updated_at: T0 });
  let all = await j(await call(d, "/all"));
  assert.equal(all.body.courses.ECON10770.text, "边际效用");
  assert.equal(all.body.courses.ECON10770.auto, undefined, "没 auto 的老课不加字段（旧客户端零感知）");

  const wr = await j(await call(d, "/auto", {
    course: "ECON10770", sid: "s_1", now: T0 + 100,
    terms: [{ en: "Shutdown Price", zh: "停业价格" }, { en: "边际效用", zh: "x" }],
  }));
  assert.deepEqual(wr.body, { course: "ECON10770", added: 1, bumped: 0, dup_sid: false, share: true },
    "码级 share 没记录过 = 默认开（与客户端默认一致）");
  all = await j(await call(d, "/all"));
  assert.equal(all.body.courses.ECON10770.text, "边际效用", "返工 C：text 只回手写原文，不并 auto");
  assert.deepEqual(all.body.courses.ECON10770.auto,
    [{ en: "Shutdown Price", zh: "停业价格", n: 1 }], "auto 另附：已减墓碑、只带 en/zh/n");
  assert.equal(all.body.courses.ECON10770.updated_at, T0 + 100, "并入动了 updated_at（pull 才拉得到）");
  assert.deepEqual(all.body.courses.ECON10770.auto_del, []);

  // 同 sid 重并：幂等，updated_at 不动
  await call(d, "/auto", { course: "ECON10770", sid: "s_1", now: T0 + 200,
    terms: [{ en: "Shutdown Price", zh: "别的" }] });
  all = await j(await call(d, "/all"));
  assert.equal(all.body.courses.ECON10770.updated_at, T0 + 100);
  assert.equal(all.body.courses.ECON10770.auto[0].zh, "停业价格", "重并不改 zh");
});

test("DO /put 不抹 auto 层：旧 PUT 行为（响应形状）不变，auto/auto_del 原样保留", async () => {
  const d = new WebTerms({ storage: memStorage() }, {});
  await call(d, "/auto", { course: "微观", sid: "s_1", now: T0, terms: [{ en: "A", zh: "甲" }] });
  const wr = await j(await call(d, "/put", { course: "微观", text: "手写", share: true, updated_at: T0 + 10 }));
  assert.deepEqual(wr.body, { course: "微观", updated_at: T0 + 10 }, "PUT 响应一字不差");
  const all = await j(await call(d, "/all"));
  assert.equal(all.body.courses.微观.text, "手写", "手写原文原样");
  assert.equal(all.body.courses.微观.auto.length, 1, "auto 层照在");
  // 同 text 幂等 PUT：也不动 auto
  const wr2 = await j(await call(d, "/put", { course: "微观", text: "手写", share: true, updated_at: T0 + 20 }));
  assert.equal(wr2.body.updated_at, T0 + 10, "幂等不刷新");
  const all2 = await j(await call(d, "/all"));
  assert.equal(all2.body.courses.微观.auto.length, 1);
});

test("DO /auto-del：删自动词 → 墓碑立住、/all 不再回它、重并不复活", async () => {
  const d = new WebTerms({ storage: memStorage() }, {});
  await call(d, "/auto", { course: "ECON10770", sid: "s_1", now: T0,
    terms: [{ en: "A", zh: "甲" }, { en: "B", zh: "乙" }] });
  const wr = await j(await call(d, "/auto-del", { course: "ECON10770", en: "a", now: T0 + 5 }));
  assert.deepEqual(wr.body, { course: "ECON10770", deleted: 1 });
  let all = await j(await call(d, "/all"));
  assert.deepEqual(all.body.courses.ECON10770.auto, [{ en: "B", zh: "乙", n: 1 }], "删掉的从 auto 里拿掉");
  assert.deepEqual(all.body.courses.ECON10770.auto_del, ["a"]);
  // 同一节重并（改名路径）：A 已是墓碑 → 不复活；B 的 sid 已见过 → 不双计
  await call(d, "/auto", { course: "ECON10770", sid: "s_2", now: T0 + 6, terms: [{ en: "A" }] });
  all = await j(await call(d, "/all"));
  assert.deepEqual(all.body.courses.ECON10770.auto, [{ en: "B", zh: "乙", n: 1 }]);
  // 重复 auto-del：不动写也不报错
  const wr2 = await j(await call(d, "/auto-del", { course: "ECON10770", en: "a", now: T0 + 7 }));
  assert.deepEqual(wr2.body, { course: "ECON10770", deleted: 0 });
});

test("Pool /auto：增量并进这枚码的贡献，不覆盖 /set 写的手写内容；termKey 去重", async () => {
  const p = new WebTermsPool({ storage: memStorage() }, {});
  await call(p, "/set", { course_key: "ECON10770", hash: "h1", text: "Game Theory", updated_at: T0 });
  const wr = await j(await call(p, "/auto", {
    course_key: "ECON10770", hash: "h1", terms: ["game  theory", "Deadweight Loss", "", "x".repeat(81)],
  }));
  assert.equal(wr.body.added, 1, "撞词 / 空 / 超长都不进");
  const listed = await j(await call(p, "/list?pre=share%3AECON10770%3A"));
  assert.deepEqual(listed.body.entries.map((e) => e.text), ["Game Theory\nDeadweight Loss"]);
  // 没绑过的码直接 /auto：新贡献
  const wr2 = await j(await call(p, "/auto", { course_key: "ECON10770", hash: "h2", terms: ["Beta"] }));
  assert.equal(wr2.body.added, 1);
  const again = await j(await call(p, "/auto", { course_key: "ECON10770", hash: "h2", terms: ["Beta"] }));
  assert.equal(again.body.added, 0, "同词再来不重复占行");
});

test("DO 码级 share：/put 记最近一次 PUT 的值，/auto 回它（返工 B）", async () => {
  const d = new WebTerms({ storage: memStorage() }, {});
  // 没 PUT 过：默认开
  let wr = await j(await call(d, "/auto", { course: "ECON10770", sid: "s_1", now: T0, terms: [{ en: "A" }] }));
  assert.equal(wr.body.share, true);
  // PUT share=false → 关
  await call(d, "/put", { course: "ECON10770", text: "手写", share: false, updated_at: T0 + 1 });
  wr = await j(await call(d, "/auto", { course: "ECON10770", sid: "s_2", now: T0 + 2, terms: [{ en: "B" }] }));
  assert.equal(wr.body.share, false);
  // 幂等重放同一段 PUT：share 也照最近一次记（不早退）
  await call(d, "/put", { course: "ECON10770", text: "手写", share: true, updated_at: T0 + 3 });
  wr = await j(await call(d, "/auto", { course: "ECON10770", sid: "s_3", now: T0 + 4, terms: [{ en: "C" }] }));
  assert.equal(wr.body.share, true);
  // 码级：另一门课的 PUT share=false 也把这枚码关上
  await call(d, "/put", { course: "微观", text: "x", share: false, updated_at: T0 + 5 });
  wr = await j(await call(d, "/auto", { course: "ECON10770", sid: "s_4", now: T0 + 6, terms: [{ en: "D" }] }));
  assert.equal(wr.body.share, false, "share 是码级一个值，不分课");
});

test("DO /auto 最小形状检查：course 缺 / terms 不是数组 → 400", async () => {
  const d = new WebTerms({ storage: memStorage() }, {});
  assert.equal((await j(await call(d, "/auto", { terms: [] }))).status, 400);
  assert.equal((await j(await call(d, "/auto", { course: "X", terms: "A" }))).status, 400);
  assert.equal((await j(await call(d, "/auto-del", { course: "X", en: "  " }))).status, 400);
});
