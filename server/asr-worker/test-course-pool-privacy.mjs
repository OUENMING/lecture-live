// 词池出口的隐私闸：别人的贡献只放出 ≥2 枚码写过的词；seed 照放（2026-12-09）。
import test from "node:test";
import assert from "node:assert/strict";
import { poolDocsShareable, coursePoolDf } from "./src/web-terms-core.js";

test("只有一枚码写过的词不出池；两枚码都写过的出；seed 照放", () => {
  const docs = [
    { hash: "a", lines: ["call option", "Alice Wong"] },
    { hash: "b", lines: ["Call Option", "strike price"] },
    { hash: null, lines: ["strike price", "futures"] },
  ];
  const out = poolDocsShareable(docs);
  assert.deepEqual(out, [["call option"], ["Call Option", "strike price"], ["strike price", "futures"]]);
  const df = coursePoolDf({}, out).df;
  assert.equal(df["alice wong"], undefined);
  assert.equal(df["call option"], 2);
});

test("同一枚码在两门课各写一次，仍只算一个人", () => {
  const out = poolDocsShareable([{ hash: "a", lines: ["私事"] }, { hash: "a", lines: ["私事"] }]);
  assert.deepEqual(out, [[], []]);
});
