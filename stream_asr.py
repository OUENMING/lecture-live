#!/usr/bin/env python3
"""Soniox 实时流式识别的深模块：可用就用它，不可用就**本节课**退回本地流水线。

    s = StreamASR(passcode=…, terms=course_term_list(…), general=course_title(…),
                  on_sealed=lambda s: finalq_text.put(s))     # 永不抛
    s.alive()            # 现在是不是 Soniox 在出词（建连完成 → True）
    s.draft_text()       # 当前未封口那句（D 布局最底那一行）
    s.feed(samples)      # 音频回调：只入有界队列，立刻返回，绝不阻塞
    s.reason()           # 退回原因（"" = 没退回）；s.notice_text() 给人看
    s.stop()             # 下课收尾：发空帧等 3 s 收 final，再关

## 两层（`codebase-design`：接口小、实现厚）

1. **纯逻辑核心 `StreamCore`（不 import 网络库）**：吃 Soniox 的响应消息 → 维护
   「已 final token 列表 + 当前 non-final 快照（每条消息**整批替换**）」→ 按
   `P_stable(0.3 s)` 切出封口句。时钟注入，可毫秒级单测（`tests/test_stream_asr.py`）。
2. **传输层 `StreamASR`**：后台线程 `websockets.sync.client` 直连（`asyncio` 不进主线程），
   领 key → 连 `ws_url` → 发 config → 推音频 / keepalive / 断线判死 / 一次重连 / 收尾。

## P_stable(0.3)：封口判据（10-16 实验定的）

non-final 里句末标点**连续存在** 0.3 s 即判一句结束；先变 final 则取 final。
实测（OCW lec11 回放，`~/…/scratchpad/scribe/snxlive_eval.py`）：WER 6.9%、
上移 p50 0.86 s、假上移 1.1%。候选时刻记在**消息到达时**（`clock()`），
所以 0.3 s 是「标点已在屏上挂了多久」，不是音频时刻差。

⚠️ **判据要有人推时钟**：一句说完之后 Soniox 会安静下来，只在收到消息时判
就永远封不了口 —— 控制循环每轮调 `StreamCore.tick()`（这也是它单独一个方法的原因）。

## 退回政策（不来回切）

- 开课领 key 失败（没通行码 / 429 额度 / 403 / 503 / 网络 / 502）→ 一开始就是本地模式；
- 课中**致命类**（401/400/402/403/413、`temp_api_key_session_expired`）→ 立即退回，不重连；
- ⭐ **连接没了**（pong 超时 / 连接断 / 无响应）→ 先**续接同一条流**（2026-12-02，官方 stream reconnect：
  `reconnect_token` + 补发没确认的消息，不领 key、时间轴不断、不丢音频；见 `_resume`）。续不上才走下一条。
- **网络类**（408/429/500/503、连接断、写失败、15 s 无响应）→ **重领 key 开新流**（按 `RETRY_DELAYS_S` 退避），
  再失败才退回（`single_use` 的 key：重试必须先领新的，绝不复用）。
- 退回后 `alive()` 永远 False（`_finished` 一次性），`reason()` 记原因，
  调用方照 `notice_text()` 出一次提示、下一段开始走本地。

## 线程

- `feed()` 在音频线程：`queue.put_nowait`，满了**丢最旧**并计数（`dropped()`），永不阻塞。
- 控制线程：发音频 / keepalive / 判死 / 排空事件 → `StreamCore`；收线程：只把消息
  转成事件入队。两者都碰核心，用一把 `Lock`；`on_sealed` 回调在**控制线程**里、
  **锁外**触发（调用方别在这里做重活，只该入队）。
- `stop()` 由主线程调：置位 → 控制线程发空文本帧，`_finish_stream` 等最多 3 s
  把最后那几句 final 收进来、**并把还挂着的半句 flush 出去**，再关。

## 计费 / 隐私

按**流时长**计费（含静音；`connection-keepalive` 页原文），所以音频连续推、静音不省。
音频经作者 Worker 换的临时 key 直连 Soniox（Worker 不碰音频）；这一路沿用云端定稿
那套告知（`final_asr.consent_text`），本模块**不新增弹窗**。
"""
from __future__ import annotations

import collections
import json
import os
import queue
import random
import re
import threading
import time
import urllib.parse
from typing import Callable, Iterable, NamedTuple, Sequence

import numpy as np

import asr_endpoint
import final_asr

SR = 16000
#: 音频块比「零点 + 已收音频」晚到这么多秒 = 中间断过，封口延迟的零点跟着挪（见 `feed`）。
REANCHOR_S = 3.0
#: 推音频的块长（官方节奏规则：实时 / 近实时，100–120 ms 一块）。
CHUNK_S = 0.12
#: 音频队列上限（秒）。满了丢最旧 —— 音频回调**绝不阻塞**（仓库雷区）。
QUEUE_MAX_S = 10.0
#: P_stable：non-final 句末标点连续存在这么久 → 封口（见文件头）。
STABLE_S = 0.3
#: 静音（没有音频可推）时每 5 s 一条 keepalive；官方硬线是 20 s。
KEEPALIVE_S = 5.0
#: 「这么久**一条消息都没收到**」→ 判死（半开连接不会自己报错）。
#: ⚠️ 口径是 `got`（最近一条**服务端消息**），不是 `last_audio`/`last_send`（客户端自己
#: 在发）——Soniox 在静音/只发 keepalive 时也会每 ~1 s 回一条进度消息（2026-10-21 实测），
#: 所以「有音频在推」不能当成「服务端还活着」。10-20 ECON10740 的 2m41s 静默就是
#: 旧口径 `max(got, last_audio, last_send)` 让 `last_audio` 恒新、永不触发造成的。
RESPONSE_TIMEOUT_S = 8.0
#: ⚠️ 2026-10-29 从 15 → 8：13 节上传课里健康会话的 `msg_gap_max_s` 都在 1.1–1.7 s（10 节），
#: 出问题的两节是 5.4 / 6.0 s；8 s 是健康最大值的 ~5 倍。重连现在很便宜（立刻 → 2 s → 5 s），
#: 误判的代价远小于「半开连接白等 15 s」。
#: 服务端处理进度落后已发送音频这么多秒 → 认为流已经「跟不上实时」（消息还在来，
#: 但内容是旧的）。`total_audio_proc_ms` 是 Soniox 官方给的进度字段（2026-10-21 核对）。
BACKLOG_S = 3.0
#: 落后持续这么久才动作 —— 挡掉正常的 1 s 级抖动，也给普通断线重连后的
#: 积压一点追平时间（服务端通常 1–2.5× 实时；3 s 内追平就不折腾）。
BACKLOG_HOLD_S = 3.0
#: 服务端一直回 `total_audio_proc_ms=0`（消息在来、但一毫秒音频都没处理）的兜底。
#: 开流/大 context 就绪时 0 是合法的；但持续这么久仍是 0 → 判 `stale` 重连。
ZERO_PROC_TIMEOUT_S = 15.0
#: ⭐ 3.11.1：**有连接、有进度、没有词**。服务端一直在推进 `total_audio_proc_ms`、
#: 消息也在到（所以上面三条判据全被绕开），但连续这么久没有新 token → 判 `stale` 重连。
#: 2026-11-09 美国用户 CHE002A：10:36 起 12 分钟只回空进度，`msg_gap=1.8 s`、
#: `backlog=1.8 s`、`total≠0`，三条全绿，整条流水线静默（复盘见 Obsidian 11-09 复盘）。
NO_TOKEN_S = 60.0
#: 无 token 持续这么久才动作 —— 挡掉「一句话很长、半分钟没标点」的正常情形。
NO_TOKEN_HOLD_S = 5.0
#: 只有近期**有信号**才算「本该出词」：静音课堂里没有 token 是正常的。
NO_TOKEN_LOUD_WINDOW_S = 10.0
#: 16 kHz PCM 的平均绝对幅度阈值（课堂实测 0.02–0.1；静音底噪 < 0.002）。
NO_TOKEN_LOUD_MEAN = 0.004
#: 手动收口：手上还有未封口 token 时，每隔这么久发一次 `{"type":"finalize"}`。
#: 官方文档：可多次调用，别太频繁；`finalize` 后 token 以 `is_final` 返回并带 `<fin>`。
FINALIZE_S = 25.0
#: ⭐ 2026-10-26 掉线自愈：第 n 次重连**之前**等多久（秒）；长度 = 预算（一段「连续不稳」里最多重连几次）。
#: 第一次立刻重连（短暂抖动不该多等）；之后逐步放慢，免得网络刚掉时
#: 连着撞墙（具体档位见下面 2026-10-29 的改动）。等待期间 Soniox 不出词，本地草稿 / 定稿照常接手（`allow_local()` 看 `alive()`），
#: 恢复后自动换回 Soniox。10-23 ECON10770 就是「一节课只给一次重连」→ 第二次掉线后 38% 的课退回本地。
#:
#: ⭐ 2026-10-29 改：原表 `(0, 30, 120, 300)` 对「连上就跑几十秒再掉」的链路等于自杀 ——
#: 中国用户 BUSI3222 一节课 Soniox 只有 4 个出词窗（128/36/152/343 s），窗间空档 35/140/307 s ≈
#: 退避表本身；4 次预算耗尽后 57 min 全本地。同行惯例：Soniox 官方 SDK 默认 1/2/4 s；AWS / gRPC /
#: websocket.org 的惯例是**封顶 30 s + 抖动**、长连接客户端近似无限重试（出处见
#: `docs/PLAN-stream-reconnect-20261029.md`）。这里 = 立刻 → 2 → 5 → 10 → 20 s，之后每 30 s 一次，
#: 连续失败约 31 min 才放弃（官方限速 100 次/分，30 s 一次远低于它）。
RETRY_DELAYS_S = (0.0, 2.0, 5.0, 10.0, 20.0) + (30.0,) * 60
#: 上一个会话稳定跑过这么久 → 预算还原。⚠️ 不能在「一连上」就还原（连上就掉的链路会永远停在最短间隔）；
#: 60 s ≈ 这一分钟里它真的在出词。原来 600 s：窗口都短于它 → 预算永远还原不了。
RETRY_RESET_S = 60.0
#: 退避之前等待不短于这么久，重连时丢掉队列里的旧音频跳到实时（掉线期间本地已经替这段出过字了；
#: Soniox 要求「实时或近实时」发音频，持续突发会被断开，所以不补发积压）。
RETRY_SKIP_AFTER_S = 2.0
#: 退避抖动幅度（±比例）。多位用户同时被同一次故障掐掉时别同时撞回去。
RETRY_JITTER = 0.2
#: 一次 `ws.send` 卡住超过这么久 → 判流卡死、掐掉 socket 重连。
#: ⚠️ 为什么要它：`send` 在 websockets 里是持锁 `sendall`，对端收不动（TCP 窗口塞满）时发送线程
#: 卡在里面，判死循环跟着停摆，库自带的 ping 超时也要拿同一把锁 —— 只能等 TCP 自己超时（分钟级）；
#: 这期间 `alive()` 仍为真 → 本地定稿被闸住、音频队列满了丢最旧 = 内容永久丢失
#: （10-29 第 1 节 3 个 >30 s 长洞、dropped 596 s）。
SEND_STUCK_S = 5.0
#: ⭐ 2026-12-02 Soniox「流续接」（docs.soniox.com/stt/rt/stream-reconnect，同日核对原文）：
#: 掉线后拿 `reconnect_token` 接回**同一条流** —— 不领新 key、时间轴不重置、掉线期间的音频补发不丢。
#: 接不回（被拒 / 超窗 / 没凭证）才走老路：领新 key 开新流（`_attempts` 的退避表，续接失败不占它的预算）。
#: 自己发 `{"type":"ping","id":n}` 的间隔（官方：idle_timeout/4 = 5 s，**发音频时也要发**）。
PING_S = 5.0
#: 最早那个没回的 ping 超过这么久 → 判断线（官方：pong 超 5 s 没回 = 连接没了）。
#: ⚠️ 只在收到 `reconnect` 消息**之后**才算（开流之后发的 ping 要等流真开始服务端才回）。
PONG_TIMEOUT_S = 5.0
#: 续接窗口：服务端最后一条消息之后这么久还没接上就放弃（官方窗口 = idle timeout 20 s，
#: 服务端可能从它**最后收到消息**时就开始算 —— 留 2 s 余量）。
RESUME_WINDOW_S = 18.0
#: 单次续接尝试（建连 + 等 `reconnected`）给多久（官方 idle/4 = 5 s）；等不到就丢掉这条、
#: **同一个 token** 再试（没到服务端或被拒的尝试不消耗 token）。
RESUME_TIMEOUT_S = 5.0
#: 已发消息缓冲到 pong 确认为止（续接后从 `last_request+1` 补发）。上限按秒音频算。
OUTBOX_S = 30.0
#: 续接后发现采集队列有洞（掉线期间队列满丢过最旧）→ 补这么多秒以内的静音，保住时间轴。
PAD_GAP_MAX_S = 20.0
#: `metrics()["sessions"]` 最多记这么多条（30 s 一次的长期重连也撑得住一整天，不会无限长）。
SESS_LOG_MAX = 120
#: ⭐ 2026-11-16 断线探针（中国用户：7 节课 28 次断线、12 次死在连上 112–128 s）。
#: 发送卡住这么久 / 这么久没收到服务端消息 → **另开一条短连接**去碰同一个主机（`side`）。
#: 判读：短连接通、长连接卡 → 掐的是这条长连接（不是整条网路）；短连接也不通 → 整条网路断了。
#: 都比判死早（`SEND_STUCK_S` 5 s / `RESPONSE_TIMEOUT_S` 8 s），探针结果才赶得上进这一条会话记录。
SIDE_PROBE_STALL_S = 2.0
SIDE_PROBE_MSG_S = 3.0
#: 旁路探针的超时（秒）。只是一次 TLS 握手 + HEAD，正常几百 ms。
SIDE_PROBE_TIMEOUT_S = 4.0


