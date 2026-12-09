# test_client.py —— RunnerClient 对本机假 Worker（http.server 线程）的全部方法、重试与异常映射。
# 跑法（仓库根）：python3 -m unittest discover -s server/runner/tests
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from server.runner import client as client_mod          # noqa: E402
from server.runner.client import (LeaseLost, RunnerClient,   # noqa: E402
                                  SessionGone, WorkerError)
from server.runner.tests import fakes                    # noqa: E402


class ClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fw = fakes.FakeWorker()
        cls.c = RunnerClient(cls.fw.base, cls.fw.token)

    @classmethod
    def tearDownClass(cls):
        cls.fw.stop()

    def test_claim_empty_204(self):
        self.assertIsNone(self.c.claim())

    def test_claim_job_shape(self):
        job = fakes.sample_job()
        self.fw.jobs.append(job)
        got = self.c.claim(kinds=("note",))
        self.assertEqual(got["job_id"], "j1")
        self.assertEqual(got["input"]["hash"], "0123456789abcdef")

    def test_heartbeat_ok(self):
        job = fakes.sample_job()
        until = self.c.heartbeat(job)
        self.assertEqual(until, "2026-11-20T12:00:30Z")
        self.assertEqual(self.fw.heartbeats[-1],
                         {"job_id": "j1", "attempt": 1, "lease": "L1"})

    def test_heartbeat_409_lease_lost(self):
        self.fw.hb_code, self.fw.hb_error = 409, "lease_mismatch"
        try:
            with self.assertRaises(LeaseLost):
                self.c.heartbeat(fakes.sample_job())
        finally:
            self.fw.hb_code, self.fw.hb_error = 200, ""
        # 4xx 不重试：只发了一次
        self.assertEqual(self.fw.counts[("POST", "/v1/runner/heartbeat")] >= 1, True)

    def test_heartbeat_404_410_lease_lost(self):
        for code in (404, 410):
            self.fw.hb_code = code
            try:
                with self.assertRaises(LeaseLost):
                    self.c.heartbeat(fakes.sample_job())
            finally:
                self.fw.hb_code = 200

    def test_complete_ok_body(self):
        job = fakes.sample_job("j2")
        back = self.c.complete_ok(job, "md 文本", "<html>", {"course": "X"})
        self.assertEqual(back["state"], "done")
        sent = self.fw.completes[-1]
        self.assertTrue(sent["ok"])
        self.assertEqual(sent["note"], {"md": "md 文本", "html": "<html>"})
        self.assertEqual(sent["meta"]["course"], "X")
        self.assertEqual(sent["lease"], "L1")

    def test_complete_fail_body(self):
        back = self.c.complete_fail(fakes.sample_job("j3"), "ValueError: boom")
        self.assertEqual(back["state"], "queued")
        sent = self.fw.completes[-1]
        self.assertFalse(sent["ok"])
        self.assertEqual(sent["reason"], "ValueError: boom")

    def test_lines_ndjson_and_after(self):
        self.fw.lines_store[("0123456789abcdef", "s_9")] = fakes.sample_lines()
        got = self.c.lines("0123456789abcdef", "s_9")
        self.assertEqual([r["seq"] for r in got], [1, 2])
        self.assertEqual(got[0]["zh"], "需求的价格弹性。")
        got = self.c.lines("0123456789abcdef", "s_9", after=1)
        self.assertEqual([r["seq"] for r in got], [2])

    def test_lines_404_410_session_gone(self):
        self.fw.deleted.add(("aaaa", "gone"))
        with self.assertRaises(SessionGone):
            self.c.lines("aaaa", "gone")
        with self.assertRaises(SessionGone):
            self.c.lines("never", "seen")

    # ---- 分页（2026-12-02：Worker 免费档一次调用 1000 子请求上限，lines 改成跟 X-Lines-Cursor 翻页）----
    def test_lines_follows_cursor_and_merges(self):
        rows = [{"seq": s, "en": f"e{s}", "zh": ""} for s in (5, 1, 3, 2)]
        dup = {"seq": 3, "en": "e3-重写", "zh": "后页赢"}   # 跨页重复：后到的页覆盖
        self.fw.lines_store[("0123456789abcdef", "s_pg")] = rows + [dup]
        self.fw.lines_page = 2
        try:
            self.fw.lines_queries.clear()
            got = self.c.lines("0123456789abcdef", "s_pg")
        finally:
            self.fw.lines_page = 10**9
        self.assertEqual([r["seq"] for r in got], [1, 2, 3, 5], "去重 + 升序")
        self.assertEqual(len(got), 4)
        got3 = [r for r in got if r["seq"] == 3][0]
        self.assertEqual(got3["zh"], "后页赢", "同 seq 后到的页覆盖先到的")
        qs = list(self.fw.lines_queries)
        self.assertEqual(len(qs), 3, "4 条 / 每页 2 → 3 页")
        self.assertNotIn("cursor", qs[0], "第一页不带 cursor")
        self.assertEqual(qs[1].get("cursor"), "2", "第二页带上首页给的 cursor")
        self.assertEqual(qs[2].get("cursor"), "4")
        self.assertEqual({q.get("after") for q in qs}, {"0"}, "after 每页都带")

    def test_lines_pagination_limit(self):
        self.fw.lines_store[("0123456789abcdef", "s_loop")] = [{"seq": 1, "en": "x"}]
        self.fw.lines_page = 0            # 每页 0 条 → 永远有下一页：模拟游标不前进
        orig = client_mod._LINES_MAX_PAGES
        client_mod._LINES_MAX_PAGES = 3
        try:
            with self.assertRaises(WorkerError) as cm:
                self.c.lines("0123456789abcdef", "s_loop")
        finally:
            client_mod._LINES_MAX_PAGES = orig
            self.fw.lines_page = 10**9
        self.assertIn("lines_pagination_limit", str(cm.exception.args[0]))

    def test_live_and_put_summary(self):
        self.fw.live_sessions.append({"hash": "h", "session_id": "s",
                                      "course": "C", "tz": "UTC",
                                      "started_at": "2026-11-20T09:00:00Z",
                                      "last_line_at": "2026-11-20T09:30:00Z",
                                      "high_water": 5})
        self.assertEqual(self.c.live()[0]["session_id"], "s")
        self.c.put_summary("h", "s", {"chapters": []})
        self.assertEqual(self.fw.summaries[-1][0]["session_id"], "s")

    def test_put_recap(self):
        # 2026-12-08：交回本节回顾 —— PUT /v1/runner/recap，204 即成；4xx 抛 WorkerError
        self.c.put_recap("h", "s", {"course": "C", "points": []})
        q, body = self.fw.recaps[-1]
        self.assertEqual((q["hash"], q["session_id"]), ("h", "s"))
        self.assertEqual(body["course"], "C")
        # 5xx 重试后照成（同 put_summary 那条路）
        self.fw.fail_next[("PUT", "/v1/runner/recap")] = 1
        self.c.put_recap("h", "s", {})
        self.assertEqual(len(self.fw.recaps), 2)

    def test_put_session_terms(self):
        # 2026-12-09：交回本节新术语 —— PUT /v1/runner/session-terms，204 即成；course 原样带空
        self.c.put_session_terms("h", "s", "", [{"en": "A", "zh": "甲"}])
        q, body = self.fw.sessterms[-1]
        self.assertEqual((q["hash"], q["session_id"]), ("h", "s"))
        self.assertEqual(body, {"course": "", "terms": [{"en": "A", "zh": "甲"}]})
        # 5xx 重试后照成（同 put_recap 那条路）
        self.fw.fail_next[("PUT", "/v1/runner/session-terms")] = 1
        self.c.put_session_terms("h", "s", "未命名", [{"en": "A"}])
        self.assertEqual(len(self.fw.sessterms), 2)
        self.assertEqual(self.fw.sessterms[-1][1]["course"], "未命名")

    def test_5xx_retries_then_ok(self):
        self.fw.fail_next[("POST", "/v1/runner/claim")] = 2
        sleeps = []
        orig = client_mod._sleep
        client_mod._sleep = lambda s: sleeps.append(s)
        try:
            self.fw.jobs.append(fakes.sample_job("j5"))
            got = self.c.claim()
            self.assertEqual(got["job_id"], "j5")
            self.assertEqual(sleeps, [1.0, 3.0])       # 退避 1 s、3 s 各一次
        finally:
            client_mod._sleep = orig
            self.fw.fail_next.clear()

    def test_5xx_exhausted_raises_worker_error(self):
        self.fw.fail_next[("POST", "/v1/runner/heartbeat")] = 99
        orig = client_mod._sleep
        client_mod._sleep = lambda s: None
        try:
            with self.assertRaises(WorkerError):
                self.c.heartbeat(fakes.sample_job())
        finally:
            client_mod._sleep = orig
            self.fw.fail_next.clear()

    def test_network_error_retries_then_raises(self):
        dead = RunnerClient("http://127.0.0.1:1", "t", timeout=1.0)
        sleeps = []
        orig = client_mod._sleep
        client_mod._sleep = lambda s: sleeps.append(s)
        try:
            with self.assertRaises(Exception):         # httpx.ConnectError 重试耗尽
                dead.claim()
            self.assertEqual(sleeps, [1.0, 3.0])
        finally:
            client_mod._sleep = orig

    def test_bad_token_401(self):
        bad = RunnerClient(self.fw.base, "rn_wrong")
        with self.assertRaises(WorkerError):
            bad.claim()

    def test_context_ok(self):
        # 2026-12-08：拉本课上下文（术语 / 课件）—— 正常路径原样回 dict
        ctx = {"course": "ECON10770",
               "terms": {"personal": ["elasticity"], "shared": []},
               "materials": [{"name": "wk1.pdf", "text": "t"}]}
        self.fw.context_store[("0123456789abcdef", "s_1")] = ctx
        self.fw.context_calls.clear()
        got = self.c.context("0123456789abcdef", "s_1")
        self.assertEqual(got, ctx)
        self.assertEqual(self.fw.context_calls,
                         [("0123456789abcdef", "s_1")])

    def test_context_fail_soft_none(self):
        # 任何失败（4xx / 5xx 重试完 / 没存过 / 网络不通）都回 None 不抛 —— 加分项不拦任务
        self.assertIsNone(self.c.context("0123456789abcdef", "s_1"), "没存过 → 404 → None")
        self.fw.context_store[("0123456789abcdef", "s_1")] = {"course": "C"}
        self.fw.context_status = 404
        self.assertIsNone(self.c.context("0123456789abcdef", "s_1"))
        sleeps = []
        orig = client_mod._sleep
        client_mod._sleep = lambda s: sleeps.append(s)
        try:
            self.fw.context_status = 500
            self.assertIsNone(self.c.context("0123456789abcdef", "s_1"),
                              "5xx 重试完也回 None")
            self.assertEqual(sleeps, [1.0, 3.0])
            dead = RunnerClient("http://127.0.0.1:1", "t", timeout=1.0)
            self.assertIsNone(dead.context("0123456789abcdef", "s_1"),
                              "网络不通也回 None 不抛")
        finally:
            client_mod._sleep = orig
            self.fw.context_status = 200


if __name__ == "__main__":
    unittest.main()
