#!/usr/bin/env python3
"""对话模型（DeepSeek）的唯一出口：地址 + 「一问一答、要 JSON」那种调用。

为什么收在这里（`docs/PLAN-passkey.md` §2 第 1 步）：原来 `build_notes` / `polish` /
`obsidian_writer` ×2 各自手写同一段 `httpx.post("https://api.deepseek.com/…")`，
流式翻译（`cloud_translator`）又另有一份地址。之后「一人一码」要按 key 换地址（`sk-` 直连、
`cl-` 走 Owen 的 Worker），只能改一处才不会漏。

这一步**行为逐字不变**：同样的请求体、同样的超时、同样的异常（HTTP 错误 / JSON 解析错误照原样抛，
各调用方原来怎么接就怎么接）。
"""
from __future__ import annotations

import contextvars
import json
import re
import threading

#: DeepSeek 的 OpenAI 兼容地址（流式翻译 `cloud_translator.DEFAULT_BASE` 也用它）。
BASE = "https://api.deepseek.com/v1"


def is_passcode(key: str | None) -> bool:
    """一人一码的通行码 `cl-<名字>-<随机>`（`docs/PLAN-passkey.md`）；原生 `sk-…` key 不是。"""
    return bool(key) and key.startswith("cl-")


def base_for(key: str | None) -> str:
    """通行码 → Owen 的 Worker（与定稿转写同一个域名，`asr_endpoint`）；其余 → DeepSeek 直连。"""
    if is_passcode(key):
        import asr_endpoint
        return asr_endpoint.endpoint().rsplit("/", 1)[0]
    return BASE


def headers(key: str, call_class: str = "", deadline: float | None = None) -> dict:
    """请求头。通行码另外带安装号、客户端版本、**本机时区**与**调用类**
    （Worker 按安装号数设备、按版本统计分布、按时区显示「他常在几点上课」、按调用类选上游）
    —— 直连 DeepSeek 时**都不带**（别把安装号发给第三方）。

    ⭐ `call_class`（2026-11-07）：`note` / `polish` / `prep` 这几个在 Worker 白名单里，
    会先走 CommandCode（防 DeepSeek 余额 402）；其余（atom / chapter / classify / seal / merge…）
    一律 DeepSeek 直连 —— 那条更快，且 4xx 时 Worker 自己会用 CC 救一次。
    ⚠️ 这个名字必须和 `handler.js` 的 `CMD_CHAT_CLASSES` 对得上，否则该走 CC 的会静默回 DeepSeek。
    """
    h = {"Authorization": f"Bearer {key}"}
    if is_passcode(key):
        import asr_endpoint
        import final_asr
        h["X-ClassLive-Install"] = final_asr.install_id()
        h["X-ClassLive-Version"] = asr_endpoint.version_header()
        tz = asr_endpoint.tz_header()
        if tz:
            h["X-ClassLive-Tz"] = tz
        if call_class:
            h["X-ClassLive-Call"] = str(call_class)[:20]
        # ⭐ 2026-12-08：调用方显式给了单次上限才报（课后笔记那几条）。Worker 按它决定 opencode 等多久，
        #    保证 504 比这边的墙钟先到；不报 = 按版本的老口径。
        if deadline:
            h["X-ClassLive-Deadline"] = str(int(deadline))
    return h


#: ---------------------------------------------------------------- 「这份是谁写的」记录器
#: 2026-12-16（总筹）：Worker 每次都回 `x-classlive-up`（实际上游的 tag 链，如 `cmd:timeout>openrouter:200`）。
#: VPS runner 设一个 list 当记录器 → 每次 `chat_json` 收到响应就追加 `(调用类, tag)`，进产物 meta.ups。
#: **桌面不设记录器 → 不读这个头、什么都不记，行为逐字节不变**（`tests/test_llm_client.py` 钉着）。
#: 线程里设了用线程的（runner 实时总结每课一个线程），否则用进程级默认（runner 笔记任务一次一条）。
UP_LOG: contextvars.ContextVar = contextvars.ContextVar("classlive_up_log", default=None)
_up_default: list | None = None
_tl = threading.local()
_UP_SAFE = re.compile(r"[^A-Za-z0-9:>,_-]")   # 只留 tag 字符：不让内容 / 密钥 / URL 混进来


def set_up_log_default(log: list | None) -> None:
    """进程级记录器（None = 关）。"""
    global _up_default
    _up_default = log


