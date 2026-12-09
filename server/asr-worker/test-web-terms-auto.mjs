// 2026-12-09 判据：每节课笔记术语自动存回（docs/PLAN-web-terms-auto-20261209.md）——
// 纯规则表驱动测试（mergeAuto / personalTerms / autoRows / isUnnamed / checkAutoTerms）。
// DO / 咨询行 / 路由的端到端用例在 test-web-terms-auto-http.mjs（第 2、3 步补）。
//   cd server/asr-worker && node --test test-web-terms-auto.mjs
import { readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  AUTO_MAX, AUTO_SIDS_MAX, AUTO_ZH_MAX, SESSION_TERMS_MAX, UNNAMED_COURSE,
  autoRows, checkAutoTerms, isUnnamed, mergeAuto, personalTerms,
} from "./src/web-terms-core.js";

// ⭐ 2026-12-09 返工 C：personalTerms 与网页客户端的同名纯函数（web/src/lib/terms/personal.ts）
//    **同口径**，两边跑同一组数 —— 这份 JSON 是唯一真源，网页侧的 personal.test.ts 读同一份。
const SHARED_CASES = JSON.parse(readFileSync(
  new URL("../../web/tests/terms/personal-cases.json", import.meta.url), "utf8"));

const T0 = 1_000_000;

// ---------- isUnnamed ----------
test("isUnnamed：空 / 未命名是占位；空白折起来也算；真课名不是", () => {
  for (const [c, want] of [
    ["", true], [null, true], [undefined, true], ["  ", true],
    [UNNAMED_COURSE, true], [" 未命名 ", true],
    ["ECON10770", false], ["微观经济学", false], ["未命名课", false],
  ]) {
    assert.equal(isUnnamed(c), want, JSON.stringify(c));
  }
});

// ---------- mergeAuto：表驱动 ----------
test("mergeAuto：并入 / 去重 / n 累加 / text 已有 / 墓碑 / zh 取最新非空", () => {
  const entry = {
    text: "边际效用\nopportunity cost",
    auto: [{ en: "Game Theory", zh: "博弈论", n: 1, first_sid: "s_a", last_at: T0 }],
    auto_del: ["Dead Loss"],
    auto_sids: ["s_a"],
  };
  const r = mergeAuto(entry, [
    { en: "game  theory", zh: "对局论" },          // termKey 撞 auto 里的 Game Theory → n+1、zh 换新
    { en: "边际效用", zh: "x" },                    // text 已有 → 不进
    { en: "Opportunity   Cost", zh: "" },           // text 已有（大小写空白折叠）→ 不进
    { en: "dead loss", zh: "x" },                   // 墓碑 → 不进
    { en: "Shutdown Price", zh: "停业价格" },       // 新词 → n=1
    { en: "  ", zh: "y" },                          // 空条目 → 丢
    { en: "x".repeat(81) },                         // 超长 → 丢
  ], "s_b", T0 + 100);
  assert.equal(r.added, 1);
  assert.equal(r.bumped, 1);
  assert.equal(r.entry.updated_at, T0 + 100, "有变化才动 updated_at");
  assert.deepEqual(r.entry.auto_sids, ["s_a", "s_b"]);
  const gt = r.entry.auto.find((a) => a.en === "Game Theory");
  assert.equal(gt.n, 2, "同词再来 n+1");
  assert.equal(gt.zh, "对局论", "zh 取最新非空");
  assert.equal(gt.first_sid, "s_a", "first_sid 不动");
  assert.equal(gt.last_at, T0 + 100);
  const sp = r.entry.auto.find((a) => a.en === "Shutdown Price");
  assert.deepEqual(sp, { en: "Shutdown Price", zh: "停业价格", n: 1, first_sid: "s_b", last_at: T0 + 100 });
  assert.equal(r.entry.auto.length, 2, "text 已有 / 墓碑的都没进 auto");
  assert.equal(r.entry.text, entry.text, "用户手写 text 一字不动");
});

