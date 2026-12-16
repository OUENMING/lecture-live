#!/usr/bin/env python3
"""`recap_ref`：课前回顾要点的出处（R1 收尾，纯函数 + 假 chat，不联网）。

    ClassLive.app/Contents/MacOS/python tests/test_recap_ref.py

钉住什么：
 1. 候选检索：括号里的英文术语 / 中文名都能找到句子；只沾泛词的不当候选；最多 CAND_MAX 句
 2. 模型只能从这条自己的候选里挑：别条的句号、编造的句号、bool、超过 3 句都被丢掉
 3. 每个挑中的句号造一个带原话引文的 Ref（record_ref 形状闸能过、resolve_ref 核得上）
 4. 失败一律降级为空：没 chat / chat 抛 / 回包坏 / 没候选 → seqs 与 refs 都是 []，不抛
 5. 额外调用 ≤ 1 次
"""
from __future__ import annotations

import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import record_ref  # noqa: E402
import recap_ref  # noqa: E402

SID = "s_3f9a1c2e7b40"
LINES = [
    {"seq": 10, "t": 100.0, "en": "Good morning everyone.", "zh": "大家早上好。"},
    {"seq": 11, "t": 104.0, "en": "Today we look at the price elasticity of demand.", "zh": "今天我们看需求的价格弹性。"},
    {"seq": 12, "t": 110.0, "en": "Price elasticity of demand measures how much quantity responds to price.",
     "zh": "需求价格弹性衡量需求量对价格的反应程度。"},
    {"seq": 14, "t": 120.0, "en": "For example, insulin has very inelastic demand.", "zh": "比如胰岛素的需求非常缺乏弹性。"},
    {"seq": 15, "t": 130.0, "en": "Now let's move on to the tax wedge.", "zh": "现在我们来看税收楔子。"},
    {"seq": 16, "t": 140.0, "en": "A tax drives a wedge between what buyers pay and sellers receive.",
     "zh": "税在买方支付的价格和卖方收到的价格之间打入一个楔子。"},
    {"seq": 17, "t": 150.0, "en": "The demand for coffee is high in the morning.", "zh": "早上咖啡的需求很高。"},
]
P_ELAS = {"name": "需求价格弹性（price elasticity of demand）", "explain": "价格变 1%，需求量变百分之几"}
P_TAX = {"name": "税收楔子（tax wedge）", "explain": "买方付的和卖方收的之间的差"}
P_NONE = {"name": "货币乘数（money multiplier）", "explain": "这节没讲"}


def fake_chat(picks, calls=None):
    def chat(system, user, max_tokens):
        if calls is not None:
            calls.append((system, user, max_tokens))
        return {"picks": picks}
    return chat


class Candidates(unittest.TestCase):
    def test_finds_by_english_and_chinese(self):
        got = [ln["seq"] for ln in recap_ref.candidates(P_ELAS, LINES)]
        self.assertEqual(got[:2], [12, 11], "整句短语命中的排前，同分按句号")
        self.assertNotIn(10, got)
        self.assertIn(16, [ln["seq"] for ln in recap_ref.candidates(P_TAX, LINES)])

    def test_one_word_of_a_phrase_is_not_a_candidate(self):
        # 「price discrimination」只沾上 price 一个词（1 分 < MIN_SCORE）：讲弹性的句子不该进候选
        got = [ln["seq"] for ln in recap_ref.candidates({"name": "（price discrimination）", "explain": ""}, LINES)]
        self.assertEqual(got, [])

    def test_cap_and_empty_point(self):
        filler = [{"seq": i, "en": f"unrelated sentence number {i}", "zh": "无关"} for i in range(100, 160)]
        many = filler + [{"seq": i, "en": "tax wedge again", "zh": ""} for i in range(1, 12)]
        self.assertEqual(len(recap_ref.candidates(P_TAX, many)), recap_ref.CAND_MAX)
        self.assertEqual(recap_ref.candidates({"name": "", "explain": "x"}, LINES), [])


