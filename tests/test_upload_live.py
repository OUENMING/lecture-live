#!/usr/bin/env python3
"""⭐ 2026-12-10 上课中限速上传的判据（`upload.LiveUploader` / `make_http_send(rate_bps)`）。

    ClassLive.app/Contents/MacOS/python tests/test_upload_live.py

## 这个文件钉住了什么

1. ⭐⭐ **限速发送**：小块生成器 + **显式 `Content-Length`**（实测 httpx 0.28：生成器
   + 显式 Content-Length **不加** `Transfer-Encoding: chunked`）—— Worker 的体积
   闸门只认 Content-Length，chunked 会被当 0 拒掉。200 KB @ 50 KB/s 用时约 4 s。
2. ⭐⭐ **堵塞止损**：服务器故意慢读 → 返回 False、**不许抛**、有上限地止损退出，
   `aborted=True` 可与普通失败分开记账（`blocks.upload_live.seg_aborted`）。
3. ⭐⭐ **上课上传**：转好 2 段 → 进**同一条**条目并被发出；收尾再加 report / 转录 →
   同一 key 下全齐、**已传的段不重发**（`sent_local_paths` 去重）。
4. ⭐ `CLASSLIVE_UPLOAD_LIVE=0` → 接不上（0 次发送，回到老行为）。
5. ⭐⭐ **顺带补旧条目 + 尊重 `next_at`**：本节传完才补旧的；退避没到点不试。
6. ⭐ `pump(key=...)` 只挑指定的 key（缺省时与原语义一模一样）。
7. ⭐ `_TranscodeWorker(on_done=...)` → 转好一段就排一段（接线本身）。
8. ⭐ `stop()` **有界**：收尾绝不因它卡住；`blocks.upload_live` 记账形状。

⚠️ 本机 HTTP 服务器 + 本地目录 + `tempfile`，不碰真服务器、不联网、不碰 `~/.classlive/`。
⚠️ 每条先问「把实现改坏它会不会红」—— 见每条注释。
"""
from __future__ import annotations

import http.server
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time
import wave

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import _rootstate  # noqa: E402,F401  个人状态文件改落临时目录（要在项目模块之前）

import upload                                                         # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'✅' if ok else '❌'} {name}" + (f"  {detail}" if detail else ""))


def wait_until(cond, timeout_s: float = 8.0, step: float = 0.05) -> bool:
    """有界等一个条件（后台线程的活干没干完）。"""
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


class _Srv:
    """本机 HTTP 服务器：收 PUT，记 `{path, clen, te, body}`；可配状态码 / **慢读**。

    ⚠️ 照 `tests/test_upload.py` 的形状 —— 不碰真服务器、不需要凭据、不联网。
    ⚠️ `slow`：每次只读 1 KB、间隔 `slow` 秒 —— 钉「堵塞止损」那条（对面对不上
       速率，客户端累计落后 → 止损放弃）。读满 `budget_s` 就不管了（对端早已放弃）。
    """

    def __init__(self, status: int = 200, slow: float = 0.0, budget_s: float = 12.0):
        self.reqs: list[dict] = []
        reqs_, status_, slow_, budget_ = self.reqs, status, slow, budget_s

        class H(http.server.BaseHTTPRequestHandler):
            def do_PUT(self):                                     # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                rec = {"path": self.path,
                       "clen": self.headers.get("Content-Length"),
                       "te": self.headers.get("Transfer-Encoding")}
                if slow_ > 0:
                    got, t0 = 0, time.monotonic()
                    while got < n and time.monotonic() - t0 < budget_:
                        time.sleep(slow_)
                        blk = self.rfile.read(min(1024, n - got))
                        if not blk:
                            break
                        got += len(blk)
                    rec["body"] = b"<slow-read>"
                else:
                    rec["body"] = self.rfile.read(n) if n else b""
                reqs_.append(rec)
                self.send_response(status_)
                self.end_headers()

            def log_message(self, *a):                            # noqa: D401
                pass

        self.s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.s.server_address[1]}"
        threading.Thread(target=self.s.serve_forever, daemon=True).start()

    def close(self):
        self.s.shutdown()
        self.s.server_close()


def _mk_wav(p: pathlib.Path, secs: float = 0.2) -> None:
    """造一个真能读的 16k 单声道 wav（`_TranscodeWorker` 的假转码吃它）。"""
    import numpy as np
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((np.zeros(int(16000 * secs), dtype="<i2")).tobytes())


