# test_session_md.py —— 写出的会话 md 能被桌面 `_parse` 原样读回（含中文、空 zh、课名带 `/`）。
# ⚠️ HOME 必须在 import 桌面模块之前指到临时目录（paths.STATE_ROOT 是 import 时算的），
#    与其他 runner 测试共用同一个临时家（CLASSLIVE_RUNNER_TEST_HOME）。
import os
import sys
import tempfile
import unittest
from pathlib import Path

_HOME = os.environ.get("CLASSLIVE_RUNNER_TEST_HOME") or tempfile.mkdtemp(
    prefix="cl-runner-test-")
os.environ["CLASSLIVE_RUNNER_TEST_HOME"] = _HOME
os.environ["HOME"] = _HOME

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from server.runner import session_md                     # noqa: E402
from server.runner.tests import fakes                   # noqa: E402


class SessionMdTest(unittest.TestCase):
    def setUp(self):
        self.out = Path(_HOME) / "md-out"
        self.lines = fakes.sample_lines() + [
            {"seq": 3, "t": 650, "en": "多行\n\n文本 line", "zh": "中文 带 换行\n的句子", "src": "asr"},
        ]

    def _marks_lines(self):
        # 每 4 s 一句、seq 1..8；seq 5 是空句（不写进会话）
        rows = [{"seq": i, "t": 4 * i, "en": f"Sentence number {i}.", "zh": f"第 {i} 句。", "src": "asr"}
                for i in range(1, 9)]
        rows[4] = {"seq": 5, "t": 20, "en": "", "zh": "", "src": "asr"}
        return rows

    def test_write_marks_anchor_is_marked_sentence(self):
        # 2026-12-08：网页课上标记（服务端句号）→ ❓ 旁路文件；锚点必须正好是被标的那句
        import json
        import obsidian_writer as ow
        rows = self._marks_lines()
        p = session_md.write_session(rows, course="FE", started_at="2026-12-08T08:03:37Z",
                                     tz="Asia/Shanghai", out_dir=self.out / "marks")
        n = session_md.write_marks(p, rows, [7, 3, 3, 5, 99, True], started_at="2026-12-08T08:03:37Z",
                                   tz="Asia/Shanghai")
        self.assertEqual(n, 2)                          # 3、7；5 是空句、99 越界、True 不是句号
        lost = Path(str(p.with_suffix("")) + ow.LOST_TAIL)
        got = [json.loads(x) for x in lost.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([g["seq"] for g in got], [3, 7])
        self.assertEqual(got[0]["t"], "16:03:49")       # 08:03:37Z = 北京 16:03:37，t=12
        self.assertEqual(got[1]["n"], 6)                # seq 5 被滤掉 → seq 7 是第 6 句
        # 桌面读法原样读回：锚点（每块最后一句）就是被标的那句
        w = ow.ObsidianWriter.__new__(ow.ObsidianWriter)
        w.session_path = p
        w._lost_explain_fn = None
        entries = ow.ObsidianWriter._parse(p.read_text(encoding="utf-8"))
        blocks = w._lost_items(entries, explain=False)
        self.assertEqual(len(blocks), 2)
        self.assertTrue(blocks[0].rstrip().endswith("第 3 句。"), blocks[0])
        self.assertTrue(blocks[1].rstrip().endswith("第 7 句。"), blocks[1])

    def test_write_marks_none_no_file(self):
        import obsidian_writer as ow
        rows = self._marks_lines()
        p = session_md.write_session(rows, course="FE", started_at="2026-12-08T08:03:37Z",
                                     tz="Asia/Shanghai", out_dir=self.out / "nomarks")
        self.assertEqual(session_md.write_marks(p, rows, [], started_at="2026-12-08T08:03:37Z",
                                                tz="Asia/Shanghai"), 0)
        self.assertEqual(session_md.write_marks(p, rows, [99], started_at="2026-12-08T08:03:37Z",
                                                tz="Asia/Shanghai"), 0)
        self.assertFalse(Path(str(p.with_suffix("")) + ow.LOST_TAIL).exists())

    def test_course_with_middle_dot(self):
        # 「·」原样进抬头会把 `_COURSE_DATE` 切错 → 整条任务失败（Claude 11-20 审查发现）
        p = session_md.write_session(
            self.lines, course="微观 · 第3讲", started_at="2026-11-20T09:00:00Z",
            tz="Europe/Dublin", out_dir=self.out)
        self.assertIn("# 微观 - 第3讲 · 2026-11-20 · 实时会话日志", p.read_text(encoding="utf-8"))

    def test_roundtrip_with_readback(self):
        p = session_md.write_session(
            self.lines, course="ECON10770/Micro: Theory",
            started_at="2026-11-20T09:00:00Z", tz="Europe/Dublin",
            out_dir=self.out)
        self.assertTrue(p.name.startswith("2026-11-20_"), p.name)
        # 课名里的 `/` `:` 清掉（Linux 上 `/` 是硬非法）
        self.assertNotIn("/", p.name)
        self.assertNotIn(":", p.name)
        text = p.read_text(encoding="utf-8")
        # 抬头用净化后的课名（「/」「:」会进桌面笔记库路径；Claude 11-20）
        self.assertIn("# ECON10770-Micro- Theory · 2026-11-20 · 实时会话日志", text)
        self.assertIn("> **EN**: Price elasticity of demand.", text)
        self.assertIn("> **ZH**: 需求的价格弹性。", text)
        # t=课内秒 → 挂钟（09:00Z = 都柏林 09:00 冬令时）
        self.assertIn("> [!abstract] 09:01:01", text)     # t=61
        self.assertIn("> [!abstract] 09:10:50", text)     # t=650
        # 换行被压平（_flat）—— `_parse` 只认每个字段的第一行
        self.assertIn("多行 文本 line", text)
        self.assertIn("中文 带 换行 的句子", text)
        # ⭐ 读回断言（write_session 内部已做，这里再独立对一遍）
        import obsidian_writer as ow
        got = ow.ObsidianWriter._parse(text)
        self.assertEqual(len(got), 3)
        self.assertEqual(got[1]["ts"], "09:01:01")
        self.assertEqual(got[1]["zh"], "")               # 空 zh 的句没有 ZH 行
        self.assertEqual(got[2]["zh"], "中文 带 换行 的句子")

    def test_course_date_regex_like_rebuild(self):
        """抬头要被 main._session_course_date 认得出（它认不出就拒绝补笔记）。"""
        p = session_md.write_session(
            self.lines, course="ECON10770", started_at="2026-11-20T09:00:00Z",
            tz="Europe/Dublin", out_dir=self.out)
        text = p.read_text(encoding="utf-8")
        m = session_md._COURSE_DATE.match(text)
        self.assertTrue(m)
        self.assertEqual(m.group(1).strip(), "ECON10770")
        self.assertEqual(m.group(2), "2026-11-20")

    def test_same_second_no_overwrite(self):
        kw = dict(course="C1", started_at="2026-11-20T09:00:00Z", tz="UTC",
                  out_dir=self.out)
        p1 = session_md.write_session(self.lines, **kw)
        p2 = session_md.write_session(self.lines, **kw)
        self.assertNotEqual(p1, p2)
        self.assertEqual(p1.read_text(), p2.read_text())

    def test_blank_sentence_skipped_not_fatal(self):
        # OCR 11-22：一句 en/zh 都空 → 只写时间戳块 → 读回 3≠2 → 整份笔记失败
        lines = self.lines + [{"seq": 9, "t": 700, "en": "  ", "zh": "", "src": "asr"}]
        p = session_md.write_session(
            lines, course="X", started_at="2026-11-20T09:00:00Z",
            tz="Europe/Dublin", out_dir=self.out)
        from obsidian_writer import ObsidianWriter
        got = ObsidianWriter._parse(p.read_text(encoding="utf-8"))
        self.assertEqual(len(got), len(self.lines))

    def test_empty_lines_rejected(self):
        with self.assertRaises(ValueError):
            session_md.write_session([], course="C", started_at="2026-11-20T09:00:00Z",
                                     tz="UTC", out_dir=self.out)

    def test_safe_course(self):
        self.assertEqual(session_md.safe_course("a/b:c*d?"), "a-b-c-d")
        self.assertEqual(session_md.safe_course("  "), "LECTURE")


if __name__ == "__main__":
    unittest.main()
