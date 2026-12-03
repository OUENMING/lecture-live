#!/usr/bin/env python3
"""`stream_asr.StreamASR` 的**流续接**判据（Soniox stream reconnect，2026-12-02）。

本机假 Soniox 按官方协议演：开流先发 `reconnect`（token + url）、每条回包带 `seq`、ping 回 pong
（pong 不带 seq）、`reconnect` 消息回 `reconnected`（新 token + `last_request`）、被拒发**没有 type 的**
错误帧再关 1000。「断网」= 服务端这条连接不读也不回（不关）—— 客户端只能靠 pong 超时发现。

音频用**锯齿波**（第 i 个样本 = i % 20000 + 1）：服务端把同一条流收到的音频拼起来，
逐样本检查「没有洞、没有重复」—— 续接补发对不对，一眼就能判。

⚠️ 全程离线、不花钱（假 Worker + 假 Soniox 都在本机）；HOME 由 `test_stream_asr` 的模块头隔离。
"""
from __future__ import annotations

import json
import pathlib
import queue
import sys
import threading
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_stream_asr as T  # noqa: E402  (模块头：HOME 隔离 + 打桩，必须先于 stream_asr)

import numpy as np  # noqa: E402

import websockets.sync.server as wss  # noqa: E402

from stream_asr import SR  # noqa: E402

FAILED: list[str] = []
SAW = 20000                                          # 锯齿周期


def ramp(i0: int, n: int) -> np.ndarray:
    """第 i0 … i0+n-1 个样本（float32；`feed` 乘 32767 截断后正好是 i % SAW + 1）。"""
    k = (np.arange(i0, i0 + n) % SAW + 1).astype("float64")
    return ((k + 0.4) / 32767.0).astype("float32")