def _opus(p: pathlib.Path) -> None:
    p.write_bytes(b"OggS" + b"\0" * 8 + b"OpusHead" + b"\0" * 8)
# ---- 判据从这往下（main() 太长，拆成三段定义再串起来）----


def _part_send(tmp: pathlib.Path) -> None:
    """T-U1–U3：限速发送本身 + 堵塞止损 + pump(key=)。"""
    print("\n--- T-U1 ⭐⭐ 限速：小块生成器 + 显式 Content-Length，节奏对得上 ---")
    srv = _Srv(200)
    try:
        f = tmp / "audio.001.opus"
        data = os.urandom(200 * 1024)                    # 200 KB
        f.write_bytes(data)
        snd = upload.make_http_send(srv.url, "tok-live", rate_bps=400_000)  # 50 KB/s
        t0 = time.monotonic()
        got = snd(f, "k/audio.001.opus")
        dt = time.monotonic() - t0
        check("⭐⭐ 限速发送成功（布尔返回，不许抛）", bool(got) is True, f"got={got!r}")
        # 200 KB @ 50 KB/s ≈ 4 s；给宽松上下界（变异验证：把块间 sleep 删掉 -> 这里红）。
        check("⭐⭐ 用时约 4 s（2.5–8 s；不限速会是零点几秒）",
              2.5 <= dt <= 8.0, f"{dt:.2f} s")
        r = srv.reqs[0]
        # ⚠️ Worker 体积闸门只认 Content-Length；chunked 会被当 0 拒 -> 这两条是命。
        check("⭐⭐ 服务器收到 `Content-Length`（= 文件大小）",
              r["clen"] == str(len(data)), str(r["clen"]))
        check("⭐⭐ **没有** `Transfer-Encoding: chunked`", r["te"] is None, str(r["te"]))
        check("⭐⭐ body 逐字节一致", r["body"] == data,
              f"{len(r['body'])} vs {len(data)}")
        # ⭐ 不限速时与原来完全一样：快、还是裸 bool（`is True`，老判据 T15 钉的形状）。
        t1 = time.monotonic()
        ok_plain = upload.make_http_send(srv.url, "tok")(f, "k/x")
        dt1 = time.monotonic() - t1
        check("⭐ 不限速：行为与原来一样（裸 bool、一口吞）",
              ok_plain is True and dt1 < 2.0, f"{dt1:.2f} s ok={ok_plain!r}")
    finally:
        srv.close()

    print("\n--- T-U2 ⭐⭐ 堵塞止损：对面慢读 → False、不抛、有上限 ---")
    slow = _Srv(200, slow=0.1)                          # 1 KB / 0.1 s = 10 KB/s
    try:
        f = tmp / "audio.stall.opus"
        # ⚠️ macOS 内核 socket 缓冲能吞 ~1–2 MB：低速灌不满、写不卡住就没有「落后」可量。
        #    用高速率（8 Mbps）把缓冲在 1–2 s 内灌满 → 写真卡住 → lag 1 s 止损。
        f.write_bytes(os.urandom(4 * 1024 * 1024))     # 4 MB
        snd = upload.make_http_send(slow.url, "t", rate_bps=8_000_000,
                                    stall_lag_s=1.0)    # 1 MB/s 计划、对面 10 KB/s
        t0 = time.monotonic()
        try:
            got = snd(f, "k/stall")
            threw = None
        except Exception as e:                                  # noqa: BLE001
            got, threw = False, e
        dt = time.monotonic() - t0
        check("⭐⭐ 慢读 → False（**不许抛**；留给下课再传）",
              bool(got) is False and threw is None, f"got={got!r} threw={threw}")
        # 有上限：灌满缓冲 1–2 s + lag 1 s 止损；远小于「整份硬传」的 400 s。
        check("⭐⭐ 有上限地退出（1–8 s）", 1.0 <= dt <= 8.0, f"{dt:.2f} s")
        check("⭐⭐ 这次是**止损**不是普通失败（`aborted=True`）",
              bool(getattr(got, "aborted", False)) is True, repr(got))
    finally:
        slow.close()

    print("\n--- T-U3 ⭐ `pump(key=...)`：只挑指定的 key；缺省 = 原语义 ---")
    root = tmp / "q_key"
    q = upload.UploadQueue(upload.make_local_send(str(tmp / "srv_key")), root=root)
    fa, fb = tmp / "a.json", tmp / "b.json"
    fa.write_text("{}", encoding="utf-8")
    fb.write_text("{}", encoding="utf-8")
    q.enqueue([fa], "sess-A")
    q.enqueue([fb], "sess-B")
    ka, kb = upload.session_key("sess-A"), upload.session_key("sess-B")
    r = q.pump(max_items=1, key=ka)
    # 变异验证：把 pump 里的 key 过滤删掉 -> 这条红（B 被别人先发）。
    check("⭐ 只发指定 key 的那条", r["sent"] == 1 and q.pending == 1, str(r))
    check("⭐ 别的条目没被碰（还在队列里）",
          (tmp / "srv_key" / kb / "b.json").exists() is False
          and (tmp / "srv_key" / ka / "a.json").exists(), str(q.items()))
    r2 = q.pump(max_items=1)                            # 缺省：老语义照旧
    check("⭐ 缺省 key=None → 原语义（下一条照发）",
          r2["sent"] == 1 and q.pending == 0, str(r2))


