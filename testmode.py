#!/usr/bin/env python3
"""测试模式: 跑一节真实课, 把**能抓的都抓下来**, 供以后优化用。

设计前提
--------
1. **绝不能影响上课。** 所有采集点都包在 try/except 里 —— 记录失败是"少一份数据",
   不是"课跑不下去"。这条比拿到数据重要。
2. **采到的数据要能回放。** 只存指标不存音频, 以后想复跑实验就只能干瞪眼。
   所以**想留音频时留得住**（16kHz int16 单声道, 15 分钟约 28MB）——
   但**默认不留**, 要显式加 `--record-audio`。
   ⚠️ 2026-09-28 翻的默认值。原来是默认录 —— 那意味着一次误启动就静默录下
   整节课（含其他同学的声音）。音频**只写本机**（`sessions/` 同级)。
   （3.9.0 起定稿转写默认会把音频段发给云端 —— 那条路与这里的录音文件无关,见 `final_asr.py`。）
3. **落盘格式要能被脚本读。** 一个 JSON, 字段名直白, 不要嵌套太深。

采什么
------
*音频*  : 逐块累计峰值/RMS/波峰因数 → 电平分布、动态范围
*分段*  : 每段的时长、电平、波峰因数、VAD 判定、文本、ASR 耗时/
          用了哪个模型/是否回退/平均 logprob/词数/有无句末标点
*流水线*: 首字中文延迟（草稿 `lag_s` / 定稿 `translation_latency`）、定稿延迟、翻译失败、
          云端降级、退化回退次数
*资源*  : CPU 秒(整段 + 折算实时占比)、峰值内存
*设备*  : ⭐ 3.10（`device` 块）—— 磁盘余量/总量、我们自己的体积（sessions/ ·
          ~/.classlive/ · ~/models/，收尾一次 + `~/.classlive` 顶层前 5 大）、
          供电（电池 % / AC / 低电量模式 / 热压力）、机器（型号 / 性能核 / 能效核 /
          开机时长 / 显示器）、输入设备（名字 / 采样率 / 通道）、网络类型
          （Wi-Fi / 以太网 / 无）、语言 / 时区。开课与收尾各一份 + 中间每 10 分钟
          一份便宜样本（搭主循环既有的设备定时器，**不新起线程/轮询**）
*能耗*  : 可见/不可见两档的能耗(J)/唤醒次数/CPU 秒/墙钟 + pump 各档时长（3.9.8 ①，`energy.py`）
*唤醒*  : `streamq` 每条 item 从 put 到 drain 的停留时间 p50/p90/p99/max（3.9.8 ②）
*补采*  : 跨段合并 / 课后补译的**原文**（3.9.8 ③）；收音断档与系统睡眠（3.9.8 ④）；
          字幕可见行数 / 档位行数 / 面板宽（3.9.8 ⑤）
*收尾*  : VAD 诊断原文(report())、会话文件路径

⚠️ **隐私口径（3.10 `device` 块）**：只收硬件 / 环境的**画像** —— 没有序列号、
   主机名、用户名、SSID、IP、MAC；体积扫描只 stat **我们自己的目录**，报告里只出现
   我们自己的目录名（`sessions/` · `~/.classlive/` · `~/models/` 的顶层子项）。
⚠️ **3.10.1 诊断包（`make_extras`）口径不同**：作者的测试者都授权了全量上传 ——
   日志、崩溃报告、git 状态里的**绝对路径（含用户名）原样保留**；只抹凭据形状（`redact_secrets`）。

用法
----
    cl test                     # 悬浮窗 + 测试模式（**默认留音频**，见下）
    cl test --no-record-audio   # 这节不留音频

⚠️⚠️ **2026-09-30 又翻了一次默认值**（作者拍板）：
   **测试模式下默认录**，正常 `cl` **仍然一个字都不录**。
   ⚠️ 这与 2026-09-28 那次（把默认从"录"改成"不录"）**不冲突** ——
      那次针对的是**正常上课那条路**，它**一个字没动**。
   ⚠️ 翻了之后的代价要记住：**`cl test` 一开就录**，所以披露（跟同学说一声）
      必须在**开课之前**做，不是课后补。
   音频格式见 `AUDIO_SEG_S` / `AUDIO_OPUS_BITRATE`（分段 Opus 24k，约 9–13MB/50 分钟；后者是没 ffmpeg 时的 soundfile 兜底）。
"""
from __future__ import annotations

import atexit
import collections
import functools
import json
import os
import pathlib
import queue
import re
import resource
import shutil
import subprocess
import threading

import models
import upload as upload_mod
from asr import is_degenerate as _is_degenerate
import sys
import time
import wave

import numpy as np
import feature_usage

SR = 16000

#: ⭐ 录音**分段**长度（秒）。每 10 分钟一个文件。
#: ⚠️ 切点按**样本数**整除，**不按墙钟** —— 按墙钟会在段与段之间丢样本
#:    （`note_chunk` 一次来一整块，落在边界上的那块会被整块归到某一边）。
AUDIO_SEG_S = 600

#: Opus 码率。⚠️ 依据与**诚实前提**（`docs/PLAN-test-mode.md` §5.2）：
#: NoLACE(Amazon 2024) 测得 Opus 20k 在 LibriSpeech clean 上 WER 2.03%（无损 2.01%）；
#: Khare 2020：16k → +12.6% / 32k → +6.6%。
#: ⚠️ **那些全是朗读或远场数据，没有一条是教室噪声录音** → 这是**外推**，不是实测背书。
#: → 24k 起步、**不要低于 16**。
AUDIO_OPUS_BITRATE = "24k"
#: soundfile 兜底的 Opus 档位。0.88 是 `RESEARCH-cloud-asr.md` §15 量过的那一档
#: （Groq WER 10.2% / 漏 0.4%，与 ffmpeg 24k 的 10.1% / 0.4% 打平）—— 这些录音要拿去做评测，音质不能再省。
AUDIO_SF_LEVEL = 0.88

# ---- 3.9.8 新增采集（六组）的常量 ----
#: ② 唤醒延迟：`streamq` 逐条停留时间的上限。一节课几千条 × 一个 float，几十 KB；
#: 封顶只为防「某条路把同一句重复投一万次」时内存失控。
DWELL_MAX = 50000
#: ③ merge / backfill 原文的条数上限（一节课触发次数远低于此；封顶防异常膨胀）。
TEXT_ITEMS_MAX = 300
#: ④ 相邻两块音频的墙钟间隔超过它就记一次**断档**。
CAPTURE_GAP_S = 1.0
#: U1-A 主循环卡顿探针：一轮（不含刻意让步）≥ 这么久算一次卡顿；再按 1 s / 3 s 分档计数。
LOOP_STALL_S = 0.3
LOOP_STALL_BANDS = (0.3, 1.0, 3.0)
#: U1-A 卡顿明细只留最长的这么多条（计数与总秒数始终如实累加）。
LOOP_STALLS_MAX = 50
#: U1-A 主循环各步的固定顺序（`note_loop` 收元组时按它配名字）。
LOOP_PHASES = ("poll", "feed", "accept", "drain", "device", "pump")
#: ④ 断档列表的条数上限（总数与总时长不受它限制，始终如实累加）。
CAPTURE_GAPS_MAX = 50
#: ⑥ `by_idle` 的分界（毫秒）：`< 7 s` = 上一句刚翻完没多久（长连接多半还热着）；
#: `>= 7 s` = 已经隔了 macOS / httpx 默认 keepalive 之外的一段时间（连接可能已重开）。
IDLE_SPLIT_MS = 7000.0
#: ⑤ 面板宽度 p50 用的样本上限（每秒最多一个，一节课 ≤ ~3600 个）。
VIEW_W_MAX = 20000

# ---- ⭐ 3.10 设备/环境块（`device`）的常量 ----
#: ⏱ 便宜样本的间隔（秒）：开课 / 收尾各一份全量，中间每 10 分钟一份便宜的
#: （低电量模式 / 热压力 / 网络类型）。**搭主循环既有的设备探查定时器**
#: （`main` 的 `_dev` tick，2 s 一次）—— 不新起线程、不新起轮询。
DEVICE_SAMPLE_S = 600.0
#: 课中那份**临时报告快照**的预算（毫秒）。实测（50 分钟合成会话：250 段 /
#: 400 事件 / 几块，本机）：构建 + 序列化 **4.6–9.7 ms**、**~170 KB** —— 一次快照
#: 超过它就**不再采**：每 10 分钟一次的活也不许失控（快照只是"最坏情况下好过
#: 没有"，不值得花大钱）。见 `TestSession._snapshot_report`。
PROVISIONAL_MAX_MS = 50.0
#: 收尾体积扫描的**总预算**（秒）：`~/.classlive` 在本机 4.9 GB / 6.1 万个文件
#: （实测走一遍 0.48 s），别人的机器可能更慢 —— 超预算就停，已经量到的照报，
#: 标 `partial: true`。
FOOTPRINT_BUDGET_S = 5.0
#: 只读子进程（`sysctl` / `pmset`）的超时（秒）。⚠️ 子进程**只有 start/end 两处**会调
#: —— 10 分钟的 ⏱ 样本全部走进程内 API（见 `device_cheap`）。
PROBE_TIMEOUT_S = 2.0


def _sf_opus(wav: pathlib.Path, opus: pathlib.Path) -> str | None:
    """不靠 ffmpeg 把一段 wav 编成 Ogg/Opus。成功返回 None，失败返回一句原因（不抛）。
    分块读写：600 s 一段整读是 38 MB 的 float32，没必要。"""
    try:
        import soundfile as sf
        with sf.SoundFile(str(wav)) as fi, sf.SoundFile(
                str(opus), "w", samplerate=SR, channels=1, format="OGG", subtype="OPUS",
                compression_level=AUDIO_SF_LEVEL) as fo:
            for blk in fi.blocks(blocksize=SR * 10, dtype="float32"):
                fo.write(blk)
        return None
    except Exception as e:                               # noqa: BLE001
        return f"{type(e).__name__}: {str(e)[:100]}"


def _opus_ok(p: pathlib.Path) -> bool:
    """一个 opus 分段**真的可用吗**：非空 + Ogg/Opus 头。

    ⚠️⚠️ 这是「转成了才删 wav」那句判据的**唯一实现** —— 原来是
       `exists() and size>0`，而**被杀在写文件中间的 opus 完全可能 size>0**
       （Ogg 头先落盘、正文半截）→ 删掉 wav = 永久丢一段音频。
       判据加"头对不对"：`OggS` 容器 + `OpusHead` 识别块，两条都在才算数。
    ⚠️ 只看**头**，不整文件解码：600 s 的段解码一遍要十几秒，而收尾这条路上
       每个分段都要问一次。半截**正文**的检测交给 `soundfile` 那条兜底路自己
       （它写成功就意味着解码器认），以及上传端的完整性。
    """
    try:
        if not p.is_file() or p.stat().st_size <= 0:
            return False
        with open(p, "rb") as f:
            head = f.read(64)
        return head[:4] == b"OggS" and b"OpusHead" in head
    except OSError:
        return False


def transcode_one(wav: pathlib.Path, opus: pathlib.Path | None = None,
                  *, delete: bool = True) -> tuple:
    """**一段** wav → Opus。返回 `(opus 路径 | None, 原因串)`。永不抛。

    - ffmpeg 优先（同段实测 4.3 s），失败 / 不存在 → `_sf_opus` 兜底（15.8 s）。
    - ⭐⭐ **wav 只在 opus 验过（`_opus_ok`）之后才删**；半截的 opus 删掉，
      wav 留着 —— 宁可占地方，也别丢音频（原来只看 size>0，见 `_opus_ok`）。
    - `delete=False`：**不删 wav**，只产出 opus —— 后台工人用这一档。删除留给
      收尾的 reconciliation（见 `finish`）：这样"后台还在转、收尾已经列好清单"
      这个竞态里，**wav 一定还在盘上**，最坏是多传一份，绝不丢一段。
    - 原因串：`""` = ffmpeg 那条就成功了；非空 = 描述 ffmpeg/soundfile 怎么失败的
      （收尾那条路拿它记 `events`，见 `_to_opus`）。

    ⚠️ 模块级（不是 `TestSession` 的方法）：**崩溃补传**也要它 ——
       `upload.recover_pending(transcode=transcode_one)` 在后台把上次没转完的
       残段转掉，而不是原样传 wav（一位测试者 7 节课 610 MB wav 就是这么来的）。
    """
    opus = opus or wav.with_suffix(".opus")
    why = ""
    try:
        pr = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(wav),
             "-c:a", "libopus", "-b:a", AUDIO_OPUS_BITRATE,
             "-ac", "1", "-ar", str(SR), str(opus)],
            capture_output=True, timeout=180)
        if pr.returncode == 0 and _opus_ok(opus):
            if delete:
                wav.unlink(missing_ok=True)              # ⚠️ 验过了才删
            return opus, ""
        why = f"rc={pr.returncode} {pr.stderr.decode('utf-8', 'ignore')[:100]}"
    except Exception as e:                               # noqa: BLE001
        why = f"{type(e).__name__}: {str(e)[:100]}"
    # 兜底：ffmpeg 不在 / 失败
    err = _sf_opus(wav, opus)
    if err is None and _opus_ok(opus):
        if delete:
            wav.unlink(missing_ok=True)                  # ⚠️ 验过了才删
        return opus, f"ffmpeg {why}"
    try:
        opus.unlink(missing_ok=True)                     # 半截的别留着冒充成品
    except OSError:
        pass
    return None, f"ffmpeg {why} · soundfile {err}"


#: 收尾时最多**等后台上传工人多久**（秒）。它是收尾这条路上唯一"等一个后台线程"
#: 的地方 —— 超时就把没碰过的 wav 原样留下（`_to_opus(skip=...)`），宁可传 wav，
#: 也不把收尾卡死。实测一段 600 s 的 wav 转完 ≤ 16 s，正常等它几秒就完。
TRANSCODE_DRAIN_S = 120.0


class _TranscodeWorker:
    """**一段一段**在后台把转好的 wav 变成 Opus 的工人（`_rotate_wav` 每转一段喂一个）。

    ## 为什么要有它

    原来转码**全部**堆在收尾：50 分钟 = 5 段 × 15.8 s（soundfile 兜底、4 线程）
    ≈ 30 s 的纯等待。而 10-14 一节真课：收尾转码途中进程被合盖/退出打断 →
    `.001.opus` 生成了、`.001.wav` 没删 → 那一段音频**两个名字都留着**，
    而上传只传得上其中一个。段一转完就转掉，收尾只剩最后一段（和失败过的）。

    ## 纪律（都写在判据里）

    - **一个线程、按顺序**（`queue.Queue`）—— 转码是 CPU 活，上课期间跟 ASR /
      翻译抢核会直接拉高字幕延迟。收尾那条路的 4 线程并行**不在这里**（见 `_to_opus`）。
    - **低优先级**：线程自己降到 background QoS（`_set_background_qos`，ctypes 调
      `pthread_set_qos_class_self_np`）。⚠️ **不用 `os.nice`** —— 那是**进程级**的，
      会把录课 / ASR 一起降下去，不是我们要的。
    - **永不抛**、**失败留 wav**（`transcode_one` 自己守着）。
    - ⭐⭐ **工人自己不删 wav**（`transcode_one(delete=False)`）：删除只发生在收尾的
      reconciliation 里（`finish` 拿到**验过的 opus** 才删对应的 wav）。这样"工人还在
      转、收尾已经列好清单"那个竞态里，**wav 一定还在盘上** —— 最坏是多传一份，
      绝不丢一段音频。
    - **`drain()` 有上限**：收尾最多等 `TRANSCODE_DRAIN_S`；超时 `stop()` 收摊，
      没碰过的 wav 原样交给上传（宁可传 wav，不丢音频）。
    """

    def __init__(self, transcode=transcode_one, *, log=None, on_done=None):
        self._transcode = transcode
        self._log = log
        #: ⭐ 2026-12-10：每转好一段 opus 回调一次（`TestSession._opus_ready` ——
        #:    并进上传条目、叫醒上课上传线程）。**回调里永不做重活**（跑在转码线程上）。
        self._on_done = on_done
        self._q: queue.Queue = queue.Queue()
        self._th: threading.Thread | None = None
        self._busy: pathlib.Path | None = None      # 正在转的那段（drain/unfinished 用）
        self._done: list[pathlib.Path] = []
        self._stop = threading.Event()
        self._mu = threading.Lock()                 # 护 `_busy` / `_done` 两个小状态

    # ---- 喂 / 等 ----
    def submit(self, wav: pathlib.Path) -> None:
        """排队（第一个 submit 才真的起线程）。永不抛。"""
        try:
            if self._stop.is_set():
                return
            self._q.put(pathlib.Path(wav))
            self._ensure_thread()
        except Exception:                                # noqa: BLE001
            self._warn("⚠ 转码工人排不进队（这一段留到收尾一起转）")

    def drain(self, timeout_s: float = TRANSCODE_DRAIN_S) -> None:
        """等它把排队的做完（**有上限**）。超时就 `stop()` 收摊，绝不死等。"""
        deadline = time.monotonic() + max(0.0, timeout_s)
        while time.monotonic() < deadline:
            if self._q.empty() and not self._busy_path():
                return
            time.sleep(0.1)
        if self._q.empty() and not self._busy_path():
            return
        self._warn(f"⚠ 后台转码没等完（>{timeout_s:.0f}s）—— 剩下的 wav 原样上传")
        self.stop()

    def stop(self) -> None:
        """收摊：不再接新活，工人做完手上那段就退。**不 join**（它是 daemon）。"""
        self._stop.set()

    # ---- 只读（收尾拼 `audio_files` 用）----
    def finished(self) -> list:
        """已经转好的 opus 路径（快照）。"""
        with self._mu:
            return list(self._done)

    def unfinished(self) -> list:
        """**还没转成**的 wav 路径（排队中 + 手上那段）—— 收尾跳开它们，别两头转。"""
        out = []
        while True:                                      # Queue 没有 peek；捞出来再放回去
            try:
                out.append(self._q.get_nowait())
            except Exception:                            # noqa: BLE001
                break
        for p in out:
            self._q.put(p)
        b = self._busy_path()
        if b is not None:
            out.append(b)
        return out

    def _busy_path(self):
        with self._mu:
            return self._busy

    def _warn(self, msg: str) -> None:
        if self._log is not None:
            try:
                self._log(msg)
            except Exception:                            # noqa: BLE001
                pass

    def _ensure_thread(self) -> None:
        if self._th is not None and self._th.is_alive():
            return
        self._th = threading.Thread(target=self._run, daemon=True,
                                    name="cl-transcode")
        self._th.start()

    def _run(self) -> None:
        _set_background_qos()
        while not self._stop.is_set():
            try:
                wav = self._q.get(timeout=0.5)
            except Exception:                            # noqa: BLE001  Queue.Empty
                continue
            if self._stop.is_set():
                return
            with self._mu:
                self._busy = wav
            try:
                # ⚠️ `delete=False` —— wav 归收尾的 reconciliation 删（见类 docstring）
                opus, why = self._transcode(wav, delete=False)
                if opus is not None:
                    with self._mu:
                        self._done.append(opus)
                    if self._on_done is not None:
                        try:
                            self._on_done(opus)   # 上课上传：转好一段就排一段（永不抛）
                        except Exception:                                # noqa: BLE001
                            pass
                else:
                    self._warn(f"⚠ 后台转码没成（{wav.name}）：{why[:120]}")
            except Exception as e:                       # noqa: BLE001
                self._warn(f"⚠ 后台转码崩了（{wav.name}）：{type(e).__name__}")
            finally:
                with self._mu:
                    self._busy = None