test("mergeAuto：同 sid 重并幂等（PUT 重试 / 改名重并不双计）", () => {
  const r1 = mergeAuto({}, [{ en: "A", zh: "甲" }], "s_1", T0);
  assert.equal(r1.added, 1);
  const r2 = mergeAuto(r1.entry, [{ en: "A", zh: "乙" }, { en: "B" }], "s_1", T0 + 1);
  assert.equal(r2.dupSid, true, "sid 见过就原样返回");
  assert.equal(r2.entry, r1.entry, "同一个对象，调用方不写回");
  const r3 = mergeAuto(r1.entry, [{ en: "A" }], "s_2", T0 + 2);
  assert.equal(r3.added, 0);
  assert.equal(r3.bumped, 1, "另一节同词 → n+1");
});

test("mergeAuto：同一个词三节各报一次 → n=3（runner 全量上报，按节数排序才护得住）", () => {
  // ⭐ 2026-12-09 返工 A：runner 改报笔记术语行的全部词 —— 词进 auto 后下节 context 预写进
  // <work>/glossary，差集永远为空、n 停在 1；全量上报后同词每节 n+1，同一节重报仍不变。
  let entry = {};
  for (const sid of ["s_1", "s_2", "s_3"])
    entry = mergeAuto(entry, [{ en: "Deadweight Loss", zh: "无谓损失" }], sid, T0).entry;
  assert.equal(entry.auto[0].n, 3, "三节各报一次 → n=3");
  const again = mergeAuto(entry, [{ en: "deadweight loss", zh: "新译" }], "s_3", T0 + 9);
  assert.equal(again.dupSid, true, "同一节重报 → n 不变");
  assert.equal(again.entry.auto[0].n, 3);
});

test("mergeAuto：zh 只在非空时覆盖；空 zh 不抹旧译名", () => {
  const r1 = mergeAuto({}, [{ en: "A", zh: "甲" }], "s_1", T0);
  const r2 = mergeAuto(r1.entry, [{ en: "A", zh: "" }], "s_2", T0 + 1);
  assert.equal(r2.entry.auto[0].zh, "甲");
});

test("mergeAuto：≤300 淘汰 —— 先丢 n 最小里最老的；新词天然被保", () => {
  const auto = Array.from({ length: AUTO_MAX }, (_, i) => ({
    en: `old${i}`, zh: "", n: 1, first_sid: "", last_at: T0 + i,
  }));
  const entry = { text: "", auto, auto_del: [], auto_sids: [] };
  const r = mergeAuto(entry, [{ en: "brand new", zh: "新词" }], "s_x", T0 + AUTO_MAX + 50);
  assert.equal(r.entry.auto.length, AUTO_MAX, "封顶不超");
  assert(r.entry.auto.some((a) => a.en === "old0" === false), "最老的 n=1 先走");
  assert(r.entry.auto.every((a) => a.en !== "old0"), "last_at 最小的被淘汰");
  assert(r.entry.auto.some((a) => a.en === "brand new"), "新词保住");
  const old1 = r.entry.auto.find((a) => a.en === "old1");
  assert.equal(old1.n, 1, "没动别人的 n");
  // n 大的不被淘汰：只有 2 个 n=5，全塞满后它们必须在
  const auto2 = Array.from({ length: AUTO_MAX - 2 }, (_, i) => ({ en: `o${i}`, n: 1, first_sid: "", last_at: T0 }));
  auto2.push({ en: "big1", n: 5, first_sid: "", last_at: T0 }, { en: "big2", n: 5, first_sid: "", last_at: T0 });
  const r2 = mergeAuto({ text: "", auto: auto2, auto_del: [], auto_sids: [] },
    [{ en: "new1" }, { en: "new2" }, { en: "new3" }], "s_y", T0 + 99);
  assert(r2.entry.auto.some((a) => a.en === "big1") && r2.entry.auto.some((a) => a.en === "big2"),
    "n=5 的高频词不淘汰，丢的是 n=1 里最老的");
  assert.equal(r2.entry.auto.length, AUTO_MAX);
});

test("mergeAuto：auto_sids FIFO 封顶；没有变化就不动 updated_at", () => {
  const entry = { text: "A", auto: [], auto_del: [], auto_sids: [], updated_at: 123 };
  const r = mergeAuto(entry, [{ en: "A" }], "s_1", T0);   // A 已在 text → 什么都不变
  assert.equal(r.entry.updated_at, 123, "无谓不刷新（同 /put 的纪律）");
  const sids = Array.from({ length: AUTO_SIDS_MAX }, (_, i) => `s_${i}`);
  const r2 = mergeAuto({ text: "", auto: [], auto_del: [], auto_sids: sids }, [{ en: "B" }], "s_new", T0);
  assert.equal(r2.entry.auto_sids.length, AUTO_SIDS_MAX);
  assert.equal(r2.entry.auto_sids[0], "s_1", "最老的 sid 让位");
  assert.equal(r2.entry.auto_sids.at(-1), "s_new");
});