def _part_live(tmp: pathlib.Path) -> None:
    """T-U4：上课传两段 + 收尾合并，不重发。"""
    print("\n--- T-U4 ⭐⭐ 上课传 2 段 → 收尾合并，同 key 全齐、不重发 ---")
    sd = tmp / "sess_u4"
    sd.mkdir()
    stem = "2026-12-10_160000_LIVE"
    sent: list = []
    inner = upload.make_local_send(str(tmp / "srv_u4"))

    def send(local, key):
        ok = inner(local, key)
        sent.append(key)
        return ok

    _now = [1000.0]
    q = upload.UploadQueue(send, root=tmp / "q_u4", now=lambda: _now[0])
    live = upload.LiveUploader(q, stem, send=send, poll_s=0.2)
    segs = []
    for i in (1, 2):
        p = sd / f"{stem}.{i:03d}.opus"
        _opus(p)
        segs.append(p)
    live.submit(segs[0])
    live.submit(segs[1])
    # 两段进**同一条**条目并被发出（变异验证：submit 改用 enqueue -> 第二段丢、这条红）。
    check("⭐⭐ 两段都发出去（同一条条目）",
          wait_until(lambda: len(sent) == 2, timeout_s=6), f"sent={sent}")
    k = upload.session_key(stem)
    check("⭐⭐ 远端落在**同一个 key** 下（audio.001/002 都在）",
          (tmp / "srv_u4" / k / "audio.001.opus").is_file()
          and (tmp / "srv_u4" / k / "audio.002.opus").is_file(),
          str([p.name for p in (tmp / "srv_u4" / k).iterdir()]))
    check("⭐⭐ 两段传完 → 条目出队（pending 归 0）",
          wait_until(lambda: q.pending == 0, timeout_s=4), f"pending={q.pending}")
    check("⭐ 记账：seg_sent=2、字节对、每段都有用时",
          live.summary()["seg_sent"] == 2
          and live.summary()["bytes_ok"] == sum(p.stat().st_size for p in segs)
          and len(live.summary()["sends"]) == 2, str(live.summary()))
    # ⭐ 收尾（= `main.start_upload` 那一步）：report / 转录并进同一条目再全速 pump。
    rep = sd / f"{stem}.report.json"
    rep.write_text(json.dumps({"session_file": "/tmp/x/y.md", "n": 1}), encoding="utf-8")
    md = sd / f"{stem}.md"
    md.write_text("# 转录", encoding="utf-8")
    # `TestSession.upload_files` 的口径：已传成的段不列（`sent_local_paths`）。
    files_all = [rep, segs[0], segs[1], md]
    skip = live.sent_local_paths()
    files = [p for p in files_all if str(p) not in skip]
    # 变异验证：把 `_live_sent_paths` 那段删掉 -> files 里含两段、重发、后面两条红。
    check("⭐⭐ 收尾清单把**已传成的段剔掉**（不重发 2.7 MB/段）",
          files == [rep, md], f"skip={len(skip)} files={[p.name for p in files]}")
    n = q.add_files(files, stem)
    check("⭐⭐ 条目已不在 → `add_files` 新开一条（同一 key）",
          n == 2 and q.pending == 1, f"n={n} pending={q.pending}")
    r = q.pump(max_items=1)
    check("⭐⭐ 收尾全速 pump：report / 转录也到了，同一 key 下全齐",
          r["sent"] == 1 and q.pending == 0
          and (tmp / "srv_u4" / k / "report.json").is_file()
          and (tmp / "srv_u4" / k / "transcript.md").is_file()
          and (tmp / "srv_u4" / k / "audio.001.opus").is_file()
          and (tmp / "srv_u4" / k / "audio.002.opus").is_file(),
          str(sorted(p.name for p in (tmp / "srv_u4" / k).iterdir())))
    # 发出去的 report 已脱敏（`_prepare` 那条既有纪律在这里也生效）。
    sent_rep = json.loads((tmp / "srv_u4" / k / "report.json").read_text(encoding="utf-8"))
    check("⭐ 收尾发的 report 照样脱敏", sent_rep["session_file"] == "<path>/y.md",
          sent_rep["session_file"])
    _keys = [s.rsplit("/", 1)[-1] for s in sent]
    check("⭐⭐ **没有任何文件被发两遍**（两段各 1 次 + report + 转录）",
          sorted(_keys) == ["audio.001.opus", "audio.002.opus",
                            "report.json", "transcript.md"], str(_keys))
    live.stop(0.5)