def _up_log() -> list | None:
    log = UP_LOG.get()
    return log if log is not None else _up_default


def _take_up(call_class: str) -> None:
    """把 `_post_deadline` 刚记下的那个头记进记录器（没设记录器就什么都不做）。"""
    up, _tl.up = getattr(_tl, "up", None), None
    log = _up_log()
    if log is not None and up:
        log.append((str(call_class or "")[:20], up))


#: **每次调用的硬墙钟上限**（秒，从发出请求算起）。
#:
#: ⚠️ 为什么不能只信 `httpx` 的 `timeout`（F13 实测，2026-10-18）：那是**每次读**的超时。
#:    上游（DeepSeek，经 Worker 代理）在思考时会持续发**空行 keep-alive**，字节一直在滴
#:    —— 每隔几秒来几个字节，`read` 超时永远不触发，一次调用就能把整条笔记链挂死
#:    （实测：18 分钟 0% CPU、socket ESTABLISHED，笔记生成永不返回）。
#:    所以按**总时长**算：超了就关连接、抛 `httpx.TimeoutException`（调用方已有的
#:    重试 / 兜底 / 「这块失败」记录都能接）。
CALL_DEADLINE_S = 300.0

#: Worker 侧的单次输出上限（`handler.js` 的 `LLM_MAX_TOKENS`）。截断重试不许超过它 ——
#: 超了会被 Worker 直接 clamp 回去，等于白打一次。
_MAX_TOKENS_CAP = 16384

#: 翻倍重试的**上限门槛**：只有预算比它小才翻倍。越过它 Worker 会把这次调用判成 `note`
#: （`handler.js` 的 `CMD_CHAT_LEGACY_NOTE_TOKENS`），换上游 —— 一次"重试"不该偷偷换通道。
_RETRY_DOUBLE_BELOW = 4000


def _post_deadline(url: str, *, headers: dict, payload: dict, timeout: float,
                   deadline: float) -> tuple:
    """POST → `(status_code, body_bytes)`；**总时长超过 `deadline` 就主动断开**。

    ⚠️ 用 `httpx.stream` 而不是 `httpx.post`：只有流式读才能在"字节一直滴"的时候按
       **墙钟**叫停（`httpx.post` 会一直等到 body 读完，没有插手的地方）。
    """
    import time

    import httpx

    t0 = time.monotonic()
    with httpx.stream("POST", url, headers=headers, json=payload,
                      timeout=timeout) as r:
        if _up_log() is not None:            # 只在 runner 设了记录器时才读（桌面照旧）
            _tl.up = _UP_SAFE.sub("", str(r.headers.get("x-classlive-up") or ""))[:120]
        buf = bytearray()
        for chunk in r.iter_bytes():
            buf += chunk
            spent = time.monotonic() - t0
            if spent > deadline:
                # 关连接由 with 负责（httpx 会把 socket 关掉，不留后台线程）。
                raise httpx.ReadTimeout(
                    f"本次调用超过总时长 {deadline:.0f}s（已过 {spent:.0f}s、"
                    f"只收到 {len(buf)} 字节 —— 上游在滴 keep-alive 空行）",
                    request=r.request)
        return r.status_code, bytes(buf)


