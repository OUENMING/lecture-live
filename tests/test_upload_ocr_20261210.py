#!/usr/bin/env python3
"""desk-ocr 审查 2026-12-10 已核实 8 条的回归判据（#2/#3/#4/#5/#7/#9/#10/#11/#12）。

    ClassLive.app/Contents/MacOS/python tests/test_upload_ocr_20261210.py

## 钉住了什么

每条对应 `desk.json` 审查里的一条，注释里写明「把修复去掉它会怎么红」：

- #10 `pump` 收摊中失败不记退避（`stopped=True` 那半句）；
- #12 `_run` 顺带补旧条目一轮只发**一个**文件，发完先回来看本节；
- #11 `add_files` 非音频（report / 逐字稿）排在音频段**前面**（弱网下报告先上去）；
- #9  限速发送的堵塞止损基准 `t0` 在**第一块开始吐时**才取（建连不算落后）；
- #3/#4 `LiveUploader.summary()` / `sent_local_paths()` 只统计本节 key 前缀的记录；
- #2  `main._end_pump` 两次 pump 各自 try、失败各留一行日志（补旧不被一起吞掉）；
- #7  `_rebuild_lost_explain` 的术语表与 `ObsidianWriter(glossary_path=…)` 同口径。

（#5 在 `tests/test_testmode.py` T25 —— 它要 `finish()` 那条完整路。）

⚠️ 不碰真服务器、不花钱：httpx 用桩；上传落本地目录（`make_local_send`）。
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys
import tempfile
import time
import types
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import _rootstate  # noqa: E402,F401  个人状态文件改落临时目录（要在项目模块之前）

import upload                                                          # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'✅' if ok else '❌'} {name}" + (f"  {detail}" if detail else ""))


def wait_until(cond, timeout_s: float = 8.0, step: float = 0.05) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


def _opus(p: pathlib.Path) -> None:
    p.write_bytes(b"OggS" + b"\0" * 8 + b"OpusHead" + b"\0" * 8)


def _part_pump_stop(tmp: pathlib.Path) -> None:
    """#10：收摊中（stop 置位后）发送失败 → 不记退避、不动 next_at。"""
    print("\n--- #10 ⭐⭐ 收摊中失败不记退避（留给下课那条全速路）---")
    _sent: list[str] = []

    def _send(local, key):
        _sent.append(key)
        return False                                     # 每次都失败（止损 / 弱网）

    def _stop() -> bool:
        return len(_sent) >= 1                            # 发过一次之后才「收摊中」

    clock = [1000.0]
    q = upload.UploadQueue(_send, root=tmp / "q_a", now=lambda: clock[0])
    stem = "2026-12-10_STPA"
    f1, f2 = tmp / "a.001.opus", tmp / "a.002.opus"
    _opus(f1)
    _opus(f2)
    q.add_files([f1, f2], stem)
    r = q.pump(max_items=1, key=upload.session_key(stem), stop=_stop)
    it = q.items()[0]
    # 变异验证：把失败分支里的 `if stop(): stopped = True` 删掉 ->
    #   r["failed"]==1、tries==1、next_at 被推 60 s，下面三条红。
    check("⭐⭐ 收摊中失败不记成败（failed=0、第一个文件确实试过了）",
          r["failed"] == 0 and len(_sent) == 1, f"r={r} sent={_sent}")
    check("⭐⭐ 不进退避（tries=0、next_at 没被推出去）",
          it["tries"] == 0 and float(it["next_at"]) == 0.0, str(it))
    # ⭐ 原语义还在：没有 stop 时，失败照记退避（60 s）。
    r2 = q.pump(max_items=1, key=upload.session_key(stem))
    it2 = q.items()[0]
    check("⭐ 对照：不带 stop 的失败照旧进退避（tries=1、next_at=+60）",
          r2["failed"] == 1 and it2["tries"] == 1
          and it2["next_at"] - clock[0] == 60.0, str(it2))


