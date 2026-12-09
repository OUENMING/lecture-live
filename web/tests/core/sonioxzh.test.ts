// Soniox 自带翻译当中文草稿（实验开关，2026-12-09）：rt.py 把译文块按「到这块为止最后一个 final 原文 token」挂号，
// 封口时交给那句；句号后晚到的那块走 `zh_add` 补回去。消息顺序照 12-09 真流（tr.jsonl）：
// 原文 final 先到 → 同一句的译文块几十毫秒后单独一条消息到。
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import path from "node:path";
import { test } from "node:test";
import { EMPTY_PROJ, project, type Snapshot } from "../../src/lib/core/project.ts";

const corePy = path.resolve(import.meta.dirname, "../../static/core-py");

const PY = `
import json, sys
sys.path.insert(0, ${JSON.stringify(corePy)})
import rt
c = rt.RealtimeCore()
def en(t, s): return {"text": t, "start_ms": s, "end_ms": s + 250, "is_final": True, "translation_status": "original"}
def zh(t): return {"text": t, "is_final": True, "translation_status": "translation"}
msgs = [
  [en(" Today", 0), en(" we", 300)],
  [zh(" 今天我们")],
  [en(" talk", 600), en(" about", 900), en(" power.", 1200)],   # 句号 final → 这一拍就封口
  [zh(" 讲市场力量。")],                                        # 晚到：那句已经封了
  [en(" Next", 3000), en(" week", 3300)],
  [zh(" 下周")],
]
snaps = [json.loads(c.feed(json.dumps({"tokens": m}))) for m in msgs]
fin = json.loads(c.flush())
print(json.dumps({
  "sealed": [[s["text"].strip(), s.get("zh_draft", "")] for sn in snaps + [fin] for s in sn["sealed"]],
  "add": [sn["zh_add"] for sn in snaps],
  "draft": [sn["draft_zh"] for sn in snaps],
}, ensure_ascii=False))
`;

test("rt.py：译文块归到对的句子，晚到的走 zh_add，草稿槽只留下一句的", () => {
  const run = spawnSync("python3", ["-I", "-c", PY], { encoding: "utf8" });
  assert.equal(run.status, 0, run.stderr);
  const out = JSON.parse(run.stdout);
  assert.deepEqual(out.sealed, [
    ["Today we talk about power.", "今天我们"],
    ["Next week", "下周"],
  ]);
  assert.deepEqual(out.add, [[], [], [], [[1, "讲市场力量。"]], [], []]);
  assert.deepEqual(out.draft, ["", "今天我们", "", "", "", "下周"]);
});

test("投影：zh_draft → 行的 zhDraft，zh_add 补到那一行；没开翻译的快照不多键", () => {
  const base: Snapshot = { now: 1, draft: "", draft_start: null, n_msgs: 1, seq: 0, notice: null, sealed: [] };
  const a = project(EMPTY_PROJ, { ...base, sealed: [{ text: "a.", lang: "", start: 0, end: 1, zh_draft: "甲" }], draft_zh: "乙" });
  assert.equal(a.view.rows[0].zhDraft, "甲");
  assert.equal(a.view.draftZh, "乙");
  const b = project(a.state, { ...base, zh_add: [[1, "丙"]] });
  assert.equal(b.view.rows[0].zhDraft, "甲丙");
  const plain = project(EMPTY_PROJ, { ...base, sealed: [{ text: "a.", lang: "", start: 0, end: 1 }] });
  assert.ok(!("zhDraft" in plain.view.rows[0]));
  assert.ok(!("draftZh" in plain.view));
});
