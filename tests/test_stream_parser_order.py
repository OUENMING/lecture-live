#!/usr/bin/env python3
"""两行输出**倒序**（先 EN: 后 ZH:）时，EN 行不许混进中文 —— 全离线。

    ClassLive.app/Contents/MacOS/python tests/test_stream_parser_order.py

⭐ 2026-12-03：deepseek-flash 偶发倒序输出

    EN: The world and where, where heading and so on.
    ZH: 世界以及哪里，哪里的走向等等。

`_StreamParser` 在 wait_zh 攒满 24 字仍没见 `ZH:` → 整段当中文进 in_zh，之后的 `ZH:` 也
拼进中文、en 段为空 → 回退 ASR 原文，屏上中文行显示 "EN: …"。
网页 `web/src/lib/translate/format.ts` 的 `TwoLineParser` 是逐条搬运，同一组用例在那里重写一遍。
"""
from __future__ import annotations

import pathlib
import random
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from translator import _StreamParser  # noqa: E402

RAW = "The world and where, where heading and so on."
EN_LINE = "The world and where, where heading and so on."
ZH_LINE = "世界以及哪里，哪里的走向等等。"
EN_BLOCK = "EN: " + EN_LINE + "\n"
ZH_BLOCK = "ZH: " + ZH_LINE + "\n"


def run(deltas, raw=RAW, collect=False):
    """喂 delta；collect=True 时同时收回调吐出来的中文 / 英文。"""
    zh_out: list[str] = []
    en_out: list[str] = []
    p = _StreamParser(zh_out.append, en_out.append)
    for d in deltas:
        p.feed(d)
    r = p.result(raw)
    return (r, "".join(zh_out), "".join(en_out)) if collect else r


def assert_reversed(tc: unittest.TestCase, r, zh_out=None) -> None:
    """倒序的期望：en = EN 段，zh = ZH 段，两边都不含标记。"""
    tc.assertEqual(r.zh, ZH_LINE)
    tc.assertEqual(r.en_fixed, EN_LINE)
    for s in (r.zh, r.en_fixed):
        tc.assertNotIn("EN:", s)
        tc.assertNotIn("EN：", s)
        tc.assertNotIn("ZH:", s)
        tc.assertNotIn("ZH：", s)
        tc.assertFalse(s.upper().startswith("EN"), s)
    if zh_out is not None:                      # 流式：中文回调里不许先闪英文
        tc.assertNotIn("EN:", zh_out)
        tc.assertNotIn("world", zh_out)


class Reversed(unittest.TestCase):
    """先 EN: 后 ZH: —— 整块 / 逐字符 / 随机切块三种喂法。"""

    TEXT = EN_BLOCK + ZH_BLOCK

    def test_whole_block(self):
        r, zh_out, en_out = run([self.TEXT], collect=True)
        assert_reversed(self, r, zh_out)
        self.assertIn("world", en_out)          # EN 段确实走了 on_en
        self.assertIn("世界", zh_out)

    def test_char_by_char(self):
        r, zh_out, en_out = run(list(self.TEXT), collect=True)
        assert_reversed(self, r, zh_out)
        self.assertIn("world", en_out)

    def test_random_chunks(self):
        rnd = random.Random(20261204)          # 定种子：失败可复现
        for _ in range(60):
            cuts, i = [], 0
            while i < len(self.TEXT):
                n = rnd.randint(1, 7)
                cuts.append(self.TEXT[i:i + n])
                i += n
            r, zh_out, en_out = run(cuts, collect=True)
            assert_reversed(self, r, zh_out)
            self.assertIn("world", en_out)

    def test_fullwidth_colon(self):
        text = "EN： " + EN_LINE + "\nZH： " + ZH_LINE + "\n"
        r, zh_out, _ = run([text], collect=True)
        assert_reversed(self, r, zh_out)
        r2 = run(list(text), collect=True)[0]
        assert_reversed(self, r2)

    def test_reversed_with_leading_noise(self):
        """模型先絮叨几句再倒序 —— 前缀噪声不必进中文，但标记绝不能留。"""
        r = run(["Here you go:\n" + EN_BLOCK + ZH_BLOCK])
        self.assertEqual(r.zh, ZH_LINE)
        self.assertEqual(r.en_fixed, EN_LINE)

    def test_short_reversed_does_not_wait_for_24(self):
        """EN 段很短、总数不到 24 字：也得按倒序处理（不许等 24 字兜底）。"""
        r = run(["EN: The price rises.\nZH: 价格上涨。\n"], raw="The price rises.")
        self.assertEqual(r.zh, "价格上涨。")
        self.assertEqual(r.en_fixed, "The price rises.")

    def test_marker_split_across_chunks(self):
        """`E` + `N: …` 与 `Z` + `H: …` 都被切开。"""
        for text in (self.TEXT, "EN: " + EN_LINE + "\nZH: " + ZH_LINE + "\n"):
            deltas, i = [], 1
            while i < len(text):
                deltas.append(text[i - 1:i + 1])
                i += 2
            if deltas and deltas[-1] != text[-1:]:
                deltas.append(text[-1:])
            r = run(deltas)
            assert_reversed(self, r)