class Attach(unittest.TestCase):
    def test_picks_become_seqs_and_verified_refs(self):
        calls: list = []
        rec = {"points": [dict(P_ELAS), dict(P_TAX)]}
        recap_ref.attach(rec, LINES, sid=SID, chat=fake_chat(
            [{"point": 1, "seqs": [16, 12, 12]}, {"point": 2, "seqs": [16]}], calls))
        self.assertEqual(len(calls), 1, "额外调用只有一次")
        p1, p2 = rec["points"]
        self.assertEqual(p1["seqs"], [12], "16 不在弹性的候选里（讲的是税）→ 丢；重复去掉")
        self.assertEqual(p2["seqs"], [16])
        for p in (p1, p2):
            self.assertEqual([r["seq"][0] for r in p["refs"]], p["seqs"])
            for r in p["refs"]:
                record_ref.format_ref(r)
                self.assertEqual(record_ref.resolve_ref(r, LINES)[0], "verified")
                self.assertEqual(r["sid"], SID)
        self.assertEqual(p1["refs"][0]["t"], [110.0, 110.0])
        self.assertEqual(p1["name"], P_ELAS["name"], "原字段不动")

    def test_model_cannot_cite_outside_its_own_candidates(self):
        rec = {"points": [dict(P_ELAS), dict(P_TAX)]}
        recap_ref.attach(rec, LINES, sid=SID, chat=fake_chat([
            {"point": 1, "seqs": [16, 999, True, "12", 11, 12, 13]},   # 16 是另一条的；999 / 13 不存在
            {"point": 2, "seqs": [15, 16, 17, 18]},
            {"point": 7, "seqs": [12]},                                # 没有第 7 条
        ]))
        self.assertEqual(rec["points"][0]["seqs"], [11, 12])
        self.assertEqual(rec["points"][1]["seqs"], [15, 16])

    def test_at_most_three(self):
        many = [{"seq": i, "en": "the tax wedge here", "zh": ""} for i in range(1, 9)] + \
            [{"seq": i, "en": f"something else {i}", "zh": ""} for i in range(20, 60)]
        rec = {"points": [dict(P_TAX)]}
        recap_ref.attach(rec, many, sid=SID, chat=fake_chat([{"point": 1, "seqs": [1, 2, 3, 4, 5]}]))
        self.assertEqual(rec["points"][0]["seqs"], [1, 2, 3])

    def test_degrades_to_empty(self):
        def boom(*_a):
            raise RuntimeError("down")
        for chat, lines in [(None, LINES), (boom, LINES), (fake_chat("bad"), LINES),
                            (lambda *a: ["x"], LINES), (fake_chat([{"point": 1, "seqs": [12]}]), [])]:
            rec = {"points": [dict(P_ELAS)], "stars": ["s"]}
            recap_ref.attach(rec, lines, sid=SID, chat=chat)
            self.assertEqual((rec["points"][0]["seqs"], rec["points"][0]["refs"]), ([], []))
            self.assertEqual(rec["stars"], ["s"])

    def test_no_candidates_means_no_call(self):
        calls: list = []
        rec = {"points": [dict(P_NONE)]}
        recap_ref.attach(rec, LINES, sid=SID, chat=fake_chat([], calls))
        self.assertEqual(calls, [])
        self.assertEqual(rec["points"][0]["seqs"], [])

    def test_bad_sid_drops_refs(self):
        rec = {"points": [dict(P_TAX)]}
        recap_ref.attach(rec, LINES, sid="bad sid!", chat=fake_chat([{"point": 1, "seqs": [16]}]))
        self.assertEqual((rec["points"][0]["seqs"], rec["points"][0]["refs"]), ([], []))

    def test_prompt_lists_only_candidates_with_seq(self):
        calls: list = []
        recap_ref.attach({"points": [dict(P_TAX)]}, LINES, sid=SID, chat=fake_chat([], calls))
        user = calls[0][1]
        self.assertIn("[16] A tax drives a wedge", user)
        self.assertNotIn("Good morning", user)


if __name__ == "__main__":
    unittest.main()