// ---------- personalTerms / autoRows ----------
test("autoRows：减墓碑、按 n 降序（同 n 保持进层顺序）、没有 en 的丢", () => {
  const rows = autoRows({
    auto: [{ en: "C", n: 1 }, { en: "B", n: 5 }, { en: "Y", n: 2 }, { en: "X", n: 2 },
      { en: "D", n: 9 }, { zh: "没有 en" }],
    auto_del: ["d"],
  });
  assert.deepEqual(rows.map((a) => a.en), ["B", "Y", "X", "C"]);
  assert.deepEqual(autoRows({}), [], "空 entry → 空数组");
});

test("personalTerms：text 在前、auto 按 n 降序、减 auto_del、撞 text 的不重复", () => {
  const entry = {
    text: "边际效用\n机会成本",
    auto: [
      { en: "C", n: 1 }, { en: "B", n: 5 }, { en: "A", n: 3 },
      { en: "机会成本", n: 9 },                 // 撞 text → 不重复出现
      { en: "D", n: 9 },                        // 墓碑 → 减掉
    ],
    auto_del: ["d"],
  };
  assert.deepEqual(personalTerms(entry), ["边际效用", "机会成本", "B", "A", "C"]);
  assert.deepEqual(personalTerms({}), [], "空 entry → 空数组");
  assert.deepEqual(personalTerms({ text: "x", auto: [{ en: "x" }] }), ["x"], "auto 与 text 撞词只留 text 那份");
  // max 截断：text 就够长时 auto 一条都不进（/all 拼的 text 永远过 500 条闸）
  assert.deepEqual(personalTerms({ text: "a\nb", auto: [{ en: "z", n: 9 }] }, { max: 2 }), ["a", "b"]);
});

// ⭐ 返工 C：与网页客户端 personalTerms(text, auto) 同一组数（web/tests/terms/personal-cases.json）
test("personalTerms：与网页客户端同口径 —— 两边同一组表（personal-cases.json）", () => {
  for (const c of SHARED_CASES) {
    assert.deepEqual(personalTerms({ text: c.text, auto: c.auto, auto_del: c.auto_del }),
      c.want, c.name);
  }
});

// ---------- checkAutoTerms ----------
test("checkAutoTerms：形状 / 清洗 / 去重 / 上限，course 允许空与未命名", () => {
  assert.deepEqual(checkAutoTerms({ terms: [{ en: " A ", zh: " 甲 " }] }),
    { course: "", terms: [{ en: "A", zh: "甲" }] }, "course 缺省 = 空，照样收");
  assert.deepEqual(checkAutoTerms({ course: UNNAMED_COURSE, terms: [{ en: "A" }, { en: "a" }] }),
    { course: UNNAMED_COURSE, terms: [{ en: "A" }] }, "termKey 同词算一个；zh 空就不带字段");
  assert.equal(checkAutoTerms({ terms: [{ en: "A", zh: "x".repeat(999) }] }).terms[0].zh.length, AUTO_ZH_MAX);
  assert.equal(checkAutoTerms({ course: "x".repeat(81), terms: [{ en: "A" }] }).error, "bad_body");
  assert.equal(checkAutoTerms(null).detail, "body");
  assert.equal(checkAutoTerms({ terms: [] }).detail, "terms");
  assert.equal(checkAutoTerms({ terms: "A" }).detail, "terms");
  assert.equal(checkAutoTerms({ terms: [{ en: "A" }, "B"] }).detail, "terms");
  assert.equal(checkAutoTerms({ terms: [{ zh: "只有中文" }] }).detail, "terms", "en 空全丢 → 拒");
  assert.equal(checkAutoTerms({ terms: Array.from({ length: SESSION_TERMS_MAX + 1 }, () => ({ en: "x" })) }).error,
    "too_large");
  const long = Array.from({ length: SESSION_TERMS_MAX }, (_, i) => ({ en: `t${i}` }));
  assert.equal(checkAutoTerms({ terms: long }).terms.length, SESSION_TERMS_MAX, "正好 60 条收");
});
