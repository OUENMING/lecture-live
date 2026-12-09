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
  [en(" talk", 600), en(" about", 900), en(" market", 1000), en(" power.", 1200)],   # 句号 final → 这一拍就封口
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
    ["Today we talk about market power.", "今天我们"],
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

// 碎句合并（开了 Soniox 翻译才有）：短句扣住，紧接着有话就并进下一句；停下来了（1 s 没下一句开头）就单独放出。
const PY_MERGE = `
import json, sys
sys.path.insert(0, ${JSON.stringify(corePy)})
import rt
c = rt.RealtimeCore()
def en(t, s): return {"text": t, "start_ms": s, "end_ms": s + 250, "is_final": True, "translation_status": "original"}
def zh(t): return {"text": t, "is_final": True, "translation_status": "translation"}
def feed(toks, wall): return json.loads(c.feed(json.dumps({"tokens": toks, "_wall": wall})))
out = []
def take(sn): out.extend(s["text"].strip() for s in sn["sealed"])
feed([zh(" 嗨")], 0.1)               # 见到译文 token = 开了翻译
sn = feed([en(" Okay?", 0)], 0.5); take(sn); held_draft = sn["draft"].strip()
take(feed([zh(" 好吗？")], 0.55))
take(feed([dict(en(" So", 600), is_final=False)], 0.9))   # 下文的头几个词先以 non-final 到（真流每 0.1–0.2 s 一条）
take(feed([en(" So", 600), en(" we", 900), en(" start", 1200), en(" with", 1500), en(" a", 1800), en(" monopoly", 2100), en(" market.", 2400)], 2.8))
take(feed([en(" Right?", 5000)], 5.3))
take(feed([], 5.9))                 # 扣了 0.6 s：还在等
mid = list(out)
take(feed([], 6.5))                 # 扣满 1 s 没听到下文：放出
print(json.dumps({"out": out, "mid": mid, "held_draft": held_draft}))
`;

test("rt.py 碎句合并：紧接着的短句并进下一句；停下来 1 s 就单独放出；扣着时英文留在草稿行", () => {
  const run = spawnSync("python3", ["-I", "-c", PY_MERGE], { encoding: "utf8" });
  assert.equal(run.status, 0, run.stderr);
  const r = JSON.parse(run.stdout);
  assert.equal(r.held_draft, "Okay?", "扣住的短句要留在草稿行，不能从屏幕上消失");
  assert.deepEqual(r.mid, ["Okay? So we start with a monopoly market."]);
  assert.deepEqual(r.out, ["Okay? So we start with a monopoly market.", "Right?"]);
});

test("rt.py 碎句合并只在开了翻译时生效：没有译文 token 的流照旧逐句出", () => {
  const PY = PY_MERGE.replace('take(feed([zh(" 好吗？")], 0.55))', "").replace('feed([zh(" 嗨")], 0.1)', "");
  const run = spawnSync("python3", ["-I", "-c", PY], { encoding: "utf8" });
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(JSON.parse(run.stdout).out, ["Okay?", "So we start with a monopoly market.", "Right?"]);
});

