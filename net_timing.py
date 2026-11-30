"""翻译请求的**连接计时**：这一次是新建连接还是复用的、握手花了多久、多久收到响应头。

⭐ 2026-11-30（延迟拆分 `docs/reference/RESEARCH-latency-desktop-20261130.md`）：中国区翻译首字比
   Worker 侧首 token 多 250–500 ms，但客户端没有记这段，拆不开「网路远」和「经常重新握手」。
   这里挂 httpx 的 `trace` 扩展（httpcore 在建 TCP / TLS、收响应头时回调），每个请求一条，
   收尾时汇总成报告的 `blocks.net_tr`。**只记数字**，不记地址、不记内容。

用法（`cloud_translator._stream_chat`）：
    rec = stats.start()
    client.stream(..., extensions={"trace": rec.trace})
    ...收到第一块 → rec.first()；结束 → stats.finish(rec)
全模块绝不抛：计时坏了只该少一条数，不该少一句译文。
"""
from __future__ import annotations

import threading
import time

MAX_N = 4000            # 一节课上千条；再多不记（只影响分位数精度）


class Rec:
    """一个请求的计时。时刻全是 `clock()` 秒，`*_ms` 相对 `t0`。"""

    __slots__ = ("_clock", "t0", "new", "tcp_ms", "tls_ms", "hdr_ms", "first_ms", "_tcp0", "_tls0")

    def __init__(self, clock):
        self._clock = clock
        self.t0 = clock()
        self.new = False
        self.tcp_ms = self.tls_ms = self.hdr_ms = self.first_ms = None
        self._tcp0 = self._tls0 = None

    def _ms(self, a):
        return round(max(0.0, self._clock() - a) * 1000.0, 1)

    def trace(self, name: str, info=None) -> None:
        try:
            if name == "connection.connect_tcp.started":
                self.new, self._tcp0 = True, self._clock()
            elif name == "connection.connect_tcp.complete" and self._tcp0 is not None:
                self.tcp_ms = self._ms(self._tcp0)
            elif name == "connection.start_tls.started":
                self._tls0 = self._clock()
            elif name == "connection.start_tls.complete" and self._tls0 is not None:
                self.tls_ms = self._ms(self._tls0)
            elif name.endswith("receive_response_headers.complete") and self.hdr_ms is None:
                self.hdr_ms = self._ms(self.t0)
        except Exception:                                 # noqa: BLE001
            pass

    def first(self) -> None:
        try:
            if self.first_ms is None:
                self.first_ms = self._ms(self.t0)
        except Exception:                                 # noqa: BLE001
            pass


def _pcts(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None

    def q(p):
        return round(xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))], 1)
    return {"p50": q(0.5), "p90": q(0.9), "n": len(xs)}


class NetStats:
    """一节课的汇总（线程安全：翻译和草稿译文两条线程会同时用）。"""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._recs: list = []
        self._last_end: float | None = None
        self._gaps_new: list = []          # 新建连接前离上一个请求结束多久（秒）—— 判保活够不够
        self._gaps_reused: list = []

    def start(self) -> Rec:
        return Rec(self._clock)

    def finish(self, rec: Rec) -> None:
        try:
            now = self._clock()
            with self._lock:
                if len(self._recs) >= MAX_N:
                    return
                if self._last_end is not None:
                    gap = round(max(0.0, rec.t0 - self._last_end), 1)
                    (self._gaps_new if rec.new else self._gaps_reused).append(gap)
                self._last_end = now
                self._recs.append(rec)
        except Exception:                                 # noqa: BLE001
            pass

    def block(self) -> dict:
        """报告的 `net_tr` 块。一条都没有 → `{}`（没走云端翻译）。"""
        try:
            with self._lock:
                recs = list(self._recs)
                gn, gr = list(self._gaps_new), list(self._gaps_reused)
            if not recs:
                return {}
            new = [r for r in recs if r.new]
            old = [r for r in recs if not r.new]
            return {"n": len(recs), "new_n": len(new),
                    "new_pct": round(100.0 * len(new) / len(recs), 1),
                    "tcp_ms": _pcts(r.tcp_ms for r in new),
                    "tls_ms": _pcts(r.tls_ms for r in new),
                    "hdr_ms_new": _pcts(r.hdr_ms for r in new),
                    "hdr_ms_reused": _pcts(r.hdr_ms for r in old),
                    "first_ms_new": _pcts(r.first_ms for r in new),
                    "first_ms_reused": _pcts(r.first_ms for r in old),
                    "gap_s_new": _pcts(gn), "gap_s_reused": _pcts(gr)}
        except Exception:                                 # noqa: BLE001
            return {}
