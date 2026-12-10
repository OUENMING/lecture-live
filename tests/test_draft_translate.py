import os, pathlib, queue, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import draft_translate as D


class ViewClear(unittest.TestCase):
    """DraftView: 中文草稿槽什么时候该清（纯状态机, 无线程无 I/O）。"""

    def test_new_segment_first_draft_clears_once(self):
        v = D.DraftView()
        self.assertTrue(v.on_draft(3))
        self.assertFalse(v.on_draft(3))             # 同段后续草稿不再清
        self.assertTrue(v.on_draft(4))

    def test_new_segment_continuing_same_draft_keeps_zh(self):
        """⭐ 3.11（Owen 10-19「中文走到一半突然消失一下再出现」）：VAD 在一句话中间切了段，
        Soniox 那句还没封口 → 新段第一份草稿是**同一句接着长**。清掉中文 = 空一拍（实测 0.85 s）。"""
        v = D.DraftView()
        self.assertTrue(v.on_draft(1, "Okay, so, um, let's continue"))
        self.assertFalse(v.on_draft(2, "Okay, so, um, let's continue, this is a key point"))
        self.assertEqual(v.cur_seg, 2, "段号照样前进（旧段译文照样过期）")
        self.assertTrue(v.on_draft(3, " What we're going to do"), "真换了一句 → 照清")

    def test_continues_uses_word_boundary(self):
        self.assertFalse(D.continues("I", "Is that right?"))
        self.assertFalse(D.continues("the", "there is a market"))
        self.assertTrue(D.continues("I", "I think so"))
        self.assertTrue(D.continues("So it should be", "So, it should be"))
        self.assertTrue(D.continues("Okay?", "Okay? so"))
        self.assertFalse(D.continues("So it should be open now.", "Now hold"))

    def test_same_segment_punctuation_insertion_does_not_clear(self):
        v = D.DraftView()
        self.assertTrue(v.on_draft(70, "So it should be"))
        self.assertFalse(v.on_draft(70, "So, it should be"))

    def test_empty_draft_after_final_clears_once(self):
        v = D.DraftView()
        v.on_final(2)
        g0 = v.generation()
        self.assertTrue(v.on_draft(3))          # 空草稿 + 新段：清一次
        g1 = v.generation()
        self.assertEqual(g1, g0 + 1)
        self.assertFalse(v.on_draft(3, "New sentence"))  # 同一份新句，不再清/自增
        self.assertEqual(v.generation(), g1)

    def test_same_segment_new_sentence_clears(self):
        """同 seg 换句也要清（10-20：seg 70 的「所以它显」挂到 Okay?/Now hold 底下）。"""
        v = D.DraftView()
        self.assertTrue(v.on_draft(70, "So it should be open now."))
        self.assertTrue(v.on_draft(70, "Okay?"))
        # 短句继续长：不算换句，别反复清
        self.assertFalse(v.on_draft(70, "Okay? so"))
        self.assertTrue(v.on_draft(70, "Now hold on."))

    def test_old_generation_translation_is_rejected(self):
        v = D.DraftView()
        v.on_draft(70, "So it should be open now.")
        v.note_submitted(1, v.generation())
        v.on_draft(70, "Now hold on.")              # 新句，gen +1
        v.note_submitted(2, v.generation())
        self.assertFalse(v.accept(1, 70), "上一代译文不许再上屏")
        self.assertTrue(v.accept(2, 70))

    def test_main_renotes_after_clear_keeps_first_translation(self):
        """生产顺序：草稿线程先按旧代次送翻 -> 主线程 on_draft 清中文 -> 主线程重记。

        OCR 2026-10-21 high：不在清之后再记一次，新句第一份译文会被当成旧代次丢掉，
        中文要等下一个节流周期（~2.5 s）—— 正好复现要修的「空一拍」。
        """
        v = D.DraftView()
        v.on_draft(70, "So it should be open now.")
        v.note_submitted(1, v.generation())        # 草稿线程：清之前读的旧代次
        v.on_draft(70, "Now hold on.")            # 主线程：新句 -> gen +1
        v.note_submitted(1, v.generation())        # 主线程：按新代次重记同一 seq
        self.assertTrue(v.accept(1, 70), "新句第一份译文不该被代次判据丢掉")

    def test_older_segment_draft_never_clears(self):
        v = D.DraftView()
        v.on_draft(5)
        self.assertFalse(v.on_draft(4))

    def test_same_seg_final_does_not_force_next_draft_clear(self):
        """s == cur_seg 时 final 可能属于同 seg 的上一句，不能给下一句草稿硬置清。"""
        v = D.DraftView()
        v.on_draft(70, "So it should be open now.")
        v.on_final(70)
        g = v.generation()
        # 同一份草稿接着长（同一句的尾巴）：不应被 _clear_next 强行清/自增
        self.assertFalse(v.on_draft(70, "So it should be open now. Okay?"))
        self.assertEqual(v.generation(), g)

    def test_newer_seg_final_sets_clear_next(self):
        v = D.DraftView()
        v.on_draft(70, "So it should be open now.")
        v.on_final(71)
        self.assertTrue(v.on_draft(71, "So it should be open now."))

    def test_final_of_current_segment_clears_draft(self):
        v = D.DraftView()
        v.on_draft(2)
        self.assertTrue(v.on_final(2))

    def test_final_of_older_segment_keeps_newer_draft(self):
        v = D.DraftView()
        v.on_draft(2)
        v.on_draft(3)
        self.assertFalse(v.on_final(2))             # 屏上已是第 3 段草稿
        self.assertTrue(v.on_final(3))

    def test_final_without_seg_or_bad_seg_does_not_raise(self):
        v = D.DraftView()
        v.on_draft(1)
        self.assertFalse(v.on_final(None))          # fin_seg 仍 -1, cur_seg=1
        self.assertFalse(v.on_final("x"))
        self.assertEqual(v.fin_seg, -1)

    def test_fin_seg_never_goes_back(self):
        v = D.DraftView()
        v.on_final(5)
        v.on_final(2)
        self.assertEqual(v.fin_seg, 5)


