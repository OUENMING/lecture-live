#!/usr/bin/env python3
"""`summary_job.tick` 的判据 —— 网页版实时总结支（契约 §7 / §5，W24）。

钉住：
 H1 一节课全流程：出章 closed=false → 封章 closed=true；**模型调用次数写死**
    （12-15 起逐段刷新打开：这盘 = 首段 + 一次刷新 = 2 次章节调用，封章没新句不再调；只判「没抛」会假绿 —— W16 §2.1）
 H4 要点只追加（S11）+ 每条带 Ref：刷新那版只收讲新内容的句子，旧要点一字不改；引文 = 那几句原话
 H2 两节课并行：游标各自推进、章不吃对方的句子
 H3 课被删（SessionGone）→ 直接丢，不写 final
全程 HOME 指向临时目录；假 client / 假模型写在本文件里（契约 §7），不联网、不花钱。
"""
from __future__ import annotations

import os
import hashlib
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import date
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
_RUNNER = os.path.dirname(_HERE)
_REPO = os.path.dirname(os.path.dirname(_RUNNER))
for _p in (_REPO, _RUNNER):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import summary_job  # noqa: E402  —— 路径排好后再 import

ATOM_REPLY = {"topic": "Price elasticity", "topic_zh": "需求的价格弹性",
              "points": [{"text": "law of demand", "zh": "需求定律",
                          "src": [0], "kind": "要点"}]}
CHAPTER_REPLY = {"title": "Elasticity", "title_zh": "弹性",
                 "sentences": [{"en": "Demand slopes down", "zh": "需求曲线向下",
                                "src": [1]}],
                 "para": {"lead": {"en": "Lead", "zh": "第一段结论", "src": [1]},
                          "body": []}}
TOP_KEYS = {"v", "session_id", "updated_at", "final", "chapters", "duties", "meta"}   # 契约 §5（12-08 加 duties，12-15 加 v，12-16 加 meta.ups）
CH_KEYS = {"idx", "title", "start_seq", "end_seq", "closed", "summary", "points", "bullets"}
DUTY_KEYS = {"id", "type", "title", "quote", "quote_kind", "date", "alt_date", "time",
              "inferred", "phrase", "undecided"}     # 契约 §5 duties 条目形状（2026-12-10 加 alt_date）


class FakeClient:
    """契约 §3 签名的假 client —— 只实现 tick 用到的那三个方法。"""

    def __init__(self):
        self.live_now, self.lines_by, self.puts = [], {}, []
        self.gone = set()
        self.visible = {}          # (hash, sid) -> 已上账的行数（模拟“逐句推流”的时间轴）
        self.after_log = {}       # (hash, sid) -> 每次收到的游标（H2 断言用）

    def live(self):
        return [dict(x) for x in self.live_now]

    def lines(self, h, sid, after=0):
        self.after_log.setdefault((h, sid), []).append(after)
        if (h, sid) in self.gone:
            raise summary_job.SessionGone("session deleted")
        seen = self.visible.get((h, sid), 0)
        return [l for l in self.lines_by[(h, sid)][:seen] if l["seq"] > after]

    def put_summary(self, h, sid, doc):
        self.puts.append(((h, sid), doc))


def make_fake_chat(sleep_s=0.0):
    """假模型：patch `build_notes._chat_json`（实时总结真正调模型的出口，main.py 同款接线）。"""
    import copy
    calls = {"atom": 0, "chapter": 0, "all": 0}

    def fake(key, model, system, user, max_tokens, temperature=0.2,
             timeout=180.0, call_class=""):
        if sleep_s:
            time.sleep(sleep_s)
        calls["all"] += 1
        cls = call_class or ("chapter" if max_tokens >= 2000 else "atom")
        calls[cls] += 1
        return copy.deepcopy(ATOM_REPLY if cls == "atom" else CHAPTER_REPLY)

    return fake, calls