def _part_old_budget(tmp: pathlib.Path) -> None:
    """#12：顺带补旧条目一轮只发一个文件，发完先回来看本节。"""
    print("\n--- #12 ⭐⭐ 补旧条目一轮一个文件，本节优先回来 ---")
    clock = [2000.0]
    sent: list[str] = []
    inner = upload.make_local_send(str(tmp / "srv_b"))

    def _send(local, key):
        ok = inner(local, key)
        sent.append(key)
        if key.endswith("/o1.json"):
            clock[0] += 61.0        # 旧条目第一个文件发成 → 本节的退避恰好到点
        return ok

    q = upload.UploadQueue(_send, root=tmp / "q_b", now=lambda: clock[0])
    o1, o2 = tmp / "o1.json", tmp / "o2.json"
    o1.write_text("{}", encoding="utf-8")
    o2.write_text("{}", encoding="utf-8")
    q.enqueue([o1, o2], "OLD-B")
    stem = "2026-12-10_CURB"
    cur = tmp / f"{stem}.001.opus"
    _opus(cur)
    live = upload.LiveUploader(q, stem, send=_send, poll_s=0.2)
    q.add_files([cur], stem)                       # 不用 submit（线程别抢跑）
    with q._lock:                                   # 模拟本节刚止损进 60 s 退避
        for it in q._items:
            if it["stem"] == stem:
                it["next_at"] = clock[0] + 60
    live._ensure_thread()
    # 变异验证：把 `_old_stop` 那个上限删掉（fallback 直接 pump()）->
    #   一轮把 o1、o2 都发完，sent[1] 是 o2 而不是本节的 audio.001.opus，这条红。
    check("⭐⭐ 旧条目发完一个文件就回来看本节（第二个发的是本节的段）",
          wait_until(lambda: len(sent) >= 3, timeout_s=8)
          and sent[0].endswith("/o1.json")
          and sent[1].endswith(f"{live._key}/audio.001.opus"),
          f"sent={sent}")
    check("⭐ 旧条目剩下的文件随后接着补（不被丢）",
          wait_until(lambda: any(s.endswith("/o2.json") for s in sent), timeout_s=8),
          f"sent={sent}")
    live.stop(0.5)


def _part_add_files_order(tmp: pathlib.Path) -> None:
    """#11：非音频（report / 逐字稿）排在音频段前面 —— 一段发不出去时报告这一轮仍能传。"""
    print("\n--- #11 ⭐⭐ 非音频前置：音频发不出去时 report / 逐字稿照传 ---")
    srv = tmp / "srv_c"
    inner = upload.make_local_send(str(srv))

    def _send(local, key):
        if pathlib.Path(local).name.endswith(".opus"):
            return False                          # 模拟弱网：音频段一段都发不出去
        return inner(local, key)

    q = upload.UploadQueue(_send, root=tmp / "q_c")
    stem = "2026-12-10_CURC"
    a1 = tmp / f"{stem}.001.opus"
    _opus(a1)
    rep = tmp / f"{stem}.report.json"
    rep.write_text(json.dumps({"session_file": "/tmp/x/y.md", "n": 1}),
                    encoding="utf-8")
    md = tmp / f"{stem}.md"
    md.write_text("# 转录", encoding="utf-8")
    q.add_files([a1], stem)
    n = q.add_files([rep, md], stem)
    it = q.items()[0]
    # 变异验证：把 `add_files` 的前置插入改回 `have + new` -> files=[a1,rep,md]，这条红。
    check("⭐⭐ 非音频排在音频段前面", n == 2 and it["files"] == [str(rep), str(md), str(a1)],
          str(it["files"]))
    q.pump(max_items=1)
    kc = upload.session_key(stem)
    # 变异验证：顺序回退后 pump 碰到 a1 先失败就整条 break -> 这两个一个都传不上，红。
    check("⭐⭐ 音频发不出去时 report / 逐字稿这一轮仍传上去",
          (srv / kc / "report.json").is_file() and (srv / kc / "transcript.md").is_file()
          and not (srv / kc / "audio.001.opus").exists(),
          str(sorted(p.name for p in (srv / kc).glob("*"))))
    it2 = q.items()[0]                       # items() 是只读快照，重取一份
    check("⭐ 对照：音频段照旧留在条目里等下次重试",
          it2.get("sent_files") == ["report.json", "transcript.md"]
          and it2["tries"] == 1, str(it2))