def side_probe(host: str, timeout: float = SIDE_PROBE_TIMEOUT_S) -> dict:
    """新开一条 HTTPS 短连接 `HEAD https://<host>/`，量通不通、多久。永不抛。

    只为分辨「掐长连接」还是「整条网路断」：任何 HTTP 状态（含 404）都算**通**（到了对端），
    只有连不上 / 超时 / TLS 失败才算不通。不带任何凭证、不发音频。
    """
    import urllib.error
    import urllib.request
    t0 = time.monotonic()
    out: dict = {"ok": False, "ms": 0, "code": None, "err": ""}
    try:
        req = urllib.request.Request(f"https://{host}/", method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310  固定 https
            out["code"] = int(r.status)
        out["ok"] = True
    except urllib.error.HTTPError as e:                              # 有 HTTP 状态 = 到了对端
        out["ok"], out["code"] = True, int(e.code)
    except Exception as e:                                           # noqa: BLE001
        out["err"] = type(e).__name__[:40]
    out["ms"] = int((time.monotonic() - t0) * 1000)
    return out
#: 丢包逐窗口账的上限（窗口 = 当前连接 × 分钟）。超了并进一个溢出桶 —— 记账不许无界增长。
DROP_WINDOW_MAX = 240
#: 每次掉线往 stdout 打一行。⚠️ 为什么要有：`sessions[]` 只进测试报告与 `.live.jsonl`，**两者平时都关** ——
#: 普通上课出事时手上什么都没有（10-29 中国用户那节只能靠草稿时间戳反推）。stdout 进
#: `app.log`（双击 `.app` 时 sitecustomize 改道），而 `app.log` 本来就在诊断包里（`testmode.R2_DIAG_MEMBERS`），
#: 不用新开文件、不用新开关。空串 = 不打（判据里关掉，别污染输出）。
DROP_LOG = "💥 实时识别掉线：{ran} s · {why}{detail}（第 {n} 次）"
#: 收尾：发空文本帧后最多等这么久把最后的 final 收进来。
FINISH_WAIT_S = 3.0
#: 领 key 的 POST 超时（开课关键路径，短；重试由退回政策管）。
KEY_TIMEOUT_S = 4.0

# ── Soniox `context` 的预算（官方 context 页 2026-10-17 核对：
#    https://soniox.com/docs/stt/concepts/context —— 上限 8 000 token ≈ 10 000 字符，
#    超了回 `invalid_request`，而它在 `FATAL_ERROR_TYPES` 里 = 整节课退回本地）──
#: terms + general + text **合起来**的字符预算；留一成余量吃序列化骨架与估算偏差。
#: ⚠️ 从前是 30 000（≈ 官方口径的 3 倍）—— 词表一大就会静默踩线，这是那次收口的原因。
CONTEXT_CHAR_BUDGET = 9000
#: 单条术语字符上限 —— 超了整条跳过（手抄的长句不是术语）。
TERM_MAX_CHARS = 200
#: `general` 的键值对数上限（官方 Tips：10 个以内）与单个值字符上限。
GENERAL_KEYS_MAX = 10
GENERAL_VALUE_MAX = 200
#: `context.text`（课件大纲摘要）字符上限 —— 官方：text 影响力弱于 general / terms。
CONTEXT_TEXT_MAX = 1500
#: **平时**进 `context.terms` 的条数目标（可配置：`StreamASR(terms_max=…)`）。
#: ⚠️ 上限（`CONTEXT_CHAR_BUDGET`）只兜底；官方没说 context 大小对延迟的影响，
#: 所以平时就按这个**小目标**走 —— 先小后大，用真课数据说话（#3 的 terms_n 与封口延迟）。
TERMS_MAX = 100
#: 序列化骨架（键名、引号、逗号、括号）的保守余量 —— `build_context` 记账用。
_CONTEXT_SERIAL_MARGIN = 64
#: 封口延迟样本上限（一节课几十~几百句；封顶只为防异常时内存失控）。
SEAL_LAT_MAX = 5000

#: 开关：`auto`（默认）| `off`。**是否真的启用还要调用方再看两个条件**
#: （有通行码 + 云端定稿开着 + 翻译档不是 raw）—— 那是 `wanted()` 的语义，见 HANDBOOK §6.1。
ENV = "CLASSLIVE_STREAM_ASR"
#: 领 key 端点。默认 `asr_endpoint.ENDPOINT` 去掉 `/v1/transcribe` 换成 `/v1/soniox/key`；
#: `CLASSLIVE_ASR_ENDPOINT` / `CLASSLIVE_STREAM_ASR_ENDPOINT` 可覆盖（判据 / 联调）。
ENDPOINT = "https://asr.bldcam.page/v1/soniox/key"
#: Soniox WebSocket 落点（默认区；Worker 回的 `ws_url` 优先）。
WS_URL = "wss://stt-rt.soniox.com/transcribe-websocket"
#: 引擎名（进 `drafts` 元组第 7 项；草稿译文 / 现场采集按它分组）。
ENGINE = "soniox"
#: 生产发送的模型名（`region_route.MODEL` 是探测发送那一份，两处要一起改）。
#: ⭐ 3.10.6：进 `metrics()` —— 收尾报告里要能分清这一节是 v5 还是 v6 跑的，
#:    否则换模型前后没法对比（官方 v5 于 2026-12-15 下线）。
MODEL = "stt-rt-v6"
#: ⭐ 3.11：v6 的兜底 —— 服务端回 `model_not_available` 时自动换 v5 重连一次，
#:    课程不因此退回本地（v5 在 2026-12-15 前仍可用；之后旧名自动路由到 v6）。
MODEL_FALLBACK = "stt-rt-v5"

#: ⭐ S2：给 Soniox 发 `enable_speaker_diarization`（端点检测 / 语种识别 / hints 一律不动）。
#: 关掉 = 消息里不带这个键 = 与加说话人之前逐字相同的 config。
#: ⭐ 2026-12-02 改成**默认关**、可在课上切（`set_diarize`，菜单栏「区分说话人」；默认值在设置窗）：
#:    同一段嘈杂教室录音重放，开着会多出老师没说的「Okay / Yeah」（模型把底噪当第二个人、替他补附和），
#:    网页 config 下 50 句 vs 1 句；安静录音两者一样。实验见记忆卡 classlive-filler-root-cause-diarization-20261202。
DIARIZE = False
#: ⭐ S2：换人就断句。只看 **final** token（Soniox 实时会临时换人随后稳定；non-final 里
#: 的临时换人不许切句）。关掉 = 与加说话人之前逐字相同的切句行为。
SPLIT_ON_SPEAKER = True

#: 句末标点（与 `draft_engine.END_PUNCT` 同口径）。
END_PUNCT = (".", "?", "!", "。", "？", "！")
#: 控制 token：不是词，别进文本。
CONTROL = ("<end>", "<fin>")

#: 退回原因 → 给用户看的提示（走现有 notice 通道）。`_` 是兜底。
NOTICES = {
    "no_passcode": "实时识别暂不可用（没填通行码），已切回本地识别",
    "quota": "实时识别额度用完了，已切回本地识别",
    "key_rejected": "实时识别暂不可用，已切回本地识别",
    "not_configured": "实时识别暂不可用，已切回本地识别",
    "network": "实时识别连不上（网络），已切回本地识别",
    "timeout": "实时识别没有响应，已切回本地识别",
    "stale": "实时识别跟不上实时，已切回本地识别",
    "disconnected": "实时识别掉线了，已切回本地识别",
    "error": "实时识别出错了，已切回本地识别",
    "manual": "已切到本地识别 + 云端定稿（菠萝丁）；翻译不变",
}
NOTICE_DEFAULT = "实时识别暂不可用，已切回本地识别"


def wanted() -> bool:
    """开关是不是 `auto`（默认）。`off` → False。

    ⚠️ 只看这一个开关。调用方还要自己判：有通行码 / `final_asr.cloud_forced_off()` 为假 /
    `final_asr.read_config()["enabled"]` / 翻译档不是 `raw` —— 见 HANDBOOK §6.1 那一行。
    """
    return os.environ.get(ENV, "").strip().lower() != "off"


def notice_for(reason: str) -> str:
    """退回原因 → 提示文案（主线程拿它发 `("notice", …)`）。"""
    return NOTICES.get(reason, NOTICE_DEFAULT)


def endpoint() -> str:
    """领 key 端点。`CLASSLIVE_STREAM_ASR_ENDPOINT` > `CLASSLIVE_ASR_ENDPOINT` 换路径 > 内置。"""
    env = os.environ.get("CLASSLIVE_STREAM_ASR_ENDPOINT")
    if env:
        return env
    base = os.environ.get("CLASSLIVE_ASR_ENDPOINT")
    if base:
        p = urllib.parse.urlsplit(base)
        return urllib.parse.urlunsplit((p.scheme, p.netloc, "/v1/soniox/key", "", ""))
    return ENDPOINT


def _is_end(tok: str) -> bool:
    return tok.strip().endswith(END_PUNCT)


def _decimal_dot(toks: Sequence[Tok], k: int) -> bool | None:
    """`toks[k]` 这个句号是不是**小数点**：`True` 是 / `False` 不是 / `None` 还看不出（后面没 token）。

    ⭐ 2026-12-05：Soniox 把 18.9 吐成 `" 1" "8" "." "9"` —— 小数点是单独的 `"."`，后面的数字
    **不带前导空格**；真句末后面是 `<end>` 或带空格的词（11-24 原录音 4 段重放，
    `docs/experiments/decimal-split-20261205/`）。只看 `"."` 本身会把「18.」「9 billion」切成两句，
    翻译成「90亿」。
    """
    s = toks[k].text.rstrip()
    if not s.endswith("."):
        return False
    before = s[:-1] or (toks[k - 1].text if k > 0 else "")
    if not before or not before[-1].isdigit():
        return False
    if k + 1 >= len(toks):
        return None
    nxt = toks[k + 1].text
    return bool(nxt) and nxt[0].isdigit()


def _end_at(toks: Sequence[Tok], k: int) -> bool | None:
    """`toks[k]` 算不算句末：`True` / `False` / `None`（「数字.」后面还没 token，先别封）。"""
    if not _is_end(toks[k].text):
        return False
    dec = _decimal_dot(toks, k)
    return None if dec is None else not dec


# ══════════════════════════════════════════════════════════════════════
# 第一层：纯逻辑核心
# ══════════════════════════════════════════════════════════════════════

class Tok(NamedTuple):
    """一个 Soniox token。时间一律**毫秒**（官方字段原样）。`is_final` 逐 token 给。"""
    text: str
    start_ms: int
    end_ms: int
    is_final: bool = False
    #: Soniox `language`（开 `enable_language_identification` 后逐 token 给；没有 → `""`）。
    lang: str = ""
    #: Soniox `speaker`（开 `enable_speaker_diarization` 后逐 token 给；没有 → `""`）。
    #: 原始编号字符串（`"1"` / `"2"`…），显示用字母是下游的事（`speaker_label`）。
    speaker: str = ""


class Sealed(NamedTuple):
    """一句封口。`end_s` = 句末词结束的音频时刻（秒，相对本流起点）。"""
    text: str
    start_s: float
    end_s: float
    #: 句内 token 的多数语种：`"zh"` 要求文本里确有汉字；没开语种识别 / 没标签 → `""`。
    lang: str = ""
    #: 句内多数说话人（按词数，并列取先出现的）；没开分离 / 没标签 → `""`。
    speaker: str = ""


_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


def _sent_lang(toks: Sequence["Tok"]) -> str:
    """一句的语种：多数 token 标 `zh` 且文本里确有汉字 → `"zh"`；否则取最多的非空标签；都没有 → `""`。

    `""` 与 `"en"` 分开：`""` 是「不知道」（老配置 / 退回 v5 / 消息没带标签），下游别当成英文。
    """
    zh = sum(1 for t in toks if t.lang == "zh")
    if zh * 2 > len(toks) and _HAN.search("".join(t.text for t in toks)):
        return "zh"
    tags = [t.lang for t in toks if t.lang and t.lang != "zh"]
    if not tags:
        return ""
    cnt = collections.Counter(tags)                       # 并列取先出现的那个 —— 不随 PYTHONHASHSEED 变
    return max(cnt, key=lambda k: (cnt[k], -tags.index(k)))


def _sent_speaker(toks: Sequence["Tok"]) -> str:
    """一句的说话人：按**词数**（`len(text.split())`，汉字 token 算 1 个词）取多数，
    并列取先出现的那个（`Counter.most_common` 同计数下按插入顺序 → 不随 PYTHONHASHSEED 变）。

    为什么按词数不按 token 数：Soniox 把中文切成单字 token、英文切成词，按 token 数会让
    汉字说话人的票数虚高（同一句话里 zh token 数量约是 en 的三倍）。
    都没有 → `""`（没开分离 / 没标签）；`""` 不是说话人，不参与投票。
    """
    cnt: collections.Counter[str] = collections.Counter()
    for t in toks:
        w = len(t.text.split())
        if t.speaker and w:
            cnt[t.speaker] += w
    # 一句全空 / 全是纯标点 token → 没人得分 → ""
    return cnt.most_common(1)[0][0] if cnt else ""


def parse_tokens(raw) -> list[Tok]:
    """Soniox 消息的 `tokens` → `[Tok]`。

    - 没有 `start_ms` 的（`<end>` / `<fin>` 控制帧）**丢掉**；
    - 坏条目（缺字段 / 类型不对）静默跳过 —— 收线程里不许抛。
    """
    out: list[Tok] = []
    if not isinstance(raw, list):
        return out
    for t in raw:
        if not isinstance(t, dict):
            continue
        text = t.get("text")
        st, en = t.get("start_ms"), t.get("end_ms")
        if not isinstance(text, str) or text in CONTROL:
            continue
        if isinstance(st, bool) or isinstance(en, bool) or not isinstance(st, (int, float)) \
                or not isinstance(en, (int, float)):
            continue
        lg = t.get("language")
        sp = t.get("speaker")
        out.append(Tok(text, int(st), int(en), bool(t.get("is_final")),
                       lg if isinstance(lg, str) else "",
                       sp if isinstance(sp, str) else ""))
    return out


class StreamCore:
    """纯逻辑核心：消息进，草稿 / 封口句出。**单线程用**（StreamASR 在外面加锁）。

    时钟注入（`clock` 返回秒，默认 `time.monotonic`）：P_stable 判据可毫秒级单测。
    """

    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 stable_s: float = STABLE_S) -> None:
        self._clock = clock
        self._stable_s = float(stable_s)
        self._final: list[Tok] = []
        self._nonfinal: list[Tok] = []
        self._final_keys: set[tuple[str, int]] = set()    # 已收进 final 文本的 token（防御性去重）
        #: 水位线：已封口到哪个音频时刻（毫秒，= 上一句句末 token 的 end_ms）。之后**结束在它之前**的
        #: token 一律当「已封口句的旧词」丢掉 —— non-final 变 final 时文本 / start_ms 常会微调，
        #: 按 (文本, start_ms) 精确匹配认不出来，同一句会被封好几遍（10-17 真链路冒烟抓到）。
        self._wm_ms = -1
        self._sentences: list[Sealed] = []
        #: 当前候选句末标点 (文本, start_ms)：取**最早**那个（不是最后那个 —— 老师接着往下说时
        #: 新句的句号会出现在后面，取最后那个会让计时一直重来，前一句要等到 final 才封）。
        self._cand_key: tuple[str, int] | None = None
        self._cand_at: float | None = None
        #: 「数字.」挂在最后、后面还没 token（看不出是不是小数点）：从什么时候开始等。
        #: 等满 `stable_s` 还没下文 → 当句末封（`tick` 里判；真句末只多等这一小会儿）。
        self._hold_at: float | None = None

    # ---- 输入

    def feed_msg(self, msg) -> None:
        """吃一条 Soniox 消息（`{"tokens": [...]}`；没有 tokens 的忽略）。永不抛。"""
        if not isinstance(msg, dict):
            return
        toks = parse_tokens(msg.get("tokens"))
        if not toks:
            return
        fin = [t for t in toks if t.is_final]
        nf = [t for t in toks if not t.is_final]
        self.feed(fin, nf)

    def feed(self, finals: Iterable[Tok], nonfinal: Iterable[Tok]) -> None:
        """吃一条**已预分好**的消息：final 列表 + non-final 快照（整批替换）。"""
        for t in finals:
            self._append_final(t)
        self._nonfinal = [t for t in nonfinal if t.end_ms > self._wm_ms]
        self._seal_final_ends()
        self._update_candidate()
        self._maybe_seal()

    # ---- 输出

    def draft_text(self) -> str:
        """当前未封口那句 = 已 final 的尾巴 + non-final 快照。"""
        return "".join(t.text for t in self._final) + "".join(t.text for t in self._nonfinal)

    def take_sentences(self) -> list[Sealed]:
        """取走已封口句（取一次就清）。"""
        out, self._sentences = self._sentences, []
        return out

    def at_boundary(self) -> bool:
        """此刻是不是在**两句之间**（手上没挂着半句，或挂着的那句已经说到句末标点）。

        ⭐ 3.11 端点换行：Soniox 的 `<end>` 约 38% 落在一句话中间（老师说到一半停顿，
        `snx/REPORT_ep.md`）—— 只有落在句与句之间的才算「讲完一口气」。
        """
        tail = (self.draft_text() or "").rstrip().rstrip("\"')\u201d\u2019\u300d\u300f\uff09\u3011")   # 中文右引号 / 括号也剥
        return not tail or tail[-1] in END_PUNCT

    def pending(self) -> bool:
        """手上还有没有 token（收尾时判「还要不要等 final」用）。"""
        return bool(self._final or self._nonfinal)

    def tick(self) -> list[Sealed]:
        """时钟推进：把到期的 P_stable 封口切出来。**必须在没有新消息时也定期调**
        —— 一句说完之后 Soniox 会安静下来，只在 `feed` 里判就永远封不了口（真踩过）。
        """
        self._maybe_seal()
        return self.take_sentences()

    def flush(self) -> list[Sealed]:
        """收尾：手上还挂着的半句也封出去（按最后一块音频的结束时刻收口）。

        不下课时最后半句（没等到标点）不封就整句丢掉 —— 收尾调用方拿它补一句。
        """
        self._maybe_seal()
        if self._final or self._nonfinal:
            toks = self._final + self._nonfinal
            self._sentences.append(Sealed(
                "".join(t.text for t in toks),
                min(t.start_ms for t in toks) / 1000.0,
                max(t.end_ms for t in toks) / 1000.0, _sent_lang(toks), _sent_speaker(toks)))
            self._final, self._nonfinal = [], []
            self._cand_key, self._cand_at = None, None
            self._hold_at = None                    # OCR 12-10：挂起计时别跨句残留
        return self.take_sentences()

    def seal_open(self) -> list[Sealed]:
        """**手动收口**：把手上的半句封出去并推水位线（`{"type":"finalize"}` / `<fin>` 用）。

        ⚠️ 与 `flush()` 的区别：这条走**会话中间**，必须推 `_wm_ms` —— 否则下一条
           non-final 快照会把刚封过的词再带回来，同一句进两次笔记。
        ⚠️ 代价是可能在句中切开（没有标点）。这是有意的取舍：2026-11-09 美国用户课
           连续 12 分钟没有 endpoint，宁可切段也不整段丢。
        """
        self._maybe_seal()
        if self._final or self._nonfinal:
            toks = self._final + self._nonfinal
            end = max(t.end_ms for t in toks)
            self._sentences.append(Sealed(
                "".join(t.text for t in toks),
                min(t.start_ms for t in toks) / 1000.0,
                end / 1000.0, _sent_lang(toks), _sent_speaker(toks)))
            self._wm_ms = max(self._wm_ms, end)
            self._final = [t for t in self._final if t.end_ms > self._wm_ms]
            self._nonfinal = [t for t in self._nonfinal if t.end_ms > self._wm_ms]
            self._cand_key, self._cand_at = None, None
            self._hold_at = None                    # OCR 12-10：挂起计时别跨句残留
        return self.take_sentences()

    # ---- 语意封口（`semantic_seal.py` 用）

    def unsealed_words(self) -> list[str]:
        """未封口那段文字的词（按空白切）。语意封口按「第几个词」说话，两边的切法必须一致。"""
        return self.draft_text().split()

    def seal_through_word(self, k: int, expect: Sequence[str] | None = None) -> bool:
        """语意封口：把未封口文字的前 `k+1` 个词（0 起）当一句封掉，水位线推到第 `k` 词末 token 的 `end_ms`。

        ⭐ 走的就是句号封口那条 `_seal` —— 水位线之前的词之后一律当旧词丢，所以 Soniox 后来把
        这段变 final / 补上句号都不会再封一遍。**触发判据换了，去重机制没换。**
        不封的情况（返回 `False`，什么都不动）：`k` 越界；`expect` 给了而当前前缀已经变了
        （决策花了一秒，这期间 Soniox 改了词或这句已被句号封走）；第 `k` 词落在一个跨词 token 中间。
        """
        toks = self._final + self._nonfinal
        text = "".join(t.text for t in toks)
        words = text.split()
        if k < 0 or k >= len(words):
            return False
        if expect is not None and words[:k + 1] != list(expect[:k + 1]):
            return False
        # 每个 token 的最后一个非空白字符落在第几个词里
        widx, prev_space, last_word = -1, True, []
        for t in toks:
            lw = None
            for ch in t.text:
                if ch.isspace():
                    prev_space = True
                else:
                    if prev_space:
                        widx += 1
                    prev_space = False
                    lw = widx
            last_word.append(lw)
        end = None
        for t, lw in zip(toks, last_word):
            if lw is not None and lw <= k:
                end = t if lw == k else end
        if end is None:
            return False
        self._seal(end)
        self._update_candidate()
        return True

    # ---- 内部

    #: 两次看到的句末标点算「同一个」的容差：non-final 修订时 start_ms 会抖几十毫秒
    #: （10-16 离线评估用的也是 ±150 ms）。
    CAND_TOL_MS = 150

    def _append_final(self, t: Tok) -> None:
        key = (t.text, t.start_ms)
        if t.end_ms <= self._wm_ms or key in self._final_keys:
            return                                  # 已封口句的旧词 / 重复 final
        self._final_keys.add(key)
        self._final.append(t)

    def _seal_final_ends(self) -> None:
        """final 里出现句末标点 / 换人 → 立刻封到那里（不用等 P_stable）；一条消息里可能有几句。

        先到先封：`_seal` 会推水位线，下一次循环自然从新位置往后看，一条消息里的多处
        断点全部处理完。
        """
        while True:
            end, held = self._first_end(len(self._final))
            if held is None:
                self._hold_at = None
            elif self._hold_at is None:
                self._hold_at = self._clock()
            sw = self._switch_mark()
            if sw is not None and (end is None or sw.end_ms < end.end_ms):
                end = sw                             # 换人比句末标点更早 → 先在换人处断
            if end is None:
                return
            self._seal(end)

    def _switch_mark(self) -> Tok | None:
        """封口位置：**最后一个属于上一个说话人的 final token**（下一个 token 换人了）。

        ⚠️ 返回的是新说话人**前面那个** token，因为 `_seal(end)` 封的是「到 end 为止」
        —— 返回新人第一个 token 会把他的第一个词一起封进别人那句。
        ⚠️ 只看 final：Soniox 实时会临时换人随后稳定（官方说明），拿 non-final 的标签切句会
        把老师一句切成好几截。任一侧 speaker 为空（没开分离 / 该 token 没标签）不算换人。
        """
        if not SPLIT_ON_SPEAKER:
            return None
        prev: Tok | None = None
        for t in self._final:
            if prev is not None and prev.speaker and t.speaker and t.speaker != prev.speaker:
                return prev
            prev = t
        return None

    def _first_end(self, hi: int, lo: int = 0) -> tuple[Tok | None, Tok | None]:
        """`final + nonfinal` 里下标 `[lo, hi)` 中第一个句末 token；第二个值 = 挂着等下文的「数字.」。

        看「下一个 token」时跨过 final / non-final 的界（小数点 final 了、后面的数字还是 non-final 也认得出）。
        """
        seq = self._final + self._nonfinal
        for k in range(lo, min(hi, len(seq))):
            e = _end_at(seq, k)
            if e:
                return seq[k], None
            if e is None:
                return None, seq[k]
        return None, None

    def _update_candidate(self) -> None:
        n = len(self._final)
        end, _ = self._first_end(n + len(self._nonfinal), n)
        if end is None:
            self._cand_key, self._cand_at = None, None
            return
        c = self._cand_key
        if (c is not None and c[0] == end.text
                and abs(c[1] - end.start_ms) <= self.CAND_TOL_MS):
            self._cand_key = (end.text, end.start_ms)   # 同一个句号，位置微调：不重新计时
            return
        self._cand_key, self._cand_at = (end.text, end.start_ms), self._clock()

    def _maybe_seal(self) -> None:
        self._seal_held()
        if self._cand_key is None or self._cand_at is None:
            return
        if self._clock() - self._cand_at < self._stable_s:
            return
        seq, n = self._final + self._nonfinal, len(self._final)
        end = next((seq[k] for k in range(n, len(seq))
                    if _end_at(seq, k) and abs(seq[k].start_ms - self._cand_key[1]) <= self.CAND_TOL_MS),
                   None)
        if end is not None:
            self._seal(end)
        else:
            self._cand_key, self._cand_at = None, None
        self._update_candidate()                    # 后面可能还挂着下一句的句号：从现在起计时

    def _seal_held(self) -> None:
        """挂着的「数字.」等满 `stable_s` 还是最后一个 final token、后面也没 non-final → 当句末封。"""
        if self._hold_at is None or self._clock() - self._hold_at < self._stable_s:
            return
        self._hold_at = None
        if self._final and not self._nonfinal and _decimal_dot(self._final, len(self._final) - 1) is None:
            self._seal(self._final[-1])

    def _seal(self, end: Tok) -> None:
        """封出「到 `end` 这个句末 token 为止」的那一句（final 尾巴 + non-final），水位线推到它的 end_ms。"""
        toks = [t for t in self._final + self._nonfinal if t.end_ms <= end.end_ms]
        if toks:
            self._sentences.append(Sealed(
                "".join(t.text for t in toks),
                min(t.start_ms for t in toks) / 1000.0,
                max(t.end_ms for t in toks) / 1000.0, _sent_lang(toks), _sent_speaker(toks)))
        self._wm_ms = max(self._wm_ms, end.end_ms)
        self._final = [t for t in self._final if t.end_ms > self._wm_ms]
        self._nonfinal = [t for t in self._nonfinal if t.end_ms > self._wm_ms]
        self._cand_key, self._cand_at = None, None
        self._hold_at = None