def chat_json(key: str, model: str, system: str, user: str, *, max_tokens,
              temperature: float = 0.2, timeout: float = 180.0, return_meta: bool = False,
              effort: str | None = None, deadline: float | None = None,
              call_class: str = ""):
    """非流式、`response_format=json_object`；返回模型给的 JSON（**原样**，可能不是 dict）。

    ⚠️ 失败一律抛（`httpx.HTTPError` / `KeyError` / `json.JSONDecodeError`…）—— 吞不吞、吞成什么，
       是调用方的事（它们各自的约定不同：`None` / `{}` / 往上抛给收尾锁）。
    ⚠️ `return_meta=True` → `(obj, finish_reason)`：只有"截断必须当失败"的调用方
       （`note_v2.overview` 五分钟串讲）要它 —— `finish_reason=="length"` 的 JSON
       有时还能解析出来，而半截的叙述印进笔记比没有更坏（2026-10-18）。
    ⭐ F11 §0（作者 2026-10-18）：`effort` 只给**课后笔记**那条链用（`review` / `repair` /
       `verify` / `overview` / `shorten` / `align`，`note_merge`）——
       传 `"low"` 就开思考模式（官方：`thinking={"type":"enabled"}` +
       `reasoning_effort` ∈ low/high/max；思考模式下 `temperature` 被忽略，故不发；
       推理只从 `message.reasoning_content` 回来，**绝不进笔记**）。
       其余调用方（翻译 / 实时摘要 / 分类 / 术语查询）**不传** → 现状逐字不变（思考关闭）。
    ⚠️ **截断自动降级**（F11 §0 实测）：思考的推理 token **计入** `completion_tokens` ——
       真 review 块实测 `max_tokens=6000` 时 `finish_reason=length`、`content` 被截
       （推理吃掉大半预算，整块 JSON 解析失败）。所以带 `effort` 的调用一旦收到 `length`，
       **同一次重来、关掉思考**再取结果：笔记照常，不丢块。
    ⚠️ Worker（通行码）的对话输出上限是 **8192**（`handler.js` 的 `LLM_MAX_TOKENS`，
       commit `0335853` 2026-10-18 已部署）。**截断的真正来源是我们的 per-call 预算**
       （旧 REVIEW 6000 / REPAIR 3000 / VERIFY 2500 / OVERVIEW 3500 / SHORTEN 2500 偏小），
       不是 Worker —— F11-9 已把笔记那几类调成 `*_MAX_TOKENS_THINKING`（见 `note_v2`）。
    ⭐ F13：**硬墙钟上限** `deadline`（默认 `CALL_DEADLINE_S`，每次 `_once` 各算一次）——
       `timeout` 只管"单次读"，滴 keep-alive 时永远不会触发（见 `_post_deadline`）。
    """
    import httpx

    def _once(eff: str | None, budget: int):
        payload = {"model": model, "stream": False, "max_tokens": budget,
                   "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": system},
                                {"role": "user", "content": user}]}
        if eff:
            payload["thinking"] = {"type": "enabled"}
            payload["reasoning_effort"] = eff
        else:
            payload["temperature"] = temperature
            payload["thinking"] = {"type": "disabled"}
        url = f"{base_for(key)}/chat/completions"
        status, body = _post_deadline(
            url, headers=headers(key, call_class, deadline), payload=payload, timeout=timeout,
            deadline=CALL_DEADLINE_S if deadline is None else deadline)
        _take_up(call_class)
        resp = httpx.Response(status, content=body,
                              request=httpx.Request("POST", url))
        resp.raise_for_status()                 # 与旧路径同一种异常（带 status/body）
        ch = (resp.json().get("choices") or [{}])[0]
        return ch, str(ch.get("finish_reason") or "")

    choice, finish = _once(effort, max_tokens)
    if finish == "length" and effort:
        # 思考把 token 吃光（实测 review 块：推理吃掉大半预算 → content 被截）→ 关思考重来一次。
        choice, finish = _once(None, max_tokens)
    if finish == "length" and effort is None and max_tokens < _RETRY_DOUBLE_BELOW:
        # ⭐ 2026-11-07：**不传 effort 的调用**（atom / 章节这类短结构化调用）预算被吃穿时，
        #    过去是静默变成 JSONDecodeError（11-06 实测 25/44 次）。现在翻倍再要一次。
        #    ⚠️ 只在小预算时翻倍：翻到 ≥4000 会让 Worker 把它判成 note 而换上游，
        #       "重试一次"变成"换一条更容易截断的通道"，方向是反的。
        #    ⚠️ 带 effort 的（笔记链）**不在这里翻倍** —— 它们上面已经关思考重来过一次，
        #       再叠一层会和 `note_v2` 的块级重试乘出 7 个请求。
        choice, finish = _once(None, min(_MAX_TOKENS_CAP, max_tokens * 2))
    if finish == "length":
        # 半截 JSON 有时还能解析出来 —— 那种"能解析"比失败更坏（会静默丢尾巴）。
        raise ValueError(
            f"输出被截断（finish_reason=length, max_tokens={max_tokens}；"
            "推理 token 也计入预算 —— 走 CommandCode 时 `thinking:disabled` 不生效）")
    content = choice["message"]["content"]
    obj = json.loads(content)
    if return_meta:
        # ⭐ F9：带上**返回长度**（chars）—— 速览为空/截断时诊断要有数（finish/len/max_tokens）。
        return obj, finish, len(content)
    return obj
