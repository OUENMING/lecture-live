#!/usr/bin/env python3
"""翻译连接计时（`net_timing`）+ 接进 `CloudTranslator` 的判据（本机假服务器，不联网、不花 key）。

    ClassLive.app/Contents/MacOS/python tests/test_net_timing.py
"""
from __future__ import annotations

import json
import pathlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import net_timing as N  # noqa: E402

RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print(("✅ " if ok else "❌ ") + name + (f"  {info}" if info and not ok else ""))


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def fake_server():
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"               # keep-alive：第二个请求复用连接

        def do_POST(self):                         # noqa: N802
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = ("data: " + json.dumps({"choices": [{"delta": {"content": "你好"}}]}) + "\n\n"
                    "data: [DONE]\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):                 # noqa: A002
            pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main() -> int:
    c = Clock()
    st = N.NetStats(clock=c)
    check("一条都没有 → 空块（报告里不出 net_tr）", st.block() == {})
    r = st.start()
    r.trace("connection.connect_tcp.started"); c.t += 0.05
    r.trace("connection.connect_tcp.complete"); r.trace("connection.start_tls.started"); c.t += 0.1
    r.trace("connection.start_tls.complete"); c.t += 0.2
    r.trace("http11.receive_response_headers.complete"); c.t += 0.1
    r.first(); r.first()
    st.finish(r)
    c.t += 8.0
    r2 = st.start(); c.t += 0.25
    r2.trace("http11.receive_response_headers.complete"); r2.first(); st.finish(r2)
    b = st.block()
    check("新建 / 复用分得开：2 条里 1 条新建（50%）", b["n"] == 2 and b["new_n"] == 1 and b["new_pct"] == 50.0, str(b))
    check("TCP 50 ms、TLS 100 ms、新连接响应头 350 ms、首字 450 ms（first 只记第一次）",
          b["tcp_ms"]["p50"] == 50.0 and b["tls_ms"]["p50"] == 100.0
          and b["hdr_ms_new"]["p50"] == 350.0 and b["first_ms_new"]["p50"] == 450.0, str(b))
    check("复用那条：响应头 250 ms、离上一条 8 s", b["hdr_ms_reused"]["p50"] == 250.0
          and b["gap_s_reused"]["p50"] == 8.0 and b["gap_s_new"] is None, str(b))
    bad = N.Rec(lambda: 1 / 0) if False else st.start()
    bad.trace(None)                                # 非法事件名也不许抛
    check("trace 收到怪东西不抛", True)

    # ── 接进真 CloudTranslator（假服务器）──────────────
    import cloud_translator as CT
    srv = fake_server()
    base = f"http://127.0.0.1:{srv.server_address[1]}/v1"
    tr = CT.CloudTranslator("sk-test", "deepseek-chat", base_url=base)
    msgs = [{"role": "user", "content": "hi"}]
    out1 = "".join(tr._stream_chat(msgs, max_tokens=20))
    out2 = "".join(tr._stream_chat(msgs, max_tokens=20))
    nb = tr.net.block()
    check("（前置）译文照常流出来", out1 == out2 == "你好", f"{out1!r} {out2!r}")
    check("⭐ 真 httpx：第 1 条新建连接、第 2 条复用（keep-alive）", nb.get("n") == 2 and nb.get("new_n") == 1, str(nb))
    check("⭐ 新连接记到了 TCP 耗时、两条都有响应头和首字",
          nb["tcp_ms"] and nb["tcp_ms"]["n"] == 1 and nb["hdr_ms_new"]["n"] == 1
          and nb["hdr_ms_reused"]["n"] == 1 and nb["first_ms_reused"]["n"] == 1, str(nb))
    srv.shutdown()
    import testmode
    check("块名已登记（不会被 note_block 丢进 events）", "net_tr" in testmode.BLOCKS)

    badn = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(badn)}/{len(RESULTS)} 通过")
    return 1 if badn else 0


if __name__ == "__main__":
    sys.exit(main())