class MainWiring(unittest.TestCase):
    def test_main_notes_after_on_draft(self):
        """⭐ 生产顺序：草稿线程先送翻，主线程 `on_draft()` 清完后必须按新代次重记 seq。

        OCR 2026-10-21 high：只在草稿线程记（清之前）→ 新句第一份译文被代次判据丢掉。
        """
        src = (pathlib.Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
        a = src.index("_clear = draft_view.on_draft")
        b = src.index("draft_view.note_submitted(_dseq", a)
        self.assertGreater(b, a, "note_submitted 必须在 on_draft 之后")
        self.assertEqual(src.count("draft_view.note_submitted("), 1,
                         "只留主线程这一处；草稿线程先记会把新句第一份译文标成旧代次")


class ViewStaleEn(unittest.TestCase):
    def test_older_segment_or_finalized_is_stale(self):
        v = D.DraftView()
        v.on_draft(3)
        self.assertFalse(v.stale_en(3))
        self.assertFalse(v.stale_en(4))             # 新一段照常
        self.assertTrue(v.stale_en(2))              # 屏上已是第 3 段
        v.on_final(3)
        self.assertTrue(v.stale_en(3))              # 第 3 段定稿已上屏，收尾草稿晚到
        self.assertFalse(D.DraftView().stale_en(0)) # 开课第一份


class ViewAccept(unittest.TestCase):
    def test_accepts_and_records_seq(self):
        v = D.DraftView()
        self.assertTrue(v.accept(1, 0))
        self.assertTrue(v.accept(1, 0))             # 等序号可以(只有 < 才丢)
        self.assertTrue(v.accept(2, 0))
        self.assertEqual(v.seq, 2)

    def test_stale_by_seg(self):
        v = D.DraftView()
        v.on_final(4)
        self.assertFalse(v.accept(1, 4))
        self.assertFalse(v.accept(1, 3))
        self.assertTrue(v.accept(1, 5))
        self.assertEqual(v.stats["stale"], 2)

    def test_stale_when_screen_moved_to_a_newer_segment(self):
        """上一段的译文在**新一段的英文草稿已上屏之后**才回来 → 丢（2026-10-11）。

        `on_draft(新段)` 刚把中文草稿槽清空；这时让旧段译文进来，屏上就是「新段英文 + 旧段中文」，
        要等新段第一条译文（≥6 词、≥2.5 s）才盖掉。旧段还没定稿也一样（fin_seg 判不出来）。"""
        v = D.DraftView()
        v.on_draft(3)
        self.assertTrue(v.accept(1, 3))
        v.on_draft(4)                               # 新一段的英文草稿上屏
        self.assertFalse(v.accept(2, 3))            # seg 3 还没定稿，但屏上已是 seg 4
        self.assertTrue(v.accept(3, 4))

    def test_draft_shows_over_stream_only_when_newer(self):
        """定稿流式期间：草稿是更新一段的 → 显示；是正在定稿那段的 → 藏（防重复）。"""
        v = D.DraftView()
        v.on_draft(3)
        self.assertFalse(v.over_stream())           # 没在流
        v.on_stream(3)
        self.assertFalse(v.over_stream())           # 草稿就是正在定稿那段
        v.on_draft(4)
        self.assertTrue(v.over_stream())            # 讲到下一段了
        v.on_final(3)
        self.assertFalse(v.over_stream())           # 流完了，回到常态
        v.on_stream(None)
        self.assertFalse(v.over_stream())           # 段号未知 → 老行为（藏）

    def test_stale_by_seq(self):
        v = D.DraftView()
        v.accept(5, 0)
        self.assertFalse(v.accept(4, 0))
        self.assertEqual(v.seq, 5)                  # 丢弃不动 seq
        self.assertEqual(v.stats["stale"], 1)

    def test_stats_keys(self):
        self.assertEqual(D.DraftView().stats, {"stale": 0, "yield_local": 0, "errors": 0})


class Fakes:
    def __init__(self, **kw):
        self.out, self.calls = [], []
        self.mode = kw.get("mode", True)
        self.yielding = kw.get("yielding", False)
        self.raises = kw.get("raises", False)
        self.ctx = ["prev final"]
        self.stats = {"stale": 0, "yield_local": 0, "errors": 0}

    def translate(self, text, on_zh, context):
        self.calls.append((text, context))
        if self.raises:
            raise RuntimeError("boom")
        on_zh("中")
        on_zh("中文")

    def make(self):
        return D.DraftTranslator(
            translate=self.translate, output=lambda s, g, z: self.out.append((s, g, z)),
            mode_ok=lambda: self.mode, should_yield=lambda: self.yielding,
            context=lambda: self.ctx, stats=self.stats)


class SubmitKeepsNewest(unittest.TestCase):
    """⭐⭐ `submit()` 顶掉旧项时，**新项必须真的入队**（2026-10-12 全仓审查，核实过）。

    ⚠️ 根因：原来「清旧」和「入新」合在一个 `try` 里 —— `put_nowait` 抛 `Full` 之后，
       消费者线程（`step()` 的 `get(timeout=0.3)`）完全可能刚好把旧项取走，
       于是 `get_nowait()` 抛 `Empty` → 被 `except (queue.Empty, queue.Full)` 吞掉 →
       **新项根本没入队**，而队列此刻是空的、完全放得下。
       结果与「只留最新」的意图**正好相反** —— 丢的偏偏是最新那条。
    """

    @staticmethod
    def _bare():
        return D.DraftTranslator(
            translate=lambda *a, **k: "", output=lambda s, g, z: None,
            mode_ok=lambda: True, should_yield=lambda: False,
            context=lambda: "", stats={})

    def test_new_item_lands_when_consumer_drains_mid_swap(self):
        t = self._bare()
        landed: list = []

        class Q:
            """精确复现那次交错：第 1 次 put 说满、get 说空（消费者刚把旧项取走）、
            第 2 次 put 必须被接受。"""

            def __init__(self):
                self.puts = 0

            def put_nowait(self, item):
                self.puts += 1
                if self.puts == 1:
                    raise queue.Full
                landed.append(item)

            def get_nowait(self):
                raise queue.Empty

        t._q = Q()
        t.submit(7, 3, "最新的那句")
        # 改坏：把「清旧 / 入新」合回一个 try -> landed 为空 -> 这条红。
        self.assertEqual(landed, [(7, 3, "最新的那句", None)],
                         "⚠️ 新草稿被吞了 —— 与「只留最新」的意图正好相反")


class TranslatorStep(unittest.TestCase):
    def test_empty_queue_step_returns_false(self):
        self.assertFalse(Fakes().make().step(0))

    def test_output_gets_seq_seg_zh_and_context(self):
        f = Fakes(); t = f.make()
        t.submit(7, 2, "hello world")
        self.assertTrue(t.step(0))
        self.assertEqual(f.out, [(7, 2, "中"), (7, 2, "中文")])
        self.assertEqual(f.calls, [("hello world", ["prev final"])])

    def test_latest_only_replaces_oldest(self):
        f = Fakes(); t = f.make()
        t.submit(1, 0, "old"); t.submit(2, 0, "new")
        t.step(0)
        self.assertEqual([c[0] for c in f.calls], ["new"])
        self.assertFalse(t.step(0))

    def test_mode_off_skips(self):
        f = Fakes(mode=False); t = f.make()
        t.submit(1, 0, "x y z")
        t.step(0)
        self.assertEqual((f.calls, f.out), ([], []))

    def test_empty_text_skips(self):
        f = Fakes(); t = f.make()
        t.submit(1, 0, "")
        t.step(0)
        self.assertEqual(f.calls, [])

    def test_yield_counts_and_skips(self):
        f = Fakes(yielding=True); t = f.make()
        t.submit(1, 0, "x y z")
        t.step(0)
        self.assertEqual(f.calls, [])
        self.assertEqual(f.stats["yield_local"], 1)

    def test_exception_counts_error_and_does_not_raise(self):
        f = Fakes(raises=True); t = f.make()
        t.submit(1, 0, "x y z")
        t.step(0)
        self.assertEqual(f.stats["errors"], 1)

    def test_malformed_item_is_dropped(self):
        f = Fakes(); t = f.make()
        t._q.put_nowait("bare string")
        self.assertTrue(t.step(0))
        self.assertEqual(f.calls, [])


class SealedLock(unittest.TestCase):
    """⭐ 封口句的中文译一次就锁住（3.9.4）。

    数据（2026-10-12 SOC10020 真课）：英文封口前缀在后续草稿里保留 1302/1302，
    而中文首句在下一版译文里被改写 59/99 —— 闪的只是整段重译带出来的措辞。
    """

    def setUp(self):
        self.calls, self.out = [], []
        self.bad = set()
        self.boom = set()

        def tr(en, on_zh, ctx, prev_zh=None):
            # 偏置重译（2026-12-10）：同句重译时第 4 个参数 = 上一版显示的中文；没带就不记，
            # 老的断言（二元组）照旧成立。
            self.calls.append((en, list(ctx)) + ((prev_zh,) if prev_zh else ()))
            if en in self.boom:
                raise RuntimeError("本地模型没装（可选）")
            if en not in self.bad:
                on_zh(f"<{en}>")
        self.t = D.DraftTranslator(
            translate=tr, output=lambda s, g, z: self.out.append((s, g, z)),
            mode_ok=lambda: True, should_yield=lambda: False,
            context=lambda: ["prev final"], stats={"stale": 0, "yield_local": 0, "errors": 0})

    def go(self, seq, seg, text):
        self.calls.clear()
        self.t.submit(seq, seg, text)
        self.t.step(0)
        return sorted(self.calls), self.out[-1]

    def test_sealed_prefix(self):
        self.assertEqual(D.sealed_prefix("A b. C d? E"), "A b. C d?")
        self.assertEqual(D.sealed_prefix("A b."), "")          # 句号后面还没词 = 没封口
        self.assertEqual(D.sealed_prefix("no punct here"), "")
        self.assertEqual(D.sealed_prefix(""), "")

    def test_first_seal_translates_sentence_and_tail_then_locks(self):
        calls, out = self.go(1, 0, "A b c. D e")
        self.assertEqual(calls, [("A b c.", ["prev final"]), ("D e", ["A b c."])])
        self.assertEqual(out, (1, 0, "<A b c.><D e>"))
        calls, out = self.go(2, 0, "A b c. D e f")           # 只译尾巴，前半句中文原样
        self.assertEqual(calls, [("D e f", ["A b c."], "<D e>")],
                         "同句第二版要带上一版显示的中文（偏置重译）")
        self.assertEqual(out, (2, 0, "<A b c.><D e f>"))

    def test_tail_that_raises_does_not_drop_the_sealed_sentence(self):
        self.boom.add("D e")
        _, out = self.go(1, 0, "A b c. D e")
        self.assertEqual(out, (1, 0, "<A b c.>"), "尾巴抛了：封口句已经译好，照样上屏并锁住")
        self.boom.clear()
        calls, out = self.go(2, 0, "A b c. D e f")
        self.assertEqual(calls, [("D e f", ["A b c."])], "锁还在 → 只译尾巴")
        self.assertEqual(out, (2, 0, "<A b c.><D e f>"))

    def test_sealed_that_raises_falls_back_without_locking(self):
        self.boom.add("A b c.")
        _, out = self.go(1, 0, "A b c. D e")
        self.assertEqual(out, (1, 0, "<A b c. D e>"), "封口句抛了 → 不锁，这一轮整段译")
        self.assertEqual(self.t._lock["en"], "")

    def test_second_seal_only_translates_the_new_sentence(self):
        self.go(1, 0, "A b c. D e")
        calls, out = self.go(2, 0, "A b c. D e f. G")
        # 刚封口那句 = 同一句的重译（上一版是它没说完时的草稿）→ 带上一版；尾巴 G 是新句首版 → 不带
        self.assertEqual(calls, [("D e f.", ["A b c."], "<D e>"), ("G", ["D e f."])])
        self.assertEqual(out, (2, 0, "<A b c.><D e f.><G>"))

    def test_draft_no_longer_starts_with_lock_falls_back_to_whole(self):
        self.go(1, 0, "A b c. D e")
        calls, out = self.go(2, 0, "e f g h")                 # 滑窗丢了段首，也没有封口句
        self.assertEqual(calls, [("e f g h", ["prev final"])])
        self.assertEqual(out, (2, 0, "<e f g h>"))

    def test_new_segment_resets_lock(self):
        self.go(1, 0, "A b c. D e")
        calls, _ = self.go(2, 1, "D e f")
        # 锁作废（上下文回退到定稿前文）；但文本接着长 = 同一句跨段续写 → 上一版照带
        self.assertEqual(calls, [("D e f", ["prev final"], "<D e>")])

    def test_new_generation_resets_lock(self):
        """同 seg 但句子代次变了：封口锁必须作废（否则旧中文前缀被拼进新句）。"""
        self.t.submit(1, 0, "A b c. D e", gen=1)
        self.t.step(0)
        self.calls.clear()
        self.t.submit(2, 0, "A b c. D e f", gen=2)
        self.t.step(0)
        self.assertIn(("A b c.", ["prev final"]), self.calls)

    def test_failed_seal_translation_does_not_lock(self):
        self.bad.add("A b c.")
        calls, out = self.go(1, 0, "A b c. D e")
        self.assertIn(("A b c. D e", ["prev final"]), calls)  # 退回整段译
        self.assertEqual(out, (1, 0, "<A b c. D e>"))
        self.bad.clear()
        calls, _ = self.go(2, 0, "A b c. D e f")              # 下一轮再试着锁
        self.assertIn(("A b c.", ["prev final"], "<A b c. D e>"), calls,
                      "重新试锁的封口句也是同一句重译 → 带上一版")

    def test_nothing_new_after_lock_shows_locked_only(self):
        self.go(1, 0, "A b c. D e")
        self.go(2, 0, "A b c. D e. F")
        calls, out = self.go(3, 0, "A b c. D e. ")
        self.assertEqual(calls, [])
        self.assertEqual(out, (3, 0, "<A b c.><D e.>"))


def _words(n, prefix="w"):
    return " ".join(f"{prefix}{i}" for i in range(n))


class ClipTail(unittest.TestCase):
    """`clip_tail`：长草稿送翻前只留尾巴（10-27 ECS170：无标点 → 整段重译被 120 token 截在开头）。"""

    def test_short_text_is_untouched(self):
        for n in (0, 1, D.TAIL_WORDS - 1, D.TAIL_WORDS):
            t = _words(n)
            self.assertEqual(D.clip_tail(t), t, n)
        self.assertEqual(D.clip_tail(""), "")
        self.assertEqual(D.clip_tail(None), "")

    def test_result_is_a_suffix_within_bounds_and_keeps_the_last_word(self):
        for n in range(D.TAIL_WORDS + 1, 400):
            t = _words(n)
            out = D.clip_tail(t)
            self.assertTrue(t.endswith(out), n)
            k = len(out.split())
            self.assertLessEqual(k, D.TAIL_WORDS, n)
            self.assertGreater(k, D.TAIL_WORDS - D.TAIL_STEP, n)
            self.assertEqual(out.split()[-1], f"w{n - 1}", n)

    def test_window_start_moves_in_steps_so_consecutive_drafts_share_a_prefix(self):
        """窗口起点按 TAIL_STEP 跳，不是每多一词就滑一格 —— 否则每次更新中文开头都换措辞（抖）。"""
        starts = []
        for n in range(D.TAIL_WORDS + 1, D.TAIL_WORDS + 3 * D.TAIL_STEP):
            starts.append(D.clip_tail(_words(n)).split()[0])
        self.assertEqual(len(set(starts)), 3, starts)       # 3 个台阶，不是 3*STEP 个
        self.assertEqual(starts[0], f"w{D.TAIL_STEP}")

    def test_original_spacing_inside_the_window_is_kept(self):
        t = " ".join(["a,"] * 30 + ["b."] + ["c"] * 30)
        out = D.clip_tail(t)
        self.assertTrue(t.endswith(out))
        self.assertIn("b. c", out)


class LongUnsealedDraft(SealedLock):
    """⭐ 症状级判据：草稿一直没标点，中文必须跟着**此刻**说的话走（不是冻在开头）。

    继承 `SealedLock` 只为复用它的假翻译 / 假输出（`<英文>` 回显）；父类的用例会在这里重跑一遍，无害。
    """

    def test_no_punct_long_draft_translates_only_the_tail(self):
        t = _words(200)
        calls, out = self.go(1, 0, t)
        self.assertEqual(len(calls), 1)
        sent = calls[0][0]
        self.assertTrue(t.endswith(sent))
        self.assertLessEqual(len(sent.split()), D.TAIL_WORDS, "送翻的英文要有上界（旧行为：整段 200 词）")
        self.assertEqual(out[2], f"<{sent}>")
        self.assertTrue(out[2].endswith("w199>"), "中文对应的是最新说的那几个词")

    def test_zh_follows_the_speech_while_the_draft_keeps_growing(self):
        seen = []
        for n, seq in zip(range(60, 400, 40), range(1, 100)):
            calls, out = self.go(seq, 0, _words(n))
            seen.append((calls[0][0].split()[-1], out[2]))
        for (last, zh), n in zip(seen, range(60, 400, 40)):
            self.assertEqual(last, f"w{n - 1}")
            self.assertTrue(zh.endswith(f"w{n - 1}>"), zh[-20:])

    def test_short_draft_is_sent_verbatim(self):
        t = _words(D.TAIL_WORDS)
        calls, out = self.go(1, 0, t)
        self.assertEqual(calls, [(t, ["prev final"])])
        self.assertEqual(out[2], f"<{t}>")

    def test_sealed_sentence_is_translated_whole_only_the_tail_is_clipped(self):
        """封口句要整句译、整句锁（锁住的中文之后不再重译）；被裁的只能是还没说完的尾巴。"""
        sealed = _words(70, "s") + "."
        tail = _words(150, "t")
        calls, out = self.go(1, 0, f"{sealed} {tail}")
        sent = {c[0] for c in calls}
        self.assertIn(sealed, sent, "封口句不能被裁")
        tails = [c for c in sent if c != sealed]
        self.assertEqual(len(tails), 1)
        self.assertLessEqual(len(tails[0].split()), D.TAIL_WORDS)
        self.assertTrue(tails[0].endswith("t149"))
        self.assertTrue(out[2].startswith(f"<{sealed}>"))

    def test_clipped_mark_is_reported_once_per_seq_and_only_when_clipped(self):
        self.go(1, 0, _words(200))
        self.go(2, 0, _words(10))
        self.assertTrue(self.t.take_clipped(1))
        self.assertFalse(self.t.take_clipped(1), "取一次就清")
        self.assertFalse(self.t.take_clipped(2), "没裁就没有标记")
        self.assertEqual(self.t.clipped_n, 1)

    def test_clipped_marks_do_not_grow_without_bound(self):
        for i in range(1, 200):
            self.go(i, 0, _words(200))
        self.assertLessEqual(len(self.t._clipped), 64)

    def test_rest_after_lock_is_clipped_and_keeps_the_locked_zh_in_front(self):
        self.go(1, 0, "A b c. D e")                             # 先锁住 "A b c."
        rest = _words(120, "r")
        calls, out = self.go(2, 0, f"A b c. {rest}")
        self.assertEqual(len(calls), 1)
        self.assertLessEqual(len(calls[0][0].split()), D.TAIL_WORDS)
        self.assertTrue(calls[0][0].endswith("r119"))
        self.assertTrue(out[2].startswith("<A b c.>"))
        self.assertTrue(out[2].endswith("r119>"))


class DraftBias(unittest.TestCase):
    """⭐ 偏置重译（2026-12-10，A/B 4）：同句的草稿重译带上屏上正显示的那版中文。

    判「同一句」用现有的 `continues()`（比的是**送翻的**那截英文）；
    换句 / clear（代次变）/ 上一版中文为空 / 英文没接着长 → 都不带。
    生产接线里「clear → 代次 +1」由 `DraftView` 做，这里直接用它的真判据。"""

    def setUp(self):
        self.calls, self.out = [], []

        def tr(en, on_zh, ctx, prev_zh=None):
            self.calls.append((en, list(ctx)) + ((prev_zh,) if prev_zh else ()))
            on_zh(f"[{en}]")

        self.t = D.DraftTranslator(
            translate=tr, output=lambda s, g, z: self.out.append((s, g, z)),
            mode_ok=lambda: True, should_yield=lambda: False,
            context=lambda: ["prev final"], stats={"stale": 0, "yield_local": 0, "errors": 0})

    def go(self, seq, seg, text, gen=None):
        self.calls.clear()
        self.t.submit(seq, seg, text, gen=gen)
        self.t.step(0)
        return list(self.calls), (self.out[-1] if self.out else None)

    def test_same_sentence_second_version_carries_prev_zh(self):
        self.go(1, 0, "hello world")
        calls, _ = self.go(2, 0, "hello world again")
        self.assertEqual(calls, [("hello world again", ["prev final"], "[hello world]")],
                         "同句接着长 → 第 4 参 = 上一版显示的中文")

    def test_new_sentence_does_not_carry_prev_zh(self):
        self.go(1, 0, "hello world")
        calls, _ = self.go(2, 0, "a completely different topic", gen=2)
        self.assertEqual(calls, [("a completely different topic", ["prev final"])],
                         "代次变了（换句）→ 不带上一版")

    def test_clear_via_draft_view_does_not_carry_prev_zh(self):
        """生产接线：主线程判 clear → 代次 +1 → 工作线程据此作废上一版。"""
        view = D.DraftView()
        g1 = view.generation()
        self.go(1, 0, "hello world", gen=g1)
        self.assertTrue(view.on_draft(0, "换了一句，清屏"))          # clear → gen +1
        g2 = view.generation()
        calls, _ = self.go(2, 0, "换了一句，清屏 接着说", gen=g2)
        self.assertEqual(calls, [("换了一句，清屏 接着说", ["prev final"])],
                         "clear 后不带上一版")

    def test_empty_prev_zh_does_not_carry(self):
        def tr(en, on_zh, ctx, prev_zh=None):
            self.calls.append((en, list(ctx)) + ((prev_zh,) if prev_zh else ()))
            on_zh("")                                          # 第一版：什么都没译出来
        self.t._translate = tr
        self.go(1, 0, "hello world")
        self.calls.clear()
        self.t._translate = tr
        self.go(2, 0, "hello world again")
        self.assertEqual(self.calls, [("hello world again", ["prev final"])],
                         "上一版中文为空 → 不带")

    def test_window_slide_skips_bias_for_one_round(self):
        """尾巴窗口滑动那一轮，送翻英文开头对不上 → 不带；下一轮对齐了再带。"""
        self.go(1, 0, _words(193))                       # 窗口起点 w160（33 词）
        calls, _ = self.go(2, 0, _words(200))            # 起点 w160（40 词）→ 接着长
        self.assertEqual(len(calls[0]), 3, f"对齐的那轮该带：{calls}")
        calls, _ = self.go(3, 0, _words(201))            # 起点滑到 w168 → 对不上
        self.assertEqual(len(calls[0]), 2, f"滑动那一轮不该带：{calls}")
        calls, _ = self.go(4, 0, _words(208))            # 起点 w168 不再滑 → 又对上了
        self.assertEqual(len(calls[0]), 3, f"重新对齐后该带：{calls}")


class TranslatorRun(unittest.TestCase):
    def test_run_exits_when_event_cleared(self):
        import threading
        f = Fakes(); t = f.make()
        ev = threading.Event()                      # 未 set: 立刻退出
        t.run(ev)


if __name__ == "__main__":
    unittest.main(verbosity=2)