# ══════════════════════════════════════════════════════════════════════
# 第二层：传输
# ══════════════════════════════════════════════════════════════════════

# ── 生产量具（纯函数）──

def no_token_stalled(now: float, *, proc_ms: float, tok_ms: float, sent: int,
                     loud_at: float, since: float | None, since_seq: int, seq: int,
                     no_token_s: float, hold_s: float,
                     loud_window_s: float = NO_TOKEN_LOUD_WINDOW_S) -> bool:
    """「有连接、有进度、**没有词**」的完整判据 —— `reason()` 与 `output_stalled()` 共用。

    ⭐ 3.11.1：三条老判据（timeout / backlog / total=0）都会被空进度消息骗过。
    这里要求：服务端处理进度比最近一条 token 至少多 `no_token_s` 秒、近期有信号
    （静音课堂里没有 token 是正常的）、且这个状态持续 `hold_s` 秒、期间还有**新读数**。

    ⚠️ 闸门（`output_stalled`）必须用同一口径：只看单次快照会比 stale 判据早
       `hold_s` 秒放行本地，Soniox hold 窗口内恢复出词时又关掉 → 两份草稿/定稿上屏
       （OCR 第二轮第 2 条）。
    """
    return bool(proc_ms > 0 and sent > 0
                and proc_ms - tok_ms > no_token_s * 1000.0
                and now - loud_at <= loud_window_s
                and since is not None and now - since >= hold_s
                and seq > since_seq)


def seal_latency_s(now: float, audio_t0: float | None, end_s: float) -> float | None:
    """封口延迟（秒）= 上移墙钟 − 句尾的音频时刻 —— 与离线评估「句号词尾→上移」同口径。

    实时推流下「音频时刻 + 推流滞后 ≈ 墙钟」，所以它量的是**用户多等的那段**：
    Soniox 处理 + P_stable(0.3 s) + 轮询粒度 + 网络。`audio_t0` 没设（还没喂过音频）→ `None`。
    负数钳到 0（丢块 / 时钟抖动会让它略小于 0 —— 0 表示「没多等」）。
    """
    if audio_t0 is None:
        return None
    return max(0.0, (float(now) - float(audio_t0)) - float(end_s))


def _pcts(vals: Iterable[float]) -> dict | None:
    """一串数 → `{"p50", "p90", "n"}`；**空表 → None**（"没采到"与"延迟为 0"要分得开，
    同 `testmode.pcts` 的口径）。"""
    xs = list(vals)
    if not xs:
        return None
    a = np.asarray(xs, dtype=float)
    return {"p50": round(float(np.percentile(a, 50)), 1),
            "p90": round(float(np.percentile(a, 90)), 1),
            "n": int(a.size)}

# ── context 组装（纯函数；config 消息与它的记账都从这儿出）──
#
# ⚠️ 官方口径（context 页，2026-10-17 核对）：terms + general + text **合起来**
#    8 000 token ≈ 10 000 字符，超了回 `invalid_request` = 整节课退回本地。
#    但那只当**兜底**：平时按 TERMS_MAX 条的小目标走（context 越大越可能拖慢
#    转录，官方没给大小-延迟曲线 —— 先小后大，拿真课数据调）。

#: 课号前缀 → 领域（`general.domain`）。认不出的前缀**不发这个键** —— 猜错领域比不给更坏。
_DOMAINS = {
    "ECON": "economics", "SOC": "sociology", "COMP": "computer science",
    "CS": "computer science", "MATH": "mathematics", "STAT": "statistics",
    "PHIL": "philosophy", "PSY": "psychology", "FIN": "finance",
    "ACC": "accounting", "LAW": "law", "GEOG": "geography", "HIST": "history",
}


def _domain_of(title: str) -> str:
    """课名开头形如 `ECON10730 …` → `"economics"`；认不出返回 `""`。"""
    m = re.match(r"\s*([A-Za-z]{2,})\s*\d", title or "")
    return _DOMAINS.get(m.group(1).upper(), "") if m else ""


def general_pairs(title: str) -> list[tuple[str, str]]:
    """课程标题 → 官方 `general` 模板的键值对（≤ `GENERAL_KEYS_MAX` 个短键值）。

    模板（官方 context 页 §Tips / §Experimental，2026-10-17 核对）：
    `topic`（课名）/ `domain`（由课号前缀认，认不出不发）/ `setting` / `language`。
    **没有标题 → 空表**（不凭空发明上下文）。
    """
    t = (title or "").strip()
    if not t:
        return []
    out = [("topic", t)]
    d = _domain_of(t)
    if d:
        out.append(("domain", d))
    out.extend([("setting", "university lecture"), ("language", "English")])
    return out[:GENERAL_KEYS_MAX]


def build_context(terms: Iterable[str], title: str = "", text: str = "",
                  *, budget: int = CONTEXT_CHAR_BUDGET,
                  terms_max: int = TERMS_MAX) -> tuple[dict, dict]:
    """组装 Soniox `context` 消息 + 记账。**纯函数** —— 判据直接喂它。

    优先序（预算/条数不够时先保前面的）：general（领域先验）→ terms（**按给定顺序**
    取前 `terms_max` 条 —— 撞上限时先保排在前的）→ text（截到剩余额度，`CONTEXT_TEXT_MAX` 封顶）。

    预算按**序列化后的字符数**算（官方 8 000 token ≈ 10 000 字符；默认 9 000 留余量），
    三个段落**合起来**不许超。返回 `(ctx, stats)`；`ctx` 空 dict = 不带 context 键。
    `stats` 键：`terms_n` / `terms_dropped`（**不进 context 的条数 —— 必须记账，不许静默**）/
    `terms_chars` / `general_n` / `text_chars`。
    """
    ctx: dict = {}
    stats = {"terms_n": 0, "terms_dropped": 0, "terms_chars": 0,
             "general_n": 0, "text_chars": 0}
    pairs = general_pairs(title)
    if pairs:
        ctx["general"] = [{"key": k, "value": str(v)[:GENERAL_VALUE_MAX]}
                          for k, v in pairs[:GENERAL_KEYS_MAX]]
        stats["general_n"] = len(ctx["general"])
    used = len(json.dumps(ctx, ensure_ascii=False)) if ctx else 2
    room = max(0, budget - used - _CONTEXT_SERIAL_MARGIN)
    all_terms = [str(t).strip() for t in terms if str(t).strip()]
    kept: list[str] = []
    for i, t in enumerate(all_terms):
        if i >= max(0, int(terms_max)):
            stats["terms_dropped"] += len(all_terms) - i
            break
        if len(t) > TERM_MAX_CHARS:
            stats["terms_dropped"] += 1        # 手抄的长句不是术语：跳过、记账、继续
            continue
        if len(t) + 4 > room:
            stats["terms_dropped"] += len(all_terms) - i
            break
        room -= len(t) + 4
        kept.append(t)
    if kept:
        ctx["terms"] = kept
        stats["terms_n"] = len(kept)
        stats["terms_chars"] = sum(len(t) for t in kept)
    txt = (text or "").strip()
    if txt:
        cap = min(CONTEXT_TEXT_MAX, max(0, room - 12))    # `, "text": ""` 的骨架
        cut = txt[:cap]
        if cut:
            ctx["text"] = cut
            stats["text_chars"] = len(cut)
    # 兜底：转义字符（引号等）让保守估计漏了 → 从尾部继续丢术语（照旧记账）。
    while ctx.get("terms") and len(json.dumps(ctx, ensure_ascii=False)) > budget:
        ctx["terms"].pop()
        stats["terms_n"] -= 1
        stats["terms_dropped"] += 1
    if not ctx.get("terms"):
        ctx.pop("terms", None)
    return ctx, stats


class _KeyClient:
    """领 key 的 HTTP 客户端（注入接缝：判据里换成假 Worker / 固定响应）。

    ⚠️ 只在控制线程里调（`request_key` 的单调用方）；连接池随进程活，不显式关
    （与 `final_asr._client` 同规矩：一个进程一条连接池）。
    """

    def __init__(self, timeout: float = KEY_TIMEOUT_S, region: str = "") -> None:
        self._timeout = timeout
        self._region = str(region or "").strip().lower()
        self._client = None

    def request_key(self, passcode: str) -> dict:
        """`{"api_key", "ws_url", "region", "expires_in_seconds", "max_session_s"}`；失败抛 `_KeyError`。

        `region` 非空时随请求发给 Worker（`{"region": …}`）—— 那是**探测后的改道**（`region_route`）；
        空串 = 不给，Worker 按国家表 / 大洲表选默认（老行为逐字不变）。
        """
        import httpx
        if self._client is None:
            self._client = httpx.Client(timeout=self._timeout)
        r = self._client.post(endpoint(),
                              headers={"Authorization": f"Bearer {asr_endpoint.token(passcode)}",
                                       "X-ClassLive-Install": final_asr.install_id(),
                                       "X-ClassLive-Version": asr_endpoint.version_header()},
                              json={"region": self._region} if self._region else {})
        js = None
        try:
            js = r.json()
        except ValueError:
            pass
        if r.status_code != 200 or not isinstance(js, dict) or not js.get("api_key"):
            raise _KeyError(r.status_code, js)
        return js


class _KeyError(Exception):
    """领 key 失败。`status` = HTTP 状态码（0 = 网络异常）。"""

    def __init__(self, status: int, body=None) -> None:
        super().__init__(f"key http {status}")
        self.status = status
        self.body = body


#: 致命 `error_type`（拿到就别再连了）。名字取自官方错误目录
#: https://soniox.com/docs/api-reference/errors.mdx（2026-10-17 核对）：401 / 402 / 403 / 400 / 413 这几类
#: 重连只会再烧一把 key 再收到同一个错。数字串保留给「只给了 error_code」的情况。
FATAL_ERROR_TYPES = frozenset({
    "unauthenticated", "permission_denied",
    "organization_balance_exhausted", "organization_monthly_budget_exhausted",
    "project_monthly_budget_exhausted", "temp_api_key_session_expired",
    "invalid_request", "model_not_available", "max_duration_reached",
    "max_audio_duration_reached",
    "400", "401", "402", "403", "413",
})


def classify_error(error_type: str) -> str:
    """`error_type` → `"fatal"` / `"retry"`。只看 error_type（稳定），不看 message。"""
    et = (error_type or "").strip().lower()
    if not et:
        return "retry"
    if et in FATAL_ERROR_TYPES:
        return "fatal"
    return "retry"


def _key_reason(e: Exception) -> str:
    """领 key / 建连失败 → 退回原因（给用户看的那几个桶）。"""
    st = e.status if isinstance(e, _KeyError) else 0
    if st in (401, 403):
        return "key_rejected"
    if st == 429:
        return "quota"
    if st == 503:
        return "not_configured"
    return "network"


