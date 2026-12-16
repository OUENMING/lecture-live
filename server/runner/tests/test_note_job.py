# test_note_job.py —— run_note 成功路径（假模型：patch 桌面真正的模型出口 llm_client.chat_json）
# 与失败路径（缺通行码 / SessionGone / 租约丢）。全程 HOME 指向临时目录（读写两端一起隔离）。
# ⚠️ HOME 在 import 桌面模块之前设好（paths.STATE_ROOT import 时算）；与其他 runner 测试共用。
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

_HOME = os.environ.get("CLASSLIVE_RUNNER_TEST_HOME") or tempfile.mkdtemp(
    prefix="cl-runner-test-")
os.environ["CLASSLIVE_RUNNER_TEST_HOME"] = _HOME
os.environ["HOME"] = _HOME

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import llm_client                                   # noqa: E402
from server.runner import note_job                  # noqa: E402
from server.runner.client import SessionGone        # noqa: E402
from server.runner.tests import fakes               # noqa: E402

_CRED = Path(_HOME) / ".classlive" / "credentials"
#: ⚠️ 用 sk- 形假 key：cl- 通行码会让 keypoints 的 Jev 走真 Worker（测试不联网）。
_TEST_KEY = "sk-test-runner-key"


class FakeClient:
    """假 Worker client：只要 lines / context / complete_ok / complete_fail。"""

    def __init__(self, rows=None, err=None, ctx=None, ctx_err=None, recap_err=None,
                 terms_err=None):
        self.rows = rows or []
        self.err = err
        self.ctx = ctx
        self.ctx_err = ctx_err
        self.recap_err = recap_err
        self.terms_err = terms_err
        self.oks: list = []
        self.fails: list = []
        self.recaps: list = []          # (hash, session_id, doc) —— PUT /v1/runner/recap
        self.terms_uploads: list = []   # (hash, session_id, course, terms) —— PUT /v1/runner/session-terms
        self.lines_calls = 0
        self.context_calls: list = []

    def lines(self, hash, session_id, after=0):
        self.lines_calls += 1
        if self.err:
            raise self.err
        return [r for r in self.rows if int(r.get("seq") or 0) > int(after)]

    def context(self, hash, session_id):
        self.context_calls.append((hash, session_id))
        if self.ctx_err:
            raise self.ctx_err
        return self.ctx

    def complete_ok(self, job, md, html, meta):
        self.oks.append({"job": dict(job), "md": md, "html": html, "meta": dict(meta)})

    def complete_fail(self, job, reason):
        self.fails.append(str(reason))

    def put_recap(self, hash, session_id, doc):
        if self.recap_err:
            raise self.recap_err
        self.recaps.append((hash, session_id, doc))

    def put_session_terms(self, hash, session_id, course, terms):
        if self.terms_err:
            raise self.terms_err
        self.terms_uploads.append((hash, session_id, course, terms))


def _fake_chat(calls):
    """桌面管道真正调模型的出口（obsidian_writer._chat/_chat_meta、note_merge、polish）
    全走 `llm_client.chat_json` —— patch 它，返回够桌面 JSON 解析的空复习层。"""
    def chat(key, model, system, user, **kw):
        calls.append({"model": model, "call_class": kw.get("call_class") or "",
                      "has_bill": "X-ClassLive-Bill-To" in llm_client.headers(key)})
        obj = {"sections": []}
        if kw.get("return_meta"):
            return obj, "stop", 2
        return obj
    return chat


class NoteJobTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._env = {k: os.environ.get(k) for k in
                    ("DEEPSEEK_API_KEY", "OBSIDIAN_VAULT", "CLASSLIVE_NOTE_MERGE")}
        cls._chat = llm_client.chat_json
        cls._hdr = llm_client.headers

    @classmethod
    def tearDownClass(cls):
        llm_client.chat_json = cls._chat
        llm_client.headers = cls._hdr
        for k, v in cls._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def setUp(self):
        _CRED.parent.mkdir(parents=True, exist_ok=True)
        _CRED.write_text(_TEST_KEY, encoding="utf-8")
        self.home = Path(_HOME)
        self.calls: list = []
        llm_client.chat_json = _fake_chat(self.calls)
        self.logs: list = []

    def tearDown(self):
        llm_client.chat_json = self._chat

    def _job(self, **kw):
        return fakes.sample_job(**kw)

    def test_success_complete_ok(self):
        c = FakeClient(rows=fakes.sample_lines())
        job = self._job()
        note_job.run_note(c, job, home=self.home, log=self.logs.append)
        self.assertEqual(len(c.oks), 1)
        self.assertEqual(c.fails, [])
        got = c.oks[0]
        self.assertIn("ECON10770", got["md"])
        self.assertIn("2026-11-20", got["md"])
        self.assertIn("<", got["html"][:200])          # 详细版 HTML 真出了
        self.assertEqual(got["meta"]["course"], "ECON10770")
        self.assertEqual(got["meta"]["lines"], 2)
        self.assertTrue(self.calls)                    # 复习层真的调了模型出口
        self.assertTrue(all(x["model"] == "deepseek-flash" for x in self.calls))
        # 每条任务独立目录，交回后删掉：VPS 上不留用户笔记，也不在共用笔记库里串课（Claude 11-20）
        self.assertFalse((self.home / "Desktop" / "烤菠萝的笔记库").exists())
        jobs = self.home / "jobs"
        self.assertEqual(list(jobs.iterdir()) if jobs.exists() else [], [])

    def test_marks_reach_note(self):
        # 2026-12-08：网页课上标记（input.marks，服务端句号）要进笔记的 ❓ 那一节，不再写「0 处标记」
        c = FakeClient(rows=fakes.sample_lines())
        job = self._job()
        job["input"]["marks"] = [1]
        note_job.run_note(c, job, home=self.home, log=self.logs.append)
        self.assertEqual(c.fails, [])
        md = c.oks[0]["md"]
        self.assertIn("❓ 1 处标记", md)
        self.assertIn("需求的价格弹性。", md.split("❓ 1 处标记", 1)[1])
        self.assertTrue(any("课上标记 1/1" in str(x) for x in self.logs), self.logs)

    def test_no_marks_zero(self):
        c = FakeClient(rows=fakes.sample_lines())
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertIn("❓ 0 处标记", c.oks[0]["md"])

    def test_bill_to_cleared_after_job(self):
        # OCR 11-22：上一条任务的计费头不许留给下一条（hash 非法时会记到上一个用户名下）
        c = FakeClient(rows=fakes.sample_lines())
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        from server.runner import billing
        self.assertEqual(billing._default, "")

    def test_bill_to_header_installed(self):
        note_job.install_bill_to("0123456789abcdef")
        h = llm_client.headers("cl-runner-testcode", "")
        self.assertEqual(h["X-ClassLive-Bill-To"], "0123456789abcdef")
        # 直连 sk- key 也带头（Worker 只在码名=runner 时才认，宁多勿漏）
        note_job.install_bill_to("fedcba9876543210")
        self.assertEqual(llm_client.headers("sk-x")["X-ClassLive-Bill-To"],
                         "fedcba9876543210")
        note_job.install_bill_to("not-a-hash", log=self.logs.append)   # 不合形状 → 不装
        self.assertIn("fedcba9876543210",
                      llm_client.headers("sk-x")["X-ClassLive-Bill-To"] + "x")

    def test_bill_header_passes_deadline(self):
        # OCR 12-10：billing 包装少收 deadline → chat_json 三参调用在 runner 上全 TypeError（atom / 节计划 / 回顾静默失败）
        note_job.install_bill_to("0123456789abcdef")
        h = llm_client.headers("cl-runner-testcode", "note", 150.0)
        self.assertEqual(h["X-ClassLive-Bill-To"], "0123456789abcdef")
        self.assertIn("X-ClassLive-Deadline", h)

    def test_fail_missing_credentials(self):
        cred_backup = _CRED.read_text(encoding="utf-8")
        _CRED.unlink()
        try:
            c = FakeClient(rows=fakes.sample_lines())
            note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
            self.assertEqual(c.oks, [])
            self.assertEqual(len(c.fails), 1)
            self.assertIn("通行码", c.fails[0])
        finally:
            _CRED.write_text(cred_backup, encoding="utf-8")

    def test_fail_session_gone(self):
        c = FakeClient(err=SessionGone("410 session_deleted"))
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertEqual(c.oks, [])
        self.assertEqual(len(c.fails), 1)
        self.assertIn("SessionGone", c.fails[0])

    def test_fail_empty_lines(self):
        c = FakeClient(rows=[])
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertEqual(len(c.fails), 1)
        self.assertIn("一句都没有", c.fails[0])

    def test_cancel_no_complete(self):
        c = FakeClient(rows=fakes.sample_lines())
        job = self._job()
        job["_cancel"] = threading.Event()
        job["_cancel"].set()
        note_job.run_note(c, job, home=self.home, log=self.logs.append)
        self.assertEqual(c.oks, [])
        self.assertEqual(c.fails, [])          # 停手不交，也不算失败

    def test_raw_level_no_model_calls(self):
        c = FakeClient(rows=fakes.sample_lines())
        note_job.run_note(c, self._job(level="raw"), home=self.home,
                          log=self.logs.append)
        self.assertEqual(len(c.oks), 1)
        self.assertEqual(self.calls, [])       # 纯转录档：一个模型请求都不发
        self.assertIn("ECON10770", c.oks[0]["md"])

    def _hold_rmtree(self, *hold: Path):
        """按住 run_note finally 里对这几个目录的删除（验尸用），测试自己满小心地清。"""
        real = note_job.shutil.rmtree
        holds = {Path(p) for p in hold}

        def wrapped(p, ignore_errors=False, *a, **k):
            if Path(p) in holds:
                return
            return real(p, ignore_errors=ignore_errors, *a, **k)
        note_job.shutil.rmtree = wrapped
        self.addCleanup(lambda: setattr(note_job.shutil, "rmtree", real))
        return holds

    def test_context_writes_glossary_and_materials(self):
        # 2026-12-08：context 的术语 → <work>/glossary/<课名>.txt（personal 前、shared 补、
        # 折叠去重）；课件 → RUNNER_HOME 的 courses/<课名>/materials/；仓库根 glossary/ 一条不动。
        ctx = {"course": "ECON10770",
               "terms": {"personal": ["price elasticity", "Marginal Cost"],
                         "shared": ["Price Elasticity", "deadweight loss"]},
               "materials": [{"name": "wk1.pdf", "text": "chapter one"},
                             {"name": "wk2.pptx", "text": "chapter two"}]}
        c = FakeClient(rows=fakes.sample_lines(), ctx=ctx)
        work = self.home / "jobs" / "j1"
        courses = self.home / ".classlive" / "courses"
        self._hold_rmtree(work, courses)
        repo_gl = note_job._REPO_ROOT / "glossary"
        before = sorted(p.name for p in repo_gl.iterdir())
        try:
            note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        finally:
            after = sorted(p.name for p in repo_gl.iterdir())
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(courses, ignore_errors=True)
        self.assertEqual(len(c.oks), 1, self.logs)
        self.assertEqual(c.fails, [])
        self.assertEqual(after, before, "仓库根 glossary/ 不新增、不改动")
        # 术语表写在 work 里：personal 在前、shared 补位、大小写折叠去重
        gl = (work / "glossary" / "ECON10770.txt").read_text(encoding="utf-8")
        self.assertTrue(gl.startswith(
            "price elasticity\nMarginal Cost\ndeadweight loss\n"), repr(gl))
        self.assertTrue((work / "glossary.txt").exists(), "公共表拷进 work（管道入口）")
        # 课件写在 RUNNER_HOME 的 courses/ 下（Materials.for_course 认 .md）
        mats = sorted(p.name for p in (courses / "ECON10770" / "materials").iterdir())
        self.assertEqual(mats, ["wk1.pdf.md", "wk2.pptx.md"])
        self.assertEqual(c.oks[0]["meta"]["course"], "ECON10770")

    def test_context_missing_fail_soft(self):
        # context 拿不到（网络 / 4xx / 老客户端设 None）：照常出笔记，日志记一行
        c = FakeClient(rows=fakes.sample_lines(), ctx=None)
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertEqual(len(c.oks), 1)
        self.assertEqual(c.fails, [])
        self.assertTrue(any("没拿到本课上下文" in str(x) for x in self.logs), self.logs)
        # 跑完 <work> 与 courses/ 都没了（fail-soft 也不留垃圾；jobs/ 外壳可以留但必须空）
        jobs = self.home / "jobs"
        self.assertEqual(list(jobs.iterdir()) if jobs.exists() else [], [], "work 删干净")
        self.assertFalse((self.home / ".classlive" / "courses").exists())

    def test_ups_into_note_and_recap_meta(self):
        """2026-12-16（总筹）：每次模型调用的 (调用类, 上游 tag) 进 meta.ups —— 回顾那几类进回顾、其余进笔记；
        只有调用类 / tag / 次数；会话号头带上；任务完就清（桌面路径不受影响）。"""
        base = llm_client.chat_json
        seen_session = []

        def rec_chat(key, model, system, user, **kw):
            cls = kw.get("call_class") or ""
            seen_session.append(llm_client.headers(key, cls).get("X-ClassLive-Session"))
            llm_client._tl.up = "cmd:timeout>openrouter:200" if cls.startswith("recap") else "cmd:200"
            llm_client._take_up(cls)
            return base(key, model, system, user, **kw)
        llm_client.chat_json = rec_chat
        ctx = {"course": "ECON10770", "terms": {"personal": [], "shared": []}, "materials": [],
               "duties": [{"id": "aaa111bbb222", "type": "作业截止", "title": "Problem set 6",
                           "quote": "problem set 6 due next Monday", "quote_kind": "verbatim",
                           "date": "2026-11-23", "time": "18:00", "inferred": True,
                           "phrase": "next Monday", "undecided": False, "decision": "keep"}]}
        c = FakeClient(rows=fakes.sample_lines(), ctx=ctx)
        job = self._job(session_id="s_0123456789ab")
        note_job.run_note(c, job, home=self.home, log=self.logs.append)
        self.assertEqual(len(c.oks), 1, self.logs)
        ups = c.oks[0]["meta"]["ups"]
        self.assertTrue(ups, "笔记 meta.ups 要有记录")
        for u in ups:
            self.assertEqual(set(u), {"call", "up", "n"})
            self.assertFalse(u["call"].startswith("recap"))
            self.assertEqual(u["up"], "cmd:200")
        self.assertEqual(sum(u["n"] for u in ups),
                         sum(1 for x in self.calls if not x["call_class"].startswith("recap")))
        self.assertTrue(c.recaps, self.logs)
        rups = c.recaps[0][2]["meta"]["ups"]      # 回顾那份单独记（本用例回顾没调模型 → 空列表，但字段在）
        self.assertTrue(all(u["call"].startswith("recap") for u in rups), rups)
        self.assertEqual(sum(u["n"] for u in rups),
                         sum(1 for x in self.calls if x["call_class"].startswith("recap")))
        sid = job["input"]["session_id"]
        self.assertTrue(seen_session and all(x == sid for x in seen_session), seen_session)
        self.assertIsNone(llm_client._up_log(), "任务完就清记录器")
        self.assertNotIn("X-ClassLive-Session", llm_client.headers(_TEST_KEY, "note"), "任务完就清会话号")

    def test_duties_jsonl_and_recap_roundtrip(self):
        # 2026-12-08：context 的 duties → 旁路文件（先 item 再 decision，keep→saved / ignore→ignored）；
        # recap_fn 合并 prev_recap 交回 —— 忽略的不算、按开课当天过滤。
        ctx = {
            "course": "ECON10770",
            "terms": {"personal": [], "shared": []}, "materials": [],
            "duties": [
                {"id": "aaa111bbb222", "type": "作业截止", "title": "Problem set 6",
                 "quote": "problem set 6 due next Monday", "quote_kind": "verbatim",
                 "date": "2026-11-23", "time": "18:00", "inferred": True,
                 "phrase": "next Monday", "undecided": False, "decision": "keep"},
                {"id": "ccc333ddd444", "type": "其他", "title": "阅读第 7 章",
                 "quote": "read chapter 7", "quote_kind": "verbatim",
                 "date": "", "time": "", "inferred": False, "phrase": "",
                 "undecided": True, "decision": "ignore"},
                {"id": "eee555fff666", "type": "考试", "title": "期中",
                 "quote": "midterm", "quote_kind": "paraphrase",
                 "date": "2026-12-04", "time": "", "inferred": False,
                 "phrase": "", "undecided": False, "decision": ""},
            ],
            "prev_recap": {"session_id": "s_prev", "date": "2026-11-13",
                           "recap": {"course": "ECON10770", "date": "2026-11-13",
                                     "duties": [{"type": "作业截止", "title": "旧作业",
                                                 "date": "2026-11-27"}]}},
        }
        c = FakeClient(rows=fakes.sample_lines(), ctx=ctx)
        work = self.home / "jobs" / "j1"
        # 先用真 rmtree 清掉前面用例 hold 吞掉的残留（session_md 撞名会出 _2 变体，
        # 下面 glob 就会拿错文件）—— 然后才装 hold 防本用例 run_note 的 finally 删目录。
        shutil.rmtree(work, ignore_errors=True)
        self._hold_rmtree(work)
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        try:
            self.assertEqual(len(c.oks), 1, self.logs)
            self.assertEqual(c.fails, [])
            # 笔记的「一些事儿」那节：记下的 + 未确认 都在，忽略的不写
            md = c.oks[0]["md"]
            self.assertIn("Problem set 6", md)
            self.assertIn("期中", md)
            self.assertNotIn("阅读第 7 章", md)
            # 旁路文件：先 item 再 decision，action 翻成桌面那套
            import duty as _duty
            sidecar = _duty.sidecar_path(next(work.joinpath("sessions").glob("*.md")))
            items = _duty.load(sidecar)
            by_id = {i["id"]: i for i in items}
            self.assertEqual(by_id["aaa111bbb222"]["action"], "saved")
            self.assertEqual(by_id["ccc333ddd444"]["action"], "ignored")
            self.assertEqual(by_id["eee555fff666"]["action"], "pending")
            raw_lines = sidecar.read_text(encoding="utf-8").splitlines()
            kinds = [__import__("json").loads(x).get("kind") for x in raw_lines if x.strip()]
            self.assertEqual(kinds, ["item", "decision", "item", "decision", "item"],
                             "先 item 再 decision；未决定的不写 decision")
        finally:
            shutil.rmtree(work, ignore_errors=True)
        # 回顾交回：course / 合并后的 duties（这节记下的 + 上节传下的；忽略的不算）
        self.assertEqual(len(c.recaps), 1)
        rh, rs, recap = c.recaps[0]
        self.assertEqual((rh, rs), ("0123456789abcdef", "s_1"))
        self.assertEqual(recap["course"], "ECON10770")
        self.assertEqual([d["title"] for d in recap["duties"]],
                         ["Problem set 6", "期中", "旧作业"])
        self.assertTrue(self.calls, "回顾那次模型调用走 llm_client（假桩）")

    def test_recap_main_call_uses_recap_class(self):
        # 2026-12-16：回顾主调用带 call_class=recap —— 漏了会被 Worker 当 legacy（1200 预算）落 DeepSeek 直连
        def chat(key, model, system, user, **kw):
            self.calls.append({"model": model, "call_class": kw.get("call_class") or ""})
            return {"points": [{"name": "弹性", "explain": "敏感程度"}]}
        llm_client.chat_json = chat
        cap: list = []
        fn = note_job._recap_fn_for(key=_TEST_KEY, raw=False, day=None, ctx={}, log=self.logs.append, capture=cap)
        fn({"course": "ECON10770", "date": "2026-12-16", "session": "s_1",
            "chapters": {"chapters": [{"title": "Elasticity", "title_zh": "弹性", "status": "final", "t0": "00:05",
                                       "sentences": [{"zh": "弹性衡量敏感程度。"}]}]}})
        self.assertEqual([x["call_class"] for x in self.calls], ["recap"])

    def test_recap_points_get_refs_via_recap_ref_class(self):
        # R1 收尾（12-16）：回顾要点挂本节原句 —— 额外一次调用、调用类 recap-ref、只认候选里的句号、带引文 Ref
        import record_ref
        lines = fakes.sample_lines()

        def chat(key, model, system, user, **kw):
            self.calls.append({"model": model, "call_class": kw.get("call_class") or ""})
            self.assertIn("[1] Price elasticity of demand.", user)
            return {"picks": [{"point": 1, "seqs": [1, 2, 99]}, {"point": 2, "seqs": [1]}]}
        llm_client.chat_json = chat
        recap = {"points": [{"name": "需求价格弹性（price elasticity of demand）", "explain": "敏感程度"},
                            {"name": "货币乘数（money multiplier）", "explain": "没讲"}]}
        note_job._attach_recap_refs(recap, lines, session_id="s_1", key=_TEST_KEY, raw=False,
                                    log=self.logs.append)
        p1, p2 = recap["points"]
        self.assertEqual(p1["seqs"], [1], "2 / 99 不在候选里")
        self.assertEqual(record_ref.resolve_ref(p1["refs"][0], lines)[0], "verified")
        self.assertEqual(p1["refs"][0]["sid"], "s_1")
        self.assertEqual((p2["seqs"], p2["refs"]), ([], []), "没候选的要点：空，不编")
        self.assertEqual([x["call_class"] for x in self.calls], ["recap-ref"], "额外调用只有一次、调用类 recap-ref")
        self.assertTrue(any("1/2 条挑到原句" in str(x) for x in self.logs), self.logs)

    def test_recap_ref_raw_or_failure_gives_empty(self):
        def boom(*_a, **_k):
            raise RuntimeError("429")
        llm_client.chat_json = boom
        for raw, key in [(False, _TEST_KEY), (True, _TEST_KEY), (False, None)]:
            recap = {"points": [{"name": "需求价格弹性（price elasticity of demand）", "explain": "x"}]}
            note_job._attach_recap_refs(recap, fakes.sample_lines(), session_id="s_1", key=key, raw=raw,
                                        log=self.logs.append)
            self.assertEqual((recap["points"][0]["seqs"], recap["points"][0]["refs"]), ([], []))

    def test_run_note_calls_recap_refs(self):
        # 接线：run_note 交回顾之前走了这一步（假模型下没要点 → 0/0，照样交）
        c = FakeClient(rows=fakes.sample_lines())
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertEqual(len(c.recaps), 1)
        self.assertTrue(any("回顾要点出处：0/0" in str(x) for x in self.logs), self.logs)

    def test_recap_put_failure_only_logs(self):
        # 回顾交回失败（老 Worker / 网络）→ 只记日志，笔记照交
        ctx = {"course": "ECON10770", "terms": {"personal": [], "shared": []},
               "materials": [], "duties": [], "prev_recap": None}
        c = FakeClient(rows=fakes.sample_lines(), ctx=ctx,
                       recap_err=RuntimeError("legacy worker: 404"))
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertEqual(len(c.oks), 1)
        self.assertEqual(c.fails, [])
        self.assertTrue(any("回顾交回失败" in str(x) for x in self.logs), self.logs)

    def test_raw_level_recap_skeleton_no_model(self):
        # 纯转录档：回顾照交（骨架：points 空、stars 走 Jev 兜底），但一个模型请求都不发
        c = FakeClient(rows=fakes.sample_lines())
        note_job.run_note(c, self._job(level="raw"), home=self.home,
                          log=self.logs.append)
        self.assertEqual(self.calls, [])
        self.assertEqual(len(c.recaps), 1)
        self.assertEqual(c.recaps[0][2]["points"], [])

    def test_recap_title_first_chapter(self):
        # 2026-12-09 开课台「上一节标题」：recap 交回带 title = 第一章中文标题
        # （title_zh 优先 → title → ""）；桌面 recap.py 不改，只在 runner 侧补字段。
        cap: list = []
        fn = note_job._recap_fn_for(key=None, raw=True, day="2026-12-09",
                                    ctx=None, log=self.logs.append, capture=cap)
        payload = {"course": "ECON10770", "date": "2026-12-09", "duties": [],
                   "chapters": {"chapters": [
                       {"title": "Intro", "title_zh": "导论", "status": "final"},
                       {"title_zh": "第二章", "status": "final"}]}}
        out = fn(payload)
        self.assertEqual(out["title"], "导论")
        self.assertEqual(cap[0]["title"], "导论")
        # title_zh 没有 → 落回 title；两个都没有 → ""；没章也是 "" 不是缺字段
        self.assertEqual(fn({"chapters": {"chapters": [{"title": "Supply"}]}})["title"], "Supply")
        self.assertEqual(fn({"chapters": {"chapters": [{"t0": "00:00"}]}})["title"], "")
        self.assertEqual(fn({})["title"], "")
        self.assertEqual(self.calls, [], "raw 档不调模型")

    def test_context_unsafe_course_skips_materials(self):
        # 课名带 .. → 课件不落盘（不许跑出 courses/）；术语课名不安全也只记日志
        ctx = {"course": "../evil",
               "terms": {"personal": ["bad idea"], "shared": []},
               "materials": [{"name": "x.pdf", "text": "evil"}]}
        c = FakeClient(rows=fakes.sample_lines(), ctx=ctx)
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertEqual(len(c.oks), 1, "笔记照出（fail-soft）")
        self.assertFalse((self.home / ".classlive" / "courses").exists(),
                         "不安全课名不建目录")
        # 会话抬头用的是账本课名（跟到底）；不安全课名只记日志不建目录
        self.assertTrue(any("课名不能当" in str(x) for x in self.logs), self.logs)
        self.assertIn("evil", c.oks[0]["md"], "抬头是 session_md 洗过的安全课名")

    def test_context_error_fail_soft(self):
        # 老客户端 / 接口拋异常 → run_note 不炸、照常交回
        c = FakeClient(rows=fakes.sample_lines(),
                       ctx_err=RuntimeError("legacy worker"))
        note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertEqual(len(c.oks), 1)
        self.assertEqual(c.fails, [])
        self.assertTrue(any("拉上下文抛了" in str(x) for x in self.logs), self.logs)

    # ---- 2026-12-09：每节课笔记术语自动存回（docs/PLAN-web-terms-auto-20261209.md）----

    def test_session_terms_helper_all_rows_and_zh(self):
        # 全量术语行 + zh 拑取的纯逻辑：已在表里的词照报（n 由 Worker 涨）、占位释义不算译名、
        # 同词去重、≤60 截断。不再取 <work>/glossary 前后差集（差集在词进 auto 层后永远为空）。
        md = ("- **Shutdown Price** — 停业价格 · 术语库　`00:12`\n"
              "- **Deadweight Loss** — （本课术语）\n"
              "- **边际效用** — 无谓增益　`00:30`\n"
              "- **shutdown price** — 重复词\n")
        self.assertEqual(
            note_job._session_terms(md),
            [{"en": "Shutdown Price", "zh": "停业价格"},
             {"en": "Deadweight Loss"},
             {"en": "边际效用", "zh": "无谓增益"}],
            "全部行照报；重复词只留首次；占位释义不带 zh")
        self.assertEqual(note_job._session_terms("正文里没有术语行\n"), [],
                         "没有术语行 → 空，不调接口")
        rows = note_job._session_terms(
            "\n".join(f"- **t{i}** — 词{i}" for i in range(80)))
        self.assertEqual(len(rows), note_job._SESTTERMS_MAX, "≤60 截断")
        shutil.rmtree(self.home / "jobs", ignore_errors=True)  # 别给 jobs/ 留垃圾（别的测试钉着它空）

    def test_session_terms_uploaded(self):
        # 笔记术语行全部交回：course 用 context 回的、zh 从笔记术语行拑、已在表里的照报。
        ctx = {"course": "ECON10770",
               "terms": {"personal": ["边际效用"], "shared": []}, "materials": []}
        c = FakeClient(rows=fakes.sample_lines(), ctx=ctx)

        def fake_run(session_path, *, home, key, raw, log, glossary_path=None, recap_fn=None):
            md = Path(home) / "note.md"
            md.write_text("- **Shutdown Price** — 停业价格\n"
                          "- **边际效用** — 甲\n", encoding="utf-8")
            html = md.with_suffix(".html")
            html.write_text("<p>x</p>", encoding="utf-8")
            return {"md": md, "html": html, "stats": {}, "msg": ""}

        with mock.patch.object(note_job, "_run_pipeline", fake_run):
            note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertEqual(len(c.oks), 1, self.logs)
        self.assertEqual(len(c.terms_uploads), 1)
        hash_, sid, course, terms = c.terms_uploads[0]
        self.assertEqual((hash_, sid), ("0123456789abcdef", "s_1"))
        self.assertEqual(course, "ECON10770", "课名以 context 回的为准")
        self.assertEqual(terms, [{"en": "Shutdown Price", "zh": "停业价格"},
                                 {"en": "边际效用", "zh": "甲"}],
                        "已在术语表里的（下节 context 预写进 <work>/glossary）照报，n 才涨得动")

    def test_session_terms_none_not_called_and_empty_course(self):
        # 笔记没有术语行 → 不调接口；没有 context 时空课名照原样报（不用 "LECTURE" 兑底）。
        c = FakeClient(rows=fakes.sample_lines(), ctx=None)
        job = self._job(course="")

        def fake_run(session_path, *, home, key, raw, log, glossary_path=None, recap_fn=None):
            md = Path(home) / "note.md"
            md.write_text("正文一行，没有术语表\n", encoding="utf-8")
            html = md.with_suffix(".html")
            html.write_text("<p>x</p>", encoding="utf-8")
            return {"md": md, "html": html, "stats": {}, "msg": ""}

        with mock.patch.object(note_job, "_run_pipeline", fake_run):
            note_job.run_note(c, job, home=self.home, log=self.logs.append)
        self.assertEqual(len(c.oks), 1)
        self.assertEqual(c.terms_uploads, [], "笔记没有术语行 → 不调")
        # 空 course + 有术语行：照原样报空（并不并不由 Worker 决）
        c2 = FakeClient(rows=fakes.sample_lines(), ctx=None)

        def fake_run2(session_path, *, home, key, raw, log, glossary_path=None, recap_fn=None):
            md = Path(home) / "note.md"
            md.write_text("- **New Term** — 新词\n", encoding="utf-8")
            html = md.with_suffix(".html")
            html.write_text("<p>x</p>", encoding="utf-8")
            return {"md": md, "html": html, "stats": {}, "msg": ""}

        with mock.patch.object(note_job, "_run_pipeline", fake_run2):
            note_job.run_note(c2, job, home=self.home, log=self.logs.append)
        self.assertEqual(c2.terms_uploads, [("0123456789abcdef", "s_1", "",
                                             [{"en": "New Term", "zh": "新词"}])])

    def test_session_terms_upload_fail_note_ok(self):
        # 上报失败 → 只记日志，笔记照常交回（同 recap 的立场）。
        ctx = {"course": "ECON10770",
               "terms": {"personal": ["边际效用"], "shared": []}, "materials": []}
        c = FakeClient(rows=fakes.sample_lines(), ctx=ctx,
                       terms_err=RuntimeError("boom"))

        def fake_run(session_path, *, home, key, raw, log, glossary_path=None, recap_fn=None):
            md = Path(home) / "note.md"
            md.write_text("- **Shutdown Price** — 停业价格\n", encoding="utf-8")
            html = md.with_suffix(".html")
            html.write_text("<p>x</p>", encoding="utf-8")
            return {"md": md, "html": html, "stats": {}, "msg": ""}

        with mock.patch.object(note_job, "_run_pipeline", fake_run):
            note_job.run_note(c, self._job(), home=self.home, log=self.logs.append)
        self.assertEqual(len(c.oks), 1, self.logs)
        self.assertEqual(c.fails, [])
        self.assertTrue(any("术语交回失败" in str(x) for x in self.logs), self.logs)


if __name__ == "__main__":
    unittest.main()
