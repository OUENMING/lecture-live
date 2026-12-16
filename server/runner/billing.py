# billing —— 计费头 `X-ClassLive-Bill-To: <hash16>` 的唯一出口（契约 §6）。
# 笔记（note_job）与实时总结（summary_job）同在一个进程、并行跑，所以只能包**一层** `llm_client.headers`：
#   线程 / 上下文里 `CTX` 有值 → 用它（summary_job 在每次模型调用前后 set/reset，跑在总结自己的线程里）；
#   否则用进程级 `_default`（note_job 一次只跑一条，开工时 set_default）。
# Claude 11-20 合并：W23 原来的全局包装装在 W24 之后会把总结的调用也记到笔记那位用户头上。
from __future__ import annotations

import contextvars
import re

HASH16 = re.compile(r"[0-9a-f]{16}")
CTX = contextvars.ContextVar("classlive_bill_to", default="")
_default = ""
# 会话号头 `X-ClassLive-Session: s_<hex>`（2026-12-16 总筹：AE 按会话量「实际由谁写的」）—— 同 bill-to 的两层：
# 总结线程里 SESSION 有值用它，否则用笔记任务的进程级默认。形状不对不带。
SESSION_RE = re.compile(r"s_[0-9a-f]{8,32}")
SESSION = contextvars.ContextVar("classlive_session", default="")
_session_default = ""


def install() -> None:
    """幂等：包一次 `llm_client.headers`（全仓模型请求头唯一出口，chat_json 与 Jev 都调用时取名字）。"""
    import llm_client
    cur = llm_client.headers
    if getattr(cur, "_cl_bill", False):
        return

    # 签名跟 `llm_client.headers` 同步（2026-12-10：漏了 deadline，chat_json 三参调用在 runner 上全 TypeError，
    # 笔记的 atom / 节计划 / 课前回顾静默失败）。多出来的参数原样透传。
    def headers(key, call_class="", *args, **kwargs):
        h = cur(key, call_class, *args, **kwargs)
        b = CTX.get() or _default
        if b:
            h["X-ClassLive-Bill-To"] = b
        sid = SESSION.get() or _session_default
        if sid:
            h["X-ClassLive-Session"] = sid
        return h

    headers._cl_bill = True
    headers._cl_orig = cur
    llm_client.headers = headers


def set_default(bill_to: str) -> bool:
    """进程级默认（笔记任务用）。不合 16 hex → 不改、回 False。"""
    global _default
    b = str(bill_to or "").strip().lower()
    if not HASH16.fullmatch(b):
        return False
    install()
    _default = b
    return True


def clear_default() -> None:
    global _default
    _default = ""


def set_session_default(session_id: str) -> bool:
    """进程级会话号（笔记任务用）。不合 s_<hex> → 清空、回 False。"""
    global _session_default
    sid = str(session_id or "").strip()
    _session_default = sid if SESSION_RE.fullmatch(sid) else ""
    return bool(_session_default)


#: meta.ups 最多几项（按 调用类 × 上游 聚合后）
UPS_MAX = 30


def ups_of(entries, keep=lambda call: True) -> list:
    """记录器里的 `(调用类, 上游 tag)` → `[{"call", "up", "n"}]`（按第一次出现排序、最多 UPS_MAX 项）。
    只有调用类和 tag（llm_client 已滤成 tag 字符），不含响应内容 / 密钥 / URL。"""
    out: dict = {}
    for call, up in list(entries or ()):
        if not keep(call):
            continue
        k = (str(call), str(up))
        if k in out:
            out[k]["n"] += 1
        elif len(out) < UPS_MAX:
            out[k] = {"call": k[0], "up": k[1], "n": 1}
    return list(out.values())