def mklines(base, n, t0, step, tag="w"):
    """一批句子：seq 从 base+1 起、课内秒 t0 起步长 step（契约 §3 行形状）。"""
    return [{"seq": base + i + 1, "t": t0 + i * step, "en": f"{tag} line {i + 1}",
             "zh": f"{tag} 第{i + 1}句"} for i in range(n)]


def live_entry(h, sid):
    return {"hash": h, "session_id": sid, "course": "ECON", "tz": "Europe/Dublin",
            "started_at": "2026-11-20T09:00:00Z",
            "last_line_at": "2026-11-20T09:10:00Z", "high_water": 99}


def poll(fn, timeout=15.0, what=""):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if fn():
            return
        time.sleep(0.05)
    raise AssertionError(f"超时等待 {what}")


def drained(s, n):
    """等 worker 把队列消化进当前窗口（自锚定 t0；下一批到达才会闭窗 —— 生产里两 tick
    隔 20 s，测试里是微秒级，必须显式等）。白盒：读 `_q` / `_buf`。"""
    poll(lambda: s.summ._q.empty() and len(s.summ._buf) == n, what=f"{ n } 句入窗")


class TickBase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="cl-sum-home-")
        self._old = {k: os.environ.get(k) for k in ("HOME", "DEEPSEEK_API_KEY")}
        os.environ["HOME"] = self.home
        os.environ["DEEPSEEK_API_KEY"] = "cl-runner-test"

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.home, ignore_errors=True)