#: `QOS_CLASS_BACKGROUND`（`sys/qos.h`：`QOS_CLASS_BACKGROUND = 0x09`）。
_QOS_BACKGROUND = 0x09
_QOS_BOUND: dict = {}


def _set_background_qos() -> bool:
    """把**当前线程**降到 background QoS。拿不到就什么都不做（返回 False）。永不抛。

    ⚠️ 是**线程级**的（`pthread_set_qos_class_self_np`）：只降这个转码线程。
       `os.nice` 是进程级的，会把录课 / ASR 一起降 —— 那条路**不用**。
    ⚠️ 绑定结果缓存（`_QOS_BOUND`）：判据要能在非 macOS / 绑定失败时静默降级。
    """
    if "fn" not in _QOS_BOUND:
        try:
            import ctypes
            lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
            fn = lib.pthread_set_qos_class_self_np
            fn.restype = ctypes.c_int
            fn.argtypes = [ctypes.c_int, ctypes.c_int]
            _QOS_BOUND["fn"] = fn
        except Exception:                                # noqa: BLE001
            _QOS_BOUND["fn"] = None
    fn = _QOS_BOUND["fn"]
    if fn is None:
        return False
    try:
        return fn(_QOS_BACKGROUND, 0) == 0
    except Exception:                                    # noqa: BLE001
        return False


#: ⭐ 3.11：`report.json` 的 schema 版本。字段改名/改口径时 +1 —— 下次不用靠字段嗅探
#: 去猜「这份报告是哪一代的」。v2 = 3.11 的重连/掉线/复习层/Jev 计数那一批。
REPORT_VERSION = 2


#: `TestSession.note_block()` 认的名字（见那个方法的 docstring）。
#: ⚠️ **多一格就在这儿加一行** —— 名字打错**不会**静默建键，会进 `events` 报一声。
#: 每一项都是「一整份快照」，与 `note_event` 的时间轴事件分工不同。
BLOCKS = frozenset({
    "norm",     # `capture.PeakNormalizer.stats()` —— 归一化**之前**的电平
    "vad",      # `vad.Segmenter.diag` —— 断句 / 12s 硬切 / 丢弃
    "live",     # `live_summary.LiveSummarizer.stats()` —— 窗口/章/Jev/积压
    "terms",    # 术语注入条数（core / always / scored）
    "net_tr",   # ⭐ 2026-11-30：翻译请求连接计时（新建/复用占比、TCP/TLS、响应头、首字、空闲间隔；`net_timing`）
    "ui",       # UI 使用度（纲要开了几次、点了哪些按钮）
    "backfill",  # 🩹 漏译句课后补译的计数 `{need, done}`（`backfill.backfill_entries`）
    "counts",   # ⭐ 2026-11-02：三档句数 `{entries_raw, entries_after_merge, entries_rendered, merged}`
                #             （`ObsidianWriter.entry_counts()`）—— 页脚与转录块对不上时靠它对账
    "merge",    # 跨段半句合并的计数 `{triggered, replaced, failed}` + `items`（3.9.7 第 4 项 / 3.9.8 ③）
    "system",   # 机器画像 `{ram_gb, chip, macos, arch, draft_engine, draft_reason}`（`system_info`）
    "energy",   # ⭐ 3.9.8 ①：可见/隐藏分桶的能耗/唤醒/CPU + pump 各档时长（`energy.EnergyProbe`）
    "capture",  # ⭐ 3.9.8 ④：收音断档（墙钟 vs 音频秒）+ 断档列表（`note_chunk` 累计）
    "region_probe",  # ⭐ Soniox 多地区路由：探测结果 + 决策（`region_route.Router.snapshot()`）
    # ⭐ 3.10：Soniox 实时流的生产量具 —— engine / 退回原因 / 封口句数 + 上移延迟 /
    #          术语进 context 数与被截数（`stream_asr.StreamASR.metrics()` 的产物）。
    #          没建流（`stream is None`）时这一块**缺席** = 这节课没用 Soniox。
    "stream",
    "semantic_seal",  # ⭐ 3.10.6：语意封口计数 `{calls, errors, semantic, cap, no_cut, stale}`
                      #             （`semantic_seal.SemanticSealer.stats`，`main.py:4092` 已在传）
    "update",   # ⭐ 3.11.6：开课前那次更新检查 `{check_ok, error, behind, current, latest,
                #             route, mode, checked_at}`（`update.check_state()`）——
                #             答「查过没查、走的哪条代理路、为什么没装」。没查过 = `{"check_ok": null}`
    "duty",     # 「一些事儿」计数（`main._duty_stats()`：认出 / 记下 / 忽略 / 漏处理）
    "jev",      # ⭐ 3.10.6：Jev 最后一次失败 `{provider, error, at}` +
                #             ⭐ 3.11：`{calls, fail}`（`keypoints.stats()`）—— 全失败时靠它区分 401/429/连不上
    "review",   # ⭐ 3.11：复习层分块成败 `{review_total, review_ok, review_failed, review_generated}`
                #             （`obsidian_writer.note_stats()`）—— 0/N 失败从这里一眼看出来
    "deps",     # ⭐ 3.10.1：依赖现状（`update.deps_diag()`：缺哪些包 / uv 在不在 / 指纹戳）
    "device",   # ⭐ 3.10：设备/环境画像 —— `{start, end, samples}`（磁盘/供电/机器/
                #           显示器/音频/网络/语言 + 我们自己的体积）。见 `device_start`
                #           / `device_cheap` / `device_end`（start 与 end 各一份全量，
                #           中间每 `DEVICE_SAMPLE_S` 一份便宜样本）。
    "upload_live",  # ⭐ 2026-12-10：上课中限速上传的账 `{seg_sent, seg_failed, seg_aborted,
                    #             bytes_ok, sends, avg_bps}`（`upload.LiveUploader.summary()`）——
                    #             一节课边上课边传了多少、止损了几次从这里一眼看出来。
})

#: `note_event(..., data=…)` 最多几个字段（`_small_data`；功能使用度一条也就 1–2 个）。
_DATA_MAX_KEYS = 8


def system_info(draft_name: str = "", draft_reason: str = "") -> dict:
    """机器画像（3.9.7）：内存 / 芯片 / 系统版本 + 实际用的草稿引擎与理由。**永不抛**。

    为什么要：本地识别模型（Nemotron）装了没有 / 用没用上 / 为什么没用上，是判断
    「云端失败时有没有本地兜底」的唯一线索。没有这块就答不了「用户里有没有没装模型的
    机器、值不值得为它优化」（2026-10-16：7 节用户报告里一条都查不到）。
    ⚠️ 2026-11-20（桌面 D1）：内存门已删、本地也只剩这一个模型 —— `draft_reason` 现在说的
       是「没装 / 关了 / 加载失败」，不再是「内存不够」。（字段名保留，老报告照样能读。）
    只有硬件型号与版本号，没有序列号 / 主机名 / 用户名。
    """
    import platform
    import subprocess
    out = {"draft_engine": draft_name or "", "draft_reason": draft_reason or ""}
    try:
        out["ram_gb"] = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
    except Exception:                                    # noqa: BLE001
        out["ram_gb"] = None
    try:
        out["chip"] = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                                     capture_output=True, text=True, timeout=2).stdout.strip()
    except Exception:                                    # noqa: BLE001
        out["chip"] = ""
    try:
        out["macos"] = platform.mac_ver()[0]
        out["arch"] = platform.machine()
    except Exception:                                    # noqa: BLE001
        out["macos"] = out["arch"] = ""
    return out


def _small_data(data) -> dict:
    """`note_event(..., data=…)` 的**落盘前那道闸**：只留能进报告的小值。

    ⚠️ **它管形状与长度，不是内容白名单**：`feature.*` 事件的字段由
       `feature_usage.clean()` 卡死（`note_event` 里落盘前还会再拦一次）；
       这一层管的是"别让一整段正文进 JSON"。
    ⚠️ 数字 / 布尔 / ≤24 字的串 / ≤8 个短串的列表；其余（嵌套、长文本、对象）丢掉。
    """
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in list(data.items())[:_DATA_MAX_KEYS]:
        if isinstance(v, bool) or isinstance(v, (int, float)):
            out[str(k)[:24]] = v
        elif isinstance(v, str):
            out[str(k)[:24]] = v[:24]
        elif (isinstance(v, (list, tuple)) and len(v) <= 8
                and all(isinstance(x, str) for x in v)):
            out[str(k)[:24]] = [x[:24] for x in v]
    return out


def pcts(vals) -> dict | None:
    """一串数 → `{"p50": …, "p90": …}`；**一个数都没有 → `None`**。纯函数。

    ⚠️ 空的时候给 `None` 不给 `0`（同 `asr.final_empty_pct` 的规矩）：`0` 会被读成
       「延迟为零毫秒」，那是另一个意思。
    """
    if not vals:
        return None
    a = np.asarray(list(vals), dtype=float)
    return {"p50": round(float(np.percentile(a, 50)), 1),
            "p90": round(float(np.percentile(a, 90)), 1)}


def latency_summary(rows) -> dict:
    """逐句译文延迟 → `translation_latency` 汇总。纯函数（判据直接调它）。

    `rows` = `[{"zh_first_ms", "zh_done_ms", "seg_to_zh_ms", "model", "idle_before_ms"}, …]`
    （`note_translate` 收的），一条一句定稿。

    ⚠️ `n` = **真的等到过中文首字**的句数：断网 / 空译文那些不进 `n`、也不进
       `by_model` —— 报一个引擎名会让人以为它们翻出来了。
    ⚠️ `zh_done_ms` 只落在 `.live.jsonl` 的逐句行里，这里不汇总（第 3 项要的就是
       `zh_first_ms` / `seg_to_zh_ms` 两条：前者量翻译，后者是**用户真正等的时间**）。
    ⭐ 3.9.8 ⑥：`by_idle` 按「距上一次定稿翻译**结束**多久」把 `zh_first_ms` 分两桶
       （`< IDLE_SPLIT_MS` / `>=`）—— 答的是「60 s 长连接保活在真课上有没有省下首字延迟」。
       ⚠️ `idle_before_ms` 为 `None`（第一次调用 / 拿不到）的句子**不进任何一桶**：
          把它们塞进 `lt7s` 会把"首次冷启动"混进"刚翻过又翻"那一档。
    """
    first = [r.get("zh_first_ms") for r in rows if r.get("zh_first_ms") is not None]
    seg = [r.get("seg_to_zh_ms") for r in rows if r.get("seg_to_zh_ms") is not None]
    by_model = collections.Counter(r.get("model") or "" for r in rows)
    by_model.pop("", None)

    def _idle_bucket(r):
        v = r.get("idle_before_ms")
        if v is None:
            return None
        return float(v) < IDLE_SPLIT_MS

    lt = [r["zh_first_ms"] for r in rows
          if r.get("zh_first_ms") is not None and _idle_bucket(r) is True]
    ge = [r["zh_first_ms"] for r in rows
          if r.get("zh_first_ms") is not None and _idle_bucket(r) is False]
    return {"n": len(first),
            "zh_first_ms": pcts(first),
            "seg_to_zh_ms": pcts(seg),
            "by_idle": {"lt7s": pcts(lt), "ge7s": pcts(ge)},
            "by_model": dict(by_model.most_common())}


def dwell_summary(vals) -> dict | None:
    """`streamq` 每条 item 的停留时间（毫秒）→ `{n, p50, p90, p99, max}`。纯函数。

    回答 3.9.8 ② 那个问题：空闲档 0.1 s / 隐藏档 0.25 s 有没有把字幕上屏拖慢？
    ⚠️ 一个数都没有 → `None` 不给 `0`（同 `pcts` 的规矩）。
    """
    if not vals:
        return None
    a = np.asarray(list(vals), dtype=float)
    return {"n": int(a.size),
            "p50": round(float(np.percentile(a, 50)), 1),
            "p90": round(float(np.percentile(a, 90)), 1),
            "p99": round(float(np.percentile(a, 99)), 1),
            "max": round(float(a.max()), 1)}


#: 静默采集最多为**每个方法**记几条异常 —— 热路径上失败会一秒刷几十次，
#: 全记会把 `events` 撑爆、也会把真正的时间轴事件挤没。超出的只累加计数。
_SAFE_MAX_PER_FN = 2


def _safe(fn):
    """任何采集失败都吞掉 —— 记录是"锦上添花", 绝不能把课搞崩。

    ⚠️ 2026-09-30 改：**吞掉，但不再无声**（`PLAN-test-mode.md` 采集面 ⑥）。
       原来纯 `return None` 的后果是「采集坏了」和「本来就没数据」在报告里
       **长得一模一样** —— 那正是这一格要修的东西。
    ⚠️ 但**不能出声到刷屏**：热路径（`note_chunk` 每 0.1 秒一次）一失败就是
       一秒几十条 → **每个方法最多记 `_SAFE_MAX_PER_FN` 条**，之后只计数。
    ⚠️ 而且**「不许把课搞崩」这条一个字不变**：整个包装体仍然只吞不抛，
       连记账自己失败都再吞一层（然后彻底闭嘴）。
    """
    name = getattr(fn, "__name__", "?")

    @functools.wraps(fn)          # 保留签名: 测试按 `inspect.signature` 钉调用方传的关键字(§X1)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except Exception as e:                            # noqa: BLE001
            try:
                slf = a[0] if a else None
                bad = slf._safe_bad
                bad[name] = bad.get(name, 0) + 1
                if bad[name] <= _SAFE_MAX_PER_FN:
                    slf.events.append({
                        "t": round(time.monotonic() - slf.t0, 2),
                        "kind": "safe_exc",
                        "detail": f"{name}: {type(e).__name__}: {str(e)[:120]}"})
            except Exception:                             # noqa: BLE001
                pass
            return None
    return wrapper


def _safe_loud(fn):
    """与 `_safe` 同一件事，**但失败要出声**。

    ⚠️ 专给「写最终报告」那种步骤用（2026-09-28 审查指出）：它失败之后用户
       **什么都拿不到**，而 `@_safe` 会连一句话都不留 —— 屏上就只有"跑了测试模式、
       没有任何报告"。热路径上的采集（逐块电平之类）仍然用静默那版，
       否则一秒钟能刷一屏。
    """
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except Exception as e:                            # noqa: BLE001
            print(f"⚠ {fn.__name__} 失败：{type(e).__name__}: {e}"
                  f" —— 这次的测试报告没写成", flush=True)
            return None
    return wrapper


def collect_env() -> dict:
    """环境快照 —— 没有它, 对方发来的报告里"为什么他的数不一样"无从判断。"""
    import platform

    def pkg(name):
        try:
            import importlib.metadata as md
            return md.version(name)
        except Exception:                                 # noqa: BLE001
            return None

    models_sz = {}
    # ⚠️ 目录名从注册表来 —— 这里原来是**抄死的三个字面量**
    #    （`models.py` 的文件头把这一处点名了）。换一个模型目录名就得记得改这里，
    #    而忘了改的症状是「报告里某个模型体积是 None」，不报错。
    # R12：必需模型缺了要如实报 None；可选模型（Whisper 现在可选）**在盘上才报**。
    for _m in models.MODELS:
        d = models.basename_of(_m.key)
        if not d:                                         # 住在 ~/models 之外的（如 HF cache 里的 Qwen3）
            continue
        p = pathlib.Path(os.path.expanduser(models.MODELS_ROOT)) / d
        if not _m.required and not p.exists():
            continue
        models_sz[d] = (round(sum(f.stat().st_size for f in p.rglob("*")
                                  if f.is_file()) / 1e6, 1) if p.exists() else None)
    try:
        import subprocess
        root = pathlib.Path(__file__).resolve().parent
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                                capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:                                     # noqa: BLE001
        commit = ""
    return {
        "os": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "python": platform.python_version(),
        "classlive_version": (pathlib.Path(__file__).with_name("VERSION")
                              .read_text(encoding="utf-8").strip()
                              if pathlib.Path(__file__).with_name("VERSION").exists() else "?"),
        "git_commit": commit,
        "packages": {n: pkg(n) for n in
                     ("sherpa-onnx", "numpy", "sounddevice", "mlx-lm", "httpx", "soundfile")},
        "models_mb": models_sz,
    }