class FakeRC:
    """按官方续接协议演的假 Soniox。`streams[sid]` 记这条流收到的一切。"""

    def __init__(self, *, send_reconnect: bool = True) -> None:
        self.send_reconnect = send_reconnect
        self.mode = "ok"                             # 回 reconnect 消息：ok / reject
        self.silent_left = 0                         # 这么多次续接尝试**不回**（模拟没到服务端）
        self.streams: list[dict] = []
        self.by_token: dict[str, dict] = {}
        self.resume_msgs: list[dict] = []            # 收到的每条 reconnect 消息
        self.to_send: "queue.Queue[dict]" = queue.Queue()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._srv = wss.serve(self._handler, "127.0.0.1", 0)
        self.url = f"ws://127.0.0.1:{self._srv.socket.getsockname()[1]}/"
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()

    # ---- 服务端发消息（带 seq，留底以备续接后补发）
    def _emit(self, st: dict, conn, js: dict) -> None:
        with self._lock:
            st["seq"] += 1
            js = dict(js, seq=st["seq"])
            st["sent"].append(js)
        try:
            conn.send(json.dumps(js))
        except Exception:                            # noqa: BLE001
            pass

    def cut(self, st: dict) -> None:
        """「断网」：这条流**当前**的连接从此不读不回（也不关）。"""
        st["dead"] = st["conn"]

    def _handler(self, conn) -> None:
        try:
            first = json.loads(conn.recv(timeout=10))
        except Exception:                            # noqa: BLE001
            return
        if first.get("type") == "reconnect":
            self.resume_msgs.append(dict(first))
            if self.silent_left > 0:
                self.silent_left -= 1
                self._drain_until_closed(conn)
                return
            st = self.by_token.get(first.get("reconnect_token"))
            if st is None or self.mode == "reject":
                conn.send(json.dumps({"tokens": [], "error_code": 400,
                                      "error_type": "reconnect_failed",
                                      "error_message": "The stream has ended. Start a new stream."}))
                conn.close(1000)
                return
            old = st["conn"]
            self.by_token.pop(first["reconnect_token"], None)
            st["tok_n"] += 1
            nt = f"tok-{st['sid']}-{st['tok_n']}"
            self.by_token[nt] = st
            st["conn"] = conn
            st["resumed"] += 1
            conn.send(json.dumps({"type": "reconnected", "reconnect_token": nt,
                                  "last_request": st["n"]}))
            # 客户端没收到的回包按原顺序补发（官方：先收到漏掉的，再是实时的）
            for js in [j for j in st["sent"] if j["seq"] > int(first.get("last_seq") or 0)]:
                conn.send(json.dumps(js))
            if old is not None and old is not conn:
                st["replaced"].append(old)
        else:
            st = {"sid": len(self.streams), "cfg": first, "n": 1, "seq": 0, "sent": [],
                  "audio": bytearray(), "pings": 0, "keepalives": 0, "conn": conn, "dead": None,
                  "tok_n": 1, "resumed": 0, "replaced": [], "end": False, "old_close": []}
            self.streams.append(st)
            if self.send_reconnect:
                tk = f"tok-{st['sid']}-1"
                self.by_token[tk] = st
                self._emit(st, conn, {"type": "reconnect", "reconnect_token": tk,
                                      "reconnect_url": self.url + "?reconnect=true&r=x"})
        self._serve(st, conn)

    def _drain_until_closed(self, conn) -> None:
        while not self._stop.is_set():
            try:
                conn.recv(timeout=0.05)
            except TimeoutError:
                continue
            except Exception:                        # noqa: BLE001
                return

    def _serve(self, st: dict, conn) -> None:
        last_prog = 0.0
        while not self._stop.is_set():
            if st["dead"] is conn:                   # 断网：不读不回，直到被新连接接管
                if st["conn"] is not conn:
                    try:
                        conn.recv(timeout=0.5)
                    except Exception:                # noqa: BLE001
                        pass
                    st["old_close"].append(conn.close_code)
                    return
                time.sleep(0.02)
                continue
            if st["conn"] is not conn:               # 被接管（官方会发 connection_replaced）
                try:
                    conn.send(json.dumps({"error_type": "connection_replaced", "error_code": 409}))
                except Exception:                    # noqa: BLE001
                    pass
                return
            while True:
                try:
                    js = self.to_send.get_nowait()
                except queue.Empty:
                    break
                self._emit(st, conn, js)
            if time.monotonic() - last_prog > 0.3:   # 进度消息（真 Soniox 约每秒一条）
                last_prog = time.monotonic()
                self._emit(st, conn, {"tokens": [], "total_audio_proc_ms": len(st["audio"]) // 32})
            try:
                raw = conn.recv(timeout=0.02)
            except TimeoutError:
                continue
            except Exception:                        # noqa: BLE001
                return
            if st["dead"] is conn:                   # 断网那一刻读到的这条算没到
                continue
            if isinstance(raw, bytes):
                st["n"] += 1
                st["audio"] += raw
                continue
            if raw == "":
                st["n"] += 1
                st["end"] = True
                self._emit(st, conn, {"tokens": [], "finished": True})
                return
            js = json.loads(raw)
            if js.get("type") == "ping":
                st["pings"] += 1
                conn.send(json.dumps({"type": "pong", "id": js.get("id")}))   # pong 不带 seq、不占编号
                continue
            st["n"] += 1
            if js.get("type") == "keepalive":
                st["keepalives"] += 1

    def close(self) -> None:
        self._stop.set()
        try:
            self._srv.shutdown()
        except Exception:                            # noqa: BLE001
            pass


class Feeder:
    """按实时往 `StreamASR.feed` 喂锯齿波（50 ms 一块）。"""

    def __init__(self, s) -> None:
        self.s, self.i = s, 0
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()

    def _run(self) -> None:
        n = SR // 20
        while not self._stop.is_set():
            self.s.feed(ramp(self.i, n))
            self.i += n
            time.sleep(0.05)

    def stop(self) -> None:
        self._stop.set()
        self._th.join(1.0)


LIVE: list = []


def stop_all() -> None:
    """判据失败时 assert 早退，`stop()` 没跑到 → 漏网的 StreamASR 会去下一条判据的假 Worker 领 key。"""
    while LIVE:
        try:
            LIVE.pop().stop()
        except Exception:                            # noqa: BLE001
            pass


def mk(fake: FakeRC, worker, **kw):
    kw.setdefault("ping_s", 0.3)
    kw.setdefault("pong_timeout_s", 0.6)
    kw.setdefault("resume_timeout_s", 1.0)
    kw.setdefault("resume_window_s", 4.0)
    kw.setdefault("response_timeout_s", 6.0)        # 让 pong 判据先到（它才是官方判据）
    s = T.make_asr(worker, fake, **kw)
    LIVE.append(s)
    return s


def audio_ok(st: dict) -> tuple[bool, str]:
    a = np.frombuffer(bytes(st["audio"]), dtype="<i2").astype(np.int64)
    if a.size == 0:
        return False, "没收到音频"
    if a[0] != 1:
        return False, f"第一个样本 {a[0]} ≠ 1"
    bad = np.nonzero(a[1:] != a[:-1] % SAW + 1)[0]
    if bad.size:
        i = int(bad[0])
        return False, f"第 {i + 1} 个样本断开：{a[i]} → {a[i + 1]}（共 {a.size}）"
    return True, f"{a.size} 样本连续"


def run_cut(fake: FakeRC, worker, *, settle: float = 1.2, after: float = 1.5, **kw):
    """开课 → 跑 settle 秒 → 断网 → 再跑 after 秒 → 停。回 `(StreamASR, 断网时那条流)`。"""
    sealed: list = []
    s = mk(fake, worker, on_sealed=sealed.append, **kw)
    f = Feeder(s)
    try:
        assert T.wait_until(lambda: fake.streams and fake.streams[0]["n"] > 5, 5.0), "没开起流"
        time.sleep(settle)
        st = fake.streams[0]
        fake.cut(st)
        time.sleep(after)
    finally:
        f.stop()
    s.sealed = sealed                                # type: ignore[attr-defined]
    return s, st


def t_config_has_enable_reconnect():
    fake, worker = FakeRC(), None
    try:
        worker = T.FakeWorker(fake.url)
        s = mk(fake, worker)
        assert T.wait_until(lambda: fake.streams, 5.0)
        s.stop()
        assert fake.streams[0]["cfg"].get("enable_reconnect") is True, fake.streams[0]["cfg"]
    finally:
        stop_all()
        fake.close()
        worker and worker.close()


def t_cut_resumes_same_stream():
    fake = FakeRC()
    worker = T.FakeWorker(fake.url)
    try:
        s, st = run_cut(fake, worker)
        T.wait_until(lambda: st["resumed"] >= 1, 3.0)
        s.stop()
        m = s.metrics()
        assert len(worker.requests) == 1, f"续接不该领新 key：领了 {len(worker.requests)} 次"
        assert len(fake.streams) == 1, f"不该开新流：{len(fake.streams)} 条"
        assert st["resumed"] == 1 and m["resumes"] == 1 and m["reconnects"] == 0, m
        rm = fake.resume_msgs[0]
        assert rm["reconnect_token"] == "tok-0-1", rm
        assert isinstance(rm["last_seq"], int) and 0 < rm["last_seq"] <= st["seq"], (rm, st["seq"])
        ok, why = audio_ok(st)
        assert ok, why
        assert st["end"], "下课没走空帧收尾"
        assert st["old_close"] and 1000 not in st["old_close"], f"旧连接关闭码 {st['old_close']}（不许 1000）"
    finally:
        stop_all()
        fake.close()
        worker.close()


def t_timeline_not_reset_after_resume():
    fake = FakeRC()
    worker = T.FakeWorker(fake.url)
    try:
        s, st = run_cut(fake, worker, after=1.8)
        assert T.wait_until(lambda: st["resumed"] >= 1, 3.0), "没续上"
        time.sleep(0.4)
        ms = len(st["audio"]) // 32                  # 服务端此刻收到的音频（流时间，毫秒）
        fake.to_send.put({"tokens": [T.tok("Hello", ms - 400, ms - 200, True),
                                     T.tok(" world.", ms - 200, ms, True)]})
        assert T.wait_until(lambda: s.sealed, 3.0), "续接后的词没出来"
        s.stop()
        end = s.sealed[0].end_s
        # 时间轴没重置：流时间 ms 就是开课第 ms 毫秒（Feeder 从 0 开始连续喂）
        assert abs(end - ms / 1000.0) < 0.05, f"句尾 {end:.3f}s ≠ 流时间 {ms / 1000:.3f}s"
    finally:
        stop_all()
        fake.close()
        worker.close()


def t_two_cuts_use_latest_token():
    fake = FakeRC()
    worker = T.FakeWorker(fake.url)
    try:
        s, st = run_cut(fake, worker, after=1.5)
        assert T.wait_until(lambda: st["resumed"] >= 1, 3.0), "第一次没续上"
        time.sleep(0.8)
        fake.cut(st)                                 # 第二次断：必须用 reconnected 给的新 token
        assert T.wait_until(lambda: st["resumed"] >= 2, 4.0), \
            f"第二次没续上：{[m['reconnect_token'] for m in fake.resume_msgs]}"
        s.stop()
        toks = [m["reconnect_token"] for m in fake.resume_msgs]
        assert toks == ["tok-0-1", "tok-0-2"], toks
        assert len(worker.requests) == 1 and s.metrics()["resumes"] == 2
        ok, why = audio_ok(st)
        assert ok, why
    finally:
        stop_all()
        fake.close()
        worker.close()


def t_rejected_falls_back_to_new_stream():
    fake = FakeRC()
    fake.mode = "reject"
    worker = T.FakeWorker(fake.url)
    try:
        s, st = run_cut(fake, worker, after=2.0)
        assert T.wait_until(lambda: len(fake.streams) >= 2, 3.0), "被拒后没开新流"
        s.stop()
        m = s.metrics()
        assert len(worker.requests) == 2, worker.requests
        assert m["resume_fail"] == 1 and m["resumes"] == 0 and m["reconnects"] == 1, m
        assert fake.streams[1]["cfg"].get("model"), "新流第一条不是 config"
    finally:
        stop_all()
        fake.close()
        worker.close()


def t_silent_attempt_retries_same_token():
    fake = FakeRC()
    fake.silent_left = 1
    worker = T.FakeWorker(fake.url)
    try:
        s, st = run_cut(fake, worker, after=2.5, resume_timeout_s=0.6)
        assert T.wait_until(lambda: st["resumed"] >= 1, 3.0), "第二次没续上"
        s.stop()
        toks = [m["reconnect_token"] for m in fake.resume_msgs]
        assert toks[:2] == ["tok-0-1", "tok-0-1"], toks
        assert len(worker.requests) == 1 and len(fake.streams) == 1
        ok, why = audio_ok(st)
        assert ok, why
    finally:
        stop_all()
        fake.close()
        worker.close()


def t_window_exceeded_new_stream_without_spending_budget():
    fake = FakeRC()
    fake.silent_left = 99
    worker = T.FakeWorker(fake.url)
    try:
        # 退避表只有一格（0 s）：续接失败若占了预算，就开不了新流、直接退回本地
        s, st = run_cut(fake, worker, after=3.5, resume_timeout_s=0.4, resume_window_s=2.2,
                        retry_delays_s=(0.0,))
        assert T.wait_until(lambda: len(fake.streams) >= 2, 3.0), "超窗后没开新流"
        assert s.alive(), f"续接失败不该把课退回本地：{s.reason()}"
        s.stop()
        m = s.metrics()
        assert m["resume_fail"] == 1 and m["resume_tries"] >= 2, m
    finally:
        stop_all()
        fake.close()
        worker.close()


def t_no_ping_before_stream_live():
    fake = FakeRC(send_reconnect=False)
    worker = T.FakeWorker(fake.url)
    try:
        s = mk(fake, worker)
        f = Feeder(s)
        time.sleep(1.5)
        f.stop()
        alive = s.alive()
        s.stop()
        assert fake.streams and fake.streams[0]["n"] > 5
        sent = fake.streams[0]
        assert sent["pings"] == 0, f"流没开始（没 reconnect 消息）就发了 {sent['pings']} 个 ping"
        assert alive and s.metrics()["reconnects"] == 0, "没给凭证的流不该按 pong 判死"
        assert sent["end"], "收尾不对"
    finally:
        stop_all()
        fake.close()
        worker.close()


def t_stop_does_not_resume():
    fake = FakeRC()
    worker = T.FakeWorker(fake.url)
    try:
        s = mk(fake, worker)
        f = Feeder(s)
        assert T.wait_until(lambda: fake.streams and fake.streams[0]["n"] > 5, 5.0)
        time.sleep(0.8)
        f.stop()
        s.stop()
        st = fake.streams[0]
        assert st["end"] and st["resumed"] == 0 and not fake.resume_msgs
        assert s.metrics()["resumes"] == 0
        ok, why = audio_ok(st)
        assert ok, why
    finally:
        stop_all()
        fake.close()
        worker.close()


def t_diarize_switch_never_resumes_old_stream():
    """课上切说话人分离（`_restart` 挂着）时就算碰上掉线，也不许续回旧流（旧流的 config 是切之前的）。"""
    fake = FakeRC()
    worker = T.FakeWorker(fake.url)
    try:
        s = mk(fake, worker)
        f = Feeder(s)
        assert T.wait_until(lambda: fake.streams and fake.streams[0]["n"] > 5, 5.0)
        assert s._can_resume("disconnected"), "前提：有凭证、正常在上，掉线是该续的"
        with s._lock:
            s._restart = True
        assert not s._can_resume("disconnected"), "切分离挂着时续接 = 白切"
        with s._lock:
            s._restart = False
        f.stop()
        s.stop()
    finally:
        stop_all()
        fake.close()
        worker.close()


def main() -> int:
    for name, fn in [
        ("config 带 enable_reconnect", t_config_has_enable_reconnect),
        ("断网 → 接回同一条流（不领 key / 音频无洞无重 / 旧连接不 1000）", t_cut_resumes_same_stream),
        ("续接后时间轴不重置", t_timeline_not_reset_after_resume),
        ("断两次：第二次用新 token", t_two_cuts_use_latest_token),
        ("续接被拒（无 type 错误帧）→ 开新流", t_rejected_falls_back_to_new_stream),
        ("续接没回音 → 同 token 再试", t_silent_attempt_retries_same_token),
        ("超窗 → 开新流，不占退避预算", t_window_exceeded_new_stream_without_spending_budget),
        ("没收到 reconnect 不 ping、不按 pong 判死", t_no_ping_before_stream_live),
        ("正常下课不续接", t_stop_does_not_resume),
        ("课上切说话人分离时不续回旧流", t_diarize_switch_never_resumes_old_stream),
    ]:
        T.check(name, fn)
        if T.FAILED and T.FAILED[-1] == name:
            FAILED.append(name)
    print(f"\n{'❌ 失败 ' + str(len(FAILED)) + '：' + '、'.join(FAILED) if FAILED else '✅ 全部通过'}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