def _part_gates(tmp: pathlib.Path) -> None:
    """T-U5–U6：开关、接线（转好一段就排一段）、顺带补旧条目 + 尊重 next_at。"""
    print("\n--- T-U5 ⭐ `CLASSLIVE_UPLOAD_LIVE=0` → 0 次发送（回到老行为）---")
    import testmode as tm
    _sv_live = os.environ.get("CLASSLIVE_UPLOAD_LIVE")
    _sv_up = os.environ.get("CLASSLIVE_UPLOAD")
    os.environ.pop("CLASSLIVE_UPLOAD_LIVE", None)
    _d0 = upload.live_upload_enabled()
    os.environ["CLASSLIVE_UPLOAD_LIVE"] = "0"
    _d1 = upload.live_upload_enabled()
    os.environ["CLASSLIVE_UPLOAD_LIVE"] = "1"
    _d2 = upload.live_upload_enabled()
    # 变异验证：把默认值改成 "0" -> _d0 那半红。
    check("⭐ `live_upload_enabled()`：不设=开、0=关、1=开（唯一定义点）",
          _d0 is True and _d1 is False and _d2 is True, f"{_d0} {_d1} {_d2}")

    sd5 = tmp / "sess_u5"
    sd5.mkdir()
    sent5: list = []
    q5 = upload.UploadQueue(lambda l, k: (sent5.append(k), True)[1],
                            root=tmp / "q_u5")
    try:
        os.environ["CLASSLIVE_UPLOAD"] = "1"

        def _rec5(local, key):
            sent5.append(key)
            return True

        t5 = tm.TestSession(sd5 / "x.md", record_audio=True)
        os.environ["CLASSLIVE_UPLOAD_LIVE"] = "0"
        # 变异验证：把 attach 里那道 LIVE 开关删掉 -> 返回非 None、下面红。
        check("⭐⭐ `LIVE=0` → 接不上（None，上课中 0 次发送）",
              t5.attach_live_upload(q5) is None)
        os.environ["CLASSLIVE_UPLOAD_LIVE"] = "1"
        os.environ["CLASSLIVE_UPLOAD"] = "0"
        check("⭐⭐ `UPLOAD=0`（总闸）→ 也接不上",
              t5.attach_live_upload(q5) is None)
        os.environ["CLASSLIVE_UPLOAD"] = "1"
        # ⚠️ 必须注入 send：不注的话生产路径会真造 `make_live_prod_send()` ——
        #    那是眠上传（第一版就真的把两条假 opus 传到了生产 Worker，见 RESULT）。
        lu = t5.attach_live_upload(q5, send=_rec5)
        check("⭐ 两道开关都开 → 接上了", lu is not None, repr(lu))

        # ⭐ 接线本身：转码工人转好一段 → `_opus_ready` → `submit` → 后台发出去。
        def _fake_tc(wav, opus=None, *, delete=True):
            o = pathlib.Path(wav).with_suffix(".opus")
            _opus(o)
            if delete:
                pathlib.Path(wav).unlink(missing_ok=True)
            return o, ""

        wk = tm._TranscodeWorker(transcode=_fake_tc, on_done=t5._opus_ready)
        for i in (1, 2):
            w5 = sd5 / f"x.{i:03d}.wav"
            _mk_wav(w5)
            wk.submit(w5)
        wk.drain(30.0)
        # 变异验证：把 `_run` 里那声 `on_done(opus)` 删掉 -> 一段都不发、这条红。
        check("⭐⭐ 转好 2 段 → 2 段都被发出去（转好一段就排一段）",
              wait_until(lambda: len(sent5) == 2, timeout_s=8)
              and q5.pending == 0, f"sent={sent5} pending={q5.pending}")
        _k5 = sorted(s.rsplit("/", 1)[-1] for s in sent5)
        check("⭐ 接线传的是**音频段**（audio.NNN.opus）",
              _k5 == ["audio.001.opus", "audio.002.opus"], str(_k5))
        check("⭐⭐ 上课传成的段记进了 `sent_local_paths`（收尾去重的根据）",
              len(t5._live_sent_paths()) == 2, str(t5._live_sent_paths()))
        check("⭐⭐ `upload_live` 名字登记进了 BLOCKS（没登记 note_block 会报 bad_block）",
              "upload_live" in tm.BLOCKS)
        if t5._live is not None:
            t5._live.stop(0.5)
    finally:
        for k, v in (("CLASSLIVE_UPLOAD_LIVE", _sv_live), ("CLASSLIVE_UPLOAD", _sv_up)):
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    print("\n--- T-U6 ⭐⭐ 顺带补旧条目 + 尊重 `next_at` ---")
    _now = [2000.0]
    sent6: list = []
    _ok6 = [True]

    def send6(local, key):
        sent6.append(key)
        return _ok6[0]

    q6 = upload.UploadQueue(send6, root=tmp / "q_u6", now=lambda: _now[0])
    fold = tmp / "old.json"
    fold.write_text("{}", encoding="utf-8")
    q6.enqueue([fold], "2026-12-08_OLD")
    _ok6[0] = False
    q6.pump()                                    # 旧条目失败一次 → 退避 60 s
    sent6.clear()                                # ⚠️ 这次"发送"也进了 sent6（返回 False）
    it6 = q6.items()[0]
    check("⭐ 旧条目进了退避（`next_at` 在 60 s 后）",
          it6["tries"] == 1 and it6["next_at"] - _now[0] == 60.0, str(it6.get("next_at")))
    _ok6[0] = True
    live6 = upload.LiveUploader(q6, "2026-12-10_CUR", send=send6, poll_s=0.2)
    cur = tmp / "2026-12-10_CUR.001.opus"        # 名字带 NNN → 远端名 audio.001.opus
    _opus(cur)
    live6.submit(cur)
    # 变异验证：把 `_run` 里 `pump(key=...)` 那步删掉 -> 旧条目可能先发、下面这条红。
    check("⭐⭐ 先发**本节**的段",
          wait_until(lambda: len(sent6) == 1, timeout_s=6)
          and sent6[0].endswith("/audio.001.opus"), f"sent={sent6}")
    time.sleep(1.0)                              # 让线程空转几轮（都没到点）
    # 变异验证：把 `pump` 里 `next_at` 判断删掉 -> 退避形同虚设、这条红。
    check("⭐⭐ 旧条目**没到 `next_at` 就不试**（尊重退避）",
          len(sent6) == 1 and "OLD" not in "".join(sent6), f"sent={sent6}")
    _now[0] += 61.0                              # 到点了
    check("⭐⭐ 到点后顺带把旧条目补传上",
          wait_until(lambda: len(sent6) == 2, timeout_s=6)
          and any(s.endswith("/old.json") for s in sent6), f"sent={sent6}")
    live6.stop(0.5)