def _part_lazy_t0(tmp: pathlib.Path) -> None:
    """#9：堵塞止损的基准在第一块开始吐时才取（建连耗时不计入落后）。"""
    print("\n--- #9 ⭐⭐ 建连耗时不算「落后」（基准惰性取）---")

    class _Resp200:
        status_code = 200

    class _SlowConnClient:
        """模拟弱网建连：`__enter__` 先睡 1.2 s（> 止损阈值 0.5 s）再迭代 content。"""

        def __init__(self, timeout=None):
            pass

        def __enter__(self):
            time.sleep(1.2)                      # DNS / TCP / TLS 都算进这里
            return self

        def __exit__(self, *a):
            return False

        def put(self, url, content=None, headers=None):
            for _ in content:                    # 像 httpx 一样消费生成器
                pass
            return _Resp200()

    f9 = tmp / "f9.bin"
    f9.write_bytes(os.urandom(50 * 1024))
    saved = sys.modules.get("httpx")
    sys.modules["httpx"] = types.SimpleNamespace(Client=_SlowConnClient)
    try:
        snd = upload.make_http_send("http://x/", "t", rate_bps=8_000_000,
                                    stall_lag_s=0.5)
        got = snd(f9, "k/x")
    finally:
        if saved is None:
            sys.modules.pop("httpx", None)
        else:
            sys.modules["httpx"] = saved
    # 变异验证：把基准改回 `t0 = time.monotonic()`（生成器外先取）->
    #   建连 1.2 s 被算进落后 > 0.5 s → aborted=True、ok=False，这条红。
    check("⭐⭐ 建连慢也不误判堵塞（发成、未止损）",
          bool(got) is True and bool(getattr(got, "aborted", False)) is False,
          f"got={got!r} aborted={getattr(got, 'aborted', None)!r}")


def _part_summary_key(tmp: pathlib.Path) -> None:
    """#3/#4：summary / sent_local_paths 只统计本节 key 前缀的记录。"""
    print("\n--- #3/#4 ⭐⭐ 记账只算本节（补旧条目的发送不混进 upload_live）---")
    q = upload.UploadQueue(lambda l, k: True, root=tmp / "q_e")
    stem = "2026-12-10_CURE"
    live = upload.LiveUploader(q, stem, send=lambda l, k: True, poll_s=0.2)
    ko = upload.session_key("OTHER-E")
    with live._mu:
        live.records = [
            {"ok": True, "aborted": False, "bytes": 100, "s": 1.0,
             "local": "/x/a.opus", "key": f"{live._key}/audio.001.opus"},
            {"ok": True, "aborted": False, "bytes": 900, "s": 1.0,
             "local": "/x/old.json", "key": f"{ko}/old.json"},
            {"ok": False, "aborted": False, "bytes": 1, "s": 0.1,
             "local": "/x/b.opus", "key": "weird-no-slash"},
        ]
    s = live.summary()
    # 变异验证：把 `summary()` 的 key 前缀过滤删掉 -> seg_sent=2、bytes_ok=1000，红。
    check("⭐⭐ `summary()` 只算本节（seg_sent=1、bytes_ok=100、sends=1）",
          s["seg_sent"] == 1 and s["bytes_ok"] == 100 and len(s["sends"]) == 1,
          str(s))
    # 变异验证：`sent_local_paths()` 同删 -> 两个路径都在，红。
    check("⭐⭐ `sent_local_paths()` 只认本节（收尾去重的口径）",
          live.sent_local_paths() == {"/x/a.opus"},
          str(live.sent_local_paths()))


def _part_end_pump_split(tmp: pathlib.Path) -> None:
    """#2：两次 pump 各自 try —— 本节那次炸了，「补旧」照跑、且留一行日志。"""
    print("\n--- #2 ⭐⭐ _end_pump 两次各自 try：第一次炸了第二次照跑 ---")
    import main

    class _BoomQ(upload.UploadQueue):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.key_calls = 0

        def pump(self, max_items=1, *, key=None, send=None, stop=None):
            if key is not None:
                self.key_calls += 1
                raise RuntimeError("boom-key")            # 模拟带 key 那次炸了
            return super().pump(max_items=max_items, send=send, stop=stop)

    q = _BoomQ(upload.make_local_send(str(tmp / "srv_f")), root=tmp / "q_f")
    old = tmp / "old-f.json"
    old.write_text("{}", encoding="utf-8")
    q.enqueue([old], "old-f")
    stem_d = tmp / "cur-f"
    a1 = tmp / "cur-f.001.opus"
    _opus(a1)
    rep = tmp / "cur-f.report.json"
    rep.write_text("{}", encoding="utf-8")

    class _T:
        pass

    t = _T()
    t.stem = stem_d
    t.session_path = None
    t.upload_files = lambda: [rep, a1]
    saved = main._upload_q_shared
    main._upload_q_shared = q
    try:
        with mock.patch.dict(os.environ, {"CLASSLIVE_UPLOAD": "1"}):
            r = main.start_upload(t)
            th = r.get("thread")
            if th is not None:
                th.join(timeout=10)
    finally:
        main._upload_q_shared = saved
    ko = upload.session_key("old-f")
    # 变异验证：两次 pump 共用一个 try（原来那样）-> 第二次永远不跑，这两条红。
    check("⭐⭐ 带 key 那次确实抛过（第一次没推成不是没调）",
          q.key_calls >= 1, f"key_calls={q.key_calls}")
    check("⭐⭐ 第一次炸了不影响「补旧」：旧条目照传上去",
          (tmp / "srv_f" / ko / "old-f.json").is_file(),
          str(sorted(p.name for p in (tmp / "srv_f" / ko).glob("*"))))
    check("⭐ 本节的条目还在队列里（那次炸了不算失败、留给下次）",
          any(it["stem"] == "cur-f" for it in q.items())
          and all(it.get("tries", 0) == 0 for it in q.items()),
          str([{i["stem"]: i.get("tries")} for i in q.items()]))