class TestLifecycle(TickBase):

    def test_h1_lifecycle_and_call_counts(self):
        h, sid = "a1b2c3d4e5f60718", "s_one"
        c = FakeClient()
        c.live_now = [live_entry(h, sid)]
        c.lines_by[(h, sid)] = (mklines(0, 5, 0, 2) + mklines(5, 5, 90, 2)
                                + mklines(10, 5, 180, 2) + mklines(15, 5, 270, 2))
        c.visible[(h, sid)] = 5
        st = {}
        fake, calls = make_fake_chat()
        with mock.patch("build_notes._chat_json", fake):
            summary_job.tick(c, st, 0.0)        # 开课 + 第 1 批（窗口未满，无调用）
            s = st["sessions"][(h, sid)]
            self.assertEqual(s.after, 5)
            drained(s, 5)
            c.visible[(h, sid)] = 10
            summary_job.tick(c, st, 20.0)       # 第 2 批 → 窗 1 闭合 → 原子 + 首段
            poll(lambda: calls["chapter"] == 1, what="首段")
            self.assertEqual(s.after, 10)
            summary_job.tick(c, st, 40.0)       # 章节有变化 → 写回 closed=false
            self.assertEqual(len(c.puts), 1)
            (ph, ps), doc = c.puts[0]
            self.assertEqual((ph, ps), (h, sid))
            self.assertEqual(set(doc), TOP_KEYS)
            ch = doc["chapters"]
            self.assertEqual(len(ch), 1)
            self.assertEqual(set(ch[0]), CH_KEYS)
            self.assertFalse(doc["final"])
            self.assertEqual((ch[0]["idx"], ch[0]["title"]), (1, "弹性"))
            self.assertEqual((ch[0]["start_seq"], ch[0]["end_seq"]), (1, 10))
            self.assertFalse(ch[0]["closed"])
            self.assertEqual(ch[0]["summary"], "第一段结论")
            self.assertEqual(ch[0]["points"], ["需求曲线向下"])
            (b,) = ch[0]["bullets"]
            self.assertEqual((b["id"], b["text"]), ("c0-1", "第一段结论"))
            self.assertEqual(b["refs"][0]["seq"], [1, 1])
            self.assertEqual(b["refs"][0]["quote"]["exact"], "w line 1")
            c.visible[(h, sid)] = 15
            summary_job.tick(c, st, 60.0)       # 第 3 批 → 入窗未闭合
            drained(s, 5)
            c.visible[(h, sid)] = 20
            summary_job.tick(c, st, 80.0)       # 第 4 批 → 窗 2 闭合，同章吸收
            poll(lambda: calls["atom"] == 2 and s.summ.pending == 0, what="第二窗")
            # ⭐ 反证锚点：逐段刷新打开 → 第二窗吸收后（隔 ≥60 s、新增 ≥3 句）多一次章节调用
            poll(lambda: calls["chapter"] == 2, what="逐段刷新")
            c.live_now = []                      # 下课
            t0 = time.time()
            summary_job.tick(c, st, 100.0)
            self.assertLess(time.time() - t0, 15.0)
            poll(lambda: any(d.get("final") for _, d in c.puts), 30.0, "final")
            finals = [d for _, d in c.puts if d["final"]]
            self.assertEqual(len(finals), 1)
            fch = finals[0]["chapters"][0]
            self.assertTrue(finals[0]["final"] and fch["closed"])
            self.assertEqual((fch["start_seq"], fch["end_seq"]), (1, 20))
            self.assertEqual(fch["summary"], "第一段结论")
            # ⭐ 调用次数从桌面判据推出来写死（不是「没抛就算」）：
            #    原子 2 窗 = 2 次；章节 = 首段 1 + 刷新 1 = 2 次 —— 刷新已经吃进全部 20 句，
            #    封章句数没变，桌面那条「封章省一次调用」直接重写刷新那版（live_summary `_interim_ok_n`）
            self.assertEqual(calls["atom"], 2)
            self.assertEqual(calls["chapter"], 2)
            self.assertEqual(calls["all"], 4)
            # 假模型每版回同一段（lead 引第 1 句、没有 body）→ 只追加：要点始终就第一版那一条
            self.assertEqual([b["text"] for b in fch["bullets"]], ["第一段结论"])
            summary_job.tick(c, st, 120.0)      # 收尾完 → 从 state 移除
            self.assertEqual(st["sessions"], {})
            self.assertEqual(len([d for _, d in c.puts if not d["final"]]), 1)

    def test_finish_feeds_tail_and_retries_final(self):
        """下课时先补拉最后那批句子再收尾（final 的 end_seq 含尾巴）；final 写回失败会重试（OCR 2026-12-02）。"""
        h, sid = "a1b2c3d4e5f60718", "s_tail"
        c = FakeClient()
        c.live_now = [live_entry(h, sid)]
        c.lines_by[(h, sid)] = mklines(0, 5, 0, 2) + mklines(5, 5, 90, 2) + mklines(10, 3, 180, 2)
        c.visible[(h, sid)] = 5
        fails = {"n": 1}
        real_put = c.put_summary

        def flaky_put(hh, ss, doc):
            if doc.get("final") and fails["n"] > 0:
                fails["n"] -= 1
                raise RuntimeError("502 bad gateway")
            real_put(hh, ss, doc)
        c.put_summary = flaky_put
        st = {}
        fake, _calls = make_fake_chat()
        with mock.patch("build_notes._chat_json", fake), mock.patch.object(summary_job, "FINAL_RETRY_S", (0.01, 0.01)):
            summary_job.tick(c, st, 0.0)
            s = st["sessions"][(h, sid)]
            drained(s, 5)
            c.visible[(h, sid)] = 10
            summary_job.tick(c, st, 20.0)
            # 最后 3 句在上一 tick 之后才到账，紧接着课就从 live 里消失了
            c.visible[(h, sid)] = 13
            c.live_now = []
            summary_job.tick(c, st, 40.0)
            poll(lambda: any(d.get("final") for _, d in c.puts), 30.0, "final")
            final = [d for _, d in c.puts if d["final"]][-1]
            self.assertEqual(final["chapters"][-1]["end_seq"], 13)
            self.assertEqual(fails["n"], 0)

    def test_h2_two_sessions_parallel(self):
        ha, sa = "aaaa00000000000a", "s_a"
        hb, sb = "bbbb00000000000b", "s_b"
        c = FakeClient()
        c.live_now = [live_entry(ha, sa), live_entry(hb, sb)]
        c.lines_by[(ha, sa)] = mklines(0, 5, 0, 2) + mklines(5, 5, 90, 2)
        c.lines_by[(hb, sb)] = mklines(0, 12, 0, 2)
        c.visible[(ha, sa)] = 5
        c.visible[(hb, sb)] = 12
        st = {}
        fake, calls = make_fake_chat()
        with mock.patch("build_notes._chat_json", fake):
            summary_job.tick(c, st, 0.0)
            sva, svb = st["sessions"][(ha, sa)], st["sessions"][(hb, sb)]
            self.assertEqual((sva.after, svb.after), (5, 12))
            drained(sva, 5)
            drained(svb, 12)
            c.visible[(ha, sa)] = 10
            summary_job.tick(c, st, 20.0)       # 只有 A 有新句 → A 出章
            poll(lambda: calls["chapter"] == 1, what="A 首段")
            summary_job.tick(c, st, 40.0)       # 只有 A 写回
            self.assertEqual([k for k, _ in c.puts], [(ha, sa)])
            self.assertEqual(c.puts[0][1]["chapters"][0]["end_seq"], 10)
            self.assertEqual((sva.after, svb.after), (10, 12))
            c.live_now = []                     # 都下课
            summary_job.tick(c, st, 60.0)
            poll(lambda: len(c.puts) >= 3, 30.0, "两个 final")
            finals = {k: d for k, d in c.puts if d["final"]}
            self.assertEqual(set(finals), {(ha, sa), (hb, sb)})
            self.assertEqual(finals[(ha, sa)]["chapters"][0]["end_seq"], 10)
            self.assertEqual(finals[(hb, sb)]["chapters"][0]["end_seq"], 12)
            self.assertTrue(all(d["chapters"][0]["closed"] for d in finals.values()))
            summary_job.tick(c, st, 80.0)
            self.assertEqual(st["sessions"], {})
            # 游标轨迹各自推进：A 0→5→10；B 后续 tick 拉空（游标停在 12）；最后一个是收尾前的补拉（2026-12-02）
            self.assertEqual(c.after_log[(ha, sa)], [0, 5, 10, 10])
            self.assertEqual(c.after_log[(hb, sb)], [0, 12, 12, 12])

    def test_h3_session_gone_dropped_without_final(self):
        h, sid = "cccc00000000000c", "s_gone"
        c = FakeClient()
        c.live_now = [live_entry(h, sid)]
        c.lines_by[(h, sid)] = mklines(0, 5, 0, 2)
        c.visible[(h, sid)] = 5
        st = {}
        fake, _calls = make_fake_chat()
        with mock.patch("build_notes._chat_json", fake):
            summary_job.tick(c, st, 0.0)
            c.gone.add((h, sid))
            summary_job.tick(c, st, 20.0)       # 还在 live 里 → 喂时 SessionGone → 丢
            self.assertTrue(st["sessions"][(h, sid)].done)
            c.live_now = []
            summary_job.tick(c, st, 40.0)
            self.assertEqual(st["sessions"], {})
            self.assertEqual(c.puts, [])        # 不收尾、不写 final