def _part_acc(tmp: pathlib.Path) -> None:
    """T-U7–U8：stop 有界 + 真·限速发送的记账（含止损那次）。"""
    print("\n--- T-U7 ⭐⭐ `stop()` 有界：收尾绝不因它卡住 ---")
    started = threading.Event()

    def slow_send(local, key):
        started.set()
        time.sleep(3.0)                          # 正在发一个大段（收尾等不了它）
        return True

    q7 = upload.UploadQueue(lambda l, k: True, root=tmp / "q_u7")
    live7 = upload.LiveUploader(q7, "stoptest", send=slow_send, poll_s=0.2)
    f7 = tmp / "s.opus"
    _opus(f7)
    live7.submit(f7)
    check("⭐ 发送开始了", started.wait(3.0))
    t0 = time.monotonic()
    stopped = live7.stop(0.3)
    dt = time.monotonic() - t0
    # 变异验证：把 `stop` 改成裸 join() -> dt 直接 3 s（收尾被卡）、这条红。
    check("⭐⭐ `stop` 有界返回（<1.5 s，不卡收尾）", dt < 1.5, f"{dt:.2f} s")
    check("⭐ 还在发 → 如实说没停（不装死）", stopped is False, repr(stopped))
    check("⭐ 发完那段线程自己退（stop 置位了）",
          wait_until(lambda: len(live7.records) == 1
                     and not live7._th.is_alive(), timeout_s=6),
          f"records={live7.records}")

    # ⭐⭐ stop 之后「当前文件发完就退」，不再占着本条目的下一个文件。
    sent7b: list = []
    mid = threading.Event()

    def send7b(local, key):
        sent7b.append(key)
        mid.set()
        time.sleep(0.4)
        return True

    q7b = upload.UploadQueue(lambda l, k: True, root=tmp / "q_u7b")
    live7b = upload.LiveUploader(q7b, "stopnext", send=send7b, poll_s=0.2)
    f1, f2 = tmp / "n1.opus", tmp / "n2.opus"
    _opus(f1)
    _opus(f2)
    live7b.submit(f1)
    live7b.submit(f2)
    check("⭐ 第二场：第一个文件开始发了", mid.wait(3.0))
    live7b.stop(0.2)                        # 主线程叫停（此时还在发第一个）
    # 变异验证：把 pump 里的 stop 检查删掉 -> 第二个也被慢速线程占着、这条红。
    check("⭐⭐ 当前文件发完就退：第二个**没**被继续占着",
          wait_until(lambda: not live7b._th.is_alive(), timeout_s=4)
          and len(sent7b) == 1, f"sent={sent7b}")
    it7 = q7b.items()[0]
    # 变异验证：stop 走了「记失败」那条 -> next_at 被推 60 s、这条红。
    check("⭐⭐ 条目不记成败、不进退避（下课那条路立刻接着传）",
          it7["tries"] == 0 and float(it7.get("next_at") or 0) == 0.0
          and len(it7.get("sent_files") or []) == 1, str(it7))

    print("\n--- T-U8 ⭐⭐ `blocks.upload_live` 记账：真限速 send + 止损也入账 ---")
    srv = _Srv(200)
    try:
        q8 = upload.UploadQueue(lambda l, k: True, root=tmp / "q_u8")
        live8 = upload.LiveUploader(
            q8, "2026-12-10_ACC", poll_s=0.2,
            send=upload.make_http_send(srv.url, "t", rate_bps=400_000))
        f8 = tmp / "acc.opus"
        f8.write_bytes(os.urandom(200 * 1024))
        live8.submit(f8)
        check("⭐⭐ 真·限速发送成功 + 记了账",
              wait_until(lambda: len(live8.records) == 1, timeout_s=10)
              and live8.records[0]["ok"] is True, str(live8.records))
        s8 = live8.summary()
        check("⭐⭐ 记账形状：seg_sent / bytes / 每次用时 / 平均速率",
              s8["seg_sent"] == 1 and s8["seg_failed"] == 0 and s8["seg_aborted"] == 0
              and s8["bytes_ok"] == 200 * 1024
              and len(s8["sends"]) == 1 and 2.5 <= s8["sends"][0]["s"] <= 8.0
              and 250_000 <= s8["avg_bps"] <= 600_000, str(s8))
        check("⭐⭐ 账里**不带文件名 / key**（只计数 / 字节 / 用时）",
              not any(k in s8 for k in ("local", "key")), str(sorted(s8)))
        check("⭐ `sent_local_paths` 认得它（收尾去重用）",
              str(f8) in live8.sent_local_paths(), str(live8.sent_local_paths()))
    finally:
        srv.close()

    slow = _Srv(200, slow=0.1)
    try:
        q9 = upload.UploadQueue(lambda l, k: True, root=tmp / "q_u9")
        live9 = upload.LiveUploader(
            q9, "2026-12-10_ABORT", poll_s=0.2,
            send=upload.make_http_send(slow.url, "t", rate_bps=8_000_000,
                                       stall_lag_s=1.0))
        f9 = tmp / "ab.opus"
        f9.write_bytes(os.urandom(4 * 1024 * 1024))   # 高速率灌满内核缓冲，写才会卡
        live9.submit(f9)
        check("⭐⭐ 慢读 → 止损入账（seg_aborted=1、不算 sent）",
              wait_until(lambda: len(live9.records) == 1, timeout_s=10)
              and live9.summary()["seg_aborted"] == 1
              and live9.summary()["seg_sent"] == 0,
              str(live9.summary()))
        check("⭐ 止损那份不进 `sent_local_paths`（收尾还会再传它）",
              not live9.sent_local_paths(), str(live9.sent_local_paths()))
        it9 = q9.items()[0]
        check("⭐ 止损后条目进退避（留给下课那条全速路）",
              it9["tries"] == 1 and float(it9.get("next_at") or 0) > time.time(),
              str(it9.get("next_at")))
    finally:
        slow.close()