class Forward(unittest.TestCase):
    """正序回归：现行为逐字不变。"""

    def test_forward_whole_block(self):
        r = run(["ZH: " + ZH_LINE + "\nEN: " + EN_LINE])
        self.assertEqual(r.zh, ZH_LINE)
        self.assertEqual(r.en_fixed, EN_LINE)

    def test_forward_streaming(self):
        text = "ZH: " + ZH_LINE + "\nEN: " + EN_LINE
        p = _StreamParser(lambda s: None, lambda s: None)
        for c in text:
            p.feed(c)
        r = p.result(RAW)
        self.assertEqual(r.zh, ZH_LINE)
        self.assertEqual(r.en_fixed, EN_LINE)

    def test_forward_fullwidth(self):
        r = run(["ZH：" + ZH_LINE + "\nEN：" + EN_LINE])
        self.assertEqual(r.zh, ZH_LINE)
        self.assertEqual(r.en_fixed, EN_LINE)


class NoMarker(unittest.TestCase):
    """完全无标记：保持现有兜底（全当中文）。"""

    def test_no_marker_long(self):
        text = "世界以及哪里，哪里的走向等等，这一段话的长度超过二十四字。"
        r = run([text], raw=RAW)
        self.assertEqual(r.zh, text)
        self.assertEqual(r.en_fixed, RAW)

    def test_no_marker_char_by_char(self):
        text = "世界以及哪里，哪里的走向等等，这一段话的长度超过二十四字。"
        r = run(list(text), raw=RAW)
        self.assertEqual(r.zh, text)
        self.assertEqual(r.en_fixed, RAW)

    def test_no_marker_short(self):
        text = "世界以及哪里。"
        r = run([text], raw=RAW)
        self.assertEqual(r.zh, text)
        self.assertEqual(r.en_fixed, RAW)

    def test_english_only_no_marker(self):
        """只有英文、没有中文：zh 回退原文，不许把英文当译文。"""
        r = run([RAW], raw=RAW)
        self.assertEqual(r.en_fixed, RAW)
        self.assertEqual(r.zh, RAW)

    def test_en_only_without_zh_keeps_legacy_fallback(self):
        """有 `EN:` 但始终没等到 `ZH:`：保持老口径（整段当中文、英文用原文）。
        老口径的立足点是「模型没按格式时不丢内容」；要与网页同一条、逐字一致。"""
        text = "EN: only english, no marker."
        r = run([text], raw=RAW)
        self.assertEqual(r.en_fixed, RAW)
        self.assertEqual(r.zh, text)


if __name__ == "__main__":
    unittest.main()