class TestDuties(TickBase):
    """2026-12-08 一些事儿：deadline payload → duties（docs/PLAN-web-recap-duties-20261208.md）。
    白盒直调 `_emit`（判据全在 `_duty.candidate`，桌面侧另有表驱动测试）。"""

    def _session(self):
        h, sid = "dddd00000000000d", "s_duty"
        c = FakeClient()
        c.live_now = [live_entry(h, sid)]
        c.lines_by[(h, sid)] = mklines(0, 5, 0, 2)
        c.visible[(h, sid)] = 5
        st = {}
        fake, _ = make_fake_chat()
        with mock.patch("build_notes._chat_json", fake):
            summary_job.tick(c, st, 0.0)
            return st["sessions"][(h, sid)]

    def test_chat_records_ups_and_session_into_doc_meta(self):
        """2026-12-16（总筹）：每课的 chat 把 (调用类, 上游 tag) 记进这节课的 ups、带会话号头；
        summary.json 顶层 meta.ups 只有调用类 / tag / 次数。没设记录器的别处不受影响。"""
        import llm_client
        sid = "s_0123456789ab"
        ups: list = []
        heads = []

        def fake(key, model, system, user, max_tokens, temperature=0.2, timeout=180.0, call_class=""):
            heads.append(llm_client.headers(key, call_class).get("X-ClassLive-Session"))
            llm_client._tl.up = "cmd:200" if call_class == "atom" else "cmd:timeout>openrouter:200"
            llm_client._take_up(call_class)
            return {}
        chat = summary_job._chat_for("dddd00000000000d", sid, ups)
        with mock.patch("build_notes._chat_json", fake), \
                mock.patch.object(summary_job, "_load_key", lambda: "cl-runner-0123456789abcdef"):
            chat("s", "b", 700, 0.2)
            chat("s", "b", 700, 0.2)
            chat("s", "b", 5000, 0.2)
        self.assertEqual(heads, [sid, sid, sid])
        self.assertEqual(ups, [("atom", "cmd:200"), ("atom", "cmd:200"), ("chapter", "cmd:timeout>openrouter:200")])
        self.assertIsNone(llm_client._up_log(), "调用完记录器复位（别的线程 / 桌面看不到）")
        fake_s = types.SimpleNamespace(sid=sid, lock=threading.Lock(), chapters={}, bullets={}, duties={}, ups=ups)
        meta = summary_job._doc(fake_s, False)["meta"]
        self.assertEqual(meta, {"ups": [{"call": "atom", "up": "cmd:200", "n": 2},
                                        {"call": "chapter", "up": "cmd:timeout>openrouter:200", "n": 1}]})

    def test_day_for_tz(self):
        # 开课当天按 job 的 tz：都柏林 09:00 UTC = 当天；坏 tz / 空 started_at 兑底不炸
        self.assertEqual(summary_job._day_for("2026-11-20T09:00:00Z", "Europe/Dublin"),
                         date(2026, 11, 20))
        self.assertEqual(summary_job._day_for("2026-11-20T23:30:00Z", "Asia/Shanghai"),
                         date(2026, 11, 21), "跨日按本地时区算")
        self.assertEqual(summary_job._day_for("2026-11-20T09:00:00Z", "Not/AZone"),
                         date(2026, 11, 20), "坏 tz 名 → UTC 兕底")
        self.assertIsInstance(summary_job._day_for("", "Europe/Dublin"), date)

    def test_deadline_emit_dedup_and_doc(self):
        s = self._session()
        self.assertEqual(s.day, date(2026, 11, 20), "开课当天作日期锚（live 表的 tz）")
        # 没时间指向 → 不认（`has_time_pointer` 那道闸门）
        s._emit({"kind": "deadline", "t": "00:01:00",
                 "quote": "There is an assignment on Brightspace", "zh": "有个作业",
                 "src": [1], "source": "regex", "changed": False})
        self.assertEqual(s.duties, {})
        # 有日期 → 认，id = sha1(quote) 前 12 位，字段一个不多一个不少
        s._emit({"kind": "deadline", "t": "00:02:00",
                 "quote": "The midterm is due next Friday", "zh": "期中考试下周五交",
                 "src": [2], "source": "regex", "changed": False})
        self.assertEqual(len(s.duties), 1)
        item = next(iter(s.duties.values()))
        self.assertEqual(set(item), DUTY_KEYS, item)
        self.assertEqual(item["id"],
                         hashlib.sha1(b"The midterm is due next Friday").hexdigest()[:12])
        self.assertEqual((item["type"], item["title"]), ("考试", "期中考试下周五交"))
        self.assertEqual(item["date"], "2026-11-27", "按开课当天推算的日期")
        # 2026-11-20 是周五："next Friday" 两种读法同一天 → 备选为空串
        self.assertEqual(item["alt_date"], "")
        self.assertFalse(item["undecided"])
        # 同 quote 再来（模型那条后到）→ 去重，不重置 dirty；新条目才置 dirty，下个 tick 就写回
        s.dirty = False
        s._emit({"kind": "deadline", "t": "00:03:00",
                 "quote": "The midterm is due next Friday", "zh": "",
                 "src": [3], "source": "model", "changed": True})
        self.assertEqual(len(s.duties), 1)
        self.assertFalse(s.dirty, "重复条目不重置 dirty")
        # 不同 quote → 第二条；_doc 带 duties（没有 → []）
        s._emit({"kind": "deadline", "t": "00:04:00",
                 "quote": "We moved the exam to December 20", "zh": "考试改到12月20日",
                 "src": [4], "source": "model", "changed": True})
        self.assertTrue(s.dirty, "新条目也要写回，别等下一章")
        doc = summary_job._doc(s, False)
        self.assertEqual(set(doc), TOP_KEYS)
        self.assertEqual(len(doc["duties"]), 2)
        self.assertEqual([d["id"] for d in doc["duties"]], list(s.duties),
                         "顺序 = 认到的先后")
        self.assertTrue(all(set(d) == DUTY_KEYS for d in doc["duties"]))
        # 没认到任何条目的课：duties = []（不是缺字段）
        s2 = self._session()
        self.assertEqual(summary_job._doc(s2, True)["duties"], [])


    def test_old_candidate_without_alt_date_no_keyerror(self):
        """2026-12-10：旧形状的 candidate（没 alt_date 那代）兑底 ""，不许 KeyError。"""
        s = self._session()
        old_cand = {"type": "其他", "title": "x", "quote": "due next Friday", "quote_kind": "verbatim",
                    "date": "2026-11-27", "time": "", "inferred": True, "phrase": "next Friday",
                    "undecided": False}   # ← 故意没有 alt_date
        with mock.patch.object(summary_job._duty, "candidate", return_value=dict(old_cand)):
            s._emit({"kind": "deadline", "t": "00:05:00",
                     "quote": "due next Friday", "zh": "x", "src": [5],
                     "source": "regex", "changed": False})
        self.assertEqual(len(s.duties), 1)
        item = next(iter(s.duties.values()))
        self.assertEqual(set(item), DUTY_KEYS)
        self.assertEqual(item["alt_date"], "")


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestDirtyRace(unittest.TestCase):
    """OCR E2：put_summary 往返期间又来的新章节（emit 置 dirty）不许被 put 之后的清零抹掉。"""

    def test_emit_during_put_keeps_dirty(self):
        import threading

        class S:
            def __init__(self, h, sid):
                self.hash, self.sid = h, sid
                self.lock = threading.Lock()
                self.dirty, self.done, self.finishing = True, False, False

        made = {}

        def mk(h, sid, entry=None):
            made["s"] = S(h, sid)
            return made["s"]

        class C:
            puts = 0

            def live(self):
                return [live_entry("a" * 16, "s_race")]

            def put_summary(self, h, sid, doc):
                C.puts += 1
                with made["s"].lock:
                    made["s"].dirty = True        # 模拟 worker 线程此刻 emit 了新章

        st = {}
        with mock.patch.object(summary_job, "_Session", mk), \
                mock.patch.object(summary_job, "_feed", lambda c, s: None), \
                mock.patch.object(summary_job, "_doc", lambda s, final: {}):
            summary_job.tick(C(), st, time.time())
        self.assertEqual(C.puts, 1)
        self.assertTrue(made["s"].dirty, "put 期间的新章被抹掉了")