# ══════════════════════════════════════════════════════════════════════════
# ⭐ 3.10 `device` 块：设备/环境画像（开课 / 收尾 / ⏱ 每 10 分钟）
#
# 回答的全是**规划题**：包和模型还能做多大（磁盘）、用户跑在电池上吗（供电）、
# 低端 Mac 有多少（核数/内存/显示器）、教室的输入设备和网络是什么（音频/网络）。
# 三条纪律与模块头一致，这里更严：
#   · 每个值**各自** try/except，失败 = null（不是 0），绝不带走上课；
#   · 子进程（`sysctl` / `pmset`）≤ `PROBE_TIMEOUT_S` 秒，且**只有 start/end** 会调；
#     10 分钟的 ⏱ 样本全走进程内 API（Foundation / ctypes / AppKit）；
#   · **隐私**：没有序列号 / 主机名 / 用户名 / SSID / IP / MAC；体积扫描只 stat
#     我们自己的目录（见模块头「隐私口径」）。
# ══════════════════════════════════════════════════════════════════════════


def _run_read(cmd, *, timeout: float = PROBE_TIMEOUT_S) -> str | None:
    """只读子进程 → stdout；失败 / 超时 / 非零退出 → `None`。**绝不抛**。"""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout if r.returncode == 0 else None
    except Exception:                                         # noqa: BLE001
        return None


def _sysctl(name: str) -> str | None:
    """`sysctl -n <name>` → 去空白的值；拿不到（含 Intel 上不存在的 perflevel）→ `None`。"""
    out = _run_read(["sysctl", "-n", name])
    return out.strip() if out else None


def _guard(fn, *a, **kw):
    """跑一个采集器：**任何异常 → `None`**。每个值各自兜底（见 `device_start`）。

    ⚠️ 这一层与模块头的 `_safe` 是两件事：`_safe` 管"整个方法不许把课带崩"，
       这一层管"一个值采不到 = 那个值是 null，别的值照采"。
    """
    try:
        return fn(*a, **kw)
    except Exception:                                         # noqa: BLE001
        return None


def _disk(home=None, *, usage=None) -> dict:
    """home 所在卷的余量 / 总量（GB）。`usage` 可注入（判据传假的，不碰真盘）。

    ⚠️ 用 `shutil.disk_usage`（一次 statvfs，微秒级）；失败 → 两个 `None`（不是 0）。
    """
    try:
        u = (usage or shutil.disk_usage)(home or pathlib.Path.home())
        return {"free_gb": round(u.free / 1e9, 1), "total_gb": round(u.total / 1e9, 1)}
    except Exception:                                         # noqa: BLE001
        return {"free_gb": None, "total_gb": None}


def parse_pmset(text: str) -> dict:
    """`pmset -g batt` 的文本 → 供电快照。**纯函数**（判据喂三种样本）。

    - `Now drawing from 'AC Power'` / `'Battery Power'` → `power`（"AC" / "battery"）
    - `…\t83%; discharging; 4:12 remaining present: true` → `battery_pct` + `battery_state`
      （状态词**原样**留：charging / discharging / charged / "AC attached" /
      "finishing charge" —— 别在这里做闭集，macOS 换词比我们快）
    - ⚠️ **台式机只有第一行**（没有电池行）→ 电量与状态都是 `None`（**不是 0**：
      "没电池" 与 "电量 0%" 是两件事）。
    """
    out = {"power": None, "battery_pct": None, "battery_state": None}
    m = re.search(r"drawing from '([^']*)'", text or "")
    if m:
        src = m.group(1).strip().lower()
        out["power"] = "AC" if "ac" in src else ("battery" if "batt" in src else src)
    m = re.search(r"(\d+)%;\s*([^;]+);", text or "")
    if m:
        out["battery_pct"] = int(m.group(1))
        out["battery_state"] = m.group(2).strip()
    return out


def _ns_power() -> dict:
    """进程内的两个免费读数（**无子进程**，⏱ 用）：低电量模式 / 热压力。

    - `isLowPowerModeEnabled()` → 用户开着「低电量模式」时 CPU 会被压（能耗数据要能分档）
    - `thermalState()` → 0/1/2/3 = nominal / fair / serious / critical（macOS 热压力档；
      机器烫到降频时，这节课的延迟数就不能当"正常水平"读）
    拿不到 → 两个 `None`。**绝不抛**。
    """
    out = {"low_power_mode": None, "thermal": None}
    try:
        from Foundation import NSProcessInfo
        pi = NSProcessInfo.processInfo()
        out["low_power_mode"] = bool(pi.isLowPowerModeEnabled())
        st = int(pi.thermalState())
        out["thermal"] = {0: "nominal", 1: "fair", 2: "serious",
                          3: "critical"}.get(st, str(st))
    except Exception:                                         # noqa: BLE001
        pass
    return out


def _power_full() -> dict:
    """完整供电快照（start/end）：`pmset` 的电池读数 + 进程内那两个。**绝不抛**。"""
    out = dict(parse_pmset(_run_read(["pmset", "-g", "batt"]) or ""))
    out.update(_ns_power())
    return out


def _machine() -> dict:
    """机器画像（start）：型号 / 性能核 / 能效核 / 开机多久。**绝不抛**。

    ⚠️ `hw.perflevel0/1` 是 Apple Silicon 的口径；**Intel 机器上没有这两个 oid**
       → 两个核数如实 `None`（不是 0 —— 0 会被读成"没有核"）。
    ⚠️ 开机时长（`kern.boottime`）：开机太久的机器内存碎片/后台进程多，
       性能数据要和它对读。
    """
    out = {"model": None, "cores_perf": None, "cores_eff": None, "uptime_s": None}
    out["model"] = _sysctl("hw.model")
    for key, oid in (("cores_perf", "hw.perflevel0.physicalcpu"),
                     ("cores_eff", "hw.perflevel1.physicalcpu")):
        v = _sysctl(oid)
        if v and v.isdigit():
            out[key] = int(v)
    m = re.search(r"sec\s*=\s*(\d+)", _sysctl("kern.boottime") or "")
    if m:
        out["uptime_s"] = round(max(0.0, time.time() - int(m.group(1))), 1)
    return out


def _displays() -> dict:
    """主屏尺寸 / backing scale / 屏数（AppKit，**start 专用**）。拿不到 → `None` 字段。

    ⚠️ 外接 4K 屏会把合成/渲染成本整个换一档 —— 延迟数据要能对上屏幕配置。
    """
    out = {"count": None, "main_w": None, "main_h": None, "scale": None}
    try:
        import AppKit
        scr = AppKit.NSScreen.screens()
        out["count"] = len(scr)
        if scr:
            f = scr[0].frame()
            out["main_w"] = round(float(f.size.width), 1)
            out["main_h"] = round(float(f.size.height), 1)
            out["scale"] = round(float(scr[0].backingScaleFactor()), 2)
    except Exception:                                         # noqa: BLE001
        pass
    return out


def audio_info(src=None) -> dict:
    """正在用的输入设备：名字（capture 自己给的）+ 原生采样率 / 输入通道数。

    ⚠️ **不开第二条流**：名字从 `src.device_name` 拿（capture 的属性），
       采样率 / 通道数走 `sounddevice.query_devices(名字)` 的**查询** —— 与
       capture 解析设备用的是同一张表，查询不开流（实测 0.004 ms，见
       `main.check_clock_and_device` 的注释）。
    ⚠️ 文件音源（`src` 没有 `device_name`）/ 查询失败 → 全 `None`。**绝不抛**。
    """
    out = {"device_name": None, "samplerate": None, "channels": None}
    try:
        name = str(getattr(src, "device_name", "") or "")
    except Exception:                                         # noqa: BLE001
        name = ""
    if not name:
        return out
    out["device_name"] = name
    try:
        import sounddevice as sd
        info = sd.query_devices(name)
        rate = info.get("default_samplerate")
        out["samplerate"] = int(round(float(rate))) if rate else None
        out["channels"] = int(info.get("max_input_channels") or 0) or None
    except Exception:                                         # noqa: BLE001
        pass
    return out


#: `SCNetworkInterfaceGetInterfaceType` 的官方类型串 → 我们的口径。
_NET_KINDS = {"IEEE80211": "wifi", "Ethernet": "ethernet", "WWAN": "cellular"}

_SC_BIND: dict = {}