def _part_lost_explain_glossary(tmp: pathlib.Path) -> None:
    """#7：❓ 讲解的术语表与 ObsidianWriter(glossary_path=…) 同一个解析结果。"""
    print("\n--- #7 ⭐⭐ _rebuild_lost_explain 的术语表同口径 ---")
    import main
    import obsidian_writer as _ow

    d = tmp / "g7"
    d.mkdir()
    sess = d / "2026-12-10_160000_C7.md"
    sess.write_text("# 实时会话日志", encoding="utf-8")
    note_f = d / "note7.md"
    note_f.write_text("n", encoding="utf-8")
    gl1 = d / "g1.txt"
    gl1.write_text("term\n", encoding="utf-8")

    class _FakeW:
        init_kwargs = None

        def __init__(self, **kw):
            type(self).init_kwargs = kw
            self.vault_path = str(note_f)

        @staticmethod
        def _parse(text):
            return [{"en": "a", "zh": "b"}]

        def note_stats(self):
            return {"review_total": 1, "review_ok": 1}

        def close(self):
            return "ok"

    calls: list = []

    def _ctl(gl, course):
        calls.append(("terms", str(gl), str(course)))
        return []

    def _ct(gl, course):
        return "TITLE"

    with mock.patch.object(_ow, "ObsidianWriter", _FakeW), \
            mock.patch("cloud_translator.load_api_key", return_value="k"), \
            mock.patch("translator.course_term_list", _ctl), \
            mock.patch("translator.course_title", _ct), \
            mock.patch("polish.explain_lost", lambda *a, **k: ["💡"]):
        out = main.rebuild_note_for(str(sess), vault=str(d / "v7"),
                                   glossary_path=str(gl1))
        check("⭐⭐ 补笔记走通了（fake writer，不碰真库 / 真 key）", out["ok"] is True,
              str(out))
        kw = _FakeW.init_kwargs
        # 变异验证（一）：`_rebuild_lost_explain` 的 glossary 参数删掉 -> TypeError，红。
        # 变异验证（二）：`rebuild_note_for` 不传 glossary -> 讲解绕回仓库根 glossary.txt，
        #   calls 里不是 gl1，这两条红。
        check("⭐⭐ ObsidianWriter 与 ❓ 讲解用**同一份**术语表口径",
              kw.get("glossary_path") == str(gl1)
              and kw.get("lost_explain_fn") is not None, str(kw.get("glossary_path")))
        res = kw["lost_explain_fn"]([{"en": "x", "zh": "y"}])
        check("⭐⭐ ❓ 讲解真用到了 runner 传的术语表（不是仓库根）",
              res == ["💡"] and calls == [("terms", str(gl1), "C7")],
              f"res={res!r} calls={calls}")
        # ⭐ 没传 glossary 时保持原行为（仓库根 glossary.txt）。
        _repo_gl = str(pathlib.Path(main.__file__).with_name("glossary.txt"))
        calls.clear()
        fn2 = main._rebuild_lost_explain("C8")
        fn2([])
        check("⭐ 没传 glossary -> 原行为（仓库根 glossary.txt）",
              calls == [("terms", _repo_gl, "C8")], f"calls={calls}")


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="cl_ocr8_"))
    try:
        _part_pump_stop(tmp)
        _part_old_budget(tmp)
        _part_add_files_order(tmp)
        _part_lazy_t0(tmp)
        _part_summary_key(tmp)
        _part_end_pump_split(tmp)
        _part_lost_explain_glossary(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    bad = [n for n, ok, _ in RESULTS if not ok]
    print("\n" + "=" * 60)
    print(f"{len(RESULTS) - len(bad)}/{len(RESULTS)} 通过")
    for n in bad:
        print(f"  ❌ {n}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