class StreamASR:
    """传输层：`feed()` 音频进、`draft_text()` / `on_sealed` 出、`alive()` 报状态。

    参数（都能注入，判据里不碰真网络）：
    - `passcode`: `cl-…` 通行码；空串 = 一开始就退回（没通行码）。
    - `terms` / `general`: 课程术语（`context.terms`）与课名（`context.general`）。
      ⚠️ `terms` 的**顺序就是优先级**（本课词在前）—— 超 `terms_max` / 预算时先保前面的。
    - `context_text`: 课件大纲摘要（`context.text`，可选；受同一预算约束，截断到剩余额度）。
    - `terms_max`: 平时进 context 的条数目标（见模块常量 `TERMS_MAX`）。
    - `on_sealed`: `Callable[[Sealed], None]`，收线程**锁外**调（调用方只该入队）。
    - `clock` / `stable_s`: 透传给 `StreamCore`。
    - `request_key`: 注入的领 key 函数（默认 `_KeyClient`）。
    - `region`: 领 key 时带的 `region=`（`region_route` 探测后的改道；`""` = 不带、Worker 选默认）。
    - `key_timeout_s` / `keepalive_s` / `response_timeout_s` / `backlog_s` /
      `backlog_hold_s` / `zero_proc_timeout_s` / `finish_wait_s` /
      `audio_max_s` / `chunk_s` / `ws_url`: 判据用的小值接缝（生产全用模块常量）。
    """

    ENGINE = ENGINE

    def __init__(self, *, passcode: str, terms: Iterable[str] = (),
                 general: str = "", on_sealed: Callable[[Sealed], None] | None = None,
                 on_endpoint: Callable[[bool], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, stable_s: float = STABLE_S,
                 request_key: Callable[[str], dict] | None = None,
                 key_timeout_s: float = KEY_TIMEOUT_S, keepalive_s: float = KEEPALIVE_S,
                 response_timeout_s: float = RESPONSE_TIMEOUT_S,
                 backlog_s: float = BACKLOG_S, backlog_hold_s: float = BACKLOG_HOLD_S,
                 zero_proc_timeout_s: float = ZERO_PROC_TIMEOUT_S,
                 no_token_s: float = NO_TOKEN_S, no_token_hold_s: float = NO_TOKEN_HOLD_S,
                 finalize_s: float = FINALIZE_S,
                 finish_wait_s: float = FINISH_WAIT_S, audio_max_s: float = QUEUE_MAX_S,
                 chunk_s: float = CHUNK_S, ws_url: str = WS_URL, region: str = "",
                 context_text: str = "", terms_max: int = TERMS_MAX,
                 retry_delays_s: Iterable[float] = RETRY_DELAYS_S,
                 retry_reset_s: float = RETRY_RESET_S, retry_jitter: float = RETRY_JITTER,
                 send_stuck_s: float = SEND_STUCK_S, drop_log: str = DROP_LOG,
                 ping_s: float = PING_S, pong_timeout_s: float = PONG_TIMEOUT_S,
                 resume_window_s: float = RESUME_WINDOW_S,
                 resume_timeout_s: float = RESUME_TIMEOUT_S, outbox_s: float = OUTBOX_S,
                 side_probe: Callable[[str], dict] | None = side_probe,
                 diarize: bool | None = None) -> None:
        self._passcode = (passcode or "").strip()
        #: 说话人分离开没开（`None` = 模块默认 `DIARIZE`）。课上 `set_diarize` 改它 + 换一条流。
        self._diarize = DIARIZE if diarize is None else bool(diarize)
        #: 课上切了说话人分离：当前会话正常收尾（空帧 → 等 final），下一圈立刻按新 config 开流。不算失败。
        self._restart = False
        self._terms = tuple(str(t).strip() for t in terms if str(t).strip())
        self._general = general or ""
        self._context_text = context_text or ""
        #: context 在**构造期**就装好（terms/general/text 到收尾都不变）：
        # 启动日志要能立刻报「进 context 几条 / 截掉几条」（见 `metrics()`）。
        self._ctx, self._ctx_stats = build_context(
            self._terms, self._general, self._context_text, terms_max=terms_max)
        self._on_sealed = on_sealed
        #: ⭐ 3.11：Soniox `<end>`（语义端点）→ `on_endpoint(在两句之间?)`，收线程**锁外**调。
        self._on_endpoint = on_endpoint
        self._ep_n = 0
        self._ep_between = 0
        self._stable_s = float(stable_s)
        self._keepalive_s = float(keepalive_s)
        self._response_timeout_s = float(response_timeout_s)
        self._backlog_s = float(backlog_s)
        self._backlog_hold_s = float(backlog_hold_s)
        self._zero_proc_timeout_s = float(zero_proc_timeout_s)
        self._no_tok_s = float(no_token_s)
        self._no_tok_hold_s = float(no_token_hold_s)
        self._finalize_s = float(finalize_s)
        self._finish_wait_s = float(finish_wait_s)
        self._retry_delays_s = tuple(max(0.0, float(d)) for d in retry_delays_s)
        self._retry_reset_s = float(retry_reset_s)
        self._retry_jitter = max(0.0, float(retry_jitter))
        self._send_stuck_s = float(send_stuck_s)
        #: ⭐ 2026-12-02 流续接（见 `PING_S` 那组常量）。下面这组字段**只有控制线程**读写，
        #:    除非注明「锁内」（收线程也碰）。
        self._ping_s = max(0.05, float(ping_s))
        self._pong_timeout_s = float(pong_timeout_s)
        self._resume_window_s = float(resume_window_s)
        self._resume_timeout_s = float(resume_timeout_s)
        #: 已发、还没被 pong 确认的编号消息 `(n, data)`（config / 音频 / keepalive / finalize / 收尾空帧；
        #: ping 不编号）。满了丢最旧 —— 丢了没确认的就续不了，`_replay_ok` 会判出来走新流。
        self._outbox: "collections.deque[tuple[int, object]]" = collections.deque()
        self._outbox_max = max(64, int(float(outbox_s) / max(1e-3, float(chunk_s))) + 64)
        self._msg_n = 0                             # 最近一个编号（同一条流续接多少次都接着数）
        self._pings: dict[int, tuple[float, int]] = {}   # 没回的 ping：id -> (发出时刻, 当时的 _msg_n)
        self._ping_id = 0
        self._last_ping = 0.0
        self._carry = np.empty(0, dtype="<i2")      # 不满一块的尾巴（跨续接保留，时间轴才对得上）
        self._next_pos: int | None = None           # 下一块应从流的第几个样本开始（续接后补洞用）
        self._pad_gaps = False
        #: 锁内：服务端给的续接凭证 + **开这条流的那把 key**；`""` = 这条流续不了。
        self._rc_token = ""
        self._rc_url = ""
        self._rc_key = ""
        self._last_seq = 0                          # 锁内：最后一条**已入队**响应的 seq
        self._stream_live = False                   # 锁内：收到过 `reconnect` 消息（才开始 ping / 算 pong）
        self._ws_gen = 0                            # 锁内：当前连接的代号；旧连接的收线程据此闭嘴
        self._resumes = 0                           # 续接成功次数
        self._resume_fail = 0                       # 续接放弃次数（被拒 / 超窗 / 缓冲有洞）
        self._resume_tries = 0                      # 续接建连尝试次数
        self._resume_s = 0.0                        # 续接累计耗时（从判断线到补发完）
        #: 正在 `ws.send` 里的起始时刻（`None` = 没在发）。看门狗线程读，只有发送线程写。
        self._send_since: float | None = None
        #: ⭐ 逐会话记录（P3）：每个会话结束记一条，进 `metrics()["sessions"]`。
        #: 以前只留最后一次的 close code，4 次重连各自为什么掉、跑了多久全不知道。
        self._sess_log: list[dict] = []
        #: ⭐ 2026-11-16 断线探针：**这一个**连接的现场（`wall` / `peer` / `rtt_ms` / `side0` / `side` …）。
        #: 会话结束时**就是**那条 `sessions[]` 记录本身（不是拷贝）—— 旁路探针晚到的结果照样落进去。
        #: 只在 `self._lock` 下读写。`None` = 关掉旁路探针（判据默认关，生产默认开）。
        self._side_probe = side_probe
        self._sp: dict = {}
        self._sp_host = ""
        self._side_fired = False
        #: 掉线一行话的模板（`""` = 不往 stdout 打）。见 `DROP_LOG` 的 why。
        self._drop_log = drop_log
        self._t_start = time.monotonic()
        self._chunk_s = float(chunk_s)
        self._ws_url = ws_url
        self._max_chunks = max(1, int(float(audio_max_s) / self._chunk_s))
        self._key = request_key or _KeyClient(timeout=key_timeout_s, region=region).request_key

        self._lock = threading.Lock()               # 保护 core / 状态字段
        self._clock = clock
        self._core = StreamCore(clock=clock, stable_s=stable_s)
        #: ⚠️ **真的有界**（`maxsize`）：满了 `put_nowait` 抛 `Full` → 丢最旧。
        #    手写「先看 qsize 再 put」不是判据（多线程下照涨），真踩过：队列永远不满、从不丢。
        #: 元素 = `(这块第一个样本在本流里的位置, pcm)`：重连后要知道新会话的 0 ms 对应流里哪一刻。
        self._audio: "queue.Queue[tuple[int, bytes]]" = queue.Queue(maxsize=self._max_chunks)
        #: 本次会话的时间偏移（毫秒）：Soniox 每条连接的 token 时间都从 0 起，
        #: 加上「这条连接发出的第一块音频在流里的位置」才是流时间。`None` = 这条连接还没发过音频。
        #: ⚠️ 不加的话重连后新 token 全落在水位线之前被当旧词丢掉 → 整节课不再封口、
        #:    `alive()` 却还是真（本地也不接手）—— 2026-10-18 合并检查抓到。
        self._sess_off_ms: int | None = None
        #: 本次会话**已经发出去**的样本数 —— 判「服务端落后多少」的被减数。
        #: ⚠️ 与 `total_audio_proc_ms` 一样都是**会话相对**口径（重连后从 0 起）；
        #:    不要拿 `_sess_off_ms` 加绝对时刻再相减（差值会抵消，守卫却会被骗）。
        self._sent_samples = 0
        #: 最近一条消息里的 `total_audio_proc_ms`（会话相对毫秒）。
        #: `-1` = 还没收到（0 是**合法值**：刚开流时服务端确实处理到 0 ms）。
        self._proc_rel_ms = -1.0
        #: 收到那条进度消息的**同一刻**已经发出去多少毫秒音频。用这个跟
        #: `_proc_rel_ms` 相减，才是「消息到达时服务端落后多少」—— 不能拿
        #: 现在的 `_sent_samples` 去减旧消息，否则消息间隔（~1.5 s）会被算成落后。
        self._proc_sent_ms = 0.0
        self._last_msg_at = 0.0
        self._msg_gap_max = 0.0
        #: ⭐ 3.11：`msg_gap_max_s` 实为「客户端排空间隔」（`_drain_events` 两次调用之间
        #: 隔着多久），不是服务端消息间隔。另记一份**只算排空调用**的间隔（同一口径，
        #: 名字说人话）：`drain_gap_max_s`。两次都发，看板读新键。
        self._last_drain_at = 0.0
        self._drain_gap_max = 0.0
        #: 带 `total_audio_proc_ms` 的消息序号 / 起计那条的序号。hold 必须等到**新读数**
        #: 仍落后才动作 —— 只拿一条冻结读数等时间过去，会把「服务端已追平但下一条消息
        #: 还没到」误判成持续落后（OCR 2026-10-21 第 3 条）。
        self._proc_seq = 0
        self._backlog_seq = 0
        self._backlog_since: float | None = None
        self._backlog_max_s = 0.0
        #: `total_audio_proc_ms` 一直为 0 的起计时刻（`None` = 没在 0 上卡住）。
        self._zero_proc_since: float | None = None
        #: 起计时那条消息的序号；兜底也必须等到**新读数**仍为 0，
        #: 否则后续缺 `total` 字段的消息会让 0 冻结、15s 后误判（OCR 第三轮第 1 条）。
        self._zero_proc_seq = 0
        #: ⭐ 3.11.1：**最近一条 token 的 `end_ms`（会话相对）**。与
        #: `total_audio_proc_ms` 相减 = 服务端「处理到哪儿」与「出词到哪儿」的差。
        #: 空进度消息不更新它 —— 这正是「有连接无出词」能被抓住的原因。
        self._last_tok_ms = 0
        #: 无 token 起计时刻 / 起计那条进度消息的序号（要等到新读数仍无 token）。
        self._no_tok_since: float | None = None
        self._no_tok_seq = 0
        #: 本课最大「处理进度 − 出词进度」（毫秒），进报告当诊断。
        self._tok_lag_max_ms = 0.0
        #: 最近一次发出**有信号**音频的墙钟时刻（静音课堂里本来就没 token）。
        self._loud_at = 0.0
        #: 最近一次发 `{"type":"finalize"}` 的墙钟时刻（每会话重置）。
        self._fin_at = 0.0
        #: 这次重连要不要「跳到实时」（丢弃积压音频）。timeout / stale 置位；
        #: 普通断线不清，按原样续传（10 s 队列内的短缺口不丢内容）。
        self._skip_next = False
        self._skipped_s = 0.0
        self._sess_n = 0
        self._reconnects = 0
        #: ⭐ 3.11：`_reconnects` 只数**握手成功**的新会话（11-03 66 次连接全失败时它仍是 0）。
        #: 这三个是它的分母/分子补丁：
        #:   `_connect_attempts` = 每次 `_session()` 进来就 +1（含领 key / 握手失败）；
        #:   `_failed_sessions`  = 会话结束了但带着死因（`why` 非空）；
        #:   `_last_sess`        = 最近一条会话记录（不受 `SESS_LOG_MAX` 截断影响）。
        self._connect_attempts = 0
        self._failed_sessions = 0
        self._last_sess: dict = {}
        self._events: "queue.Queue[tuple]" = queue.Queue()
        self._dropped = 0
        self._dropped_samples = 0                   # 队列满丢掉的样本数（算 dropped_s 用）
        #: `(会话序号, 分钟)` -> `[块数, 样本数]`。为什么要分窗：只有总量时
        #: 「596 s 丢在哪一段」永远只能猜（2026-10-29 中国用户那节课）。
        self._drop_buckets: dict = {}
        self._samples = 0                           # 采到的样本总数（含丢掉的）
        #: ⭐ 3.10 生产量具：第一块音频的墙钟（封口延迟的零点，见 `seal_latency_s`）。
        self._audio_t0: float | None = None
        #: ⭐ 3.10：从 `_fire` 出去的封口句数 + 每句的上移延迟（秒）。收尾 `metrics()` 用。
        self._sealed_n = 0
        self._seal_lat: list[float] = []
        self._marks: list[tuple[int, int]] = []     # (段首累计样本, 段号)
        self._seg = 0
        self._alive = False
        self._stopped = False
        self._finished = False
        self._fatal = False
        #: ⭐ 3.11：v6 不可用（`model_not_available`）→ 下次连接换 `MODEL_FALLBACK`。
        #:    只试一次（`_v5_tried`）：v5 也说不支持 = 服务端整体不可用，退回本地。
        self._force_v5 = False
        self._v5_tried = False
        self._reason = ""
        #: ⭐ 3.10.1：退回原因是 `error` / `network` 时的**异常类型 + 一句话**（只进报告，
        #: 不上屏）。那次 `websockets` 没装上，报告里只有一个 `error`，猜了半天。
        self._detail = ""
        #: 掉线期间（上一个会话断了 → 新会话出词前）的累计秒数，进 `metrics()["down_s"]`。
        self._down_since: float | None = None
        self._down_s = 0.0
        self._manual = False                        # `force_local()` 关的（退回原因记 manual）
        #: ⭐ 2026-11-30 合盖暂停（`pause` / `resume`）：暂停期间不连 Soniox、不领 key —— 不花钱。
        self._paused = False
        self._pauses = 0
        self._pending = ""                          # 上次会话的死因（重连时先清、判死时先看）
        self._thread = threading.Thread(target=self._run, name="stream-asr", daemon=True)
        self._thread.start()

    # ---- 对外（调用方接口）

    def alive(self) -> bool:
        """Soniox 现在是不是在出词（建连完成、还没退回）。"""
        with self._lock:
            return self._alive and not self._finished and not self._stopped

    def reason(self) -> str:
        """退回原因（`""` = 还没退回）。"""
        with self._lock:
            return self._reason

    def output_stalled(self) -> bool:
        """连接还活着，但**已经很久没有新 token**（本地兜底该接手）。

        ⭐ 3.11.1：`alive()` 只表示握手成功 —— 「有连接无出词」时它仍为真，
        `stream_gate.allow_local()` 就一直是假，本地草稿/定稿整条被闸住。
        这里只回答「现在这个状态是不是该让本地接手」，不改 `alive()` 的语义。
        """
        with self._lock:
            if not (self._alive and not self._finished and not self._stopped):
                return False
            proc, tok = self._proc_rel_ms, self._last_tok_ms
            sent = self._sent_samples
            loud_at = self._loud_at
            since, since_seq, seq = self._no_tok_since, self._no_tok_seq, self._proc_seq
        # ⚠️ 和 `reason()` 共用同一份判据：只看单次快照会让闸门比 stale 早 5 s
        #    打开，Soniox 在 hold 窗口内恢复出词时又关掉 → 两份草稿/定稿都可能上屏
        #    （OCR 第二轮第 2 条）。
        return no_token_stalled(
            time.monotonic(), proc_ms=proc, tok_ms=tok, sent=sent, loud_at=loud_at,
            since=since, since_seq=since_seq, seq=seq,
            no_token_s=self._no_tok_s, hold_s=self._no_tok_hold_s)

    def notice_text(self) -> str:
        """给人看的一行（`reason()` 的文案）；**没退回时是空串**（别报假警）。"""
        return notice_for(self.reason()) if self.reason() else ""

    def metrics(self) -> dict:
        """这一节课的只读快照（启动日志与收尾报告共用）。**随时可调、永不抛**。

        形状 = 收尾报告里的 `stream` 块（`.live.jsonl` 的 summary 行 / testmode 的
        `blocks.stream`）：`engine` / `model` / `model_fallback`（v6→v5 回退过 = True）/
        `fallback_reason`（`""` = 没退回）/ `sealed_n`
        （从 `_fire` 出去的封口句数）/ `endpoints_n`、`endpoints_between_n`（语义端点总数 /
        落在两句之间的数量）/ `seal_latency_s`（`{p50, p90, n}`，秒；`None` = 一句
        都没封）/ `reconnects` / `skipped_s` / `backlog_max_s` / `msg_gap_max_s` /
        `down_s` / `dropped_chunks` / `dropped_s` / `terms_n` / `terms_dropped`。
        ⭐ 3.11 追加（除 `fallback_detail` 改名外，旧键都照发）：`connect_attempts` /
        `connections` / `failed_sessions` / `final_session`（重连的分母与最后一节）、
        `reconnect_downtime_s`（= `down_s` 的新名字）、`drain_gap_max_s`
        （`msg_gap_max_s` 的实际口径）、`last_close_detail`（原 `fallback_detail`）。
        ⚠️ 只记**事实** —— 指标怎么算归读的人（`scripts/class_report.py`）。
        """
        with self._lock:
            n = self._sealed_n
            lat = list(self._seal_lat)
            reason = self._reason
            detail = self._detail
            reconnects = self._reconnects
            pauses = self._pauses
            skipped_s = self._skipped_s
            backlog_max_s = self._backlog_max_s
            msg_gap_max_s = self._msg_gap_max
            dropped = self._dropped
            dropped_samples = self._dropped_samples
            buckets = dict(self._drop_buckets)
            # ⚠️ 掉线段必须在 `stop()` / `_finish()` 收口；这里再判一次 stopped/finished ——
            #    收口之前就查报告的路径（probe）拿到的是**冻结值**，不是无限涨的数
            #    （11-03 报告里 `down_s` 在下课后还在涨，就是这条）。
            down_s = self._down_s
            if (self._down_since is not None and not self._stopped
                    and not self._finished):
                down_s += time.monotonic() - self._down_since
            # ⚠️ 记录里的 side0 / side 是旁路线程写进来的嵌套 dict：拷两层，别把活对象交出去
            sessions = [{k: (dict(v) if isinstance(v, dict) else v) for k, v in x.items()}
                        for x in self._sess_log]
            last_sess = {k: (dict(v) if isinstance(v, dict) else v) for k, v in self._last_sess.items()}
            connect_attempts = self._connect_attempts
            failed_sessions = self._failed_sessions
            connections = self._sess_n
            drain_gap_max_s = self._drain_gap_max
            #: ⭐ 3.11.1：服务端「处理到哪」与「出词到哪」的最大差（秒）。
            #: 这个数大、`reconnects` 又是 0 → 出现过「有连接无出词」但没被重连救掉。
            tok_lag_max_s = self._tok_lag_max_ms / 1000.0
            # ⭐ 3.11：模型名也在锁内取快照（v5 回退可能发生在读报告的同时）。
            model_name = MODEL_FALLBACK if self._force_v5 else MODEL
            model_fb = bool(self._force_v5)
            ep_n = self._ep_n
            ep_between = self._ep_between
            resume = {"resumes": self._resumes, "resume_fail": self._resume_fail,
                      "resume_tries": self._resume_tries, "resume_s": round(self._resume_s, 1)}
        st = self._ctx_stats
        return {"engine": ENGINE,
                #: ⭐ 3.10.6：模型名 —— 报告要能分清 v5 / v6（换模型前后对比用）。
                #: ⭐ 3.11：回退过就是 v5（`model_fallback=True`，别把回退藏起来）。
                "model": model_name,
                "model_fallback": model_fb,
                "fallback_reason": reason,
                #: ⭐ 3.11：`fallback_detail` 直接改名 —— 它记的是**最近一次断线的异常**，
                #:    不是「已退回本地」的证据（没退回时也常有值）。旧报告仍叫旧名，
                #:    看板做 `last_close_detail or fallback_detail` 双读。
                "last_close_detail": detail,
                "sealed_n": n,
                "seal_latency_s": _pcts(lat),
                #: ⭐ 3.11：Soniox 语义端点（`<end>`）总数 / 其中落在两句之间的数量。
                #:    后者 ≈ 「本来是一句、被端点切开」的可测量代理；v5/v6 对比就看这一对。
                "endpoints_n": int(ep_n),
                "endpoints_between_n": int(ep_between),
                #: ⭐ 2026-10-21：卡顿/断流的可观测性（报告里直接看得到）
                "reconnects": int(reconnects),
                #: ⭐ 3.11：重连的三个分母/分子 —— 旧键照发（一个版本的新旧并存）。
                #: `reconnects` 只数**握手成功**的新会话；整节连不上时它是 0。
                "connect_attempts": int(connect_attempts),
                "connections": int(connections),
                "failed_sessions": int(failed_sessions),
                #: ⭐ 2026-11-30：合盖暂停了几次（暂停结束的会话 `why="paused"`，不算失败）。
                "pauses": int(pauses),
                #: 最近一条会话记录（`why` = 怎么结束的）。`SESS_LOG_MAX` 只截 `sessions[]`，
                #: 截断后仍要知道**最后一节**是怎么死的。
                "final_session": last_sess or None,
                "down_s": round(float(down_s), 1),      # 掉线期间 Soniox 没出词的累计秒数
                #: ⭐ 3.11：同一口径的新名字（`down_s` 语义没变；旧键至少留一个版本）。
                "reconnect_downtime_s": round(float(down_s), 1),
                "skipped_s": round(float(skipped_s), 1),
                "backlog_max_s": round(float(backlog_max_s), 1),
                "token_lag_max_s": round(float(tok_lag_max_s), 1),
                "msg_gap_max_s": round(float(msg_gap_max_s), 2),
                #: ⭐ 3.11：`msg_gap_max_s` 的实际口径（客户端排空间隔）—— 另给一个明确名字。
                "drain_gap_max_s": round(float(drain_gap_max_s), 2),
                "dropped_chunks": int(dropped),
                "dropped_s": round(float(dropped_samples) / float(SR), 1),
                #: ⭐ 2026-11-02：丢在哪一段。`sess`=第几次连接，`at`=开课第几秒起的这一分钟。
                "dropped_windows": sorted(
                    ({"sess": k[0], "at": k[1] * 60, "chunks": v[0],
                      "s": round(float(v[1]) / float(SR), 1)}
                     for k, v in buckets.items()),
                    key=lambda d: (d["sess"], d["at"])),
                #: ⭐ 2026-12-02 流续接：接回同一条流几次 / 放弃几次（放弃 = 走了开新流）/
                #:    建连试了几次 / 从判断线到补发完一共花了几秒。`reconnects` 只数开新流。
                **resume,
                "terms_n": int(st.get("terms_n") or 0),
                "terms_dropped": int(st.get("terms_dropped") or 0),
                #: 每个会话一条：`at` 开始于第几秒 / `ran_s` 跑了多久 / `why` 怎么结束的 / `detail` close code 等
                #: ⭐ 11-16 断线探针另加 wall / peer / lan / sent_s / msg_age_s / proc_lag_s / stuck_s / rtt_ms /
                #:    rtt_max_ms / side0 / side / side_why（字段与判读表在 HANDBOOK §6.0）
                "sessions": sessions}

    def _close_down_segment(self) -> None:
        """把当前这一段「Soniox 没出词」的时间累加进 `_down_s` 并收口（幂等）。

        ⚠️ 三处必须调：① 新一段退避开始前（**连续失败不许把上一段丢掉** —— 原来直接
        覆盖 `_down_since`）；② 建连成功（`_alive` 置真）；③ `stop()` / `_finish()`
        （否则下课后 `metrics()` 还在把「现在 - 上次断线」算进去，见 11-03 报告）。
        调用方负责持锁（本文件三处都在 `with self._lock` 里）。
        """
        if self._down_since is not None:
            self._down_s += max(0.0, time.monotonic() - self._down_since)
            self._down_since = None

    def feed(self, samples) -> None:
        """音频回调：float32 样本 → 有界队列。**绝不阻塞**，满了丢最旧。"""
        try:
            arr = np.asarray(samples, dtype="float32")
            n = int(arr.size)
            if n == 0:
                return
            pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
            with self._lock:
                start = self._samples
                self._samples += n
                now = self._clock()
                if self._audio_t0 is None:
                    self._audio_t0 = now             # ⭐ 3.10：封口延迟的零点
                else:
                    # ⭐ 2026-11-30：音频断过（合盖后 dark wake 进程在跑、麦克风没送块；设备切换）→
                    #    墙钟比音频多走的那段会**永久**加到之后每一句的封口延迟上（11-26 实测 p90 247 s，
                    #    p50 0.6 s）。块本该按实时到达，晚到超过 REANCHOR_S 就把零点挪过去。
                    late = now - (self._audio_t0 + start / SR)
                    if late > REANCHOR_S:
                        self._audio_t0 += late
            item = (start, pcm)
            try:
                self._audio.put_nowait(item)
            except queue.Full:
                # 先腾一格（可能消费者刚好取走了最后一块），再试着把新块放进去。
                # ⚠️ 记账按**真正没进队的那一块**：消费者取空时新块其实放得下，
                #    不能只加 `_dropped` 却漏 `_dropped_samples`（OCR 第三轮第 2 条）。
                old = None
                try:
                    old = self._audio.get_nowait()
                except queue.Empty:
                    pass                                    # 消费者刚好取走了最后一块
                dropped_item = None
                try:
                    self._audio.put_nowait(item)
                except queue.Full:
                    dropped_item = item
                else:
                    if old is not None:
                        dropped_item = old
                if dropped_item is not None:
                    with self._lock:
                        self._dropped += 1
                        self._dropped_samples += len(dropped_item[1]) // 2
                        self._note_drop_locked(len(dropped_item[1]) // 2)
        except Exception:                           # noqa: BLE001
            pass                                    # 音频回调永不抛（仓库雷区）

    def _note_drop_locked(self, samples: int) -> None:
        """丢包按「当前连接 × 分钟」归桶。**调用方已持 `self._lock`；绝不抛。**

        ⚠️ 为什么不记每一条：一次卡顿能丢几千块（10-29 实测 5960 块），逐条记会把
           报告撑爆。按分钟归桶已经够回答「丢在哪一段」。
        """
        try:
            t = time.monotonic() - self._t_start
            key = (len(self._sess_log), int(t // 60))
            b = self._drop_buckets.get(key)
            if b is None:
                if len(self._drop_buckets) >= DROP_WINDOW_MAX:
                    b = self._drop_buckets.setdefault((len(self._sess_log), -1), [0, 0])
                else:
                    b = self._drop_buckets[key] = [0, 0]
            b[0] += 1
            b[1] += samples
        except Exception:                           # noqa: BLE001  音频回调里，绝不抛
            pass

    def dropped(self) -> int:
        """因为队列满被丢掉的块数（诊断用）。"""
        with self._lock:
            return self._dropped

    def cum_samples(self) -> int:
        """采到的样本总数（含丢掉的）—— 调用方拿它算 `buf_s` / 音频时刻。"""
        with self._lock:
            return self._samples

    def sentence_wall_t0(self, end_s: float) -> float | None:
        """封口句「句尾音频」对应的**墙钟**（`_clock()` 同源）。

        `main` 用它填 `tr_latency.done(seg_t0=…)`：Soniox 的段号是跳的，
        `seg_ended_at[seg]` 在 Soniox 模式下指不到那一句（10-20 只有 179/1191 句有值，
        且起点是本地 VAD 段尾，不是这句的句尾）。用句尾音频 + 首块音频墙钟才是
        用户真正等的时间。`_audio_t0` 没设（还没喂过音频）→ None。
        """
        with self._lock:
            t0 = self._audio_t0
        return None if t0 is None else float(t0) + float(end_s)

    def mark_segment(self) -> int:
        """新 VAD 段开始：记下「现在」在流里的样本位置，返回段号。

        封口句的 `end_s` 是**音频时刻**，用 `seg_for_audio(end_s)` 映射回段号。
        （第一阶段只把这两个方法准备好，接线在第二阶段 `main.py`。）
        """
        with self._lock:
            self._seg += 1
            self._marks.append((self._samples, self._seg))
            return self._seg

    def seg_for_audio(self, t_s: float) -> int:
        """音频时刻（秒，相对本流起点）→ 段号。没有 mark 过就返回当前段号。"""
        n = int(max(0.0, float(t_s)) * SR)
        with self._lock:
            seg = 0
            for start, s in self._marks:
                if start <= n:
                    seg = s
                else:
                    break
            return seg or self._seg

    def draft_text(self) -> str:
        """当前未封口那句（D 布局最底那一行）。"""
        with self._lock:
            return self._core.draft_text()

    def unsealed_words(self) -> list[str]:
        """未封口那段的词（语意封口用，见 `StreamCore.unsealed_words`）。"""
        with self._lock:
            return self._core.unsealed_words()

    def seal_through_word(self, k: int, expect: Sequence[str] | None = None) -> bool:
        """语意封口：前 `k+1` 个词当一句送出去（见 `StreamCore.seal_through_word`）。

        和 `_tick` 同一个写法：锁里只改核心，`on_sealed` 回调在锁外发。
        """
        with self._lock:
            ok = self._core.seal_through_word(k, expect)
            sealed = self._core.take_sentences() if ok else []
        for s in sealed:
            self._fire(s, record_lat=False, semantic=True)
        return ok

    def stop(self) -> None:
        """收尾：发空文本帧，最多等 `finish_wait_s` 收 final，再关。可重复调。"""
        with self._lock:
            self._stopped = True
            # ⭐ 3.11：收口掉线段 —— 否则 `metrics()["down_s"]` 在下课后还会继续涨。
            self._close_down_segment()
        # ⚠️ 已经停过也要等：暗号切回本地（`force_local`）的那条后台线程可能还在收尾，
        #    下课这一下直接返回的话，最后半句的 `on_sealed` 会落在 `sealedq` 判空之后（丢句）。
        self._thread.join(timeout=self._finish_wait_s + 2.0)

    def force_local(self) -> None:
        """手动退回本地（暗号「菠萝丁」，`hidden_switch`）：像收尾一样关掉，但原因记 `manual`。

        ⚠️ 会阻塞到收尾完成（最多 `finish_wait_s`）—— 调用方放后台线程（`StreamGate.force_local`）。
        """
        with self._lock:
            if self._stopped or self._finished:
                return
            self._manual = True
        self.stop()

    def diarize(self) -> bool:
        with self._lock:
            return self._diarize

    def set_diarize(self, on: bool) -> bool:
        """课上切说话人分离（菜单栏）。config 只在开流时发 → 正在连着就收掉这条、马上按新 config 再开一条
        （同合盖暂停的收尾路径：半句照样封出去；约 1 s 没字幕）。**不阻塞**。返回值变没变。"""
        on = bool(on)
        with self._lock:
            if on == self._diarize:
                return False
            self._diarize = on
            if not (self._stopped or self._finished or self._paused):
                self._restart = True
            return True

    def pause(self) -> None:
        """合盖（`system_sleep`）：收掉当前会话、**不再重连**，直到 `resume()`。**不阻塞**、可重复调。

        ⭐ 2026-11-30：从前睡眠期间系统短暂醒来（dark wake）就去领 key、重连 Soniox（11-25 那节
        睡 4.3 h 连了 6 次），醒来没人说话又每 66 s 一次 stale 重连。暂停 = 这些一概不发生。
        关连接的活由控制线程做（发收尾空帧、等最后的 final —— 半句话照样封出去）。
        音频照收进有界队列；`resume()` 时**跳到实时**（同 stale 之后的重连：积压的那段交给定稿）。
        """
        with self._lock:
            if self._stopped or self._finished or self._paused:
                return
            self._paused = True
            self._pauses += 1

    def resume(self) -> None:
        """`pause()` 的反面：下一圈立刻重连（不等退避）。没暂停过就什么都不做。"""
        with self._lock:
            if not self._paused:
                return
            self._paused = False
            self._skip_next = True

    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def _wait_unpaused(self) -> bool:
        """暂停中就等着；`stop()` 打断返回 False，没暂停 / 已恢复返回 True。"""
        while True:
            with self._lock:
                if self._stopped:
                    return False
                if not self._paused:
                    return True
            time.sleep(0.1)

    # ---- 控制线程

    def _run(self) -> None:
        reason = "stopped"
        try:
            if not self._passcode:
                reason = "no_passcode"
            else:
                reason = self._attempts()
        except Exception as e:                      # noqa: BLE001
            self._note_detail(e)
            reason = "error"
        finally:
            self._finish(reason)

    def _note_detail(self, e: BaseException) -> None:
        """记下最近一次失败的异常（类型 + 前 120 字）。永不抛。"""
        try:
            with self._lock:
                self._detail = f"{type(e).__name__}: {str(e)[:120]}"
        except Exception:                           # noqa: BLE001
            pass

    def _attempts(self) -> str:
        """连接 → 掉线 → 退避重连，直到预算用完才退回本地。返回退回原因（`""` = 干净停下）。

        ⭐ 2026-10-26 自愈：从前整节课只给**一次**重连（`_retried` 永不还原），第二次掉线就
        永久退回（10-23 ECON10770：12:06 用掉唯一一次，12:31 又被掐 → 后 19 min、38% 的课退回本地）。
        现在按 `RETRY_DELAYS_S` 退避重连，且上一个会话稳定跑过 `RETRY_RESET_S` 就把预算还原。
        致命类（key 被拒 / 余额用完 / 额度）不在可重连之列，照旧立刻退回。

        ⚠️ 判死时先看 `_pending`：会话常常是「先 N 秒无响应、服务端随后关连接」——
        照返回值会记成 `disconnected`，把真正的原因盖掉。
        """
        fails = 0
        while True:
            if not self._wait_unpaused():
                return ""
            t0 = time.monotonic()
            err = self._session()
            ran = time.monotonic() - t0
            retry_v5 = False
            terminal = ""
            paused = False
            with self._lock:
                why = err
                detail = self._detail
                if self._restart and not self._stopped and not self._fatal:
                    # 课上切了说话人分离：同合盖暂停，记一条（`why="diarize"`），不算失败，下一圈立刻重开。
                    self._restart = False
                    why, detail, paused = "diarize", "", True
                elif self._paused and not self._stopped and not self._fatal:
                    # 合盖暂停收掉的会话：照常记一条（`why="paused"`），**不算失败**、不进掉线时长。
                    why, detail, paused = "paused", "", True
                elif self._stopped:
                    # ⭐ 3.11：正常收尾也记一条（`why=""`）—— 否则 `final_session`
                    #    永远是「最后一次**失败**」，把已自愈的旧故障当成下课原因。
                    # ⭐ 断线探针：记录**就是** `_sp` 这个对象（探针晚到的结果也落进来）。
                    sp = self._sp
                    sp.update({"at": round(t0 - self._t_start, 1),
                               "ran_s": round(ran, 1), "why": "", "detail": ""})
                    self._last_sess = sp
                    return ""
                elif self._fatal:
                    # ⭐ 3.11：v6 在这个区没上线 → 换 v5 重连一次（课程不因此退回本地）。
                    #    v5 也失败（或本来就是别的致命类）→ 照旧退回。
                    if self._force_v5 and not self._v5_tried:
                        self._v5_tried = True
                        self._fatal = False
                        retry_v5 = True
                        why = "model_not_available"
                    else:
                        terminal = "error"
                        why = err or "error"
                elif not err:
                    # 收线程死了但会话没报错 —— 也是一节失败的会话，**先记账再退**。
                    terminal = "disconnected"
                    why = "disconnected"
                else:
                    if err == "disconnected" and self._pending:
                        err = why = self._pending
                    else:
                        why = err
                entry = self._sp                    # 同上：同一个对象，不拷贝
                entry.update({"at": round(t0 - self._t_start, 1), "ran_s": round(ran, 1),
                              "why": why, "detail": detail[:40]})
                # ⭐ 3.11：`_last_sess` 不受 `SESS_LOG_MAX` 截断 —— 长课 30 节以后
                #    `sessions[]` 不再追加，但「最后一节怎么死的」仍然要答得出。
                self._last_sess = entry
                if why and not paused:
                    self._failed_sessions += 1
                if len(self._sess_log) < SESS_LOG_MAX:
                    self._sess_log.append(entry)
                n_sess = len(self._sess_log)
            if paused:
                fails = 0                           # 暂停不是故障：退避预算还原
                continue                            # 下一圈开头等 `resume()`
            if retry_v5:
                continue                            # 下一圈 `_config()` 会用 v5
            if terminal:
                # ⚠️ 致命 / 收线程死的会话**已经记进 sessions[] / failed_sessions** 了；
                #    这里只早退（旧行为不出 drop log）。
                return terminal
            if self._drop_log:
                # ⚠️ 锁外打（stdout 可能阻塞；别让它占着状态锁）。
                try:
                    print(self._drop_log.format(
                        ran=f"{ran:.0f}", why=err,
                        detail=f" · {detail[:40]}" if detail else "",
                        n=n_sess), flush=True)
                except Exception:                   # noqa: BLE001
                    pass
            if err not in ("network", "timeout", "disconnected", "stale"):
                return err
            if ran >= self._retry_reset_s:
                fails = 0                           # 上一个会话稳定跑过：预算还原
            if fails >= len(self._retry_delays_s):
                return err
            base = self._retry_delays_s[fails]
            fails += 1
            with self._lock:
                # ⚠️ 先把**正在算的那一段**收口再加新的 —— 连续失败时原来直接覆盖
                #    `_down_since`，前一段的掉线时间就凭空消失了（11-03 那几个 66 次连接）。
                self._close_down_segment()
                self._down_since = time.monotonic()
                if base >= RETRY_SKIP_AFTER_S:
                    self._skip_next = True          # 等这么久，旧音频没必要续传
            # 抖动：同一次故障掐掉的人别同一秒撞回去（AWS Builders' Library：封顶退避 + 抖动）
            delay = base * (1.0 + random.uniform(-self._retry_jitter, self._retry_jitter)) if base > 0 else 0.0
            if delay > 0 and not self._wait(delay):
                return ""

    def _wait(self, seconds: float) -> bool:
        """退避等待；`stop()` 随时打断（返回 False）。"""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            with self._lock:
                if self._stopped:
                    return False
                if self._paused:
                    return True                     # 退避中合盖：别等完再连，去循环开头等恢复
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        with self._lock:
            return not self._stopped

    def _session(self) -> str:
        """一次完整会话。返回 `""`（正常收尾）或失败原因。"""
        # ⭐ 3.11：连接**尝试**数（旧 `reconnects` 只数握手成功后新开的会话）。
        #    ⚠️ `_detail` 每次尝试先清空 —— 上一次的死因（如两个 `close 1006`）会串到
        #    这一次报告里，读的人分不清是哪个会话断的。
        with self._lock:
            self._connect_attempts += 1
            self._detail = ""
            # ⭐ 断线探针：新的一条记录（本地墙钟时刻 —— 判「坏时段」要按当地几点看）。
            self._sp = {"wall": time.strftime("%H:%M:%S")}
            self._side_fired = False
        # ⭐ 3.11 E：每次连接尝试一条宽事件（含领 key / 握手失败）。
        try:
            import telemetry as _tel
            _tel.emit("net.connect", {"attempt": self._connect_attempts}, component="asr")
        except Exception:                           # noqa: BLE001
            pass
        try:
            key = self._key(self._passcode)
        except _KeyError as e:
            return _key_reason(e)
        except Exception as e:                      # noqa: BLE001
            self._note_detail(e)
            return "network"
        ws_url = str(key.get("ws_url") or self._ws_url)

        import ws_compat
        ws_compat.client()                          # 缺 websockets → 照旧在这里抛（致命，不重试）
        try:
            # ⭐ 3.11.5：自己挑路（HTTP 代理 > SOCKS 代理 > 直连）—— 见 `ws_compat.connect`。
            #    从前 `proxy=True` 默认选 SOCKS、缺 python-socks → 开代理的中国用户整节课 0 次连上。
            ws, route = ws_compat.connect(ws_url, additional_headers={
                "Authorization": f"Bearer {key['api_key']}"}, open_timeout=5.0,
                close_timeout=1.0, ping_interval=20.0, legacy=True)
        except Exception as e:                      # noqa: BLE001
            self._note_detail(e)
            tried = str(getattr(e, "ws_route", "") or "")
            if tried:
                with self._lock:
                    self._sp["route"] = tried
            return "network"
        host = urllib.parse.urlparse(ws_url).hostname or ""
        try:
            peer = str(ws.socket.getpeername()[0])  # 连到的是哪个 IP（Cloudflare 任播；不是用户的 IP）
        except Exception:                           # noqa: BLE001
            peer = ""
        try:
            # 本机这一侧的地址只留**指纹**（不存 IP 本身）：相邻两条连接指纹不同 = 中途换了网络 / 重新拿了地址
            import hashlib
            lan = hashlib.sha256(str(ws.socket.getsockname()[0]).encode()).hexdigest()[:6]
        except Exception:                           # noqa: BLE001
            lan = ""
        with self._lock:
            self._sp["route"] = route               # direct / http / socks（走代理时 peer、lan 是本机代理口，不是网路）
            self._sp["peer"] = peer
            self._sp["lan"] = lan
            self._sp_host = host
        self._fire_side_probe("side0")              # 刚连上时的基线：这条网路平时多快

        # ⭐ 2026-10-21：timeout / stale 之后的重连要**跳到实时**，不是把积压续传。
        #    实时字幕慢 8.6 s 比丢几秒更糟；丢掉的几秒留给课后补译（音频还在）。
        with self._lock:
            self._sess_n += 1
            if self._sess_n > 1:
                self._reconnects += 1
            skip = self._skip_next
            self._skip_next = False
            self._proc_rel_ms = -1.0
            self._proc_sent_ms = 0.0
            self._sent_samples = 0
            self._proc_seq = 0
            self._backlog_seq = 0
            self._backlog_since = None
            self._zero_proc_since = None
            self._zero_proc_seq = 0
            self._last_tok_ms = 0
            self._no_tok_since = None
            self._no_tok_seq = 0
            self._fin_at = time.monotonic()
            self._last_msg_at = time.monotonic()
            self._last_drain_at = 0.0
            self._send_since = None
            # ⭐ 流续接：新流 = 编号从头、凭证作废、缓冲清空（续接走 `_resume`，不经过这里）。
            self._outbox.clear()
            self._msg_n = 0
            self._pings.clear()
            self._last_ping = 0.0
            self._carry = np.empty(0, dtype="<i2")
            self._next_pos = None
            self._pad_gaps = False
            self._rc_token = self._rc_url = ""
            self._rc_key = str(key.get("api_key") or "")
            self._last_seq = 0
            self._stream_live = False
        if skip:
            dropped = 0
            while True:
                try:
                    _start, pcm = self._audio.get_nowait()
                except queue.Empty:
                    break
                dropped += len(pcm) // 2
            self._skipped_s += dropped / float(SR)
            # 旧会话挂着的那半句先封出去（有内容就上屏，不跟新会话的词混在一起）
            with self._lock:
                sealed = self._core.flush()
            for s in sealed:
                self._fire(s)

        # ⚠️ 新会话要**清掉上一次的遗留事件**（尤其收线程死时留下的那条 `("dead")`）——
        #    不清的话重连后的第一个循环就把新连接判死（真踩过：重连明明成功却立刻退回）。
        with self._lock:
            self._pending = ""                      # 上次的死因作废
            self._sess_off_ms = None                # 新连接的 0 ms 等第一块音频定
            self._ws_gen += 1                       # 上一条连接的收线程从此闭嘴
            gen = self._ws_gen
            while True:
                try:
                    self._events.get_nowait()
                except queue.Empty:
                    break
        recv = threading.Thread(target=self._recv_loop, args=(ws, gen), name="stream-asr-recv",
                                daemon=True)
        recv.start()
        # ⚠️ 看门狗要在**第一次 send 之前**起来：config 帧和收尾空帧同样是会卡在 `sendall` 里的
        #    `ws.send`（2026-10-29 复核发现：原来只盯 keepalive 与音频两条路，这两处没被覆盖）。
        wd_stop = threading.Event()
        threading.Thread(target=self._send_watchdog, args=(ws, wd_stop), name="stream-asr-wd",
                         daemon=True).start()
        try:
            self._send_num(ws, json.dumps(self._config()))
            with self._lock:
                self._alive = True
                self._close_down_segment()
            err = self._send_loop(ws)
            # ⭐ 2026-12-02 流续接：网断了先试接回**同一条流**（`alive()` 这几秒保持为真 ——
            #    接上后掉线期间的音频会补发、照常出词；本地兜底此时插进来反而出两遍）。
            #    接不回才落到下面的老路：收尾这一条 → `_attempts` 领新 key 开新流。
            while self._can_resume(err):
                wd_stop.set()
                t_drop = time.monotonic()
                with self._lock:
                    self._ws_gen += 1               # 旧连接的收线程闭嘴（它晚到的消息不能再进队）
                try:
                    ws.close_socket()               # ⚠️ 官方：丢掉的连接**绝不能用 1000 关**（= 结束流）
                except Exception:                   # noqa: BLE001
                    pass
                got_back = self._resume()
                self._resume_s += time.monotonic() - t_drop
                if got_back is None:
                    if time.monotonic() - t_drop >= RETRY_SKIP_AFTER_S:
                        with self._lock:
                            self._skip_next = True  # 试续接已经耗了几秒：新流跳到实时
                    break
                ws, gen = got_back
                recv = threading.Thread(target=self._recv_loop, args=(ws, gen),
                                        name="stream-asr-recv", daemon=True)
                recv.start()
                wd_stop = threading.Event()
                threading.Thread(target=self._send_watchdog, args=(ws, wd_stop),
                                 name="stream-asr-wd", daemon=True).start()
                err = self._send_loop(ws)
        except Exception:                           # noqa: BLE001
            err = "disconnected"
        finally:
            self._snap_death()                  # ⚠️ 先拍现场：下面的收尾要等收线程，最多 2 s
            wd_stop.set()                       # 任何出口都别留一条挂着 0.5 s 一轮的线程
            self._send_since = None
            with self._lock:
                self._alive = False
            try:
                ws.close()
            except Exception:                       # noqa: BLE001
                pass
            recv.join(timeout=2.0)
            self._note_close(ws, err)
            # ⭐ 3.11 E：会话怎么结束的（close code 在 `_detail` 里）。
            try:
                import telemetry as _tel
                _tel.emit("ws.close", {"why": str(err or "ok"),
                                       "code": getattr(ws, "close_code", None),
                                       "detail": str(self._detail or "")[:80]},
                          component="asr")
            except Exception:                           # noqa: BLE001
                pass
        return err

    def _timed_send(self, ws, data) -> None:
        """`ws.send` + 计时（看门狗靠 `_send_since` 判「发送卡死」）。

        ⚠️ **每一条 send 都必须走这里**。漏一条 = 那条路上的卡死看门狗看不见
        （2026-10-29 复核：config 帧与收尾空帧原来就是漏的）。
        """
        self._send_since = time.monotonic()
        try:
            ws.send(data)
        finally:
            self._send_since = None

    # ---- 流续接（2026-12-02，官方 stream-reconnect；字段说明见 `PING_S` 那组常量）

    def _send_num(self, ws, data) -> None:
        """发一条**编号**消息：先进缓冲再发（发失败也留着，续接后按 `last_request` 决定补不补）。"""
        self._msg_n += 1
        self._outbox.append((self._msg_n, data))
        while len(self._outbox) > self._outbox_max:
            self._outbox.popleft()                  # 丢了没确认的 → `_replay_ok` 判续不了
        self._timed_send(ws, data)

    def _outbox_ack(self, cut: int) -> None:
        """服务端已收到 ≤ `cut` 号（pong 或 `reconnected.last_request` 说的）→ 从缓冲里拿掉。"""
        while self._outbox and self._outbox[0][0] <= cut:
            self._outbox.popleft()

    def _replay_ok(self, last_req: int) -> bool:
        """`last_req+1 … _msg_n` 是不是都还在缓冲里（中间缺一条就不能续：服务端要按号连续收）。"""
        if last_req < 0 or last_req > self._msg_n:
            return False
        if last_req == self._msg_n:
            return True
        return bool(self._outbox) and self._outbox[0][0] <= last_req + 1

    def _can_resume(self, err: str) -> bool:
        """这次掉线值不值得试续接：只认「连接没了」类（`timeout` / `disconnected`），且手上有凭证。

        ⚠️ `stale`（服务端在回、但跟不上 / 不出词）不续：续回去还是同一条卡住的流，开新流才治。
        """
        if err not in ("timeout", "disconnected"):
            return False
        with self._lock:
            # 课上刚切了说话人分离（`_restart`）：要的是按新 config 开**新流**，续回旧流等于白切
            if self._stopped or self._paused or self._fatal or self._restart:
                return False
            return bool(self._rc_token and self._rc_url and self._rc_key)

    def _resume(self):
        """接回同一条流。成功回 `(新 ws, 代号)`；放弃回 `None`（调用方走开新流的老路）。

        官方步骤：只开**一条**新连接到 `reconnect_url`（同一把 key）→ 第一条且唯一一条先发
        `reconnect`（最新 token + 最后收到的 seq）→ 5 s 内等 `reconnected` → 从 `last_request+1`
        补发。等不到就丢掉这条、**同一个 token** 再试；被拒（错误帧，没有 `type` 字段）就放弃。
        """
        import ws_compat
        try:
            from websockets.exceptions import InvalidStatus
        except ImportError:                         # pragma: no cover
            InvalidStatus = ()                      # noqa: N806
        with self._lock:
            token, url, key = self._rc_token, self._rc_url, self._rc_key
            last_seq = self._last_seq
            deadline = (self._last_msg_at or time.monotonic()) + self._resume_window_s
        t0 = time.monotonic()
        why = "window"
        while True:
            left = deadline - time.monotonic()
            if left <= 0.3:
                break
            with self._lock:
                if self._stopped or self._paused or self._fatal:
                    why = "stopped"
                    break
                self._resume_tries += 1
            until = time.monotonic() + min(self._resume_timeout_s, left)
            try:
                ws, _route = ws_compat.connect(
                    url, additional_headers={"Authorization": f"Bearer {key}"},
                    open_timeout=max(0.3, until - time.monotonic()), close_timeout=1.0,
                    ping_interval=20.0, legacy=True)
            except InvalidStatus as e:              # 服务端回了 HTTP 拒绝：路是通的，再试也一样
                self._note_detail(e)
                why = "http"
                break
            except Exception as e:                  # noqa: BLE001  网还没回来：歇一下同 token 再试
                self._note_detail(e)
                if not self._wait(max(0.0, min(0.5, until - time.monotonic()))):
                    why = "stopped"
                    break
                continue
            got = self._resume_handshake(ws, token, last_seq, until)
            if got is None or got == "rejected":
                try:
                    ws.close_socket()
                except Exception:                   # noqa: BLE001
                    pass
                if got == "rejected":
                    why = "rejected"
                    break
                continue                            # 超时 / 连接又断：同 token 再试
            token, last_req = got
            with self._lock:
                self._rc_token = token              # ⚠️ 立刻换：旧 token 在新 token 用过之后作废
            self._outbox_ack(last_req)
            if not self._replay_ok(last_req):
                try:
                    ws.close_socket()
                except Exception:                   # noqa: BLE001
                    pass
                why = "gap"
                break
            try:
                replay = [d for n, d in self._outbox if n > last_req]
                for d in replay:
                    self._timed_send(ws, d)
            except Exception as e:                  # noqa: BLE001  补发到一半又断：拿新 token 再来
                self._note_detail(e)
                try:
                    ws.close_socket()
                except Exception:                   # noqa: BLE001
                    pass
                continue
            now = time.monotonic()
            with self._lock:
                self._ws_gen += 1
                gen = self._ws_gen
                self._stream_live = True
                self._pending = ""                  # 判死时记下的死因作废：同一条流接着跑
                self._skip_next = False
                self._resumes += 1
                self._sp["resumes"] = int(self._sp.get("resumes") or 0) + 1
                self._last_msg_at = now
                # 旧连接死前已入队的**词要留着**（seq 已经算过，服务端不会再发）；
                # 只拿掉它的「dead」—— 不然新连接第一圈就被判死。
                keep = []
                while True:
                    try:
                        ev = self._events.get_nowait()
                    except queue.Empty:
                        break
                    if ev[0] != "dead":
                        keep.append(ev)
                for ev in keep:
                    self._events.put(ev)
            self._pings.clear()
            self._last_ping = now
            self._pad_gaps = True
            self._backlog_since = None              # 「多久了」类判据从现在重新计时
            self._zero_proc_since = None
            self._no_tok_since = None
            self._log_resume(True, now - t0, len(replay))
            return ws, gen
        with self._lock:
            self._resume_fail += 1
            self._sp["resume_fail"] = why
        self._log_resume(False, time.monotonic() - t0, 0, why)
        return None

    def _resume_handshake(self, ws, token: str, last_seq: int, until: float):
        """发 `reconnect`、等回音。回 `(新 token, last_request)` / `"rejected"` / `None`（超时或断了）。"""
        try:
            self._timed_send(ws, json.dumps({"type": "reconnect", "reconnect_token": token,
                                             "last_seq": int(last_seq)}))
            while True:
                left = until - time.monotonic()
                if left <= 0:
                    return None
                raw = ws.recv(timeout=left)
                try:
                    m = json.loads(raw)
                except (ValueError, TypeError, UnicodeDecodeError):
                    continue
                if not isinstance(m, dict):
                    continue
                if m.get("type") == "reconnected":
                    lr = m.get("last_request")
                    if not isinstance(lr, int) or isinstance(lr, bool):
                        return "rejected"           # 不知道补哪几条 = 补不对，宁可开新流
                    nt = m.get("reconnect_token")
                    return (nt if isinstance(nt, str) and nt else token), lr
                et = m.get("error_type")
                ec = m.get("error_code")
                if (isinstance(et, str) and et) or (isinstance(ec, int) and not isinstance(ec, bool)):
                    # ⚠️ 官方错误帧**没有 `type` 字段**：`{"tokens":[],"error_code":400,
                    #    "error_type":"reconnect_failed",...}`（网页版就栽在只认 type 上）。
                    with self._lock:
                        self._detail = f"resume: {et or ec}"[:120]
                    return "rejected"
        except Exception:                           # noqa: BLE001  TimeoutError / 连接关了
            return None

    def _log_resume(self, ok: bool, took: float, replayed: int, why: str = "") -> None:
        """续接结果：一行 stdout（与掉线那行同一处看）+ 一条宽事件。永不抛。"""
        try:
            if self._drop_log:
                print(f"[Soniox] 断线续接{'成功' if ok else '放弃（' + why + '）→ 开新流'}"
                      f" · {took:.1f}s" + (f" · 补发 {replayed} 条" if ok else ""), flush=True)
        except Exception:                           # noqa: BLE001
            pass
        try:
            import telemetry as _tel
            _tel.emit("ws.resume", {"ok": bool(ok), "s": round(took, 2), "replayed": int(replayed),
                                    "why": why}, component="asr")
        except Exception:                           # noqa: BLE001
            pass

    def _fire_side_probe(self, key: str) -> None:
        """在**另一条线程**里跑一次旁路探针，结果写进这一个连接的记录 `self._sp[key]`。永不抛、不阻塞。

        ⚠️ 写的是**发起时**那条记录的对象：探针晚于会话结束才回来也落在对的那一条上
        （`_attempts` 把同一个 dict 放进 `sessions[]`，不拷贝）。
        """
        probe = self._side_probe
        with self._lock:
            host, rec = self._sp_host, self._sp
        if probe is None or not host:
            return

        def run() -> None:
            try:
                res = dict(probe(host))
            except Exception as e:                  # noqa: BLE001  注入的探针也不许把线程弄死
                res = {"ok": False, "ms": 0, "code": None, "err": type(e).__name__[:40]}
            with self._lock:
                rec[key] = res
        threading.Thread(target=run, name="stream-asr-side", daemon=True).start()

    def _snap_death(self) -> None:
        """会话结束那一刻的现场 → 这一个连接的记录。永不抛。

        `sent_s` 这条连接一共推了几秒音频（未压缩 PCM：× 32 000 = 字节）· `msg_age_s` 多久没收到
        服务端消息 · `proc_lag_s` 服务端处理进度落后已发送多少 · `stuck_s` 此刻卡在 `ws.send` 里多久。
        """
        try:
            now = time.monotonic()
            since = self._send_since
            with self._lock:
                sp = self._sp
                sent = self._sent_samples / float(SR)
                sp["sent_s"] = round(sent, 1)
                if self._last_msg_at > 0:
                    sp["msg_age_s"] = round(now - self._last_msg_at, 1)
                if self._proc_rel_ms > 0:
                    sp["proc_lag_s"] = round(sent - self._proc_rel_ms / 1000.0, 1)
                # 看门狗掐的那种：它动手时已经记了（发送线程出 send 时 `_send_since` 已清）
                sp.setdefault("stuck_s", round(now - since, 1) if since is not None else 0.0)
        except Exception:                           # noqa: BLE001
            pass

    def _watch_probe(self, ws, since: float | None) -> None:
        """看门狗每 0.5 s 顺手记一次：库测的 ping 往返（`rtt_ms` 最近 / `rtt_max_ms` 最大），
        以及「开始卡了」那一刻发一次旁路探针（`side`，每个连接最多一次）。永不抛。

        ⚠️ `ws.latency` 是库自己每 20 s ping 一次量出来的（读属性，不发东西）；没量过时是 0。
        """
        try:
            lat = float(getattr(ws, "latency", 0.0) or 0.0)
            now = time.monotonic()
            with self._lock:
                if lat > 0:
                    ms = int(lat * 1000)
                    self._sp["rtt_ms"] = ms
                    self._sp["rtt_max_ms"] = max(ms, int(self._sp.get("rtt_max_ms") or 0))
                if self._side_fired:
                    return
                stuck = since is not None and now - since >= SIDE_PROBE_STALL_S
                quiet = self._last_msg_at > 0 and now - self._last_msg_at >= SIDE_PROBE_MSG_S
                if not (stuck or quiet):
                    return
                self._side_fired = True
                self._sp["side_why"] = "send" if stuck else "quiet"
            self._fire_side_probe("side")
        except Exception:                           # noqa: BLE001
            pass

    def _send_watchdog(self, ws, stop: threading.Event) -> None:
        """发送线程在 `ws.send` 里卡超过 `send_stuck_s` → 掐掉 socket，让会话按 `stale` 重连。

        ⚠️ 必须是**另一条线程**：发送线程自己卡在 `sendall` 里，没法判自己；库的 ping 超时要拿
        同一把 `protocol_mutex`，也救不了（见 `SEND_STUCK_S`）。`close_socket()` 不拿锁，
        它 shutdown 之后卡住的 `sendall` 立刻抛 OSError，发送线程走正常的「掉线」出口。
        """
        while not stop.wait(0.5):
            since = self._send_since
            self._watch_probe(ws, since)
            if since is None or time.monotonic() - since < self._send_stuck_s:
                continue
            with self._lock:
                self._pending = "stale"
                self._skip_next = True
                self._detail = f"send stuck >{self._send_stuck_s:g}s"
                self._sp["stuck_s"] = round(time.monotonic() - since, 1)   # 断线探针：卡了多久才掐
            try:
                ws.close_socket()
            except Exception:                       # noqa: BLE001
                pass
            return

    def _note_close(self, ws, err: str) -> None:
        """服务端关连接的 close code + 原因记进 `last_close_detail`（只在掉线类原因时）。永不抛。

        10-23 那次这个字段是空的，只知道「被掐了」，不知道是谁掐的、为什么。
        """
        if err not in ("disconnected", "timeout", "stale"):
            return
        try:
            code = getattr(ws, "close_code", None)
            why = str(getattr(ws, "close_reason", "") or "")[:80]
            if code is not None or why:
                with self._lock:
                    # ⚠️ 看门狗先写了「send stuck」：socket 是我们自己掐的，close 1006 只是结果，
                    #    别拿它盖掉真正的原因（不然报告里又只剩一句看不出原因的 1006）。
                    if self._detail.startswith("send stuck"):
                        self._detail = f"{self._detail}; close {code}".strip()
                    else:
                        self._detail = f"close {code} {why}".strip()
        except Exception:                           # noqa: BLE001
            pass

    def _config(self) -> dict:
        """config 消息。`context` 在构造期就装好了（`build_context`），这里只搬 —— 重连时也一致。

        ⚠️ 预算按官方口径收口：8 000 token ≈ 10 000 字符、留一成余量，且
        **terms + general + text 合起来**算（官方 context 页，2026-10-17 核对）。
        从前是 30 000 字符的客户端上限（≈ 官方 3 倍）—— 词表一大就会踩 `invalid_request`
        （= 整节课退回本地）。被拿掉的条数在 `metrics()` 里记账，启动日志/报告都会写出来。
        """
        cfg: dict = {"model": (MODEL_FALLBACK if self._force_v5 else MODEL),
                     "audio_format": "pcm_s16le",
                     "sample_rate": SR, "num_channels": 1,
                     "language_hints": ["en"], "enable_endpoint_detection": True,
                     "enable_language_identification": True}
        if self._diarize:
            cfg["enable_speaker_diarization"] = True
        if self._ctx:
            cfg["context"] = self._ctx
        if not self._force_v5:
            # ⭐ 2026-12-02 流续接（官方 stream-reconnect）。v5 兜底不开：它本来就是少见的退路，
            #    官方页只写了当前模型，不拿一个没核过的字段去冒「整节课连不上」的险。
            cfg["enable_reconnect"] = True
        return cfg

    def _send_loop(self, ws) -> str:
        """推音频 / keepalive / 判死。返回 `""`（正常收尾）或失败原因。

        ⚠️ 判死看 **`got`**（最近一条**服务端消息**），不看 `last_audio`/`last_send`
        （那是客户端自己在发）。Soniox 在静音/只发 keepalive 时也会每 ~1 s 回一条
        进度消息（2026-10-21 实测），所以「有音频在推」不等于「服务端还活着」。
        旧写法 `max(got, last_audio, last_send)` 让 `last_audio` 每块都刷新 →
        永不触发（10-20 ECON10740 的 2m41s 静默没有任何日志）。
        """
        last_audio = time.monotonic()
        last_send = last_audio
        got = time.monotonic()
        dead = False
        chunk_samples = max(1, int(self._chunk_s * SR))
        while True:
            with self._lock:
                if self._stopped or self._paused or self._restart:
                    break                           # 暂停 / 切说话人分离也走正常收尾：空帧 → 等 final → 半句封出去
                if self._fatal:
                    return "error"
            got, fatal, dead = self._drain_events(got, dead)
            # ⚠️ `dead` 之前先看致命：真机上一个致命错误之后服务端立刻关连接，
            #    两个事件常在同一批里到；先看 `dead` 会把死因记成 disconnected。
            if fatal or self._fatal:
                return "error"
            now = time.monotonic()
            # ⚠️ 只看 `got`（服务端消息）：Soniox 在静音/keepalive 时每 ~1 s 回一条
            #    进度消息（2026-10-21 实测），所以持续有音频并不代表服务端活着。
            #    旧写法 `max(got, last_audio, last_send)` 里 last_audio 每块都刷新 →
            #    永不触发（10-20 的 2m41s 静默没有任何日志，就是这么来的）。
            if now - got > self._response_timeout_s:
                with self._lock:
                    self._pending = "timeout"
                    self._skip_next = True          # 15 s 的积压不值得续传，跳到实时
                return "timeout"
            # 消息还在来、但内容落后已发送音频 → 流「跟不上实时」（10-20 卡完稳定
            # 慢 8.6 s 就是这个形状）。用官方 `total_audio_proc_ms` 判，不猜。
            # ⚠️ 两个量都是**会话相对**：`_proc_sent_ms` 是收到那条进度消息时
            #    已发出的量，`_proc_rel_ms` 是那条消息里的服务端进度 —— 相减才是
            #    「消息到达时服务端落后多少」。拿**现在**的 `_sent_samples` 去减旧消息
            #    会把消息间隔（~1.5 s）算成落后，正常抖动也可能误判。
            if self._proc_rel_ms > 0 and self._proc_sent_ms > 0:
                lag_ms = self._proc_sent_ms - self._proc_rel_ms
                if lag_ms > self._backlog_max_s * 1000.0:
                    self._backlog_max_s = lag_ms / 1000.0
                if lag_ms > self._backlog_s * 1000.0:
                    if self._backlog_since is None:
                        self._backlog_since = now
                        self._backlog_seq = self._proc_seq
                    # hold 必须等到**新读数**仍落后：只拿一条冻结读数等时间过去，
                    # 会把「服务端已追平、下一条消息还没到」误判成持续落后。
                    elif (now - self._backlog_since >= self._backlog_hold_s
                          and self._proc_seq > self._backlog_seq):
                        with self._lock:
                            self._pending = "stale"
                            self._skip_next = True
                        return "stale"
                else:
                    self._backlog_since = None
            else:
                self._backlog_since = None
            # ⚠️ 服务端一直回 `total=0`（消息在来、但一毫秒音频都没处理）：
            #    上面的 `got` 判死会被「消息在来」骗过，落后判据又因 `>0` 跳过。
            #    开流/大 context 就绪时 0 合法，所以给足 grace；持续 15 s 仍是 0 → stale。
            if self._proc_rel_ms == 0 and self._proc_sent_ms > 0:
                if self._zero_proc_since is None:
                    self._zero_proc_since = now
                    self._zero_proc_seq = self._proc_seq
                elif (now - self._zero_proc_since >= self._zero_proc_timeout_s
                      and self._proc_seq > self._zero_proc_seq):
                    # 必须等到新的进度消息仍是 0：缺 `total` 字段的消息不更新序号，
                    # 不能让一条冻结的 0 读数把正常流误判（OCR 第三轮第 1 条）。
                    with self._lock:
                        self._pending = "stale"
                        self._skip_next = True
                    return "stale"
            else:
                self._zero_proc_since = None
            # ⭐ 3.11.1：「有连接、有进度、**没有词**」。上面三条判据都会被空进度消息骗过：
            #    消息在来（msg_gap 正常）、total 在涨（backlog 正常）、也不为 0。
            #    只有近期**有信号**才算异常 —— 静音课堂里没有 token 是正常的。
            if (self._proc_rel_ms > 0 and self._sent_samples > 0
                    and time.monotonic() - self._loud_at <= NO_TOKEN_LOUD_WINDOW_S):
                lag = self._proc_rel_ms - self._last_tok_ms
                if lag > self._tok_lag_max_ms:
                    self._tok_lag_max_ms = lag
                if lag > self._no_tok_s * 1000.0:
                    if self._no_tok_since is None:
                        self._no_tok_since = now
                        self._no_tok_seq = self._proc_seq
                else:
                    self._no_tok_since = None
            else:
                self._no_tok_since = None
            # 与闸门 `output_stalled()` 同一份判据（见模块级 `no_token_stalled`）
            if no_token_stalled(
                    now, proc_ms=self._proc_rel_ms, tok_ms=self._last_tok_ms,
                    sent=self._sent_samples, loud_at=self._loud_at,
                    since=self._no_tok_since, since_seq=self._no_tok_seq,
                    seq=self._proc_seq, no_token_s=self._no_tok_s,
                    hold_s=self._no_tok_hold_s):
                with self._lock:
                    self._pending = "stale"
                    self._skip_next = True
                return "stale"
            if dead:                                # 收线程死了
                return "disconnected"
            # ⭐ 2026-12-02 流续接的心跳：收到 `reconnect` 之后每 5 s 一个 ping（**发音频时也发**），
            #    最早那个没回的超过 5 s = 连接没了（官方判据；比「8 s 没消息」早，续接窗口才够用）。
            with self._lock:
                live = self._stream_live
            if live:
                now = time.monotonic()
                if self._pings and now - min(a for a, _ in self._pings.values()) > self._pong_timeout_s:
                    with self._lock:
                        self._pending = "timeout"
                        self._skip_next = True      # 续接成功会清掉；续不上才跳到实时
                        self._detail = f"pong >{self._pong_timeout_s:g}s"
                    return "timeout"
                if now - self._last_ping >= self._ping_s:
                    self._ping_id += 1
                    self._pings[self._ping_id] = (now, self._msg_n)
                    try:
                        self._timed_send(ws, json.dumps({"type": "ping", "id": self._ping_id}))
                    except Exception:               # noqa: BLE001
                        return "disconnected"
                    self._last_ping = now
            try:
                start, pcm = self._audio.get(timeout=0.2)
            except queue.Empty:
                now = time.monotonic()
                if now - last_audio > self._keepalive_s and now - last_send > self._keepalive_s:
                    try:                            # ⚠️ 发送失败按断线处理，绝不停在这
                        self._send_num(ws, json.dumps({"type": "keepalive"}))
                    except Exception:               # noqa: BLE001
                        return "disconnected"
                    last_send = now
                continue
            last_audio = time.monotonic()
            if self._sess_off_ms is None:           # 只有本线程写；收线程不碰
                self._sess_off_ms = start * 1000 // SR
            n_in = len(pcm) // 2
            if self._pad_gaps and self._next_pos is not None:
                # ⭐ 续接过：掉线那几秒采集队列满了丢过最旧 → 流里少了一截。补同样长的静音，
                #    否则之后每个 token 的时刻都整体提前（段号对错、封口延迟全歪）。
                gap = start - self._next_pos
                if 0 < gap <= int(PAD_GAP_MAX_S * SR):
                    pcm = bytes(gap * 2) + pcm
            self._next_pos = start + n_in
            try:
                buf = np.frombuffer(pcm, dtype="<i2")
                carry = self._carry
                if carry.size:
                    buf = np.concatenate((carry, buf))
                # ⭐ 3.11.1：「近期有没有信号」—— 静音课堂里没有 token 是正常的，
                #    只有有声的时候「60 s 没词」才说明服务端卡了。
                if buf.size and float(np.abs(buf).mean()) >= NO_TOKEN_LOUD_MEAN * 32768.0:
                    self._loud_at = time.monotonic()
                i = 0
                # ⚠️ 没发出去的尾巴（含发到一半断掉时剩下的）留给下一圈 —— 续接后接着发；
                #    丢了它，续接后的时间轴会整体错开最多一块的长度。
                try:
                    while i + chunk_samples <= buf.size:
                        piece = buf[i:i + chunk_samples].tobytes()
                        i += chunk_samples              # 进了缓冲就算发出（续接会补发）
                        self._sent_samples += chunk_samples
                        self._send_num(ws, piece)
                        last_send = time.monotonic()
                finally:
                    self._carry = buf[i:].copy()
                # ⭐ 3.11.1：手动收口。官方 `{"type":"finalize"}` 会把手上音频全部
                #    标 final 并回 `<fin>`；没有它，Soniox 的 endpoint 一直不来时
                #    整段永远封不了口（2026-11-09 美国用户课 12 分钟全丢）。
                if (self._finalize_s > 0 and self._fin_at > 0
                        and time.monotonic() - self._fin_at >= self._finalize_s):
                    with self._lock:
                        pend = self._core.pending()
                    if pend:
                        self._send_num(ws, json.dumps({"type": "finalize"}))
                    # ⚠️ **没有 pending 也要重置**：否则静音超过 `finalize_s` 后计时一直
                    #    处于过期状态，老师一开口、第一个 token 到手就立刻 finalize，
                    #    把刚出口的几个词切成独立一句（OCR 第三轮第 3 条）；顺带避免
                    #    过期后每块音频都抢一次锁。
                    self._fin_at = time.monotonic()
            except Exception:                       # noqa: BLE001
                return "disconnected"              # `_timed_send` 的 finally 已经清了 `_send_since`
        return self._finish_stream(ws)

    def _drain_events(self, got: float, dead: bool = False) -> tuple[float, bool, bool]:
        """排空收线程的事件。返回 `(最近一条消息的时刻, 是不是致命, 收线程死了没)`。

        ⚠️ **整批排完再判**：同一批里「致命错误」可能排在「连接关闭」后面 —— 提前
        返回会让退回原因记成 `disconnected` 而不是真正的致命类。
        """
        fatal = False
        # ⭐ 3.11：排空调用本身的间隔（`msg_gap_max_s` 的真实口径）。只在本会话内量 ——
        #    跨会话会把退避/握手时间算进来（那是 `down_s` 的事）。
        now = time.monotonic()
        with self._lock:
            if self._last_drain_at > 0:
                gap = now - self._last_drain_at
                if gap > self._drain_gap_max:
                    self._drain_gap_max = gap
            self._last_drain_at = now
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "dead":
                dead = True
                continue
            got = time.monotonic()
            if kind in ("msg", "end"):
                if self._last_msg_at > 0:
                    self._msg_gap_max = max(self._msg_gap_max, got - self._last_msg_at)
                self._last_msg_at = got
            if kind == "err":
                # ⭐ 3.11：模型不存在（官方错误目录）→ 下次连接换 v5。
                #    ⚠️ 只改「用哪个模型」，不当成区域/网络问题：`_fatal` 照旧置位，
                #    由 `_attempts` 决定"换模型重来一次"而不是整课退回。
                if str(payload).strip().lower() == "model_not_available" and not self._force_v5:
                    with self._lock:
                        self._force_v5 = True
                        self._detail = (f"model_not_available: {MODEL} 不可用，"
                                        f"回退 {MODEL_FALLBACK}")
                elif str(payload).strip().lower() == "model_not_available":
                    # ⭐ 3.11：v5 兜底也被拒时**也要留下证据**（原来第二次不写 detail，
                    #    报告只剩「v6 不可用」，分不清是 v5 不可用还是 v5 连不上）。
                    with self._lock:
                        self._detail = (f"model_not_available: {MODEL_FALLBACK} 不可用"
                                        f"（兜底模型也不可用）")
                if classify_error(payload) == "fatal":
                    fatal = True
            elif kind == "msg":
                if len(payload) >= 3:
                    fin, nf, tot = payload[0], payload[1], payload[2]
                else:                               # 兼容旧事件形状（收线程现在恒发 3 元组）
                    fin, nf = payload
                    tot = None
                # ⭐ 3.11.1：「服务端出词到哪一刻」—— **空进度消息不更新它**，
                #    所以 `total_audio_proc_ms` 与它的差能抓住「有连接无出词」。
                #    ⚠️ 用**会话相对**的原始 end_ms（加 `_sess_off_ms` 之前）。
                if fin or nf:
                    with self._lock:
                        last = max(t.end_ms for t in fin + nf)
                        if last > self._last_tok_ms:
                            self._last_tok_ms = last
                off = self._sess_off_ms
                if off is None:                     # 没发过音频就来了词（只有假服务会）：按当前流位置
                    with self._lock:
                        off = self._samples * 1000 // SR
                if off:
                    fin = [t._replace(start_ms=t.start_ms + off, end_ms=t.end_ms + off) for t in fin]
                    nf = [t._replace(start_ms=t.start_ms + off, end_ms=t.end_ms + off) for t in nf]
                if isinstance(tot, (int, float)) and not isinstance(tot, bool):
                    # 官方进度字段：`total_audio_proc_ms` 是**本会话**相对时刻。
                    # 与 `_sent_samples` 同口径；不要加 `_sess_off_ms`（见字段注释）。
                    with self._lock:
                        self._proc_rel_ms = float(tot)
                        self._proc_sent_ms = self._sent_samples * 1000.0 / SR
                        self._proc_seq += 1
                # ⚠️ 只有**带 token** 的消息才动 core 的快照：官方每条响应都自带
                #    `total_audio_proc_ms`，空 token 的进度消息 / `<fin>` 回执若照喂，
                #    `feed([], [])` 会把手里未封口的半句和 P_stable 计时一起清掉，
                #    紧随其后的 `seal_open()` 就没词可封（OCR 第二轮第 1 条）。
                sealed = []
                if fin or nf:
                    with self._lock:
                        self._core.feed(fin, nf)
                        sealed = self._core.take_sentences()
                for s in sealed:
                    self._fire(s)
            elif kind == "end":
                with self._lock:
                    between = self._core.at_boundary()
                    self._ep_n += 1
                    self._ep_between += int(between)
                cb = self._on_endpoint
                if cb is not None:
                    try:
                        cb(between)
                    except Exception:               # noqa: BLE001
                        pass                        # 调用方的错不该打死收线程
            elif kind == "pong":
                # ⭐ 流续接：pong = 服务端已收到这个 ping 之前发的所有消息 → 缓冲里这些可以丢了。
                cut = -1
                if isinstance(payload, int) and not isinstance(payload, bool):
                    for k in [k for k in self._pings if k <= payload]:
                        cut = max(cut, self._pings.pop(k)[1])
                if cut >= 0:
                    self._outbox_ack(cut)
            elif kind == "fin":
                # ⭐ 3.11.1：`{"type":"finalize"}` 的回执 —— 把手上的半句强制封出去。
                #    不计 seal_latency：这是我们主动收口，不是「等服务端出词」的延迟。
                with self._lock:
                    sealed = self._core.seal_open()
                for s in sealed:
                    self._fire(s, record_lat=False)
        self._tick()
        if fatal:
            with self._lock:
                self._fatal = True
        return got, fatal, dead

    def _tick(self) -> None:
        """时钟推进：把到期的封口句送出去（收线程安静时也照跑，见 `StreamCore.tick`）。"""
        with self._lock:
            sealed = self._core.tick()
        for s in sealed:
            self._fire(s)

    def _recv_loop(self, ws, gen: int | None = None) -> None:
        """收线程：只解析、入队。`gen` = 这条连接的代号 —— 续接 / 开新流之后旧连接的消息一律不进队。

        ⚠️ 「记 seq」和「入队」在**同一把锁**里做：先记 seq 后被丢掉的消息，服务端续接时不会再发 ——
           那几个词就永远丢了。
        """
        def put(ev, seq=None) -> bool:
            with self._lock:
                if gen is not None and gen != self._ws_gen:
                    return False
                if isinstance(seq, int) and not isinstance(seq, bool) and seq > self._last_seq:
                    self._last_seq = seq
                self._events.put(ev)
                return True

        try:
            for raw in ws:
                if not isinstance(raw, (str, bytes)):
                    continue
                try:
                    msg = json.loads(raw)
                except (ValueError, UnicodeDecodeError):
                    continue
                if not isinstance(msg, dict):
                    continue
                seq = msg.get("seq")
                typ = msg.get("type")
                if typ == "reconnect":
                    # ⭐ 流续接凭证（不透明，原样存）。收到它 = 流真开始了：从此 ping / 算 pong。
                    tk, url = msg.get("reconnect_token"), msg.get("reconnect_url")
                    with self._lock:
                        if gen is not None and gen != self._ws_gen:
                            return
                        if isinstance(tk, str) and tk and isinstance(url, str) and url:
                            self._rc_token, self._rc_url = tk, url
                            self._stream_live = True
                    put(("ctl", None), seq)
                    continue
                if typ == "pong":
                    put(("pong", msg.get("id")), seq)
                    continue
                if typ in ("reconnected", "finished"):
                    put(("ctl", None), seq)
                    continue
                et = msg.get("error_type")
                if not (isinstance(et, str) and et):
                    ec = msg.get("error_code")         # 只给数字码的错误帧：按数字串分类
                    et = str(ec) if isinstance(ec, int) and not isinstance(ec, bool) else ""
                if et == "connection_replaced":
                    return                              # 官方：被新连接接管的旧连接，安静丢掉
                if et:
                    put(("err", et), seq)
                    continue
                toks = msg.get("tokens")
                if not isinstance(toks, list):
                    continue
                parsed = parse_tokens(toks)
                fin = [t for t in parsed if t.is_final]     # 逐 token 的 is_final（官方形状）
                nf = [t for t in parsed if not t.is_final]
                # ⭐ 官方进度字段（2026-10-21 核对 Audio progress tracking）：服务端处理到
                #    哪一刻。空 `tokens` 的进度消息也带它 —— 这是「流跟不上实时」的唯一
                #    可靠判据（不能拿客户端发了多少音频冒充）。
                tot = msg.get("total_audio_proc_ms")
                if not isinstance(tot, (int, float)) or isinstance(tot, bool):
                    tot = None
                # ⚠️ 只有控制帧（`<end>` / `<fin>`）、且没有内容/进度的消息**不要**喂给 core：
                #    空 non-final 快照会把当前半句清掉（`<fin>` 那条会先把词擦掉再封口）。
                # 进度读数也要进队（`_proc_rel_ms` / `_proc_seq` 靠它），
                # 但「空 token 不喂 core」的判据在 `_drain_events` 里（OCR 第二轮第 1 条）。
                if not put(("msg", (fin, nf, tot)), seq):
                    return
                # ⭐ 3.11：`<end>` 在 `parse_tokens` 里被当控制帧丢了 —— 这里单独报一声
                #    （排在这条消息的词之后：先吃完它之前的词，再判是不是在两句之间）。
                if any(isinstance(t, dict) and t.get("text") == "<end>" for t in toks):
                    put(("end", None))
                # ⭐ 3.11.1：手动收口完成的标记 `<fin>`（`{"type":"finalize"}` 的回复）。
                #    同样先吃完词再封口；`<fin>` 之前那批 token 已经是 final。
                if any(isinstance(t, dict) and t.get("text") == "<fin>" for t in toks):
                    put(("fin", None))
        except Exception:                           # noqa: BLE001
            pass
        finally:
            put(("dead", None))

    def _finish_stream(self, ws) -> str:
        """收尾：空文本帧 → 等最后的 final → 关。"""
        try:
            self._send_num(ws, "")
        except Exception:                           # noqa: BLE001
            return "disconnected"
        deadline = time.monotonic() + self._finish_wait_s
        while time.monotonic() < deadline:
            with self._lock:
                if self._fatal or not self._core.pending():
                    break
            self._drain_events(time.monotonic())
            time.sleep(0.05)
        # 还挂着的半句也送出去（不然老师最后那半句整句丢）
        with self._lock:
            sealed = self._core.flush()
        for s in sealed:
            self._fire(s)
        return ""

    # ---- 状态

    def _fire(self, s: Sealed, *, record_lat: bool = True, semantic: bool = False) -> None:
        # ⭐ 3.10 量具：计数 + 上移延迟（墙钟 − 句尾音频时刻）。锁内只做加法，微秒级。
        #    语意封口（`record_lat=False`）不进延迟分布：它的「延迟」是我们故意等的，
        #    混进去会把 `seal_latency_s` 这个健康指标拉歪。
        # ⚠️ `semantic` 必须单独给：11-09 起手动 finalize 也走 `record_lat=False`，
        #    再用 `not record_lat` 推「是不是语意封口」会把 finalize 错记成 semantic
        #    （OCR 第三轮第 1 条）。
        with self._lock:
            self._sealed_n += 1
            if record_lat and len(self._seal_lat) < SEAL_LAT_MAX:
                lat = seal_latency_s(self._clock(), self._audio_t0, s.end_s)
                if lat is not None:
                    self._seal_lat.append(lat)
        # ⭐ 3.11 E：ASR 段事件（**只记字符数桶，不记文本**；落在两句之间的端点由
        #    `endpoints_between_n` 那段管）。
        try:
            import telemetry as _tel
            n = len(str(s.text or ""))
            _tel.emit("asr.segment",
                      {"audio_s": round(max(0.0, float(s.end_s) - float(s.start_s)), 2),
                       "char_bucket": ("0" if n == 0 else "1-20" if n <= 20
                                       else "21-100" if n <= 100 else ">100"),
                       "semantic": bool(semantic)},
                      component="asr")
        except Exception:                           # noqa: BLE001
            pass
        cb = self._on_sealed
        if cb is None:
            return
        try:
            cb(s)
        except Exception:                           # noqa: BLE001
            pass                                    # 调用方的错不该打死收线程

    def _finish(self, reason: str) -> None:
        with self._lock:
            if self._finished:
                return
            self._finished = True
            self._alive = False
            self._close_down_segment()
            if self._stopped:
                self._reason = "manual" if self._manual else ""
            else:
                self._reason = reason or "error"
        # 收尾后不再投递（`_finish_stream` 已 flush 过一次；这里只是把残留清干净）
        try:
            self._core.flush()
        except Exception:                           # noqa: BLE001
            pass