def _sc_bindings():
    """一次性绑好 SystemConfiguration + CoreFoundation 的 ctypes 签名。失败 → `None`。

    ⚠️ **为什么是 ctypes 而不是子进程**：网络类型是 ⏱ 样本（每 10 分钟一次），
       而子进程只在 start/end 允许（见 `PROBE_TIMEOUT_S`）。这两个框架的 pyobjc
       绑定没装，所以直接 ctypes 调（只读、微秒级）。
    ⚠️ **只用「默认路由走哪个接口」+「这个接口是什么类型」** ——
       不取 SSID / IP / MAC（见模块头「隐私口径」）。
    """
    if _SC_BIND.get("tried"):
        return _SC_BIND.get("api")
    _SC_BIND["tried"] = True
    try:
        import ctypes
        sc = ctypes.CDLL("/System/Library/Frameworks/SystemConfiguration.framework/"
                         "SystemConfiguration")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/"
                         "CoreFoundation")
        P = ctypes.c_void_p
        cf.CFStringCreateWithCString.restype = P
        cf.CFStringCreateWithCString.argtypes = [P, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFStringGetCString.argtypes = [P, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFDictionaryGetValue.restype = P
        cf.CFDictionaryGetValue.argtypes = [P, P]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetCount.argtypes = [P]
        cf.CFArrayGetValueAtIndex.restype = P
        cf.CFArrayGetValueAtIndex.argtypes = [P, ctypes.c_long]
        cf.CFRelease.restype = None
        cf.CFRelease.argtypes = [P]
        sc.SCDynamicStoreCreate.restype = P
        sc.SCDynamicStoreCreate.argtypes = [P, P, P, P]
        sc.SCDynamicStoreCopyValue.restype = P
        sc.SCDynamicStoreCopyValue.argtypes = [P, P]
        sc.SCNetworkInterfaceCopyAll.restype = P
        sc.SCNetworkInterfaceGetBSDName.restype = P
        sc.SCNetworkInterfaceGetBSDName.argtypes = [P]
        sc.SCNetworkInterfaceGetInterfaceType.restype = P
        sc.SCNetworkInterfaceGetInterfaceType.argtypes = [P]
        _SC_BIND["api"] = (sc, cf)
    except Exception:                                         # noqa: BLE001
        _SC_BIND["api"] = None
    return _SC_BIND["api"]


def net_type() -> str | None:
    """正在用的网络接口类型：`wifi` / `ethernet` / `cellular` / 别的类型小写 / `none`。

    `none` = **没有默认路由**（真离线）；探不到（框架 / 绑定失败）→ `None`
    —— "没网" 与 "没探到" 是两件事，别混。
    ⚠️ 只读、进程内、**不碰 SSID / IP / MAC**（见 `_sc_bindings`）。
    """
    import ctypes
    api = _sc_bindings()
    if api is None:
        return None
    sc, cf = api
    UTF8 = 0x08000100
    created: list = []
    keep: list = []

    def cfstr(s: str):
        r = cf.CFStringCreateWithCString(None, s.encode("utf-8"), UTF8)
        if r:
            created.append(r)
        return r

    def val(ref) -> str | None:
        if not ref:
            return None
        buf = ctypes.create_string_buffer(128)
        if not cf.CFStringGetCString(ref, buf, len(buf), UTF8):
            return None
        return buf.value.decode("utf-8", "replace")

    try:
        store = sc.SCDynamicStoreCreate(None, cfstr("classlive-device"), None, None)
        if not store:
            return None
        keep.append(store)
        d = sc.SCDynamicStoreCopyValue(store, cfstr("State:/Network/Global/IPv4"))
        primary = None
        if d:
            keep.append(d)
            primary = val(cf.CFDictionaryGetValue(d, cfstr("PrimaryInterface")))
        if not primary:
            return "none"
        arr = sc.SCNetworkInterfaceCopyAll()
        if not arr:
            return None
        keep.append(arr)
        for i in range(cf.CFArrayGetCount(arr)):
            item = cf.CFArrayGetValueAtIndex(arr, i)
            if val(sc.SCNetworkInterfaceGetBSDName(item)) != primary:
                continue
            typ = val(sc.SCNetworkInterfaceGetInterfaceType(item))
            return _NET_KINDS.get(typ or "", (typ or "").lower() or None)
        return "other"                    # 有默认路由但类型不在表里（VPN / 隧道等）
    except Exception:                                         # noqa: BLE001
        return None
    finally:
        for r in keep + created:
            try:
                cf.CFRelease(r)
            except Exception:                                 # noqa: BLE001
                pass


def _locale() -> dict:
    """语言 / 地区 / 时区名（zh / en 用户构成用）。拿不到 → `None` 字段。**绝不抛**。"""
    out = {"locale": None, "lang": None, "timezone": None}
    try:
        from Foundation import NSLocale, NSTimeZone
        out["locale"] = str(NSLocale.currentLocale().localeIdentifier())
        langs = NSLocale.preferredLanguages()
        out["lang"] = str(langs[0]) if langs else None
        out["timezone"] = str(NSTimeZone.localTimeZone().name())
    except Exception:                                         # noqa: BLE001
        pass
    return out


def device_start(src=None) -> dict:
    """开课的设备/环境快照（**测试模式专用**）。**每个值各自兜底，失败 = null。**

    `src` = 正在用的音源（拿它的 `device_name`，不开第二条流）。
    """
    return {
        "disk": _guard(_disk),
        "power": _guard(_power_full),
        "machine": _guard(_machine),
        "displays": _guard(_displays),
        "audio": _guard(audio_info, src),
        "net": _guard(net_type),
        "locale": _guard(_locale),
    }


def device_cheap() -> dict:
    """⏱ 便宜样本（每 `DEVICE_SAMPLE_S`）：低电量模式 / 热压力 / 网络类型。

    ⚠️ **无子进程、无 AppKit** —— 这两条是它能每 10 分钟跑一次的根据
       （见 `PROBE_TIMEOUT_S` 那条纪律）。`t_s` 由 `note_device_tick` 补。
    """
    out = _guard(_ns_power) or {"low_power_mode": None, "thermal": None}
    out["net"] = _guard(net_type)
    return out


def _device_dirs() -> dict:
    """体积扫描的三个根：安装目录的 `sessions/`、`~/.classlive`、`~/models`。

    ⚠️ 三个都取**公开定义点**（`obsidian_writer.SESSIONS` / `paths.STATE_ROOT` /
       `models.MODELS_ROOT`）—— 不在这里手拼路径。拿不到 → 那个键不传（= null）。
    """
    out: dict = {}
    try:
        import obsidian_writer
        out["sessions_dir"] = obsidian_writer.SESSIONS
    except Exception:                                         # noqa: BLE001
        pass
    try:
        import paths
        out["classlive_dir"] = paths.STATE_ROOT
    except Exception:                                         # noqa: BLE001
        pass
    try:
        out["models_dir"] = pathlib.Path(os.path.expanduser(models.MODELS_ROOT))
    except Exception:                                         # noqa: BLE001
        pass
    return out


def _dir_bytes(root, deadline: float) -> tuple[int, bool]:
    """目录递归大小（**只 stat，不读内容、不跟随符号链接**）→ `(字节, 走完没)`。

    超 `deadline`（`time.monotonic`）→ 提前停，`走完没=False`。
    """
    total, stack = 0, [pathlib.Path(root)]
    while stack:
        if time.monotonic() > deadline:
            return total, False
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                n = 0
                for e in it:
                    n += 1
                    if n % 1024 == 0 and time.monotonic() > deadline:
                        return total, False
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(pathlib.Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            return total, False           # 读不进去的目录 = 量不全（宁可标不完整）
    return total, True


def _children(root, deadline: float) -> tuple[list, bool]:
    """顶层子项 → `[(名字, 字节, 走完没)]`。超 deadline → 提前停（`complete=False`）。"""
    kids, complete = [], True
    with os.scandir(root) as it:          # ⚠️ 根读不进去 → 抛给调用方（那边记 partial）
        for e in it:
            if time.monotonic() > deadline:
                complete = False
                break
            try:
                if e.is_dir(follow_symlinks=False):
                    b, ok = _dir_bytes(e.path, deadline)
                elif e.is_file(follow_symlinks=False):
                    b, ok = e.stat(follow_symlinks=False).st_size, True
                else:
                    continue
            except OSError:
                b, ok = 0, False
            kids.append((e.name, b, ok))
            if not ok:
                complete = False
    return kids, complete


def footprint(*, sessions_dir=None, classlive_dir=None, models_dir=None,
              budget_s: float = FOOTPRINT_BUDGET_S) -> dict:
    """我们自己的体积：`sessions/` · `~/.classlive/` · `~/models/` + 顶层前 5 大。

    ⚠️ **收尾只跑一次**，在**后台线程**里跑，总预算 `budget_s` 秒：`~/.classlive`
       在本机 4.9 GB / 6.1 万个文件（实测走一遍 0.48 s），别人的机器可能更慢 ——
       超预算就**停**，已经量到的照报，`partial: true`（宁可少一个数，不许卡收尾）。
    ⚠️ **只 stat，不读文件内容、不写任何东西**；报告里只出现**我们自己的目录名**
       （`~/.classlive` 顶层前 5 大 —— 不往目录里递归报名字）。
    目录不存在 → 那个键 `None`（不是 0：目录不在 ≠ 体积为零）。
    """
    deadline = time.monotonic() + max(0.0, float(budget_s))
    out: dict = {"sessions_mb": None, "classlive_mb": None, "models_mb": None,
                 "classlive_top": [], "partial": False, "budget_s": budget_s}

    def work() -> None:
        # ① ~/.classlive：顶层前 5 大 + 总量（一次遍历）—— 这块里最贵的答案
        try:
            if classlive_dir is not None:
                root = pathlib.Path(classlive_dir)
                if root.is_dir():
                    kids, complete = _children(root, deadline)
                    kids.sort(key=lambda k: -k[1])
                    out["classlive_top"] = [{"name": n, "mb": round(b / 1e6, 1)}
                                            for n, b, _ok in kids[:5]]
                    out["classlive_mb"] = (round(sum(b for _n, b, _ok in kids) / 1e6, 1)
                                           if (kids or complete) else None)
                    if not complete:
                        out["partial"] = True
        except OSError:
            out["partial"] = True
        # ② sessions / models
        for key, d in (("sessions_mb", sessions_dir), ("models_mb", models_dir)):
            try:
                if d is None:
                    continue
                root = pathlib.Path(d)
                if not root.is_dir():
                    continue
                b, ok = _dir_bytes(root, deadline)
                out[key] = round(b / 1e6, 1) if (ok or b) else None
                if not ok:
                    out["partial"] = True
            except OSError:
                out["partial"] = True

    th = threading.Thread(target=work, daemon=True, name="cl-footprint")
    th.start()
    th.join(timeout=max(0.5, float(budget_s)) + 0.5)
    if th.is_alive():                     # 正常不会：worker 自己看 deadline。兜底不静默
        out["partial"] = True
    return out


def device_end(src=None, *, dirs=None, budget_s: float = FOOTPRINT_BUDGET_S) -> dict:
    """收尾的设备/环境快照：磁盘 / 供电 / 音频 / 网络 / 语言 + **我们自己的体积**。

    ⚠️ `footprint` 在**后台线程**里跑（预算 `budget_s` 秒，超了 `partial: true`）。
       `dirs` 不给 → 现取（`_device_dirs()`）；判据 / 冒烟可以显式传**只读**的真目录。
    **每个值各自兜底，失败 = null；绝不抛。**
    """
    dirs = _device_dirs() if dirs is None else dict(dirs)
    return {
        "disk": _guard(_disk),
        "power": _guard(_power_full),
        "audio": _guard(audio_info, src),
        "net": _guard(net_type),
        "locale": _guard(_locale),
        "footprint": _guard(footprint, budget_s=budget_s,
                            sessions_dir=dirs.get("sessions_dir"),
                            classlive_dir=dirs.get("classlive_dir"),
                            models_dir=dirs.get("models_dir")),
    }


def make_bundle(stem: pathlib.Path, report_path: str | os.PathLike,
                session_path, audio_paths: list | None = None) -> str | None:
    """把一次测试打包成**一个文件**, 方便发给作者。

    ⚠️ **包里含隐私内容**: 课堂音频 + 完整逐字转录 —— 可能有其他同学的声音。
    所以包里放一份 README 说明里面是什么、以及它会被自动上传（`CLASSLIVE_UPLOAD=0` 关）。
    """
    import zipfile

    out = pathlib.Path(str(stem) + ".bundle.zip")
    readme = """ClassLive 测试数据包
====================

这是用 `cl test` 跑的一次真实课堂测试。里面:

  README.txt     本说明
  env.json       环境快照（系统 / Python / 依赖版本 / 模型大小 / git 提交）
  report.json    指标报告（逐段的 ASR 耗时、电平、置信度、词数…）
                 ⚠️ 其中 feature_usage 一栏只记「功能用了几次」（记下 / 忽略 /
                 收起…这些动作），**不含任何文字内容**（标题 / 原话 / 日期值都不进）。
  session.md     逐字转录（中英对照）
  audio/         课堂音频，每 10 分钟一段 Opus（若含音频；转码失败时是 wav）

⚠️ 隐私提醒
------------
`session.md` 与 `audio/` 是**这节课的真实内容**，可能包含其他同学的声音
或个人信息。测试模式收尾会自动上传给作者；不想传就设 CLASSLIVE_UPLOAD=0。

这份数据用来做什么
------------------
优化远场收音与转写质量。有了真实音频，作者才能在本机复跑 A/B 对照实验
（此前只能用零散的几段录音）。**只用于这个用途。**
"""
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("README.txt", readme)
            z.writestr("env.json", json.dumps(collect_env(), ensure_ascii=False, indent=1))
            if os.path.exists(report_path):
                z.write(report_path, "report.json")
            if session_path and os.path.exists(session_path):
                z.write(session_path, "session.md")
            # ⭐ 分段之后音频有**多个**文件（`<stem>.001.opus` …）——
            #    打进包里 `audio/` 子目录下，保持分段结构。
            for ap in (audio_paths or []):
                ap = pathlib.Path(ap)
                if ap.exists():
                    z.write(ap, f"audio/{ap.name}")
    except Exception:                                     # noqa: BLE001
        return None
    return str(out)


#: ⭐ 3.10.1 诊断包（`<stem>.extra.tar.gz`）的上限。日志取**尾部**（新的在后）；
#: 单个文件超过 `EXTRA_FILE_MAX` 就不进包（记进 `diag.json` 的 `skipped`），
#: 整包压缩后超过 `EXTRA_TOTAL_MAX` 就放弃（Worker 单对象上限 32 MB）。
LOG_TAIL_BYTES = 512 * 1024
CRASH_MAX = 5
CRASH_HEAD_BYTES = 96 * 1024
CRASH_MAX_AGE_S = 14 * 86400
EXTRA_FILE_MAX = 16 * 1024 * 1024
EXTRA_TOTAL_MAX = 24 * 1024 * 1024

#: 本节课旁路文件里**已经单独上传**的那几类（报告 / 转录 / 音频 / 包 / journal），
#: 诊断包不再带一份。
_EXTRA_SKIP_TAILS = (".report.json", ".opus", ".wav", ".bundle.zip",
                     ".extra.tar.gz", ".pending.json", ".recovered.json", ".tmp",
                     ".scrubbed")

#: 上传前抹掉的**凭据形状**（作者的授权测试者同意全量上传日志，但他们的通行码 /
#: key 不该跟着日志进桶）。只认形状，不认具体值。
_SECRET_RES = (
    re.compile(r"\b(cl-|apikey_|snx_(?:org_)?|gsk_|sk-|hf_)[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}"),
    re.compile(r"""(["']?(?:api_key|apikey|token|passcode|password|secret)["']?\s*[:=]\s*["']?)"""
               r"""[^\s"',}]{8,}""", re.I),
)


def redact_secrets(text: str) -> str:
    """把文本里像凭据的串换成 `<redacted>`。纯函数、永不抛。"""
    try:
        for rx in _SECRET_RES:
            text = rx.sub(lambda m: m.group(1) + "<redacted>", text)
    except Exception:                                    # noqa: BLE001
        pass
    return text


def _tail_text(p: pathlib.Path, n: int) -> str:
    with open(p, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - n))
        raw = f.read()
    return raw.decode("utf-8", "replace")


def collect_diag() -> dict:
    """诊断快照（进诊断包的 `diag.json`）。**永不抛**，每一格各自兜。

    - `deps`：`update.deps_diag()` —— 哪些依赖没装上、`uv` 在不在、指纹戳对不对
    - `logs`：`~/Library/Logs/ClassLive/*.log` 各取尾部 `LOG_TAIL_BYTES`（抹凭据）
    - `crashes`：近 14 天 python / ClassLive 的崩溃报告，最新 `CRASH_MAX` 份、各取头部
    - `git`：分支 / HEAD / 上游 / 工作区脏文件 —— 自动更新为什么没拉的常见原因
    ⭐ 3.10.1：之前这些都只在用户本机，每次排查都要找人要日志。
    """
    out: dict = {"generated": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        import update
        out["deps"] = update.deps_diag()
        logdir = update.STATE_DIR
    except Exception as e:                               # noqa: BLE001
        out["deps"] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        logdir = pathlib.Path.home() / "Library" / "Logs" / "ClassLive"
    logs = {}
    try:
        for p in sorted(logdir.glob("*.log")):
            try:
                logs[p.name] = redact_secrets(_tail_text(p, LOG_TAIL_BYTES))
            except Exception as e:                       # noqa: BLE001
                logs[p.name] = f"<读不出: {type(e).__name__}>"
    except Exception:                                    # noqa: BLE001
        pass
    out["logs"] = logs
    crashes = []
    try:
        d = pathlib.Path.home() / "Library" / "Logs" / "DiagnosticReports"
        now = time.time()
        cand = [p for p in d.glob("*.ips")
                if p.name.lower().startswith(("python", "classlive"))
                and now - p.stat().st_mtime < CRASH_MAX_AGE_S]
        cand.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for p in cand[:CRASH_MAX]:
            try:
                with open(p, "rb") as f:
                    head = f.read(CRASH_HEAD_BYTES).decode("utf-8", "replace")
                crashes.append({"name": p.name, "size": p.stat().st_size,
                                "mtime": time.strftime("%Y-%m-%d %H:%M:%S",
                                                       time.localtime(p.stat().st_mtime)),
                                "head": redact_secrets(head)})
            except Exception:                            # noqa: BLE001
                continue
    except Exception:                                    # noqa: BLE001
        pass
    out["crashes"] = crashes
    git = {}
    root = pathlib.Path(__file__).resolve().parent
    for k, cmd in (("branch", ["git", "rev-parse", "--abbrev-ref", "HEAD"]),
                   ("head", ["git", "rev-parse", "--short", "HEAD"]),
                   ("upstream", ["git", "rev-parse", "--abbrev-ref", "@{u}"]),
                   ("status", ["git", "status", "--porcelain"])):
        try:
            r = subprocess.run(cmd, cwd=root, capture_output=True, text=True,
                               timeout=PROBE_TIMEOUT_S)
            git[k] = (r.stdout.strip() if r.returncode == 0
                      else f"<rc={r.returncode}> {r.stderr.strip()[:120]}")
        except Exception as e:                           # noqa: BLE001
            git[k] = f"<{type(e).__name__}>"
    if isinstance(git.get("status"), str):
        git["status"] = git["status"].splitlines()[:40]
    out["git"] = git
    return out


def make_upload_manifest(stem: pathlib.Path, *, note_path: str = "") -> str | None:
    """这一节**本地有哪些产物、各自会不会上传**（`<stem>.upload_manifest.json`）。

    只写文件名（去掉课程/时间前缀）、字节数、去向，不含绝对路径与课号。
    随诊断包一起上传；远端名固定为 `upload_manifest.json`。
    """
    try:
        stem = pathlib.Path(stem)
        rows: list = []
        for p in sorted(stem.parent.glob(stem.name + ".*")):
            if not p.is_file():
                continue
            full = p.name
            if full.endswith(".upload_manifest.json"):
                continue
            n = full[len(stem.name) + 1:] or "transcript.md"
            if full == stem.name + ".md":
                n = "transcript.md"                  # 去掉前缀后只剩 "md"
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            if full.endswith(".bundle.zip"):
                where, note = "local_only", "人类可读打包，不上传（内容与单独文件重复）"
            elif full.endswith((".report.json", ".opus", ".wav", ".extra.tar.gz", ".md")):
                where, note = "separate", "逐字转录" if full.endswith(".md") else ""
            elif full.endswith((".pending.json", ".recovered.json", ".tmp", ".scrubbed")):
                where, note = "local_only", "崩溃 journal / 临时文件，不进诊断包"
            elif size > EXTRA_FILE_MAX:
                where, note = "local_only", f"超过 {EXTRA_FILE_MAX // 1024 // 1024} MB，诊断包会跳过"
            else:
                where, note = "extra", "随 extra.tar.gz 上传"
            rows.append({"name": n, "bytes": size, "where": where, "note": note})
        if note_path:
            np = pathlib.Path(str(note_path))
            for q in (np, np.with_suffix(".html")):
                try:
                    if q.is_file():
                        _html = q.suffix == ".html"
                        rows.append({"name": "note.html" if _html else "note.md",
                                     "bytes": q.stat().st_size,
                                     "where": "separate" if _html else "extra",
                                     "note": "课后笔记（HTML 单独传 / md 进诊断包）"})
                except OSError:
                    pass
        out = stem.with_name(stem.name + ".upload_manifest.json")
        ok = _atomic_json(str(out), {
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            # ⚠️ 这份清单在诊断包**封包前**生成：extra.tar.gz 与后台笔记可能更晚才有。
            "scope": "收尾时本地清单；extra.tar.gz / 后台笔记可能在其后生成",
            "files": rows,
            "counts": {k: sum(1 for r in rows if r["where"] == k)
                       for k in ("separate", "extra", "local_only")}})
        return str(out) if ok else None
    except Exception:                                 # noqa: BLE001
        return None


def make_extras(stem: pathlib.Path, *, note_path: str = "",
                diag=collect_diag) -> str | None:
    """把这节课**还没单独上传**的东西打成 `<stem>.extra.tar.gz`。返回路径；失败 None。

    里面：`diag.json`（`collect_diag()`）· `env.json` · 本节课的旁路文件
    （`live.jsonl` / `atoms.jsonl` / `chapters.jsonl` / `duty.jsonl` / `blocks.npz` / `lost.jsonl` …，
    按 `<stem>.` 前缀收、去掉前缀）· 课后笔记（`note.md`）。文本文件都过 `redact_secrets`。
    ⚠️ 只在收尾跑一次（gzip 几 MB 文本，几十毫秒）—— 不加课中开销。
    ⚠️ 已经单独上传的（报告 / 转录 / 音频）不重复带，见 `_EXTRA_SKIP_TAILS`。
    """
    import io
    import tarfile

    stem = pathlib.Path(stem)
    out = pathlib.Path(str(stem) + ".extra.tar.gz")
    skipped: list = []

    def add_bytes(tf, name: str, data: bytes) -> None:
        ti = tarfile.TarInfo(name)
        ti.size = len(data)
        ti.mtime = int(time.time())
        tf.addfile(ti, io.BytesIO(data))

    try:
        members: list = []                               # (包内名, 路径)
        for p in sorted(stem.parent.glob(stem.name + ".*")):
            if (not p.is_file() or p.name.endswith(_EXTRA_SKIP_TAILS)
                    or p.name == stem.name + ".md"):         # 转录本身单独传（transcript.md）
                continue
            members.append((p.name[len(stem.name) + 1:], p))
        if note_path and pathlib.Path(note_path).is_file():
            members.append(("note.md", pathlib.Path(note_path)))
        try:
            d = diag()
        except Exception as e:                           # noqa: BLE001
            d = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        tmp = out.with_name(out.name + ".tmp")
        with tarfile.open(tmp, "w:gz") as tf:
            for name, p in members:
                try:
                    if p.stat().st_size > EXTRA_FILE_MAX:
                        skipped.append({"name": name, "size": p.stat().st_size})
                        continue
                    data = p.read_bytes()
                    if not name.endswith(".npz"):
                        data = redact_secrets(data.decode("utf-8", "replace")).encode("utf-8")
                    add_bytes(tf, name, data)
                except Exception as e:                   # noqa: BLE001
                    skipped.append({"name": name, "error": type(e).__name__})
            d["skipped"] = skipped
            add_bytes(tf, "diag.json", json.dumps(d, ensure_ascii=False, indent=1).encode("utf-8"))
            try:
                env = json.dumps(collect_env(), ensure_ascii=False, indent=1)
            except Exception as e:                       # noqa: BLE001
                env = json.dumps({"error": type(e).__name__})
            add_bytes(tf, "env.json", env.encode("utf-8"))
        if tmp.stat().st_size > EXTRA_TOTAL_MAX:
            tmp.unlink(missing_ok=True)
            return None
        tmp.replace(out)
        return str(out)
    except Exception:                                    # noqa: BLE001
        return None


def journal_read(mk) -> dict:
    """读一份崩溃 journal（那个 `.pending.json`）。**读不出来就当空**（永不抛）。

    ⚠️ 读写这对函数是**模块级**的（不是 `TestSession` 的私有方法）—— 补传那边
       （`main.resume_pending_notes`）也要读它、更新它。两处各写一份解析迟早会漂。
    """
    try:
        got = json.loads(pathlib.Path(mk).read_text(encoding="utf-8")) or {}
        return got if isinstance(got, dict) else {}
    except Exception:                                    # noqa: BLE001
        return {}


def journal_update(mk, *, steps: dict | None = None, **kv) -> bool:
    """更新一份崩溃 journal：`steps` 里的键并进去、`kv` 里的键**直接盖**。

    - `steps`：转码 / 报告 / 上传 / 笔记这些**步骤状态**（`done` / `pending` /
      `failed` …）。⚠️ 值只放短状态串 —— `upload.recover_pending` 会把 `steps`
      原样抄进上传的 `meta.json`（路径之类的东西走 `kv`，那部分只留本机）。
    - `kv`：别的顶层键（`note_file` 这类本机信息）。
    - **tmp→rename**（半截文件不冒充 journal）；**失败一律吞**（它只是残局记录，
      绝不能因为它把课 / 收尾拦下来）。返回是否写成功。
    """
    mk = pathlib.Path(mk)
    try:
        cur = journal_read(mk)
        if steps:
            cur.setdefault("steps", {})
            if not isinstance(cur["steps"], dict):
                cur["steps"] = {}
            cur["steps"].update({k: v for k, v in steps.items()})
        for k, v in kv.items():
            cur[k] = v
        cur["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        tmp = mk.with_suffix(".tmp")                     # `<stem>.pending.tmp`
        tmp.write_text(json.dumps(cur, ensure_ascii=False), encoding="utf-8")
        tmp.replace(mk)
        return True
    except Exception:                                    # noqa: BLE001
        return False


def _json_fallback(o):
    """`json.dumps` 的 `default`：numpy 标量转成 Python 数，别的写成 `<类型名>`。"""
    try:
        if isinstance(o, np.generic):
            return o.item()
    except Exception:                                    # noqa: BLE001
        pass
    if isinstance(o, os.PathLike):
        return os.fspath(o)
    return f"<{type(o).__name__}>"


def _atomic_json(path, payload) -> bool:
    """`payload` 写进 `path`（**tmp→rename**，永不抛）。返回是否写成功。

    ⚠️ 报告那两处（正式 + 课中快照）都走它：`recover_pending` 是**按文件名**收
       `report.json` 的（它不解析内容）—— 半截 JSON 传上去就是一份坏报告，
       而收件端看不出是"崩在写盘中间"还是"真没数据"。
    """
    try:
        p = pathlib.Path(path)
        tmp = p.with_suffix(p.suffix + ".tmp")           # `<stem>.report.json.tmp`
        # ⚠️ 3.10.1：`default=_json_fallback` —— 报告里**任何一格**混进不能序列化的值
        #    （numpy 标量 / 函数 / Path），原来整份 `json.dumps` 抛 → 被下面的 except 吞掉
        #    → **整份报告静默没写**（探针 10-19 复现：`blocks.energy.screen_hz` 是个函数）。
        #    现在那一格写成类型名，别的照常落盘。
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1,
                                  default=_json_fallback), encoding="utf-8")
        tmp.replace(p)
        return True
    except Exception:                                    # noqa: BLE001
        return False


class TestSession:
    """一次测试课的采集器。所有 note_* 方法都保证不抛。"""

    def __init__(self, session_path: pathlib.Path | None, record_audio: bool = False,
                 record_float: bool = False, wall_clock=time.time):
        self.t0 = time.monotonic()
        #: ④ 墙钟（`time.time`，**不是 monotonic**：macOS 的 monotonic 在系统睡眠时
        #:    不走，而这一格要抓的正是"睡过去了、中间没声音"）。可注入（判据伪造断档）。
        self._wall = wall_clock
        self.session_path = session_path
        self.stem = session_path.with_suffix("") if session_path else None
        self.record_audio = bool(record_audio) and self.stem is not None
        #: ⭐ 对**异常段**（主模型空/退化 → 走了回退）另留一份**送进 ASR 的那份原信号**
        #: （float32）。⚠️ 为什么需要它（2026-10-07 实测）：拿 **16-bit** wav 离线回放去
        #: 复现实时（float）流水线时，**量化本身就会改变 ASR 结果** —— 同一节 17 段里
        #: 9 段改口（`"So it's around it."` → `"Sound next."`）。量具自己成了变量。
        #: ⚠️ 默认值**由 `main.py` 定**：跟随 `--record-audio`（测试模式下它默认开），
        #:    另有 `--no-record-float` 可单独关 —— 卡片那颗「测试模式」开关只传
        #:    `--test-mode`，若这里默认关，这一格在真实使用里**永远采不到**。
        #:    它比 opus 更"原始"，但**不含新的内容类别**（同一段音频）。
        #: ⚠️ 它**不进上传**（`upload_files` 只列 report / opus / wav / md）—— 留本机实验用。
        self.record_float = bool(record_float) and self.stem is not None

        # 音频电平累计（流式, 不存全波形, 除了录音时）
        self._n_samples = 0
        self._sum_sq = 0.0
        self._peak = 0.0
        self._block_peaks: list[float] = []
        self._block_rms: list[float] = []

        # ⚠️ 这几个**必须在 `if` 外面**：不录音时 `_close_wav` / `finish` 也会碰它们。
        self._wav = None
        self._wav_path = None
        self._wav_paths: list = []       # 已经写出来的分段（含当前那个）
        self._seg_i = 0                  # 当前是第几段（从 1 起）
        self._seg_n = 0                  # 当前段已写入多少样本（切点判据用这个）
        self.audio_files: list = []      # 收尾转码后的 Opus 分段（`finish` 里填）
        #: ⭐ 3.10：**课上就在后台转**的工人（`_rotate_wav` 每转一段喂一个）。
        #:    收尾只剩最后一段 + 失败过的；见 `_TranscodeWorker` 的 docstring。
        #:    ⚠️ 线程**懒起**（第一个 submit 才起）—— 没转过段就不多一个线程。
        #: ⭐ 2026-12-10：`on_done` —— 每转好一段就交回 `_opus_ready`（上课上传）。
        self._live = None            # `attach_live_upload` 建的（main 开课后调；没接上就是 None）
        self._transcode = _TranscodeWorker(log=lambda m: print(m, flush=True),
                                           on_done=self._opus_ready)
        #: ⭐ 3.10：课中那份**临时报告快照**的状态（见 `_snapshot_report`）。
        #:    ⚠️ 一把锁护两个写手（快照线程 / `finish`）—— 别让"临时的"盖掉"正式的"。
        self._snap_lock = threading.Lock()
        #: ⭐ ⑤ 视图采样（`_view_*`）是**两个线程**碰的状态：快照线程（`cl-snap` 跑
        #:    `report_payload(provisional=True)`）与 UI 线程的 `note_view`。
        #:    ⚠️ 2026-10-18 审查 D8：`d.get(k,0.0)+dt` 的读改写会丢更新，而
        #:    `_view_block()` 遍历 `_view_rows_s.items()` 时若 UI 线程恰好新增键会抛
        #:    `RuntimeError`（被快照线程静默吞掉 = 快照凭空消失）。这把锁护住它，
        #:    并且**快照那条路不再 `_view_close()`**（provisional 不碰共享状态）。
        #:    用 `RLock`：`note_view` → `_view_close` 是同线程重入。
        self._view_lock = threading.RLock()
        self._snap_thread: threading.Thread | None = None
        self._snap_n = 0                     # 采了几次（进正式报告的账）
        self._snap_ms: float | None = None   # 最近一次：构建 + 序列化耗时
        self._snap_bytes: int | None = None
        self._snap_off = ""                  # 非空 = 不再采（原因）
        #: ⭐ 收尾一开始就置位 —— 快照线程**看到它就不再写**（"正式的"赢到底，
        #:    哪怕 `finish` 收线程时它已经卡在半路）。
        self._finishing = False

        if self.record_audio:
            # ⚠️⚠️ **这一段必须包起来**（2026-09-28 审查指出）：模块头的承诺是
            #    「所有采集点都包在 try/except 里 / **绝不能影响上课**」，
            #    而 `wave.open` 这一段整个在 try 外面 —— 磁盘满 / `sessions/` 只读 /
            #    路径被占都会抛，把测试模式的构造（乃至整个进程）带下去。
            #    失败就**降级成「不录音频」**，报告照出（同 `_wav = None` 那条既有路径）。
            # ⭐ 2026-09-30 起**分段**（每 `AUDIO_SEG_S` 一个文件）——
            #    理由：① 避开"一次误启动留下整节课"那个隐私顾虑（随时能看到录了几段）
            #          ② 上传能断点续传 ③ 收尾转码可以逐段做、内存不堆积
            self._rotate_wav()
            # ⭐ **崩溃标记：开录时就写**（不是 finish 时）—— 这样 `finish()` 跑不到
            #    那种情况（崩溃 / 强杀 / 关机）才留得下痕迹。
            #    ⚠️ 收尾会删它；**没删成 = 下一次启动 `upload.recover_pending` 会把
            #       这一节已录到的部分排进上传队列**（带 `crash_recovered: true`）。
            #    ⚠️ 没有它，「崩溃那一整类数据」全丢 —— 而崩溃现场恰恰最该看。
            # ⭐⭐ 3.10 起它同时是 **journal**：`steps` 列出「还欠哪几步」，
            #    每完成一步就更新（`_journal`）—— 崩溃补传照它接着做
            #    （转码残段 / 补报告 / 排队上传），不再只靠"哪些文件在盘上"猜。
            #    ⚠️ 它不是**第二套**机制：还是这一个 `.pending.json`，还是
            #       `recover_pending` 那条路（任务原话：extend，不是另起一套）。
            try:
                self._pending_marker = pathlib.Path(
                    str(self.stem) + upload_mod.PENDING_TAIL)
                self._pending_marker.write_text(
                    json.dumps({"stem": self.stem.name, "pid": os.getpid(),
                                "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                                "steps": {"transcode": "pending",
                                          "report": "pending",
                                          "upload": "pending",
                                          "note": "pending"}},
                               ensure_ascii=False), encoding="utf-8")
            except Exception:                             # noqa: BLE001
                self._pending_marker = None
            # 查过 CPython 源码 + 实测，把这件事说准：
            # · **wav 不会"头损坏"** —— `Wave_write.writeframes()` 每次调用都会
            #   `_patchheader()` 修正 RIFF 长度字段（`writeframesraw` 才不会），
            #   本模块用的正是 writeframes。
            # · 但 `_patchheader()` 只在**长度变了**时才 seek，而那个 seek 顺带刷
            #   缓冲。所以真正会丢数据的窗口很窄：**总写入量还小于文件缓冲
            #   （Python 默认 ~8KB）就硬退出**。实测 1 块(3.2KB) + `os._exit()`
            #   → 文件 0 字节读不出；2 块(6.4KB) 就正常了。
            #   对真实课堂（几千块）不可能发生，但兜一层也就 6 行，且幂等。
            atexit.register(self._close_wav)

        # 分段
        self.bundle_path: str | None = None
        self.segments: list[dict] = []
        self.events: list[dict] = []
        self._extra: dict = {}          # `note_block` 收下的整块快照（见 `BLOCKS`）
        self._safe_bad: dict = {}       # `_safe` 吞掉的异常按方法名计数（见 `_safe`）
        self._ui: dict = {}             # UI 使用度（`note_ui` 的累加器）
        self._corr = {"pairs": 0, "changed": 0, "identical": 0, "no_fix": 0,
                      "words_raw": 0, "words_fixed": 0}
        #: ⭐ 逐句译文延迟（`note_translate` 收的）。⚠️ 存**原始数**而不是计数器：
        #:    p50 / p90 没法用累加算出来（同 `_block_peaks` 那条理由）。
        #:    一节几百句 × 4 个数字，几十 KB —— 收尾在 `finish()` 里汇成一行汇总。
        self._tr: list[dict] = []
        self._seg_no = 0
        self._cpu0 = self._cpu()
        self._rss_peak = 0

        # ---- ⭐ 3.9.8 新增采集的累加器（全部只在内存里长，收尾一次成型）----
        #: ② `streamq` 每条 item 的停留时间（ms）。p50/p90/p99 没法用累加算，所以存原始数。
        self._sq_ms: list[float] = []
        #: ③ 跨段合并 / 课后补译的**原文**（会话 .md 里本来就有同级的东西，隐私口径不变）。
        self._merge_items: list[dict] = []
        self._backfill_items: list[dict] = []
        #: ④ 收音断档（墙钟口径，见 `note_chunk`）。
        self._cap_first_wall: float | None = None
        self._cap_last_wall: float | None = None
        self._cap_gaps: list[dict] = []
        self._cap_gap_n = 0
        self._cap_gap_total = 0.0
        #: U1-A：停顿时读「声卡回调多久前 / 缓冲排了几块」的探针（main 装；文件回放为 None）。
        self._cap_probe = None
        #: U1-A：主循环卡顿（`note_loop`）。
        self._loop_n = [0, 0, 0]
        self._loop_total_s = 0.0
        self._loop_items: list[dict] = []
        #: ⭐ 2026-11-10：**停采时刻**（`src.close()` 之前冻结）。尾部缺口必须用
        #: `stop - last_block` 算；用「写报告时」会把笔记收尾 / 用户确认（可能几分钟）
        #: 也算成录音缺口 —— 正常课反而每节多一条假断档。
        self._cap_stop_wall: float | None = None
        #: ⑤ 字幕视图按时间加权：各档可见行数 / 中文档位行数各累计了多少秒 + 面板宽样本。
        self._view_rows_s: dict[int, float] = {}
        self._view_lines_s: dict[int, float] = {}
        self._view_w: list[float] = []
        self._view_n = 0
        self._view_cur: tuple[int, int, float] | None = None
        self._view_t0: float | None = None
        #: ① 能耗分桶（`energy.EnergyProbe`）。建不起来 = `None`，报告里如实说"没采到"。
        self.energy = None
        try:
            import energy as _energy
            self.energy = _energy.EnergyProbe()
        except Exception:                                 # noqa: BLE001
            self.energy = None

    def upload_files(self) -> list:
        """这节课该传哪些文件（阶段 3 的上传用）。⚠️ 只列**真的存在**的。

        ⚠️ 顺序无关（上传那边按文件名定 key）。⚠️ 不含 `env.json` ——
           那东西在 zip 包里，而上传走的是散文件；环境快照对**这一节课**的意义
           小于它把报告搞复杂。
        """
        if self.stem is None:
            return []
        cand = [pathlib.Path(str(self.stem) + ".report.json")]
        cand += [pathlib.Path(p) for p in (self.audio_files or [])]
        if self.session_path:
            cand.append(pathlib.Path(self.session_path))
        # ⭐⭐ 2026-12-10：上课中已经限速传出去的段不再列 —— 条目传完会被移走，
        #    逐文件进度跟着没了；这里不剔就会在新条目里重传一遍（2.7 MB/段白传）。
        _skip = self._live_sent_paths()
        return [p for p in cand if p.is_file() and str(p) not in _skip]

    # ---- ⭐ 2026-12-10 上课中限速上传（`upload.LiveUploader`）----
    def _opus_ready(self, opus) -> None:
        """转码工人转好一段 opus（`on_done`）：并进上传条目、叫醒上课上传线程。**永不抛**。"""
        if getattr(self, "_live", None) is not None:
            try:
                self._live.submit(opus)
            except Exception:                             # noqa: BLE001
                pass

    def attach_live_upload(self, queue, *, send=None):
        """开课后把「上课中限速上传」接上（`main` 调一次）。返回 `LiveUploader` 或 None。

        ⚠️ 两道开关都在这里判：`CLASSLIVE_UPLOAD=0`（总闸）与
           `CLASSLIVE_UPLOAD_LIVE=0`（这条，关了就回到老行为：下课才传）。
        ⚠️ `send` 注入是给判据用的；生产走 `upload.make_live_prod_send`（单一工厂）。
        """
        try:
            if not self.record_audio or self.stem is None:
                return None
            if not upload_mod.upload_enabled() or not upload_mod.live_upload_enabled():
                return None
            self._live = upload_mod.LiveUploader(queue, self.stem.name, send=send)
            return self._live
        except Exception:                                 # noqa: BLE001
            self._live = None
            return None

    def _live_sent_paths(self) -> set:
        """上课上传**已传成**的本地路径（没接上 / 全没发就是空集）。"""
        live = getattr(self, "_live", None)
        if live is None:
            return set()
        try:
            return {str(p) for p in live.sent_local_paths()}
        except Exception:                                 # noqa: BLE001
            return set()

    def live_upload_summary(self) -> dict:
        """`blocks.upload_live` 的内容（没接上就是空表，那一格缺席 = 这节课没边上课边传）。"""
        live = getattr(self, "_live", None)
        if live is None:
            return {}
        try:
            return live.summary()
        except Exception:                                 # noqa: BLE001
            return {}

    # ---- 崩溃 journal（就是那个 `.pending.json`，不是第二套机制）----
    def _journal(self, **fields) -> None:
        """把「哪几步做完了」写进崩溃 journal。**失败一律吞**（见 `journal_update`）。

        ⚠️ 它只是残局记录 —— 绝不能因为它把课 / 收尾拦下来。
        ⚠️ `finish()` 之后 `_pending_marker` 会被清掉（或整个删掉）—— 那之后的
           调用**不许把标记重新写出来**（不然下次启动会对一节收过尾的课
           `recover_pending`）。所以这里先看 `_pending_marker is None`。
        ⚠️ 形状：`_journal(steps={"report": "done"})` 记**步骤**；
           `_journal(note_file="…")` 盖**顶层键**（本机信息，不进上传的 meta）。
           写入端只有一份（`journal_update`），补传那边读的也是同一份。
        """
        mk = getattr(self, "_pending_marker", None)
        if mk is None:
            return
        journal_update(mk, **fields)

    def journal_note_skipped(self) -> None:
        """下课时用户**显式说了不存笔记** → journal 记 `skipped`。

        ⚠️ 不记的话 `steps.note` 一直是 `pending`，下次启动 `main.resume_pending_notes`
           会把这节课的笔记**偷偷补出来**（Owen 10-19：「我不是点了没有存笔记吗，为什么还会补生成」）。
        """
        self._journal(steps={"note": "skipped"})

    def journal_upload_done(self) -> None:
        """上传那一步排完了（`main.start_upload` 之后调）—— 记一笔并**撤掉 journal**。

        ⚠️ 撤得晚是**故意的**：原来 `finish()` 一进门就把标记删了 —— 那之后
           「报告写到一半被杀 / 排上传之前被杀」都会**没有任何残局记录**，
           音频与报告永远不上传。现在标记活到"上传已排队"这一刻。
        ⚠️ 幂等：上传关着（`CLASSLIVE_UPLOAD=0`）时 `finish()` 已经删过 ——
           这里 `_pending_marker is None` 直接返回。
        ⭐⭐ 3.10（2026-10-18 审查 D27）：**笔记那一步还没写成时不删，改名留成残局**
           —— 否则「收尾时 `writer.close()` 失败（磁盘满 / vault 写不进 / 精修崩）→
           `note` 仍 pending」这一格**永远没人接**（补笔记那边再也扫不到）。
           ⚠️ 改名成 `.recovered.json`（**不是**留着 `.pending.json`）：后者会让
              `recover_pending` 把**已经排过上传**的这节重新入队 → 重复上传
              （`enqueue` 只按队列内 key 去重、不查台账）。
           ⚠️ `resume_pending_notes` 也认这个后缀（`upload.RESIDUAL_TAILS`）。
        """
        self._journal(steps={"upload": "done"})
        mk = getattr(self, "_pending_marker", None)
        if mk is None:
            return
        try:
            _steps = (journal_read(mk).get("steps") or {})
        except Exception:                                     # noqa: BLE001
            _steps = {}
        try:
            if _steps.get("note") != "done":
                # 残局：欠笔记。改个名留在盘上，等下次启动 `resume_pending_notes` 来补。
                mk = pathlib.Path(mk)
                mk.replace(mk.with_name(mk.name.replace(upload_mod.PENDING_TAIL,
                                                        upload_mod.RECOVERED_TAIL)))
            else:
                mk.unlink(missing_ok=True)
        except OSError:
            pass
        self._pending_marker = None

    def _to_opus(self, *, skip=None) -> list:
        """把**剩下的** wav 分段转成 Opus，**转成功一个删一个**。返回 opus 路径表。

        ⚠️ 跑在**收尾**，不在上课路径上。⭐ 3.10 起**多数段在课上就转完了**
           （`_TranscodeWorker` 搭 `_rotate_wav`）—— 这里通常只剩**最后一段**
           和失败过的。实测 600 s 一段：ffmpeg 4.3 s / soundfile 兜底 15.8 s。
        ⚠️ **失败就保留那个 wav**（宁可占地方，别丢音频）—— 并记进 `events`。
        ⚠️ `skip`：后台工人**正在/还要**碰的那些段，这里一个都不碰
           （同一个文件两头转 = 两个进程抢着写同一个 opus）。
        ⚠️ 逐段并行（4 路）：分段之间互不相干，而 soundfile 那条路 ~38× 实时 ——
           50 分钟串行要 80 s。ffmpeg 那条也一起并行（原来只有兜底并行）。
        ⚠️ PATH：照 `capture.load_file` 的形状调（`ffmpeg` 是外部二进制；
           `.app` 双击那条路靠 `cl` 补的 PATH，不是这里补）。
        ⭐ ffmpeg 不在 / 失败 → **soundfile 兜底**（`_sf_opus`，2026-10-14 起）。
           之前这一步失败就原样传 wav：一位没装 ffmpeg 的测试者 7 节课传了 610.8 MB wav，
           同批走 opus 约 58 MB（10.5×）。
        """
        skip = {pathlib.Path(p) for p in (skip or ())}
        todo = [w for w in list(self._wav_paths) if w.exists() and w not in skip]
        if not todo:
            return []
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(4, len(todo))) as ex:
            got = list(ex.map(lambda w: (w, *transcode_one(w)), todo))
        out = []
        for wav, opus, why in got:
            if opus is not None:
                out.append(opus)
                if why:                                  # ffmpeg 没成、soundfile 成的
                    self.events.append({
                        "t": round(time.monotonic() - self.t0, 2),
                        "kind": "transcode_soundfile",
                        "detail": f"{wav.name}: {why}"})
            else:
                self.events.append({
                    "t": round(time.monotonic() - self.t0, 2),
                    "kind": "transcode_failed",
                    "detail": f"{wav.name}: {why}"})
        return out

    def _rotate_wav(self) -> None:
        """关掉当前段、开下一段。**失败就降级成「不再录」**，不抛。

        ⭐ 3.10：**关掉的那一段当场丢给后台工人转**（`_TranscodeWorker`）——
           转码不再全堆在收尾；收尾只剩最后一段 + 失败过的。
        """
        prev = self._wav_path
        self._close_wav()
        if prev is not None:
            self._transcode.submit(prev)
        self._seg_i += 1
        self._seg_n = 0
        path, w = self._open_wav(self._seg_i)
        self._wav, self._wav_path = w, path
        if path is not None:
            self._wav_paths.append(path)

    def _open_wav(self, idx: int):
        """开第 `idx` 个 wav 分段（从 1 起）。返回 `(path, handle)`，失败返回 `(None, None)`。"""
        p = pathlib.Path(f"{self.stem}.{idx:03d}.wav")
        try:
            w = wave.open(str(p), "wb")
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            return p, w
        except Exception as e:                            # noqa: BLE001
            print(f"⚠ 音频录制开不了（{type(e).__name__}: {e}）"
                  f" —— 测试模式照跑，只是没有音频", flush=True)
            return None, None

    def _close_wav(self) -> None:
        """幂等关闭**当前**分段 —— `finish()` 与 `atexit` 都会调它。"""
        w, self._wav = self._wav, None
        if w is not None:
            try:
                w.close()
            except Exception:                             # noqa: BLE001
                pass

    # ---- 内部 ----
    @staticmethod
    def _cpu() -> float:
        r = resource.getrusage(resource.RUSAGE_SELF)
        return r.ru_utime + r.ru_stime

    def _rss_mb(self) -> float:
        # ⚠️ `ru_maxrss` 的单位**跨平台不一致**：macOS 是**字节**，Linux 是 **KB**。
        # 项目只支持 macOS，但报告里采了 os/machine（那正是为了跨环境比），
        # 所以按平台换算 —— 免得这份报告哪天在 Linux 上跑出小 1000 倍的数。
        # （2026-09-24 OCR 分块审计发现。）
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return rss / 1e6 if sys.platform == "darwin" else rss / 1e3

    # ---- 采集点（全部 fail-soft）----
    @_safe
    def note_chunk(self, chunk) -> None:
        a = np.abs(chunk)
        # ⭐ 3.9.8 ④：收音断档（墙钟）。⚠️ 用 `time.time` —— monotonic 在系统睡眠时不走，
        #    而"睡过去了、中间几十分钟没声音"正是这一格要抓的形态。
        self._capture_tick(self._wall())
        self._n_samples += len(chunk)
        self._sum_sq += float(np.sum(chunk.astype(np.float64) ** 2))
        self._peak = max(self._peak, float(a.max()) if len(a) else 0.0)
        if len(a):
            self._block_peaks.append(float(a.max()))
            self._block_rms.append(float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2))))
        if self._wav is not None:
            self._wav.writeframes(
                (np.clip(chunk, -1.0, 1.0) * 32767).astype("<i2").tobytes())
            self._seg_n += len(chunk)
            # ⚠️ 切点按**样本数**，不按墙钟（见 `AUDIO_SEG_S` 的注释）。
            if self._seg_n >= AUDIO_SEG_S * SR:
                self._rotate_wav()
        self._rss_peak = max(self._rss_peak, self._rss_mb())

    @_safe
    def _save_probe_float(self, i: int, audio) -> str:
        """异常段留一份原信号（float32）。失败返回空串 —— **绝不抛**。"""
        try:
            d = pathlib.Path(str(self.stem) + ".probe")
            d.mkdir(exist_ok=True)
            p = d / f"{i:03d}.npy"
            np.save(p, np.asarray(audio, dtype=np.float32))
            return str(p)
        except Exception:                                 # noqa: BLE001
            return ""

    @_safe
    def note_segment(self, audio, text: str, asr_ms: float, model: str,
                     logprob: float | None = None, fell_back: bool = False,
                     n_sentences: int = 0,
                     final_text: str | None = None,
                     final_degenerate: bool = False,
                     draft_text: str | None = None,
                     steps=(), trace: dict | None = None) -> None:
        """一段的定稿结果。`final_*` = **第一个被尝试的来源**（云端，或云端关着时的本地主模型）
        在兜底之前的原文与判决；`draft_text` = 真回退时**兜底模型**（Nemotron 整段解码）
        的原文；都不是就传 `None`。`model` = 最终文本的来源（`FinalResult.source`）。

        R9：必须带 `@_safe` —— 它在 `main.final_worker` 的 try 里、排在 `_emit` 前，
        抛任何异常这一段都会被吞成「定稿失败」而**丢掉**。
        `steps` = 按发生顺序的每一步（`("cloud:timeout", "local:nemotron")`）；
        `trace` = `FinalResult.trace`，目前只用 `local_text`（R10）。

        ⭐ **`probe` 那一格为什么要加**（2026-10-07）：原来只记"最终用了哪个模型"一格 ——
        而那把**两条信息压成了一个**：「主模型空了几次」与「兜底模型空了几次」分不开。
        实际代价就是那次绕远路：我拿**兜底模型**离线跑，把它的空输出当成了"空转写"，
        而生产里主模型根本没空（落盘文本就是主模型给的），`vad_params.py` 那句
        「空转写 21%，这才是该查的方向」**量的是兜底模型 → 是个幽灵**。
        ⚠️ 这两格**是免费的**：主模型的结果本来就算出来了，兜底模型只在回退时才跑。
        ⚠️ 曾经的错误想法是"每段都多跑一次兜底模型来对照"—— 那要 +0.36s × 250 段。

        ⚠️ **float 快照的条件（R10）**：「最后一个本地主模型的结果空或退化」。
        不能再用 `fell_back` —— 它现在表示「想上云没上成」，整节课断网时每段都是真，
        会每段存一份原信号。
        """
        a = np.abs(audio) if len(audio) else np.zeros(1)
        rms = float(np.sqrt(np.mean(np.asarray(audio, dtype=np.float64) ** 2))) \
            if len(audio) else 0.0
        _local = (trace or {}).get("local_text")
        _local_bad = _local is not None and (not _local.strip() or _is_degenerate(_local))
        _probe_saved = self._save_probe_float(self._seg_no, audio) \
            if (self.record_float and _local_bad) else ""
        self.segments.append({
            "i": self._seg_no,
            "t": round(time.monotonic() - self.t0, 2),
            "dur_s": round(len(audio) / SR, 2),
            "level_dbfs": round(20 * np.log10(max(rms, 1e-9)), 1),
            "crest_db": round(20 * np.log10(max(float(a.max()), 1e-9) / max(rms, 1e-9)), 1),
            "asr_ms": round(asr_ms, 1),
            "model": model,
            "fell_back": bool(fell_back),
            "steps": list(steps),
            "logprob": round(logprob, 3) if logprob is not None else None,
            "words": len(text.split()),
            "end_punct": bool(text.rstrip().endswith((".", "!", "?", "…"))) if text else None,
            "empty": not bool(text.strip()),
            "n_sentences": n_sentences,
            "text": text,
            "probe": {
                "final_text": final_text,
                "final_empty": None if final_text is None else not bool(final_text.strip()),
                "final_degenerate": bool(final_degenerate),
                "draft_text": draft_text,
                "draft_empty": None if draft_text is None else not bool(draft_text.strip()),
                "float_saved": _probe_saved,
            },
        })
        self._seg_no += 1

    @_safe
    def note_event(self, kind: str, detail: str = "", data=None) -> None:
        """时间线上的一条事件（`kind` + 一句话的 `detail`）。

        ⭐ `data`（2026-10-17 加）是**给计数用的短字段**（功能使用度那条路）：
           属性值必须是数字 / 短串 / 短串列表，**不是**给人读的正文 ——
           它会被 `feature_usage.block()` 汇总进报告的 `feature_usage` 块。
        ⚠️⚠️ **别把文本内容塞进来**（标题 / 原话 / 日期值）：凡是 `feature.*` 的事件，
           字段一律过 `feature_usage.clean()` 的白名单（**落盘前最后一道**，
           见下面的实现）—— 采集的是"用了没用"，不是"写了什么"。
        """
        ev = {"t": round(time.monotonic() - self.t0, 2),
              "kind": kind, "detail": detail[:200]}
        small = _small_data(data)
        if small:
            if str(kind).startswith(feature_usage.PREFIX):
                # ⚠️⚠️ **功能事件在落盘前再过一次白名单**（`feature_usage.clean`）——
                #    这样「报告里没有正文」不靠调用点自觉，而是**这份文件**说了算：
                #    就算上游手滑把标题塞进 `data`，写进 report.json 的也只有
                #    词表里的那几个字段（认不出的动作名 → 连 `data` 都不存，
                #    事件本身还在，`block()` 会把它计进 `unknown`）。
                item = feature_usage.clean(
                    str(kind)[len(feature_usage.PREFIX):], small)
                small = item[1] if item is not None else {}
            if small:
                ev["data"] = small
        self.events.append(ev)

    @_safe
    def note_correction(self, fixed: str, raw: str) -> None:
        """一句的**两级矫正对**：`fixed` = LLM 矫正后的英文，`raw` = 原始 ASR。

        ⭐ 这是「**矫正到底改了什么**」唯一的量化口径 —— 在那之前这一格完全瞎。
        ⚠️ 调用点是 `main.drain()` 的 `"final"` 分支（那里才有这一对），
           **不是** `note_segment`（那边的草稿走另一条 `draftq` 管线，
           而且是逐句翻译过的，凑不出这一对）。
        ⚠️⚠️ `fixed` 为空 = **矫正失败/没做**（翻译挂了那条路会把 en 置空），
           **不是"被改没了"** —— 要单独计 `no_fix`，别混进 `changed`。
           `obsidian_writer.append` 的 docstring 点名了这个风险：
           「LLM **偶尔会过度修正**（把正确的词改错）」。
        ⚠️ **只累计计数，不存文本** —— 文本已经在 `segments[].text` 里了，别存两份。
        """
        c = self._corr
        c["pairs"] += 1
        if not fixed:
            c["no_fix"] += 1
            return
        wf, wr = len(fixed.split()), len(raw.split())
        c["words_fixed"] += wf
        c["words_raw"] += wr
        if fixed.strip() == (raw or "").strip():
            c["identical"] += 1
        else:
            c["changed"] += 1

    @_safe
    def note_translate(self, zh_first_ms=None, zh_done_ms=None, seg_to_zh_ms=None,
                       model: str = "", idle_before_ms=None) -> None:
        """⭐ 一句定稿的**译文延迟**（3.9.7 第 3 项）—— 只记数字与引擎名，不记文本。

        口径见 `tr_latency` 的文件头：`zh_first_ms` / `zh_done_ms` 从"英文送进翻译"
        算起，`seg_to_zh_ms` 从那**一段音频结束**算起（后者才是用户真正等的时间），
        `model` = 实际出译文的引擎（云端模型名 / `local`；没出中文 = 空串）。
        ⭐ 3.9.8 ⑥：`idle_before_ms` = 这次定稿翻译**开始时**距上一次翻译**结束**多久
           （第一次 = `None`）。它决定 `translation_latency.by_idle` 分桶 ——
           ⚠️ **不落 `.live.jsonl`**（那是 `tr_latency` 的 4 元组，形状一个字没动）。

        ⚠️ 是**一句一条**的原始数（不是计数器）：收尾在 `finish()` 里汇成
           `translation_latency` 的 p50 / p90。这里只在内存里 append，**不落盘**。
        """
        self._tr.append({"zh_first_ms": zh_first_ms, "zh_done_ms": zh_done_ms,
                         "seg_to_zh_ms": seg_to_zh_ms, "model": model,
                         "idle_before_ms": idle_before_ms})

    @_safe
    def note_streamq_dwell(self, ms: float) -> None:
        """⭐ 3.9.8 ②：`streamq` 一条 item 从 `put` 到被 `drain()` 取出的停留时间（毫秒）。

        ⚠️ 由 `_WakeQueue` 在自己**装了 stats 回调**时才调（没装 = 连时间戳都不记）。
        ⚠️ 只 append 原始数（p50/p90/p99 算不出来），像 `note_translate` 一样在内存里长。
        """
        if len(self._sq_ms) < DWELL_MAX:
            self._sq_ms.append(float(ms))

    @_safe
    def note_view(self, rows: int, lines: int, width: float) -> None:
        """⭐ 3.9.8 ⑤：字幕视图的一次采样（视口可见行数 / 中文档位行数 / 面板宽）。

        ⚠️ `overlay` 在 pump 里**每秒最多采一次**（它自己限流）；这里按**时间加权**
           把「上一次采样到这一次」的秒数记进上一份样本，所以累计秒数 ≈ 该档位在屏上的时长。
        ⚠️ 视图状态**跨线程**（快照线程也读它）—— 全在 `_view_lock` 里改（审查 D8）。
        """
        now = time.monotonic()
        with self._view_lock:
            self._view_close(now)
            self._view_cur = (int(rows), int(lines), float(width))
            self._view_t0 = now
            self._view_n += 1
            if len(self._view_w) < VIEW_W_MAX:
                self._view_w.append(float(width))

    @_safe
    def note_merge_item(self, job: dict, en: str, zh: str, replaced: bool) -> None:
        """⭐ 3.9.8 ③：一次跨段半句合并的**原文**（触发的那一刻 + 重翻结果）。

        `job` = `fragment_merge.MergeTracker.on_line` 的产物（含 `tail_en/tail_zh/
        next_en/next_zh/gap_s/trigger`）；`en`/`zh` = 重翻后的合并文本（失败 = 空串）；
        `replaced` = 屏上那两行**真的**被换掉了（`False` = 重翻失败 / 行已被别的路径改过）。
        ⚠️ 上限 `TEXT_ITEMS_MAX` 条（一节课触发次数远低于此；封顶防异常膨胀）。
        """
        if len(self._merge_items) >= TEXT_ITEMS_MAX:
            return
        self._merge_items.append({
            "t": round(time.monotonic() - self.t0, 2),
            "gap_s": None if job.get("gap_s") is None else round(float(job["gap_s"]), 3),
            "trigger": str(job.get("trigger") or ""),
            "tail_en": str(job.get("tail_en") or ""),
            "tail_zh": str(job.get("tail_zh") or ""),
            "next_en": str(job.get("next_en") or ""),
            "next_zh": str(job.get("next_zh") or ""),
            "merged_en": str(en or ""),
            "merged_zh": str(zh or ""),
            "replaced": bool(replaced),
        })

    @_safe
    def note_backfill_items(self, items) -> None:
        """⭐ 3.9.8 ③：课后补译**真补出来**的条目 `[{en, zh}, …]`（上限 `TEXT_ITEMS_MAX`）。

        ⚠️ 传进来的只该是 `backfill_entries` **换掉的那些**（`is not` 旧对象）——
           "补了哪几句、补成什么样"是这一格的全部意义，别把整节课的 entries 塞进来。
        """
        for it in (items or []):
            if len(self._backfill_items) >= TEXT_ITEMS_MAX:
                return
            self._backfill_items.append({"en": str((it or {}).get("en") or ""),
                                         "zh": str((it or {}).get("zh") or "")})

    # ---- ⭐ 3.9.8 ①④⑤：overlay 注入的钩子（都在 AppKit 主线程上，必须 O(1)）----
    @_safe
    def on_vis(self, visible: bool) -> None:
        """⭐ ① 窗口可见性刚变了（`overlay._refresh_visibility` 注入）。**绝不抛**。

        ⚠️ 同时收口 ⑤ 的视图计时：不可见期间**不该**算进任何"行数档位"的时长里。
        """
        if self.energy is not None:
            self.energy.on_vis(visible)
        with self._view_lock:
            self._view_close(time.monotonic())

    @_safe
    def add_wait(self, tier: str, seconds: float) -> None:
        """⭐ ① pump 一档的**实际**等待时长（`overlay._yield_to_runloop` 注入）。"""
        if self.energy is not None:
            self.energy.add_wait(tier, seconds)

    def set_capture_probe(self, fn) -> None:
        """U1-A：装「读声卡回调时间戳 + 缓冲深度」的函数（`src.cb_probe`）。"""
        self._cap_probe = fn if callable(fn) else None

    def _cap_probe_fields(self) -> dict:
        """U1-A：停顿条目多带的两项。无探针 / 文件回放 / 探针出错 → 两项 `None`。**绝不抛**。"""
        out = {"cb_age_s": None, "q_depth": None}
        try:
            r = self._cap_probe() if self._cap_probe is not None else None
            if r is not None:
                age, depth = r
                out["cb_age_s"] = None if age is None else round(float(age), 3)
                out["q_depth"] = int(depth)
        except Exception:                                 # noqa: BLE001
            pass
        return out

    @_safe
    def note_loop(self, total_s: float, phases, pump_event=None) -> None:
        """U1-A：主循环**一轮**（不含刻意让步）的耗时。⚠️ 每轮都调 → 快路径必须只是一次比较。

        `phases`：`LOOP_PHASES` 顺序的 6 元组（主循环用，免得每轮建 dict）或同名 dict；
        `pump_event`：这一轮 pump 里最慢事件的 `(类型, 秒)`，没有则 None。
        只在 ≥ `LOOP_STALL_S` 时才建明细；明细留最长的 `LOOP_STALLS_MAX` 条。
        """
        if total_s < LOOP_STALL_S:
            return
        for i, th in enumerate(LOOP_STALL_BANDS):
            if total_s >= th:
                self._loop_n[i] += 1
        self._loop_total_s += total_s
        ph = phases if isinstance(phases, dict) else dict(zip(LOOP_PHASES, phases))
        item = {"t_s": round(time.monotonic() - self.t0, 2), "total_s": round(total_s, 3),
                "phases": {k: round(float(v), 3) for k, v in ph.items()},
                "pump_event": (None if pump_event is None else
                               {"type": pump_event[0], "s": round(float(pump_event[1]), 3)})}
        if len(self._loop_items) < LOOP_STALLS_MAX:
            self._loop_items.append(item)
        else:
            j = min(range(len(self._loop_items)), key=lambda k: self._loop_items[k]["total_s"])
            if item["total_s"] > self._loop_items[j]["total_s"]:
                self._loop_items[j] = item

    def _loop_block(self) -> dict:
        """U1-A：进报告 `blocks.ui.loop_stalls`。"""
        n = list(self._loop_n)
        return {"n_ge_0.3s": n[0], "n_ge_1s": n[1], "n_ge_3s": n[2],
                "total_s": round(self._loop_total_s, 2),
                "items": sorted(list(self._loop_items), key=lambda d: -d["total_s"])}

    def _capture_tick(self, w: float) -> None:
        """④ 一块音频到达：记第一块时刻、算与上一块的墙钟间隔。纯记账（被 `note_chunk` 包着）。"""
        if self._cap_first_wall is None:
            self._cap_first_wall = w
        elif self._cap_last_wall is not None and (w - self._cap_last_wall) > CAPTURE_GAP_S:
            gap = w - self._cap_last_wall
            self._cap_gap_n += 1
            self._cap_gap_total += gap
            if len(self._cap_gaps) < CAPTURE_GAPS_MAX:
                self._cap_gaps.append({"t_wall_offset_s": round(w - self._cap_first_wall, 3),
                                       "gap_s": round(gap, 3), **self._cap_probe_fields()})
        self._cap_last_wall = w

    def _view_close(self, now: float | None = None) -> None:
        """⑤ 把「上一次采样 → 现在」的秒数记进上一次那份样本（时间加权）。**绝不抛**。

        ⚠️ 读改写 `_view_rows_s` / `_view_lines_s` 在 `_view_lock` 里（可重入）——
           快照线程也可能在跑（审查 D8）。
        """
        with self._view_lock:
            cur = self._view_cur
            if cur is None:
                return
            if now is None:
                now = time.monotonic()
            dt = now - (self._view_t0 if self._view_t0 is not None else now)
            rows, lines, _w = cur
            if dt > 0:
                self._view_rows_s[rows] = self._view_rows_s.get(rows, 0.0) + dt
                self._view_lines_s[lines] = self._view_lines_s.get(lines, 0.0) + dt
            self._view_cur = None
            self._view_t0 = None

    def _view_block(self) -> dict:
        """⑤ 视图块（进 `blocks.ui.view`）。宽度 p50 用 `np.median`。

        ⚠️⚠️ **先取副本再算**（审查 D8）：`_view_rows_s` 是 UI 线程在写的 dict，
           直接 `sorted(...items())` 时若它恰好新增键会抛 `RuntimeError: dict changed
           size during iteration` —— 而调用方是快照线程，异常被静默吞掉 = 快照凭空消失。
        """
        with self._view_lock:
            rows_s = dict(self._view_rows_s)
            lines_s = dict(self._view_lines_s)
            widths = list(self._view_w)
            n = self._view_n
        out = {"samples": n,
               "rows_s": {str(k): round(v, 1) for k, v in sorted(rows_s.items())},
               "lines_s": {str(k): round(v, 1) for k, v in sorted(lines_s.items())},
               "width_p50": (round(float(np.median(np.asarray(widths, dtype=float))), 1)
                             if widths else None)}
        return out

    def energy_block(self, screen_hz: float | None = None) -> dict:
        """① 能耗块（收尾调一次）。**永不抛** —— 采不到只给 `{available: false, reason}`。"""
        if self.energy is None:
            return {"available": False, "reason": "rusage 探测建不起来"}
        try:
            return self.energy.block(screen_hz)
        except Exception as e:                            # noqa: BLE001
            return {"available": False, "reason": f"{type(e).__name__}: {str(e)[:80]}"}

    @_safe
    def note_capture_stop(self) -> None:
        """收音**真正停止**的时刻（`src.close()` 之前调一次）。只冻结参照点，不结算。

        ⚠️ 2026-11-10：`capture_block()` 在收尾里被调用的位置晚于「问存不存笔记 /
        总结收尾 / 写笔记」——用它当时的 `now` 算尾部缺口，会把正常收尾（15–25 s，
        失败路径无上限）全算成录音断档。尾部缺口只能用「停采 - 最后一块」。
        """
        if self._cap_stop_wall is None:
            self._cap_stop_wall = self._wall()

    def capture_block(self) -> dict:
        """④ 收音断档块（收尾调一次）。**永不抛**。"""
        try:
            first = self._cap_first_wall
            if first is None:
                return {"available": False, "reason": "一块音频都没收到"}
            now = self._wall()
            end = self._cap_stop_wall if self._cap_stop_wall is not None else now
            # ⚠️ `wall_s` 保持既有口径（写报告时刻 − 首块，含收尾等待）；
            #    `deficit_s` 改用**停采时刻** —— 面板把它叫「断档秒」，正常收尾
            #    的 15–25 s 不该算进去，最后一块之后的真空则要算进去。
            wall = max(0.0, now - first)
            cap_wall = max(0.0, end - first)
            audio_s = self._n_samples / SR
            tail_s = 0.0
            if self._cap_last_wall is not None:
                tail = max(0.0, end - self._cap_last_wall)
                if tail > CAPTURE_GAP_S:
                    tail_s = tail
            return {
                "available": True,
                "wall_s": round(wall, 1),
                "audio_s": round(audio_s, 1),
                #: 停采前墙钟比音频长了多少 —— > ~0.2 s/块 就是"中间没在听"。
                "deficit_s": round(max(0.0, cap_wall - audio_s), 1),
                "gaps": {"n": self._cap_gap_n, "total_s": round(self._cap_gap_total, 1),
                         "items": list(self._cap_gaps), "tail_s": round(tail_s, 1)},
                "first_block_epoch": round(first, 3),
                "last_block_epoch": (None if self._cap_last_wall is None
                                     else round(self._cap_last_wall, 3)),
            }
        except Exception as e:                            # noqa: BLE001
            return {"available": False, "reason": f"{type(e).__name__}: {str(e)[:80]}"}

    # ---- ⭐ 3.10 `device` 块：start / end / ⏱ 每 10 分钟 ----
    @_safe
    def note_device_start(self, src=None) -> None:
        """开课的设备/环境快照（`device` 块的 start）。⚠️ **测试模式专用**。

        `src` = 正在用的音源（拿它的 `device_name`；**不开第二条流**）。
        之后每 `DEVICE_SAMPLE_S` 由 `note_device_tick` 补一份便宜样本。
        """
        self._device = {"start": device_start(src), "samples": []}
        self._device_next = time.monotonic() + DEVICE_SAMPLE_S

    @_safe
    def note_device_tick(self) -> None:
        """⏱ 便宜采样（低电量模式 / 热压力 / 网络类型），每 `DEVICE_SAMPLE_S` 一次。

        ⚠️ **搭主循环既有的设备探查定时器**（`main` 里 `_dev` 那个，2 s 一跑）——
           没新线程、没新轮询；没到间隔就是**一次单调钟比较**直接返回。
        """
        dev = getattr(self, "_device", None)
        if not dev or dev.get("start") is None:
            return
        now = time.monotonic()
        if now < getattr(self, "_device_next", 0.0):
            return
        self._device_next = now + DEVICE_SAMPLE_S
        s = device_cheap()
        s["t_s"] = round(now - self.t0, 1)
        dev["samples"].append(s)
        # ⭐ 3.10：**临时报告快照**（搭同一趟 10 分钟的车）—— 收尾要是被打断
        #    （合盖 / 被杀 / 断电），下次启动补传的就是这一份（好过什么都没有）。
        self._snapshot_report()

    def _snap_stats(self) -> dict:
        """课中快照的账（进正式报告，见 `report_payload`）。"""
        return {"n": self._snap_n, "last_ms": self._snap_ms,
                "last_bytes": self._snap_bytes,
                "off": (self._snap_off or None)}

    def _snapshot_report(self) -> None:
        """课中把当前 `report.json` 内容**临时落一份**（标 `provisional`）。永不抛。

        ## 为什么要有它

        正式报告是**内存里那些累加器的快照** —— 进程一死（合盖 / 强杀 / 断电）
        就什么都没了，而 `recover_pending` 只能补传**已经落盘**的东西。课中每
        10 分钟先落一份"到目前为止"，最坏情况下补传的是它（标记 `provisional`，
        读的人一眼知道这不是完整版）。

        ## 三条纪律

        - **原子**（`_atomic_json`，tmp→rename）：半截 JSON 不冒充报告
          （`recover_pending` 按文件名收它，不解析内容）。
        - **≤ `PROVISIONAL_MAX_MS`**：构建 + 序列化超过预算就**不再采** ——
          每 10 分钟一次的开销也不许失控（快照只是"好过没有"，不值大钱）。
        - **跑在后台短命线程上**：本函数由 `note_device_tick` 调，而它跑在**音频
          循环**上 —— 一大坨 `json.dumps` 在 GIL 下会顶住音频回调（那是这个工具
          最不能出的毛病）。一次只跑一个（`_snap_thread`），收尾前收干净。
        """
        if self.stem is None or self._snap_off:
            return
        th = self._snap_thread
        if th is not None and th.is_alive():
            return                                           # 上一份还没写完
        try:
            self._snap_thread = threading.Thread(
                target=self._snapshot_worker, daemon=True, name="cl-snap")
            self._snap_thread.start()
        except Exception:                                    # noqa: BLE001
            pass                                             # 起不了线程 -> 这次不采

    def _snapshot_worker(self) -> None:
        """快照线程本体：构建 -> 量耗时 -> 在预算内才落盘。**永不抛。**"""
        try:
            t0 = time.monotonic()
            payload = self.report_payload(provisional=True)
            blob = json.dumps(payload, ensure_ascii=False, indent=1)
            ms = (time.monotonic() - t0) * 1000
            if ms > PROVISIONAL_MAX_MS:
                # ⚠️ 超预算 -> **这次不写、以后也不采**（记一条 event 说明为什么；
                #    报告里 `provisional_snapshots.off` 也能看到）。
                self._snap_off = f"构建+序列化 {ms:.0f} ms > {PROVISIONAL_MAX_MS:.0f} ms"
                self.events.append({"t": round(time.monotonic() - self.t0, 2),
                                    "kind": "provisional_skipped",
                                    "detail": self._snap_off})
                return
            out = str(self.stem) + ".report.json"
            # ⚠️ 与 `finish` 的正式写入**同一把锁**，且**收尾一开始就不许写**
            #    （`_finishing`）—— "临时的"盖掉"正式的"是这一块唯一会丢数据的方式。
            with self._snap_lock:
                if self._finishing:
                    return
                ok = _atomic_json(out, payload)
            if ok:
                self._snap_n += 1
                self._snap_ms = round(ms, 1)
                self._snap_bytes = len(blob.encode("utf-8"))
        except Exception:                                    # noqa: BLE001
            pass

    def _finish_snapshots(self) -> None:
        """收尾前把快照线程收干净（有界）—— 别让"临时的"盖掉"正式的"。永不抛。

        ⚠️ 超时（卡在构建里）也不去抢它的锁：`_finishing` 已经置位，它**看到就不会
           写**；正式那份写入用同一把锁，所以顺序永远是"快照在前、正式的在后"。
        """
        th = self._snap_thread
        if th is not None and th.is_alive():
            try:
                th.join(timeout=5.0)
            except Exception:                                # noqa: BLE001
                pass

    def device_block(self, src=None) -> dict:
        """收尾的 `device` 块：`{start, end, samples}`。**永不抛**（失败 = null）。

        ⚠️ `end` 里含**我们自己的体积扫描**（后台线程 + 5 s 预算，超了 `partial`）——
           这是这一块里唯一可能花掉几秒的东西（本机实测 0.5 s）。
        """
        dev = getattr(self, "_device", None) or {}
        try:
            end = device_end(src)
        except Exception:                                 # noqa: BLE001
            end = None
        return {"start": dev.get("start"),
                "end": end,
                "samples": list(dev.get("samples") or [])}

    @_safe
    def note_ui(self, name: str) -> None:
        """⭐ **UI 使用度**（采集面 ⑦）：某个交互被用了几次。

        名字由 `overlay` 那边给（`submit` / `ask` / `new_topic` / `latest` / `lost` /
        `outline` / `trans_mode` / `quit` / `hide` / `show` / `on_top` / `not_on_top` / `reopen` / `edge_tab`，
        以及 3.9.7 文字稳定包那两个：`draft_append` / `draft_rewrite` ——
        草稿更新里「纯追加」与「改了前面已显示的词」各多少次，用来量逐词淡换的收益）。

        ⚠️ **只自增一个计数，不 append 事件** —— 它跑在 AppKit **主线程回调**里，
           而按钮可以连点几十下。「每次一个事件」会把 `events` 撑爆、
           也会把真正的时间轴事件挤没（同 `_safe` 那条防刷屏的理由）。
        ⭐ 用途：**功能有没有被用**。纲要从没被打开过 = 最大的产品信号，
           而在这之前**一条数据都没有**。
        """
        self._ui[name] = self._ui.get(name, 0) + 1

    @_safe
    def note_ui_value(self, name: str, value) -> None:
        """往 UI 使用度里放一个**快照值**（不是计数）—— 例：收尾时的译文超限统计。"""
        self._ui[name] = value

    @_safe
    def note_block(self, name: str, data) -> None:
        """收下一块**「整块」**的数据（不是流式事件）—— 收尾时原样进 `report.json`。

        与 `note_event` 的分工：事件是**时间轴上的点**（按钮点了、设备换了），
        块是**一整份快照**（归一化器计数器、VAD 诊断、实时总结的 stats…）。
        ⚠️ 名字必须在 `BLOCKS` 里 —— 写错的名字**不会**悄悄建一个新键，
           而是进 `events` 报一声（见下）。这一条防的是「打错一个字母，
           报告里多一个空键，而你以为采到了」。
        ⚠️ **不深拷贝** —— 调用方在 `finish()` 之前别再改那块数据。
           （真要改的场合：先 `dict(...)` 一份再传。）
        """
        if name not in BLOCKS:
            self.events.append({"t": round(time.monotonic() - self.t0, 2),
                                "kind": "bad_block",
                                "detail": f"未登记的块名 {name!r}（已知：{sorted(BLOCKS)}）"})
            return
        self._extra[name] = data

    # ---- 收尾 ----
    # ⚠️ 这里是**唯一**用 `_safe_loud` 的地方：它是最终落盘，失败了用户手里
    #    什么都没有 —— 静默吞掉等于"跑了测试模式但没有报告"，且查不出为什么。
    @_safe_loud
    def finish(self, vad_report: str = "", note_path: str = "",
               bundle: bool = True, trans_mode: str = "") -> str | None:
        # ⚠️ 第一件事：**关掉快照**（`_finishing`）—— 之后任何迟到的快照都不许写。
        self._finishing = True
        # ⭐ 2026-12-10：上课上传线程先停（**有界** join，绝不把收尾卡住）；
        #    剩下的走下课那条全速路（`main.start_upload`：条目已在也把
        #    report / 最后一段 / 逐字稿并进去再全速 pump）。
        if getattr(self, "_live", None) is not None:
            try:
                self._live.stop(1.0)
            except Exception:                             # noqa: BLE001
                pass
        # 把**收尾时**的翻译档位写进 journal：raw 档的补笔记恢复要靠它，
        # 而 worker 关闭 / 派生失败时没有 note_jobs spec 可读。
        if trans_mode:
            self._journal(trans_mode=str(trans_mode))
        if self._wav is not None:
            self._close_wav()
        if self.stem is None:
            return None
        # ⭐ 收尾转码：先把后台工人等一等（课上已经转掉大半），再转剩下的，最后对账。
        #    ⚠️ 排在**最前面**（报告落盘之前），这样报告里那个 `audio_saved`
        #       和 `audio_files` 说的是**最终状态**。
        #    ⚠️ 转码失败留下的 wav **也要列进去**（Worker 收 `audio.NNN.wav`）——
        #       不然没装 ffmpeg 的机器上只传得上报告和转录，音频**静默丢**。
        #    ⚠️⚠️ **wav 在这里才删**（工人自己不删，见 `_TranscodeWorker`）：
        #       拿到**验过的 opus** 才动它 —— "工人还在转、收尾已列清单"那个竞态里
        #       wav 一定还在盘上，最坏多传一份，绝不丢一段。
        self.audio_files = []
        if self.record_audio:
            self._transcode.drain(TRANSCODE_DRAIN_S)
            done = self._transcode.finished()
            for opus in done:
                try:
                    opus.with_suffix(".wav").unlink(missing_ok=True)
                except OSError:
                    pass
            self.audio_files += done
            self.audio_files += self._to_opus(skip=self._transcode.unfinished())
            # ⚠️ 对账：等收尾这几秒里工人可能又转完一段 —— 补进清单（去重）。
            self.audio_files += [p for p in self._transcode.finished()
                                 if p not in self.audio_files]
            self.audio_files += [w for w in self._wav_paths if w.exists()]
            self._journal(steps={"transcode": (
                "done" if not any(w.exists() for w in self._wav_paths) else "pending")})
        # ⚠️⚠️ **标记不在这里删**（3.10 改）：原来一进门就删 —— 之后"报告写到一半
        #    被杀 / 排上传之前被杀"就**没有任何残局记录**（音频与报告永远不上传）。
        #    现在它活到"上传已排队"（`journal_upload_done`，收尾那边调）；
        #    上传**关着**时没人会来排 —— 那时在 `finish()` 末尾自己撤（见下）。

        # ⭐ 报告内容：**唯一构建点**是 `report_payload`（课中那份临时快照也用它，
        #    见 `_snapshot_report`）。⚠️ 先把课中那个快照线程收干净 —— 它写的也是
        #    这个路径，别让"临时的"盖掉"正式的"。
        self._finish_snapshots()
        # ⭐⭐ 2026-12-10：上课上传的账（`blocks.upload_live`）—— 段数 / 字节 /
        #    用时 / 平均速率。接上了就写（一场没发也是如实记零）。
        # ⚠️ 2026-12-10 审查 #5：这行必须在 `_finish_snapshots()` **之后** —— 它是收尾里
        #    唯一动 `self._extra` 的地方，快照线程可能正在 `report_payload(provisional=True)`
        #    里遍历 `_extra` 的键，并发写有机会抛「dictionary changed size during
        #    iteration」且被静默吞掉 → 课中那份临时报告静默消失。挪后即消掉，
        #    仍在 `report_payload` 之前，语义不变。
        if getattr(self, "_live", None) is not None:
            self.note_block("upload_live", self.live_upload_summary())
        report = self.report_payload(vad_report=vad_report, note_path=note_path)
        out = str(self.stem) + ".report.json"
        # ⚠️ 与快照线程**同一把锁**（见 `_finish_snapshots`）—— 正式的这份必须是
        #    最后落盘的那份。
        with self._snap_lock:
            _atomic_json(out, report)
        # ⭐ 报告落盘了 —— journal 记一笔（它已经不只是"崩溃标记"，见 `_journal`）。
        self._journal(steps={"report": "done"})
        # ⭐⭐ 笔记那一步：`note_path` 是 writer 交上来的**落点**（没写成时是空串）。
        #     ⚠️ 只记"知道落点"，`done` 要**文件真在**才记 —— 不然补传那边会以为
        #        这节课有笔记、跳过重建。
        _np = str(note_path or "")
        if _np:
            self._journal(note_file=_np)
            if pathlib.Path(_np).is_file():
                self._journal(steps={"note": "done"})
        if bundle:
            self.bundle_path = make_bundle(self.stem, out, self.session_path,
                                           audio_paths=getattr(self, "audio_files", []))
        # ⭐ 2026-11-11：上传清单（哪些文件传、哪些只留本机）—— 随诊断包上传。
        if not make_upload_manifest(self.stem, note_path=note_path):
            print("⚠ 上传清单没写成（不影响报告/音频）", flush=True)
        # ⚠️ 上传**关着**时没人会来调 `journal_upload_done()` —— 那时在这里自己撤。
        #    ⚠️ 判据与 `main.start_upload` **同一个**（`upload.upload_enabled()`），
        #       不许各写一份 env 判断。
        if not upload_mod.upload_enabled():
            self.journal_upload_done()
        return out

    def report_payload(self, *, vad_report: str = "", note_path: str = "",
                       provisional: bool = False) -> dict:
        """这节课 `report.json` 的内容 —— **唯一构建点**。

        两个调用方：收尾的正式版（`finish`）与课中每 10 分钟的临时快照
        （`_snapshot_report`）。字段口径**不许各写一份** —— 快照要是少了哪一格，
        崩溃补传上去的那份报告就缺那一格，而没人会知道是"快照没采"还是"真没有"。

        ⚠️ `provisional=True` 时**不碰共享状态**：`_extra` 里那几个派生格
           （`ui.view` / `merge.items` / `backfill.items`）是 `setdefault` 语义
           （"外部显式 `note_block` 过就以它为准"），而快照跑在**课中** ——
           它要是先填了，收尾那份正式报告就会拿到 10 分钟前的旧 items
           （merge / backfill 会少最后一段）。所以快照用副本。
        """
        dur = time.monotonic() - self.t0
        cpu = self._cpu() - self._cpu0
        rms_all = float(np.sqrt(self._sum_sq / max(self._n_samples, 1)))
        segs = self.segments
        n = max(len(segs), 1)

        def pct(cond) -> float:
            return round(sum(1 for s in segs if cond(s)) / n * 100, 1)

        def ppct(field: str):
            """**主模型（Whisper）那一侧**的比例 —— 这才是「空转写」的正确口径。

            ⭐ 2026-10-07：原来只有「最终文本空没空」那一格，而它是**两个模型混在一起**
            的结果（主模型空/退化时才轮到兜底模型）→ 分不出是谁空的。那次绕远路就是
            这么来的：拿**兜底模型**离线跑，把它的空当成了"空转写"。
            取不到（老调用方没传 `probe`）时返回 `None` —— **不许当成 0**。
            """
            vals = [(s.get("probe") or {}).get(field) for s in segs]
            vals = [v for v in vals if v is not None]
            return round(sum(1 for v in vals if v) / len(vals) * 100, 1) if vals else None

        # 电平的分布 —— 用逐块 RMS/峰值的百分位, 看这节课的动态范围
        rms_blocks = np.asarray([x for x in self._block_rms if x > 0] or [1e-9])
        peak_blocks = np.asarray(self._block_peaks or [1e-9])
        rms_dbfs = 20 * np.log10(np.maximum(rms_blocks, 1e-9))
        peak_dbfs = 20 * np.log10(np.maximum(peak_blocks, 1e-9))
        # 动态范围 = 响块的峰值(p95) 减 静块的底噪(p5) —— 远场衰减大的课这个数会很大
        dyn_range = float(np.percentile(peak_dbfs, 95) - np.percentile(rms_dbfs, 5))

        # ⭐ UI 使用度是**累加**出来的（`note_ui` 每次自增），不经 `note_block` ——
        #    收尾这里补进 `_extra`，让七格在报告里**形状一致**（都在 `blocks` 下）。
        #    ⚠️ 用 `setdefault` 是防"调用方也显式 note_block 过一次 ui"（那样以它为准）。
        # ⭐ 3.9.8：新采的那些格落在**已有的块**里（形状与既有的 `zh_overflow` / `hidden_s`
        #    一致），不另建顶层键 —— `block_names` 那套"该有哪几块"的清单因此不用动形状。
        #    ⚠️⚠️ 快照（`provisional`）走**副本**：`setdefault` 是"先到先得"，而快照
        #       跑在课中 —— 它要是先填了，正式报告就拿到 10 分钟前的旧 items。
        #       见 `report_payload` 的 docstring。
        # ⭐⭐ 2026-10-18 审查 D8：`_view_close()` 会改写共享的视图采样状态
        #    （`_view_rows_s` / `_view_lines_s` / `_view_cur` / `_view_t0`），而 provisional
        #    快照跑在 **`cl-snap` 后台线程**上、UI 线程的 `note_view` 也在改同一批状态 ——
        #    所以 provisional 那条路**不 close**（只读一份副本）；正式那份（收尾线程，
        #    已 join 掉快照线程）才 close。
        if provisional:
            extra = dict(self._extra)
            _ui = dict(extra.get("ui") or {})
            _ui.setdefault("streamq_dwell_ms", dwell_summary(self._sq_ms))
            _ui.setdefault("view", self._view_block())
            _ui.setdefault("loop_stalls", self._loop_block())
            extra["ui"] = _ui
            _mg = dict(extra.get("merge") or {})
            _mg.setdefault("items", list(self._merge_items))
            extra["merge"] = _mg
            _bf = dict(extra.get("backfill") or {})
            _bf.setdefault("items", list(self._backfill_items))
            extra["backfill"] = _bf
        else:
            self._view_close()          # ⭐ 正式那份（收尾线程）才收口视图计时（D8）
            self._extra.setdefault("ui", dict(self._ui))
            _ui = self._extra.get("ui")
            if isinstance(_ui, dict):
                _ui.setdefault("streamq_dwell_ms", dwell_summary(self._sq_ms))
                _ui.setdefault("view", self._view_block())
                _ui.setdefault("loop_stalls", self._loop_block())
            _mg = self._extra.setdefault("merge", {})
            if isinstance(_mg, dict):
                _mg.setdefault("items", list(self._merge_items))
            _bf = self._extra.setdefault("backfill", {})
            if isinstance(_bf, dict):
                _bf.setdefault("items", list(self._backfill_items))
            extra = self._extra
        # 课中快照：正式那份还没成型（收尾才填 `audio_files`）—— 列**盘上现在有的**
        # （wav 与后台已经转好的 opus），读的人一眼知道音频到哪一步了。
        _audio_files = list(getattr(self, "audio_files", []))
        if provisional and not _audio_files:
            _audio_files = ([p for p in self._wav_paths if p.exists()]
                            + [p for p in self._transcode.finished() if p.exists()])
        report = {
            # ⭐ 3.11：schema 版本（见 `REPORT_VERSION`）。
            "report_version": REPORT_VERSION,
            "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
            "session_file": str(self.session_path) if self.session_path else None,
            "note_file": note_path,
            "audio_saved": bool(self.record_audio),
            # ⭐ 分段之后是**多个**文件（`<stem>.001.opus` …）。⚠️ 空表 = 没录，
            #    或者**转码全失败了**（后者看 `events` 里的 `transcode_failed`）。
            "audio_files": [str(x) for x in _audio_files],
            "duration_s": round(dur, 1),
            "audio": {
                "n_samples": self._n_samples,
                "audio_s": round(self._n_samples / SR, 1),
                "peak": round(self._peak, 4),
                "rms_dbfs": round(20 * np.log10(max(rms_all, 1e-9)), 1),
                "block_rms_dbfs_p5": round(float(np.percentile(rms_dbfs, 5)), 1),
                "block_rms_dbfs_p50": round(float(np.percentile(rms_dbfs, 50)), 1),
                "block_rms_dbfs_p95": round(float(np.percentile(rms_dbfs, 95)), 1),
                "dynamic_range_db": round(dyn_range, 1),
            },
            "resource": {
                "cpu_s": round(cpu, 1),
                "audio_s_per_cpu_s": round((self._n_samples / SR) / max(cpu, 1e-9), 2),
                # ⚠️ 这两个是"每音频秒的 CPU 秒"和"CPU/墙上时间"。
                # 后者在 --speed>1 的回放里会被**放大**(墙钟比音频短), 别跨速度比。
                "cpu_s_per_audio_s": round(cpu / max(self._n_samples / SR, 1e-9), 3),
                "cpu_pct_of_walltime": round(cpu / max(dur, 1e-9) * 100, 1),
                "rss_peak_mb": round(self._rss_peak, 0),
            },
            "asr": {
                "segments": len(segs),
                "words": sum(s["words"] for s in segs),
                "empty_pct": pct(lambda s: s["empty"]),
                # ⭐ 主模型那一侧（见 `ppct`）：`empty_pct` 是**两模型混合**的结果，这两格才分得开
                "final_empty_pct": ppct("final_empty"),
                "final_degenerate_pct": ppct("final_degenerate"),
                "no_end_punct_pct": pct(lambda s: s["words"] and not s["end_punct"]),
                # 语义(定稿上云后): 「想上云但最终没用上云的文本」(网络 / 熔断 / 退化 / 云端空串被补救)。
                "fell_back_pct": pct(lambda s: s["fell_back"]),
                # 最终文本来自谁(groq / qwen / local-nemotron / none)
                # ⚠️ 2026-11-20 之前的老报告里还会看到 local-whisper / local-parakeet —— 那是**历史值**，
                #    读旧数据时照旧认（这两个模型已从代码里删掉，不会再产出这两个值）。
                "source_pct": {k: round(v / n * 100, 1) for k, v in
                               collections.Counter(s["model"] for s in segs).items()},
                # 每一步出现的段数(同一段里同一步只算一次): cloud:timeout / local:nemotron / degenerate …
                # ⚠️ 老报告里的 local:parakeet / local:whisper 同理：读旧数据的兼容，不是现役值。
                "steps_counts": dict(collections.Counter(
                    st for s in segs for st in set(s.get("steps") or ()))),
                "asr_ms_p50": round(float(np.median([s["asr_ms"] for s in segs])), 1) if segs else None,
                "asr_ms_p95": round(float(np.percentile([s["asr_ms"] for s in segs], 95)), 1) if segs else None,
                "logprob_mean": round(float(np.mean([s["logprob"] for s in segs
                                                     if s["logprob"] is not None])), 3)
                if any(s["logprob"] is not None for s in segs) else None,
                # ⭐ 3.11.1：Soniox 一上线，`segments` 就**只**收"没走流"的本地兜底段了
                #    （`note_segment` 只在 final_worker 里调）。不标作用域的话，
                #    `fell_back_pct=100` / `source_pct=local-nemotron` 会被读成"整节都退回了"。
                "scope": ("local-fallback"
                          if int((extra.get("stream") or {}).get("sealed_n") or 0) > len(segs)
                          else "final"),
                "stream_sealed_n": int((extra.get("stream") or {}).get("sealed_n") or 0),
            },
            "correction": {
                # ⭐ 「两级矫正到底改了什么」—— 在那之前这一格完全瞎。
                **self._corr,
                "changed_pct": round(
                    self._corr["changed"]
                    / max(self._corr["pairs"] - self._corr["no_fix"], 1) * 100, 1),
                # ⚠️ 分母是「**真的比过了**的对数」（扣掉 `no_fix`）——
                #    矫正失败那些根本没得比，算进分母会把"改了多少"稀释掉。
            },
            # ⭐ 译文延迟（3.9.7 第 3 项，逐句数见 `note_translate`）。
            #    ⚠️ 放这儿（与 `correction` 并列）—— 两格都是**逐句聚合**。
            "translation_latency": latency_summary(self._tr),
            "notes": [
                "⭐ asr 块的 segments **只含没走 Soniox 流的定稿段**（本地兜底）。"
                "scope=local-fallback 时它与整节 ASR 质量无关 —— 整节看 blocks.stream "
                "（sealed_n / down_s / dropped_s）。",
                "logprob 只有 **Parakeet** 会填 —— Whisper 的 result.ys_log_probs 是空的。"
                "云端来源(groq / qwen)也没有 logprob; 定稿主要走云端时这个字段通常是 null, 不是采集失败。",
                "cpu_pct_of_walltime 在 --speed>1 的回放里会被放大;"
                "跨机器/跨速度比请用 cpu_s_per_audio_s。",
                "no_end_punct_pct 在 n<30 段时噪声很大(实测底线 ±18 个百分点),"
                "单节课的数字不要当结论。",
                "translation_latency.n 只数**真的等到过中文首字**的句子: 断网 / 空译文"
                "那些不进 n 也不进 by_model; seg_to_zh_ms 从该段音频结束(VAD 切段)"
                "算起, 含定稿 ASR + 排队 —— zh_first_ms 只量翻译那一段。",
                "blocks.energy: 分桶的**时间**用 monotonic, 报告的墙钟用 time.time;"
                "billed_energy 那三个计数器是**只读**系统调用, 实测有些机器在一段忙循环里"
                "根本不涨(0) —— 0 是「这一档没记到能量」, 不是「没耗电」。cpu_s 可拿"
                "resource.getrusage 对拍。",
                "blocks.capture.deficit_s = 停采时刻 - 首块 - 实际音频秒（不含写报告/收尾等待；"
                "文件回放(--speed≠1) 或断档会把它推大）。gaps.tail_s = 最后一块音频到停采"
                "之间的缺口（正常收尾不算）；断档明细看 gaps.items。系统/屏幕睡眠进 events。",
                "blocks.ui.streamq_dwell_ms = streamq 每条 item 从 put 到 drain 的停留"
                "时间(唤醒延迟); 空闲档 0.1 s / 隐藏档 0.25 s 若把字幕拖慢, 这里会看到 p90/p99 变大。",
                "blocks.ui.loop_stalls = 主循环一轮(不含刻意让步) ≥ 0.3 s 的次数/总秒数/最长 50 条明细"
                "(phases 各步耗时 + pump_event 最慢事件); gaps.items 的 q_depth ≈ 停顿秒数×10 → 主循环卡住、"
                "音频没丢; q_depth ≈ 0 → 声卡没送块, 这段可能没录到(文件回放两项为 null)。",
            ],
            "vad_report": vad_report,
            # ⭐ 七格采集面里那些「整块快照」（`note_block` 收的）。
            # ⚠️ `block_names` 是**该有哪几块**的清单 —— 缺了就一眼看得出来
            #    （不然读报告的人分不清「没采到」和「本来就没有」）。
            "blocks": extra,
            "block_names": sorted(BLOCKS),
            # ⚠️ `_safe` 吞掉的采集异常按方法名计数 —— **空 = 采集全干净**。
            #    没有它，「采集坏了」和「本来就没数据」在报告里长得一模一样。
            "collector_errors": self._safe_bad,
            "events": self.events,
            # ⭐ 功能使用度（作者 2026-10-17）：**只记动作与计数，不记任何文本**。
            #    ⚠️ 从 `events` 里那张 `feature.*` 时间线重新数出来的 —— 不是第二份账
            #       （口径定义在 `feature_usage.py`，判据在 `tests/test_feature_usage.py`）。
            #    ⚠️ 老文件里没这些事件 → 全零的块（渲染端不用 if）。
            "feature_usage": feature_usage.block(self.events),
            # ⭐ 3.10：课中那份临时快照的**开销账**（采过几次 / 最近一次多少 ms /
            #    多少字节 / 为什么停采）—— 正式报告里也带上，"快照值不值"有数可查。
            #    ⚠️ 一次都没采过就没有这个键（"没采"与"采了 0 次"不是一回事）。
            **({"provisional_snapshots": self._snap_stats()} if self._snap_n else {}),
            "segments": segs,
        }
        if provisional:
            # ⚠️ 读的人一眼知道"这不是完整版"（收尾那份没有这个键）。
            report["provisional"] = True
            report["snapshot_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        return report