def _part_endorder(tmp: pathlib.Path) -> None:
    """T-U9：下课那条全速路先传本节、并清掉上课止损推的退避（`make_due` + `main.start_upload`）。"""
    print("\n--- T-U9 ⭐⭐ 下课先传本节（不先补旧条目），止损的退避先清掉 ---")
    import main
    clock = [1_000_000.0]
    srv = tmp / "srv_end"
    _ls = upload.make_local_send(str(srv))
    order: list[str] = []

    def _rec(local, key):
        order.append(key.split("/")[0])
        return _ls(local, key)
    q = upload.UploadQueue(_rec, root=tmp / "q_end", now=lambda: clock[0])
    old = tmp / "old.report.json"
    old.write_text("{}", encoding="utf-8")
    q.enqueue([old], "old-sess")                        # 队首：旧条目（12-10 实测的形状）
    stem = tmp / "cur-sess"
    a1 = tmp / "cur-sess.001.opus"
    _opus(a1)
    q.add_files([a1], stem.name)
    with q._lock:                                       # 模拟上课止损：本节进退避 60 s
        for it in q._items:
            if it["stem"] == stem.name:
                it["next_at"] = clock[0] + 60
    rep = tmp / "cur-sess.report.json"
    rep.write_text("{}", encoding="utf-8")

    class _T:
        pass
    t = _T()
    t.stem = stem
    t.session_path = None
    t.upload_files = lambda: [rep, a1]
    saved = main._upload_q_shared
    main._upload_q_shared = q
    from unittest import mock
    try:
        # ⚠️ 总闸 `CLASSLIVE_UPLOAD=0` 时 start_upload 本来就该一个不传（产品行为对）；
        #    scripts/check.py 给子进程设了 =0 → 这里自己钉住 env，不吃外面的。
        with mock.patch.dict(os.environ, {"CLASSLIVE_UPLOAD": "0"}):
            r0 = main.start_upload(t)
        check("⭐ 总闸 CLASSLIVE_UPLOAD=0 → 下课一个不传（off）",
              r0.get("off") is True and not order, str(r0))
        with mock.patch.dict(os.environ, {"CLASSLIVE_UPLOAD": "1"}):
            r = main.start_upload(t)
        th = r.get("thread")
        if th is not None:
            th.join(timeout=10)
    finally:
        main._upload_q_shared = saved
    kc, ko = upload.session_key(stem.name), upload.session_key("old-sess")
    # 变异验证：start_upload 里删掉 make_due → 本节在退避里被跳过，这条红；
    #          把 pump(key=本节) 换回 pump(max_items=1) → 先发旧条目、本节没发，这条也红。
    check("⭐⭐ 本节 report + 录音在下课那一轮就传上去了",
          (srv / kc / "report.json").exists() and (srv / kc / "audio.001.opus").exists(),
          str(sorted(x.name for x in (srv / kc).glob("*")) if (srv / kc).exists() else "无"))
    check("⭐⭐ 先发本节、后补旧条目（不是队首先到先发）",
          bool(order) and order[0] == kc and order[-1] == ko, str(order))
    check("⭐ 旧条目随后照老规矩补一条（不被饿死）",
          (srv / ko / "report.json").exists(), str(q.items()))
    check("⭐ `make_due` 对不在退避里的条目返回 False（不乱动）",
          q.make_due("不存在的课") is False)


def main() -> int:
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="cl_uplive_"))
    try:
        _part_send(tmp)
        _part_live(tmp)
        _part_gates(tmp)
        _part_acc(tmp)
        _part_endorder(tmp)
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