class TestBullets(unittest.TestCase):
    """H4：`_grow_bullets` / `_doc` 的只追加 + Ref（纯函数，不起线程）。"""

    LINES = [{"seq": i, "en": f"Sentence {i} here.", "t": float(i * 10)} for i in range(1, 13)]

    def _c(self, hi, lead, body, cid=1, lo=1):
        return {"id": cid, "lo": lo, "hi": hi, "status": "interim",
                "para": {"lead": lead, "body": body}}

    def test_append_only_and_refs(self):
        g = summary_job._grow_bullets
        v1 = self._c(6, {"zh": "结论一", "src": [1, 6]}, [{"zh": "要点 A", "src": [2, 3]}])
        b1 = g([], v1, None, "s_0123456789ab", self.LINES)
        self.assertEqual([b["text"] for b in b1], ["结论一", "要点 A"])
        self.assertEqual(b1[1]["refs"][0]["seq"], [2, 3])
        self.assertEqual(b1[1]["refs"][0]["t"], [20.0, 30.0])
        self.assertEqual(b1[1]["refs"][0]["quote"],
                         {"exact": "Sentence 2 here. Sentence 3 here.",
                          "prefix": "Sentence 1 here.", "suffix": "Sentence 4 here."})
        # 第二版：结论重写、旧要点改了措辞、新内容一条 → 只追加新内容那条，旧的一字不动
        v2 = self._c(12, {"zh": "结论一（改写）", "src": [1, 12]},
                     [{"zh": "要点 A（改写）", "src": [2, 3]}, {"zh": "要点 B", "src": [8, 9]}])
        b2 = g(b1, v2, 6, "s_0123456789ab", self.LINES)
        self.assertEqual([b["text"] for b in b2], ["结论一", "要点 A", "要点 B"])
        self.assertEqual([b["id"] for b in b2], ["c1-1", "c1-2", "c1-3"])
        self.assertIs(b2[0], b1[0])
        # 合成失败上层原样再发上一版：句号没涨 → 一条不加
        self.assertEqual(len(g(b2, v2, 12, "s_0123456789ab", self.LINES)), 3)
        # 没段落（空壳）→ 原样
        self.assertIs(g(b2, {"id": 1, "para": None}, 12, "s_0123456789ab", self.LINES), b2)

    def test_bad_sid_drops_ref_keeps_bullet(self):
        b = summary_job._grow_bullets([], self._c(3, {"zh": "结论", "src": [1]}, []), None,
                                      "bad sid!", self.LINES)
        self.assertEqual((b[0]["text"], b[0]["refs"]), ("结论", []))

    def test_doc_summary_is_bullets_and_split_filters(self):
        s = summary_job._Session.__new__(summary_job._Session)
        s.sid, s.lock = "s_0123456789ab", __import__("threading").Lock()
        s.duties = {}
        # 拆章后旧章缩到 1–6：引在 8–9 的那条不再算旧章的
        s.chapters = {1: {"id": 1, "lo": 1, "hi": 6, "status": "final", "title_zh": "旧章",
                          "para": {"lead": {"zh": "整段"}, "body": []}}}
        mk = lambda t, a, b: {"id": t, "text": t, "refs": [{"kind": "session", "sid": s.sid, "seq": [a, b]}]}
        s.bullets = {1: [mk("甲", 1, 6), mk("乙", 8, 9)]}
        doc = summary_job._doc(s, True)
        self.assertEqual(doc["v"], 2)
        ch = doc["chapters"][0]
        self.assertEqual([b["text"] for b in ch["bullets"]], ["甲"])
        self.assertEqual(ch["summary"], "甲")
        s.bullets = {}
        self.assertEqual(summary_job._doc(s, True)["chapters"][0]["summary"], "整段")
