#!/usr/bin/env python3
"""本地实时课堂双语字幕 ClassLive 主入口。

用法:
  python main.py --source file ~/lecture_0909/rec_socio_crisis.m4a --ui terminal
  python main.py --source mic --ui overlay
  python main.py --source blackhole --ui overlay

线程模型:
  主线程  : 读音频块 -> Segmenter(只做 VAD 判定, 快速) -> 排空结果队列 -> 调 UI
  草稿线程: 对"当前句"做 ASR(latest-wins, 旧的丢弃)
  定稿线程: 句末 ASR + LLM 修正翻译 -> 结果队列
  => 音频循环永不阻塞; 所有 UI 调用都在主线程(悬浮窗要求)
"""
from __future__ import annotations
import argparse, atexit, collections, concurrent.futures, datetime, os, pathlib, queue, re, shlex, subprocess, sys, threading, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# ⭐⭐ 3.10：**半换的树不许开始上课** —— 上次换代码要是被打断（合盖 / 强杀 / 断电），
#    在**任何 app 模块被 import 之前**把它收尾（判据在 tests/test_update.py）。
#    ⚠️ 为什么非得在这儿：混着的树 import 到哪个坏文件就死在哪个坏文件上 ——
#       `main()` 都进不去，那时再修就晚了（现场与修法见
#       `update.repair_interrupted_apply()` 的 docstring）。
#    ⚠️ 常驻成本 = 一次 `import update`（纯 stdlib，见它文件头）+ 一次 `exists()`；
#       没有 journal（几乎每次启动）连 git 都不碰。
try:                                                              # 修不了也照常开课
    import update as _boot_update                                  # noqa: E402
    if _boot_update.apply_journal_path().exists():
        _boot_update.repair_interrupted_apply(say=lambda m: print(f"🧰 {m}", flush=True))
except Exception as _e:                                           # noqa: BLE001
    print(f"⚠ 上次更新的收尾没修成（{type(_e).__name__}）—— 照常启动", flush=True)
from capture import load_source, SR, SilenceWatch
from vad import Segmenter
import draft_policy
import stream_gate
from draft_translate import DraftTranslator, DraftView
import livemetrics
import feature_usage
import tr_latency
import fragment_merge
import draft_engine
import final_asr
from translator import select_term_zh, term_zh_map
from cloud_translator import (DEFAULT_CTX_CHUNK, load_api_key,
                              load_translator as load_cloud_translator,
                              answer_user_content)
from obsidian_writer import ObsidianWriter, resolve_vault, remember_vault
from build_notes import (TermNotes, format_gloss, detect_proper_nouns, lookup_term)
from testmode import LOOP_STALL_S, TestSession, system_info, transcode_one
import changelog
import debug_ctl
import keyentry
import instance_lock
import lang_gate
import models
import notice
import power
import speaker_label
import startup_hud

PARTIAL_MAX_S = 10          # 草稿只转写最近 N 秒, 限制单次耗时
DEVICE_CHECK_S = 2.0        # 实时音源: 多久重探一次「默认输入设备还是不是那个」
SLEEP_GAP_S = power.SLEEP_GAP_S   # 墙钟一次跳这么多 = 系统睡过一觉(见 check_clock_and_device)
#                                 ⚠️ **定义在 `power.py`** —— 收尾那个 `WakeWatch` 与
#                                 这条 2 s 保安线程共用同一份（两处各写 10.0 会漂）。
#: 收尾时留给实时总结的上限（秒）——提残余窗口 + 给当前章做一次正式合成。
#: ⚠️ 它只是**上限**，不是固定等待：正常那一节实测 6–9 秒就走完了。
#: ⚠️ 定这个数的约束是**收尾不能明显变慢**（复习层 / 写盘还在等它），而不是"够用"。
#: ⚠️ 2026-10-12：原话是「那一步本来就在等精修」—— 精修已默认不跑，理由换成上面这个。
#: 比它更长的一律放弃 —— 放弃之后 `ChapterWriter` 已关，迟到的写入是 no-op。
SUMMARY_FINISH_S = 25

#: 上传落点：**HTTPS PUT** 到 Cloudflare Worker（**用户零配置** —— 不再靠作者私人
#: ssh 别名 `bldcam`，那正是"朋友传不上来"的根）。落点常量在 `upload_endpoint.py`
#: （单一来源）。**想整个关掉**用 `CLASSLIVE_UPLOAD=0`
#:    （判据与离线回放必须用它 —— 不然每跑一次测试就真往 R2 传一份）。

#: 收尾时最多**等后台上传多久**。⚠️ 实测 9 MB = 1.8 秒（一节课的 Opus），
#: 所以 10 秒够正常那一次跑完；跑不完就留着，下次启动接着传。
#: ⚠️⚠️ **不能不等** —— 它是 **daemon 线程**，进程一退就被杀，
#:    结果是「报告传上去了、音频没传」（2026-09-30 实测就是这形状）。
#: ⚠️ 也不能无限等 —— 收尾那条路上用户已经在等了。
UPLOAD_JOIN_S = 10.0
#: ⭐ 3.10.1 诊断包上传的有界等待（秒）。
EXTRA_JOIN_S = 5.0

# 以这些词收尾(且无句末标点)→ 句子没说完, 不能单独送 LLM 翻译
DANGLING_TAILS = {
    "that", "which", "who", "whom", "whose", "where", "when", "because",
    "and", "or", "but", "so", "if", "as", "than", "to", "with", "in", "of",
    "on", "for", "at", "by", "from", "into", "about", "the", "a", "an", "is",
    "are", "was", "were", "be", "been", "will", "would", "can", "could",
    # 口语连读缩写(ASR 常按连读转写; 漏掉会把 "what we're" 当完整句)
    "we're", "they're", "you're", "i'm", "it's", "he's", "she's", "there's",
    "what's", "we've", "i've", "you've", "they've", "we'll", "i'll", "you'll",
    "won't", "don't", "doesn't", "didn't", "isn't", "aren't", "wasn't",
    "can't", "couldn't", "wouldn't", "shouldn't", "hasn't", "haven't",
}


def is_incomplete(text: str) -> bool:
    """以连词/介词/冠词/助动词收尾且无句末标点 → 判断为未说完。"""
    words = (text or "").strip().split()
    if not words:
        return False
    if text.rstrip().endswith((".", "!", "?", "…")):
        return False
    last = words[-1].lower().strip(".,!?\"'()[]")
    return last in DANGLING_TAILS


def strip_dangling(text: str, max_strip: int = 2) -> str:
    """草稿送翻前削掉结尾 1–2 个悬挂词（"... the limit of" → "... the limit"）。
    每削一个词都重新过 `is_incomplete`（口径一致，有句末标点就停）；削完不足 3 个词时不削。
    只用于**草稿**，定稿不动。"""
    words = (text or "").strip().split()
    for _ in range(max_strip):
        if len(words) <= 3 or not is_incomplete(" ".join(words)):
            break
        words.pop()
    return " ".join(words)


def all_settled(finalq, streamq, drafts, busy: bool, carry_text: str) -> bool:
    """收尾判据(停止/播完后的冲刷等待): 所有已收进来的语音都已变成落盘结果。

    ⚠️ 四项**必须一起看**, 只看队列会在两种真实场景丢最后一句(均实测复现):
    ① 半句挂在 carry 里等下一个 utterance 拼接 —— 此时 finalq/streamq 全空,
       但它还没送 LLM;
    ② 最后一句以悬挂词收尾 → 进 carry → 定稿线程退出时 `_force_emit_carry`
       才开始调 LLM —— 首字落地前队列恰好全空, 冲刷循环的"双检查"(间隔
       0.25s)会在云端首字延迟(~1s)内双双通过 → 提前 break, 最后一句丢失。
    所以除队列外还要看 busy(定稿线程正在 ASR/LLM)和 carry(还有半句没送出)。"""
    return (finalq.empty() and streamq.empty() and drafts.empty()
            and not busy and not carry_text)


#: Soniox 封口句的劈句上限（`_emit(max_words=)`）；本地 VAD 段仍是 25。
STREAM_MAX_WORDS = 40


def split_sentences(text: str, max_words: int = 25) -> list[str]:
    """按句末标点把 ASR 长段切成句子。
    - 过短碎片(<=2词)并入前一句;
    - 无标点 run-on: 优先在逗号/分号处切, 否则才按词数切(避免劈开语法结构)。"""
    text = (text or "").strip()
    if not text:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    out: list[str] = []
    for p in parts:
        if out and len(p.split()) <= 2:
            out[-1] = f"{out[-1]} {p}"
        else:
            out.append(p)

    final: list[str] = []
    for s in out:
        words = s.split()
        if len(words) <= max_words:
            final.append(s)
            continue
        idx = 0
        while idx < len(words):
            chunk = words[idx:idx + max_words]
            if idx + max_words < len(words):
                cut = None
                for j in range(len(chunk) - 1, max(1, len(chunk) // 2), -1):
                    if chunk[j].endswith((",", ";", ":")):
                        cut = j + 1
                        break
                if cut:
                    final.append(" ".join(chunk[:cut]))
                    idx += cut
                    continue
            final.append(" ".join(chunk))
            idx += max_words
    return final or [text]


def split_carry(text: str, max_words: int = 25) -> tuple[str, str]:
    """(立刻上屏的部分, 要挂起等下一段的半句)。只看**最后一句**：
    它没有句末标点、以悬挂词结尾（`is_incomplete`）、且 < max_words 词，才挂起。"""
    sents = split_sentences(text)
    if not sents:
        return "", ""
    last = sents[-1]
    if is_incomplete(last) and len(last.split()) < max_words:
        return " ".join(sents[:-1]), last
    return text, ""


def now() -> str:
    return time.strftime("%H:%M:%S")


def echo(msg: str) -> None:
    print(msg, flush=True)


# 终端提示等多久算「人不在」。⚠️ **这个数是拍的，没有测量背书** ——
# 真正该测的是「作者离开键盘多久」，无从测。改这里**不影响 UI 那条路**（那条走卡片倒计时）。
# 2026-10-14 作者：60 → 20 秒（下课就走的人不该多等 40 秒才开始写笔记；超时 = 存，不丢东西）。
ASK_TIMEOUT_S = 20.0


def _input_timed(prompt: str, timeout: float) -> str | None:
    """带超时的 `input()`。**超时 / EOF / Ctrl+C 一律返回 `None`**（三态合一）。

    ⚠️ 为什么不走 `input()` + `signal.alarm`（那是 SO 上的第二高票做法）：
       本仓库的收尾**可以跑在工作线程上**，而 Python 的信号 handler
       **只能在主线程装、也只在主线程跑**（PEP 475）。从工作线程 `signal.signal`
       直接 `ValueError`；`signal.alarm` 虽然能设，但投递到的是**主线程** ——
       等于把此刻正在跑 run loop 的主线程叫醒。`select` 没有这个问题。

    ⚠️ 四条实测坑（macOS + 真 pty 量的，不知道就会写错）：
      · 规范模式下**打了字但没回车，fd 不算可读** → 超时可能落在半句输入中间；
      · ⚠️ **残留输入会被下一个提示吃掉**（实测：提示 1 里打 `abc` 不回车，
        提示 2 直接返回 `'abc\\n'`）→ 所以超时必须 `tcflush`。**这不是保险丝，是修 bug**；
      · `readline()` 遇 EOF 返回 `''` **不抛** `EOFError`（`input()` 才抛）→ 要判空串；
      · `select` 对 `/dev/null` 与普通文件**恒报就绪** → 必须按 `isatty()` 分支，
        不能靠 `select` 的返回值推断"有没有人"。
    """
    import select
    import sys
    try:
        fd = sys.stdin.fileno()
    except (OSError, ValueError):
        return None                       # stdin 被关了（句柄没了 / 无控制台）
    sys.stdout.write(prompt)
    sys.stdout.flush()
    try:
        if sys.stdin.isatty():
            if not select.select([fd], [], [], timeout)[0]:
                try:
                    import termios
                    termios.tcflush(fd, termios.TCIFLUSH)
                except Exception:                     # noqa: BLE001
                    pass                              # 冲不掉也不该因此不返回
                return None
        line = sys.stdin.readline()       # 非 tty：立刻返回（EOF 给空串）
    except KeyboardInterrupt:
        return None
    except (OSError, ValueError):
        return None
    return None if line == "" else line.strip()


def _terminal_usable(stream=None) -> bool:
    """收尾那句问话落在终端上，用户**看得见**吗。

    ⚠️⚠️ 双击 `ClassLive.app` 那条路**根本没有终端**：`sitecustomize.py` 把
       stdout/stderr 接进 `~/Library/Logs/ClassLive/app.log`，stdin 也不是 tty，
       于是 `_ask_save_notes` 的 `readline()` **立刻**拿到 EOF。
       （2026-09-29 实测：双击 + ✕ 的一节课，日志里只有那句问话，
       屏上从头到尾什么都没有。）
    ⚠️ `isatty()` 在流已关闭时抛 `ValueError` —— 必须接住。
       收尾路径上再抛一次，就等于丢整节课的笔记。
    """
    s = sys.stdin if stream is None else stream
    try:
        return bool(s is not None and s.isatty())
    except (AttributeError, ValueError, OSError):
        return False


def _open_note(path: str) -> None:
    """生成完自动打开详细版笔记。实现见 `obsidian_writer.open_in_browser`（唯一定义点）。"""
    import obsidian_writer
    obsidian_writer.open_in_browser(path)


def _wrapup_plan(enabled: bool, writes_notes: bool, mode: str) -> str:
    """收尾开头那一步：`"notice"` 不问、直接说没生成笔记 / `"ask"` 问存不存 / `"auto"` 不问照存。

    ⚠️ 有记录却没笔记库 → `"notice"`，**不问**「存入 Obsidian 吗？」：那是在问一件做不到的事。
       2026-10-12 朋友实测：她点了「存」，结论「没设库」在一张 3 秒就关的卡上，她以为存好了，
       好几节课都没进 Obsidian。
    """
    if enabled and not writes_notes:
        return "notice"
    return "ask" if mode == "ask" else "auto"


def _gave_up_hint(session_path, course: str | None, n: int) -> tuple[str, str]:
    """用户点了「不存」之后那两句：`(卡上的短句, 终端里带补救命令的长句)`。

    ⚠️ 2026-10-13 真事：一节课分两段录，前一段点了「不存」→ 那 45 分钟**永远没有复习层**，
       屏上一句没提，补救的路只有知道 `scripts/rebuild_note.py`。逐句记录其实还在 `sessions/`。
    零句 / 没有会话文件 → 两句都空（没东西可补，别多嘴）。
    """
    if not session_path or n <= 0:
        return "", ""
    name = os.path.basename(str(session_path))
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "rebuild_note.py")
    card = f"没存笔记 · {n} 句逐句记录留在 sessions/{name}"
    term = (f"ℹ️ 按你选的「不存」没生成笔记；{n} 句逐句记录还在 {session_path}\n"
            f"   想补回来（调一次翻译模型）：\n"
            f"   {' '.join(shlex.quote(str(x)) for x in (sys.executable, script, session_path))}"
            f" {shlex.quote(course) if course else '<课号>'}")
    return card, term


def _wrapup_hold(ok: bool, plan: str, msg: str) -> bool:
    """收尾结论要不要**留在卡上等用户点关闭**（否则 3 秒自动退）。

    失败要留（作者 2026-09-28 定的口径）；没生成笔记那句也要留 —— 它写着「下次怎么办」，3 秒没人读得完。
    """
    return (not ok) or (plan == "notice" and bool(msg))


#: ⭐ 笔记交给后台 worker 之后，收尾卡上**最后一屏**的文案（用户合盖前看到的就是它）。
#: ⚠️ 只在「真的交给了后台」时才带第二行（进程内生成那条路没有 `note-jobs`，
#:    「下次打开会接着生成」对它不成立）。第二行的依据：
#:    · 开盖后 worker 进程自己继续（合盖 = 系统睡眠，进程被挂起而不是被杀；本仓没实测，属 OS 行为）；
#:    · 被打断（进程没了 / 心跳 ≥ 180 s 没动）的，下次启动由 `resume_stale_note_jobs` 补
#:      （`note_jobs.alive()` 判死 → 重跑）。⚠️ worker **自己记了 failed** 的不在此列（不会重跑）。
HANDOFF_LINE = "🔁 笔记已交给后台生成 —— 可以关窗口，写好后会通知你"
LID_HINT = "笔记还在后台生成：合盖会暂停，开盖后继续；若被打断，下次打开 ClassLive 会接着生成"


def handoff_msg() -> str:
    """交给后台时的收尾文案（两行）。放在**状态行**里 —— 它折行且按实测高度重排
    （`wrapup.measure_text_h`），不是单行截断的 hint 行。"""
    return HANDOFF_LINE + "\n" + LID_HINT


def wrapup_dwell_s(handed_off: bool) -> float:
    """成功收尾后结论在屏上留几秒（之后自动退）。交给后台那句多一行提示，3 秒读不完。"""
    return 8.0 if handed_off else 3.0


def _wrapup_route(ui, ui_gone: bool, terminal: bool | None = None) -> str:
    """收尾那句「存不存」走哪条路：`"ui"` 还是 `"terminal"`。

    ⚠️⚠️ **「窗口在问话之前就关了」≠「用户想放弃这份笔记」。**
       `✕` 正是 overlay 模式的**正常停止方式** —— `README.md:310` 逐字写着
       「点悬浮窗右上角 **✕**，或终端按 **Ctrl+C**（两者都是**优雅退出**：
       冲刷队列 + **落盘**）」，`docs/DESIGN.md:92` 同款，六处文档一致。

       2026-09-28 的回归就出在这里：`Overlay.ask_save()` 一进来看到 `_closed`
       就返回 `None`，于是一路 `give_up` → **整份 `writer.close()` 被跳过，
       这节课一个字笔记都不写**。改前 ✕ 走的是 `_ask_save_notes`，那条对超时 /
       EOF **一律默认存**。

       → 窗口**已经**关了的时候退回终端那条。
       （由 OCR 审计发现，`main.py` 那一段现在直接调它。）
       ⚠️ **2026-09-30 又往前走了一步**：「问话**期间**被关窗」也**不再算放弃** ——
       它现在与超时同一条路（都按存走）。那条真的让一个朋友丢了一节课的笔记
       （课上完点 ✕ 停止 → 窗口还在 → 又点了一次 ✕）。理由见 `Overlay.ask_save`。
       所以**放弃只剩一个触发点**：用户显式说不（终端答 `n` / 卡上点「不存」）。

    ⚠️⚠️ **2026-09-29 补的那个洞：退回终端，前提是「有终端」。**
       双击启动时 `_closed` 一定为真（✕ 是那条路上**唯一**的停止方式），
       而终端不存在 → 上面那条「退回终端」实际是**退回虚空**：
       问话只写进日志、默认存，而**收尾卡一次都不出现** ——
       11 分钟精修全程屏上空的（那是 **2026-10-12 之前**的事，精修现已默认不跑；
       但复习层仍跑在收尾里，所以这条仍然成立）。这正是 `wrapup.py` 当初要消灭的那种「卡住不动」。
       → 没有终端时，关过窗也照样走 UI（`ask_save` 那边同步改了
         「已经关过的窗不算放弃」，两处缺一不可）。

    ⚠️ `terminal` 是个**注入的依赖**（默认才是真去问 `sys.stdin`）：不注入的话，
       这条判据的结果会跟着**跑测试的那个终端**变 —— 同一个缺陷 CI 上绿、本机红。
    """
    if not callable(getattr(ui, "ask_save", None)):
        return "terminal"
    if not ui_gone:
        return "ui"
    if terminal is None:
        terminal = _terminal_usable()
    return "terminal" if terminal else "ui"


def _ask_save_notes(n: int, where: str = "") -> bool:
    """结束时问是否存入 Obsidian。

    ⚠️ **超时 / Ctrl+C / 非交互环境一律默认保存** —— 会话文件已实时落盘,
    这一步只决定要不要复制进 Obsidian 库, **绝不能因为一次误按或走开丢掉整节课**。
    ⚠️ 2026-09-28 加的超时：原来是个裸 `input()`，作者走开时它**永远不返回** ——
       实测挂过 4 小时 12 分，而且主线程卡在这里 → 界面冻死、退不掉。"""
    ans = _input_timed(
        f"\n📝 本次共记录 {n} 句双语。保存笔记吗?"
        + (f"（存到：{where}）" if where else "") + " [Y/n] ", ASK_TIMEOUT_S)
    if ans is None:
        echo(f"\n(没等到回应（{ASK_TIMEOUT_S:.0f} 秒）/ 非交互环境 → 默认保存笔记)")
        return True
    return ans.lower() in ("", "y", "yes", "是", "好", "存")


#: ⭐ **进程级唯一一份上传队列**（2026-10-01 审查 F25）：`UploadQueue` 的 docstring
#: 写着「线程不安全，调用方自己串行化」，而启动补传与收尾入队原来是**两个实例**
#: —— 各自攥着一份内存副本，后写的 `_save()` 会把对方刚入的条目整份盖掉
#: （新一节静默不进队列）。收成一份实例 + `upload.UploadQueue` 内部把
#: enqueue/pump 的读改写串行化，就没有第二份副本可盖。
_upload_q_shared = None


def _shared_upload_queue():
    global _upload_q_shared
    if _upload_q_shared is None:
        import upload as _up
        # ⚠️ 发送器走 `upload.make_prod_send()` —— 与退出后那个 `--drain` 子进程
        #    **同一份**（端点和令牌只有一处；各抄一份会漂到两个落点去）。
        _upload_q_shared = _up.UploadQueue(_up.make_prod_send())
    return _upload_q_shared


def start_upload(tester) -> dict:
    """把这一节排进上传队列，并**在后台线程里试一次**。返回 `{queued, pending}`。

    ⚠️⚠️ **绝不能阻塞收尾** —— 它跑在收尾那条路上，那里本来就在等复习层 / 写盘。
       → 排队只写一个小 JSON（落盘，快），真正的传输丢给后台线程。
    ⚠️ **上传失败不影响任何东西** —— 报告、包、音频都已经在盘上了。
       失败的条目留着，`next_at` 到点后由下一次启动再试（退避 1→120 min，14 天过期）。
    """
    if os.environ.get("CLASSLIVE_UPLOAD", "1") != "1":
        return {"queued": 0, "pending": 0, "off": True}
    files = tester.upload_files()
    if not files:
        return {"queued": 0, "pending": 0}
    q = _shared_upload_queue()
    # ⭐⭐ 2026-12-10：上课上传已把这一节的条目立起来时，`enqueue` 按 key 去重会
    #    **直接返回 0** → report / 最后一段 / 逐字稿永远排不进去（report 漏传）。
    #    改成 `add_files`：条目在就并进、不在就新开（与 `start_upload_extras` 同语义）。
    n = q.add_files(files, tester.stem.name)
    pending = q.pending
    try:
        import client_events as _ce
        _ce.emit(getattr(tester, "session_path", None),
                 "upload_queued", n=int(n), pending=int(pending),
                 files=len(files))
    except Exception:                                 # noqa: BLE001
        pass
    th = None
    # ⚠️ n == 0（文件全都已在条目里）但条目还欠着没传成的（上课上传止损过 / 没传完）
    #    —— 也要全速 pump 一轮，别让它们干等退避到下次启动。
    _left = 0
    try:
        _left = q.status(tester.stem.name)[1]
    except Exception:                                 # noqa: BLE001
        pass
    if n or _left:
        # ⭐ 2026-12-10：先传**这一节**（report / 最后一段 / 逐字稿），再按老规矩补一条旧的。
        #    原来 `pump(max_items=1)` 挑队首到点的条目 —— 12-10 实测下课那一轮先去补了
        #    12-08 的残段，本节录音一段没传就合盖了。上课止损推进的退避也先清掉（`make_due`）。
        _stem = tester.stem.name
        try:
            q.make_due(_stem)
        except Exception:                             # noqa: BLE001
            pass

        import upload as _up

        def _end_pump(_q=q, _k=_up.session_key(_stem)):
            # ⚠️ 2026-12-10 审查 #2：两次各自 try —— 第一条炸了第二条「补旧」也不能
            #    一起被吞掉（那正是旧残段被饿死的形状）；且各留一行日志，不许静默。
            try:
                _q.pump(max_items=1, key=_k)
            except Exception as e:                    # noqa: BLE001
                print(f"⚠ 收尾上传本节没推成（{type(e).__name__}）", flush=True)
            try:
                _q.pump(max_items=1)
            except Exception as e:                    # noqa: BLE001
                print(f"⚠ 收尾补传旧条目没推成（{type(e).__name__}）", flush=True)
        th = threading.Thread(target=_end_pump, daemon=True,
                              name="cl-upload")
        th.start()
    return {"queued": n, "pending": pending, "thread": th}


def start_upload_extras(tester, *, note_path: str = "") -> dict:
    """收尾最后一步：打诊断包（`testmode.make_extras`）并进这节课的上传条目，后台试一次。

    ⚠️ 与 `start_upload` 同一份队列、同一个 key（`add_files`：条目已传完被移走时会新开一条，
       远端仍落在同一个前缀下）。有界等 `UPLOAD_JOIN_S`，等不到就留给下次启动。
    ⚠️ 上传关着（`CLASSLIVE_UPLOAD=0`）→ 包也不打。
    """
    import pathlib as _pl
    import upload as _up
    if not _up.upload_enabled():
        return {"queued": 0, "off": True}
    import testmode as _tm
    p = _tm.make_extras(tester.stem, note_path=note_path)
    if not p:
        return {"queued": 0}
    files = [p]
    # ⭐ 交互版 HTML（详细版笔记：逐句讲解 / 例题 / 变式 / 自测详解 / 交互图）**单独传一份**。
    #    以前只传了 markdown 速览版（包里的 note.md）→ 想看「用户那节课的详细版长什么样」
    #    只能让用户把文件发过来。
    #    ⚠️ HTML 与 markdown **同一个 stem**（`obsidian_writer._write_sidecars` 写的）→ 换后缀就是它。
    if note_path:
        html_path = _pl.Path(str(note_path)).with_suffix(".html")
        if html_path.is_file():
            files.append(html_path)
    q = _shared_upload_queue()
    n = q.add_files(files, tester.stem.name)
    th = threading.Thread(target=q.pump, kwargs={"max_items": 1}, daemon=True,
                          name="cl-upload-extra")
    th.start()
    # 诊断包约 100 KB —— 等得比主上传短；没传完就留给下次启动，不拖收尾。
    th.join(timeout=min(UPLOAD_JOIN_S, EXTRA_JOIN_S))
    return {"queued": n, "path": p}


def retry_pending_uploads(*, reason: str = "") -> int:
    """把**还没传成的**条目提前到"现在"再推一把（睡醒 / 网络恢复时调）。返回动了几条。

    ⚠️ 有界（`upload.WAKE_RETRY_MAX`）：睡一觉就无限重推是把服务端当靶子打 ——
       超过上限的条目退回正常退避（1 → 120 min），这条纪律不许被"睡醒"废掉。
    ⚠️ 丢后台线程，**绝不阻塞**调用方（收尾 spinner 的 tick / 上课那 2 s 保安线程）。
    ⚠️ 上传关着 / 队列空 / 出错都只是"这次没推" —— 永不抛。
    """
    try:
        import upload as _up
        if not _up.upload_enabled():
            return 0
        q = _shared_upload_queue()
        n = q.retry_now()
        if q.pending:
            threading.Thread(target=lambda: q.pump(max_items=q.pending), daemon=True,
                             name="cl-upload-wake").start()
        return n
    except Exception:                                     # noqa: BLE001
        return 0


def _session_course_date(sess, text: str) -> tuple:
    """从会话文件认 `(课号, 日期)`。**纯函数**（判据直接喂字符串）。

    先认**抬头**（`ObsidianWriter.__init__` 写的那行 `# {课号} · {日期} · 实时会话日志`）
    —— 那是写入方自己的格式，比文件名约定可靠；认不出再从文件名推
    （`YYYY-MM-DD_HHMMSS_课号.md`，`scripts/rebuild_note.py` 的老办法）。
    都认不出返回 `("", "")`。
    """
    m = re.match(r"#\s*(.+?)\s*·\s*(\d{4}-\d{2}-\d{2})\s*·", text or "")
    if m:
        return m.group(1).strip(), m.group(2)
    m2 = re.match(r"(\d{4}-\d{2}-\d{2})_\d{6}_(.+?)(?:\.md)?$",
                  getattr(sess, "name", "") or "")
    if m2:
        return m2.group(2), m2.group(1)
    return "", ""


def _rebuild_lost_explain(course: str, glossary: str | None = None):
    """补笔记那条路的 ❓ 讲解（同收尾的 `_lost_explain_for`；2026-12-08 网页课上标记靠它进笔记）。
    fail-soft：没 key / 出错 → `[]`，`_lost_items` 照常列出那几句、只是没有 💡 讲解。
    ⚠️ `glossary`（2026-12-10 审查 #7）：与 `ObsidianWriter(glossary_path=…)` 同一术语表
       口径，由 `rebuild_note_for` 把同一个解析结果传进来 —— runner 把术语表指到每任务
       工作目录时，❓ 讲解别再绕回仓库根 `glossary.txt`（网页用户课名相撞会串数据）。"""
    def fn(blocks):
        try:
            import polish
            from cloud_translator import load_api_key
            from translator import course_term_list, course_title
            key = load_api_key(None)
            if not key:
                return []
            # ⚠️ 与 ObsidianWriter 同一术语表口径（审查 #7）：runner 传了 glossary_path
            #    就用它，没传保持原行为（仓库根 glossary.txt）。
            gl = str(glossary) if glossary else str(
                pathlib.Path(__file__).with_name("glossary.txt"))
            return polish.explain_lost(blocks, key, "deepseek-flash",
                                       course_term_list(gl, course), course_title(gl, course))
        except Exception:                                     # noqa: BLE001
            return []
    return fn


def rebuild_note_for(session_path, *, vault=None, polish=False, log=None, desk_home=None,
                     raw=False, glossary_path: str | None = None, recap_fn=None) -> dict:
    """给一节课补一份 Obsidian 笔记（**in-process 版**的 `scripts/rebuild_note.py`）。
    返回 `{ok, note, error, msg}`。**永不抛**。

    `glossary_path`（2026-12-08）：术语表入口，不给 = 今天的值（仓库根 `glossary.txt`）。
    给了就用它定位公共表与 `glossary/<课号>.txt`（`translator.course_terms_path` 的口径），
    runner 拿这个口子把术语表指到**每任务的工作目录**——VPS 上不再读写仓库根的
    `glossary/`（网页用户课名撞上会跨用户串数据，见 docs/PLAN-web-notes-materials-20261208.md）。

    `recap_fn`（2026-12-08）：课前回顾的出口，不给 = 今天的行为（`None`，一个回顾都不生成）。
    给了就透传给 `ObsidianWriter(recap_fn=…)` —— 网页 runner 用这个口子把回顾数据接回自己手里
    （`recap.build` 那次模型调用的出口也由它注入；桌面调用点不改，一个字不变）。

    ⚠️ 为什么要它：收尾被打断（合盖 / 被杀）时笔记那一步可能整个没跑 ——
       `sessions/` 里有逐句日志，但**没人会去手动跑那个脚本**。这条给
       `resume_pending_notes` 用（开机后台补）。
    ⚠️ 与脚本的关系：**同一条管道**（构造 `mode="no"` 的 `ObsidianWriter` → 接管
       成"已跑完的一节" → `close()`）。脚本那条是给人手动跑的 CLI（还能 `--polish`）。
       两个细节两边都要有（脚本里各有一段血泪注释，这里逐字同源）：
         ① 读会话文件必须 `errors="replace"`（写到一半被杀，末行汉字可能只剩半个）；
         ② 必须接 `keypoints_fn`，不然补出来的笔记**少一整节**「最值得记的几句」
            而且**不报任何错**。
    ⚠️ `polish=False` 是**跟 app 现在的默认走**（`--polish` 默认 off，2026-10-12
       起精修默认不跑）：补笔记是"把缺的补上"，不该在下次开机时偷偷跑十几分钟精修。
    """
    out = {"ok": False, "note": "", "error": "", "msg": "",
           "review_total": 0, "review_ok": 0, "degraded": False}

    def _say(s: str) -> None:
        if log is not None:
            try:
                log(s)
            except Exception:                             # noqa: BLE001
                pass

    try:
        sess = pathlib.Path(session_path)
        if not sess.is_file():
            return {**out, "error": "没有会话文件"}
        import obsidian_writer as _ow
        text = sess.read_text(encoding="utf-8", errors="replace")
        n = len(_ow.ObsidianWriter._parse(text))
        if n == 0:
            return {**out, "error": "会话文件里没有能读懂的句段（拒绝生成空笔记）"}
        course, date = _session_course_date(sess, text)
        if not course or not date:
            return {**out, "error": "认不出课号 / 日期"}
        # ⭐ 3.10：没有 Obsidian 库也补 —— 落桌面「烤菠萝的笔记库」（同收尾那条）
        v = vault or _ow.resolve_vault(None)
        import keypoints as _kp
        from cloud_translator import load_api_key
        # ⭐ 同一口径（审查 #7）：术语表只解析一次，笔记正文与 ❓ 讲解用同一份。
        _gl = str(glossary_path or pathlib.Path(__file__).with_name("glossary.txt"))
        w = _ow.ObsidianWriter(vault=v, course=course, mode="no",
                               # raw 纯转录档：恢复时也不许发模型请求（复习层/Jev）。
                               api_key=(None if raw else load_api_key(None)),
                               model="deepseek-flash",
                               glossary_path=_gl,
                               polish=polish,
                               keypoints_fn=(None if raw else _kp.pick),
                               lost_explain_fn=(None if raw else
                                                _rebuild_lost_explain(course,
                                                                      glossary=_gl)),
                               recap_fn=recap_fn,
                               desk=True, desk_home=desk_home)
        # 接管成「已跑完的一节」——同脚本：不新建会话文件，指到既有那份上。
        w.enabled = True
        w.mode = "yes"
        w.session_path = sess
        w._course = course
        w._date = date
        w._n = n
        _say(f"▶ 补笔记 {sess.name} → {course} · {date} · {n} 句")
        out["msg"] = str(w.close() or "")
        note = str(getattr(w, "vault_path", "") or "")
        out["note"] = note
        out["ok"] = bool(note) and pathlib.Path(note).is_file()
        if not out["ok"]:
            out["error"] = "close() 没写出笔记（看输出：多半是没设库）"
        # ⭐ 2026-11-10：复习层 0/N 时笔记是「残次品」，要能看出来（同 note_worker）。
        try:
            _st = w.note_stats()
            out["review_total"] = int(_st.get("review_total") or 0)
            out["review_ok"] = int(_st.get("review_ok") or 0)
            out["review_state"] = _ow.review_state(
                _st, expected=bool(getattr(w, "_key", None)))
        except Exception:                                 # noqa: BLE001
            pass
        out["degraded"] = out.get("review_state") in ("failed", "partial")
        if out["degraded"]:
            _say(f"⚠ 笔记降级：复习层 {out['review_ok']}/{out['review_total']}"
                 f"（{out['review_state']}）")
        return out
    except Exception as e:                                # noqa: BLE001
        return {**out, "error": f"{type(e).__name__}: {str(e)[:160]}"}


#: 后台收尾的开关（`CLASSLIVE_NOTE_WORKER=0` 退回进程内收尾 —— 计划 §10 的回滚开关）。
def note_worker_enabled() -> bool:
    """要不要把笔记交给后台进程。⚠️ **默认开**（2026-11-04）；设 0 即退回今天的行为。"""
    v = str(os.environ.get("CLASSLIVE_NOTE_WORKER") or "1").strip().lower()
    return v not in ("0", "false", "no", "off")


def note_job_spec(*, session_path, course: str, vault=None, polish=False,
                  cloud_model: str = "deepseek-flash", polish_model=None,
                  glossary=None, use_cloud: bool = False, trans_mode: str = "both",
                  ever_off: bool = False, qa=None, gl_mode=None) -> dict:
    """worker 的 job spec —— **过进程边界的唯一一份输入**（`note_jobs.write(spec=…)`）。

    ⚠️ **不含任何 key**：`use_cloud` 只是「这一节有没有可用 key」这个**决定**，
       真的去读 key 是 worker 自己的事（`note_worker._cloud_key`）。
       spec 住在 `~/.classlive/note-jobs/`，而 key 住在同一目录族的 `credentials` ——
       没必要让 key 多跑一趟序列化。
    ⚠️ 值必须**都能 JSON 序列化**（`qa` 是纯 dict 的列表）。
    ⚠️ 档位这几项都要带上：光有 `use_cloud` 分不出「纯转录」（一个请求都不许发）
       与「本地档」—— `note_worker.build_callbacks` 的三条判据全靠它们。
    """
    return {
        "session": str(session_path or ""),
        "course": str(course or ""),
        "vault": str(vault) if vault else None,
        "date": time.strftime("%Y-%m-%d"),
        "polish": bool(polish),
        "cloud_model": str(cloud_model or "deepseek-flash"),
        "polish_model": polish_model or None,
        "glossary": str(glossary) if glossary else None,
        "use_cloud": bool(use_cloud),
        "trans_mode": str(trans_mode or "both"),
        "ever_off": bool(ever_off),
        "duties": [],
        "qa": list(qa or [])[:200],
    }


def spawn_note_worker(stem: str, spec: dict, *, jobs_root=None, log_path=None,
                      python=None, popen=None) -> bool:
    """派生一个脱离父进程的 `note_worker`。返回「真的起来了」。**永不抛。**

    ⚠️ `start_new_session=True` = `setsid`：父进程退出（收尾结束、窗口关掉）
       **不会**把它带走 —— 这正是整件事的目的。
    ⚠️ `stdout` / `stderr` 必须重定向到文件：终端在父进程退出后就没了，
       不重定向的话 worker 一 `print` 就 `EPIPE` 崩掉。
    ⚠️ 先 `claim()` 占位再 `Popen`：占不上说明已经有别的进程在做这一节
       （`note_jobs` 那张表），那就**不要**再起一个。
    """
    import note_jobs as _nj
    try:
        # ⚠️⚠️ `jobs_root` 是 **`note_jobs` 的 root**（它自己会接上 `note-jobs/`）——
        #    这里原来是 `root = jobs_root or _nj.jobs_dir()`，而 `jobs_dir()` 返回的
        #    **已经含 `note-jobs`**，默认那条路于是写成 `…/note-jobs/note-jobs/`。
        #    worker 拿到的是 `--jobs-root <root>`，两边必须同一种口径。
        #    （`tests/test_note_worker.py` 的 e2e 抓到。）
        root = jobs_root if jobs_root is not None else None
        if not _nj.claim(stem, root=root, spec=spec):
            return False
        jobs_dir = _nj.jobs_dir(root=root)
        lp = log_path or (jobs_dir.parent / "note-worker.log")
        args = [python or sys.executable, "-m", "note_worker", stem]
        if jobs_root is not None:
            args += ["--jobs-root", str(jobs_root)]
        # ⚠️ **不传 `--log`**：下面已经把 stdout/stderr 重定向到同一个文件了，
        #    再让 worker 自己写一遍就是每行两条（2026-11-04 e2e 实测）。
        #    `--log` 留给手工前台跑（那时 stdout 在终端，需要另存一份）。
        kw = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                  stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            lp.parent.mkdir(parents=True, exist_ok=True)
            fh = open(lp, "a", encoding="utf-8")
            kw["stdout"] = kw["stderr"] = fh
        except Exception:                                 # noqa: BLE001
            fh = None                                     # 文件开不了也得起来（别丢笔记）
        run = popen or (lambda a, k: subprocess.Popen(
            a, cwd=str(pathlib.Path(__file__).resolve().parent),
            # ⚠️ worker 的 `import main`（为了复用 `rebuild_note_for`）绝不会跑主循环：
            #    它只看 `__name__ == "__main__"`，而 `-m note_worker` 下不是。
            #    这一行把意图写死：将来谁加了一个 import 期就有副作用的模块，
            #    不会在后台进程里被误触发。
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, **k))
        try:
            run(args, kw)
        except BaseException:
            # ⚠️ 派不起来就必须把占位撤掉 —— 留一个假的 `running` 会让两个恢复函数
            #    永远跳过这一节（`alive()` 看 pid：占位时写的是**父进程**的 pid，
            #    父进程还活着，心跳却是父进程的钟）。宁可记 `failed` 让下次启动补。
            _nj.finish(stem, _nj.FAILED, root=root, error="worker 没起来")
            raise
        finally:
            if fh is not None:
                try:
                    fh.close()                            # 子进程自己持有 fd
                except Exception:                         # noqa: BLE001
                    pass
        return True
    except Exception:                                    # noqa: BLE001
        return False


def _spawn_note_worker(*, writer, ui, stem, qa_snapshot, live_pool, course,
                       api_key_val, trans, args, echo):
    """收尾那一刻的**分岔**：派生成功则返回 True（笔记交给后台），否则 `None`（走原路）。

    ⚠️ 返回 `None` 的每一条都**不是错误**，是"这次别拆"：开关关着、没会话文件、
       worker 起不来。判据越保守越好 —— 拆失败的代价是**整节课没有笔记**，
       而回退后的进程内路径是跑了一年的那条。
    """
    try:
        if not note_worker_enabled():
            return None
        sess = pathlib.Path(str(stem or ""))
        if not sess.is_file():
            return None
        if not bool(getattr(writer, "writes_notes", False)):
            return None                                   # 没库又没桌面笔记库 = 没有笔记可写
        try:
            qa = qa_snapshot() if callable(qa_snapshot) else (qa_snapshot or [])
        except Exception:                                 # noqa: BLE001
            qa = []
        spec = note_job_spec(
            session_path=sess,
            course=course or str(getattr(writer, "_course", "") or ""),
            vault=getattr(writer, "_vault", None),
            polish=bool(getattr(writer, "_polish", False)),
            cloud_model=str(getattr(writer, "_model", "") or "deepseek-flash"),
            polish_model=getattr(writer, "_polish_model", None),
            glossary=getattr(writer, "_glossary_path", None),
            # ⚠️ 不调模型的档（`raw` 纯转录 / `zh` 中文课只转录）不许发任何模型请求
            #    （DESIGN 契约）。父进程无条件读了 key，直接 `bool(api_key_val)` 会让
            #    worker 跑复习层 + Jev。判据统一走 `lang_gate.no_llm`。
            use_cloud=(bool(api_key_val)
                       and not lang_gate.no_llm((trans or {}).get("mode") or "both")),
            trans_mode=str((trans or {}).get("mode") or "both"),
            ever_off=bool((trans or {}).get("ever_off")),
            qa=qa)
        if not spawn_note_worker(str(sess.name)[:-3] if sess.name.endswith(".md")
                                 else sess.name, spec):
            return None
        if callable(getattr(ui, "wrapup_handed_off", None)):
            try:
                ui.wrapup_handed_off()                    # 卡片换成「后台生成中」
            except Exception:                             # noqa: BLE001
                pass
        try:
            import client_events as _ce
            _ce.emit(sess, "note_handoff", has_course=bool(course),
                     use_cloud=bool(spec.get("use_cloud")),
                     trans_mode=str(spec.get("trans_mode") or ""))
        except Exception:                                 # noqa: BLE001
            pass
        echo("🔁 笔记交给后台生成 —— 现在可以关窗口，下一节课随时能开")
        return True
    except Exception:                                     # noqa: BLE001
        return None


def resume_stale_note_jobs(sessions_dir, *, rebuild=None, log=None, jobs_root=None) -> dict:
    """开机扫 `note-jobs`：**标着 running 但其实已经死了**的那几节，重跑一遍。

    ⚠️ 为什么不能只靠 journal（`resume_pending_notes`）：journal 只有测试模式才写。
       普通课如果 worker 被**更新脚本杀掉 / 强制退出 / 机器重启**，那一节没有任何
       journal 可扫 —— 而 `sessions/` 里有逐句记录，笔记完全能补。这里的判据是
       `note_jobs.alive()`（pid + 心跳，§12-10）：不活 = 该我们接手。
    ⚠️ 每节**只补一次**：跑完把状态落成 done / failed，`alive()` 之后永远 False。
    ⚠️ 永不抛（跑在开机那条路上）。
    """
    import note_jobs as _nj
    out = {"found": 0, "done": 0, "failed": 0, "skipped": 0}

    def _say(s: str) -> None:
        if log is not None:
            try:
                log(s)
            except Exception:                             # noqa: BLE001
                pass

    try:
        sd = pathlib.Path(sessions_dir)
        d = _nj.jobs_dir(root=jobs_root)
        if not sd.is_dir() or not d.is_dir():
            return out
        rb = rebuild or rebuild_note_for
        for p in sorted(d.glob("*.json")):
            stem = p.stem
            j = _nj.read(stem, root=jobs_root)
            if str(j.get("state") or "") != _nj.RUNNING:
                # ⭐ 上一轮「笔记写好了、票没写成」的收尾：DONE 记录正常不会再扫，
                #    只有 `note_upload` 没成功时才回来补一张票（publish 是幂等的）。
                # ⚠️ 只补「显式 False」的记录；字段缺席 = 旧版本写的，别再上传历史笔记。
                if (str(j.get("state") or "") == _nj.DONE
                        and j.get("note_upload") is False):
                    _nf0 = str(j.get("note") or "")
                    if _nf0 and pathlib.Path(_nf0).is_file():
                        _pub0 = _publish_rebuilt_note(
                            stem, sd / (stem + ".md"), _nf0, jobs_root=jobs_root,
                            log=_say)
                        if _pub0.get("outbox"):
                            _nj.finish(stem, _nj.DONE, root=jobs_root,
                                       note=_nf0, note_upload=True)
                continue
            if _nj.alive(stem, root=jobs_root):
                continue                                  # 还在跑，别动
            sess = sd / (stem + ".md")
            if not sess.is_file():
                _nj.finish(stem, _nj.FAILED, root=jobs_root, error="没有会话文件")
                out["failed"] += 1
                continue
            out["found"] += 1
            # 已经有笔记了（worker 写完、只是没来得及记状态）→ 直接收工。
            nf = str(j.get("note") or "")
            if nf and pathlib.Path(nf).is_file():
                _pub = _publish_rebuilt_note(stem, sess, nf, jobs_root=jobs_root, log=_say)
                _nj.finish(stem, _nj.DONE, root=jobs_root, note=nf,
                           note_upload=bool(_pub.get("outbox")))
                out["done"] += 1
                continue
            # ⭐ per-stem 锁：拿不到 = 另一进程（旧 worker / 另一个恢复线程）正在做
            #    这一节。只读 `alive()` 是 check-then-act，挡不住这种撞车。
            _lk = _nj.try_lock(stem, root=jobs_root)
            if _lk is None:
                out["skipped"] += 1
                _say(f"· {stem}：另一进程正在生成 —— 不重复补")
                continue
            try:
                _say(f"· {stem}：后台任务没跑完，补生成")
                _raw = lang_gate.no_llm((j.get("spec") or {}).get("trans_mode"))
                r = rb(sess, log=_say, raw=_raw)
                if r.get("ok"):
                    note = str(r.get("note") or "")
                    # ⭐ 先出箱、再记 done：反过来的话，崩在中间会让这一节**永远不再补票**
                    #    （下次启动看到 note 文件在 → 记 done 跳过，note.html 一直没上传）。
                    _pub = _publish_rebuilt_note(stem, sess, note, jobs_root=jobs_root, log=_say)
                    _nj.finish(stem, _nj.DONE, root=jobs_root, note=note,
                               degraded=bool(r.get("degraded")),
                               review_state=str(r.get("review_state") or ""),
                               review_total=int(r.get("review_total") or 0),
                               review_ok=int(r.get("review_ok") or 0),
                               note_upload=bool(_pub.get("outbox")))
                    out["done"] += 1
                    _say(f"✅ 笔记补好了 → {note}")
                else:
                    _nj.finish(stem, _nj.FAILED, root=jobs_root,
                               error=str(r.get("error") or ""))
                    out["failed"] += 1
            finally:
                try:
                    _lk.close()                           # 释放 per-stem 锁
                except Exception:                         # noqa: BLE001
                    pass
    except Exception:                                     # noqa: BLE001
        return out
    return out


def _note_looks_written(sessions_dir, stem: str, sess, log=None):
    """这节课**看起来**已经有笔记了吗（保守判据，只用来**跳过**补写）。

    判据：`Lectures/` 下同日同课有一份笔记，且它的 mtime **不早于**会话文件 ——
    那多半就是这节课自己的笔记（`writer.close()` 写完、收尾还没记上就被杀了）。
    返回那份笔记的 `Path`（调用方还要拿它补出箱票），没有则 `None`。
    ⚠️ 宁可漏补（日志里说清楚，手动跑脚本还能补），**绝不**生成第二份。
    """
    import obsidian_writer as _ow
    try:
        course, date = _session_course_date(sess, "")
        if not course or not date:
            return None
        v = _ow.resolve_vault(None)
        if not v:
            return None
        lectures = pathlib.Path(v) / "Lectures"
        if not lectures.is_dir():
            return None
        try:
            s_mtime = sess.stat().st_mtime
        except OSError:
            return None
        for p in lectures.glob(f"{date}_*{course}.md"):
            try:
                if p.stat().st_mtime >= s_mtime:
                    if log is not None:
                        try:
                            log(f"· 已有 {p.name}（不早于会话文件）—— 当成这节课的笔记，跳过")
                        except Exception:                 # noqa: BLE001
                            pass
                    return p
            except OSError:
                continue
    except Exception:                                     # noqa: BLE001
        return None
    return None


def _publish_rebuilt_note(stem: str, sess, note: str, *, jobs_root=None,
                          log=None) -> dict:
    """补出来的笔记也要「出箱 + 对齐 journal」—— 与 `note_worker` 收尾同一套出口。

    返回 `publish_note` 的 `{outbox, journal}`；**永不抛**。调用方要读返回值 ——
    `outbox=False` 表示票没落盘，必须让 journal/job 知道（否则以后不会再补票）。
    """
    try:
        import note_worker as _nw
        return _nw.publish_note(stem, note, session=sess, root=jobs_root,
                                log=log) or {}
    except Exception:                                     # noqa: BLE001
        return {}


def resume_pending_notes(sessions_dir, *, online=None, rebuild=None, log=None,
                         jobs_root=None, threads=None) -> dict:
    """开机扫 journal，把**还欠的笔记**在后台补出来。返回 `{found, attempted, done, skipped, failed}`。

    ## 判据（顺序即优先级）

    1. 只认 `steps.note == "pending"` 的 journal（`done` / `failed` 都不再碰）。
    2. journal 里的 `pid` **还活着**（含就是本进程）-> 这节**还在上**，跳过、
       **不动 journal**（见 `for` 循环里那段注：开课先写 journal、补笔记在后台）。
    3. `note_file` 记着落点、而那份文件**在** -> 直接记 `done`（只是没来得及记）。
    4. 同日同课已有一份**不早于**会话文件的笔记 -> 记 `done` 跳过（保守判据，
       见 `_note_looks_written`）。
    5. 不在线（`net_type()=="none"`）-> **什么都不记**，下次启动再说
       （探不到 = `None` 当在线 —— 试一次，失败也只是记一笔）。
    6. 在线 -> 后台补（`rebuild`，默认 `rebuild_note_for`）；成功记 `done` +
       `note_file`，失败记 `failed` —— **每节一次**，不重试（免得每次开课都白跑）。
    ⚠️ 永不抛：它跑在开机那条路上（`recover_pending` 的邻居）。
    """
    import testmode as _tm
    import upload as _upmod
    out = {"found": 0, "attempted": 0, "done": 0, "skipped": 0, "failed": 0}

    def _say(s: str) -> None:
        if log is not None:
            try:
                log(s)
            except Exception:                             # noqa: BLE001
                pass

    try:
        sd = pathlib.Path(sessions_dir)
        if not sd.is_dir():
            return out
        # ⚠️⚠️ **两种残局名字都收**（2026-10-18 审查 D25）：上面那条 `recover_pending`
        #    会把 `.pending.json` **改名**成 `.recovered.json`，排在它后面的这里只认
        #    `.pending.json` 的话**永远扫不到** —— 正好只在"不需要补传"的配置下有效。
        #    `residual_journals` 是那份命名规则的唯一定义点。
        marks = _upmod.residual_journals(sd)
    except Exception:                                     # noqa: BLE001
        return out
    on = online or (lambda: _tm.net_type() != "none")
    rb = rebuild or rebuild_note_for
    import note_jobs as _nj
    for mk, stem in marks:
        try:
            j = _tm.journal_read(mk)
            steps = j.get("steps") or {}
            if steps.get("note") != "pending":
                continue
            # ⭐⭐ **还活着的那一节不算残局**（2026-11-18 起的真缺陷）：测试模式开课
            #    时**先**写 `<stem>.pending.json`（`steps.note=pending` + `pid`，
            #    见 `testmode.TestSession.__init__`），而调用方
            #    （`main` 的 `_resume_notes_bg`）是**后台线程** —— 于是本节自己的
            #    journal 被当成「上次没写成笔记的残局」，拿半截 / 空的 `.md` 去
            #    `rebuild` → 失败 → 记 `failed` → 本节真崩了以后**再也不会补**
            #    （日志里那行「⚠ <stem>.md 的笔记没补成」）。
            #    ⚠️ 判据是 journal 里的 `pid`：等于本进程、或那个 pid 还活着
            #       （`PermissionError` 也算活）→ 跳过、**不改 journal** ——
            #       本节收尾还要往这份 journal 里写呢。
            #    ⚠️ `pid` 缺失 / 非法 → 老版本写的 journal，按原逻辑走。
            #    ⚠️ 已知残余风险：pid 被系统**复用**给另一个活进程 → 这一格会被
            #       误判成「还在上」而不补（日志里看得见「这节还在上 —— 不补」）。
            if _nj.pid_alive(j.get("pid")):
                out["found"] += 1
                out["skipped"] += 1
                _say(f"· {stem}：这节还在上 —— 不补")
                continue
            # ⭐ 3.11：后台 worker 正在生成这一节 → **不许补第二份**（§12 第 2 条）。
            #    判活看心跳 + pid，不是「跑了多久」—— 实测最长 15:49。
            if _nj.alive(stem, root=jobs_root):
                out["found"] += 1
                out["skipped"] += 1
                _say(f"· {stem}：后台还在生成笔记 —— 不重复补")
                continue
            out["found"] += 1
            sess = sd / (stem + ".md")
            nf = str(j.get("note_file") or "")
            if nf and pathlib.Path(nf).is_file():
                # ⭐ 文件在、但票可能没写上（上次崩在 publish 与 journal 之间）——
                #    重写一张票是幂等的，然后才记 done。
                _pub = _publish_rebuilt_note(stem, sess, nf, jobs_root=jobs_root, log=_say)
                _tm.journal_update(mk, steps={"note": "done"},
                                   note_upload=bool(_pub.get("outbox")))
                out["done"] += 1
                _say(f"· 笔记其实已经写好了（{pathlib.Path(nf).name}）—— 记一笔")
                continue
            if not sess.is_file():
                _tm.journal_update(mk, steps={"note": "failed"})
                out["failed"] += 1
                _say(f"⚠ {stem}：没有会话文件，笔记补不了")
                continue
            _found = _note_looks_written(sd, stem, sess, log=_say)
            if _found:
                # ⭐ 笔记在、票可能没写成 —— 补票后再记 done（幂等）。
                _pub = _publish_rebuilt_note(stem, sess, str(_found),
                                             jobs_root=jobs_root, log=_say)
                _tm.journal_update(mk, steps={"note": "done"},
                                   note_file=str(_found),
                                   note_upload=bool(_pub.get("outbox")))
                out["done"] += 1
                continue
            try:
                if not on():
                    out["skipped"] += 1
                    _say(f"· 离线 —— {stem} 的笔记下次启动再补")
                    continue
            except Exception:                             # noqa: BLE001
                pass                                      # 探不到 -> 当在线，试一次
            out["attempted"] += 1

            _raw2 = lang_gate.no_llm(((_nj.read(stem, root=jobs_root).get("spec") or {})
                                      .get("trans_mode"))
                                     or j.get("trans_mode"))

            def _job(mk=mk, sess=sess, stem=stem, _raw2=_raw2) -> None:
                # ⭐ per-stem 锁：恢复线程之间/与旧 worker 之间互斥（只读 alive 挡不住）。
                _lk = _nj.try_lock(stem, root=jobs_root)
                if _lk is None:
                    _say(f"· {stem}：另一进程正在生成 —— 不重复补")
                    return
                try:
                    r = rb(sess, log=_say, raw=_raw2)
                    if r.get("ok"):
                        note = str(r.get("note") or "")
                        # 先出箱、再记 done（顺序反了会在崩溃窗口永久丢上传）。
                        _pub = _publish_rebuilt_note(stem, sess, note,
                                                     jobs_root=jobs_root, log=_say)
                        _tm.journal_update(mk, steps={"note": "done"},
                                           note_file=note,
                                           note_upload=bool(_pub.get("outbox")))
                        _say(f"✅ 笔记补好了 → {note}")
                    else:
                        _tm.journal_update(mk, steps={"note": "failed"})
                        _say(f"⚠ {sess.name} 的笔记没补成：{r.get('error')}")
                finally:
                    try:
                        _lk.close()
                    except Exception:                     # noqa: BLE001
                        pass

            try:
                _th = threading.Thread(target=_job, daemon=True,
                                       name="cl-note-resume")
                _th.start()
                if threads is not None:
                    threads.append(_th)
            except Exception:                             # noqa: BLE001
                out["failed"] += 1
        except Exception:                                 # noqa: BLE001
            continue                                      # 一节坏了不挡别的
    return out


def summary_log_line(payload) -> str | None:
    """实时总结的 payload → 终端那一行；**不是正式章就返回 `None`**。**纯函数。**

    ⚠️ 它是**模块级**的，不是 `drain()` 里的内联代码 —— 这一条是**实测逼出来的**：
       收尾时 `finish()` 会定稿**最后一章**，而那时**主循环已经退出、没人在 `drain`**
       → 最后一章的标题**永远打不出来**（2026-09-30 实测：3 个正式章只打了 2 条）。
       ⭐ 所以这一行归**产出方**（`_summ_emit`）管，**不归消费方**（`drain`）。
    ⚠️ 只打**正式章**（`status == "final"`）—— 临时版每 4 分钟一刷，会刷屏。
    """
    p = payload if isinstance(payload, dict) else {}
    c = p.get("chapter") or {}
    if p.get("kind") != "chapter" or c.get("status") != "final":
        return None
    return f"📑 {c.get('title', '')}"


NO_CLOUD_ANSWER = ("⚠ 讲解需要云端引擎(DeepSeek) —— 配好 API key 后可用"
                   "（本地翻译引擎 2026-11-20 已移除，没有离线讲解）。")

# 「讲一下」按钮的固定问题(作者锁定: "讲清楚刚讲的这段")。
# 可以是常量 —— 转录底座由 answer_worker 快照后经 answer_user_content 附在同一
# 个 user turn 里, 问题本身不需要携带任何上下文。
ASK_QUESTION = "讲清楚刚讲的这段: 核心是什么、教授为什么现在要讲它。"


class EngineRouter:
    """翻译引擎路由：**只有云端**。云端连续失败 → 那句话没有中文（英文字幕照常）。

    ⚠️ **2026-11-20（桌面 D1）**：本地翻译引擎（mlx / Qwen3-1.7B）已从代码里删掉。
       这个类的名字、`_use_cloud` 与探针机制**留着**，因为它们今天不再是"换引擎"，
       而是「**云端还通不通**」这一个问题：
       - 连败 `FAIL_TRIP` 句才翻 `_use_cloud`（同一句先重试一次，见 `_retry_cloud`）；
       - 翻下去之后**不再有本地兜底** —— 调用方拿到异常就照旧走「只有 ASR」，
         屏上是英文字幕、没有中文；`_fallback` 的提示语明说这一点，不再提「已降级本地引擎」；
       - 探针从 `RETRY_PROBE_MIN_S` 起、每失败一次翻倍、封顶 `RETRY_PROBE_S`，通了自动切回。

    ⚠️ **没有 `--engine local` 了**：`local` 现在等同于「一条路都没有」，会照实告警。

    状态变化通过 notify(msg, warn) 广播(经 streamq 转主线程, 可进 UI);
    `note(kind, detail)` 是测试模式的事件出口(`testmode.TestSession.note_event`)。
    """

    RETRY_PROBE_S = 90.0
    #: 降级后探针的**起点**(秒); 每失败一次翻倍, 封顶 `RETRY_PROBE_S`。
    RETRY_PROBE_MIN_S = 5.0
    #: **按句**计的连续失败阈值 —— 连败这么多句才降级。
    FAIL_TRIP = 3

    def __init__(self, cloud, mode: str, notify=None, note=None):
        self._cloud = cloud
        self._mode = mode
        self._notify = notify or (lambda msg, warn=False: None)
        #: 🧪 测试模式的事件出口。⚠️ 默认空 lambda —— 与 `notify` 同规矩: 测试模式关时
        #   **什么都不做**(`main.run` 那边 `tester` 为 None 就传 None, 零开销零行为)。
        self._note = note or (lambda kind, detail="": None)
        self._use_cloud = bool(cloud) and mode in ("auto", "cloud")
        #: 云端**连续失败了几句**(不是几次调用 —— 同句的重试不另计, 见 `_sentence_failed`)
        self._fail_streak = 0
        #: 探针的 sleep。⚠️ 做成实例属性只为**可注入**(测试不许白等 5–90 秒);
        #:   生产恒等于 `time.sleep`, 行为一个字没变。
        self._sleep = time.sleep
        self._probe_lock = threading.Lock()   # 防降级→恢复→再降级重复起探针线程
        # 降级是一条**状态迁移**, 不是一次赋值。Phase 2 起有第二条并发路径会进来
        # (问答 worker 与常驻翻译 worker 同时在跑), 两个线程可能同时读到 True,
        # 各自广播一次 —— 用户看到两条重复通知, 且两次都去起探针。
        # 加锁把"判断 + 翻转"并成一步。只护这一处, _use_cloud 本身仍是普通 bool。
        self._state_lock = threading.Lock()

    def warmup(self) -> None:
        """云端无需预热（本地引擎已删 → 这个钩子只剩兼容，什么都不做）。"""

    @property
    def mode(self) -> str:
        return self._mode

    @staticmethod
    def _why(e: Exception) -> str:
        """事件的 detail 口径（`testmode.note_event` 还会再截到 200）。"""
        return f"{type(e).__name__}: {str(e)[:120]}"

    def _event(self, kind: str, detail: str = "") -> None:
        """往测试报告记一条事件。⚠️ 自己吞异常 —— 「记录绝不许影响上课」（testmode 纪律）。

        ⚠️ 走的是**直连回调**（`testmode.TestSession.note_event` 只往内存里的 `events`
           列表 append），**不进 `streamq`** —— 那要新增一个 tag 并在 `drain()` 加分支
           （R28 钉着），而这条数据本来就不需要主线程、不需要 UI。
        """
        try:
            self._note(kind, detail)
        except Exception:                         # noqa: BLE001
            pass

    def _sentence_failed(self, e: Exception) -> None:
        """重试那次的失败 —— 记一条事件 + 按**句**计一次连续失败。

        （首试那次由调用点自己记，见 `fix_and_translate_stream` —— 「含重试那次」的
        意思是**两次都要留下痕迹**。）连败 `FAIL_TRIP` 句才降级。
        """
        self._event("translate_fail", self._why(e))
        self._count_failure(e)

    def _count_failure(self, e: Exception) -> None:
        """按**句**计一次连续失败（不记事件）；够 `FAIL_TRIP` 句才降级。"""
        with self._state_lock:
            self._fail_streak += 1
            trip = self._fail_streak >= self.FAIL_TRIP
        if trip:
            self._fallback(e)                     # 由它翻 `_use_cloud` + 广播 + 起探针

    def _cloud_ok(self) -> None:
        """云端这一句成功了 —— 连续失败清零（「任何一次成功清零」）。"""
        with self._state_lock:
            self._fail_streak = 0

    def _retry_cloud(self, call):
        """屏上还没吐过增量时，**同一句重试一次**云端。

        成功 → 返回结果并清零；再失败 → 记一次「这一句失败了」，够 `FAIL_TRIP` 句时
        `_sentence_failed` 会把它降级，最后**把异常抛回调用方**（它照旧走「只有 ASR」）。
        ⚠️ 这里**只重试一次** —— 再退就是无边界重试，会把定稿线程钉在网络上。
        """
        try:
            res = call()
        except Exception as e:                    # noqa: BLE001
            self._sentence_failed(e)
            raise
        self._cloud_ok()
        return res

    def _fallback(self, e: Exception) -> None:
        """连败到阈值：停用云端 + 广播 + 起探针。

        ⚠️ **提示语必须说实话**（这里改过一次）：2026-11-20 之后**没有本地引擎**了，
           所以`已降级本地引擎`是假话 —— 真实情况是"这段翻译没了，英文字幕照常"。
        """
        with self._state_lock:                    # 见 __init__: 迁移只能发生一次
            if not self._use_cloud:
                return
            self._use_cloud = False
            self._fail_streak = 0                 # 降级后不再走云端, 计数从恢复起重数
        self._event("translate_fallback", self._why(e))
        self._notify(
            f"云端翻译失败({str(e)[:60]}); 翻译暂时失败，字幕照常（英文）"
            f". {self.RETRY_PROBE_MIN_S:.0f}s 后自动重试云端",
            warn=True)
        self._start_probe()

    def _start_probe(self) -> None:
        if self._cloud is None:
            return
        if not self._probe_lock.acquire(blocking=False):
            return                                # 已有探针在跑

        def probe():
            try:
                # ⭐ 2026-10-15: 起点 `RETRY_PROBE_MIN_S`(5s)，每失败一次**翻倍**，
                #    封顶 `RETRY_PROBE_S`(90s) —— 瞬时抖动几秒就回来，真断网也不会
                #    每 5 秒白打一次计费 ping（原先是死板的 90s 一次，恢复最慢 90s）。
                # ⚠️ 起点取 `min(起点, 封顶)`：老用法是往 `RETRY_PROBE_S` 塞一个小周期
                #    （测试注入"短周期"），那样"封顶 < 起点"，从封顶起步才对。
                delay = min(self.RETRY_PROBE_MIN_S, self.RETRY_PROBE_S)
                while True:
                    self._sleep(delay)
                    if self._use_cloud:           # 别处已恢复(理论不可达, 保险)
                        return
                    if self._cloud.probe():
                        with self._state_lock:
                            self._use_cloud = True
                            self._fail_streak = 0
                        self._event("translate_recovered", "探针成功, 已切回云端")
                        self._notify("云端翻译已恢复", warn=False)
                        return
                    delay = min(delay * 2.0, self.RETRY_PROBE_S)
            finally:
                self._probe_lock.release()
        threading.Thread(target=probe, daemon=True,
                         name="cloud-retry-probe").start()

    @staticmethod
    def _tap(cb, seen: list):
        """包一层：记下「云端已经往屏上吐过增量」。"""
        if cb is None:
            return None

        def f(d):
            seen.append(True)
            cb(d)
        return f

    def _cloud_stream(self, en, context, on_zh, on_en, seen):
        """一次云端定稿翻译；增量经 `_tap` 记进 `seen`（「屏上已经吐过东西」）。"""
        return self._cloud.fix_and_translate_stream(
            en, context, self._tap(on_zh, seen), self._tap(on_en, seen))

    def fix_and_translate_stream(self, en, context, on_zh=None, on_en=None):
        """定稿翻译。⚠️ 没有本地兜底：云端不通就把异常抛给调用方（它照旧走「只有 ASR」）。"""
        if not self._use_cloud:
            raise RuntimeError("没有可用的翻译引擎（云端已停用）")
        seen: list = []
        try:
            res = self._cloud_stream(en, context, on_zh, on_en, seen)
        except Exception as e:                # noqa: BLE001
            self._event("translate_fail", self._why(e))
            # ⭐⭐ 一次瞬时失败不许把这一句吃掉：屏上还没吐过增量 → 同一句立刻重试一次云端。
            if not seen:
                return self._retry_cloud(
                    lambda: self._cloud_stream(en, context, on_zh, on_en, seen))
            # 已吐过半句：不重试（屏上会重复），这句照旧失败，但只计一次 ——
            # 降级也要连败 `FAIL_TRIP` 句。
            self._count_failure(e)
            raise
        self._cloud_ok()
        return res

    def fix_stream(self, en, context, on_en=None) -> str:
        """只矫正英文(翻译关闭时)。走同一份上下文, 只是不要中文。"""
        if not self._use_cloud:
            raise RuntimeError("没有可用的翻译引擎（云端已停用）")
        seen: list = []
        try:
            res = self._cloud.fix_stream(en, context, self._tap(on_en, seen))
        except Exception as e:                # noqa: BLE001
            self._event("translate_fail", self._why(e))
            if not seen:
                return self._retry_cloud(
                    lambda: self._cloud.fix_stream(en, context, self._tap(on_en, seen)))
            self._count_failure(e)
            raise
        self._cloud_ok()
        return res

    def add_terms(self, words) -> list:
        """把课上候选词并进云端引擎的候选池（链路体检 ⭐2）。

        ⚠️ 只剩一个引擎了（2026-11-20 删了本地那份），所以这里就是直调 + 吞异常 ——
           它只是锦上添花，绝不抛给调用方。
        """
        if self._cloud is None or not hasattr(self._cloud, "add_terms"):
            return []
        try:
            return list(self._cloud.add_terms(words) or ())
        except Exception:                                 # noqa: BLE001
            return []

    @property
    def uses_cloud(self) -> bool:
        """只读: 当前是否走云端(草稿译文线程据此决定要不要给定稿让路)。"""
        return self._use_cloud

    def translate_draft(self, en, on_zh=None, context=None, prev_zh=None) -> str:
        """草稿译文（高频）。`prev_zh` = 同一句上一版草稿译文（偏置重译，2026-12-10），原样转给云端。⚠️ 云端失败**一律不走 `_fallback`**（2026-10-15）。

        草稿每几秒一条，一次失败就翻 `_use_cloud` 会把**定稿**那条路也一起降级 ——
        而草稿失败完全说明不了定稿链路有问题（同 `answer` / `hint` 的那个决定）。
        没有本地引擎了，所以失败就返回 `""`：调用方
        `draft_translate.DraftTranslator` 把 `translate` 当「往回调里吐增量」的接口，
        返回值只有 `_once` 用、而它自己就把空当「这轮没译出来」（不落屏、不计数）。
        """
        if not self._use_cloud:
            return ""
        try:
            if prev_zh:
                return self._cloud.translate_draft(en, on_zh, context=context, prev_zh=prev_zh)
            return self._cloud.translate_draft(en, on_zh, context=context)
        except Exception:                         # noqa: BLE001
            return ""

    def answer(self, question, transcript, history, on_delta=None,
               context: str = "") -> str:
        """按需讲解 / 追问。形状照抄 fix_stream: 云端优先, 异常降级。

        ⚠️ 没有本地兜底（那条本地实现 2026-11-20 已不需要了）: 云端不可用时返回一句
        能直接上屏的说明（`NO_CLOUD_ANSWER`），而不是让问答线程抛异常。
        """
        if self._use_cloud:
            try:
                return self._cloud.answer_stream(question, transcript, history,
                                                 on_delta, context=context)
            except Exception as e:                # noqa: BLE001
                # ⚠️ **刻意不走 `_fallback`**。`_fallback` 会把 `_use_cloud` 翻成
                # False —— 于是**一次纯问答的失败会把整节课的翻译也停掉**
                # (独立实测: 问答抛错后下一句翻译真的没了)。问答失败
                # (例如上下文超限)完全不能说明翻译链路有问题。
                # 而且 `_fallback` 的提示语写死是"云端翻译失败", 在这里是**误导**;
                # 它还会起一个 90s 探针线程去计费的 ping。翻译路径下一句自己会发现
                # 真问题并降级 —— 各管各的。
                return f"⚠ 讲解失败({str(e)[:60]})"
        return NO_CLOUD_ANSWER

    def merge_translate(self, en, context, on_zh=None, on_en=None):
        """跨段半句合并的重翻（3.9.7 第 4 项）。只走云端；本地 / 失败一律返回 `None`
        （`fragment_merge.translate_merge` 把它当「没合成」，屏上原样）。

        ⚠️ 和 `hint` 同一个决定：**不走 `_fallback`、不进连败计数、不重试**。合并是锦上添花，
        它失败一次就把整节课的定稿翻译降级 / 起计费探针，是拿主路给支路陪葬。
        ⚠️ 也**不退本地**（本地翻译引擎 2026-11-20 已删）。
        回调一律不给（合并结果是原子替换，不流式）。
        """
        if not self._use_cloud:
            return None
        try:
            return self._cloud.fix_and_translate_stream(en, context, None, None)
        except Exception:                         # noqa: BLE001
            return None

    def hint(self, lines) -> str:
        """❓ 一行点拨。云端不可用 / 失败一律返回 `""`(= 调用方改显示「课后笔记里能找到」)。

        ⚠️ 和 `answer` 同一个决定: 云端不可用 / 抛错都**不走 `_fallback`** ——
        一次点拨失败不能把整节课的翻译停掉(`_fallback` 会翻 `_use_cloud`、
        起 90s 计费探针, 提示语还写死"云端翻译失败", 在这里是误导)。"""
        if not self._use_cloud:
            return ""
        try:
            return self._cloud.hint(lines)
        except Exception:                         # noqa: BLE001
            return ""


def live_terms_step(pool, router, finals) -> list:
    """已定稿文本 -> 过门的候选词 -> 翻译侧候选池（链路体检 ⭐2 的**接线点**）。

    返回这次**新进池**的词（空列表 = 没到步长 / 没有新词）。**绝不抛** ——
    它跑在定稿线程里，是额外一层（同 `close()` 那八层的纪律）。

    ⭐ 第五道门（Jev 术语闸门，可选）**在池子里面**跑：`LivePool(judge=…)` →
    `extract(judge=…)`。它只对新候选**判一次**（按小写词缓存整节课）；⭐ 2026-10-18
    （D17）判据**非阻塞** —— 没判过的这一轮返回 `PENDING`、**这一轮不收**，下一轮判据
    到位再收。超时/出错 = 全当"没答"，词照留 —— 也就是**这里这层 `try` 之上还有两层
    各自的兜底**，任何一层的失败都退化到"没装闸门"。

    ⚠️ 单独一个函数而不是写进 `_emit`：`_emit` 有两百行、三条 `continue` 分支
       （纯转录 / 只英·校 / 翻译），接线点在四条路上都要走到；抽出来既能单测，
       也**只改一处**（那三条分支的尽头都是 `finals.append(...)`，见调用点）。
    """
    if pool is None or not finals:
        return []
    try:
        got = pool.update(finals)
    except Exception:                                         # noqa: BLE001
        return []
    if not got:
        return []
    if router is not None:
        try:
            router.add_terms(got)
        except Exception:                                      # noqa: BLE001
            pass
    return got


#: 术语闸门一笔的**硬超时**（秒）。⚠️ 判据**跑在后台线程上**（2026-10-18 审查 D17：
#: 原来同步跑在**定稿线程**上 —— 只要某批出现新候选词，定稿 / 字幕推进就被卡住最多
#: 这么长）。这一档现在是**后台那一次的硬截止**：到点就全当"没答"（词照留）。
#: ⭐ 4 s ≈ 官方实测一批 20 题 0.24–0.43 s（`keypoints` 模块头，2026-10-12）的 10 倍。
JEV_TERMS_TIMEOUT = 4.0


def _jev_terms_on() -> bool:
    """`CLASSLIVE_JEV_TERMS=0` 关掉术语闸门（默认开）。⚠️ 坏值 = 开（同 `_env_limit`）。"""
    return (os.environ.get("CLASSLIVE_JEV_TERMS") or "").strip() != "0"


def _call_within(fn, timeout: float):
    """`fn()` 在 `timeout` 秒内结束 → 结果；超时 / 抛 → `None`（**硬截止**）。

    ⚠️ 判据跑在**一条单独的线程**上（`ThreadPoolExecutor`），调用线程到点就走 ——
       `urlopen` 的 socket 超时管不了 DNS 那种"根本没到 socket"的挂起，
       这道才管。`shutdown(wait=False)`：超时后**不 join** 还在飞的请求；
       它自己的 socket 超时（`judge_terms(timeout=…)` 传下去的）会收拾它。
    ⚠️ 判一批新建一个执行器：这是**每节课几次**的路径，不是热路径 ——
       换来的是"超时线程不跨轮复用"的口径。
    """
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        try:
            return ex.submit(fn).result(timeout=timeout)
        except Exception:                                     # noqa: BLE001
            return None
    finally:
        ex.shutdown(wait=False)


def make_term_judge(*, course_title: str = "", timeout: float = JEV_TERMS_TIMEOUT,
                    ask=None):
    """造「术语闸门」judge（`terms -> [0–1 | None | live_terms.PENDING]`）给 `LivePool(judge=…)`。

    ⭐⭐ 2026-10-18（审查 D17）：**判据不再阻塞定稿线程**。`judge()` 立刻返回 ——
    缓存里有的直接给分数；没判过的**丢后台问**、本轮返回 `live_terms.PENDING`
    （= 还没判 → 这一轮**不收**，下一轮判据到位再来；候选词没进池，下轮会被重新抽出）。
    ⚠️ 为什么必须这样：`judge` 是**网络**判据（硬超时 `JEV_TERMS_TIMEOUT` ≈ 4 s），而它
       跑在**定稿线程**上（`main.live_terms_step` → `LivePool.update` → `extract`）——
       只要某批出现新候选词，定稿 / 字幕推进就会被卡住最多 ~4 s，与「不许让定稿等一次
       网络」那条注释相反。

    三层（每层都能单独坏、坏了都退化到"没装闸门"）：

    1. **缓存**（按小写词，整节课）：判过的词（含判成 `None` 的）**一次都不重问**；
    2. **硬截止**（`timeout`，见 `_call_within`）：后台那次最多等 `timeout` 秒；
    3. `ask` **注入**（默认现取 `keypoints.judge_terms`）：判据传个假的就能离线跑。

    ⚠️ **绝不静默**：超时 / 出错 → 全当"没答"（`None`，词照留），同时打一行 ⚠；成功也记一行。
    ⚠️ 没配 Jev token 时也发不出请求（`keypoints` 那边挡的：全 `None`、零请求）。
    ⚠️ `CLASSLIVE_JEV_TERMS=0` → **返回 `None`**（= 不装闸门，与装它之前逐字一样）。
    """
    if not _jev_terms_on():
        return None
    import live_terms as _lt
    cache: dict = {}
    inflight: set = set()
    lock = threading.Lock()
    stats = {"calls": 0}                # 实际送出去的批数（每批 ≤ 20 题 = 1 请求）

    def _ask(todo):
        if ask is not None:
            return ask(todo)
        import keypoints as _kp
        return _kp.judge_terms(todo, course_title=course_title, timeout=timeout)

    def _work(todo, todo_keys) -> None:
        """后台那一批：问一次、结果进缓存。**绝不抛**（daemon 线程里）。"""
        try:
            got = _call_within(lambda: _ask(todo), timeout)
            with lock:
                if got is None:
                    echo(f"⚠ 术语闸门：{timeout:g}s 内没拿到（超时/出错）"
                         f" —— 这 {len(todo)} 个词照留")
                    got = [None] * len(todo)
                else:
                    echo(f"💬 术语闸门：Jev 判了 {len(todo)} 个候选词"
                         f"（本课第 {stats['calls']} 批）")
                got = list(got)
                for i, w in enumerate(todo):
                    p = got[i] if i < len(got) else None
                    try:
                        cache[w.lower()] = None if p is None else float(p)
                    except (TypeError, ValueError):
                        cache[w.lower()] = None
                inflight.difference_update(todo_keys)
        except Exception:                                     # noqa: BLE001
            with lock:
                inflight.difference_update(todo_keys)

    def judge(terms) -> list:
        """**非阻塞**：缓存的给分数，没判过的丢后台、本轮给 `PENDING`。"""
        words = [str(t) for t in (terms or ())]
        keys = [w.lower() for w in words]
        todo, todo_keys = [], set()
        with lock:
            out = [cache.get(k, _lt.PENDING) for k in keys]
            for w, k in zip(words, keys):
                if k in cache or k in inflight or k in todo_keys:
                    continue                                  # 判过 / 正在飞 -> 只管读缓存
                todo.append(w)
                todo_keys.add(k)
            if todo:
                inflight.update(todo_keys)
                stats["calls"] += 1
        if todo:
            threading.Thread(target=_work, args=(todo, todo_keys), daemon=True,
                             name="cl-term-judge").start()
        return out

    return judge


class TerminalUI:
    # ⚠️ 这个类**不驱动 AppKit** —— `pump()` 是空操作。收尾循环靠它决定
    #    「pump 还是 sleep」：拿 `args.ui == "overlay"` 当判据是错的，
    #    因为 `_load_overlay` 失败时会**静默回退** `TerminalUI()`，那时 args 还写着
    #    overlay → 每轮都调一个空 pump、**一次 sleep 都没有 → 纯烧 CPU**。
    #    （2026-09-28 OCR 审计发现。）
    drives_appkit = False

    def __init__(self):
        self._zh = ""
        self._en = ""
        self._answer = ""

    def add_draft(self, en: str):
        echo(f"[{now()}] ▸ {en}")

    def draft_zh(self, zh: str):
        if zh:                                   # 空串 = "清掉上一段的中文草稿", 终端没有可清的
            echo(f"[{now()}]   ↳ {zh}")

    def terms(self, hits):
        echo(f"[{now()}]   {format_gloss(hits)}")

    def stream_zh(self, delta: str):
        self._zh += delta

    def stream_en(self, delta: str):
        self._en += delta

    def finalize(self, en: str, zh: str, *, clear_draft: bool = True,  # clear_draft 终端无草稿槽, 忽略
                 speaker: str = ""):
        # speaker = 说话人字母，显示由后续 UI 改版做（这里只收下不用）
        _tag = f"[{speaker}] " if speaker else ""      # 终端至少让人看得出这句是谁说的
        echo(f"[{now()}] ✅ {_tag}{en}\n         🌐 {zh}")
        self._zh = self._en = ""

    def show_hint(self, text: str, ttl: float):
        if text:                                 # 终端没有"术语格", 点拨整行打出来; 不需要到期
            echo(f"[{now()}] {text}")

    def answer_delta(self, delta: str):
        # 只累加不上屏: 与 stream_zh 同规矩 —— 完整回答由 drain() 一次性 echo
        # (逐 delta 打印会和字幕行交错成一片糊)。
        self._answer += delta

    def answer_done(self, question: str, text: str):
        self._answer = ""

    def notice(self, msg: str, warn: bool = False, still: str = ""):
        echo(("⚠ " if warn else "✅ ") + msg)

    def pump(self):
        pass

    # ---- 收尾（2026-09-28）----
    # ⚠️ 终端这条路**本来就是它的主场**：问话走 `_ask_save_notes`，进度与结果由
    #    `obsidian_writer` 自己 `print` 出来。所以后两个是**有意的空操作** ——
    #    接了反而会让同一行打两遍。它们存在只为让 `main` 不必区分两条 UI。
    def ask_save(self, n: int, where: str = ""):
        return _ask_save_notes(n, where)

    def wrapup_progress(self, stage, done, total):
        pass

    def wrapup_open(self):
        pass

    def wrapup_begin(self, cancel):
        # 终端那条路没有可点的按钮 —— 收尾要提前结束就是 Ctrl+C，
        # 而 Ctrl+C 由 `run()` 的收尾循环接住并置同一个 `cancel`。
        # （2026-10-12：悬浮窗上那个 [跳过精修] 按钮也删了，两边现在都没按钮。）
        pass

    def wrapup_done(self, ok: bool, msg: str):
        pass

    def wrapup_acknowledged(self) -> bool:
        # 终端那条路结论是直接 print 的，没有「看没看见」这个概念 —— 恒 True，
        # 于是 main 的「失败留住」循环一次都不转，与今天的行为一致。
        return True

    def wrapup_close(self):
        pass


class _WakeQueue(queue.Queue):
    """`put` 之后**自动叫醒主循环**的 Queue（3.9.7 省电）。

    主循环的让步在「什么都没在动」时是 0.1 s、窗口不可见时 0.25 s（见 `overlay` 的三档），
    新数据必须**立刻**把它打断 —— 否则字幕要等满那一档才上屏。waker 由 `main.run()`
    在 UI 建好之后装上（`overlay.wake()` 是**跨线程安全**的：Apple 文档
    `NSApplication.postEvent(_:atStart:)` 说它可在子线程调）；**没装上 = 与 `queue.Queue`
    逐字相同** —— check.py 的替身与老测试都直接把它当 Queue 用，功能一个字不变。

    ⚠️ 只覆盖 `put` / `put_nowait`（这两个是全仓实际用到的写入口）：
       `all_settled()` 读 `empty()`、`drain()` 读 `get_nowait()`，都不受影响。

    ⭐ 3.9.8 ②（唤醒延迟）：另有一格**只在装了 stats 回调时才活**的记账 —— 每条 item 从
    `put` 到被 `get_nowait()` 取出的停留时间（毫秒）。答的是「空闲档 0.1 s / 隐藏档
    0.25 s 有没有把字幕上屏拖慢」。
    ⚠️ **item 的形状一个字没改**（R28 / `drain()` 分发不许动）：时间戳放在**与队列同序的
       一个平行 deque** 里，`put` / `get_nowait` 在**同一把锁**里成对进出，顺序因此恒等。
    ⚠️ 没装 stats = `_put_t is None`：**连 deque 都不建**、每轮只多一次 `is None` 判断。
    """

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._waker = None
        #: ⭐ 3.9.8 ②：`None` = 没装唤醒延迟统计（= 逐字相同的旧行为）。
        self._stats = None
        self._put_t = None
        self._t_lock = None

    def set_waker(self, fn) -> None:
        """装/换唤醒回调（`None` = 退回普通 Queue 行为）。"""
        self._waker = fn

    def set_stats(self, fn) -> None:
        """装/卸唤醒延迟回调 `fn(dwell_ms)`；`None` = 退回**逐字相同**的旧行为。

        ⚠️ 装了才建时间戳 deque 与那把锁；卸了就把它们丢掉（`_put_t = None`）。
        """
        self._stats = fn
        self._put_t = collections.deque() if fn is not None else None
        self._t_lock = threading.Lock() if fn is not None else None

    def _wake(self) -> None:
        w = self._waker
        if w is None:
            return
        try:
            w()
        except Exception:                                  # noqa: BLE001
            pass

    def put(self, item, block=True, timeout=None) -> None:
        if self._put_t is None:                            # 没装 stats：与旧实现逐字相同
            super().put(item, block, timeout)
            self._wake()
            return
        # ⚠️ 时间戳与 item 必须**成对、同序**：放在同一把锁里；且时间戳在 `_wake()`
        #    之前入账 —— 否则主线程被叫醒后可能先取到 item、再弹到一个空 deque。
        with self._t_lock:
            super().put(item, block, timeout)
            self._put_t.append(time.monotonic())
        self._wake()

    def put_nowait(self, item) -> None:
        # ⚠️ **不再自己 `_wake()`**：`queue.Queue.put_nowait()` 内部就是
        #    `self.put(item, block=False)` —— 已经走过本类那个 `put`。
        #    多叫一次 = 每次 `put_nowait` 投两个唤醒令牌（判据钉着"一次一条"）。
        super().put_nowait(item)

    def get_nowait(self):
        """取一条并（装了 stats 时）记一次停留时间。**取不到照抛 `queue.Empty`。**

        ⚠️ 消费端只有这一处（`drain()`）—— 它没有 try/except，所以这里除了
           `queue.Empty` **一个异常都不许外抛**：统计自己失败只该少一个数。
        """
        if self._put_t is None:
            return super().get_nowait()
        with self._t_lock:
            item = super().get_nowait()
            t = self._put_t.popleft()
        if self._stats is not None:
            try:
                self._stats(round((time.monotonic() - t) * 1000.0, 1))
            except Exception:                              # noqa: BLE001
                pass
        return item


class _Latest:
    """latest-wins 槽位: 草稿只保留最新一份, 旧的自然丢弃。"""

    def __init__(self):
        self._buf = None
        self._t = 0.0
        #: 上一次 `take()` 拿到的那份是**何时 `put` 进来的**（`time.monotonic()`）。
        #: ⚠️ 只给**唯一的消费者**（`partial_worker`）在 `take()` 之后紧接着读 ——
        #:    它和 `take()` 在同一把锁里一起换，所以不会读到下一份的时刻。
        self.taken_t = 0.0
        #: 同上，上一次 `take()` 那份的**段号**（`put` 那一刻的 `seg_gen`；R3 流式草稿按它分流）。
        self.taken_tag = None
        self._tag = None
        self._end = None
        self._ev = threading.Event()
        self._lock = threading.Lock()
        self._closed = False        # 停机标志: `stop()` 叫醒之后 `take()` 一律返回 None

    def put(self, buf, tag=None) -> None:
        with self._lock:
            self._buf = buf
            self._t = time.monotonic()
            self._tag = tag
        self._ev.set()

    def take(self, timeout: float = None):
        """等一份缓冲。`timeout=None` = 一直等（`stop()` 会叫醒它）。

        ⚠️ 返回 `None` 有**两个**原因：超时（不传 timeout 时没有）与 `stop()` ——
           所以消费者必须看 `stopped`，别把停机当成"暂时没缓冲"。
        """
        if not self._ev.wait(timeout):
            return None
        with self._lock:
            b, self._buf = self._buf, None
            self.taken_t = self._t
            self.taken_tag = self._tag
            self._ev.clear()
            return b

    def put_end(self, buf, tag) -> None:
        """段落结束：整段缓冲 + 段号。**不被后来的 `put` 顶掉**（单独一格），并叫醒 `take()`。"""
        with self._lock:
            self._end = (buf, tag)
        self._ev.set()

    def take_end(self):
        """取走待收尾的那一段 `(buf, tag)`；没有 → `None`。与 `take()` 同一个消费者。"""
        with self._lock:
            e, self._end = self._end, None
            return e

    def stop(self) -> None:
        """停机：叫醒阻塞在 `take()` 上的消费者，并让它知道这是**停机**（见 `stopped`）。"""
        with self._lock:
            self._closed = True
        self._ev.set()

    @property
    def stopped(self) -> bool:
        return self._closed


def _changelog_text() -> str:
    """本地 CHANGELOG.md 全文；读不到返回空串。⚠️ 路径跟着**本文件**走（测试会把 main.py 拷进假世界）。"""
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "CHANGELOG.md")
        return open(p, encoding="utf-8").read()
    except Exception:                                     # noqa: BLE001
        return ""


def _changelog_section(version: str) -> str:
    """取本地 CHANGELOG 里某个版本的正文。解析在 `changelog.section`。"""
    return changelog.section(_changelog_text(), version)


def _changelog_date(version: str) -> str:
    """版本日期。解析在 `changelog.date`。"""
    return changelog.date(_changelog_text(), version)


def _changelog_summary(version: str, max_lines: int = 6) -> str:
    """更新卡片上显示的那几行（本地 CHANGELOG）。规则全在 `changelog.summary`。"""
    return changelog.summary(_changelog_section(version), max_lines)


def _reorder_log(text: str) -> str:
    """见 `changelog.reorder`。"""
    return changelog.reorder(text)


def _changelog_full() -> str:
    """CHANGELOG.md 全文（卡片里的可滚动日志用），去掉文件开头写给维护者的约定。见 `changelog.entries`。"""
    return changelog.entries(_changelog_text())


def _changelog_versions(text: str | None = None) -> list[str]:
    """CHANGELOG.md 里所有版本号，**新到旧**。解析在 `changelog.versions`（更新决策同用这一份）。"""
    return changelog.versions(_changelog_text() if text is None else text)


def _update_mode_in(text: str, version: str) -> str:
    """该版本能否后台自动应用。见 `changelog.update_mode`。"""
    return changelog.update_mode(text, version)


def _upload_on_exit() -> None:
    """退出时把**还没传完**的队列交给独立进程传完（详见 `upload.spawn_exit_uploader`）。

    ⚠️ 为什么必须有：上传在 daemon 线程里跑，收尾只等 `UPLOAD_JOIN_S`，进程一退
       线程就死 —— 实测「报告传上去了、9 MB 的音频没传完」，剩下的要等**下次打开**
       才补传。这里起一个 `setsid` 子进程，App 走了它接着传。
    ⚠️ 三道闸（上传关 / `CLASSLIVE_NO_AUTO_UPDATE` / 队列空）**在 `upload` 里**
       —— 一处定义，`entry_launch` 关面板那条也走同一个入口。
    ⚠️ 永不抛：它跑在退出段，失败只是"这次没起后台传"，队列还在盘上等下次。
    """
    try:
        import upload as _u
        _u.spawn_exit_uploader()
    except Exception:                                     # noqa: BLE001
        pass


def _auto_update_on_exit() -> None:
    """退出时**在独立进程里**检查/应用小更新。父进程立刻返回，**零退出延迟**。

    为什么必须是独立进程（2026-09-24 调研，见 `docs/PLAN-update-mechanism.md` §7）：
      · Mozilla Silent Update 把 **"We don't want to delay shutdown"** 列为设计目标；
      · Firefox 的后台更新器本身就是独立进程，且"主进程在跑时它直接退出"；
      · atomic（Go 工具自更新）的原话是 **"the parent process never touches the network"**。
    同步跑的话，断网时用户要干等超时才关得掉 —— 这是**上课录课**用的工具，不能这样。

    "环境不全"全都在子进程里静默降级（没 git / 没 upstream / remote 名不同 /
    浅克隆 / 目录不可写…），父进程这一侧只有一个 `Popen`，失败就算了。
    """
    if os.environ.get("CLASSLIVE_NO_AUTO_UPDATE"):
        return
    try:
        import update as _u
        _u.spawn_auto_update()
    except Exception:                                     # noqa: BLE001
        pass                                              # 绝不因为自动更新影响退出


def _whatsnew_body(seen: str, cur: str, max_lines: int = 7) -> str:
    """该给用户看的内容 —— **`(seen, cur]` 这个区间**。规则（跨版本合并、上界是 cur）见 `changelog.between`。"""
    return changelog.between(_changelog_text(), seen, cur, max_lines)


def _disp_w(s: str) -> int:
    """终端里的**显示宽度** —— 中文/全角算 2 列。

    ⚠️ 直接用 `len()` 会让框的右边框对不齐: 一个汉字在终端占两列，但只算 1 个字符。
    (2026-09-24 实测发现。)
    """
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def _whatsnew_payload() -> dict | None:
    """该不该弹「本次更新」卡片；该的话返回 payload dict，否则 None。

    ⚠️ **只判断、不弹** —— 弹的动作交给 UI 层：
      · 悬浮窗模式 → **不弹**：2026-10-14 起「已更新到 X」改在开课面板上弹（`entry_panel` + whatsnew.py，
        每版一次），课上悬浮窗旁边那张长日志卡取消了；
      · 终端模式   → 印一个字符框。
    为什么不在这里弹：① 这里是 `run()` 第一行，那时 app 的 activation policy 还是
    `Regular`（实测），NSAlert 会带 Python 的图标 + 在 Dock 里冒出来；② 模态框会
    卡住启动 —— 而这个工具是**上课录课**用的。

    ## 弹窗节奏（2026-09-25 按作者要求重定，逐条都有实测/调研依据）

    **不勾「本版本不再提示」→ 每次启动都弹**，直到勾了它。
    勾了 → 这个版本彻底不弹；出了新版本 → 重新开始弹。如此重复。

    推断「上次看过哪个版本」= `max(.update-seen, .update-skip)`：
      · `.update-seen`  —— 每次弹完都写当前版本（只用来算"从哪报起"）
      · `.update-skip`  —— 勾了才写，值是**版本号**（不是 `1`），所以新版本自动失效

    ⚠️ **三道不能省的判据**（每一条都对应一个实测出来的坏行为）：

    ① **比大小，不是比不等**（`cur <= newest_seen` 就不弹）。
       业界用 `lastVersion < version`；Electron 的 `autoUpdater` 默认
       `allowAnyVersion=false`（默认不允许降级）。**用 `!=` 会让降级也弹。**

    ② **首次安装不弹**（`newest_seen` 为空）。那不是"更新"是全新安装，
       对着一条长长的 changelog 弹卡片没有意义。

    ③ **看点为空就不弹**（`summary` 为空 → 返回 None）。
       降级且 CHANGELOG 里没有该版本的看点时会走到这里 ——
       **实测过：会弹出一张要点空白的卡片**（`_whatsnew_body` 返回 `''`）。

    ⚠️ **写在 card 之前**：`.update-seen` 在**构造 payload 时**就写，
    所以即使 UI 层构造失败，也不会每次启动重复算 —— 但这个不影响"每次弹"，
    因为弹不弹由 `skip` 决定，不看 `seen`。
    """
    if os.environ.get("CLASSLIVE_NO_UPDATE_CHECK"):
        return None
    try:
        root = os.path.dirname(os.path.abspath(__file__))
        ver_file = os.path.join(root, "VERSION")
        cur = (open(ver_file, encoding="utf-8").read().strip()
               if os.path.exists(ver_file) else "?")
        if cur == "?":
            return None

        def _read(name: str) -> str:
            f = os.path.join(root, name)
            return (open(f, encoding="utf-8").read().strip()
                    if os.path.exists(f) else "")

        seen, skip = _read(".update-seen"), _read(".update-skip")

        # ---- 弹不弹：四个"不弹"的理由，其余都弹 ----
        # ⚠️ `seen` **只用来判降级**，绝不用来判"看过了" —— 否则弹完写回 seen，
        #    下次就变成"已看过" -> **把"每次启动都弹"挡死**（第一版就是这么错的）。
        if skip == cur:                                   # ① 勾了「本版本不再提示」
            return None
        if not seen and not skip:                         # ② 首次安装
            # ⚠️ **必须在这里把 `seen` 种下去**，否则全新 clone 的用户**永远弹不出来**：
            # `.update-seen` 全仓库只有本函数会创建，而这个分支直接 return 了 ->
            # 文件永远不存在 -> 每次启动都命中"首次安装"（2026-09-25 ocr review 发现，
            # 是本次改动引入的回归；旧实现在 return 之前**无条件**写这个文件）。
            # 补种不影响"每次启动都弹"——弹不弹只看 skip 与降级。
            with open(os.path.join(root, ".update-seen"), "w", encoding="utf-8") as f:
                f.write(cur)
            return None
        if seen and _ver_key(cur) < _ver_key(seen):       # ③ 降级
            return None
        if skip and _ver_key(cur) <= _ver_key(skip):      # ④ 勾的是更新的版本
            return None

        # ---- 起点：报"从哪一版到这一版" ----
        # 优先用 `skip`（他明确表示看过那个版本）；没有就用 **库里 cur 的前一版**。
        # ⚠️ 不能用 `seen` 当起点：它每次弹完都被改写成 cur，起点会跟着往后跑，
        #    第二次弹就变成"从 cur 到 cur" -> 空内容。用"前一版"则**每次都一样**。
        # ⚠️ 候选必须**在 CHANGELOG 里**且**比 cur 旧**，两个条件缺一不可：
        #   · 不在库里（老格式的 `.update-skip = "1"`、被手工改过的 seen、
        #     或 CHANGELOG 里已删掉的版本号）会让 `_whatsnew_body` 的上界退化成
        #     「倒数到最旧」-> 卡片混进一堆与本机版本无关的旧条目。
        #   · 比 cur 新不是"没看过"。
        # 取 **min**（较旧的那个）：`skip` 是用户明说看过的、`seen` 是自动记的，
        # 宁可他多看几条，也不要漏掉破坏性变更。
        _vers = _changelog_versions()
        cand = [v for v in (skip, seen)
                if v in _vers and _ver_key(v) < _ver_key(cur)]
        start = min(cand, key=_ver_key) if cand else _prev_version(cur)
        summary = _whatsnew_body(start, cur)
        if not (summary or "").strip():                   # ⑤ 看点为空（防空白卡片）
            return None
        payload = {"version": cur, "date": _changelog_date(cur),
                   "summary": summary, "log": _changelog_full()}
        with open(os.path.join(root, ".update-seen"), "w", encoding="utf-8") as f:
            f.write(cur)
        return payload
    except Exception:                                     # noqa: BLE001
        return None


def _prev_version(cur: str) -> str:
    """CHANGELOG 里 `cur` 的前一版。见 `changelog.prev_version`。"""
    return changelog.prev_version(_changelog_text(), cur)


def _ver_key(v: str) -> tuple:
    """版本号排序键（`3.10.0` 在 `3.9.0` 之后）。见 `changelog.ver_key`。"""
    return changelog.ver_key(v)


def _print_whatsnew_box(version: str, date: str, summary: str,
                        log: str = "") -> None:
    """终端模式下的退化：印一个字符框。宽度按**显示宽度**算（中文占两列）。

    参数名与 `_whatsnew_payload()` 返回的 dict 键一致，调用方可以直接 `**payload`。
    `log`（全量日志）在终端里印不下，忽略 —— 终端没有滚动区。
    """
    title = f"ClassLive 已更新到 {version}" + (f" · {date}" if date else "")
    lines = [x for x in (summary or "").splitlines() if x.strip()] or ["见 CHANGELOG.md"]
    lines.append("")
    lines.append("完整说明见 CHANGELOG.md")
    w = max([_disp_w(title)] + [_disp_w(x) for x in lines]) + 2
    echo("╭─ " + title + " " + "─" * max(0, w - _disp_w(title) - 3) + "╮")
    for x in lines:
        echo("│ " + x + " " * (w - _disp_w(x) - 1) + "│")
    echo("╰" + "─" * (w + 1) + "╯")


def _show_whats_new(version: str, date: str, summary: str,
                    log: str = "") -> None:
    """[已弃用] 原来的 NSAlert 弹框。保留仅为兼容，现在只印终端字符框。"""
    _print_whatsnew_box(version, date, summary, log)


def _maybe_notice_update() -> dict | None:
    """**一次性**的更新提示: 检测到落后于远程就打印一行, 之后不再打扰。

    **返回**：该弹的「本次更新」卡片 payload（`_whatsnew_payload()` 的产物），
    没有就 `None`。⚠️ 调用方**直接拿它当 dict 用**（`**payload`）——
    标注原来是 `-> None`，与四个 `return payload` 对不上（2026-09-30 pyright 抓到）。

    ⚠️ 三条自我约束(理由见 README「升级到新版本」):
      1. **默认静默** —— 断网/代理/限流/没有 git 一律什么都不说, 绝不阻塞启动;
      2. **每个版本只提示一次** —— 提示过就写 `.update-notice` 记下当前版本号,
         所以"用户已经看到了但还没升"不会每次上课都被念一遍;
      3. **不自动升级** —— `git pull` 由用户自己敲。启动时改用户的工作区
         是同一条硬规矩("不擅自改环境")的越界。

    为什么可以联网: 只在本地问 `git`(远端 ref 已经在本地仓库里), **不发 HTTP**。
    所以既不碰 GitHub 的未认证限流(60/h), 也不需要用户登录。
    """
    if os.environ.get("CLASSLIVE_NO_UPDATE_CHECK"):
        return
    try:
        # ---- ① 该不该弹「本次更新」卡片（只判断，弹的动作交给 UI 层）----
        payload = _whatsnew_payload()

        # ---- ② 落后远程 -> 一行提示（需要 git）----
        root = os.path.dirname(os.path.abspath(__file__))
        cur = (open(os.path.join(root, "VERSION"), encoding="utf-8").read().strip()
               if os.path.exists(os.path.join(root, "VERSION")) else "?")
        if not os.path.isdir(os.path.join(root, ".git")):
            return payload
        import subprocess
        behind = subprocess.run(["git", "rev-list", "--count", "HEAD..@{u}"],
                                cwd=root, capture_output=True, text=True,
                                timeout=3).stdout.strip()
        if not behind.isdigit() or int(behind) == 0:
            return payload
        stamp = os.path.join(root, ".update-notice")
        if os.path.exists(stamp) and open(stamp, encoding="utf-8").read().strip() == cur:
            return payload                          # 这个版本已经提示过了
        echo(f"↑ 有新版本（本地 {cur}，远程领先 {behind} 个提交）"
             f"—— 下次开课前在面板上点「更新」（终端：cl update）")
        with open(stamp, "w", encoding="utf-8") as f:
            f.write(cur)
        return payload
    except Exception:                               # noqa: BLE001
        return None                                 # 提示而已, 任何失败都静默


#: 收尾等待的**兜底上限**（秒）。43 分钟的课转码正常约 21 秒 → 旧值 600 s 是转码的 20 倍余量（12-03 起 1200，见下）。
#: ⚠️ 为什么必须有（2026-10-07 独立复核指出）：把"窗口一关就秒退、把后台的活丢下"
#:    修好之后，换来了一个**新**风险 —— 窗口已经关了时 `spin_until` 只等 `until()`，
#:    万一后台那步卡住（`_to_opus` 每段 180s 超时、而段数不限），进程**永不退出**，
#:    且**没有界面可点**。宁可超时后报一声、也不许挂死。
#: ⭐ 2026-12-03（OCR 审查）：600 → 1200。11-30 笔记复习层整段预算抬到 600 s（`note_v2.REVIEW_TOTAL_BUDGET_S`），
#:    恰好等于旧上限 —— 进程内收尾路径（`CLASSLIVE_NOTE_WORKER=0` / 后台 worker 起不来的回退）前面还有
#:    精修 / 碎句合并 / 补译，后面还有 align / verify / overview，一旦超过 600 s 就「不再等」放行，
#:    进程退出时把写笔记的 daemon 线程掐断（盘上只剩基础版、界面却报收尾结束）。
#:    1200 = 实测最坏收尾 15:49 再留余量（同 `_resume_notes_bg` 里 join 的 20 min）。
SPIN_MAX_S = 1200.0


def spin_until(until, tick, ui_gone, *, max_wait_s: float = SPIN_MAX_S) -> None:
    """守着 `tick()` 等 `until()` 为真，或**用户此刻**关窗。**纯逻辑，可测。**

    `tick()` = 一轮等待（浮窗模式是 `ui.pump()`，终端模式是 `time.sleep`）。
    `ui_gone()` = 窗口关了吗。

    ⚠️⚠️ **进来时窗口已经关了，就不再把"关窗"当退出条件**（2026-10-07 实测定位）。
       浮窗模式的**正常停止就是 ✕**（`overlay.py` 自己写着"✕ 就是退出口"），所以收尾
       跑到等 `tester.finish()` 那一步时，`_closed` **恒为真** → 循环体一次都不跑 →
       立刻返回 → 后台那份活被丢下 → 主线程走到进程尾 → **daemon 线程被杀**。
       ⚠️ 代价实测：**测试报告从 2026-09-24 之后再没写成过**（≈90 节；`report.json`
       一个都没有），而 `update.log` 还照样打着「数据包生成失败，但报告已写出」——**那是假话**。
       10-06 那次留下了"转到一半"的现场：`.001.opus` 生成了、`.001.wav` 却没被删
       （`_to_opus` 转成功**必删** wav）→ 正是**转码途中被杀**。
       → 窗口已经关了就没有"冻结界面"可言，**该等就得等完**；窗口还开着时才用关窗当退出口。
    ⚠️ 但**等要有上限**：`max_wait_s` 到点就报一声放行，见 `SPIN_MAX_S`。
    """
    wait_ui = not ui_gone()
    t0 = time.monotonic()
    while not until() and not (wait_ui and ui_gone()):
        if max_wait_s and time.monotonic() - t0 >= max_wait_s:
            print(f"⚠ 收尾等待超过 {max_wait_s:.0f} 秒还没完 —— 不再等，接着走"
                  f"（那一步的结果可能不完整）", flush=True)
            return
        tick()


def cloud_asr_off_reason(*, cfg_enabled: bool, engine: str, mode: str,
                         source: str, speed: float) -> str | None:
    """这一刻定稿该不该上云。`None` = 该上; 否则是人话原因(启动时打一行)。

    由 `final_asr.FinalASR` **每段调用一次**(上课中途切到「纯转录」→ 下一段就不上云)。
    ⚠️ `mode` 来自 `trans["mode"]`: 另一个线程在写、这里单键读 —— CPython 下 dict 单键读写
       各自原子, 读到旧值最多晚一段生效, 不需要锁。
    ⚠️ 纯转录档照样不上云, 但**不能**据此向用户保证「纯转录 = 音频不出本机」: 每节课都从
       `both` 开始(`trans` 初值), 切换之前的几段已经发出去了(R13)。保证只有开关 / 环境变量。
    """
    if final_asr.cloud_forced_off():
        return "CLASSLIVE_CLOUD_ASR=0"
    if not cfg_enabled:
        return "云端转写开关已关"
    # ⚠️⚠️ 这一行是**全仓唯一一个 `zh` 与 `raw` 不同**的档位判据，**不许**换成
    #     `lang_gate.no_llm`：`raw` 要关掉云端定稿 ASR，`zh`（中文课只转录）**必须照常上云**
    #     —— 关了 Soniox 就退回本地英文模型，中文全乱（任务单开头那条）。
    if mode == "raw":
        return "纯转录档"
    if source == "file" and speed > 1:
        return f"文件倍速回放 x{speed:g}(几秒就会打满云端限额)"
    return None


def resolve_cloud_asr_enabled(*, read=final_asr.read_config, write=final_asr.write_config,
                              alert=notice.alert, can_alert=notice._can_alert,
                              say=echo) -> bool:
    """配置里云端转写开不开; 没告知过就告知。**必须在开始采音之前**调用。

    · `.app`(`can_alert()` 为真): 弹窗(只有「好的」一个按钮, Owen 2026-10-11 定 —— 想关去面板开关), 点过才 `write(True)`。
    · 终端: **只打一行提示, 不弹、不写 `acknowledged`**(R14) —— 否则终端启动一次就等于替
      `.app` 用户同意了; 终端用户想关用 `CLASSLIVE_CLOUD_ASR=0`。
    · `CLASSLIVE_CLOUD_ASR=0`: `read` 返回「关 + 已告知」, 这里什么都不做(R7)。
    """
    cfg = read()
    if not cfg["enabled"]:
        return False
    if cfg["acknowledged"]:
        return True
    if not can_alert():
        say("☁ 云端转写默认开: 音频发给 Soniox(实时字幕, 用通行码时直连)/ 经作者服务器发给 "
            "Groq(美国)/阿里云百炼(新加坡)。不想上云: CLASSLIVE_CLOUD_ASR=0 启动")
        return True
    alert("定稿转写会用云端", final_asr.consent_text(), buttons=("好的",))
    write(True)
    return True


# ⭐ 3.11 E：心跳要读的「哪一层活着」。放**模块级**而不是 `run()` 的新形参 ——
#    `run(args)` 是很多判据/替身直接接管的签名，加形参会把它们全打断
#    （`test_wrapup` 的 `--polish` 默认值那条就是这么红的）。
TEL_CTX: dict = {}

#: 送翻计数 —— 经调试通道暴露成 `trans.requests`（`clctl --wait 'trans.requests == N'`）。
#: 只记**次数**，不记文本。用途：验「切到 `zh` 档之后翻译请求不再增加」。
#: ⚠️ **模块级**而不是 `run()` 的局部变量：`_wire_debug_ctl(...)` 的签名被很多判据直接接管，
#:    加形参会把它们全打断（与 `TEL_CTX` 同一个理由）。`run()` 开头清零。
TR_STATS: dict = {"requests": 0}


def _wire_debug_ctl(ctl, *, args, version, running, stopping, trans, queues,
                    get_src, get_seg, get_stream, get_tester, set_mode) -> None:
    """把调试通道（`debug_ctl.py`，开关 `CLASSLIVE_DEBUG_CTL=1`）的状态分区和命令挂上去。

    ⚠️ 只**读**、只返回数字 / 状态字，**不碰** key / 通行码 / install-id（`tests/test_debug_ctl.py`
       的哨兵用例钉着）；各 `get_*` 是晚绑定的取值函数（对象还没建 / 已不在 → `None`，不抛）。
    ⚠️ 状态分区函数和命令都**只在主线程**（`Ctl.poll()` 的调用者）上被调。
    """
    def _build():
        return {"version": version, "pid": os.getpid(), "source": getattr(args, "source", None),
                "ui": getattr(args, "ui", None), "course": getattr(args, "course", None),
                "speed": getattr(args, "speed", None)}

    def _listen():
        src, seg = get_src(), get_seg()
        return {"running": running.is_set(), "stopping": stopping.is_set(),
                "source": getattr(args, "source", None),
                "audio_done": None if src is None else bool(src.is_done()),
                "speaking": None if seg is None else bool(seg.is_speaking)}

    def _stream():
        st = get_stream()
        return None if st is None else st.metrics()

    def _queues():
        return {k: q.qsize() for k, q in queues.items()}

    def _loop():
        t = get_tester()
        if t is None:
            return None
        b = dict(t._loop_block())
        b.pop("items", None)
        return b

    ctl.register_state("build", _build)
    ctl.register_state("listen", _listen)
    ctl.register_state("stream", _stream)
    # ⭐ L-2：`trans` 里多一个 `requests` = 这一节「送翻次数」（含只英·校那一档的矫正）——
    #    验「切到 zh 档之后翻译请求不再增加」就靠它（`clctl --wait 'trans.requests == N'`）。
    #    ⚠️ 折进 `trans` 而不是另开一个 `translate` 分区：分区名是 D-2 的契约
    #       （`tests/test_debug_ctl.py::test_state_sections` 钉着整份集合）。
    ctl.register_state("trans", lambda: {**trans, "requests": int(TR_STATS.get("requests") or 0)})
    ctl.register_state("queues", _queues)
    ctl.register_state("loop", _loop)

    def _mode(a):
        a = (a or "").strip()
        if a not in ("both", "en", "raw", "zh"):
            raise debug_ctl.CtlError("bad_args", "mode:<both|en|raw|zh>")
        set_mode(a)
        return {"mode": trans.get("mode")}

    def _stop(_a):
        stopping.set()          # 与悬浮窗「下课 / ✕」（on_quit=stopping.set）同一个入口
        return {"stopping": True}

    ctl.register_command("mode", _mode, "mode:<both|en|raw|zh> 切翻译档（同悬浮窗胶囊，显示跟着变）")
    ctl.register_command("stop", _stop, "stop 下课（等于点了悬浮窗下课 / 终端 Ctrl-C）")


def run(args) -> None:
    # ⏱ 起步计时（2026-10-14 作者：「点开始上课之后字幕卡片弹出的速度」）—— 先量再改。
    #    各段用 `_tp` 记单调时钟；点按时刻读面板留的一次性戳（`_click_wall`）。
    #    ⚠️ 戳在**这里**就读掉（不是等悬浮窗起来再读）：下面被单实例锁拦下、模型缺失等提前 return 的路
    #       也要把它消耗掉，不然下一次从终端起会捡到这次的点按。
    _tp = {"run": time.monotonic()}
    _t_wall0 = time.time()
    _t_click = _click_wall()
    # ⏱ 细粒度起步 trace（P4）：现有 `startup_timing` 只到“段”这一级，
    #    2026-10-21 首跑 13.7 s 的“翻译与术语”段里到底是谁慢，日志看不出来。
    #    默认零输出；排查时 CLASSLIVE_STARTUP_TRACE=1 跑一次，每步一行。
    _trace_on = os.environ.get("CLASSLIVE_STARTUP_TRACE") == "1"
    _trace_last = _tp["run"]

    def _trace(name: str) -> None:
        nonlocal _trace_last
        if not _trace_on:
            return
        now = time.monotonic()
        echo(f"⏱ trace {name}: +{now - _trace_last:.3f}s (T+{now - _tp['run']:.3f}s)")
        _trace_last = now
    # ---- 单实例锁 ----
    # ⚠️ 必须是 run() 的**第一件事**：抢在开音频设备、弹更新卡片、加载模型之前 ——
    #    否则第二个实例已经抢走了麦克风、已经烧了 API 调用，再说"你重复了"就晚了。
    #    ⚠️ `_lock` 必须一直活到 run() 结束 —— 文件对象一被回收，锁就释放了。
    #    理由（为什么用 flock 不用 pidfile / 为什么 .app 那条路不靠它）见 instance_lock.py。
    # ⚠️ 先 probe 再 acquire（2026-10-01 审查 F8，同 `prep.prepare` 的先例）：
    #    `acquire()` 把「已被占用」和「连锁文件都建不出来」**压成同一个返回**
    #    （instance_lock.py 自己写明），照它报「已经有一个在跑」会在磁盘满/权限时
    #    **误诊** —— 而那时用户一个实例都没在跑、却起不来。
    _state0, _holder0 = instance_lock.probe()
    if _state0 == "held":
        echo(f"⚠ {instance_lock.describe_holder(_holder0)}。")
        if instance_lock.poke(_holder0):
            echo("   已经把它的字幕叫到前面来了（藏着 / 穿透着也一样）。")
        echo("   同时跑两个会抢同一个麦克风、叠两个悬浮窗、翻译费用也翻倍。")
        echo("   要停掉那一个：点它悬浮窗右上角的 ✕，或在它的终端按 Ctrl+C。")
        return
    _instance_lock, _holder = instance_lock.acquire()
    if _instance_lock is None:
        if _holder is None:
            # probe 刚说没被占、acquire 却拿不到且读不到占用者 = **锁文件建不出来**。
            # 按仓库既有取向 fail-open：出声放行，不拦上课（同 prep 那条）。
            echo("⚠ 单实例锁建不出来（磁盘满 / 权限？）—— 这次不拦你，照常上课。")
        else:
            # 极端竞态：probe 与 acquire 之间被另一个实例抢了 —— 按「被占用」处理
            echo(f"⚠ {instance_lock.describe_holder(_holder)}。")
            echo("   同时跑两个会抢同一个麦克风、叠两个悬浮窗、翻译费用也翻倍。")
            echo("   要停掉那一个：点它悬浮窗右上角的 ✕，或在它的终端按 Ctrl+C。")
            return
    _tp["lock"] = time.monotonic()                  # U2-A：单实例锁结束
    _trace("lock")

    # ⭐ 3.11：Jev 失败记录是模块级的 —— 开课先清，上一课的 401/429 不许算到这一课头上
    #    （这一课一次 Jev 都没调时 `blocks.jev` 必须是 `{}`，不是上一课的残留）。
    try:
        import keypoints as _kp_reset
        _kp_reset.reset_failure()
    except Exception:                                       # noqa: BLE001
        pass
    _tp["reset"] = time.monotonic()                 # U2-A：开课清理结束
    _trace("reset")

    # ---- 3.9.3 的一次性搬家：把老的翻译 key 挪到旁边 ----
    # ⚠️ 必须在**任何一处读 key 之前**（`setkey` / `load_translator` / 就绪条都算）。
    # ⚠️ 幂等：版本标记挡着第二次；而且它**从不碰 `cl-` 通行码**，
    #    所以和 `entry_launch` 那条路重复调用无害。
    _moved = keyentry.clear_legacy_key()["moved"]
    if _moved:
        echo("🔑 翻译的 Key 换新了 —— 旧的已经挪到旁边（" + "、".join(_moved) + "）")
        echo("   找作者拿一个新 Key，在开课面板上点「翻译引擎」填进去。")
    _tp["keymove"] = time.monotonic()               # U2-A：老 key 搬家结束
    _trace("keymove")

    # ---- 麦克风权限：三条路径都要说人话 ----
    # ⚠️ 为什么必须做：Apple 原文 —— 被拒时**录音里只有静音**（不是报错、不是崩溃）。
    #    不做这个判断的话，程序看起来一切正常、字幕一直空着，用户完全不知道为什么。
    #    完整理由与实测见 docs/PLAN-p1-app-launcher.md §3.7。
    # ⚠️ `cl file` 放录音不碰麦克风，不能被权限拦住（那正是课上出问题时复现用的手段）。
    if notice.needs_mic(args.source):
        _perm = notice.mic_permission()
        if _perm == "denied":
            notice.alert(
                "ClassLive 拿不到麦克风",
                "之前你点了「不允许」，macOS 就不会再自动问了。\n"
                "要去「系统设置 → 隐私与安全性 → 麦克风」里把 ClassLive 打开。",
                buttons=("知道了",), url=notice.SYSTEM_SETTINGS_MIC)
            echo("   （打开之后重新启动 ClassLive。）")
            return
        if _perm == "restricted":
            notice.alert(
                "这台机器不允许使用麦克风",
                "麦克风被系统策略限制住了（家长控制 / 描述文件 / MDM）。\n"
                "要找管这台机器的人，或者换一台设备。")
            return
        if _perm == "notDetermined":
            # 预热：系统框一冒出来就是「ClassLive.app 想要访问麦克风」，
            # 对第一次用的人毫无预警 —— 先说一句它要干嘛、为什么需要。
            notice.alert(
                "ClassLive 要申请麦克风",
                "接下来系统会弹一个授权框，请点「允许」。\n\n"
                "没有麦克风权限的话，ClassLive 录到的会是一片安静 —— "
                "程序看着在跑，但字幕一直是空的。")
    _tp["mic"] = time.monotonic()                   # U2-A：麦克风权限结束（含可能的弹窗等待）
    _trace("mic")

    # ⭐ 2026-10-21 P0：慢初始化之前先给一个看得见的小窗。实测首跑 23.0 s
    #    （开麦试探 8.5 + 翻译/术语 13.7 + 悬浮窗 0.3）期间屏幕全空；
    #    先把“正在准备…”显示出来，真悬浮窗建好后关掉。只在 overlay 路径建。
    #    ⚠️ 放在麦克风权限检查之后：第一次要弹系统授权框时，不该先挂一个 HUD 在弹窗后面。
    # U2-A：把「import 完成」与「窗口显示」拆成两个点。预先 import 的正是 `StartupHUD()` 里
    #    会 import 的那两个模块（之后 `open_if_enabled` 里再 import 是命中缓存），不改行为；
    #    import 失败也不拦（`StartupHUD` 自己会兜底成 None）。
    if startup_hud.enabled(args.ui):
        try:
            import panel as _panel_pre  # noqa: F401
            import AppKit as _appkit_pre  # noqa: F401
        except Exception:                             # noqa: BLE001
            pass
    _tp["hud_import"] = time.monotonic()
    _trace("hud_import")
    hud = startup_hud.open_if_enabled(args.ui)
    if hud is not None:
        # 兜底：开麦/模型失败会先弹模态框再 return，未捕获异常也可能穿出去；
        # `close()` 幂等，退出时一定把「正在准备…」收掉（OCR 2026-10-21）。
        atexit.register(hud.close)
        _tp["hud"] = time.monotonic()
        _trace("hud")
        echo(f"⏱ 首屏 {_tp['hud'] - _tp['run']:.2f} s")

    # 该不该弹「本次更新」卡片 —— 只判断，不弹。弹的动作交给 UI 层：
    # 悬浮窗模式在 overlay.show() 里用非模态毛玻璃卡片（那时 activation policy
    # 已经是 Accessory，不会带 Python 图标，也不阻塞）；终端模式印字符框。
    # ⚠️ 放在首屏之后：它最多要跑一次 3 s 超时的 git，不该挡住“先显示”。
    whatsnew = _maybe_notice_update()

    def _hud_note(text: str) -> None:
        if hud is not None:
            try:
                hud.note(text)
            except Exception:                     # noqa: BLE001
                pass

    def _close_hud() -> None:
        if hud is not None:
            hud.close()

    # 音源最先打开: 失败(没麦/没 BlackHole/坏文件)在这里就给友好提示退出,
    # 不再走完 ASR/LLM 加载 + 悬浮窗后才崩出一个裸 traceback。
    # ⚠️ 这次只是**试开**: 验证完立刻关。句柄留着不关的话, mic 的 InputStream
    #    已经 start() 了, 下面会再开一个 —— 设备被占 + 句柄泄漏两头不讨好。
    try:
        probe_src = load_source(args.source, args.path, args.speed)
    except Exception as e:                       # noqa: BLE001
        # ⚠️ 走 notice.alert 而不是 echo：`.app` 双击启动时没有终端，
        #    echo 出去的东西**没人看得见** —— 用户看到的是"双击了、什么都没发生"。
        #    （错误文本本身是好的，BlackHole 那条甚至带了 brew 安装命令。）
        _close_hud()
        notice.alert(f"无法打开音源（{args.source}）", f"{e}")
        return
    try:
        probe_src.close()
    except Exception:                            # noqa: BLE001
        pass
    # ⚠️ 释放引用（2026-10-01 审查 F20）：块作用域不存在，`probe_src` 原来会一直
    #    活到 `run()` 结束 —— 整段音频样本在内存里停着（`cl file` 回放时是两份：
    #    试开这份 + 真跑那份）。置 None 让 GC 立刻收掉试开的那一份。
    #    ⚠️ 「ffmpeg 解码两遍」留着 —— 试开的意义就是**先验证再承诺**，
    #       复用同一句柄会在别处改动解码路径时把验证悄悄架空。
    probe_src = None
    _tp["audio"] = time.monotonic()
    _trace("audio_probe")
    _hud_note(startup_hud.TEXT_AUDIO)

    # 本地识别模型只有 Nemotron 一个，**可选**（2026-11-20 桌面 D1，Owen 改口）。
    # ⚠️ 缺了不拦开课 —— 云端（Soniox 实时 / Groq·千问定稿）才是主路；Nemotron 只提供
    #    「断网 / 云端识别失败时仍有英文转录」这一层。它不在时草稿也是「没有」。
    # ⚠️ 草稿引擎**永不抛**：任何一步失败都只是本节没有草稿，定稿照常。
    # ⭐⭐ 3.9.7 第 5c 项：**流式模型在后台线程建**（约 1.28 s 原来卡在这里，悬浮窗 /
    #    采音 / 定稿都得等它）。就绪前的草稿一律跳过（`partial_worker` 那边 `not t →
    #    continue`），**定稿不受任何影响**（它不走草稿引擎）。
    def _draft_ready(ok: bool) -> None:
        """⏱「草稿模型就绪」的时刻。⚠️ **从加载线程被调** —— 只许记一个时刻。"""
        _tp.setdefault("draft_ready", time.monotonic())

    draft = draft_engine.load_draft_engine_async(on_ready=_draft_ready)
    #: 段尾转录交接处：草稿线程放（`partial_worker` 的 `_end` 那条路）、定稿线程取
    #: （`final_worker` 的 `tails.handle(tag)`）。有界 32 段、取不到短等 ≤0.5 s。
    tails = draft_engine.SegmentTail()
    if draft.name == "none":
        echo(f"⌨️ 本节没有实时草稿（{draft.reason or '流式模型不可用'}）；"
             f"云端定稿失败时这一段也就没有英文")
        # 没有后台加载那一段 → 就绪时刻就是现在（测试模式那一项要有个数）
        _tp.setdefault("draft_ready", time.monotonic())
    _tp["draft"] = time.monotonic()
    _trace("draft")
    _hud_note(startup_hud.TEXT_TRANSLATOR)
    echo(f"✍️ 草稿引擎：{draft.name}" + (f"（{draft.reason}）" if draft.reason else ""))

    # ⭐⭐ 转录里挖出来的词 → 术语**候选池**（2026-09-29 加）。
    #    ⚠️⚠️ **只进候选池，不进 `course_terms`（那档是每句全量注入）** ——
    #       实测：池子 +25 个转录词，注入结果变了 **63–74%** 的句子，
    #       而**手写术语只被挤掉 3–4%**（名额还有余量，所以 `MAX_DYNAMIC_TERMS` 不用动）。
    #       反过来，把词**写进术语表文件**会让术语块在 120 条时占整条 prompt 的 60%。
    #    ⚠️ **fail-soft**：拿不到就空表 —— 它只是锦上添花，绝不能挡住开课。
    #    ⚠️ `known` 必须传**全部课号**：打分用跨课 IDF，只传当前一门会改变语义。
    #       实测 0.07s（作者的 6 门课）→ 启动期一次性算，不在热路径上。
    #    ⚠️⚠️ **课号必须先归一**（2026-09-29 OCR 指出）：`args.course` 可能是
    #       **短代号**（`10740`）或带课型后缀（`ECON10070 TUT`），而 `list_courses()`
    #       返回**规范名**。原来 `not in names 就 append` → 同一门课在 `known` 里
    #       占两项 → **跨课 IDF 的语义被改**（正是上面那句注释要防的），
    #       而且 `_got.get(args.course)` 用**另一个写法**去取 → **取不到**，
    #       这个功能对短代号用户**静默什么都不做**（实测 `10740` 那份是 0 个词）。
    extra_terms: list = []
    if args.course:
        try:
            import corpus as _cp
            import courses as _cs
            import obsidian_writer as _ow
            _canon = _cs.canonical_course(args.glossary, args.course)
            _names = list(_cs.list_courses(args.glossary, state_root=None))
            if _canon in _names:
                _got, _deg = _cp.keywords(_names, sessions_dir=_ow.SESSIONS)
                extra_terms = list(_got.get(_canon, []))
                if _canon in _deg:
                    # ⚠️⚠️ **降级也要出声**（2026-09-29 OCR 指出）：`corpus` 是
                    #    **故意**把「拿不到词表的课 + 原因」一起报出来的
                    #    （`corpus.py` 模块头：「静默的空表是这里最坏的失败模式」）。
                    #    原来只在 `extra_terms` 非空时才打 —— 于是**新课本该降级**的
                    #    那一刻（正是作者要"如实说"的那档）一个字都不打。
                    echo(f"📚 {_canon} 这次没有转录词表（{_deg[_canon]}）"
                         f" —— 术语召回只用手写术语表")
                elif extra_terms:
                    echo(f"📚 转录词表：{len(extra_terms)} 个词进候选池")
            elif args.course != _canon:
                echo(f"⚠ 课号 {args.course!r} 归一成了 {_canon!r}，但它不在课程清单里"
                     f" —— 不加转录词")
        except Exception as _e:                       # noqa: BLE001
            print(f"⚠ 转录词表拿不到（只影响术语召回）：{type(_e).__name__}: {_e}")
    _trace("corpus")

    # ⭐ #4 B2（2026-10-17 作者拍板）：译名表 = `term_notes.json` 的 **basic 档** ∩ 本课术语表
    #    （数据源与闸的全文说明见 `translator.term_zh_map`）。命中的「英文 — 中文」由
    #    同一个纯函数（`translator.select_term_zh`）注入每句 prompt 的**变化段**：
    #    云端定稿（两种布局）/ 云端草稿两处。不注入全表（A/B 结论）。
    #    ⚠️ **fail-soft**：拿不到就空表（= 不注入，行为与开关关掉一致）；绝不影响开课。
    term_zh = term_zh_map(args.glossary, args.course)
    _trace("term_zh")
    if term_zh:
        echo(f"🔤 译名表：{len(term_zh)} 条（命中才注入；CLASSLIVE_TERM_ZH=0 可关）")

    # ⚠️ **2026-11-20（桌面 D1）**：本地翻译引擎（mlx / Qwen3-1.7B）已删 ——
    #    现在只有云端一条翻译路。没 key / 云端连不上 = 那句话没有中文（英文字幕照常），
    #    不再"降级到本地小模型"。
    _trace("translator_local_removed")
    api_key_val = load_api_key(args.api_key)
    _trace("api_key")
    if args.engine in ("auto", "cloud"):
        if api_key_val:
            cloud_tr = load_cloud_translator(api_key_val, args.cloud_model,
                                             args.glossary, args.context,
                                             course=args.course,
                                             extra_terms=extra_terms,
                                             ctx_chunk=args.cloud_context,
                                             term_zh=term_zh)
            _trace("cloud_translator")
            echo(f"☁ 引擎: {args.engine} (云端 {args.cloud_model})")
        else:
            echo("⚠ 未找到 DeepSeek API key(--api-key / DEEPSEEK_API_KEY / "
                 "~/.classlive/credentials); 只有英文字幕")
    else:
        echo("⚠ --engine local 已退休(本地翻译引擎 2026-11-20 移除); 只有英文字幕")

    _tp["translator"] = time.monotonic()
    _trace("translator_done")
    running = threading.Event()
    running.set()
    # ✕ / 菜单栏「退出」请求停机。**必须与 running 分开 —— 这是个真 bug 的修法**:
    # 原来 ✕ 回调直接 running.clear(), 而收尾要先 finalq.put(_QUIT) 交给
    # final_worker 让它收摊; worker 的循环判据正是 running, 提前清掉 = 没人取那个
    # 哨兵 -> finalq 永远非空 -> all_settled() 永远不成立 -> **每次点 ✕ 都卡满
    # 15s deadline**(独立验证实测 15.02s, 而且**完全不提问也一样**)。
    # 现在 ✕ 只置这个标志(主循环据此退出), running 留到收尾真正结束才清。
    stopping = threading.Event()
    trans = {"mode": "both"}                            # 🌐 四档: both 双语 / en 只英·校 / raw 纯转录 / zh 中文课只转录
    # 3.12.2：L-2 自动语种（连 3 句中文切 `zh`）已撤回 —— 11-18 英文课被环境中文误切，后 96 分钟没翻译。
    # ⭐ S3 说话人：本节唯一的字母状态机（每节课建一个、同寿）。只在 `final_worker` 里喂。
    #    规则（主讲不标、别人发 B/C/D…、发出永不回收）全在 `speaker_label.py`。
    labeler = speaker_label.SpeakerLabeler()
    TR_STATS["requests"] = 0                          # 调试通道 `trans.requests`（本次课从零开始）
    # ⭐ 定稿 ASR: 云端优先、本地兜底(`final_asr.py` 文件头)。
    #    ⚠️ 必须在 `trans` 之后: `_cloud_asr_ok` 读 `trans["mode"]`; 也必须在**开始采音之前**
    #       (首次告知要先于第一段音频发出)。
    _cloud_cfg_on = resolve_cloud_asr_enabled()

    def _cloud_asr_off_reason() -> str | None:
        return cloud_asr_off_reason(cfg_enabled=_cloud_cfg_on, engine=args.engine,
                                    mode=trans["mode"], source=args.source, speed=args.speed)

    def _cloud_asr_ok() -> bool:
        return _cloud_asr_off_reason() is None

    _why_off = _cloud_asr_off_reason()
    # ⭐⭐ 2026-11-20（桌面 D1b）：定稿的本地兜底 = **草稿引擎这一段段尾就算好的转录**。
    #    草稿线程（`partial_worker`）在 `draft.finish()` 之后 `tails.put(tag, text)`，
    #    `final_worker` 按段号 `tails.handle(tag)` 取（取不到短等 ≤0.5 s）。
    #    所以这里**不加载第二份模型**（D1 曾为此多花 ~886 MB、慢 3.4 倍）。
    final = final_asr.load_final(tails, allow_cloud=_cloud_asr_ok,
                                 is_stopping=stopping.is_set,         # 收尾冲刷时云端截止更短
                                 passcode=api_key_val,                # 通行码 `cl-…` 才会用上（一人一码）
                                 # `notify` 在下面才定义; 熔断只会在开课后说话, 那时早已定义好
                                 notify=lambda m, w: notify(m, w, src="转写"))
    echo("☁ 定稿: 云端(Groq → 千问)；云端不通时用草稿引擎的段尾转录" if _why_off is None
         else f"💻 定稿: 段尾转录({_why_off})")
    _trace("final_asr")
    # ⚠️ 库路径在这里**收口**（`resolve_vault` 是唯一定义点）：`--vault` → `$OBSIDIAN_VAULT`
    #    → 上次用过的。**没有兜底目录** —— 拿不到就不写 Obsidian，绝不凭空造一个。
    #    拿到了就**记下来**：双击 `.app` 起的那条路没有 shell 环境变量，不记下次还是找不到。
    vault = resolve_vault(args.vault)
    # ⭐2（2026-10-17，链路体检）：**课上候选词池** —— 已定稿文本里反复出现、过了门的词
    #    并进翻译侧的候选池（`extra_terms`）。起点是上面那批 `corpus` 转录词。
    #    ⚠️ 课件核对（`verify`）**懒加载**：这里在启动路径上，而 `Materials.for_course`
    #       要把本课材料读一遍 —— 挪到第一次抽取时再建，别让上课启动多花那几百毫秒
    #       （`tests/test_startup_timing.py` 盯着这条线）。
    #    ⚠️ **不碰 Soniox**：它的 context 是会话开始时定的，改要重开会话（`live_terms`
    #       文件头有查证），所以这一课的词只靠 `glossary/<课号>.txt` 在**下节课**带上。
    #    ⚠️ 建不起来 / 抽不到词都**只影响术语召回**，绝不挡开课（同 `extra_terms` 那条）。
    #    ⭐ 第五道门（E2，2026-10-18）：`make_term_judge` 造的 Jev 判据（**缓存 + 后台
    #       硬截止 + 记账 + 非阻塞**）从 `judge=` 进池子 —— 只对**新候选**判、判过的不重问；
    #       判据还在飞时这一轮**不收**（`PENDING`）；没配 / 超时 / 出错都退化成"没装闸门"
    #       （词照收）。见 `make_term_judge` 的说明。
    live_pool = None
    if args.course and vault:
        try:
            import live_terms as _lt
            import note_glossary as _ng

            def _verify_factory(_c=args.course, _v=vault):
                import materials as _mt
                return _mt.Materials.for_course(_v, _c).verify

            _judge = None
            try:
                from translator import course_title as _course_title
                _judge = make_term_judge(
                    course_title=_course_title(args.glossary, args.course))
            except Exception as _e:                   # noqa: BLE001
                # ⚠️ **单算一块**：闸门没建起来（比如术语表编码坏了）只少一刀，
                #    不能让上面那个 `try` 把整个池子带走。
                print(f"⚠ 术语闸门没建起来（只少一道候选词判据）："
                      f"{type(_e).__name__}: {_e}")
            live_pool = _lt.LivePool(
                initial=extra_terms, verify_factory=_verify_factory,
                deleted=_ng.deleted_terms(args.course, glossary_txt=args.glossary),
                judge=_judge)
        except Exception as _e:                       # noqa: BLE001
            print(f"⚠ 课上候选词池没建起来（只影响术语召回）：{type(_e).__name__}: {_e}")
    if vault:
        remember_vault(vault)
    elif args.save_notes != "no":
        print("ℹ️ 没设 Obsidian 库 —— 笔记存到桌面「烤菠萝的笔记库」"
              "（想同时进 Obsidian：设 OBSIDIAN_VAULT 或用 --vault）")

    # 🎯 Jev 的重点句（2026-09-29）—— **收尾那一步**才跑，而且是 fail-soft。
    # ⚠️⚠️ **纯转录档一个模型请求都不发** —— 仓库的硬契约（`DESIGN.md:187`：
    #    「纯转录 | 一个模型请求都不发」）。所以挡在**发请求之前**。
    # ⚠️ 没配 token → 空表（= 功能关着，不是错误）。同 `polish` 的 fail-soft。
    # ⚠️ 同步跑，一节课实测约 6 秒 —— 收尾可以接受（那一步本来就在等复习层）。
    def _keypoints_for(sents):
        if args.save_notes == "no" or lang_gate.no_llm(trans.get("mode")):
            return []
        try:
            import keypoints as _kp
            return _kp.pick(sents)
        except Exception:                                     # noqa: BLE001
            return []

    # ❓ 课后讲解卡（计划 §G2）—— 同 `_keypoints_for`：收尾那一步才跑、fail-soft、
    #    纯转录档 / 没 key 一个请求都不发（writer 那边另外挡了 `cancel`）。
    def _lost_explain_for(blocks):
        if (args.save_notes == "no" or lang_gate.no_llm(trans.get("mode"))
                or not api_key_val):
            return []
        try:
            import polish
            from translator import course_term_list, course_title
            return polish.explain_lost(
                blocks, api_key_val, args.polish_model or args.cloud_model,
                course_term_list(args.glossary, args.course),
                course_title(args.glossary, args.course))
        except Exception:                                     # noqa: BLE001
            return []

    # 🩹 漏译句补译（3.9.7 第 2 项）—— 同 `_keypoints_for` / `_lost_explain_for`：
    #    收尾那一步才跑、fail-soft，且**两条都由这里挡在发请求之前**：
    #      · `cloud_tr is None` = 这节课本来就不走云端（没 key，或用户选了本地引擎）
    #        —— 为补几句中文把文本发出去是**改他的选择**，不许；
    #      · 只有**双语档**才补：纯转录档是「一个模型请求都不发」的硬契约
    #        （`DESIGN.md`），只英·校档的用户明确不要中文。
    #    ⚠️ 档位取的是**收尾那一刻**的档（课中可以切）。从双语切走再切回来的课，
    #       中间那几段的漏译句拿不到补译 —— 宁可少补，不许把别的档的句子翻出来。
    def _backfill_for(entries):
        new, st = entries, {"need": 0, "done": 0}
        # ⚠️ 课中**切过**档（只英 / 纯转录）就整节不补：那段的「只有 ASR」是用户要的，
        #    补译会破「纯转录零请求」的承诺；只看收尾那一刻的档位分不出来。
        if (args.save_notes != "no" and trans.get("mode") == "both"
                and not trans.get("ever_off") and cloud_tr is not None):
            try:
                import backfill
                from translator import course_term_list, course_title
                new, st = backfill.backfill_entries(
                    entries, api_key_val, args.polish_model or args.cloud_model,
                    course_terms=course_term_list(args.glossary, args.course),
                    domain=course_title(args.glossary, args.course))
            except Exception:                                 # noqa: BLE001
                new, st = entries, {"need": 0, "done": 0}
        if tester is not None:              # 没跑（档位不对 / 没库）也记 0/0 —— 不是"没采到"
            tester.note_block("backfill", st)
            # ⭐ 3.9.8 ③：把**真补出来的那几句**的原文也记下来（`backfill_entries` 只把补过的
            #    那几条换成新 dict，`is` 比得出来；入参一个没改）。
            try:
                tester.note_backfill_items(
                    [{"en": n.get("en") or "", "zh": n.get("zh") or ""}
                     for o, n in zip(entries, new) if n is not o])
            except Exception:                                 # noqa: BLE001
                pass
        return new, st

    # 🧭 课前回顾（2026-10-17）：收尾时把这一节的产物压成**下一节开课时**要显示的那几行。
    #    ⚠️ **额外调用的上限是 1 次**（`recap.build` 里那一次），而且：
    #      · 纯转录档 / `--save-notes no`：**一个请求都不发**（`DESIGN.md` 的硬契约，
    #        与 `_keypoints_for` / `_lost_explain_for` 同一条规矩）；
    #      · 没 key：不调模型，只存骨架（知识点那一行就没有解释）；
    #      · 失败：笔记照写（它是第九层，`close()` 里兜着）。
    def _recap_for(payload: dict) -> dict:
        import recap as _recap
        try:
            if args.save_notes == "no" or lang_gate.no_llm(trans.get("mode")):
                return {}
            data = payload if isinstance(payload, dict) else {}
            prev = _recap.load(args.course or "")
            duties = _recap.merge_duties(
                (prev or {}).get("duties"),
                _recap.duties_from_items(duty_board.items(), day=_duty_day),
                day=_duty_day)               # ⭐ 按今天过滤：过去的条目不再传给下一节

            def _chat(system, user, max_tokens):
                import llm_client
                return llm_client.chat_json(api_key_val, args.cloud_model, system,
                                            user, max_tokens=max_tokens,
                                            temperature=0.3, timeout=120.0)

            return _recap.build(
                course=data.get("course") or "", date=data.get("date") or "",
                session=data.get("session") or "",
                chapters=(data.get("chapters") or {}).get("chapters") or [],
                keypoints=data.get("keypoints") or [],
                lost=[x for x in (data.get("lost") or [])],
                duties=duties, tail=data.get("tail") or "",
                chat=(_chat if api_key_val else None))
        except Exception as e:                            # noqa: BLE001
            echo(f"⚠ 课前回顾没生成（笔记照写）：{type(e).__name__}: {str(e)[:60]}")
            return {}

    # ⚠️ raw 档判据放在**使用时刻**（同 `_keypoints_for` / 收尾清 key），不在这里冻结：
    #    档位课中可以切换，「raw 开课 → 切回双语」的课不该永久失去复习层。
    _cloud_notes = bool(api_key_val)
    writer = ObsidianWriter(vault, args.course, mode=args.save_notes,
                            api_key=(api_key_val if _cloud_notes else None),
                            model=args.cloud_model,
                            glossary_path=args.glossary,
                            polish=args.polish != "off",
                            polish_model=args.polish_model or None,
                            keypoints_fn=_keypoints_for,
                            lost_explain_fn=_lost_explain_for,
                            backfill_fn=_backfill_for,
                            recap_fn=_recap_for,
                            desk=True, open_fn=_open_note)
    notes = TermNotes()                                 # 术语通俗解析(查表)
    try:
        _VERSION_TXT = pathlib.Path(__file__).with_name("VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        _VERSION_TXT = ""
    # ⭐ 2026-11-11：轻量事件时间线（只记事件名/标量，随诊断包上传）。
    try:
        import client_events as _ce
        try:
            _ver = pathlib.Path(__file__).with_name("VERSION").read_text(
                encoding="utf-8").strip()
        except OSError:
            _ver = ""
        _ce.emit(writer.session_path, "session_start",
                 version=_ver, source=str(getattr(args, "source", "") or ""),
                 trans_mode=str(trans.get("mode") or ""),
                 test_mode=bool(getattr(args, "test_mode", False)))
    except Exception:                                 # noqa: BLE001
        pass

    # 测试模式: 采一份完整报告 + 留音频。**任何采集失败都不能影响上课** ——
    # ⭐ 开机扫**上次没收尾**的测试模式（`.pending` 标记）——
    #    ⚠️ **在 `if args.test_mode` 外面**：那节课可能是崩掉的，而这次未必开测试模式。
    #    ⚠️ 它只 glob 一个后缀、且失败全吞 —— 绝不能因为清理上一节的残局挡住这一节开课。
    try:
        import upload as _upmod
        import obsidian_writer as _owmod
        import upload_endpoint as _uemod
        # ⭐⭐⭐ **退出后留的那个 drainer 可能还在传**（3.10.x）。它写的是**同一个**
        #    队列文件，而 `UploadQueue` 的锁只在进程内 —— 两个写者同时 `_save()`
        #    会互相覆盖（把这次新排进来的条目整份抹掉）。**必须先让它退出**，
        #    再构造本进程这份共享队列。⚠️ 放在这里而不是 `_shared_upload_queue`
        #    内部：那个函数会被收尾路径调用，开机时也调一次 `stop_drainer` 就够了。
        #    ⚠️ 它永不抛；杀不掉也照常开课（只杀锁文件里那个 pid，见其 docstring）。
        _upmod.stop_drainer()
        # ⭐⚠️ **先把共享队列拿出来，交给 `recover_pending` 用**（2026-10-18 审查 D6）：
        #    它内部要是自己 `new` 一份 `UploadQueue`，两个实例各有一份 `_items` 内存副本、
        #    各一把 `_lock`，却写**同一个**队列文件 —— 那把锁保护不到跨实例的写。主线程
        #    下面那次 `pump` 与后台的 `_resume_transcode` 必须和这里**同一个实例**。
        _q = _shared_upload_queue()
        _r = _upmod.recover_pending(
            _owmod.SESSIONS,
            # ⭐ 3.10：残段**先转码再排**（后台）—— 崩溃补传也走 opus
            #    （一段 600 s：1.7 MB vs 19 MB）。转不成就原样传 wav。
            transcode=transcode_one, queue=_q)
        if _r.get("queued"):
            echo(f"📤 发现上次没收尾的测试课 {_r['found']} 节"
                 f" —— 已把已录到的部分排进上传队列（带 crash_recovered 标记）")
        # ⭐ 3.11 F：**笔记出箱** —— 后台 worker 写完笔记时落的那张票（`note-outbox/`）。
        #    这里把它的文件并进**本进程**的上传队列（worker 自己不碰队列，§12-4），
        #    然后按平时那条路发。⚠️ 只入队、不阻塞启动。
        try:
            _ob = _upmod.drain_note_outbox(queue=_q)
            if _ob.get("merged"):
                echo(f"📝 后台生成的笔记已并入上传队列（{_ob['merged']} 节）")
            if _ob.get("dropped_md"):
                # 旧票（3.11.1 及更早写的）里带笔记 `.md`，与逐字转录远端同名会覆盖它。
                echo(f"   ⚠️ {_ob['dropped_md']} 张笔记票只列了 md（会上传成 "
                     f"transcript.md 覆盖逐字转录）—— 已跳过，这节不会传笔记")
        except Exception:                                 # noqa: BLE001
            pass
        # ⭐ 3.11 F：**补笔记全部放后台** —— 两条恢复路径按 stale → pending 顺序串行。
        #    ⚠️⚠️ 2026-11-10 事故：这两条原来在**启动主线程**同步跑，补一节 1371 句的
        #    笔记卡了 394.8 s —— 用户点「开始上课」后 6.63 分钟才开始录音。
        #    ⚠️ 顺序不能变：stale 写完会同步 journal（`_publish_rebuilt_note`），
        #       pending 才会跳过；反过来会生成第二份。
        #    ⚠️ 主线程先开课；这里慢多少都不再挡 overlay / 采集。
        def _resume_notes_bg() -> None:
            try:
                _sj = resume_stale_note_jobs(_owmod.SESSIONS,
                                             log=lambda m: echo("   " + m))
                if _sj.get("found"):
                    echo(f"📝 有 {_sj['found']} 节后台笔记没跑完 —— 补生成中")
            except Exception:                             # noqa: BLE001
                pass
            _ths: list = []
            try:
                _nr = resume_pending_notes(_owmod.SESSIONS,
                                           log=lambda m: echo("   " + m),
                                           threads=_ths)
                if _nr.get("attempted"):
                    echo(f"📝 有一节课的笔记没写成 —— 后台补生成中"
                         f"（{_nr['attempted']} 节）")
            except Exception:                             # noqa: BLE001
                pass
            # ⭐ pending 路径是**起线程就返回**的；不等它们跑完就 drain，票根本还没写。
            #    等（这本身就是后台线程，不挡开课），再 drain 才真的把这次补的推出去。
            _still = False
            for _th in _ths:
                try:
                    _th.join(timeout=1200)            # 实测最坏收尾 15:49 → 留 20 min
                    _still = _still or _th.is_alive()
                except Exception:                         # noqa: BLE001
                    pass
            if _still:
                echo("   ⚠ 笔记还在补 —— 这次生成的票等下次启动再推")
            # 补出来的笔记刚写进 outbox；上面的 drain 在它们之前 —— 这里再 drain 一次
            # 并把它们推出去（仍然不阻塞开课）。
            try:
                _ob2 = _upmod.drain_note_outbox(queue=_q)
                if _ob2.get("merged") and _upmod.upload_enabled():
                    _pn2 = _q.pending
                    if _pn2:
                        threading.Thread(target=lambda: _q.pump(max_items=_pn2),
                                         daemon=True, name="cl-note-upload").start()
            except Exception:                             # noqa: BLE001
                pass

        try:
            threading.Thread(target=_resume_notes_bg, daemon=True,
                             name="cl-note-backfill").start()
        except Exception:                                 # noqa: BLE001
            pass
        # ⭐ **启动时把积压的队列推一把** —— 这才是「攒着下次发」的正主。
        #    ⚠️ 上一次收尾时那个 daemon 线程多半被进程退出杀了（实测：
        #       报告传上去了、9 MB 的音频没传完）→ 不在这里补一次，它就**永远传不完**。
        #    ⚠️ 丢后台线程，**不阻塞启动**。
        #    ⚠️⚠️ **上传关着就别推**（`CLASSLIVE_UPLOAD=0`）—— 判据/离线跑全靠它
        #       （`_upmod.upload_enabled()` 是唯一定义点，不许各写一份 env 判断）。
        # ⚠️ `_q` 就是上面交给 `recover_pending` 的那一份实例（2026-10-18 审查 D6）——
        #    同一条队列、同一把锁。
        if _q.pending and _upmod.upload_enabled():
            _pn = _q.pending
            threading.Thread(target=lambda: _q.pump(max_items=_pn), daemon=True,
                             name="cl-upload-startup").start()
            echo(f"📤 待上传 {_pn} 节 —— 后台补传中")
    except Exception:                                     # noqa: BLE001
        pass

    # TestSession 的所有 note_* 都自带 try/except(见 testmode.py)。
    tester = None
    if args.test_mode:
        # ⭐⭐ **2026-09-30 又翻了一次默认值**（作者拍板）：**测试模式下默认录**。
        #    ⚠️ 与 2026-09-28 那次**不冲突** —— 那次翻的是**正常上课**那条路的默认，
        #       而这条路（`args.test_mode` 为真）**当时还没有**。正常 `cl` 仍然不录。
        #    ⚠️ **翻了之后披露更要紧**：`cl test` 一开就录 → 得**开课前**跟同学说。
        _rec = (args.record_audio if args.record_audio is not None
                else True)
        # ⭐ 原信号快照（异常段才写）默认**跟随音频那个决定** —— 卡片的「测试模式」开关
        #    只传 `--test-mode`，不能给人加旗标；若它默认关，这一格**在真实使用里永远采不到**
        #    （实测：`cl test` 走的就是这条路）。它比 opus 更"原始"但不含**新的内容类别**
        #    （同一段音频），所以跟随 `--record-audio` 是连贯的；不想要就 `--no-record-float`。
        _rf = (args.record_float if args.record_float is not None else _rec)
        tester = TestSession(getattr(writer, "session_path", None),
                             record_audio=_rec,
                             record_float=_rf)
        echo(f"🧪 测试模式: 报告将写到 {tester.stem}.report.json")
        # ⭐ 3.9.7：机器画像（内存 / 芯片 / 草稿引擎）—— 答「有没有低内存用户」靠它。
        tester.note_block("system", system_info(draft.name, draft.reason))
        # ⭐ 3.10.1：依赖现状 —— 「补依赖没成、整节课静默退回 Groq」那次只能找人要日志。
        try:
            import update as _upd
            tester.note_block("deps", _upd.deps_diag())
        except Exception:                                 # noqa: BLE001
            pass
        # ⭐ 3.11.6：**开课前那次更新检查**的结论（面板查的、上次查的）—— 一节都没查过的
        #    机器也能看出来（`check_ok` 是 `None` 而不是 `False`）。
        #    ⚠️ 纯本地读 `~/.classlive/update-check.json`（`update.check_state`），不联网。
        try:
            import update as _upd2
            tester.note_block("update", _upd2.check_state())
        except Exception:                                 # noqa: BLE001
            pass
        # ⚠️ 提醒**放在启动时**：收尾才说就晚了，那时整节课已经录完。
        #    （2026-09-30 起测试模式下默认录 —— 见上面 `_rec` 那段。）
        if tester.record_audio:
            # 9–13MB：同一段 600 s 实测 ffmpeg 1.74 MB / soundfile 兜底 2.59 MB（×5 = 50 分钟）。
            echo("   ⚠️ 会录制**课堂音频**(分段 Opus, 约 9–13MB/50 分钟), 收尾打成一个 zip。")
            # ⚠️⚠️ **必须说"自动"**（2026-10-07）：原句是「发出去前请自己确认」——
            #    读起来像"你要手动发"，而 `start_upload`(收尾那段) 是**自动排队 + 后台就传**。
            #    披露与事实不一致，等于没披露。想关掉：`CLASSLIVE_UPLOAD=0`。
            echo("      音频与逐字转录可能含**其他同学的声音** —— 收尾会连同笔记与诊断日志"
                 "**自动上传**给作者（Cloudflare R2）。想关掉: `CLASSLIVE_UPLOAD=0`。")
        else:
            echo("   ℹ️ 只采指标, 不留常规音频（要留: 加 `--record-audio`）。")
        if tester.record_float:
            # ⚠️ 这一条**必须单独说**（2026-10-07 OCR 指出）：在
            #    `--no-record-audio --record-float` 的组合下，上面那句"不留常规音频"
            #    很容易被读成"什么都没留"，而异常段其实会写一份**未压缩的原始信号**
            #    —— 它比 opus 更"原始"，披露得说清楚，否则提示话与事实打架。
            echo("   ⚠️ 异常段（主模型空/退化）会另存一份**送进 ASR 的原始信号**"
                 "（`<会话名>.probe/*.npy`，只写本机、不上传）。")
        # ⭐⭐ 2026-12-10 边上课边传：转码工人每转好一段 opus，就并进本节课的上传条目、
        #    一条后台线程按 64 kbps 限速慢慢发（不抢 Soniox 实时流的上行；一段 2.7 MB
        #    ≈ 5.6 min < 一段 10 min，追得上产速）。收尾 `finish()` 里有界停它（≤1 s），
        #    剩下的走 `start_upload` 全速那条路。开关：`CLASSLIVE_UPLOAD_LIVE=0`。
        try:
            _lu = tester.attach_live_upload(_shared_upload_queue())
            if _lu is not None:
                echo("   📤 音频段转好就限速上传（64 kbps）"
                     " —— 想关: CLASSLIVE_UPLOAD_LIVE=0")
        except Exception:                                 # noqa: BLE001
            pass

    # ⭐ 现场采集（`livemetrics.py`）：把 drain() 那个缝上发生的事记成 JSONL。
    #    **普通上课默认关**（`CLASSLIVE_LIVE_LOG=1` 才开）；**测试模式默认开**
    #    （App 里点「测试模式」= `--test-mode`，那就是要数据；`CLASSLIVE_LIVE_LOG=0` 仍可关）。
    #    ⚠️ 它自己吞所有异常、队列有界、写盘在后台线程（见该文件头）。
    live = livemetrics.open_for(getattr(writer, "session_path", None),
                                default=bool(args.test_mode))
    if live is not None:
        echo(f"🎥 现场采集: {live.path}")
        live.event("draft_engine", name=draft.name, reason=draft.reason)
    _trace("writer_tester_live")

    # ⚠️ 元素是 `(原始假设, 上屏文本, 缓冲秒数, 转写耗时, 段号, put 时刻, 引擎, 送翻seq)`
    #    （2026-10-09 起；引擎是 R3 加的；seq 是 2026-10-21 加的，0 = 没送翻）：
    #    前缀冻结要拿"模型原始假设"跟"上屏的那份"做**同场 A/B**，两个都得留；
    #    后三个是现场采集要的（缓冲滑没滑 / 转写多久 / 归哪一段）。
    #    `drafts` 有两个产出方（`partial_worker` / Soniox `stream_draft_worker`）、`drain()` 一个消费方，
    #    改形状必须两处同改；`_pair()` 只对 8 元组负责（形状不对就当空草稿丢掉）。
    drafts: "queue.Queue[tuple]" = _WakeQueue()        # 8 元组（见上）-> 主线程
    drafts_zh: "queue.Queue" = _WakeQueue()         # 草稿译文 (seq, seg, zh) -> 主线程
    streamq: "queue.Queue[tuple]" = _WakeQueue()    # ("zh"/"en"/"final"/"terms"/"notice"/"answer"/"answer_done"/"summary"/"hint"/"replace") -> 主线程
    # ⚠️ 加新 tag **必须**在 `drain()` 加同分支 —— 它是唯一的分发点，漏改即静默丢弃。
    #    2026-09-30 起 `drain()` 末尾有一条**兜底告警**（未识别的 tag 会 echo 一行）。
    draft_view = DraftView()                            # 草稿译文的过期判据（主线程清/判；草稿线程只取 generation/记 seq）
    draft_stats = draft_view.stats                      # 丢弃/让路/出错计数(收尾打印)
    properq: "queue.Queue" = queue.Queue()              # 待查专有名词
    answerq: "queue.Queue[str]" = queue.Queue()         # 待讲解的问题(Phase 2)
    hintq: "queue.Queue[list[str]]" = queue.Queue()     # ❓ 待点拨的最近几句(只留最新一份, 见 hint_worker)
    last_draft = {"en": ""}                             # 屏上最新的英文草稿(drain 记; ❓ 点拨要带上最新半句)

    _engine_warns: dict[str, str] = {}                   # 来源 -> 当前告警(翻译 / 转写各一路)

    def notify(msg: str, warn: bool = False, src: str = "翻译") -> None:
        """引擎状态广播 -> streamq -> 主线程 drain() -> UI(悬浮窗要求主线程)。

        ⚠️ 菜单栏只有**一个**图标、两路引擎(翻译 / 定稿转写)各自降级恢复:
        一路恢复时另一路还挂着, 图标得留着 ⚠️ —— 所以按来源记账, 把「还剩哪些告警」一起发。

        ⚠️⚠️ **这里不加锁是核实过的，不是漏了**（2026-10-12 全仓审查提了这条，实测不成立）：
           它确实由两路引擎**各自线程**调用，但 `"\n".join(_engine_warns.values())`
           对 dict 视图的迭代是**一整段不放开 GIL 的 C 循环**（`str.join` 先走
           `PySequence_Fast` → 对非 list/tuple 的 iterable 再 `PySequence_List`），
           别的 Python 线程切不进去 —— 那个 `RuntimeError: dictionary changed size
           during iteration` 在这个形状下**打不到**。
           实测：64 键 · 8 线程 · 400 轮 · `sys.setswitchinterval(1e-6)`，跑三遍
           **0 次报错**（加不加上锁都一样）。所以**不要为它加锁**。
        ⚠️ 但反过来 —— **别把这个表达式改成 Python 层的
           `for k, v in _engine_warns.items()`**：那样迭代就落到字节码上了，
           上面这条结论立刻作废，那时才真的需要锁。"""
        if not src:                                      # 一次性提示(休眠唤醒 / 换设备): 不记账
            pass
        elif warn:
            _engine_warns[src] = msg
        else:
            _engine_warns.pop(src, None)
        streamq.put(("notice", (msg, warn, "\n".join(_engine_warns.values()))))

    translator = EngineRouter(cloud_tr, args.engine, notify=notify,
                              # 🧪 测试模式：翻译失败 / 降级 / 恢复进 `report.json` 的 events。
                              #    ⚠️ `tester` 为 None（测试模式关）时传 None —— EngineRouter
                              #    默认就是空 lambda，**零开销零行为**（与 Overlay 的 `note` 同规矩）。
                              #    ⚠️ 直连回调、不进 streamq：那条路要新增 tag + `drain()` 加分支
                              #    （R28 钉着），而这条数据本来就不需要主线程、不需要 UI。
                              note=(tester.note_event if tester is not None else None))
    translator.warmup()
    _trace("translator_warmup")
    _hud_note(startup_hud.TEXT_OVERLAY)

    def _reset_net() -> None:
        """休眠唤醒后丢掉两边的 HTTP 连接池(睡前的连接可能半开)。"""
        final_asr.reset_connections()
        if cloud_tr is not None:
            cloud_tr.reset_connections()

    def _on_wake_net() -> None:
        """⭐ 3.10：睡醒之后**网络那两件事**一起做：

        ① 连接池复位（`_reset_net` —— 睡前的连接可能半开）；
        ② 积压上传补推一把（`retry_pending_uploads`）—— 启动时那次补传要是
           正好睡在半路，那条条目多半已经失败/超时了，醒来立刻（有界地）重试。
        ⚠️ 跑在**上课那 2 s 保安线程**上 —— 两件事都不阻塞（②丢后台线程）。
        """
        _reset_net()
        retry_pending_uploads(reason="课上睡醒")

    def submit_question(q: str) -> None:
        """悬浮窗输入框回车回调 -> 把问题投进问答线程(Phase 2)。

        ⚠️ 这个函数是在**主线程**被 AppKit 调用的: 只能做立刻返回的事。
        这里只有一次 `queue.put`(无界队列, 不阻塞); 网络与模型全在
        answer_worker 里。echo 是既有行为, 保留它 —— 终端里留一条"我问过什么"。
        """
        echo(f"[{now()}] 🙋 {q}")
        answerq.put(q)

    def ask_about_this() -> None:
        """悬浮窗「讲一下」按钮 -> 用固定问题开一轮(与输入框共用同一条线程)。

        与 submit_question 同规矩: 主线程回调, 只做一次 queue.put —— 不许联网、
        不许 sleep、不许长持 qa_lock(主线程同时还背着音频循环与渲染)。
        """
        echo(f"[{now()}] 🙋 [讲一下] {ASK_QUESTION}")
        answerq.put(ASK_QUESTION)

    def _on_lost_pressed() -> bool:
        """悬浮窗 ❓ 的回调(AppKit 主线程): 落盘一个时间戳, 并视情况排队一次点拨。

        ⚠️ 主线程 —— 只做 list 复制 + `queue.put`, 不联网不 sleep(同 `ask_about_this`)。
        ⚠️ 纯转录 / 「只英·校」档(点拨是中文的) / 本地引擎 → 不排队、返回 False,
           悬浮窗改显示"课后笔记里能找到"; 纯转录档一个模型请求都不发(DESIGN 契约)。
        返回 True = 已排队, 悬浮窗显示"正在提炼…"。"""
        writer.mark_lost()
        if trans["mode"] != "both" or not translator.uses_cloud:
            return False
        hintq.put([t for t in (*finals[-4:], last_draft["en"]) if t])
        return True

    # ══════════════════════════════════════════════════════════════════════
    # 一些事儿（2026-10-17）—— 板子 + 决定出口 + 提醒事项
    #
    # `live_summary` 认出来的 `课务` payload 走 `_summ_emit` 那条线（worker 线程），
    # 这里把它变成「一些事儿」条目（`duty.Board`），用户点头才写提醒事项。
    # ⚠️ 三处纪律：
    #   ① `offer()` 在 **worker 线程**（`_summ_emit`），其余都在主线程；
    #     `Board` 内部一把锁，`streamq` 推给界面。
    #   ② 提醒事项走 `osascript`，**可能弹授权框**（几十秒）→ 一律在 worker 上，
    #     主线程只 `queue.put`（与 `ask_about_this` 同一条规矩）。
    #   ③ 决定**先落旁路文件**（`duty.save_decision`，在 `Board.decide` 里），
    #     再谈写提醒事项 —— 授权的几十秒里用户已经点了「记下」，那条不能等。
    # ══════════════════════════════════════════════════════════════════════
    import duty as _duty

    _duty_day = datetime.date.today()
    duty_board = _duty.Board(day=_duty_day,
                             path=_duty.sidecar_path(writer.session_path))

    def _feature(name: str, data: dict | None = None, **kw) -> None:
        """⭐ **功能使用度**（测试模式，作者 2026-10-17）：一条动作送给**两个既有出口**。

            overlay（悬浮窗那边）──┐
                                    ├─►  这里  ─►  tester.note_event（report.json 的事件流）
            main（提醒事项回执） ──┘         └─►  live.event（`.live.jsonl`，class_report 读）

        ## 三条纪律

        1. ⚠️ **普通模式什么都不做**：`tester` 为 `None`（没开 `--test-mode`）+ live 日志
           默认关 → 两个出口都没有 → **空操作**。这里**不新增任何上传、不新增任何写盘**。
        2. ⚠️⚠️ **不记任何文本内容**：字段白名单在 `feature_usage.clean()`。overlay 那边
           已经过了一道，这里是**第二道**（也管 `main` 自己报的事件）。
        3. 自己吞异常（它在 `drain()` 的回执路径上 —— 采集坏了不许影响上课）。
        """
        try:
            # overlay 按位置传 `(name, dict)`，main 自己按关键字传 —— 两种都收
            #（合并后对不上过：TypeError 被 overlay 吞掉 → 悬浮窗事件全丢，2026-10-18）
            data = {**(data or {}), **kw}
            item = feature_usage.clean(name, data)
            if item is None:
                return
            kind = feature_usage.PREFIX + item[0]
            if tester is not None:
                tester.note_event(kind, data=item[1])
            if live is not None:
                live.event(kind, **item[1])
        except Exception:                                     # noqa: BLE001
            pass

    def _duty_push() -> None:
        """把板子的当前状态推给界面（主线程之外也能调：`streamq` 是线程安全的）。"""
        try:
            streamq.put_nowait(("duty", duty_board.items()))
        except Exception:                                     # noqa: BLE001
            pass

    def _duty_decided(action: str, item: dict) -> None:
        """悬浮窗卡片的决定出口（**AppKit 主线程**，必须 O(1) 返回）。

        `action` ∈ `save / ignore / undo / type`。写盘（旁路文件）与起 worker 之外
        什么都不做 —— 提醒事项那条路要几十秒（可能弹授权框）。
        """
        rid = str((item or {}).get("id") or "")
        if not rid:
            return
        if action == "type":
            cur = duty_board.get(rid) or {}
            duty_board.decide(rid, str(cur.get("action") or "pending"),
                              type_=str(item.get("type") or ""), source="card")
            _duty_push()
            _duty_wrapup_sync()
            return
        if action in ("save", "ignore"):
            snap = duty_board.decide(
                rid, "saved" if action == "save" else "ignored",
                title=item.get("title"), date=item.get("date"),
                time_=item.get("time"), type_=item.get("type"), source="card")
            _duty_push()
            _duty_wrapup_sync()
            if action == "save" and snap is not None:
                _duty_remind(snap)
            return
        if action == "undo":
            # ⚠️ 撤销**不动** `reminders` 那一条事件：旁路文件是"发生过什么"的账，
            #    撤销只是把 action 改回 pending（卡上那句状态由 `duty.status_line`
            #    按 action 判 —— pending 时不显示，所以旧回执不会露出来）。重新「记下」
            #    会再写一次提醒事项、也再记一条回执。
            duty_board.decide(rid, "pending", source="card")
            _duty_push()
            _duty_wrapup_sync()

    def _duty_remind(snap: dict) -> None:
        """把一条「记下」写进 macOS 提醒事项 —— **worker 线程**。

        ⚠️ 失败（拒绝授权 / 超时）**不静默**：条目落 `~/.classlive/duty-backup.jsonl`，
           卡上写明原因（回执走 `("duty_result", …)`，见 `drain`）。
        """
        rid = str(snap.get("id") or "")

        def _work() -> None:
            ok, reason = True, ""
            try:
                ok, reason = _duty.write_reminder(_duty.reminder_argv(snap))
            except Exception as e:                            # noqa: BLE001
                ok, reason = False, f"{type(e).__name__}: {str(e)[:60]}"
            if not ok:
                try:
                    _duty.backup(snap, reason)
                except Exception:                             # noqa: BLE001
                    pass
            try:
                duty_board.note_reminder(rid, ok, reason)
            except Exception:                                 # noqa: BLE001
                pass
            try:
                streamq.put_nowait(("duty_result", rid, bool(ok), str(reason)))
            except Exception:                                 # noqa: BLE001
                pass
            echo(f"[{now()}] 📌 一些事儿：{snap.get('title') or rid} → "
                 + ("已记入提醒事项" if ok else f"写不进提醒事项（{reason}）"))

        threading.Thread(target=_work, daemon=True, name="duty-remind").start()

    def _duty_wrapup_sync() -> None:
        """收尾汇总卡开着时**当场**把决定送回去。

        ⚠️ 必需：`ui.duty_wrapup()` 是**主线程阻塞 + 自己 pump** 的（那几十秒里
           `drain()` 不跑），所以只靠 `streamq` 那一条路卡片不会更新 ——
           `duty_wrapup_sync` 是直的（它自己把重画排到下一帧，见 `_card_defer`）。
        """
        fn = getattr(ui, "duty_wrapup_sync", None)
        if callable(fn):
            try:
                fn(duty_board.items())
            except Exception:                                 # noqa: BLE001
                pass

    def _duty_stats() -> dict:
        try:
            return duty_board.stats()
        except Exception:                                     # noqa: BLE001
            return {}

    def _on_translate_mode(mode):
        trans.update(mode=mode, ever_off=trans.get("ever_off") or mode != "both")

    # ⭐ 2026-11-30 合盖策略（`lid_policy`）：overlay 转来的 sleep / wake 在这里记，
    #    主循环里醒来睡够 90 s 就弹「还在上课吗？」，60 s 不答 = 下课。
    import lid_policy
    lid = lid_policy.LidWatch()
    _lid_ask: dict = {"h": None, "away": 0.0}

    def _on_power(name: str) -> None:
        lid.note(name)
        # ⭐ 合盖就暂停 Soniox（不连、不领 key = 不花钱）；醒来睡得短直接恢复，
        #    睡够 90 s 等卡上的答案（`_lid_answer`：继续 → 恢复；下课 → 收尾，一秒都不再连）。
        try:
            if name == "system_sleep":
                gate.pause()
            elif name == "system_wake" and not lid.pending():
                gate.resume()
        except NameError:                                 # `gate` 还没建（开课前的残余通知）
            pass
        if tester is not None:
            tester.note_event(name)

    ui = TerminalUI() if args.ui == "terminal" else _load_overlay(
        on_quit=stopping.set,
        # ❓ 要的是**按下那一刻** —— 所以它不设标志位, 直接落盘一个时间戳。
        # ⚠️ 这里带上 `writer` 是刻意的: `mark_lost()` 只做"拼一行 + 写 + flush",
        #    全是主线程能扛的量; 而且它就是 `writer` 自己的方法, 不像从前那个 ⭐
        #    那样要绕一圈到 `drain()` 里去补标志位。
        #    （⭐ 已于 2026-09-29 并进 ❓ —— 两个按钮记的是同一件事。）
        on_lost=_on_lost_pressed,
        on_translate=_on_translate_mode,
        on_submit=submit_question,
        on_ask=ask_about_this,
        # late binding: start_new_topic 定义在下面的问答状态块里, 这里只是把回调
        # 装上(按钮到点名前一定已经定义好了)。
        on_new_topic=lambda: start_new_topic(),
        # ⭐ 一些事儿：卡片上的决定（记下 / 忽略 / 撤销 / 改类型）唯一出口。
        #    ⚠️ AppKit 主线程回调 —— 实现见 `_duty_decided`（只落盘 + 起 worker，立刻返回）。
        on_duty=_duty_decided,
        # ⭐ 功能使用度（测试模式）：卡片出现 / 记下 / 忽略 / 下一条 / 改字段 / 收尾 /
        #    课前回顾那几条线的**动作**（**绝不带文本内容**）。
        #    ⚠️ 与 `note`（UI 使用度计数）分工不同：这个带字段（类型 / 来源 / 秒数）。
        #    ⚠️ 两个出口**都没有**时传 `None`（没开测试模式 + live 日志关着）——
        #       `Overlay` 那边第一件事就是早退，普通模式**零开销零行为**（同 `on_vis`）。
        on_feature=(_feature if (tester is not None or live is not None) else None),
        # ⭐ 采集面 ⑦：UI 使用度。⚠️ `tester` 是 `None` 时传 `None`（不是传个假
        #    回调）—— `Overlay` 那边默认就是空 lambda，**零开销零行为**。
        note=(tester.note_ui if tester is not None else None),
        # ⭐ 3.9.8 ①④⑤：四个采集钩子。全部**默认 `None`**（`Overlay` 用 `is not None`
        #    守门）—— 不开测试模式 = 一个字节都不动、一次调用都没有。
        #    ① 可见性变化 → 能耗分桶（`on_vis`）+ pump 实际等待时长（`on_wait`）
        #    ④ 系统 / 屏幕睡眠唤醒 → `events`
        #    ⑤ 视图采样（1 Hz）→ 可见行数 / 档位行数 / 面板宽
        on_vis=(tester.on_vis if tester is not None else None),
        on_wait=(tester.add_wait if tester is not None else None),
        on_view=(tester.note_view if tester is not None else None),
        on_power_event=_on_power,
    )
    # ⭐ 2026-11-30 设置窗第二批：字幕窗的默认值（保持在最前 / 开课档位）。课上切的不回写。
    _apply_ui_prefs(ui, _on_translate_mode)
    # ⭐ 3.9.7 省电：新数据到达要**立刻**叫醒主循环（它在空闲档让步 0.1 s、不可见档 0.25 s）。
    #    终端 UI 的 `wake()` 是空实现 —— 装了也只是一次空调用，零行为、零开销。
    _wake = getattr(ui, "wake", None)
    if callable(_wake):
        for _q in (streamq, drafts, drafts_zh):
            try:
                _q.set_waker(_wake)
            except Exception:                             # noqa: BLE001
                pass
    # ⭐ 3.9.8 ②：`streamq` 每条 item 从 put 到 drain 的停留时间（唤醒延迟）。
    #    ⚠️ 只在测试模式装（`tester` 为 None 时**连 deque 都不建**，行为与开销逐字相同）。
    #    `set_stats` 只装在 `streamq` 上 —— `drafts`/`drafts_zh` 的停留时间不是这一格问的。
    if tester is not None:
        try:
            streamq.set_stats(tester.note_streamq_dwell)
        except Exception:                                 # noqa: BLE001
            pass
    _tp["overlay"] = time.monotonic()
    _trace("overlay")
    if hud is not None:
        hud.close()
    try:
        _st = startup_timing(_tp, _t_wall0, _t_click)
        echo("⏱ " + _st["line"])
        live.event("startup", **_st["fields"])
    except Exception:                              # noqa: BLE001
        pass
    # 终端模式拿不到悬浮窗，退化成字符框（两种模式都要能看到）
    # ⚠️ 判据同上（`drives_appkit`，不是 `args.ui`）：overlay 载入失败会静默回退
    #    终端 UI，那时 `args.ui` 仍是 "overlay" → 字符框不打印、真悬浮窗又不存在
    #    → **更新卡片整个消失**。（2026-09-28 OCR 审计发现）
    if not getattr(ui, "drives_appkit", False) and whatsnew:
        _print_whatsnew_box(**whatsnew)

    # ⭐ 一些事儿 / 课前回顾（2026-10-17）：把「这节课是谁」与**上一节的回顾**给界面。
    #    ⚠️ 回顾**不调模型**（上节课收尾时已经生成并存下）—— 读本地文件、立刻显示。
    #    📄「今天可能讲什么」要看**今天**新传的课件，那份要抽文本 → 丢 worker、
    #    晚 1–2 秒补进来（`("recap_more", …)`），不许挡开课（启动线上有计时判据）。
    try:
        _set_sess = getattr(ui, "set_session", None)
        if callable(_set_sess):
            _set_sess(course=args.course or "", day=_duty_day)
        if args.course:
            import recap as _recap
            _prev = _recap.load(args.course)
            if _prev:
                streamq.put(("recap", _prev, args.course, _duty_day))
                _duty_push()                       # 小卡也一起亮（板子可能已从旁路回放）

                def _today_work(_c=args.course, _d=_prev) -> None:
                    try:
                        extra = _recap.today_extra(_c, _d)
                    except Exception:                 # noqa: BLE001
                        extra = {}
                    if extra:
                        try:
                            streamq.put_nowait(("recap_more", extra))
                        except Exception:             # noqa: BLE001
                            pass

                threading.Thread(target=_today_work, daemon=True,
                                 name="recap-today").start()
    except Exception as e:                                # noqa: BLE001
        echo(f"⚠ 课前回顾没显示（课堂不受影响）：{type(e).__name__}: {str(e)[:60]}")

    seen_proper: collections.Counter = collections.Counter()   # 出现次数(≥2 才查)
    queried_proper: set = set()                         # 已发起过查询的(防重复请求)
    finals: list[str] = []                              # 已定稿(修正后), 作 LLM 上下文
    latest = _Latest()
    finalq: "queue.Queue" = queue.Queue()
    _QUIT = object()
    busy = {"on": False}          # 定稿线程正在处理一句(ASR+LLM), 冲刷等待要等它归零

    # ---- Soniox 实时识别（`stream_asr.py`）----
    # 能连上就用它出草稿 / 定稿；连不上（或压根没建）→ 本地流水线照旧，一个字节都不变。
    # ⚠️ 判据全在 `stream_gate.start_ok()`（单测钉着）；这里只负责「建 / 不建」。
    sealedq: "queue.Queue" = queue.Queue()      # `on_sealed` 只往这里入队（Soniox 收线程）
    _wake_fw = threading.Event()                # 叫醒 `final_worker`：sealedq / finalq 有货
    stream = None
    _sem = None                                 # 语意封口（`stream` 建好后才起，见下）
    if stream_gate.start_ok(passcode=api_key_val, cloud_ok=_cloud_asr_ok()):
        try:
            import stream_asr
            from translator import (course_term_list, course_title, load_terms,
                                    merge_terms)

            def _sealed_in(s, _q=sealedq, _ev=_wake_fw):
                # ⚠️ 这是 Soniox **后台收线程**在调：只许入队 + 叫醒，绝不碰 `_emit`/UI。
                _q.put(s)
                _ev.set()

            # ⭐ 多地区路由（`region_route`）：开课前的地区真测（后台线程、总预算 3 s、**绝不阻塞**）
            #    + 同网络 24 h 缓存 —— 本节的 `region=` 只可能来自缓存（本次探测等不起，见那个文件头）。
            #    `on_done` 恰好一次：报告块（测试模式）与 live 事件（`CLASSLIVE_LIVE_LOG=1`）。
            region = ""
            try:
                import region_route

                def _probe_done(snap, _live=live, _tester=tester):
                    if _live is not None:
                        _live.event("region_probe", **snap)
                    if _tester is not None:
                        _tester.note_block("region_probe", snap)

                _router = region_route.Router(passcode=api_key_val, endpoint=stream_asr.endpoint())
                _router.start(on_done=_probe_done)
                region = _router.region
            except Exception as e:                             # noqa: BLE001
                echo(f"⚠ 地区探测起不来（本节走 Worker 默认地区）：{type(e).__name__}: {e}")

            # ⭐ terms = 本课表（prep 排名序）**在前** + 公共表在后 —— 顺序就是优先级，
            #    超量时先保本课词。公共表从前**从来没发给 Soniox**（glossary.txt 开头
            #    自己写着「5 个课号发音极近…必须全列，否则必然听混」）。
            #    ⚠️ 平时只取前 `stream_asr.TERMS_MAX`（100）条：官方没写 context 大小
            #    对延迟的影响，上限（9000 字符）只兜底 —— 先小后大，用真课数据调。
            _terms = merge_terms(course_term_list(args.glossary, args.course),
                                 load_terms(args.glossary, None))
            stream = stream_asr.StreamASR(
                passcode=api_key_val,
                terms=_terms,
                general=course_title(args.glossary, args.course),
                on_sealed=_sealed_in,
                # ⭐ 3.11 端点换行：Soniox 语义端点（`<end>`）→ 悬浮窗定下一句另不另起一行；
                #    先于下一句的草稿到（同一条 Soniox 流里 `<end>` 排在下一句的词前面）。
                on_endpoint=lambda b: streamq.put(("ep", bool(b))),
                region=region,
                # ⭐ 2026-12-02 说话人分离默认关（设置窗改默认；菜单栏课上切，见 `stream_asr.DIARIZE`）
                diarize=_diarize_default())
            _bind = getattr(ui, "bind_diarize", None)
            if callable(_bind):
                try:
                    _bind(stream.set_diarize, stream.diarize())
                except Exception:                              # noqa: BLE001
                    pass
            # ⚠️ 截了多少条**不许静默**（进 context 的与没进的都要在启动行上看得见）。
            _m = stream.metrics()
            _cut = "" if not _m["terms_dropped"] else f"（截 {_m['terms_dropped']} 条）"
            echo(f"🎧 实时识别: Soniox（连不上会自动退回本地）· 术语 {_m['terms_n']} 条{_cut}")
            # ⭐ 语意封口（`semantic_seal.py`）：Soniox 标点崩塌、一大段没有标点时，按「一个意思讲完」封口。
            #    平时（有标点）一次都不介入、不调模型；`CLASSLIVE_SEMANTIC_SEAL=0` 关。
            if os.environ.get("CLASSLIVE_SEMANTIC_SEAL", "1") != "0":
                try:
                    import semantic_seal
                    _sem = semantic_seal.SemanticSealer(
                        stream, semantic_seal.llm_decide(api_key_val, args.cloud_model),
                        on_seal=lambda _i, _live=live: (_live.event("semantic_seal", **_i)
                                                        if _live is not None else None))
                    _sem.start()
                except Exception as e:                         # noqa: BLE001
                    echo(f"⚠ 语意封口起不来（只影响没有标点的长段）：{type(e).__name__}: {e}")
        except Exception as e:                                 # noqa: BLE001
            echo(f"⚠ 实时识别起不来，本节课走本地：{type(e).__name__}: {e}")
            stream = None
    gate = stream_gate.StreamGate(stream, sr=SR)
    # ⭐ 3.11 E：把「哪一层活着」挂进心跳 —— 每次心跳现取，不额外起线程。
    #    ⚠️ `src` 这时还没建（在音频循环那边），所以用一个可变表，循环里更新。
    _layers: dict = {"capture": False, "stream": False}
    if TEL_CTX:
        def _layer_states() -> dict:
            out = {"capture": bool(_layers.get("capture")),
                   "stream": bool(stream is not None and stream.alive()),
                   "stream_fell_back": bool(gate.fell_back)}
            try:
                out["live_summary"] = bool(summ is not None)
                out["asr_mode"] = str(trans.get("mode") or "")
                out["silence_s"] = round(float(_layers.get("silence_s") or 0.0), 0)
            except Exception:                       # noqa: BLE001
                pass
            return out
        TEL_CTX["state"] = _layer_states
    # 暗号「菠萝丁」（悬浮窗输入行 / 上课中开的面板搜索框）→ 只换识别模型，其余照旧
    import hidden_switch
    hidden_switch.register(gate.force_local)
    # Soniox 逐句封口会把 "Okay?" 单独封成一句 -> 屏上并进上一行（`caption_flow.is_tail`）
    _tail = {"on": gate.on and callable(getattr(ui, "set_tail_merge", None))}
    if _tail["on"]:
        ui.set_tail_merge(True)

    # ---- 问答线程状态(Phase 2) ----
    # 一节课一条线程: 一个**冻结的转录快照** + 一个只追加的 turns 列表。
    # ⚠️ 转录快照必须是 `list(finals)` 的拷贝: finals 由定稿线程持续 append,
    #    持活引用 = 快照会边问边变, 消息前缀不再稳定(缓存全废)。
    # consumed = 已经附进历史的 finals 条数; 之后的追问只补新增的那一段。
    qa_lock = threading.Lock()
    qa = {"history": [], "consumed": 0, "gen": 0}

    def start_new_topic() -> None:
        """清空问答线程(Phase 3 的「字幕」按钮)。下次提问会重新冻结转录底座 ——
        底座仍是"这节课到此刻为止", 只是不再背着上一个话题的问答历史。"""
        with qa_lock:
            qa["history"].clear()
            qa["consumed"] = 0
            qa["gen"] += 1                     # 在途的那一轮回来时会被丢弃

    # ---- 段号（"这是这一段音频"的**身份**）----
    # ⚠️⚠️ **它归 `main`，不归 `livemetrics`**（2026-10-09 审查指出）：段号是**流水线的
    #    身份**，不该由"开没开日志"决定 —— 长在日志器里的话，日志一关整条流水线的
    #    段号恒为 0。日志器只是个 sink（`live.segment_end(k)` 只记一行）。
    # ⚠️ 它必须在 **`Segmenter` 的 `on_utterance_end`（音频真正结束那一刻）** 递增，
    #    **不能**挂到定稿上屏 —— 那条路要先跑 ASR + LLM，晚 2–4 秒，
    #    新段前几份草稿会带着上一段的号（实测把 `草稿→定稿` 从 10.7% 顶到 65%）。
    seg_gen = {"n": 0}
    #: ⭐ 第 3 项：`seg -> 那一段音频结束的时刻`（`time.monotonic()`）。`seg_to_zh_ms`
    #: 的起点 —— 用户真正等的时间从那**一段讲完**算起（定稿 ASR + 断句 + 排队都在里面）。
    #: ⚠️ 在 `_open_segment()` 里写（音频线程）、在 `_emit()` 里读（定稿线程）：每段的
    #:    键只写一次，之后只读 —— GIL 下够用，且它是纯数字、没有顺序语义。
    seg_ended_at: dict[int, float] = {}
    #: ⭐ 第 4 项（跨段半句合并）：`seg -> 那一段的音频时长（秒）`。段的时间轴只有
    #: 「结束时刻 + 时长」两个量，音频间隔 gap = (结束_j − 时长_j) − 结束_i
    #: （与 design.md §3 / `prosody/p1.py:202` 同式）。在 `_utterance_end` 写、`drain` 读。
    seg_dur: dict[int, float] = {}
    #: ⭐ 第 4 项：`seg -> 这一段 ASR 原文有没有句末标点`（口径与 `testmode.note_segment`
    #: 的 `end_punct` **逐字相同**）。定稿线程写、`drain` 读（GIL 够用：每段只写一次）。
    seg_end_punct: dict[int, bool] = {}

    def _open_segment() -> int:
        """音频结束那一刻调：返回刚结束那一段的编号，并把"当前段"推进到下一段。"""
        k = seg_gen["n"]
        # Soniox 每封一句就占一个新号（`gate.seg_of`）-> 本地段号跟着跳过去，只增不减；
        # 没建流时 `draft_seg` 原样返回 = 改前的 `k + 1`
        seg_gen["n"] = gate.draft_seg(k + 1)
        gate.mark()                      # Soniox 那边同一刻开新段（段号对齐，见 stream_gate）
        seg_ended_at[k] = time.monotonic()
        if live is not None:
            live.segment_end(k)
        return k

    # ---- 草稿线程 ----
    # 每定稿一句 +1; 草稿线程据此重置节流(见 partial_worker 里的说明)。
    final_gen = {"n": 0}
    #: ⭐ 这节课的定稿**用过云端**吗 —— 只在本进程里数，不落盘、不影响任何判定。
    #: （原来给 `whisper_card` 用，那张卡 2026-11-20 已删；留着当统计口径。）
    cloud_final = {"used": False}
    #: ⭐ 3.9.7 省电：窗口**不可见**期间跳过的草稿份数（收尾进测试模式 ui 块
    #: `draft_skipped_hidden` / `draft_zh_skipped_hidden`）。`zh` 那一格由草稿译文
    #: 线程的 `paused` 回调自增（同一条纪律：只说数字，不动文本）。
    draft_skipped = {"n": 0, "zh": 0}

    def _ui_invisible() -> bool:
        """窗口此刻不可见吗（收起 / 完全被遮挡 / 屏幕睡眠）。

        ⚠️ 只读 UI 对象一个 bool（`pump` 每轮现算）。终端 UI / 替身没有 `visible`
           → `getattr` 默认 `True` → **恒不可见为假**（不曾存在悬浮窗，就没有"不可见"）。
        """
        try:
            return not bool(getattr(ui, "visible", True))
        except Exception:                                    # noqa: BLE001
            return False

    def partial_worker():
        last_tr = 0.0
        last_len = 0
        last_gen = 0
        # 草稿显示层的前缀冻结（draft_stable.py）。**默认关**：
        # CLASSLIVE_DRAFT_HOLDBACK=2 打开（数字 = 灰尾词数）。量具数字见 docs/RESEARCH-stream-eval.md。
        # 只影响**上屏的草稿文本**；送去翻译的仍是最新的原始假设。
        _hb = os.environ.get("CLASSLIVE_DRAFT_HOLDBACK", "").strip()
        stab = None
        if _hb.isdigit():
            from draft_stable import DraftStabilizer
            stab = DraftStabilizer(int(_hb))
        stab_gen = 0
        draft_policy_name = os.environ.get("CLASSLIVE_DRAFT_TRIGGER", "novel").strip() or "novel"
        if draft_policy_name not in ("legacy", "clause", "novel"):
            draft_policy_name = "novel"
        draft_seq = 0                         # 送翻序号(drain() 丢弃比已显示的更旧的译文)
        last_sent = ""                        # 上次送翻的草稿原文（未剥悬挂词；给 novel 数新词）
        prev_text = ""                        # 上一次的草稿原文（`draft_policy` 自己派生 append_only）
        last_eng = draft.name                 # 引擎变了（熔断）→ 出声一次 + 记一笔
        _draft_hidden = False                 # 上一轮是不是「因为窗口不可见」跳过的
        _skip_seg = None                      # 恢复后要跳过的那一段（它的草稿流已被 reset）
        while running.is_set() and not latest.stopped:
            buf = latest.take()               # ⚠️ 阻塞等（3.9.7 省电）—— 停机靠 `latest.stop()`
            if latest.stopped:
                break
            _end = latest.take_end()
            if _ui_invisible():
                # ⭐ 3.9.7 省电：窗口不可见 → **停草稿识别**（Nemotron 推理）。
                #    定稿转写 / 翻译 / 落盘**一条都不许少**（它们不走这条路）。
                #    ⚠️ 恢复后从**下一个段**重开 —— 见下面 `_skip_seg` 那一段。
                if (buf is not None and len(buf)) or _end is not None:
                    draft_skipped["n"] += 1
                _draft_hidden = True
                continue
            if _draft_hidden:
                # 刚恢复可见：先把进行中那一段的流状态丢掉（`DraftEngine.reset`），
                # 再从**下一个段**重新开始出草稿 —— 别把隐藏期间积压的那半段缓冲接着喂。
                _draft_hidden = False
                try:
                    draft.reset()
                except Exception:                            # noqa: BLE001
                    pass
                # ⚠️ 这里**不**读 `seg_gen["n"]`（`tests/test_draft_engine.py` 的
                #    「段号只有一个来源」钉着）；段号只从这份缓冲自己的 tag 拿。
                _tt = latest.taken_tag
                _skip_seg = _tt if (buf is not None and len(buf) and _tt is not None) else None
            if _end is not None:
                # ⭐ 段尾收一次（3.9.4，`draft_engine.NemotronDrafter.finish`）：前瞻里那截解出来，
                #    草稿不再"少最后几个词等定稿来补"。**排在下面「定稿在排队就让开」之前**——
                #    段尾那一刻 finalq 里正好躺着这一段，让开就等于永远不收。
                _t_end = time.monotonic()
                t = draft.finish(*_end)
                # ⭐⭐ D1b：**先交接给定稿线程**，再管屏上要不要重放一遍。
                #    定稿那侧（`final_worker`）按段号取；取不到就短等 ≤0.5 s，
                #    还没有 = 这一段没有本地兜底（照实告警，不假装）。
                #    ⚠️ 放在去重判据**之前**：下面那条 `continue` 只是"屏上不用再放一遍"，
                #       而定稿仍然**要**这份文本（云端失败时它就是这一段的定稿）。
                tails.put(_end[1], t)
                # 收尾解出来的和这一段上一份草稿**一字不差**（尾词早就解全了，10-12 回放约 2/15 段）
                # → 屏上不用再放一遍，也不用再花一次草稿翻译。
                if t and not (_end[1] == last_gen and t == prev_text):
                    _eseg = _end[1]
                    prev_text = t
                    _dseq = 0
                    if trans["mode"] == "both":
                        draft_seq += 1
                        _dseq = draft_seq
                    drafts.put((t, stab.update(t) if stab is not None else t, len(_end[0]) / SR,
                                time.monotonic() - _t_end, _eseg, _t_end, draft.name, _dseq))
                    if _dseq:
                        draft_tr.submit(_dseq, _eseg, strip_dangling(t),
                                        gen=draft_view.generation())
            if buf is None or len(buf) == 0:
                continue
            _t_put = latest.taken_t                  # 这份缓冲被交出来的时刻（量 `lag_s` 用）
            # put 那一刻的段号 = 这份缓冲真正所属的段。⚠️ 别在这里读 `seg_gen["n"]`：
            # 到这儿下一段可能已经开始了（「分组键取自晚到信号」那类坑）。
            _tag = latest.taken_tag
            _seg = _tag if _tag is not None else seg_gen["n"]
            # ⭐ 3.9.7：恢复可见后**跳过进行中的那一段**，从下一个段重新开始出草稿
            #    （那一段的流状态已被 `draft.reset()` 丢掉；接着喂 = 喂半截）。
            if _skip_seg is not None:
                if _seg == _skip_seg:
                    continue
                _skip_seg = None                 # 新段到了 → 恢复正常
            # 定稿与草稿**不共用模型**（草稿 = `draft_engine` 那条流；定稿 = 云端，或
            # 云端不通时读的是 `tails` 里已算好的文本），所以草稿这一轮**不必给
            # 定稿让路**：让开只会把段尾那一刻 `Segmenter` 给新段的那份缓冲（硬切挪回的
            # 3–6 s）白白丢掉 —— 实测新段第一份草稿因此晚到 ~2 s。
            # （原来的 `if draft.name == "parakeet" and not finalq.empty(): continue`
            #   随 Parakeet 一起删了，2026-11-20。）
            try:
                _t_draft = time.monotonic()
                t, _eng = draft.transcribe(buf, _seg)      # 永不抛；熔断后这一份就是空的（无草稿）
                _dt_draft = time.monotonic() - _t_draft
                if _eng != last_eng:
                    last_eng = _eng
                    if draft.fallback_reason:
                        echo(f"⚠ 本节实时草稿已停用（英文定稿照常）：{draft.fallback_reason}")
                        if live is not None:
                            live.event("draft_engine_fallback", reason=draft.fallback_reason)
                if not t:
                    continue
                _shown = t
                if stab is not None:
                    if final_gen["n"] != stab_gen:           # 定稿到了 → 冻结前缀作废
                        stab_gen = final_gen["n"]
                        stab.reset()
                    _shown = stab.update(t)
                # ⚠️ `buf_s`/`compute_s`/`seg` 要一路带到 `drain()` —— 现场采集那份
                #    `<会话>.live.jsonl` 靠 `buf_s` 判"这份草稿的缓冲窗口滑了没有"
                #    （滑了的那批**不许**进回改统计，否则长句会把回改率虚高一大截，
                #     离线量具就是栽在这上面，见 scripts/stream_eval.py 的 `sliding`）；
                #    `seg` = 本段草稿所属的段号（`seg_gen`，见上面那一段说明）；
                #    `_t_put` = 缓冲交出的时刻 → `drain()` 用它算上屏延迟 `lag_s`。
                # 新句子开始 -> 重置草稿节流。**必须重置**: last_len 是**上一句**
                # 收尾时的词数, 新句若更短(如 20 词 vs 30 词), "新增 ≥6 词"永远
                # 不成立 -> 整句拿不到即时中文("首字中文 ~3s"特性静默失效)。
                # ⚠️ 比较段号（草稿所属的音频段），不是 `final_gen`：后者要等上一段
                #    定稿上屏才变（晚 2–4s；进 carry 时根本不变），会在新段讲到一半时清零节流。
                # ⚠️ 用 `_seg`（put 时刻），别现读 `seg_gen`：段号在本函数里**只有一个来源**
                #    （`tests/test_draft_engine.py` Wiring 钉着）。
                if _seg != last_gen:
                    last_gen = _seg
                    last_tr, last_len, last_sent = 0.0, 0, ""
                # 草稿译文: 距上次 ≥2.5s 且新增 ≥6 词才送(避免刷爆 LLM)
                now = time.monotonic()
                # 判据在 draft_policy.py（legacy = 原来的「≥2.5s 且新增 ≥6 词」，逐字等价，测试钉着）。
                # CLASSLIVE_DRAFT_TRIGGER=clause 才换成「落在从句边界/前缀稳定才送」—— 默认不换。
                # ⚠️ 派生量（`append_only`）**归 draft_policy 自己算**（2026-10-09 收口）：
                #    原来这里手搓一份、离线模拟里又用 `stream_metrics.normalize` 写一份，
                #    两份不等价 → 离线模拟预测的不是生产这条路。而且 legacy 档（默认）
                #    本来是白算的。
                _nw = len(t.split())              # 切一次就够（这行原来切了两遍）
                _ok = trans["mode"] == "both" and draft_policy.should_translate(
                    draft_policy_name, now=now, last_tr=last_tr, n_words=_nw,
                    last_len=last_len, text=t, prev_text=prev_text,
                    sent_text=last_sent)
                prev_text = t
                _dseq = 0
                if _ok:
                    last_tr, last_len, last_sent = now, _nw, t
                    # (seq, seg, text): seg 与 drafts 元组里那个段号同源 → drain() 据此丢过期译文
                    draft_seq += 1
                    _dseq = draft_seq
                drafts.put((t, _shown, len(buf) / SR, _dt_draft, _seg, _t_put, _eng, _dseq))
                if _dseq:
                    draft_tr.submit(_dseq, _seg, strip_dangling(t),
                                    gen=draft_view.generation())   # 送翻前削掉结尾悬挂词（上屏/记录仍用原文）
            except Exception as e:                       # noqa: BLE001
                echo(f"⚠ 草稿转写失败: {e}")

    # ---- 定稿线程(ASR + 语义缝合 + 断句 + 逐句流式 LLM) ----
    # 优先级: 定稿 > 草稿译文。carry 挂起超 CARRY_MAX_S 或词数超限 → 强制送出,
    # 绝不让"等句子闭合"把翻译无限期阻塞(否则会出现 20s+ 才吐中文)。
    # ⚠️ 5.0 → 3.0（2026-10-14）：4 节真课的 `report.json` 离线回放 —— 90 次挂起里下一段定稿
    #    5 s 内到的只有 19 次（中位要 10–11 s 才到），其余 71 次白等满时长；3 s 仍接住 13/19，
    #    每次白等少 2 s。作者：改短，但保留（对别的用户可能有用）。
    CARRY_MAX_S = 3.0
    CARRY_MAX_WORDS = 25
    carry = {"text": "", "since": 0.0, "seg": 0}
    #: ⭐ 3.9.8 ⑥：定稿翻译的「距上一次结束多久」（`idle_before_ms`）FIFO —— 与带 `lat`
    #:    的 `("final", …)` **一一对应**。`_emit` 在定稿线程 append、`drain()` 在主线程
    #:    取；append 排在 `streamq.put` **之前**，单产单消，顺序恒等。
    #:    `_tr_last["end"]` = 上一次定稿翻译调用**结束**的时刻（第一次 `None`）。
    _tr_idle: "collections.deque" = collections.deque()
    _tr_last = {"end": None}

    #: 上一句定稿的字母（`""` = 主讲 / 没开分离）—— 换人时不让悬浮窗把两句并成一行。
    _spk_last = {"lbl": ""}

    def _emit(text: str, seg: int | None = None, max_words: int = 25,
              seg_t0: float | None = None, speaker: tuple[str, str] = ("", "")) -> None:
        # ⭐ `speaker` = `(Soniox 原始编号, 屏上字母)` 二元组；不给 = 没开分离。
        #    为什么是二元组：原始编号进 `.live.jsonl`（课后对真值）、字母进界面（屏上），
        #    两者不可互相推导（主讲拿 `""` 但编号仍在）。
        #    ⚠️ `split_sentences` 切出的每一小句带同一个二元组 —— 一句封口内部不换人
        #       （`stream_asr` 已在换人处劈开），所以不必逐小句重算。
        # ⭐ `seg` = 这段文本属于哪一段缓冲（`livemetrics` 的分组键；一段 VAD → N 句定稿，
        #    **不是 1:1**）。定稿那条路由 `finalq` 带过来（**音频结束那一刻**定的）；
        #    carry 兜底那条路没得带，取当前段。
        if seg is None:
            seg = seg_gen["n"]
        # R25: 收尾等了 15 s 放弃后(`running.clear()`), 还卡在转写里的 `final_worker` 回来会
        #    对一句**已经被放弃**的话继续调翻译 API。云端定稿最长 6 s 让这个窗口比以前大。
        #    ⚠️ 正常收尾不受影响: `running` 要到冲刷真正结束才清, `_force_emit_carry()` 也在那之前。
        #    (`_emit` 本身不碰 writer —— 落盘只走 `drain()`, 而它在放弃后不再被调用。)
        if not running.is_set():
            return
        final_gen["n"] += 1                      # 通知草稿线程: 重置节流
        _raw_spk, _lbl = speaker
        for sent in split_sentences(text, max_words=max_words):
            # ⭐ S3：先告诉界面「这一句是谁说的」—— 流式期悬浮窗就知道，不用等定稿。
            #    只放字母（原始编号是量具用的，界面不关心）。
            streamq.put(("speaker", _lbl))
            if lang_gate.no_llm(trans["mode"]):
                # 纯转录（`raw`）/ 中文课只转录（`zh`）: 一个 LLM 请求都不发。ASR 原样上屏、原样落盘。
                # 这是给"不需要翻译、也不想联 API"的场景 —— 离线、零成本、零首字延迟。
                # ⚠️ `zh` 与 `raw` 在这里**完全同形**（拍板 6: 不另开一格）：中文课的原文
                #    本身就是中文，没有矫正可流式、也不需要译文。
                # ⚠️ 与下面两档的关键差别: 不产出 `en` 流(没有矫正可流式), 直接给
                #    ("final", "", "", sent), 让 en 走 final 那一趟。
                finals.append(sent)
                streamq.put(("final", "", "", sent, seg, None, None, speaker))
                continue
            if trans["mode"] == "en":
                # 只矫正英文: 中文不出, 但 ASR 错听照修(仍要联模型)。
                # 失败则回退原始 ASR —— 与翻译路径同规矩, 绝不因模型问题丢转录。
                TR_STATS["requests"] = int(TR_STATS.get("requests") or 0) + 1   # 调试通道计数
                try:
                    fixed = translator.fix_stream(
                        sent, finals,
                        on_en=lambda d: streamq.put(("en", d, seg)))
                except Exception as e:              # noqa: BLE001
                    echo(f"⚠ 英文矫正失败({str(e)[:50]}); 保留原始转录")
                    fixed = ""
                finals.append(fixed or sent)
                streamq.put(("final", fixed, "", sent, seg, None, None, speaker))
                continue
            # 翻译失败也要保住转录: LLM 挂了不代表这节课没听到东西。
            # 先把 ASR 原句交给悬浮窗当英文行的占位：模型先吐 ZH 后吐 EN，不占位的话
            # 中文打字的那段时间里上面那行英文是空的。修正版到 `final` 时整句换上。
            streamq.put(("en_seed", sent, seg))
            # ⭐ 译文延迟（3.9.7 第 3 项）：只记数字与引擎名，不记文本（见 `tr_latency`）。
            #    ⚠️ 计时器**在翻译调用之前**建（构造即开始计时）。
            _lt = tr_latency.TrTimer()
            # ⭐ 3.9.8 ⑥：这一次翻译**开始时**距上一次翻译**结束**多久（第一次 = None）。
            #    答的是「60 s 长连接保活在真课上有没有省下首字延迟」(by_idle 分桶)。
            #    ⚠️ 整段在 `tester is not None` 里 —— 测试模式关时**一次都不算**。
            _idle_ms = None
            if tester is not None:
                _prev_end = _tr_last["end"]
                _idle_ms = (None if _prev_end is None
                            else round(max(0.0, time.monotonic() - _prev_end) * 1000.0, 1))
            _cloud0 = translator.uses_cloud
            # ⭐ #4 B2：这一句**实际注入**的译名条数（量具用，`drain()` 转发进 .live.jsonl）。
            #    与引擎注入共用同一个纯函数 + 同一份表（`select_term_zh` 内置开关）——
            #    注入与记账不可能各算各的。翻译失败（异常）→ 0：模型什么都没看到。
            _zh_n = 0
            # ⭐ L-2：送翻计数（调试通道 `trans.requests`）—— 切到 zh 之后必须不再涨。
            #    ⚠️ 只数**定稿句**：草稿译文（`draft_tr`）与课后补译不在这条路上。
            TR_STATS["requests"] = int(TR_STATS.get("requests") or 0) + 1
            try:
                res = translator.fix_and_translate_stream(
                    sent, finals,
                    on_zh=_lt.tap(lambda d: streamq.put(("zh", d, seg))),
                    on_en=lambda d: streamq.put(("en", d, seg)))
                en, zh = res.en_fixed, res.zh
                finals.append(en)
                _zh_n = len(select_term_zh(sent, term_zh))
            except Exception as e:                  # noqa: BLE001
                echo(f"⚠ 翻译失败({str(e)[:50]}); 仅保留转录")
                en, zh = "", ""                     # 无修正版/译文, 内容全在转录里
                finals.append(sent)                 # 上下文仍接得上
            # 第 4 项是**原始 ASR 转录**(未修正), 落盘时要一并记下
            # ⭐ 第 5 项 = 译文延迟 4 元组 `(zh_first_ms, zh_done_ms, seg_to_zh_ms, tr_model)`
            #    （`drain()` 转发给 `live.final` 与 `tester.note_translate`）。
            #    ⚠️ **只有这一条产出点给**：纯转录 / 只英·校两条路没送过翻译，报一个
            #       引擎名会让人以为它们翻出来了（`drain()` 用 `len` 守卫，老形状照样能读）。
            #    ⚠️ 引擎名看「送进去**前后**云端都开着」—— `_fallback` 会把 `_use_cloud`
            #       翻掉，只在返回后读一次会把"没翻成"误报成云端。
            #    ⭐ 3.9.8 ⑥：`_tr_last["end"]` 在这儿落（= 这次调用的结束时刻），`_tr_idle`
            #       与这条 `("final", …)` 一一对应（`drain()` 侧成对取走）。
            #       ⚠️ 测试模式关时**一次都不做**（连一次 `time.monotonic()` 都不花）。
            #    ⭐ #4 B2：第 6 项 = 这句注入的译名条数（`term_zh_n`，同样只在双语档给；
            #       `drain()` 转发给 `live.final`，老形状 len 守卫）。
            if tester is not None:
                _tr_last["end"] = time.monotonic()
                _tr_idle.append(_idle_ms)
            _lat = _lt.done(seg_t0=(seg_t0 if seg_t0 is not None
                                    else seg_ended_at.get(seg)),
                            model=args.cloud_model if (_cloud0 and translator.uses_cloud)
                            else "none")
            # ⭐ 3.11 E：翻译批次一条（延迟数字 + 引擎名，**不记文本**）。
            try:
                import telemetry as _tel
                _tel.emit("translate.batch",
                          {"n": 1, "zh_first_ms": _lat[0], "zh_done_ms": _lat[1],
                           "seg_to_zh_ms": _lat[2], "engine": _lat[3],
                           "ok": bool(zh), "idle_ms": _idle_ms},
                          component="translate",
                          severity="info" if zh else "warn")
            except Exception:                       # noqa: BLE001
                pass
            # ⭐ 3.11 E：逐句内容单独一条 `content.jsonl`（Owen 2026-11-03 已授权全量）。
            #    与上面那条元数据分开文件：小的可以长期留，大的按会话删。
            try:
                import telemetry as _tel
                _tel.content("translate.pair",
                             {"seg": int(seg) if seg is not None else None,
                              "en": str(en or ""), "asr_raw": str(sent or ""),
                              "zh": str(zh or ""), "model": _lat[3],
                              "ms": _lat[1], "terms_n": _zh_n},
                             component="translate")
            except Exception:                       # noqa: BLE001
                pass
            streamq.put(("final", en, zh, sent, seg, _lat, _zh_n, speaker))
            # 术语/专有名词: 命中术语表就把 (术语, 解析) 交给 UI —— 由 UI 决定
            # 什么时候展开(悬浮窗默认只列术语名, 点击才显示解析)。
            hits = notes.match(sent)
            streamq.put(("terms", hits))
            # 术语表没覆盖的专有名词(人名/机构/地名) -> 第 2 次出现才后台查一次并缓存
            # (一次性的 ASR 误听往往只出现一次, 2 次门槛把它们挡在门外)
            if not hits and api_key_val and not lang_gate.no_llm(trans["mode"]):
                for pn in detect_proper_nouns(sent, notes.known()):
                    seen_proper[pn] += 1
                    if seen_proper[pn] == 2:
                        properq.put(pn)
        # ⭐2（链路体检）：这一轮定稿的句子喂给候选词池 —— 到步长且过了门的新词
        #    并进翻译侧候选池（`EngineRouter.add_terms` → 云端 + 本地两份）。
        #    ⚠️ 放在**循环之后**而不是每句后面：`finals` 只增不减，一轮喂一次结果一样，
        #       却只要一处调用点（三条 `continue` 分支各写一遍迟早漏一处）。
        #    ⚠️ 步长在池子里（`live_terms.STEP_SENTENCES`）：没到就立刻返回，零开销。
        #    ⚠️ 术语闸门（Jev，可选）在**这一步里面**（池子自己判新候选）：本线程
        #       最多为它多等 `JEV_TERMS_TIMEOUT` 秒（硬截止）；超时 = 词照收。
        _new_terms = live_terms_step(live_pool, translator, finals)
        if _new_terms:
            echo(f"💬 本课候选词 +{len(_new_terms)}：{' · '.join(_new_terms[:6])}"
                 + ("…" if len(_new_terms) > 6 else ""))

    def _force_emit_carry() -> None:
        if not carry["text"]:
            return
        t = carry["text"]
        # ⚠️ 顺序是命门: busy 必须在**清空 carry 之前**置位。
        # 收尾判据 all_settled() 靠"carry 空 + busy 空"两个条件接棒 —— 先清 carry
        # 会在这两条字节码之间让**四项同时为空**, 冲刷循环的"双检查"(间隔 0.25s)
        # 若两次都落进这个窗口就提前 break, 这句永久丢失(实测复现过的丢句 bug)。
        # (2026-09-24 全仓审计发现: 注释一直这么写, 代码却是反的 —— 已按注释修回。)
        busy["on"] = True
        carry["text"], carry["since"] = "", 0.0
        try:
            _emit(t.rstrip() + " …", carry["seg"])      # 带上挂起时存的段号, 不然 _emit 会取"正在讲的下一段"
        except Exception:                               # noqa: BLE001
            pass
        finally:
            busy["on"] = False

    _sent_end = {"s": None}                      # 上一句 Soniox 封口句的末词时刻（`gap` 用）

    def final_worker():
        EMPTY = object()
        while running.is_set():
            # 0) Soniox 封口句：**先于** `finalq` 取（收尾时哨兵投在 `finalq` 里，
            #    先看哨兵就会 break，`sealedq` 里剩下的句子全丢）。
            #    ⚠️ `_emit` 只在这个线程里被调 —— 原来那些调用者 + 这一处，单线程纪律。
            if gate.on:
                while True:
                    try:
                        _s = sealedq.get_nowait()
                    except queue.Empty:
                        break
                    if not _s.text:
                        continue
                    # ⭐ S3 说话人：Soniox 这句子是谁说的 —— `observe` 返回屏上字母（`""` = 主讲）。
                    #    ⚠️ 包 `try` 且坏了当 `""`：状态机再怎么样也不许打死定稿线程
                    #       （那等于整节课定稿全空）。原始编号只用来记账，不参与判断。
                    _spk, _lbl = "", ""
                    try:
                        _spk = str(getattr(_s, "speaker", "") or "")
                        _lbl = labeler.observe(_spk, _s.text) or ""
                    except Exception:           # noqa: BLE001
                        _spk, _lbl = "", ""
                    # ⭐ 3.10.1「连着讲就并成一段」：与上一句之间的**音频停顿**（词时间戳），
                    #    悬浮窗据此决定并不并进上一行（`caption_flow.is_join`）。先于 `_emit` 入队。
                    #    ⭐ S3：**换人不并行** —— `_lbl` 与上一句不同时投 `None`（`is_join` 对 None
                    #    返回假），否则两个人的话会被并成一行。
                    _gap = (_s.start_s - _sent_end["s"]) if _sent_end["s"] is not None else None
                    _sent_end["s"] = _s.end_s
                    if _lbl != _spk_last["lbl"]:
                        _gap = None
                    _spk_last["lbl"] = _lbl
                    streamq.put(("gap", _gap))
                    busy["on"] = True        # 冲刷等待要看它（`all_settled` 的 busy）
                    # ⭐ 3.11 E：封口句原文进 content.jsonl（只记 ASR 出来的那一刻）。
                    try:
                        import telemetry as _tel
                        _tel.content("asr.final",
                                     {"text": str(_s.text), "start_s": round(float(_s.start_s), 2),
                                      "end_s": round(float(_s.end_s), 2)},
                                     component="asr")
                    except Exception:           # noqa: BLE001
                        pass
                    try:
                        # ⚠️ Soniox 封的本来就是**一句**：别再按 25 词从逗号劈成两行 —— 劈开
                        #    后第二半要排在第一半翻完之后才开始译（10-17 浮窗逐帧：多等 ~1 s，
                        #    中文先显示整句草稿译文再缩回半句）。真长到 40 词以上才劈。
                        _emit(_s.text, gate.seg_of(_s.end_s),
                              max_words=STREAM_MAX_WORDS,
                              seg_t0=(stream.sentence_wall_t0(_s.end_s)
                                      if stream is not None else None),
                              speaker=(_spk, _lbl))
                    finally:
                        busy["on"] = False
            # 1) 定稿优先
            try:
                buf = finalq.get_nowait()
            except queue.Empty:
                buf = EMPTY
            if buf is _QUIT:
                break
            if buf is EMPTY:
                # 2) 空转: **阻塞等**下一份定稿（3.9.7 省电 —— 原来是 `sleep(0.2)` 硬轮询，
                #    空闲时 5 次/秒空醒）。carry 挂着时按它的**剩余期限**醒来（不改变
                #    段尾挂起的时序：原来最坏也要等 0.2 s 才发现到期，这里更准）。
                _wait = CARRY_MAX_S - (time.monotonic() - carry["since"]) if carry["text"] else 1.0
                if gate.on:
                    # ⚠️ Soniox 模式下这种阻塞得能被**封口句**叫醒（`on_sealed` 在后台
                    #    线程里 set）—— 否则一句封好的话要在队列里干等满 1 s 才上屏。
                    #    生产者（`_sealed_in` / `_utterance_end` / 收尾的 `_QUIT`）都会 set。
                    _wake_fw.wait(max(0.0, _wait))
                    _wake_fw.clear()
                    if carry["text"] and time.monotonic() - carry["since"] >= CARRY_MAX_S:
                        _force_emit_carry()
                    continue
                try:
                    buf = finalq.get(timeout=max(0.0, _wait))
                except queue.Empty:
                    buf = EMPTY
                if buf is _QUIT:
                    break
                if buf is EMPTY:
                    if carry["text"] and time.monotonic() - carry["since"] >= CARRY_MAX_S:
                        _force_emit_carry()
                    continue
            # ⚠️⚠️ **拆包必须在两个哨兵之后**（2026-10-09 端到端跑抓回来的真 bug）：
            #    曾经把它提到 `if buf is EMPTY:` 前面 —— 而"空转"那条路**每轮都会走**
            #    （`finalq` 空时 `buf = EMPTY`），于是 `buf, _fseg = EMPTY` 抛
            #    TypeError → **final_worker 线程当场死掉** → 没人消费 `finalq`
            #    → `partial_worker` 的"有定稿在排队就让开"永远成立 → **整节课一份草稿都不出**。
            #    形状：`("final"…)` 与 `drafts` 两处加字段都只是加法，唯独这里
            #    把"可能是哨兵"的值当元组拆了。注释当时还写着"走到这里一定是元组"——错的。
            buf, _fseg = buf
            try:
                # 云端优先 / 本地兜底 / 退化与空串的补救都在 `final_asr` 里(永不抛)。
                # ⭐ 测试模式要的「第一个来源的原文 / 判决 / 兜底原文」在 `r.trace` 里 ——
                #    少记它的代价是实打实的(2026-10-07: 主模型空与兜底模型空分不开)。
                # ⭐⭐ D1b：本地兜底 = **这一段段尾那份草稿转录**（`partial_worker` 已经放好）。
                #    `handle(tag)` 绑段号、忽略音频；取不到时它会短等 ≤0.5 s。
                r = final.transcribe(buf, local=tails.handle(_fseg))
                text = r.text
                # ⭐ 「这段定稿来自云端」记一笔（进程内）—— 下课收尾时用它决定要不要给
                #    `whisper_card` 数一节（那张卡要求「本版本上 ≥3 节云端定稿的课」）。
                if r.source in final_asr.CLOUD_SOURCES:
                    cloud_final["used"] = True
                # ⭐ 第 4 项：这一段 ASR 原文有没有句末标点（跨段合并的 ASR 口径）。
                #    口径与 `testmode.note_segment` 的 `end_punct` **逐字相同**（含 `…`）。
                seg_end_punct[_fseg] = fragment_merge.asr_end_punct(text)
                if tester is not None:
                    tester.note_segment(buf, text, r.ms, r.source, logprob=r.logprob,
                                        fell_back=r.fell_back,
                                        n_sentences=len(split_sentences(text)),
                                        final_text=r.trace.get("primary_text"),
                                        final_degenerate=r.trace.get("primary_degenerate", False),
                                        draft_text=r.trace.get("fallback_text"),
                                        steps=r.steps, trace=r.trace)
                if not text:
                    continue
                if carry["text"]:                           # 与上句半截拼接
                    text = f"{carry['text']} {text}".strip()
                    carry["text"], carry["since"] = "", 0.0
                # 只看最后一句：它未说完且未超上限 -> 挂起等下一段；前面说完的立刻出
                ready, tail = split_carry(text, CARRY_MAX_WORDS)
                if tail:
                    busy["on"] = True                 # ⚠️ 先置 busy，再动 carry（all_settled 的四项不能同时为空）
                    carry["text"], carry["since"], carry["seg"] = tail, time.monotonic(), _fseg
                    try:
                        if ready:
                            _emit(ready, _fseg)
                    finally:
                        busy["on"] = False
                    continue
                # ⚠️ 顺序同 _force_emit_carry: busy 先置位、再清 carry, 否则这两条
                # 字节码之间四项同时为空 -> 冲刷循环可能提前 break 丢掉这句。
                # (注释旧版写的是"busy 覆盖 ASR + _emit 全程" —— 那与实现不符:
                #  asr.transcribe 在这之前就已执行, busy 并没有覆盖 ASR。而且真把
                #  busy 提到 ASR 之前, 下面几条 `continue` 路径都会忘记清 busy,
                #  反而会让冲刷循环空等到 15s 上限。故只修顺序, 并改正这句注释。)
                busy["on"] = True
                carry["text"], carry["since"] = "", 0.0
                try:
                    _emit(text, _fseg)
                finally:
                    busy["on"] = False
            except Exception as e:                       # noqa: BLE001
                echo(f"⚠ 定稿失败: {e}")
                busy["on"] = False
        _force_emit_carry()                          # 收尾: 残余半句也翻掉

    # ---- 草稿译文线程 ----
    # 原来挂在 final_worker 的空闲分支(finalq 空才轮到), 定稿一忙就被挤掉(回放应触发 570 次,
    # 真课只出 417 条)。独立成线程后与定稿并行; 过期译文在 drain() 里丢(见 DraftView)。
    # 本地引擎(MLX 全局锁)时别和定稿抢: 定稿在排队/在跑就让开。
    def _draft_tr_paused() -> bool:
        """窗口不可见时草稿译文也不送（见 `DraftTranslator.paused`）。⚠️ 只在这个线程调。"""
        if _ui_invisible():
            draft_skipped["zh"] += 1
            return True
        return False

    # ⭐ 偏置重译（2026-12-10）：同句重译时第 4 个参数带上屏上那版中文；不带时仍走三参老签名。
    draft_tr = DraftTranslator(
        translate=lambda text, on_zh, ctx, prev_zh=None:
            translator.translate_draft(text, on_zh, context=ctx, prev_zh=prev_zh),
        output=lambda s, g, d: drafts_zh.put((s, g, d)),
        mode_ok=lambda: trans["mode"] == "both",
        should_yield=lambda: not translator.uses_cloud and (not finalq.empty() or busy["on"]),
        context=lambda: finals[-1:], stats=draft_stats,
        # ⭐ 3.9.7 省电：窗口不可见时**不发翻译请求**（草稿是给眼睛看的，看不见就别花这份钱/电）。
        #    定稿翻译**不在这里** —— 它照常，一条都不少。
        paused=_draft_tr_paused)

    # ---- Soniox 草稿线程（本地那半边由 `partial_worker` 管，它不参与）----
    # ⚠️ `partial_worker` 阻塞在 `latest.take()`，Soniox 模式下**没有东西进 `latest`**
    #    （两道闸关着）—— 所以另起一条轻线程按 0.15 s 轮询 `draft_text()`，变了才入队。
    # 元组形状与本地路径**逐字一致**（8 元组，末项送翻 seq），引擎名 `soniox`；
    # `buf_s` = 本段已有多少秒音频（`gate.buf_s()`，与本地 `len(buf)/SR` 同口径）。
    # ⚠️ 窗口不可见时**不放草稿**（与本地同规矩）；不记 `draft_skipped` —— 那个数记的是
    #    "跳过的识别份数"，轮询次数没有对应关系，记进去只会把指标弄脏。
    _drafts_done = threading.Event()

    def stream_draft_worker():
        _policy = os.environ.get("CLASSLIVE_DRAFT_TRIGGER", "novel").strip() or "novel"
        if _policy not in ("legacy", "clause", "novel"):
            _policy = "novel"
        last_t, last_seg = "", None
        prev_t = ""                      # 上一次的草稿原文（`clause` 档自己派生 append_only）
        last_tr, last_len, last_sent = 0.0, 0, ""
        seq = 0
        while running.is_set() and not _drafts_done.is_set():
            time.sleep(0.15)
            if _ui_invisible():
                continue
            try:
                t = gate.draft()         # 没活 / 没货 -> ""
                if not t:
                    continue
                _seg = gate.draft_seg(seg_gen["n"])   # 取当前段；本段已封过句 -> 下一号（见 draft_seg）
                if _seg != last_seg:     # 新段：上一段的"最后一句"不能拿来去重
                    last_seg, last_t = _seg, ""
                if t == last_t:
                    continue
                last_t = t
                _now = time.monotonic()
                # 草稿译文照旧（DraftTranslator 独立线程）；节流判据与本地路径同一份
                # `draft_policy`（只是这条路上没有草稿模型，`compute_s` 恒 0）。
                if trans["mode"] == "both":
                    _nw = len(t.split())
                    _ok = draft_policy.should_translate(
                        _policy, now=_now, last_tr=last_tr, n_words=_nw,
                        last_len=last_len, text=t, prev_text=prev_t,
                        sent_text=last_sent)
                    prev_t = t
                    if _ok:
                        last_tr, last_len, last_sent = _now, _nw, t
                        seq += 1
                        _dseq = seq
                    else:
                        _dseq = 0
                else:
                    _dseq = 0
                drafts.put((t, t, gate.buf_s(), 0.0, _seg, _now, stream.ENGINE, _dseq))
                if _dseq:
                    draft_tr.submit(_dseq, _seg, strip_dangling(t),
                                    gen=draft_view.generation())
            except Exception as e:                             # noqa: BLE001
                echo(f"⚠ 实时草稿失败: {e}")

    def _on_partial(buf):
        """`Segmenter` 的每份进行中缓冲。

        ⚠️ Soniox 在出词（`gate.allow_local()` 为假）时**本地草稿整条不跑** —— 不入
           `latest` 就等于不喂草稿模型（省一次推理，也避免和 Soniox 出两份草稿）。
        """
        if gate.allow_local():
            latest.put(buf, seg_gen["n"])

    def _utterance_end(buf):
        k = _open_segment()
        # ⭐ 第 4 项：本段音频时长（跨段间隔 gap 的一半输入，见 `_merge_gap`）。
        seg_dur[k] = len(buf) / SR
        # ⚠️ 两道闸：Soniox 活着时本地定稿队列**和**草稿收尾都不入队（本地 ASR 不跑）。
        #    退回后 `gate.allow_local()` 立刻为真 -> 从**下一段**起本地照常。
        if gate.allow_local():
            finalq.put((buf, k))
            _wake_fw.set()               # Soniox 模式下 `final_worker` 可能在 Event 上等
            latest.put_end(buf, k)       # 草稿线程据此给这一段收尾（见 partial_worker）

    seg = Segmenter(
        on_partial=_on_partial,
        # ⭐ 段落**真正结束**的那一刻就取段号，随 `finalq` 一路带到定稿 —— 现场采集的分组靠它。
        #    ⚠️ 不这么做就得等定稿上屏才自增，那比段落结束晚 2–4 秒（ASR + LLM）。
        on_utterance_end=_utterance_end,
        # ⭐ 撞 12s 上限时切在本段最后一个句号前的停顿上（3.9.4，`vad.find_sentence_cut`）。
        #    只读草稿线程最近一次放下的元组，音频线程里调也不阻塞；段号不对（草稿还没跟上新段）→ ()。
        sentence_ends=lambda: draft.sentence_ends(seg_gen["n"]),
    )
    # ⭐ 音频开始**之前**给 Soniox 打一次基准段号（本地第 0 段 = 流里的段 1）。
    #    ⚠️⚠️ 不能省：`seg_for_audio()` 对"第一个 mark 之前的音频"返回**当时的 `_seg`**
    #    （`seg or self._seg`）—— 而 `_seg` 会随着后面的 mark 一直涨。第一段那句要是
    #    封口晚于下一次开段，就会按"当时的段数"算出一个偏大的段号（归错段）。
    #    先打一个采样位置 0 的点，从此每段边界都是"开始采到多少样本"，映射单调。
    gate.mark()

    # ---- 专有名词查询线程(网络请求, 异步且缓存, 不影响主链路) ----
    def proper_worker():
        while running.is_set():
            try:
                term = properq.get()        # 阻塞等（3.9.7 省电）；停机靠收尾投的 `None` 哨兵
            except queue.Empty:
                continue
            if term is None:
                break
            if term in queried_proper:
                continue
            if lang_gate.no_llm(trans["mode"]):   # 纯转录 / 中文课只转录: 不联模型, 专有名词查询整条跳过
                continue
            queried_proper.add(term)
            try:
                res = lookup_term(term, api_key_val, args.cloud_model)
                if res:
                    notes.add(term, res["note"], res["type"])   # 写 auto 文件, 下次查表命中
                    streamq.put(("terms", [(term, res["note"])]))
            except Exception as e:                                 # noqa: BLE001
                # 单条失败就放过去。线程一旦死掉, 之后**所有**专有名词都静默停摆 ——
                # 而这条链本就是可有可无的(不影响字幕主链路), 不值得为它陪葬。
                echo(f"⚠ 专有名词查询失败({term[:24]}): {str(e)[:60]}")

    # ---- 问答线程(Phase 2) ----
    # 形状照抄 proper_worker: daemon + 只认自己的队列 + 只判 running。
    # ⚠️ **绝不碰 busy / finalq / carry**: 那三个是 all_settled() 收尾闸门的输入
    #    (见 all_settled 的注释), 问答去动它们会让"文件播完"的冲刷判断误判 ——
    #    轻则丢最后一句, 重则提前 break 掉整段收尾。问答是**可以丢的**: 进程退出
    #    就走, 答案没写完就算了, 落盘才是不能丢的那件事。
    def answer_worker():
        while running.is_set():
            try:
                q = answerq.get()           # 阻塞等（3.9.7 省电）；停机靠收尾投的 `None` 哨兵
            except queue.Empty:
                continue
            if q is None:
                break
            with qa_lock:
                gen = qa["gen"]
                first = not qa["history"]
                # 首次提问 = 冻结整段快照; 追问 = 只补上次提问之后新讲的句子
                # (锁定需求是"整节课转录至今", 不是"第一次提问那一刻的转录")。
                # ⚠️ 只快照**一次**。写成 `list(finals[consumed:])` 再 `len(finals)`
                # 是两次独立读取, final_worker 的 append 可以插在中间 —— 那几句
                # 会被**永久跳过**(consumed 已越过它们), 且只在后续追问里静默少掉,
                # 无从察觉。独立验证用强制线程切换复现: 300000 轮里 3283 轮不一致,
                # 共 265801 句被静默丢弃(默认切换间隔下 4/300000)。
                snap = list(finals)
                block = snap if first else snap[qa["consumed"]:]
                qa["consumed"] = len(snap)
                hist = [dict(t) for t in qa["history"]]
            # ⭐ **全库检索**：拿问题去搜一遍，把**历史课**里的相关材料并进这一轮。
            #    （plan §2.3。数据源是 `find.search()`，实测全量 34–100 ms。）
            # ⚠️⚠️ **必须在这里算一次，然后把同一个字符串给两边** —— 下面 `content`
            #    要**逐字**写回历史，而 `answer_stream` 内部会拿 `context` 再拼一遍。
            #    两处各算一次 = 历史里的前缀与真正发出去的对不上（那条警告就在下面）。
            # ⚠️ 检索失败**绝不能让问答挂掉** —— 捞不到材料只是少点背景。
            ctx = ""
            try:
                import find as _find
                ctx = _find.as_context(_find.search(q, limit=8))
            except Exception:                             # noqa: BLE001
                ctx = ""
            # 用户 turn 的正文由 answer_user_content 统一生成 —— 下面要把它**逐字**
            # 写回历史, 必须与 answer_stream 内部发给模型的那一份完全一致。
            content = answer_user_content(q, block, not first, context=ctx)

            def _emit(d):
                # ⚠️ 收尾中就不再往 streamq 写。streamq 是 `all_settled()` 的**五个
                # 输入之一**, 答案还在流就会一直等不到收尾(独立验证实测: 0.38s
                # -> 15.2s)。答案在退出时本来就是可以丢的(见上方注释)——
                # **卡住收尾才是真损失**。
                # ⚠️ 判据是 stopping 而不是 running: running 要到收尾之后才清,
                # 用它等于没写守卫(实测自然结束时密集流仍卡 15s)。
                # ⚠️ 再叠 `gen == qa["gen"]`: 按过「字幕」的那一轮**已经在途的增量
                # 也必须停**。否则 ① 线程历史把它丢了(下面的判断), ② 面板却被它重新
                # 接管 —— 用户按「字幕」要的就是"回到字幕", 结果 0.2s 后答案又回到
                # 屏上, 按钮等于没生效。与下面那条"丢弃这一轮"是同一条规则。
                if not stopping.is_set() and gen == qa["gen"]:
                    streamq.put(("answer", d))

            try:
                text = translator.answer(q, block, hist, on_delta=_emit, context=ctx)
            except Exception as e:                # noqa: BLE001
                text = f"⚠ 讲解失败: {str(e)[:80]}"
            with qa_lock:
                if gen == qa["gen"]:              # 期间按过「字幕」-> 丢弃这轮
                    qa["history"].append({"role": "user", "content": content})
                    qa["history"].append({"role": "assistant", "content": text})
            # 同上: 被「字幕」作废的那一轮连收尾包也不发 —— 连终端那份 echo 一起
            # 丢掉, 与"它不进线程历史"保持一致(半途被作废的回答不该留下记录)。
            if not stopping.is_set() and gen == qa["gen"]:
                streamq.put(("answer_done", q, text))

    def hint_worker():
        """❓ 一行点拨线程。形状照抄 answer_worker: daemon + 只认自己的队列 + 只判 running。

        连按几下只讲一次: 取到一份后把积压的取空、只留最新的(旧的已被新的覆盖)。
        ⚠️ 不碰 busy / finalq / carry(`all_settled` 的输入); 点拨可丢。
        ⚠️ 写 `streamq` 前判 `stopping`: streamq 是 `all_settled()` 的输入之一,
           收尾中还往里写会拖慢收尾(同 answer_worker 的 `_emit`)。"""
        while running.is_set():
            try:
                lines = hintq.get()         # 阻塞等（3.9.7 省电）；停机靠收尾投的 `None` 哨兵
            except queue.Empty:
                continue
            if lines is None:
                break
            while True:
                try:
                    nxt = hintq.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    return
                lines = nxt
            # `EngineRouter.hint` 自己吞异常(失败/本地 = ""), 这里不重复 try
            text = translator.hint(lines) if lines else ""
            if not stopping.is_set():
                streamq.put(("hint", text))

    # ---- 跨段半句合并（3.9.7 第 4 项，`fragment_merge` 文件头）----
    # 半句照常先上屏（零额外等待）；下一段首句定稿回来后，用**同一个**修正翻译调用把
    # 「尾句 + 首句」合起来重翻，再原子替换屏上那一行、吞掉首句那一行。**独立 worker**，
    # 不阻塞定稿线程的后续句子；在飞期间收尾要等它（有 15s 上限）。
    mergeq: "queue.Queue[dict]" = queue.Queue()
    merge_stats = {"triggered": 0, "replaced": 0}
    _merge_lock = threading.Lock()
    _merge_inflight = [0]            # 已入队未落地（含正在重翻）的合并数 —— 收尾判据用它

    def _merge_inc() -> None:
        with _merge_lock:
            _merge_inflight[0] += 1

    def _merge_dec() -> None:
        with _merge_lock:
            _merge_inflight[0] -= 1

    def merge_pending() -> bool:
        """还有合并没落地吗（入队了或正在重翻）—— 收尾时算「忙」。"""
        with _merge_lock:
            return _merge_inflight[0] > 0

    def _merge_gap(i: int, j: int) -> float | None:
        """段 i→j 的音频间隔（秒）：(结束_j − 时长_j) − 结束_i。同 design.md §3。

        ⚠️ 用**墙钟**近似音频秒（实时音源下二者同步）。拿不到（段号漂了 / 回放倍速）→
        `None`，`should_merge` 一律不触发（宁可不合，不许合错）。
        """
        a, b, d = seg_ended_at.get(i), seg_ended_at.get(j), seg_dur.get(j)
        if a is None or b is None or d is None:
            return None
        return (b - d) - a

    #: 悬浮窗才有"一行"可替换 —— 终端 UI 没有 `replace_merge`，追踪器为 `None`、整条路不启动。
    #: 档位判据（只在**双语**档触发）在 `drain()` 里**逐行现判**：三档课中可切（同实时总结）。
    merge_tracker = (fragment_merge.MergeTracker(_merge_gap)
                     if callable(getattr(ui, "replace_merge", None)) else None)

    #: ⭐ S3：上一行定稿的说话人字母（`drain()` 记）—— 换人时跨段半句合并必须停手。
    #:    ⚠️ 与 `final_worker` 那个 `_spk_last` 不是同一件事：那个判 `gap`，这个判跨段合并。
    _row_lbl = {"lbl": ""}

    def merge_worker():
        """重翻「尾句 + 首句」→ `("replace", job, en, zh)`。失败/超时 → 空串，屏上原样。

        ⚠️ 整段包 `try`：worker 一死，`_merge_inflight` 就永远 >0 → 收尾白等满 15 s。
        """
        while running.is_set():
            try:
                job = mergeq.get()          # 阻塞等（3.9.7 省电）；停机靠收尾投的 `None` 哨兵
            except queue.Empty:
                continue
            if job is None:                 # 收尾哨兵：先把它叫醒的那批 job 都做完了
                break
            try:
                en, zh = fragment_merge.translate_merge(
                    job, translator.merge_translate)     # 只走云端、不碰熔断（见该方法）
                streamq.put(("replace", job, en, zh))
            except Exception:                         # noqa: BLE001  丢了这一次也不能打死 worker
                pass
            finally:
                _merge_dec()

    t1 = threading.Thread(target=partial_worker, daemon=True)
    t2 = threading.Thread(target=final_worker, daemon=True)
    t3 = threading.Thread(target=proper_worker, daemon=True)
    t4 = threading.Thread(target=answer_worker, daemon=True, name="answer-qa")
    t5 = threading.Thread(target=draft_tr.run, args=(running,), daemon=True, name="draft-tr")
    t6 = threading.Thread(target=hint_worker, daemon=True, name="lost-hint")
    t7 = threading.Thread(target=merge_worker, daemon=True, name="frag-merge")
    # Soniox 草稿轮询：**只在真建了 StreamASR 时**才起（没建 = 与改前逐字一致）。
    ts = (threading.Thread(target=stream_draft_worker, daemon=True, name="stream-draft")
          if gate.on else None)
    t1.start(); t2.start(); t4.start(); t5.start(); t6.start(); t7.start()   # 问答不需要 key 就能起步
    if ts is not None:
        ts.start()
    if api_key_val:                               # (没 key 时它只回一句说明)
        t3.start()

    echo(f"▶ 开始: source={args.source}" + (f" path={args.path}" if args.path else ""))
    try:
        src = load_source(args.source, args.path, args.speed)
    except Exception as e:                       # noqa: BLE001
        # 走到这里模型已加载、会话文件已建 —— 绝不能裸崩, 那会把这次课的转录一起丢掉
        # ⚠️ 这是**运行中**的失败（不是启动失败）：上面那次试开明明成功了。
        #    仍然要说人话 —— 下面还会走 writer.close() 把已录到的内容落盘。
        notice.alert(f"音源断了（{args.source}）",
                     f"{e}\n\n已经录到的内容会照常存下来。")
        # ⚠️ 早退也要收尾: 会话文件已经建了(带抬头), 直接 return 会跳过 writer.close(),
        # 留下一个只有抬头、没走笔记流程的半成品文件 + 泄漏的文件句柄。
        # (2026-09-24 OCR 发现。)
        try:
            writer.close(ask=False)
        except Exception:                        # noqa: BLE001
            pass
        return

    if tester is not None:
        # ⭐ 3.10 `device` 块：开课快照 —— 磁盘 / 供电 / 机器 / 显示器 / 音频
        #    （拿 `src` 的设备名，**不开第二条流**）/ 网络类型 / 语言时区。
        #    收尾再取一份 + 体积扫描；中间每 10 分钟一份便宜样本（搭 `_dev` 定时器）。
        tester.note_device_start(src)
    # ⭐ 3.9.7 省电：实时采音的**新块到达**也要立刻叫醒主循环（它可能正睡在 0.1/0.25 s 的让步里）。
    #    `CallbackSource` 在声卡回调线程调（`wake()` 跨线程安全）；文件回放由主循环自己 poll，
    #    不需要这条。拿不到 waker 的源（替身 / 老对象）→ 什么都不做。
    if callable(_wake):
        _sw = getattr(src, "set_waker", None)
        if callable(_sw):
            try:
                _sw(_wake)
            except Exception:                    # noqa: BLE001
                pass
    # ══════════════════════════════════════════════════════════════════
    # 实时总结 worker（`live_summary.LiveSummarizer`）—— 原子层 + 章节纲要
    # 把一节课切成可单独引用的小块（原子），再把同主题连续的原子合成**章节**，
    # 供三条线共用（重点标注 / 全局检索 / 声纹）与**课中纲要**。
    # ⚠️ **独立线程 + 只读快照**，与 `entry_launch` 同一条结构保证：它崩了
    #    只是没有纲要，**录课一个字都不受影响**。
    # ⚠️⚠️ **纯转录档整条不开** —— `DESIGN.md:187` 逐字「纯转录 | 一个模型请求都不发」。
    #     判据在**取件时**（`drain` 那一支），**不是启动时判一次** ——
    #     那三档是**课中可切**的（🌐 按钮循环），启动时判会漏掉后来切进去的。
    # ⚠️ 逻辑**全在 `live_summary.py` 里**（阶段 1/2 建的、有 120 条判据），
    #    本文件这一段只做**接线** —— 给它四个依赖：
    #    `chat` / `append_atoms` / `chapter_path` / `emit`。
    # ══════════════════════════════════════════════════════════════════
    import atom
    import chapter as ch
    import live_summary as _live

    #: ⭐ 开关：**阶段 4 起默认开**（计划 §8.4 / D14：阶段 3 默认 `"0"`，阶段 4 翻成 `"1"`）。
    #: ⚠️ 想关掉就 `CLASSLIVE_LIVE_SUMMARY=0 cl`（比如只想省 API 调用时）。
    #: ⚠️ 它关的是**章节合成 / 纲要落盘 / 往 streamq 发消息**这三件新事。
    #: ⚠️⚠️ 另外**两处改进不在开关后面**（作者明确要求，D14）：
    #:    ① 模型调用失败时窗口**不再丢弃**，改为留着 `RETRY_S` 后重试；
    #:    ② 下课时**残余窗口补提交**一次。
    #:    这两条修的是今天确实存在的**丢数据**问题 —— 是**有意的改进**，
    #:    不是新功能，所以开关关着它们也生效。
    _summary_on = os.environ.get("CLASSLIVE_LIVE_SUMMARY", "1") == "1"

    def _summ_chat(sysp, block, max_tokens, temperature):
        """⚠️ 复用 `build_notes._chat_json` —— **不做第 7 处手写 httpx**
        （仓库已有 5 处各自手写调 DeepSeek 的，`classify.py` 也复用的是它）。"""
        from build_notes import _chat_json
        if not api_key_val:
            return None
        # ⚠️ 短超时（2026-10-01 审查 F9 / 计划 D16）：默认 180 秒会让 worker 攥着
        #    `_step_lock` 最长 3 分钟 —— `finish(25s)` 拿不到锁就"只关文件"，
        #    残余窗口和最后一章的正式合成全丢。20 秒对正常调用绰绰有余。
        # ⭐ 调用类（2026-11-07）：实时摘要这两条都**不走 CC**（预算小、必须严格 JSON、
        #    失败就丢要点）。共享一个 callable，所以按预算区分：章节 1400 / 原子 900。
        cls = "chapter" if max_tokens >= ch.MAX_TOKENS else "atom"
        return _chat_json(api_key_val, atom.MODEL, sysp, block,
                          max_tokens, temperature, timeout=20.0, call_class=cls)

    def _summ_emit(payload: dict) -> None:
        """推给界面 **+ 打终端那一行**。**两件事都由产出方负责**（见 `summary_log_line`）。

        ⚠️ 那一行排在守卫**之前**：收尾时 `stopping` 已置位，而**最后一章正是在那时
           定稿的** —— 排在后面就等于**最后一章永远静默**（2026-09-30 实测）。
        ⚠️ 守卫看的是**界面还在不在**，不是**用户停没停**：
           `stopping` 在「播完」时也会置位，那时界面还活着、收尾卡还在显示，
           而 `finish()` 那最后一个 payload **应该送达** —— 否则阶段 4 的纲要会
           **缺最后一章**。判据与 `_wrap` 里的 `_ui_gone()` 一致
           （`ui._closed`；`TerminalUI` 没有这个概念，永远 False）。
        ⚠️ 整段包 `try`：转不过去只是少一条纲要，**绝不能让 worker 抛**
           （worker 抛了会**静默带走整条总结线**）。
        """
        line = summary_log_line(payload)
        if line:
            echo(f"[{now()}] {line}")
        # ⭐ 一些事儿（2026-10-17）：同一份 payload 里 `kind == "deadline"` 的那些
        #    再喂给板子 —— **复用** `live_summary` 已认出来的候选（正则立刻上屏 +
        #    模型过 Jev 闸门），这里只多做一道"有没有时间指向"的过滤（在 `duty` 里）。
        #    ⚠️ 这一行在 **worker 线程**：`Board.offer` 自己带锁、只追加，绝不许抛。
        if isinstance(payload, dict) and payload.get("kind") == "deadline":
            try:
                if duty_board.offer(payload) is not None:
                    _duty_push()
            except Exception:                                # noqa: BLE001
                pass
        if bool(getattr(ui, "_closed", False)):
            return
        try:
            streamq.put_nowait(("summary", payload))
        except Exception:                                # noqa: BLE001
            pass

    summ = _live.LiveSummarizer(
        chat=_summ_chat,
        append_atoms=writer.append_atoms,
        # ⚠️ `session_path` 可能是 `None`（`--save-notes no`）→ `chapter_path_for`
        #    收 `None` 返回 `None`，`ChapterWriter` 那时不建文件、不写盘。
        # ⚠️ 它在 **`chapter.py`** 里，不在 `live_summary.py`（探针那边也是这么调的）。
        chapter_path=ch.chapter_path_for(writer.session_path) if _summary_on else None,
        emit=_summ_emit if _summary_on else (lambda _p: None),
        chapters_enabled=_summary_on,
        deadline_gate=_live.jev_deadline_gate() if _summary_on else None)

    threading.Thread(target=summ.run, args=(running,), daemon=True,
                     name="live-summary").start()

    def _pair(item) -> tuple:
        """`drafts` 队列的元素 → `(raw, shown, buf_s, compute_s, seg, t_put, engine, seq)`。

        ⚠️ 产出方有 `partial_worker` 和 Soniox `stream_draft_worker` 两处（永远 8 元组）。
           `seq` = 这份草稿送翻的序号；0 = 没送翻。主线程拿它在 `on_draft()` **之后**
           重记代次 —— 草稿线程先按旧代次送翻，主线程清中文时才知道换句（见 OCR 2026-10-21）。
        ⚠️ 但**必须全函数不抛**：它在 `drain()` 里，而 `drain()` 没有 try/except ——
           这里抛一次 = 打死主循环 = 整节课的字幕停摆。形状不对就当空草稿丢掉。
        """
        try:
            return (item[0], item[1], float(item[2]), float(item[3]), int(item[4]), float(item[5]),
                    str(item[6]), int(item[7]) if len(item) > 7 else 0)
        except Exception:                                  # noqa: BLE001
            return ("", "", 0.0, 0.0, 0, 0.0, "", 0)      # ⚠️ 与上一行同形（8 项），否则 drain 拆包就抛

    ctl = debug_ctl.Ctl()       # 开关没开 = 什么都不起；`emit` / `poll` 第一行就是一次布尔判断
    atexit.register(ctl.close)  # 异常退出的兜底（幂等）；正常路径在收尾末尾显式 close

    def _ctl_ev(item) -> None:
        """drain 逐条分发时记一条调试事件（kind = streamq tag）。⚠️ 绝不抛；正文只在
        `CLASSLIVE_DEBUG_CTL_TEXT=1` 时才会被 `Ctl.emit` 留下。"""
        try:
            tag = item[0]
            txt = None
            if tag == "final":                      # 不调模型那条路 en/zh 是空串 → 回落原始 ASR（同 drain 的 live.final）
                txt = {"en": item[1] or (item[3] if len(item) > 3 else ""), "zh": item[2]}
            elif tag in ("en", "zh"):               # 逐 token 增量：只计数，不进环
                ctl.emit(str(tag), ring=False)
                return
            ctl.emit(str(tag), text=txt)
        except Exception:                           # noqa: BLE001
            pass

    def drain():
        # ⭐ L-2 自动语种：「档位显示」跟着 `trans["mode"]` 走（只在主线程改 AppKit）。
        #    ⚠️ 不新增 `streamq` tag：自动切 zh 发生在 `final_worker`（后台线程），
        #       而它只写 `trans`；两者不一致时就是「显示该跟上了」。终端的 UI 没有胶囊
        #       （`trans_mode` 属性不存在 → `getattr` 回落到 `_want`，视为已同步）。
        _want = str(trans.get("mode") or "")
        if _want and _want != getattr(ui, "trans_mode", _want):
            _ctl_set_mode(_want)
        # ⭐ 3.11 E：让心跳带上「这节课到底出了几句」—— 崩溃后不必翻 sessions/。
        if TEL_CTX:
            try:
                TEL_CTX["sentences"] = int(TEL_CTX.get("sentences") or 0) + 1
            except Exception:                       # noqa: BLE001
                pass
        while True:
            try:
                _raw, _shown, _buf_s, _cpt, _seg, _t_put, _eng, _dseq = _pair(drafts.get_nowait())
            except queue.Empty:
                break
            if draft_view.stale_en(_seg):            # 晚到的旧段草稿（段尾收尾那份）：不许盖回去
                continue
            _clear = draft_view.on_draft(_seg, _shown)   # 新句第一份草稿：清掉上一句残留中文
            if _clear:
                ui.draft_zh("")
            # ⚠️ 草稿线程送翻时读的是**清之前**的代次；这里在清之后重记，否则新句
            #    第一份译文会被当成旧代次丢掉（OCR 2026-10-21 high）。
            if _dseq:
                draft_view.note_submitted(_dseq, draft_view.generation())
            if live is not None:
                # 吞异常，不会打死主循环。`lag_s` 在**这里**算：drain 就是上屏那一刻
                live.draft(_raw, _shown, seg=_seg, buf_s=_buf_s, compute_s=_cpt,
                           lag_s=(time.monotonic() - _t_put) if _t_put else None,
                           engine=_eng or None)
            ui.add_draft(_shown)
            last_draft["en"] = _shown
        while True:
            try:
                _it = drafts_zh.get_nowait()
            except queue.Empty:
                break
            try:                                     # drain() 没有 try/except: 形状不对就丢, 绝不抛
                _dseq, _dseg, _zh = int(_it[0]), int(_it[1]), str(_it[2])
            except Exception:                        # noqa: BLE001
                continue
            if not draft_view.accept(_dseq, _dseg):  # 这段已定稿上屏 / 更新的译文已显示过
                continue
            _clipped = draft_tr.take_clipped(_dseq)
            if live is not None:
                live.draft_zh(_zh, clipped=_clipped)
            ui.draft_zh(_zh)
        while True:
            try:
                item = streamq.get_nowait()
            except queue.Empty:
                break
            _ctl_ev(item)
            if item[0] == "zh":                     # ("zh"/"en", 增量, seg)
                draft_view.on_stream(item[2] if len(item) > 2 else None)
                ui.stream_zh(item[1])
            elif item[0] == "en":
                draft_view.on_stream(item[2] if len(item) > 2 else None)
                ui.stream_en(item[1])
            elif item[0] == "ep":                   # ("ep", 在两句之间?) —— Soniox 语义端点
                fn = getattr(ui, "endpoint", None)  # 终端没有这一槽
                if callable(fn):
                    fn(item[1])
                if live is not None:                # ⚠️ file 回放（live=None）时这里原本会崩
                    live.event("endpoint", between=bool(item[1]))
            elif item[0] == "gap":                  # ("gap", 与上一句的音频停顿秒 | None)
                fn = getattr(ui, "next_gap", None)  # 终端没有这一槽
                if callable(fn):
                    fn(item[1])
                if item[1] is not None and live is not None:
                    live.event("sent_gap", gap_s=round(float(item[1]), 3))
            elif item[0] == "en_seed":              # ("en_seed", ASR 原句, seg)
                draft_view.on_stream(item[2] if len(item) > 2 else None)
                fn = getattr(ui, "seed_en", None)   # 终端没有这一槽
                if callable(fn):
                    fn(item[1])
            elif item[0] == "terms":
                if item[1]:
                    ui.terms(item[1])
            elif item[0] == "notice":
                msg, warn, still = item[1]
                ui.notice(msg, warn, still)
            elif item[0] == "answer":               # ("answer", delta) 讲解流式增量
                # ⚠️ 用 getattr 守卫: 悬浮窗的渲染是 Phase 3, Overlay 现在**没有**
                # answer_delta。drain() 没有 try/except, 直接调会 AttributeError
                # 打死主循环(与下面 close() 的守卫同一个理由)。
                fn = getattr(ui, "answer_delta", None)
                if callable(fn):
                    fn(item[1])
            elif item[0] == "answer_done":          # ("answer_done", 问题, 回答)
                fn = getattr(ui, "answer_done", None)
                if callable(fn):
                    fn(item[1], item[2])
                # Phase 2 只要求"可观测/可测": 回答在终端整段打出来(悬浮窗渲染
                # 留给 Phase 3)。与 🙋 那行配对, 终端日志一眼能读完整条问答。
                echo(f"[{now()}] 🤖 {item[2]}")
            elif item[0] == "summary":              # ("summary", payload)
                # ⭐ 实时总结推给界面。⚠️ **`getattr` 守卫** —— `TerminalUI` 没有
                #    `summary_update`，而 `drain()` 没有 try/except，
                #    直接调会 AttributeError **打死主循环**（同上面 answer 那条）。
                # ⚠️ **终端那一行不在这里打** —— 已归产出方 `_summ_emit` 管
                #    （见 `summary_log_line`：收尾时主循环已退出、这里根本跑不到，
                #     放在这儿会让**最后一章永远静默**）。
                fn = getattr(ui, "summary_update", None)
                if callable(fn):
                    fn(item[1])
            elif item[0] == "duty":                 # ("duty", [条目…]) 一些事儿的当前状态
                # ⭐ 板子（`duty.Board`）是唯一真源，这里把它的投影推给悬浮窗：
                #    角落小卡 + 打开中的可编辑卡片都从这份投影重画。
                # ⚠️ 与 summary 那条同一个 getattr 守卫：TerminalUI 没有 `duty_update`，
                #    而 `drain()` 没有 try/except，直接调会打死主循环。
                fn = getattr(ui, "duty_update", None)
                if callable(fn):
                    fn(item[1])
            elif item[0] == "duty_result":          # ("duty_result", id, ok, 原因)
                # ⚠️ 回执走 ui 那一侧；不放任「失败静默」是这一条的存在理由。
                # ⭐ 功能使用度：写成没 + **失败原因归成哪一类**（原文不进报告 ——
                #    见 `feature_usage.reason_kind`）。
                _feature("duty.reminder", ok=bool(item[2]),
                         why=feature_usage.reason_kind(str(item[3])))
                fn = getattr(ui, "duty_reminder_result", None)
                if callable(fn):
                    fn(item[1], bool(item[2]), str(item[3]))
            elif item[0] == "recap":                # ("recap", {上一节的回顾})
                fn = getattr(ui, "recap_show", None)
                if callable(fn):
                    fn(item[1], course=str(item[2]) if len(item) > 2 else "",
                       day=item[3] if len(item) > 3 else None)
            elif item[0] == "recap_more":           # ("recap_more", {今天的行})
                # 📄「今天可能讲什么」晚 1–2 秒补进来（课件抽文本在 worker 上跑）
                fn = getattr(ui, "recap_update", None)
                if callable(fn):
                    fn(item[1])
            elif item[0] == "hint":                 # ("hint", 一句话 | "")  ❓ 点拨
                # 空 = 本地 / 失败 / 没内容 -> 退回"课后笔记里能找到"(别让"正在提炼…"挂到 20s 才消)
                fn = getattr(ui, "show_hint", None)
                if callable(fn):
                    if item[1]:
                        fn("💡 " + item[1], 15)
                    else:
                        fn("❓ 已标记 · 课后笔记里能找到这几句", 6)
            elif item[0] == "speaker":             # ("speaker", 字母) 正在流式的这句是谁说的
                # ⭐ S3：**只放字母**（`""` = 主讲 / 没开分离）。悬浮窗先知道、不用等定稿。
                #    ⚠️ `getattr` + `try`：终端没这一槽，AppKit 那边出事也不能打死主循环。
                fn = getattr(ui, "set_live_speaker", None)
                if callable(fn):
                    try:
                        fn(item[1])
                    except Exception:           # noqa: BLE001
                        pass
            elif item[0] == "final":                # ("final", en, zh, asr_raw[, seg[, lat[, term_zh_n[, speaker]]]])
                # ⚠️ `item[4]` … `item[7]` 都用 `len` 守卫：`("final", …)` 这条 tag
                #    有 3 个产出点，加字段是**加法**（下标 1–3 一个没动），老形状照样能读。
                #    `item[5]` = 译文延迟 4 元组 `(zh_first_ms, zh_done_ms, seg_to_zh_ms,
                #    tr_model)`（`tr_latency.TrTimer.done()` 的产物）——
                #    ⚠️ **只有双语档那个产出点给**（见 `_emit`），其余两个是 `None`。
                #    ⭐ #4 B2：`item[6]` = 这句注入的译名条数（`term_zh_n`）—— 同样只有双语档给。
                #    ⭐ S3：`item[7]` = `(Soniox 原始编号, 屏上字母)`；没开分离时是 `("", "")`。
                _lat = item[5] if len(item) > 5 else None
                _tzn = item[6] if len(item) > 6 else None
                _spk = item[7] if len(item) > 7 else ("", "")
                try:                                    # 形状不对当没事发生，绝不打死 drain
                    _raw_spk, _lbl = (str(_spk[0] or ""), str(_spk[1] or ""))
                except Exception:                       # noqa: BLE001
                    _raw_spk, _lbl = "", ""
                if live is not None:
                    live.final(item[1] or item[3], item[2], item[3],
                               seg=int(item[4]) if len(item) > 4 else 0, lat=_lat,
                               term_zh_n=_tzn, speaker=_raw_spk,
                               speaker_label=_lbl)
                # 先更新 fin_seg 再算 clear_draft: 屏上已是更新一段的草稿时, 旧段定稿不碰草稿槽
                _clr = draft_view.on_final(item[4] if len(item) > 4 else None)
                _seg_n = int(item[4]) if len(item) > 4 else 0
                # ⭐ 返回值 = 这一行的**身份号**（悬浮窗铸；终端返回 None）—— 跨段半句合并
                #    靠它定位"尾句那一行"，不靠行号（见 fragment_merge / transcript_view.LineLog）。
                _tok = ui.finalize(item[1] or item[3], item[2],   # 翻译失败时至少显示转录
                                   clear_draft=_clr, speaker=_lbl)
                if _clr:
                    last_draft["en"] = ""           # 草稿已被这句定稿取代 -> ❓ 点拨别再带上它（否则同一句出现两次）
                _ts = writer.append(item[1], item[2], raw=item[3])
                # ⭐ 跨段半句合并（第 4 项，design.md §4）：把这一行喂给记账器；它在本行恰是
                #    某段**首行**且上一段尾句是碎句、gap 又够近时回一份 job。
                #    ⚠️ 走**独立 worker**（不阻塞下面几句）；结果走新 tag `replace`。
                #    ⭐ S3：**换人不并行** —— 这一行的字母与上一行不同就不喂（不同人的话
                #    不许拼成一句）。字母相同时行为逐字不变。
                _same_spk = (_lbl == _row_lbl["lbl"])
                _row_lbl["lbl"] = _lbl
                if (merge_tracker is not None and _tok is not None
                        and _same_spk and trans["mode"] == "both"):
                    try:
                        _job = merge_tracker.on_line(
                            _seg_n, _tok, item[1] or item[3], item[2], _ts,
                            seg_end_punct.get(_seg_n, True))
                    except Exception:               # noqa: BLE001  记账坏了只是少合一次, 绝不打死主循环
                        _job = None
                    if _job is not None:
                        # 触发那一刻的前文窗口快照：**不改 `finals`**（改了会让之后所有请求的
                        # 块对齐下标前移、前缀缓存全废，见 design.md §1.d）。
                        _job["ctx"] = list(finals)
                        merge_stats["triggered"] += 1
                        _merge_inc()                # 先记「忙」再入队：收尾闸门不会漏看它
                        mergeq.put(_job)
                # ⭐ 采集面 ③：`item[1]` 是**矫正后**的英文、`item[3]` 是**原始 ASR**
                #    —— 只有**这里**同时拿得到这一对（`note_segment` 那边没有）。
                #    ⚠️ `note_correction` 自己是 `_safe` 包的，**不可能抛**，
                #       所以放在 `drain()` 里是安全的（这里没有 try/except）。
                if tester is not None:
                    tester.note_correction(item[1], item[3])
                # ⭐ 译文延迟（第 3 项）同样只在这里落地 —— 就在它那句 `final` 旁边。
                #    ⭐ 3.9.8 ⑥：`idle_before_ms` 从 `_tr_idle` 取（与带 `lat` 的 final 一一
                #    对应；空 deque 兜一圈给 None —— 采集少一个数，绝不许打死 drain）。
                if tester is not None and _lat is not None:
                    tester.note_translate(
                        *_lat,
                        idle_before_ms=(_tr_idle.popleft() if _tr_idle else None))
                # 🆕 实时总结：把这一句转给 worker。⚠️ **非阻塞** ——
                #    `drain()` 在主循环里，这里是「不阻塞不变量」管着的地方。
                #    ⚠️ 档位判在**这里**，不是启动时 —— 三档课中可切（见 worker 那段）。
                #    ⚠️ 整段包 `try`：转不过去只是少几条，绝不能让 drain 抛。
                if not lang_gate.no_llm(trans["mode"]):
                    try:
                        summ.feed((writer._n, time.strftime("%H:%M:%S"),
                                   item[1] or item[3], item[2]))
                    except Exception:               # noqa: BLE001
                        pass
            elif item[0] == "replace":              # ("replace", job, en, zh) 跨段半句合并
                # ⚠️⚠️ **绝不复用 `("final", …)`**（design.md §1.e）：那条会重复写 `.md`（违约）、
                #    喂实时总结、计 `livemetrics.final`（污染 seg 分组与回放统计）。
                #    这里只做三件事：原子替换屏上两行、记一条 livemetrics 数字、追加旁路凭据。
                #    ⚠️ 失败（重翻失败 / 行已被别的路径改过）→ 什么都不做，**屏上保持原样**。
                _job, _en, _zh = item[1], item[2], item[3]
                _fn = getattr(ui, "replace_merge", None)
                _ok = False
                if (_en or _zh) and callable(_fn):
                    try:
                        _ok = bool(_fn(_job["tail_tok"], _job["next_tok"], _en, _zh))
                    except Exception:               # noqa: BLE001  drain 无 try/except, 这里自己兜住
                        _ok = False
                if _ok:
                    merge_stats["replaced"] += 1
                    if live is not None:
                        live.replace(_job.get("i", 0), _job.get("j", 0))
                    # 旁路凭据（照 `.lost.jsonl` 那套纪律）。⚠️ 它失败**不代表**屏上没替换。
                    writer.mark_merge(_job.get("tail_ts", ""), _job.get("next_ts", ""),
                                      _en, _zh, gap_s=_job.get("gap_s"),
                                      trigger=_job.get("trigger", ""))
                # ⭐ 3.9.8 ③：这一次合并的**原文**（尾句 / 首句 / 合并结果 / 换没换成功）。
                #    ⚠️ 落在 `_ok` 之后 —— 重翻失败那条也记（`merged_*` 为空、replaced=False），
                #       那正是「翻得好不好」要看的另一半。`note_merge_item` 自己是 `_safe`。
                if tester is not None:
                    tester.note_merge_item(_job, _en, _zh, _ok)
            else:
                # ⚠️ **兜底告警**：往 `streamq` 里加了新 tag 却忘了在 `drain` 加分支时
                #    **出声**，而不是静默丢弃。`drain()` 是**唯一**的 tag 分发点。
                #    ⚠️ 只 `echo`，不做任何可能抛的事 —— 这里没有 try/except。
                echo(f"⚠ drain: 未识别的 streamq tag {item[0]!r}（已丢弃）")
        # 定稿流式期间草稿栏显不显示：屏上草稿是更新一段的就照常显示（判据在 DraftView）。
        # 每轮问一次；悬浮窗只在值变了时才重画。终端没有草稿栏 → 没有这个方法。
        _over = getattr(ui, "draft_over_stream", None)
        if callable(_over):
            _over(draft_view.over_stream())

    def _ctl_set_mode(mode: str) -> None:
        """`mode:` 命令 = 点了悬浮窗那颗胶囊：浮窗的 setter 会重画胶囊并回调 `_on_translate_mode`；
        终端没有胶囊，直接走同一个回调。"""
        fn = getattr(ui, "set_trans_mode", None)
        if callable(fn):
            fn(mode)
        else:
            _on_translate_mode(mode)

    try:
        _wire_debug_ctl(ctl, args=args, version=_VERSION_TXT, running=running, stopping=stopping,
                        trans=trans, queues={"streamq": streamq, "sealedq": sealedq, "finalq": finalq},
                        get_src=lambda: src, get_seg=lambda: seg, get_stream=lambda: stream,
                        get_tester=lambda: tester, set_mode=_ctl_set_mode)
        if ctl.start():
            echo(f"⏱ __CTL__ {ctl.sock_path}")
        elif debug_ctl.enabled():
            echo(f"⚠ 调试通道没起来：{ctl.error}")
    except Exception as e:                          # noqa: BLE001 —— 调试通道绝不挡上课
        echo(f"⚠ 调试通道没起来：{type(e).__name__}: {e}")

    _hear = getattr(ui, "hearing", None)      # 顶栏「在听」小点; 定义在 try 外 —— finally 要用
    _hear = _hear if callable(_hear) else None
    try:
        _dev = {"wall": time.time(), "next": 0.0}
        # 逐块记录（现场采集开着才有）：原始峰值 / 实际增益 / 当场 VAD。见 livemetrics「逐块记录」
        _last_block = getattr(src, "last_block", None)
        # 收音持续数字静音 → 菜单栏 ⚠️（麦克风被静音 / 设备不对时字幕只是一直空着，没有别的症状）。
        # 文件回放不看；系统声在网课暂停时本来就静音，等得久一些。
        _silence_cfg = _SILENCE_WATCH.get(args.source)
        _silence = (SilenceWatch(_silence_cfg[0])
                    if _silence_cfg is not None and callable(_last_block) else None)
        # U1-A 卡顿探针：`tester is None` 时下面所有 `_lp` 守卫都是一次布尔判断，什么都不取。
        _lp = tester is not None
        _tm = time.monotonic
        if _lp:
            tester.set_capture_probe(getattr(src, "cb_probe", None))
        while running.is_set() and not stopping.is_set():
            if _lp:
                _l0 = _tm()
                _lfeed = 0.0
            chunk = src.poll()
            if _lp:
                _l1 = _tm()
            if chunk is not None and len(chunk):
                _layers["capture"] = True            # ⭐ 3.11 E：心跳里的收音层
                # ⚠️ 喂音频**排在 `seg.accept()` 之前**：段尾那一刻 `_utterance_end` 会
                #    `mark_segment()`，它记的是"现在采到多少样本" —— 后喂会让 Soniox 的
                #    段界少这一块，边界附近那句就会归错段（见 `stream_gate.mark`）。
                #    还没退回才喂（`can_feed`）；**建连中也喂**（Soniox 就靠这段接上话）。
                if gate.can_feed():
                    if _lp:
                        _lf0 = _tm()
                    stream.feed(chunk)       # 非阻塞：有界队列，满了丢最旧
                    if _lp:
                        _lfeed = _tm() - _lf0
                seg.accept(chunk)
                if _hear is not None:
                    _hear(seg.is_speaking)        # 顶栏「在听」小点; 只在变了时才动
                if tester is not None:
                    tester.note_chunk(chunk)
                if callable(_last_block):
                    _p, _g = _last_block()
                    if live is not None:
                        live.block(_p, _g, seg.last_ratio, len(chunk))
                    _sv = _silence.feed(_p, len(chunk)) if _silence is not None else None
                    if _sv == "silent":
                        _layers["silence_s"] = float(_layers.get("silence_s") or 0.0) + 0.5
                        notify(_silence_cfg[1], True, src="收音")
                    elif _sv == "back":
                        notify("收音恢复了", False, src="收音")
            # ⭐ Soniox 退回：**整节课只报一次**（`take_notice` 自己记账），走现有
            #    `("notice", (文案, warn, 补充))` 通道 —— 不新增 tag（R28）。
            #    两道闸从那之后自动放开（`allow_local()`），下一段起本地照常。
            _rt = gate.take_notice()
            if _rt:
                streamq.put(("notice", (_rt, False, "")))
            if _lp:
                _l2 = _tm()
            #    退回后屏上也回到本地的样子：本地按 VAD 段出句，短尾巴并行会把本地短句并掉。
            if _tail["on"] and gate.fell_back:
                _tail["on"] = False
                ui.set_tail_merge(False)
            drain()
            ctl.poll()      # 调试通道：命令只在这里（主线程）执行；耗时算进 `drain` 那一步
            if _lp:
                _l3 = _tm()
            if src.is_done():
                break
            _lid_tick(lid, _lid_ask, ui, stopping, tester,
                      lambda m, warn=False: notify(m, warn, src=""), on_continue=gate.resume)
            if time.monotonic() >= _dev["next"]:
                _dev["next"] = time.monotonic() + DEVICE_CHECK_S
                check_clock_and_device(src, args.source,
                                       lambda m, warn=False: notify(m, warn, src=""), _dev,
                                       on_wake=_on_wake_net)
                if tester is not None:
                    # ⭐ 3.10：⏱ 设备便宜样本 —— 搭这个 2 s 定时器；内部每 10 分钟
                    #    才真采一次（没到间隔就是一次单调钟比较，零开销）。
                    tester.note_device_tick()
            # ⚠️ 判据是 `drives_appkit`（**UI 对象自己说的**），不是 `args.ui`：见收尾
            #    `_spin` 里那段同款说明 —— `_load_overlay` 失败时会**静默回退**
            #    `TerminalUI()`，那时 args 还写着 overlay → 每轮调一个空 pump、
            #    **一次 sleep 都没有 → 整节课纯烧 CPU**。（2026-09-28 OCR 审计发现；
            #    收尾那处当天已改，主循环这处漏了。）
            if _lp:
                _l4 = _tm()
            if getattr(ui, "drives_appkit", False):
                ui.pump()
                if _lp:
                    # 「派发 + 干活」算 pump；刻意让步那段（`loop_times[2]`）不算
                    _l5 = _tm()
                    _lt = getattr(ui, "loop_times", None)
                    _ly = _lt[2] if _lt is not None else 0.0
                    _lpump = max(0.0, (_l5 - _l4) - _ly)
                    _lev = getattr(ui, "loop_event", None)
            else:
                time.sleep(0.005)
                if _lp:
                    _lpump = 0.0
                    _lev = None
            if _lp:
                # 各步 = 相邻时间戳之差（accept 含 chunk 分支里除 feed 外的全部）；pump 不含让步
                _lacc = max(0.0, (_l2 - _l1) - _lfeed)
                _ltot = (_l1 - _l0) + _lfeed + _lacc + (_l3 - _l2) + (_l4 - _l3) + _lpump
                if _ltot >= LOOP_STALL_S:
                    tester.note_loop(_ltot, ((_l1 - _l0), _lfeed, _lacc, (_l3 - _l2),
                                             (_l4 - _l3), _lpump), _lev)
    except KeyboardInterrupt:
        echo("\n⏹ 手动停止")
    finally:
        # 收尾一开始就置停机标志 —— 覆盖**所有**进入收尾的路径(文件播完 / ✕ /
        # Ctrl+C)。它同时是问答的"别再往 streamq 写了"判据: 收尾等的是
        # all_settled(), 而 streamq 是它的五个输入之一, 答案还在流就会一直
        # 等不到(实测密集流把 0.38s 拖到 15.2s)。
        # ⚠️ 判据**不能**用 running: running 要到下面内层 finally 才清, 收尾
        # 期间它一直是 set, 守卫等于没写。
        stopping.set()
        if _hear is not None:            # 停了就别再亮着「在听」(收尾那 15 s 窗口还在)
            try:
                _hear(False)
            except Exception:                       # noqa: BLE001
                pass
        # ⚠️⚠️ **不再先撤悬浮窗**（2026-09-28 把这个决定反过来）。
        #    原来关它的理由是「后面要等冲刷 + 阻塞问是否存笔记，窗口留着不动 =
        #    点了 ✕ 也卡死」。那个理由**只在收尾阻塞主线程时才成立** —— 现在收尾
        #    搬到 worker、主线程继续 pump，窗口留着不但不卡，它还是**唯一的退出口**：
        #      · ✕ 在窗口上；
        #      · 而 `cl` 从终端起的是普通进程，activation policy 又是 `.accessory`
        #        （`overlay.show` 里设的）→ **不出现在「强制退出」窗口里**。
        #        实测作者在收尾卡住时连找都找不到它，只能强退。
        #    `close()` 仍然要调，但挪到收尾**真正结束**之后（见下面 `_close_ui`）。
        # ⚠️ 必须包住: src.close() 抛异常的话, 下面的 seg.flush() / finalq 排空 /
        # writer.close()(会话落盘 + Obsidian 写入 + 精修)**全部会被跳过** ——
        # 与"落盘才是不能丢的事"这条核心约定直接冲突。
        # 上面 probe 阶段的 probe_src.close() 就是包了 try/except 的(作者已知它会抛)。
        # (2026-09-24 OCR 全量审计发现。)
        # ⭐ 先冻结「停采时刻」再关采集源：`capture_block()`（收尾时写报告）要拿
        #    这段时间戳算尾部缺口。用写报告的时刻会把正常收尾（flush/定稿排空，
        #    15–25 s，失败时无上限）算成录音缺口。
        try:
            if tester is not None:
                tester.note_capture_stop()
        except Exception:                           # noqa: BLE001
            pass
        try:
            src.close()
        except Exception:                           # noqa: BLE001
            pass
        # ---- 统一冲刷: 文件播完 / ✕ / Ctrl+C 走同一条路 ----
        # 旧代码只在"文件播完"才冲刷, 手动停止会把分段器里在途的整句话
        # (最多 12s 音频)直接丢掉 —— 实测 SIGINT 复现; 而冲刷等待只看队列,
        # carry 半句与强制送出的 LLM 输出都在队列之外, 竞态下文件尾也会丢句
        # (57.5s 切点实测复现)。现在: 冲刷分段器 + 等定稿线程真正空闲。
        # ⚠️ running 在等待期间必须保持 set, 否则定稿线程直接退出不干活。
        # 外层 try/finally 保证用户在等待中再按一次 Ctrl+C 也会走到 writer.close。
        try:
            seg.flush()
            # 收尾诊断: 句尾有没有被切、有没有整段丢掉。一切正常时 report() 为空串,
            # 不产生噪音; 有数就说明这节课的转录值得回头看那几处。
            _diag = seg.report()
            if _diag:
                echo(_diag)
            # ⭐ Soniox 收尾：**先**把流里那半句 flush 出来（`on_sealed` 只入队），
            #    再投哨兵。顺序反过来 = `final_worker` 见到 `_QUIT` 就 break，
            #    `sealedq` 里剩下的封口句全丢（和 `seg.flush()` 那一处的纪律同源）。
            #    ⚠️ 排在 `seg.flush()` **之后**：flush 会把最后那半句的音频交给
            #       `_utterance_end`，此时流还活着 -> 本地那道闸仍关着，尾巴不会做两遍。
            hidden_switch.clear()         # 下课了：暗号变回普通文字
            if _sem is not None:
                _sem.stop()               # 先停：别在收尾 flush 的同时又封一句
                if live is not None:
                    live.event("semantic_seal_summary", **_sem.stats)
                if tester is not None:
                    tester.note_block("semantic_seal", dict(_sem.stats))
            if gate.on:
                _drafts_done.set()        # 草稿轮询线程先停（别再往 `drafts` 里放）
                gate.stop()               # 内部 `stream.stop()`：最多等 finish_wait_s
            finalq.put(_QUIT)
            _wake_fw.set()
            deadline = time.monotonic() + 15
            _settled = False
            # ⚠️ `all_settled` 只看 finalq/streamq/drafts/busy/carry 五项 —— Soniox 的
            #    `sealedq` 是**第五**条队列，漏了它会在还有封口句没上屏时提前收摊
            #    （`gate.on` 为假时它恒为空，判据与改前逐字一致）。
            while time.monotonic() < deadline:
                drain()
                ctl.poll()                 # 收尾等待里调试通道也要有人取命令
                if (all_settled(finalq, streamq, drafts,
                                busy["on"] or merge_pending(), carry["text"])
                        and sealedq.empty()):
                    time.sleep(0.25)
                    if (all_settled(finalq, streamq, drafts,
                                    busy["on"] or merge_pending(), carry["text"])
                            and sealedq.empty()):
                        _settled = True
                        break
                time.sleep(0.02)
            drain()
            if not _settled:
                # ⚠️ 静默丢句是这里最坏的形状（2026-10-01 审查 F6）：15 秒一到、
                #    `running.clear()` 之后 final_worker 退出，finalq 里剩的**没人处理**，
                #    会话记录里直接少几句且一个字都不说。出声（qsize 含 `_QUIT`，
                #    只说"约"）。
                echo(f"⚠ 收尾等了 15 秒还没清完 —— 队列里约 {finalq.qsize()} 句没处理完"
                     f"（这些句子不会进会话记录/笔记）")
        finally:
            running.clear()
            # ⭐ 3.9.7 省电：把还**阻塞在队列上**的后台线程叫醒收摊。
            #    ⚠️ 只在 `running.clear()` **之后**投 —— 不早投就不会改变收尾时序
            #       （`all_settled` 那 15 s 窗口里这些 worker 照常干活、照常入队）。
            #    `properq`/`answerq`/`hintq` 的循环体本来就认 `None` 哨兵；
            #    `mergeq` 的哨兵排在已入队的 job **之后**，先做完再退（`_merge_inflight`
            #    不会因为早退而永远 >0 → 不会把 `all_settled` 拖到 15 s）。
            for _q in (properq, answerq, hintq, mergeq):
                try:
                    _q.put_nowait(None)
                except Exception:                        # noqa: BLE001
                    pass
            try:
                latest.stop()                            # 叫醒 `partial_worker` 的 `take()`
            except Exception:                            # noqa: BLE001
                pass
            try:
                tails.clear()                            # 段尾转录交接处：下课就丢，别留到下一节
            except Exception:                            # noqa: BLE001
                pass
            try:
                draft_tr.stop()                          # 叫醒草稿译文线程的 `step()`
            except Exception:                            # noqa: BLE001
                pass
            if any(draft_stats.values()):             # 草稿译文: 丢了几条/让路几次/出错几次(全零不打印)
                echo(f"📝 draft_stats: {draft_stats}")

            def qa_snapshot():
                """「我问过什么」交给笔记(Phase 4)。⚠️ 在 qa_lock 下**拷贝一份**:
                answer_worker 是 daemon 且**从不 join**, 收尾时它可能正卡在
                translator.answer() 里, 回来仍会往 history 追加 —— 传活引用等于让
                writer 边写边看它改。⚠️ 做成函数而不是先取好: close() 里还要等
                用户回答"是否保存"再精修, 早取会漏掉这段时间里回来的那一条问答。
                """
                with qa_lock:
                    return list(qa["history"])

            # ══ 收尾（2026-09-28 重排）══════════════════════════════════════
            # 原来这一整段同步跑在**主线程**上，而主线程就是 AppKit 的 run loop 线程
            # → 界面冻死、退不掉。实测：一节 579 句的 tut 跑完后挂了 4 小时 12 分，
            # 作者只能强制退出（而 `.accessory` 的进程连强制退出窗口里都没有）。
            #
            # `[官方]` Mac App Programming Guide「Don't Block the Main Thread」逐字:
            #   "never use the main thread to perform long-running or potentially
            #    unbounded tasks, such as tasks that require network access"
            # 精修实测 11 分钟（579 句 ÷ 30 一批 = 20 批）—— **那是 2026-10-12 之前**，
            # 精修现已默认不跑；但复习层 / 提示层照旧跑在这条 worker 上，纪律不变。
            #
            # 现在分两段：
            #   ① 问「存不存」—— **留在主线程**。两条硬约束：worker 里做 `input()`
            #      会偷走后续输入（实测）；且 AppKit 只能主线程碰。Overlay 自己
            #      pump，所以这几秒窗口一直是活的。
            #   ② 重活进 worker，**主线程继续 pump** 到它结束。窗口全程留着 = ✕ 有效。

            def _ui_progress(stage, done_, total):
                """⚠️ **从工作线程被调** —— 只许往 UI 的队列里塞，不许碰 AppKit。"""
                fn = getattr(ui, "wrapup_progress", None)
                if fn is not None:
                    fn(stage, done_, total)

            def _ui_gone() -> bool:
                """用户把窗口关了吗（Overlay 的 ✕）。TerminalUI 没有这个概念。"""
                return bool(getattr(ui, "_closed", False))

            # ⭐ 3.10：**收尾期间的睡醒探测** —— 收尾没有上课那条 2 s 保安线程
            #    （`check_clock_and_device` 随主循环一起退了），而收尾恰恰是
            #    "纯等待 + 网络"最密的一段。搭在 spinner 的 tick 上，不另起线程。
            _wake = power.WakeWatch()

            def _spin(until) -> None:
                """守着 pump 等 `until()` 为真，或用户关窗。逻辑在 `spin_until`（可测）。

                ⚠️⚠️ **这一步就是"不冻主线程"本身** —— 没有它，收尾期间窗口是死的，
                   ✕ 按不动，`terminate:` 也收不到。
                ⚠️ 判据是 `drives_appkit`（**UI 对象自己说的**），不是 `args.ui`：
                   `_load_overlay` 失败时会**静默回退** `TerminalUI()`，那时 args 还写着
                   overlay → 每轮都调一个空 pump、**一次 sleep 都没有 → 纯烧 CPU**。
                   （2026-09-28 OCR 审计发现。）
                ⚠️ "窗口一进来就是关的"那种情况见 `spin_until` 的 docstring —— 那正是
                   测试报告整整一周没写成的根因。"""
                appkit = bool(getattr(ui, "drives_appkit", False))

                def _tick() -> None:
                    if appkit:
                        ui.pump()
                    else:
                        time.sleep(0.02)
                    ctl.poll()             # 收尾等待里调试通道也要有人取命令
                    # ⭐ 3.10：每轮看一眼**墙钟跳变**（睡过一觉就跳一大截）——
                    #    睡过去再醒来时，收尾里那些网络步骤多半已经失败/超时了，
                    #    这里立刻把它们（有界地）补推一把。机制与
                    #    `check_clock_and_device` 同源；不用 NSWorkspace 通知的
                    #    理由逐字在那条函数里（通知靠 run loop 投递，终端模式没有）。
                    if _wake.check():
                        retry_pending_uploads(
                            reason=f"睡醒 {_wake.sleep_seconds:.0f}s")

                spin_until(until, _tick, _ui_gone)

            save, give_up, _box = True, False, {}
            # ⚠️ 没设笔记库就**不问**「存入 Obsidian 吗？」—— 那是在问一件做不到的事
            #    （2026-10-12 朋友实测：点了「存」，结论卡 3 秒就关，她以为存好了，
            #    好几节课都没笔记）。改成直接开卡，结论留着等她点关闭（见下面 `_hold`）。
            _plan = _wrapup_plan(writer.enabled, writer.writes_notes, writer.mode)
            _no_notes = _plan == "notice"
            if _no_notes:
                if _wrapup_route(ui, _ui_gone()) == "ui":
                    _open = getattr(ui, "wrapup_open", None)
                    if callable(_open):
                        _open()
            elif _plan == "ask":
                if _wrapup_route(ui, _ui_gone()) == "terminal":
                    # 窗口已经关了（✕ = 正常停止）或这个 UI 没有卡 —— 走终端那条，
                    # 它对超时 / EOF 一律**默认存**。理由见 `_wrapup_route` 的 docstring。
                    ans = _ask_save_notes(writer.count, writer.save_where)
                else:
                    # ⚠️ 返回**只有 `True`/`False`**（2026-09-30 起）——「问话期间关窗」
                    #    不再是第三种答案（那时 `None` → `give_up` → **整节课没笔记**）。
                    #    它现在按「存」走，理由见 `Overlay.ask_save` 的 docstring：
                    #    一个朋友就是这么丢了一节课的笔记。
                    ans = ui.ask_save(writer.count, where=writer.save_where)
                save = bool(ans)
                # ⚠️ `give_up` = 用户**显式说了不要**这份笔记（终端答 `n` / 卡上点「不存」）。
                #    它与「关窗」**不是一回事** —— 关窗现在按存走。
                #    ⭐ 这条路的意图写在下面 `else:` 那段注释里（原文）：
                #    「用户已经说了不要这份笔记，这时候再花他的钱去合成章节是错的」
                #    —— 所以它跳过整段收尾（不精修、不写笔记），只关文件。
                give_up = (ans is False)
                if give_up and tester is not None:
                    # 不然下次开机 `resume_pending_notes` 会把它当成「收尾被打断」补出来
                    tester.journal_note_skipped()

            # ⭐ 一些事儿：下课把**漏处理的一次性确认**（原型 §④，挂在收尾这条路上）。
            #    ⚠️ 位置：`ask_save` 之后、`writer.close()` 之前的 worker **之前** ——
            #       `obsidian_writer` 渲染笔记时要读决定（旁路文件），所以决定必须先落。
            #    ⚠️ 超时不是错误：没确认的不写任何地方，笔记里标「未确认」。
            if not give_up:
                _dw = getattr(ui, "duty_wrapup", None)
                if callable(_dw):
                    try:
                        _n_dw = _dw(duty_board.items(), timeout=20.0)
                        if _n_dw:
                            echo(f"📌 一些事儿：收尾确认了 {_n_dw} 条")
                    except Exception as e:                    # noqa: BLE001
                        echo(f"⚠ 一些事儿收尾汇总失败（笔记照写）："
                             f"{type(e).__name__}: {str(e)[:60]}")

            _cancel = threading.Event()
            _spawned = None   # ⚠️ `give_up` 那条路进不了下面那块，收口处要读它
            if not give_up:
                # ⚠️ 2026-10-12 起**卡上不再有 [跳过精修] 那个按钮**（精修默认不跑，
                #    按钮没意义了）—— `wrapup_begin` 留着当口子，调用点不动。
                # ⚠️ 但 `_cancel` **仍然要建、要传下去**：Ctrl+C 靠它，
                #    `writer.close(cancel=…)` 在批次边界放弃精修与复习层。
                _ui_begin = None if _no_notes else getattr(ui, "wrapup_begin", None)
                if callable(_ui_begin):
                    _ui_begin(_cancel)
                # ⭐ 3.11：卡片上的阶段清单从这里开始。`sessions/` 早在课上逐句落盘了，
                #    「保存逐句记录」这一段直接算完成；收尾这条路上卡着的是后面四段。
                _np_say = getattr(ui, "wrapup_progress", None)
                _np_course = str(getattr(writer, "_course", "") or "")
                # ⭐ 3.11：把课号交给卡（ETA 历史按课号分桶）。UI 自己不许去问 writer。
                try:
                    ui._np_course = _np_course
                except Exception:                         # noqa: BLE001
                    pass
                _np_t0 = time.monotonic()
                if callable(_np_say):
                    _np_say("save", 1, 1)
                    _np_say("base", 0, 1)
                _done = threading.Event()
                # ⭐ 3.11 F：收尾**后台化** —— 把笔记交给一个脱离父进程的 worker，
                #    主进程写完 `sessions/` 就能退、把单实例锁放掉（下一节随时能开）。
                #    ⚠️ 这里是**分岔**，不是替代：派生不成功就走下面原来那段（今天的
                #       行为一个字不变）。判据见 `_spawn_note_worker`：开关、档位、
                #       有没有可读的会话文件，任何一条不满足都返回 None。
                _spawned = _spawn_note_worker(
                    writer=writer, ui=ui, stem=getattr(writer, "session_path", None),
                    qa_snapshot=qa_snapshot, live_pool=live_pool,
                    course=_np_course, api_key_val=api_key_val,
                    trans=trans, args=args, echo=echo)

                def _wrap():
                    try:
                        # ⭐ 实时总结先收尾：**必须在 `writer.close()` 之前**。
                        # ⚠️ 理由不是顺序好看 —— `AtomWriter` 的 `_handle()` 发现句柄为
                        #    `None` 会**重新打开文件写入**（`atom.py` 那条 `_closed` 判据
                        #    是这一轮才加的）。在 `writer.close()` 之后再产原子 =
                        #    **静默重开 + 泄漏句柄**（原 `main.py` 内联那版就有这个暴露面）。
                        # ⚠️ 它自己带 `timeout_s` 兜底；这里再包一层 `try` 是因为
                        #    **收尾失败绝不能连累笔记**（笔记才是这一节课的主产物）。
                        try:
                            summ.finish(timeout_s=SUMMARY_FINISH_S, cancel=_cancel)
                        except BaseException as e:        # noqa: BLE001
                            echo(f"⚠ 实时总结收尾失败（笔记照写）："
                                 f"{type(e).__name__}: {str(e)[:80]}")
                        # ⚠️ 档位课中可以切换：构造 writer 时算的 `_cloud_notes` 会过期。
                        #    收尾这一刻是 raw / zh，就清掉 key —— 否则复习层仍会发请求。
                        try:
                            if lang_gate.no_llm(trans.get("mode")):
                                writer._key = None
                        except Exception:             # noqa: BLE001
                            pass
                        _box["msg"] = writer.close(ask=lambda n: save,
                                                   qa=qa_snapshot,
                                                   on_progress=_ui_progress,
                                                   cancel=_cancel)
                        # ⭐ 2026-11-10：进程内路径（`CLASSLIVE_NOTE_WORKER=0`）也要
                        #    说出「笔记是残次的」—— 否则回滚开关一开，降级判据整体失效。
                        try:
                            # 没写出笔记（没设库 / close 早退）就谈不上「降级」。
                            if getattr(writer, "vault_path", ""):
                                _st = writer.note_stats()
                                _rs = _owmod.review_state(
                                    _st, expected=bool(getattr(writer, "_key", None)),
                                    cancelled=bool(_cancel.is_set()))
                                if _rs in ("failed", "partial"):
                                    _box["msg"] = (str(_box["msg"] or "")
                                                   + f"\n   ⚠ 笔记降级：复习层 "
                                                     f"{int(_st.get('review_ok') or 0)}/"
                                                     f"{int(_st.get('review_total') or 0)}"
                                                     f"（{_rs}）")
                        except Exception:                 # noqa: BLE001
                            pass
                        # ⭐2：本课候选词池那一行也走**现成通道**（收尾卡/终端串）——
                        # 不新建 UI。⚠️ 追加而不是新 print：收尾卡里只有这一段文字，
                        # 分开 print 在终端会跟卡片错位。**失败绝不影响收尾**。
                        try:
                            if live_pool is not None:
                                _box["msg"] = (str(_box["msg"] or "")
                                               + "\n   " + live_pool.report())
                        except Exception:                 # noqa: BLE001
                            pass
                    except BaseException as e:            # noqa: BLE001
                        _box["err"] = e
                    finally:
                        _done.set()                       # ⚠️ 不置的话主线程等到天荒
                if _spawned is None:
                    threading.Thread(target=_wrap, daemon=True).start()
                else:
                    # ⭐ 3.11 F：笔记已经交给后台 worker 了。
                    #    · `_done` 立刻置位 —— 主线程不必也没法等它（它在另一个进程里）；
                    #    · 实时总结仍在**本进程**收尾（它写的是这节课的纲要文件，不是笔记）；
                    #    · 失败的兜底是 `note_jobs` 的收工状态 + 下次启动
                    #      `resume_pending_notes`（§4.3 表里那一格）。
                    _done.set()
                    # ⚠️ 不许在主线程上同步跑：最后一章的合成要调模型，11-17 实测 18 s
                    #    （16:16:09 交给后台 → 16:16:27 写完 chapters），这期间窗口不 pump
                    #    = 点完「保存」整张卡冻住。丢进线程 + `_spin`，同测试报告那段。
                    def _summ_finish():
                        try:
                            summ.finish(timeout_s=SUMMARY_FINISH_S, cancel=_cancel)
                        except BaseException as e:        # noqa: BLE001
                            echo(f"⚠ 实时总结收尾失败（笔记照写）："
                                 f"{type(e).__name__}: {str(e)[:80]}")
                    _thsf = threading.Thread(target=_summ_finish, daemon=True,
                                             name="summary-finish")
                    _thsf.start()
                    try:
                        _spin(lambda: not _thsf.is_alive())
                    except KeyboardInterrupt:             # 第一次 Ctrl+C：让总结在批次边界停，不丢笔记
                        _cancel.set()
                        _spin(lambda: not _thsf.is_alive())
                    # `_spin` 在窗口被关时会提前返回 —— 那时主线程不用 pump 了，
                    # 直接等它写完（有界：finish 自带 SUMMARY_FINISH_S），别让 daemon 线程随进程退出被掐断。
                    _thsf.join(SUMMARY_FINISH_S + 5)
                    # ⚠️ 必须给一句文案：`wrapup_done(_ok, msg or "收尾结束")` 在没有 msg
                    #    时会把卡片上的「已交给后台」**覆盖成「收尾结束」** —— 而笔记
                    #    其实还没写出来（假话）。见下面 `_done_ui` 那个调用点。
                    _box["msg"] = handoff_msg()
                # ⚠️⚠️ **Ctrl+C 打不到 worker 上** —— Python 的信号 handler 只在主线程跑
                #    （PEP 475），所以中断永远落在这一句 `_spin` 里。不接住的话异常从这里
                #    穿出去，进程立刻退出，**把正在写盘的 daemon worker 连同写到一半的
                #    笔记一起杀掉** —— 那正是 `obsidian_writer` 里那两处
                #    `except KeyboardInterrupt` 要防的事，而它们**在真实流程里收不到中断**
                #    （只有 `rebuild_note.py` 那种同步调 `close()` 的路径才收得到，
                #     所以 `tests/test_wrapup.py` 全绿也说明不了这条）。
                #    （2026-09-28 OCR 审计发现。）
                #    → 第一次 Ctrl+C：置 `_cancel`，让它在**批次边界**停下来、**笔记照写**。
                #      第二次：真要立刻走，放它抛。
                while True:
                    try:
                        _spin(_done.is_set)
                        break
                    except KeyboardInterrupt:
                        if _cancel.is_set():
                            echo("\n⏹ 强制退出 —— 笔记没写完，逐句日志仍在 sessions/")
                            raise
                        _cancel.set()
                        echo("\n⏹ 已请求跳过剩下的收尾步骤，正在把笔记写出来…"
                             "（再按一次 Ctrl+C 强制退出，笔记不会写）")
                if "err" in _box:
                    # ⚠️⚠️ **这里原来是一句 `raise _box["err"]` —— 2026-09-30 全量 OCR
                    #    审查发现它把后面整段都跳掉了**：
                    #      · `tester.finish()`（**测试报告 + 9 MB 音频不会上传**）
                    #      · `wrapup_close()`（收尾卡留着不走）
                    #      · `_auto_update_on_exit()`
                    #    而且异常一抛，下面那句 `_ok = "err" not in _box` **永远算不到
                    #    False** → 「失败留住」那条分支与 `wrapup_done(False, …)`
                    #    **不可达** —— 一个「失败要留住给用户看」的设计被它自己废掉了。
                    #    ⚠️ 触发条件是现实的：`writer.close()` 抛（磁盘满 / vault 写不进 /
                    #       精修崩）。
                    #    → 改成**不出声地继续**：错误照旧留在 `_box` 里，
                    #      交给下面那条 `_ok=False` 的路（它本来就是为这个场景写的），
                    #      外加一行给终端/日志。
                    echo(f"⚠ 收尾失败（笔记可能没写成）："
                         f"{type(_box['err']).__name__}: {str(_box['err'])[:120]}")
            else:
                # ⚠️ **放弃路径**（问话时被关窗）：上面整块被跳过 → `writer.close()`
                #    不会跑，所以实时总结的写入器也没人关。
                # ⭐ `close()` **只关文件、一个模型都不调** —— 用户已经说了不要这份笔记，
                #    这时候再花他的钱去合成章节是错的。
                # ⚠️ 包 `try`：这条路上笔记本来就没写，更不该因为关个句柄而崩。
                try:
                    summ.close()
                except BaseException as e:                # noqa: BLE001
                    echo(f"⚠ 实时总结关闭失败：{type(e).__name__}: {str(e)[:80]}")
                # ⭐ 说一声这段去哪了、怎么补（`_gave_up_hint` 的 docstring）。
                _card, _term = _gave_up_hint(getattr(writer, "session_path", None),
                                             args.course, writer.count)
                if _term:
                    echo(_term)
                    _box["msg"] = _card

            msg = _box.get("msg", "")
            if msg:
                echo(msg)

            # ---- 结论：成功自动退，失败留住 -------------------------------
            # ⚠️ 判据**只看 worker 有没有抛异常** —— 不能拿 `bool(msg)`。
            #    `close()` 有两条**合法的空返回**：① `not enabled or not session_path`；
            #    ② 零句又无问答（麦克风故障 / 开课十几秒就退 —— `close()` 那段注释里
            #    明说这是真实场景）。拿 `bool(msg)` 判会把它们当成失败：卡上打
            #    「⚠ 收尾失败」（**其实什么都没失败**），还卡在「失败留住」等用户
            #    点关闭；而重构前那两条是**静默成功退出**的。
            #    （2026-09-28 OCR 审计发现。）
            _ok = "err" not in _box
            # ⭐ 3.11：给进度模型收口 + 把本次各阶段耗时写进历史（卡片「预计还要」的样本）。
            #    ⚠️ **后台模式不记**：这一节从没在本进程量过任何一个阶段的耗时，
            #       收口写进去的是一份"几乎全是 0"的假样本 —— ETA 会被它带偏。
            try:
                _npf = (locals().get("_np_say") and _spawned is None
                        and getattr(ui, "wrapup_progress_finish", None))
                if callable(_npf):
                    _npf(_ok)
            except Exception:                             # noqa: BLE001
                pass
            _done_ui = getattr(ui, "wrapup_done", None)
            if _done_ui is not None:
                _done_ui(_ok, msg or ("收尾失败" if not _ok else "收尾结束"))
            # 没生成笔记那句（「下次在面板上点笔记库」）和失败一样要留住 —— 3 秒没人读得完。
            _hold = _wrapup_hold(_ok, _plan, msg)
            if not _hold:
                # 让「已写入 …」在屏上留 3 秒 —— 一闪而过等于没说。
                _t3 = time.monotonic() + wrapup_dwell_s(bool(_spawned))
                _spin(lambda: time.monotonic() >= _t3)
            else:
                # ⚠️ **失败不自动退**（作者 2026-09-28 定的口径）：留到他看见为止。
                #    没库那句同理（2026-10-12）。
                #    出口有两个：卡上的「关闭」，或直接关窗口。
                _ack = getattr(ui, "wrapup_acknowledged", None)
                if _ack is not None:
                    _spin(_ack)
            if tester is not None:
                # ⭐ 七格采集面里那两格「整块快照」—— 收尾一次性交出去。
                #    ⚠️ 都走 `note_block`（它自己 fail-soft），且**只读**：
                #       `src.stats()` 给的是归一化器内部那个 dict 本身，不拷贝。
                #    ⚠️ `norm` 描述的是**归一化之前**的电平 —— 与 `report.audio`
                #       里那组（量的是**之后**）是两组不同的数，别混。
                tester.note_block("norm", src.stats())
                tester.note_block("vad", dict(getattr(seg, "diag", {}) or {}))
                # ⭐ 采集面 ④：术语注入条数。两个引擎**各有一份**（云端/本地），
                #    合并起来 —— 谁跑的就在谁那份上累加，另一份是空的。
                #    ⚠️ 用 `getattr` 而不是直接取：老引擎对象/替身可能没有这个属性。
                _tm = {}
                for _t in (cloud_tr,):
                    for _k, _v in (getattr(_t, "term_stats", None) or {}).items():
                        _tm[_k] = _tm.get(_k, 0) + _v
                tester.note_block("terms", _tm)
                # ⭐ 2026-11-30：翻译请求的连接计时（新建 / 复用、握手、响应头）—— 拆中国区首字慢在哪。
                try:
                    _net = cloud_tr.net.block() if cloud_tr is not None and hasattr(cloud_tr, "net") else {}
                    if _net:
                        tester.note_block("net_tr", _net)
                except Exception:                         # noqa: BLE001
                    pass
                # ⭐ 3.10：Soniox 实时流的生产量具（engine / 退回原因 / 封口句数 + 上移
                #    延迟 / 术语进 context 数与被截数）。这是"没有它，后面所有优化都是
                #    感觉变好了"那一格 —— 理由见 `stream_asr.StreamASR.metrics()`。
                #    ⚠️ 没建流（`stream is None`）就不写 —— `blocks.stream` 缺席 =
                #       这节课没用 Soniox（与"采不到"区分开）。
                if stream is not None:
                    try:
                        tester.note_block("stream", stream.metrics())
                    except Exception:                     # noqa: BLE001
                        pass
                # ⭐ 采集面 ⑤：实时总结的只读快照。⚠️ 口径对齐离线探针的
                #    `metrics.json`（能对上的字段名逐字一致）；对不上的那几项
                #    它**刻意不返回**，别在这里补 —— 见 `LiveSummarizer.stats()`。
                tester.note_block("live", summ.stats())
                # ⭐ 一些事儿（2026-10-17）：认到几条 / 记下几条 / 忽略几条 / 推算几条。
                #    ⚠️ 只读快照，不参与任何判定（同 `live` 那一格）。
                tester.note_block("duty", _duty_stats())
                # ⭐ 3.10.6：Jev 最后一次失败的原因（provider + 异常）—— 全失败时
                #    笔记页脚与 report 都能回答「是 401、429 还是连不上」。
                try:
                    import keypoints as _kpmod
                    # ⭐ 3.11：除「最后一次失败」外，带**调用数 / 失败数** ——
                    #    11-03 那节 20 条失败，只有这一格能说明「是全都失败还是偶发」。
                    #    ⚠️ 一次都没调 → `{}`，**不建空块**（缺席 = 这一课没用到 Jev，
                    #    与「调了 0 次」在面板上同义）。
                    _jev_st = _kpmod.stats()
                    if _jev_st:
                        tester.note_block("jev", _jev_st)
                except Exception:                     # noqa: BLE001
                    pass
                # ⭐ 3.11：复习层（`note_v2.review`）的分块成败 —— 11-03 8 块全失败，
                #    成品层直接消失，报告里却一个字都没有。`review_ok/total` 从
                #    进度回调拿总块数，成败从 `chunk_stats` 拿（见 `note_stats()`）。
                try:
                    tester.note_block("review", writer.note_stats())
                except Exception:                     # noqa: BLE001
                    pass
                # ⭐ 三档句数（2026-11-02）：页脚「N 句」与转录块数对不上时，差额在这一格里。
                try:
                    tester.note_block("counts", writer.entry_counts())
                except Exception:                     # noqa: BLE001
                    pass
                # ⭐ 第 4 项：跨段半句合并的计数。`failed` = 触发了却没换成
                #    （重翻失败 / 超时 / 行已被别的路径改过）—— 从两个计数器算出来，
                #    不另立一个可能不同步的真源。
                tester.note_block("merge", {
                    "triggered": merge_stats["triggered"],
                    "replaced": merge_stats["replaced"],
                    "failed": max(0, merge_stats["triggered"] - merge_stats["replaced"])})
                # ⭐ 3.9.8 ①：能耗 / 唤醒 / 供电（开课时 `TestSession.__init__` 已取第一次
                #    快照，这里取第二次并关掉最后一个分桶）。屏幕刷新率从悬浮窗现读 ——
                #    热档让步就是按它算的，报告里没有它就看不懂"泵每轮等了多久"。
                _hz = None
                try:
                    _hz = getattr(ui, "screen_hz", None)
                except Exception:                         # noqa: BLE001
                    _hz = None
                tester.note_block("energy", tester.energy_block(_hz))
                # ⭐ 3.9.8 ④：收音断档（墙钟 vs 实际音频秒）。⚠️ 用 time.time ——
                #    monotonic 在系统睡眠时不走，而"睡过去了、中间没声音"正是它要抓的。
                tester.note_block("capture", tester.capture_block())
                # ⭐ 3.10：设备/环境块（start 在开课时 / ⏱ 样本搭 `_dev` 定时器 /
                #    end 在这里）。end 里含**我们自己的体积扫描**（sessions/ ·
                #    ~/.classlive/ · ~/models/ + 顶层前 5 大）—— 后台线程 + 5 s
                #    预算，超了 `partial: true`，绝不卡收尾。
                tester.note_block("device", tester.device_block(src))
                # ⭐ 译文超出档位行数的次数/分母 —— 原来只在 `transcript_view` 里自增、
                #    哪儿都不导出，「F 只有 ≈1%」只能拿离线回放外推（2026-10-14 C4）。
                _ovs = getattr(ui, "overflow_stats", None)
                if callable(_ovs):
                    try:
                        tester.note_ui_value("zh_overflow", _ovs())
                    except Exception:                     # noqa: BLE001
                        pass
                # ⭐ 3.9.7 省电：窗口不可见的**总时长** + 因不可见跳过的草稿份数
                #    （识别 / 草稿译文各一格）。都落在 `blocks.ui` 里 —— 没有它们，
                #    「省了多少」「是不是整节课都不可见」在报告里看不出来。
                try:
                    tester.note_ui_value("hidden_s", round(float(getattr(ui, "hidden_seconds", 0.0)), 1))
                    tester.note_ui_value("draft_skipped_hidden", draft_skipped["n"])
                    tester.note_ui_value("draft_zh_skipped_hidden", draft_skipped["zh"])
                except Exception:                         # noqa: BLE001
                    pass
                # ⚠️⚠️ `finish()` 里是 ffmpeg 转码 + 打包（注释估 ~21 秒/50 分钟）
                #    —— 原来直接在**主线程**跑，转码期间窗口不 pump
                #    （2026-10-01 审查 F21）。丢进线程 + `_spin` 等它 ——
                #    `_spin` 就是"不冻主线程"本身（见它的 docstring）。
                _vad = locals().get("_diag", "")
                _tf: dict = {}

                def _finish_worker():
                    try:
                        _tf["rep"] = tester.finish(
                            vad_report=_vad,
                            # ⚠️ `vault_path`（不是 `note_path` —— writer 上**没有**这个
                            #    属性，`getattr(..., "")` 一直静默给空串）：它是
                            #    `close()` 真正写出笔记时记下的落点。报告里的 `note_file`
                            #    与 journal 的「笔记那一步」都读它（3.10）。
                            note_path=str(getattr(writer, "vault_path", "") or ""),
                            # raw 档补笔记要靠它（worker 关闭时没有 job spec）。
                            trans_mode=str(trans.get("mode") or ""),
                            # ⚠️ `--no-bundle` 原来只声明、没人读（2026-09-28
                            #    OCR 审计发现）—— README 写明它能「不打包，只写报告」，
                            #    不接上线这个开关就是个谎。
                            bundle=not args.no_bundle)
                    except Exception as e:               # noqa: BLE001
                        _tf["err"] = e

                _thf = threading.Thread(target=_finish_worker, daemon=True,
                                        name="tester-finish")
                _thf.start()
                _spin(lambda: not _thf.is_alive())
                if "err" in _tf:
                    echo(f"⚠ 测试报告生成失败（{type(_tf['err']).__name__}: "
                         f"{str(_tf['err'])[:80]}）—— 笔记不受影响")
                # ⚠️⚠️ **报告的真相以磁盘为准，而且它是这一段的唯一真源**
                #    （2026-10-07 OCR 两轮 + 独立复核指出）：`_tf["rep"]` 是
                #    `finish()` 的返回值，而它被 `@_safe_loud` 包着 —— **报告写完了、
                #    随后 `make_bundle` 失败**时异常被吞、照样返回 `None`。
                #    原来下面那句消息已改成看磁盘，**但打印路径与排队上传仍看返回值**
                #    → 报告明明在盘上，却不打路径、也不上传。现在统一到 `_wrote`。
                #    `stem is None`（`--save-notes no`）时报告**本来就不该存在**，不是故障。
                _repfile = (str(tester.stem) + ".report.json"
                            if getattr(tester, "stem", None) is not None else "")
                _wrote = bool(_repfile) and os.path.exists(_repfile)
                try:
                    import client_events as _ce
                    _ce.emit(writer.session_path, "session_report_ready",
                             report=bool(_wrote),
                             note=bool(getattr(writer, "vault_path", "") or ""),
                             upload=bool(_upmod.upload_enabled()))
                except Exception:                     # noqa: BLE001
                    pass
                if _wrote:
                    echo(f"\n🧪 测试报告: {_repfile}")
                    # ⭐ 阶段 3：排进上传队列 + 后台试一次（**不阻塞收尾**）。
                    try:
                        _u = start_upload(tester)
                        if _u.get("off"):
                            echo("   📤 上传已关（CLASSLIVE_UPLOAD=0）")
                        elif _u.get("queued"):
                            echo(f"   📤 已排队 {_u['queued']} 个文件"
                                 f"（待传 {_u['pending']} 节，后台上传中）")
                        # ⚠️ **有界地等它一下** —— 不等的话进程一退，daemon 线程
                        #    就被杀，结果是「报告传上去了、音频没传」（实测形态）。
                        #    等不到就留着，下次启动 `pump` 接着传。
                        _th = _u.get("thread")
                        if _th is not None:
                            # ⚠️ 3.10.6：**不许在主线程上裸 join** —— 那几秒窗口是死的
                            #    （`_spin` 才是"不冻主线程"本身）。等完再复查队列：
                            #    原来只看 `is_alive()`，而它常常在打印后 3 秒就传完了
                            #    → 朋友看到一句假警报（P2-3）。
                            _t_ul = time.monotonic() + UPLOAD_JOIN_S
                            _spin(lambda: (not _th.is_alive())
                                  or time.monotonic() >= _t_ul)
                            _q = _shared_upload_queue()
                            _all, _left = _q.status(tester.stem.name)
                            if _left > 0:
                                # ⭐ 2026-11-10：这句是 10 秒 join 的**中途快照**，
                                #    而且退出时还有独立 drainer 继续传 —— 写「下次启动」
                                #    对 BUSI3222 那种 11 秒传完的课是假话。
                                try:
                                    import upload as _upm
                                    _tail = ("可以关窗口，剩下的会在后台继续传"
                                             "（传不完的下次启动自动补）"
                                             if _upm.exit_uploader_allowed() else
                                             "剩余留在本机队列，下次启动接着传（后台补传已关）")
                                except Exception:     # noqa: BLE001
                                    _tail = "剩余留在本机队列，下次启动接着传"
                                echo(f"   📤 截至目前已传 {_all - _left}/{_all} 个文件；{_tail}")
                        # ⭐⭐ 3.10：**上传排完了才撤 journal**（见 `journal_upload_done`）。
                        #    在这之前被杀 / 断电 —— 下次启动的 `recover_pending` 接得住
                        #    （原来是 `finish()` 一进门就撤：那之后被杀 = 音频与报告
                        #     **永远**不上传，谁也不认识那节残局）。
                        tester.journal_upload_done()
                    except Exception as _e:               # noqa: BLE001
                        echo(f"   ⚠ 上传排队失败（{type(_e).__name__}）—— 不影响其余")
                elif _repfile:
                    echo("⚠ 测试报告没写成（收尾没跑完？）"
                         " —— 详情看 ~/Library/Logs/ClassLive/app.log")
                if tester.bundle_path:
                    _sz = os.path.getsize(tester.bundle_path)
                    _mb = f"{_sz / 1e6:.1f} MB" if _sz > 1e6 else f"{_sz / 1024:.0f} KB"
                    echo(f"📦 数据包:   {tester.bundle_path}  ({_mb})")
                    if tester.record_audio:
                        echo("   ⚠️ 内含**课堂音频** + 逐字转录(可能有其他同学的声音)")
                    else:
                        echo("   ℹ️ 只含指标与转录文本, **不含音频**（要留: --record-audio）。")
                    # ⚠️ 转码全失败时音频还是 wav 分段（约 10 倍大）—— 屏上要说出来，
                    #    别只写进报告（2026-10-14：别人的机器 3 节课全是 wav、屏上一句没提）。
                    if any(e.get("kind") == "transcode_failed" for e in tester.events):
                        echo("   ⚠ 音频没转成 Opus，按原始 wav 上传（约大 10 倍）"
                             " —— 详情看 report.json 的 events")
                    echo("   收尾会自动上传给作者（关掉: CLASSLIVE_UPLOAD=0）。")
                elif not args.no_bundle:
                    # ⚠️ 只说数据包（2026-10-07 OCR 指出）：报告的实情由上面那条单独说，
                    #    两条都提"报告"会让同一件事报两遍。`--no-bundle`（README 写明可
                    #    「不打包，只写报告」）时 `bundle_path` **合法地**是 None → 不出声。
                    echo("⚠ 数据包生成失败" + ("（报告已写出）" if _wrote else ""))

            # ---- 现场采集收尾 ----
            # ⚠️ **放在 `if tester is not None` 之外**（两者互不依赖）：不开测试模式、
            #    只开 `CLASSLIVE_LIVE_LOG=1` 时也要把 summary 写出去并关文件。
            # ⚠️ 只记**只读计数**，不在这里现算指标 —— 指标归 `scripts/class_report.py`
            #    （它读同一份 JSONL；生产路径只负责"如实记下来"）。
            if live is not None:
                # ⭐ 3.10：Soniox 流的 `stream` 块（engine / 退回原因 / 封口句数 + 上移
                #    延迟 / 术语截断）。没建流就不带这个键 —— 老形状的读端零感知
                #    （`close()` 本来就把任意 `**summary` 原样并进 summary 行）。
                _stream_m = None
                if stream is not None:
                    try:
                        _stream_m = stream.metrics()
                    except Exception:                     # noqa: BLE001
                        _stream_m = None
                live.close(
                    echo_retries=0,                        # 本地小模型回显重试已随本地引擎一起删
                    mode=translator._mode,
                    source=args.source,
                    draft_engine=draft.name,               # 收尾时生效的（熔断过就是 none）
                    draft_fallback=draft.fallback_reason,
                    **({} if _stream_m is None else {"stream": _stream_m}))
                echo(f"🎥 现场采集已收尾: {live.path}")

            # ⭐ 3.10.1：诊断包（日志 / 依赖 / 崩溃报告 / 旁路文件 / 笔记）—— 放在现场采集
            #    收尾**之后**，`live.jsonl` 的 summary 行才在里面。并进同一节课的上传条目。
            # ⚠️ 3.10.6：整段进 worker —— `make_extras`（读日志 / 4 个 git 子进程 / gzip）
            #    加它内部的 `join` 原来都在主线程上，点完「完成」窗口要僵 5 秒。
            _ux: dict = {}

            def _extras_worker():
                try:
                    _ux["r"] = start_upload_extras(
                        tester, note_path=str(getattr(writer, "vault_path", "") or ""))
                except Exception as e:                    # noqa: BLE001
                    _ux["err"] = e

            try:
                if tester is not None and getattr(tester, "stem", None) is not None:
                    _tx = threading.Thread(target=_extras_worker, daemon=True,
                                           name="cl-upload-extras")
                    _tx.start()
                    _spin(lambda: not _tx.is_alive())
                    if "err" in _ux:
                        echo(f"   ⚠ 诊断包没排上（{type(_ux['err']).__name__}）"
                             f"—— 不影响其余")
                    elif (_ux.get("r") or {}).get("queued"):
                        echo("   📤 诊断包（日志 / 依赖 / 现场采集）已排队上传")
            except Exception as _e:                       # noqa: BLE001
                echo(f"   ⚠ 诊断包没排上（{type(_e).__name__}）—— 不影响其余")

            # ---- 小更新：退出时在**独立进程**里自动拉（详见 _auto_update_on_exit）----
            # 放在 finally 的**最末**：等用户答完"是否保存笔记"、测试报告也打完，
            # 再起子进程。父进程只 spawn 一下就返回，**零退出延迟**。
            # ---- 收尾真结束了，**现在**才撤悬浮窗（见上面那段：为什么挪到这儿）----
            # ⚠️ 放在最末：前面每一步（tester 报告 / 更新子进程）都可能还在窗口上
            #    留话，提前关就等于没说过。TerminalUI 没有 close，故用 getattr。
            # ⚠️ 先关收尾卡再关主窗口 —— 反过来的话卡片会孤零零留在屏上。
            _wk = getattr(ui, "wrapup_close", None)
            if callable(_wk):
                _wk()
            _close_ui = getattr(ui, "close", None)
            if callable(_close_ui):
                _close_ui()
            ctl.close()          # 调试通道：删 socket / ctl.path（幂等；异常路径靠 atexit 兜底）
            # ⭐ **先把剩下的上传交出去**（独立进程，零退出延迟）—— 必须在
            #    `_auto_update_on_exit()` **之前**：更新器会 `git pull` 换代码，
            #    而 drainer 要的是**这一版**的 `upload.py` 与队列格式。
            _upload_on_exit()
            _auto_update_on_exit()
            # ⚠️ 识别模型（Nemotron）**不再**在下课时静默下（Owen 2026-11-20 选 B：只在用户点「现在下载」时下）。
            # ⚠️ 原来这里会给「旧的本地 Whisper 还能清掉」那张卡记一节；2026-11-20
            #    桌面 D1 把 Whisper 从代码里删了，那张卡也一起删了（`whisper_card.py`）。


def _class_used_cloud_asr(final_used: bool, stream) -> bool:
    """这节课的识别用过云端吗。

    ⚠️ 唯一的读者（`whisper_card`）2026-11-20 已删；函数留着是因为它同时是
       「这节课到底走没走云端」的**可测判据**（`tests/test_audit_regressions.py` 用它）。


    ⚠️ 3.10 起 Soniox 在跑时本地定稿那条路整个不走（`allow_local()` 为假）→
       `cloud_final["used"]` 一直是假；只看它的话，用 Soniox 上课的人永远攒不够 3 节，
       那张卡永远不出（2026-10-18 收尾检查抓到：small-fixes × chain-fix 两个分支各自成立）。
       Soniox 封出过句子 = 音频上过云端，同样算一节。
    """
    if final_used:
        return True
    try:
        return bool(stream is not None and int(stream.metrics().get("sealed_n") or 0) > 0)
    except Exception:                                         # noqa: BLE001
        return False


#: `SilenceWatch` 按音源的（等多久, 报什么）。⚠️ 只说现象 + 最可能的两个原因，不替用户动系统设置。
#: 系统声那两路（`cl online` 走的是 `blackhole`，`system` 是还没上真机的 Process Tap）
#: 在网课暂停时**本来就是**数字静音，所以等得久、文案也不提麦克风。不在表里的音源（文件回放）不看。
_SYSTEM_SILENT = (60.0, "系统声 60 秒没有任何声音：网课暂停了？没暂停就检查声音输出有没有接到 ClassLive")
_SILENCE_WATCH = {
    "mic": (15.0, "15 秒收不到任何声音：麦克风被静音了，或者输入设备不对？"),
    "blackhole": _SYSTEM_SILENT,
    "system": _SYSTEM_SILENT,
}


def _fmt_gap_s(s: float) -> str:
    """人看的间隔（避免「录音中断约 28800 秒」）。"""
    n = int(round(max(0.0, s)))
    if n < 60:
        return f"{n} 秒"
    m, sec = divmod(n, 60)
    if m < 60:
        return f"{m} 分 {sec} 秒" if sec else f"{m} 分"
    h, mn = divmod(m, 60)
    return f"{h} 小时 {mn} 分" if mn else f"{h} 小时"


def _diarize_default(*, root=None) -> bool:
    """开课时说话人分离开不开（设置窗写的 `ui_prefs.diarize`，默认关）。**绝不抛**。"""
    try:
        import ui_prefs
        return bool(ui_prefs.read(root=root).get("diarize", False))
    except Exception:                                     # noqa: BLE001
        return False


def _apply_ui_prefs(ui, on_mode, *, root=None) -> None:
    """开课时按 `ui_prefs` 落位：不在最前 → 关掉置顶；只英 → 等于开课就点了一下档位胶囊。**绝不抛**。

    ⚠️ 档位走 `ui.set_trans_mode`（悬浮窗会回调 `on_mode` → `trans` 跟着变，同用户点胶囊）；
       终端没有胶囊，直接调 `on_mode`。之后中文课自动切 `zh` 照旧会覆盖它。
    """
    try:
        import ui_prefs
        prefs = ui_prefs.read(root=root)
    except Exception:                                     # noqa: BLE001
        return
    if not prefs.get("on_top", True):
        fn = getattr(ui, "set_on_top", None)
        if callable(fn):
            try:
                fn(False)
            except Exception:                             # noqa: BLE001
                pass
    if prefs.get("translate") == "en":
        fn = getattr(ui, "set_trans_mode", None)
        try:
            if callable(fn):
                fn("en")
            else:
                on_mode("en")
        except Exception:                                 # noqa: BLE001
            pass


def _lid_tick(lid, slot: dict, ui, stopping, tester, notify, on_continue=None) -> None:
    """主循环每轮调一次：合盖醒来该问就弹卡、卡在等就推一下、有答案就照办。**主线程，绝不抛**。

    卡起不来（终端 UI / 构造失败）→ 直接按「下课」走：合盖 ≥ 90 s 回来、又问不了人，
    继续录下去录到的多半不是课（11-26 实测醒来后多录了 28 分钟环境声）。
    """
    try:
        if stopping.is_set():
            h = slot.get("h")
            if h is not None:
                slot["h"] = None
                h["close"]()
            return
        h = slot.get("h")
        if h is None:
            away = lid.take()
            if away is None:
                return
            slot["away"] = away
            ask = getattr(ui, "wake_ask", None)
            h = ask(away) if callable(ask) and getattr(ui, "drives_appkit", False) else None
            if h is None:
                _lid_answer("end", away, tester, stopping, notify, asked=False, on_continue=on_continue)
                return
            slot["h"] = h
            return
        ans = h["tick"]()
        if ans is not None:
            slot["h"] = None
            _lid_answer(ans, slot.get("away", 0.0), tester, stopping, notify, asked=True,
                        on_continue=on_continue)
    except Exception:                                     # noqa: BLE001  主循环不能被它打死
        pass


def _lid_answer(ans: str, away: float, tester, stopping, notify, *, asked: bool,
                on_continue=None) -> None:
    import lid_policy
    if tester is not None:
        try:
            tester.note_event("lid_ask", ans, {"away_s": round(away, 1), "asked": asked})
        except Exception:                                 # noqa: BLE001
            pass
    if ans == "continue":
        if on_continue is not None:
            try:
                on_continue()                             # Soniox 恢复（合盖时暂停的）
            except Exception:                             # noqa: BLE001
                pass
        notify(f"合盖 {lid_policy.away_text(away)}后继续上课", False)
        return
    notify(f"合盖 {lid_policy.away_text(away)}，按下课处理 —— 正在生成笔记", False)
    stopping.set()


def check_clock_and_device(src, source_name: str, notify, state: dict, on_wake=None) -> None:
    """上课中途的定时保安: ① 系统睡过一觉就打一条 ② 默认输入设备变了就跟着换。

    **为什么必须有**：`CallbackSource` 按**设备索引**绑定，而索引会漂 ——
    睡一觉、插拔耳机、切默认输入都会让它指向另一个设备，症状是**静默录到错的
    设备**（或干脆什么都没录到），而屏上一切正常。

    ⚠️ **机制为什么是轮询，不是 `NSWorkspace` 的休眠/唤醒通知**（我回源核过两条）：
      · Apple 那两条通知的文档各有一个 **Important** 逐字写着必须用
        `NSWorkspace.notificationCenter()` 注册（QA1340 更直白：`These notifications
        are filed on NSWorkspace's notification center, not the default`）→ 不能挂
        defaultCenter；
      · 但更要紧的是它们**靠 run loop 投递** —— `--ui terminal` 那条路没有 run loop，
        通知根本到不了，bug 照旧；
      · 轮询覆盖得更全：睡醒、插拔耳机、手动切默认输入**都能发现**；
      · 成本实测：`sd.query_devices()` 中位 **0.004ms**（50 次），2 秒一次可忽略。
    ⚠️ 探查失败**不上报**：那多半是切换过程中设备列表短暂为空，报出来只是噪音。
    """
    import time as _t
    now_wall = _t.time()
    # ⚠️ `0.0` 也是合法值（判据会传 `{"wall": 0.0}` 模拟睡过一觉）—— 别用 `or` 兜底。
    try:
        gap_s = now_wall - float(state.get("wall", now_wall))
    except (TypeError, ValueError):
        gap_s = 0.0
    if gap_s > SLEEP_GAP_S:
        # ⚠️ `gap_s` 是**两次 2 s 轮询之间的墙钟差**，不是「音频缺了多久」：
        #    真睡过一觉时它≈睡眠时长，但主线程被弹窗/写盘/断点占住时也会很大，
        #    而音频回调线程可能一直在收（队列 20 s 才丢）。所以文案只说量到的事实
        #    （「距上次检查」），不断言「录音中断」—— 后者是没测量过的结论。
        #    真正准确的音频缺口在音频侧，本函数不冒充它。
        # 冷却：多次 dark wake / 反复睡醒别刷屏、别让菜单栏 ⚠️ 反复点亮。
        _last_n = state.get("notified_at")
        _quiet = (isinstance(_last_n, (int, float))
                  and 0 <= now_wall - float(_last_n) < 60)
        if not _quiet:
            state["notified_at"] = now_wall
            _src = source_name.lower()
            if _src == "file":
                _what = "回放暂停约 {g}；若这段本该在播，请检查文件或输出设备"
            elif _src == "system":
                _what = "距上次检查约 {g}；系统声音可能中断，请确认设备还在"
            else:
                _what = "距上次检查约 {g}；若这段没有声音，请确认麦克风/设备还在"
            notify(f"[系统休眠唤醒 {_t.strftime('%H:%M:%S')}] "
                   + _what.format(g=_fmt_gap_s(gap_s)), warn=True)
        if on_wake is not None:
            try:
                on_wake()
            except Exception:                             # noqa: BLE001  保安线程不能被它打死
                pass
    state["wall"] = now_wall
    if source_name.lower() not in ("mic", "blackhole"):
        return
    try:
        from capture import resolve_input_device
        idx, name = resolve_input_device(source_name)
    except Exception:                                     # noqa: BLE001
        return
    try:
        if src.switch_device(idx, name):
            notify(f"[输入设备变了 {_t.strftime('%H:%M:%S')}] 换成「{name}」", warn=True)
    except Exception as e:                                # noqa: BLE001
        notify(f"⚠ 换输入设备失败({str(e)[:60]}); 仍在录上一个设备", warn=True)


def _click_wall() -> float | None:
    """面板点「开始上课」那一刻的墙钟（`entry_launch.on_start` 写进 `start-click`）。**读完就删** ——
    只认这一次点按，`cl` 从终端起、或者下一次没走面板时不会捡到旧值。拿不到就 `None`。

    ⚠️ 不用 `.course` 的 mtime：`cl course X`、探针都会写它（头一版就这么量出过「进程起来 27 s」的假数）。
    """
    p = instance_lock.STATE_DIR / "start-click"
    try:
        t = float(p.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    try:
        p.unlink()
    except OSError:
        pass
    return t


def startup_timing(tp: dict, wall0: float, click_wall: float | None) -> dict:
    """起步各段耗时 → 一行人话 + 事件字段。**纯函数**。

    `tp` 是单调时钟打点（run → hud → audio → draft → translator → overlay，缺的段跳过）；
    `click_wall` 是点按的墙钟时刻（`_click_wall` 读面板留的戳），只认 2 分钟内的（面板点了却没起来、隔很久才起的不算）。
    """
    order = [("audio", "开麦试探"), ("draft", "草稿模型"), ("translator", "翻译与术语"),
             ("overlay", "定稿 / 落盘 / 悬浮窗")]
    parts, fields, prev = [], {}, tp["run"]
    # ⭐ 2026-10-21 P0：首屏 HUD 是**绝对偏移**，不插进 audio→overlay 那条链
    #    （它发生在最前面，且终端模式没有这个打点）。
    if "hud" in tp:
        _hd = tp["hud"] - tp["run"]
        fields["hud_s"] = round(_hd, 3)
        parts.append(f"首屏 {_hd:.1f}")
        # ⭐ U2-A：首屏之前这段再拆六项（相邻差值，缺的打点跳过，所以六项之和恒等于 hud_s）。
        _pp = tp["run"]
        for _k, _f in (("lock", "pre_lock_s"), ("reset", "pre_reset_s"),
                       ("keymove", "pre_keymove_s"), ("mic", "pre_mic_s"),
                       ("hud_import", "hud_import_s"), ("hud", "hud_show_s")):
            if _k in tp:
                fields[_f] = round(tp[_k] - _pp, 3)
                _pp = tp[_k]
        # 首屏已单列；后续各段从它起算，否则 HUD 的建窗时间会被重复算进“开麦试探”。
        prev = tp["hud"]
    for k, label in order:
        if k in tp:
            d = tp[k] - prev
            fields[f"{k}_s"] = round(d, 3)
            parts.append(f"{label} {d:.1f}")
            prev = tp[k]
    total = prev - tp["run"]
    fields["run_s"] = round(total, 3)
    # ⭐ 3.9.7 第 5c 项：草稿模型改**后台**加载 → 单列一项「就绪时刻」。
    #    ⚠️ 用**从 run 起算的绝对偏移**，不是上面那种相邻差值：就绪发生在**另一个
    #    线程**上，可能落在 translator / overlay **之后** —— 插进那条链会把
    #    后面几段算成负数（链的前提是各段按时间递增）。
    if "draft_ready" in tp:
        _dr = tp["draft_ready"] - tp["run"]
        fields["draft_ready_s"] = round(_dr, 3)
        parts.append(f"草稿模型就绪 +{_dr:.1f}")
    pre = None
    if click_wall is not None and 0.0 <= wall0 - click_wall <= 120.0:
        pre = wall0 - click_wall
        fields["click_to_run_s"] = round(pre, 3)
    if pre is not None:
        line = f"点「开始上课」→ 字幕出现 {pre + total:.1f} s（进程起来 {pre:.1f} · " + " · ".join(parts) + "）"
        fields["click_to_overlay_s"] = round(pre + total, 3)
    else:
        line = f"起步 → 字幕出现 {total:.1f} s（" + " · ".join(parts) + "）"
    return {"line": line, "fields": fields}


def _load_overlay(on_quit=None, on_translate=None, on_submit=None,
                  on_ask=None, on_new_topic=None, on_lost=None, note=None,
                  on_vis=None, on_wait=None, on_view=None, on_power_event=None,
                  on_duty=None, on_feature=None):
    """建悬浮窗。**失败回退终端 UI**（`drives_appkit` 为假 = 回退了）。

    ⚠️⚠️ **这一层的形参必须与调用点**逐字**对齐**（2026-09-30 事故）：
       采集面 ⑦ 那次给调用点和 `Overlay.__init__` 都加了 `note`，**唯独漏了这一层**
       —— Python 在**绑定参数时**就抛 `TypeError`，而这个函数自己的 `try` **还没进去**、
       根本接不住 → 异常穿过 `run()` → **进程当场死**。
       影响面：3.8.0/1/2 上**所有走悬浮窗的入口**（`cl` 零参数 / online / local /
       双击 `.app` / `cl test`）全部一开就崩，只有 `cl file`（终端模式）能用。
       → 判据：`tests/test_audit_regressions.py` 的 R17（AST 取调用点的关键字，
         逐个比对这一层的签名 —— 加形参时漏了它就会被拦住）。
    """
    try:
        from overlay import Overlay
        o = Overlay(on_quit=on_quit, on_translate=on_translate,
                    on_submit=on_submit, on_ask=on_ask,
                    on_new_topic=on_new_topic, on_lost=on_lost, note=note,
                    on_vis=on_vis, on_wait=on_wait, on_view=on_view,
                    on_power_event=on_power_event, on_duty=on_duty,
                    on_feature=on_feature)
        o.show()
        # ⭐ 2026-10-21：.app 从开课面板切到录课主进程时，面板是 NonactivatingPanel，
        #    进程本身**从未激活**；`orderFrontRegardless()` 只顶到它自己那一级，
        #    用户当前在前台的浏览器/编辑器会把字幕盖住（实测：点开始后字幕不出来，
        #    再点一次 App / LaunchServices 发 `rapp` 激活后才出现）。
        #    只在 .app 这条路上激活一次；终端 `cl`、测试、探针都不改焦点。
        #    ⚠️ 不能只在 `Overlay.show()` 里无条件 activate：上课中用户切到别的 app
        #       时，面板仍应保持「不抢焦点」的既有语义。
        if os.environ.get("CLASSLIVE_FROM_APP"):
            try:
                from AppKit import NSApplication
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
                o._panel.orderFrontRegardless()
            except Exception:                       # noqa: BLE001
                pass
        return o
    except Exception as e:       # noqa: BLE001
        echo(f"⚠ 悬浮窗不可用({e}); 回退终端 UI。")
        return TerminalUI()


def main():
    p = argparse.ArgumentParser(description="本地实时课堂双语字幕")
    p.add_argument("--source", choices=["mic", "blackhole", "system", "file"], default="file")
    p.add_argument("--path", help="--source file 时的音频路径")
    p.add_argument("--speed", type=float, default=1.0, help="file 模式回放倍速(测试用)")
    p.add_argument("--ui", choices=["terminal", "overlay"], default="terminal")
    p.add_argument("--model-dir", default=models.path_of("nemotron"),
                   help="本地识别模型(流式; 草稿 + 云端失败时的定稿兜底)")
    p.add_argument("--test-mode", action="store_true",
                   help="测试模式: 采集一份完整指标报告(逐段 ASR 耗时/电平/置信度/"
                        "资源占用), 并在会话文件旁留一份音频, 供以后优化用")
    # ⚠️⚠️ **两个旗标，不是一个**：`--record-audio` 的默认值**不能改成 True** ——
    #      改了就没法关掉它了（`store_true` 没有反向）。所以用 `default=None` +
    #      一对互斥旗标，真正的默认在下面按「是不是测试模式」判。
    p.add_argument("--record-audio", action="store_true", default=None,
                   help="留下课堂音频（**测试模式下这是默认**；约 9–13MB/50 分钟, "
                        "内含其他同学的声音）")
    p.add_argument("--no-record-audio", dest="record_audio", action="store_false",
                   help="这一节不留音频（覆盖测试模式的默认）")
    # ⭐ 只在**异常段**（主模型空/退化 → 走了回退）另存一份**送进 ASR 的原信号**（float32）。
    #    ⚠️ 默认**关**：它比 opus 更"原始"（未压缩），披露要更明确；体积很小（只有异常段写）。
    #    ⚠️ 存在的理由：离线复现必须**喂同一份信号** —— 拿 16-bit wav 回放会改 ASR 结果
    #       （2026-10-07 实测：同一节 17 段里 9 段改口）。
    p.add_argument("--record-float", action="store_true", default=None,
                   help="异常段另存一份送进 ASR 的原始 float32 信号"
                        "（**测试模式下默认跟随 --record-audio**）")
    p.add_argument("--no-record-float", dest="record_float", action="store_false",
                   help="这一节不存原信号快照（覆盖测试模式的默认）")
    p.add_argument("--no-bundle", action="store_true",
                   help="测试模式下不打包成可发送的单个 zip")
    p.add_argument("--final-model-dir", default="", help=argparse.SUPPRESS)
    # ⚠️ `--final-model-dir`（原 Whisper 目录）**已退休**：本地定稿就是 `--model-dir`
    #    那个流式模型。旗标留着只为不让老脚本 / 老别名炸掉（参数被忽略）。
    p.add_argument("--glossary", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "glossary.txt"))
    p.add_argument("--context", type=int, default=5,
                   help="送翻译的最近上下文句数(默认 5; 远场听错多, 上下文越长越好修)")
    p.add_argument("--cloud-context", type=int, default=DEFAULT_CTX_CHUNK,
                   help="云端翻译的前文块大小(默认 %(default)s: 窗口 10–19 句、块对齐以命中 DeepSeek 前缀缓存); "
                        "0 = 老的「最近 --context 句」滑动窗口。本地引擎不受影响(仍用 --context)")
    p.add_argument("--engine", choices=["auto", "cloud"], default="auto",
                   help="翻译引擎: 只有云端(本地引擎 2026-11-20 已移除); "
                        "auto 会在连败后暂停并自动重试")
    p.add_argument("--cloud-model", default="deepseek-flash",
                   help="云端模型名")
    p.add_argument("--api-key", help="DeepSeek API key(默认读 DEEPSEEK_API_KEY 或 ~/.classlive/credentials)")
    p.add_argument("--course", help="课程代码(如 ECON10101); 不设也能写笔记(课名默认 LECTURE)")
    p.add_argument("--save-notes", choices=["ask", "yes", "no"], default="ask",
                   help="笔记保存策略: ask(默认,结束时问)/ yes(直接存)/ no(不存)")
    # ⚠️⚠️ **默认 `off`**（Owen 2026-10-12 拍板：「精修不再必须，保留相关代码但不执行，只生成笔记」）。
    #    理由：`auto` 会把整节课**逐批串行**发给模型（548 句 / `POLISH_BATCH=30` = 19 批），
    #    收尾因此要跑十几分钟 —— 用户在这十几分钟里看不到笔记，而合盖/退出会让它整个不生成。
    #    代码与开关**都留着**：`--polish auto` 一个字就能开回来。
    p.add_argument("--polish", choices=["auto", "off"], default="off",
                   help="落笔前二次精修转录(需 API key; 默认 off = 直接用直播版, 笔记立刻生成); "
                        "auto 会逐批发给模型, 收尾要多跑十几分钟")
    p.add_argument("--polish-model", help="精修用的模型(默认同 --cloud-model)")
    p.add_argument("--vault", help="Obsidian 库路径(默认取 $OBSIDIAN_VAULT 或上次用过的; 都没有就不写 Obsidian)")
    args = p.parse_args()
    # ⭐⭐ 3.9.7 第 5a 项：**录课 + 收尾全程不许空闲睡眠**（`power.py` 文件头讲了为什么）。
    #    ⚠️ 持有范围是**整个 `main()`**（≈ 点「开始上课」到收尾结束），不是只有收尾那一段：
    #       · 30 个真课的现场记录里，缺音频的那一段正是**课上**（10-14 那位美国用户
    #         中间 44 分钟没声音 = 系统 idle sleep 把音频子系统停了），只罩收尾挡不住它；
    #       · `main()` 起的这个进程**就是**录课进程 —— 它一活，用户就是在上课，
    #         没有"进程活着但不上课"的窗口（面板是另一个短进程，`entry_launch.py`）。
    #    想收窄成"只罩收尾"：把 `with` 挪进 `run()` 的 `finally`（代价：那 400 行整体
    #    缩进 4 格）。**不改系统设置**、**合盖照样会睡** —— 见 `power.py`。
    #    ⚠️⭐ 3.10 把"合盖照样会睡"这句话接上了后半句：**可续跑才是那条路的答案** ——
    #       收尾每一步要么当场做完、要么被 journal 记下、下次启动接着做
    #       （`testmode` 的 `.pending.json` journal + `upload.recover_pending` +
    #        `update.repair_interrupted_apply` + `main` 开课前的那个钩子）。
    #       所以这里**不**去拦合盖（拦不住），也不再需要更长的持有范围。
    # ⭐ 3.11 E：逐分钟把「哪一层还活着」写进心跳（`layer_states`）—— 崩溃后看最后
    #    一口气就知道死在哪一步。层状态从 `TEL_CTX`（模块级，`run` 里填）现取。
    TEL_CTX.clear()
    TEL_CTX["t0"] = time.monotonic()

    with power.keep_system_awake():
        # ⭐ 3.11 E：元数据脊柱（正常模式也建会话；内容进单独文件）。
        #    任何异常都只影响这一节少数据 —— `telemetry` 自己永不抛。
        import telemetry as _tel
        _tel.start(attrs={"mode": "test" if args.test_mode else "normal",
                          "source": str(args.source),
                          "cloud_asr": os.environ.get("CLASSLIVE_CLOUD_ASR", "")})

        def _hb_provider() -> dict:
            fn = TEL_CTX.get("state")
            st = {}
            if callable(fn):
                try:
                    st = fn() or {}
                except Exception:                     # noqa: BLE001
                    st = {}
            return {"layer_states": st,
                    "counters": {"uptime_s": round(time.monotonic() - TEL_CTX.get("t0", 0.0), 0),
                                 "sentences": int(TEL_CTX.get("sentences", 0) or 0)}}

        _tel.start_heartbeat(_hb_provider)
        try:
            run(args)
            _tel.end("ok")
        except BaseException as _e:                       # noqa: BLE001
            _tel.end("abnormal", {"error_class": type(_e).__name__})
            raise
        finally:
            _tel.close()


if __name__ == "__main__":
    main()
