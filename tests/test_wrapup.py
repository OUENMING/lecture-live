#!/usr/bin/env python3
"""收尾阶段的三条护栏 + 终端超时提示的判据。

    ClassLive.app/Contents/MacOS/python tests/test_wrapup.py

## 这个文件钉住了什么

1. ⭐⭐ **精修跑到一半被打断，整份笔记仍然写出来** —— 2026-09-28 查出的真缺陷：
   `close()` 里那一支原来是 `except Exception`，而 `KeyboardInterrupt` **不是**
   `Exception` 的子类 → 在最长的那一段（实测 579 句要 11 分钟）按 Ctrl+C，
   会把整节课的 Obsidian 笔记**静默丢掉**，只剩 `sessions/` 里的原始文件。
2. ⭐⭐ **复习层同理** —— 它完全没有护栏，比精修还脆。
3. ⭐ **终端提示带超时**，且超时后**残留输入不许污染下一个提示**。
4. **`polish.STAGE_NAME` 是 stage 显示名的唯一定义点**，未知名显示原名而不是空白。

⚠️ 语料全是合成的（`tempfile`），不碰 `sessions/` 一个字节，也不发任何网络请求
   （`polish._chat` 与 `_review_v2` 都被替身接管）。
⚠️ 每条断言先问「把实现改坏它会不会红」—— 第 3 条**自带变异验证**：
   把 `termios.tcflush` 换成空操作，那条必须变。
"""
from __future__ import annotations

import os
import pathlib
import pty
import shutil
import sys
import tempfile
import time

if __name__ == "__main__":
    # ⚠️ 2026-12-08：直接 `python tests/test_wrapup.py` 跑会在**真** `~/.classlive/telemetry/` 留会话文件
    #    （子进程走真 HOME；同一天两次被代理这样跑漏写）。只许经 `scripts/check.py`（它设隔离 HOME 与
    #    `CLASSLIVE_INSTALL_STATE_DIR`）跑；没这个变量 = 没隔离 → 拒跑。
    if not os.environ.get("CLASSLIVE_INSTALL_STATE_DIR"):
        sys.exit("拒跑：没隔离 HOME。用 `ClassLive.app/Contents/MacOS/python scripts/check.py` 跑（会写真 ~/.classlive/）")

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import _rootstate  # noqa: E402,F401  仓库根个人状态文件改落临时目录（必须在项目模块之前）

import main                                                        # noqa: E402
import obsidian_writer as ow                                       # noqa: E402
import polish                                                      # noqa: E402

# ⚠️⚠️ **`SESSIONS` 必须整文件指到临时目录**（2026-09-28 审查指出）：
#    `_writer` 用的是 `mode="yes"` → `enabled=True` → `ObsidianWriter.__init__`
#    会 `SESSIONS.mkdir()` 并往 `obsidian_writer.SESSIONS`
#    （= **仓库真实的 `sessions/`**）写一个 `<日期>_<时间>_TESTX.md`。
#    **本文件的每个用例都会留一个残留**：既违背文件头「不碰 `sessions/` 一个字节」，
#    又是在往一个**只读不删**的目录里堆垃圾（CLAUDE.md 那条硬规矩）。
#    ⚠️ 2026-09-29 实测**同类漏网**：`test_audit_regressions` 的
#       `test_writer_appends_session_and_parses` 只换了 `vault`、没换 `SESSIONS`
#       → **一天里往真 `sessions/` 堆了 91 个 `_TEST.md`**。已修。
#       ⚠️ 教训：**写端**（`SESSIONS`）和读端都要换 —— 只换 `vault` 不够。
_SESSIONS_ISO = pathlib.Path(tempfile.mkdtemp(prefix="cl-wrapup-sessions-"))
ow.SESSIONS = _SESSIONS_ISO

CASES: list[tuple[str, object]] = []


def case(name: str):
    """登记一条判据。⚠️ 用**列表**收集，别靠函数名 —— 第一版所有用例都叫 `_`，
    装饰器互相覆盖，最后只剩一个能跑。"""
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


# ---------------------------------------------------------------- 终端提示
def _with_pty(fn):
    """开一对 pty，把 `sys.stdin` 接上去跑 `fn(master_fd)`。

    ⚠️ **只换 stdin，不换 stdout** —— 第一版把 stdout 也接了过去，断言结果全写进了
       那个 pty，终端上一片空白。量具自己坏了，看起来像产品没问题。
    """
    m, s = pty.openpty()
    saved = sys.stdin
    sys.stdin = os.fdopen(os.dup(s))
    try:
        return fn(m)
    finally:
        sys.stdin = saved
        for fd in (s, m):
            try:
                os.close(fd)
            except OSError:
                pass


@case("非 tty（管道 EOF）→ 立刻返回 None，不许等满超时")
def t_pipe_eof():
    r, w = os.pipe()
    os.close(w)
    saved = sys.stdin
    sys.stdin = os.fdopen(r)
    try:
        t0 = time.monotonic()
        got = main._input_timed("? ", 30.0)
        dt = time.monotonic() - t0
    finally:
        sys.stdin = saved
    assert got is None, f"EOF 该给 None，得到 {got!r}"
    assert dt < 2.0, f"EOF 该立刻返回，等了 {dt:.1f}s"


@case("真 tty 一个字不打 → 到点返回 None，且确实等了那么久")
def t_pty_timeout():
    t0 = time.monotonic()
    got = _with_pty(lambda m: main._input_timed("? ", 1.5))
    dt = time.monotonic() - t0
    assert got is None, f"超时该给 None，得到 {got!r}"
    assert 1.3 <= dt <= 4.0, (
        f"该在 1.5s 上下返回，实测 {dt:.1f}s（立刻 = 没超时，很久 = 超时没生效）")


def _stale(m):
    os.write(m, b"abc")                    # 打字，但**不回车**
    first = main._input_timed("? ", 1.0)   # 超时 → 应当把 abc 冲掉
    os.write(m, b"\n")                     # 事后补的回车
    return first, main._input_timed("? ", 1.0)


@case("⭐ 超时后残留输入不污染下一个提示（读到的是补的那个回车，不是 abc）")
def t_stale_input():
    got = _with_pty(_stale)
    # ⚠️ 机制：规范模式下「abc 不回车」不算一行可读输入，`select` 本来就不返回它 ——
    #    所以断言写成「第二次也超时」是**空判据**（变异验证当场抓过这一条）。
    #    真正能区分的是补的那个回车：它会把残留的 abc 补成完整一行。
    assert got == (None, ""), f"该是 (None, ''), 得到 {got!r}（读到 abc 就是没冲掉）"


@case("⭐⭐ 变异验证：把 tcflush 换成空操作 → 上面那条**必须**变")
def t_stale_mutation():
    import termios
    orig = termios.tcflush
    termios.tcflush = lambda *a, **k: None
    try:
        got = _with_pty(_stale)
    finally:
        termios.tcflush = orig
    assert got != (None, ""), (
        "变异没被抓住 —— 上面那条判据没有区分能力（把实现改坏它照样绿）")


@case("tty 上正常输入 → 返回内容")
def t_pty_reads():
    got = _with_pty(lambda m: (os.write(m, b"y\n"),
                               main._input_timed("? ", 3.0))[1])
    assert got == "y", f"该读到 'y'，得到 {got!r}"


# ---------------------------------------------------------------- 中断护栏
SESSION = """# 2026-01-01_000000_TESTX

## 实时转录与双语对照

> [!abstract] 10:00:00
> **EN**: hello world
> **ZH**: 你好世界
> **ASR**: hello world

> [!abstract] 10:00:05
> **EN**: second one
> **ZH**: 第二句
> **ASR**: second one
"""


def _writer(d: str, **kw):
    """一个指向临时 vault / 临时会话的 writer。

    ⚠️ 必须把 `_n` 顶起来：`close()` 在「零句又无问答」时**早退**，
       于是 `vault_path` 是 None，判据会以"没有笔记"的形式假红。
       本文件测的是**中断护栏**，不是 `append()`，所以直接置数。
    """
    w = ow.ObsidianWriter(d, "TESTX", mode="yes", **kw)
    # ⚠️⚠️ **复习层必须在这里就接管**（2026-09-28 审查指出）：不接管的话
    #    `close()` 会走到真的 `llm_client.chat_json(...)`（`note_v2` 那三条调用）。
    #    本文件头写着「不发任何网络请求（`polish._chat` 与复习层都被替身接管）」——
    #    而实际上只有 `t_review_interrupt` 那一支装了，另外两支**一直在真发请求**
    #    （假 key 会 401 快速失败，所以从没人发现）。
    #    ⚠️ 2026-10-17 v2：方法名从 `_review` 换成 `_review_v2`（v1 那套已删）。
    #    ⚠️ 需要测复习层中断的那一支会在用例里**再覆盖一次**（那是它的被测对象）。
    w._review_v2 = lambda *a, **k: {}
    sp = pathlib.Path(d) / "s.md"
    sp.write_text(SESSION, encoding="utf-8")
    w.session_path = sp
    w._n = 2
    return w


@case("⭐ 精修中途抛 KeyboardInterrupt → 笔记**仍然**写出来")
def t_polish_interrupt():
    with tempfile.TemporaryDirectory() as d:
        w = _writer(d, api_key="k", polish=True)
        orig = polish.polish_entries

        def boom(*a, **k):
            raise KeyboardInterrupt
        polish.polish_entries = boom
        try:
            w.close()
        finally:
            polish.polish_entries = orig
        assert w.vault_path and pathlib.Path(w.vault_path).exists(), (
            "精修被打断后笔记没写出来 —— 正是 2026-09-28 那个真缺陷")


@case("⭐ 复习层中途抛 KeyboardInterrupt → 笔记**仍然**写出来")
def t_review_interrupt():
    with tempfile.TemporaryDirectory() as d:
        w = _writer(d, api_key="k", polish=False)

        def boom(entries, on_progress=None):       # 签名要跟实现走（多了 on_progress）
            raise KeyboardInterrupt
        w._review_v2 = boom
        w.close()
        assert w.vault_path and pathlib.Path(w.vault_path).exists(), (
            "复习层被打断后笔记没写出来")


@case("⭐⭐ 取消标志置位 → 跳过精修，但笔记**仍然**写出来")
def t_cancel_still_writes():
    """⭐ 这条是「Ctrl+C / [跳过精修] 不丢笔记」的核心保证。

    ⚠️ 为什么要靠标志而不是 KeyboardInterrupt：收尾跑在 **worker** 上，而 Python
       的信号只在主线程跑（PEP 475）—— worker 永远收不到中断。所以上面那两条
       `except KeyboardInterrupt` 判据**在真实流程里是死的**，真正兜底的是这个标志。
    """
    import threading
    with tempfile.TemporaryDirectory() as d:
        w = _writer(d, api_key="k", polish=True)
        cancel = threading.Event()
        cancel.set()                               # 一进来就叫停
        w.close(cancel=cancel)
        assert w.vault_path and pathlib.Path(w.vault_path).exists(), (
            "取消后笔记没写出来 —— 取消的语义是「跳过精修」，不是「放弃笔记」")
        txt = pathlib.Path(w.vault_path).read_text(encoding="utf-8")
        assert "未跑到的那部分是直播版" in txt, (
            f"frontmatter 该记「精修被跳过」那一档，实际没找到：\n{txt[:300]}")


@case("中断那一档在 frontmatter 与人话里都写得明白（不是 failed）")
def t_interrupt_state():
    with tempfile.TemporaryDirectory() as d:
        w = _writer(d, api_key="k", polish=True)
        orig = polish.polish_entries

        def boom(*a, **k):
            raise KeyboardInterrupt
        polish.polish_entries = boom
        try:
            w.close()
        finally:
            polish.polish_entries = orig
        txt = pathlib.Path(w.vault_path).read_text(encoding="utf-8")
        assert "polish: interrupted" in txt, "frontmatter 该记 interrupted"
        assert "精修被跳过" in txt, "该有人话解释，不是只写个代号"


@case("⭐ 窗口在问话前就关了（✕ 正常停止）**但有终端** → 退回终端那条")
def t_route_after_close():
    """⭐ 2026-09-28 的回归就是这一条。

    `✕` 是 overlay 模式的**正常停止方式**（`README.md:310` 逐字：「点悬浮窗右上角
    ✕，或终端按 Ctrl+C（两者都是优雅退出：冲刷队列 + **落盘**）」），而
    `ask_save()` 一看到 `_closed` 就返回 `None` → `give_up` → **整份
    `writer.close()` 被跳过，这节课一个字笔记都不写**。

    ⚠️ `terminal=True` 是**注入**的，不是真去看 `sys.stdin` ——
       否则这条判据的结果会跟着「跑测试的那个终端」变。
    """
    class _Shut:
        _closed = True

        def ask_save(self, n, timeout=60.0, where=""):
            return True                  # 与生产同款：关过窗不再等于放弃
    assert main._wrapup_route(_Shut(), True, terminal=True) == "terminal", (
        "有终端时退回终端那条（它默认存）")


@case("⭐⭐ 双击启动（✕ 过 + **没有终端**）→ 必须走 UI，不许退回虚空")
def t_route_after_close_no_terminal():
    """⭐ 2026-09-29 实测的洞 —— 上面那条在**有终端**时是对的，双击那条路上是错的。

    双击 `ClassLive.app` 时 `✕` 是**唯一**的停止方式，所以 `_closed` 一定为真；
    而 `sitecustomize.py` 把 stdout/stderr 接进日志文件、stdin 也不是 tty
    → 「退回终端」实际是**退回虚空**：问句只写进 `app.log`、默认存，
    而**收尾卡一次都不出现**，11 分钟精修全程屏上空的。

    证据（2026-09-29 11:14 那节课，481 句）：日志里只有
    `📝 本次共记录 481 句双语。存入 Obsidian 吗? [Y/n]`，
    而 `TerminalUI` 的逐句输出（`▸` / `✅`）和字符框**一个都没有**
    → `ui` 是浮窗、`ask_save` 在，只剩 `_closed=True` 这一个分支。
    """
    class _Shut:
        _closed = True

        def ask_save(self, n, timeout=60.0, where=""):
            return True
    assert main._wrapup_route(_Shut(), True, terminal=False) == "ui", (
        "没有终端时「退回终端」= 退回虚空：卡不出现、精修期间屏上什么都没有")


@case("_terminal_usable：非 tty / 已关闭的流 / None 一律算「没有终端」")
def t_terminal_usable():
    class _Tty:
        def isatty(self):
            return True

    class _Pipe:
        def isatty(self):
            return False

    class _Boom:
        def isatty(self):
            raise ValueError("I/O operation on closed file")

    assert main._terminal_usable(_Tty()) is True
    assert main._terminal_usable(_Pipe()) is False
    assert main._terminal_usable(_None()) is False
    assert main._terminal_usable(_Boom()) is False, (
        "流已关闭时 isatty() 抛 ValueError —— 收尾路径上再抛一次就等于丢整节课")


class _None:
    def isatty(self):
        return False


@case("⭐⭐ 已经按过 ✕ 的浮窗：ask_save 返回 True（笔记照写），不是 None")
def t_ask_save_after_close():
    """⭐ 这条钉的是那个洞的**第二半** —— 只改路由是不够的。

    `_closed` 一个标志扛了两件事：「课已经停了」和「用户正看着卡说不存」。
    混在一起时，双击那条路会：路由走 UI（上面那条判据）→ 可 `ask_save` 一进来
    就因为 `_closed` 跳过整段问话、返回 `None` → `give_up` →
    **整份 `writer.close()` 被跳过，这节课一个字笔记都不写**。

    ⚠️ 驱动的是 `Overlay.ask_save` **本体**（不是抄一份逻辑），
       只借一个最小替身喂 `_panel` / `pump` / `wrapup_close`。
    """
    import overlay as ov

    class _Fake:
        _closed = True
        _panel = None

        def pump(self):
            pass

        def wrapup_close(self):
            self.card_closed = True

    f = _Fake()
    got = ov.Overlay.ask_save(f, 3, timeout=0.01)
    assert got is True, (
        f"已经关过窗不算放弃 —— 该默认存，拿到 {got!r}"
        "（None = give_up = 整节课没笔记）")


@case("⭐⭐ 问话**期间**关窗 → ask_save 也返回 True（按存走），卡留着继续显示进度")
def t_ask_save_closed_during_question():
    """⭐ 2026-09-30 **改了契约**（原来这条断的是 `None` = 放弃）。

    **改之前那条真的让一个朋友丢了一节课的笔记**：课上完点 ✕ 停止 → 窗口没撤
    （`a96024f` 起窗口全程留着，它是唯一的退出口）→ 旁边冒出一张卡问「存不存」
    → 他**又点了一次 ✕** 想把窗口关掉 → 落进「放弃」→ 一个字笔记都没写。
    ⚠️ 卡上那句「关窗 = 放弃这份笔记」没人会读，而代价是整节课。
    → 现在**只有显式点「不存」**才算放弃（那条另有人在管：`main.py` 的 `give_up`）。
    """
    import overlay as ov

    class _Fake:
        _closed = False
        _panel = None

        def __init__(self):
            self.card_closed = False

        def pump(self):
            self._closed = True          # 用户在问话期间按了 ✕

        def wrapup_close(self):
            self.card_closed = True

    f = _Fake()
    got = ov.Overlay.ask_save(f, 3, timeout=5.0)
    assert got is True, f"关窗现在按「存」走（不能是 None/False），拿到 {got!r}"
    assert f.card_closed is False, (
        "卡**不能**被收掉 —— 关窗不等于放弃，它接着显示收尾进度")
    assert not hasattr(f, "card_closed") or f.card_closed is False


@case("⭐⭐ 关过窗之后：收尾卡**真的把问题问出来了**，不是一个闪帧")
def t_ask_save_after_close_shows_card():
    """⭐ 2026-09-30 加。**上面那条对这段回归完全无感** —— 它只断言返回值是
    `True`，而返回值从头到尾都是对的；坏掉的是**行为**。

    3.8.2 把循环条件写成 `not self._closed`，而 `✕` 之后 `_closed` 本来就是
    `True`（`_quit` 先 `close()`）→ **循环一次都不跑** → 卡上「存入 / 不存」
    活 **85 毫秒**（本机实测）就被「正在收尾…」盖掉、按钮一起撤走。
    用户看到的是「关闭之后它没有弹窗了」。

    ⚠️ 卡用**替身**（`wrapup.build` 换成记录器），不是真建 AppKit 窗口 ——
       这条判据问的是 `ask_save` 的**时序**，渲染有它自己的判据。
    ⚠️ 变异验证（实跑过）：把循环条件改回 `not self._closed` → 倒计时一次都不出现 → 红。
    """
    import overlay as ov
    import wrapup as wrapup_mod

    events: list[tuple[str, object]] = []

    def _spy_build(**_kw):
        c: dict = {"panel": None}
        c["close"] = lambda: events.append(("close", ""))
        c["set_status"] = lambda t: events.append(("status", t))
        c["set_hint"] = lambda t: events.append(("hint", t))
        c["set_buttons"] = lambda b: events.append(("buttons", len(b)))
        return c

    class _Fake:
        _closed = True          # ← ✕ 是浮窗模式的正常停止方式
        _panel = None

        def pump(self):
            pass

        def wrapup_close(self):
            pass

    real = wrapup_mod.build
    wrapup_mod.build = _spy_build
    try:
        got = ov.Overlay.ask_save(_Fake(), 3, timeout=0.3)
    finally:
        wrapup_mod.build = real

    assert got is True, f"关过窗不算放弃，该默认存，拿到 {got!r}"
    assert any(k == "status" and "保存笔记吗" in str(v)
               for k, v in events), f"卡上没出现过问句：{events}"
    assert any(k == "hint" and "自动保存" in str(v)
               for k, v in events), (
        f"60 秒倒计时一次都没出现 = 循环一次都没跑（那个 85 毫秒的闪帧）：{events}")
    assert any(k == "buttons" and v == 2 for k, v in events), (
        f"「保存 / 不存」两个按钮必须建出来：{events}")
    kinds = [k for k, _ in events]
    assert kinds.index("buttons") < kinds.index("hint"), (
        f"按钮必须先于倒计时出现：{events}")
    assert events[-1] == ("buttons", 0), (
        f"问完之后要把按钮撤掉（超时 = 存），最后一条是 {events[-1]}")


@case("窗口还开着 → 走 UI（在卡上问）")
def t_route_open():
    class _Open:
        _closed = False

        def ask_save(self, n, timeout=60.0, where=""):
            return True
    assert main._wrapup_route(_Open(), False) == "ui"


@case("TerminalUI（有 ask_save 但没驱动 AppKit）→ 仍走终端那条实现")
def t_route_terminal():
    assert main._wrapup_route(main.TerminalUI(), False) == "ui", (
        "TerminalUI.ask_save 本身就是终端实现，走它没问题")
    assert main.TerminalUI().drives_appkit is False


@case("⭐ 卡片变高时 glass 跟着变（不跟的话顶部就没有磨砂底）")
def t_card_layers_follow_height():
    """⚠️ 2026-09-28 OCR 审计发现：`glass`/`scrim`/`drag` 是 `contentView` 的
    **子视图**，AppKit 对代码建的视图**默认不自动缩放** → 卡片一变高，glass 还停在
    初始高度（实测窗口 380×272 / glass 380×200）。
    ⚠️ 变矮时看不出来（glass 从底部往上盖，多出来那截被窗口裁掉）——
       所以只有"状态文字变长"能撞到它。
    """
    import wrapup
    card = wrapup.build()
    assert card is not None, "卡片没建起来（这条判据需要 AppKit）"
    card["set_status"]("很长" * 200)          # 逼它变高
    win_h = card["panel"].frame().size.height
    glass_h = card["_fp"].glass.frame().size.height
    try:
        assert abs(win_h - glass_h) < 1.0, (
            f"窗口高 {win_h:.0f} 而 glass 高 {glass_h:.0f} —— "
            f"顶部 {win_h - glass_h:.0f}px 没有磨砂背景")
    finally:
        # ⚠️ **关窗要进 finally**（2026-09-28 审查指出）：上面那条断言失败的
        #    时候（恰恰就是本用例要抓的那个 bug）原来会跳过 `close()` ——
        #    把一个建好的窗口/AppKit 状态留给后面的用例，造成连带失败、
        #    把真正的第一个失败点盖住。
        card["close"]()
@case("⭐⭐ 按钮多了**不许溢出卡片**（4 个原来右边界 448 > 380，被静默裁掉）")
def t_buttons_never_overflow():
    """⭐ 2026-09-29 修。原来固定 `PAD + i*(BTN_W+BTN_GAP)`：
    3 个刚好（3×100+2×10 = 320 ≤ 344），**第 4 个右边界 448 > 380**
    → 溢出卡片被裁，而 **AppKit 不报错**（按钮一半在窗外、点不到）。

    ⚠️ 现在按个数均分（`BTN_W` 只作上限），按钮**一律等宽** ——
       所以「有几个按钮」不再改变单个按钮的观感（≤3 个时与以前完全一样）。
    """
    import wrapup
    card = wrapup.build()
    assert card is not None, "卡片没建起来（这条判据需要 AppKit）"
    try:
        from AppKit import NSButton as _NSB
        for n in (1, 2, 3, 4, 5):
            card["set_buttons"]([(f"按{i}", (lambda: None)) for i in range(n)])
            card["panel"].displayIfNeeded()
            # ⚠️ 用 `isinstance` 而不是 `type(v).__name__ == "NSButton"`：
            #    2026-10-18 起按钮是 `panel.make_button` 造的**子类**
            #    （`_ClassLivePressButton`，带按压反馈）—— 按类名精确匹配会一个都数不到，
            #    判据看着还在、其实恒真（"画出来 0 个按钮，期望 1" 当场抓到）。
            btns = [v for v in card["_fp"].glass.subviews() if isinstance(v, _NSB)]
            assert len(btns) == n, f"画出来 {len(btns)} 个按钮，期望 {n}"
            right = max(float(b.frame().origin.x) + float(b.frame().size.width)
                        for b in btns)
            assert right <= wrapup.WIDTH - wrapup.PAD + 0.01, (
                f"{n} 个按钮时最右边界 {right:.1f} 超出卡片"
                f"（上限 {wrapup.WIDTH - wrapup.PAD:.1f}）—— 会被静默裁掉")
            left = min(float(b.frame().origin.x) for b in btns)
            assert left >= wrapup.PAD - 0.01, f"{n} 个按钮时最左边界 {left:.1f} 出了左边距"
            # ⭐ 右对齐、第一颗（主操作）在最右（2026-10-13）—— 改回从左往右排这条就红
            assert abs(right - (wrapup.WIDTH - wrapup.PAD)) < 0.01, f"没贴右边：{right:.1f}"
            first = [b for b in btns if b.title() == "按0"]
            assert first and abs(float(first[0].frame().origin.x + first[0].frame().size.width)
                                 - right) < 0.01, "第一颗（主操作）不在最右"
    finally:
        card["close"]()


@case("⚠️ 按钮**多到放不下** -> 报错，不许悄悄少画一个")
def t_too_many_buttons_raises():
    import wrapup
    card = wrapup.build()
    assert card is not None, "卡片没建起来（这条判据需要 AppKit）"
    try:
        n = 20                                   # 20×60 + 19×10 = 1390 ≫ 344
        try:
            card["set_buttons"]([(f"按{i}", (lambda: None)) for i in range(n)])
        except ValueError:
            return                               # ✅ 正是要的行为
        raise AssertionError(f"{n} 个按钮没报错 —— 会静默裁掉几个，用户点不到")
    finally:
        card["close"]()


@case("⭐ 非折行标签（标题 / hint）真的关掉了折行 + 给了省略号")
def t_nonwrap_labels_truncate():
    """⭐ 2026-09-29 修。`NSTextField` 默认 `wraps=True` + `WordWrapping`，
    配上固定高度（`HINT_H = 17` 只够一行）的效果是「**换行、第二行被静默吃掉**」
    —— 不留省略号、不报错。同 `panel.make_label` 文件头记的那个坑。

    ⚠️ 判据钉**行为**：超长标题不许折成两行（`maximumNumberOfLines` 为 1），
       且截断方式必须是**尾部省略号**（不是直接切掉）。
    """
    import wrapup
    long_title = "很长的标题" * 20
    card = wrapup.build(title=long_title)
    assert card is not None, "卡片没建起来（这条判据需要 AppKit）"
    try:
        from AppKit import (NSLineBreakByTruncatingTail,
                            NSLineBreakByWordWrapping)
        # ⚠️⚠️ **必须用卡片自己的读回口，不能靠遍历 + 「跳过 0」** ——
        #    `NSTextField` 的 `maximumNumberOfLines` **默认就是 0**（实测），
        #    与 `wrap=True` 那支设的值**一模一样**，所以"跳过 0"会把变异的标签
        #    也一起跳过 → 判据没有区分能力（第一版就是这么写的，
        #    变异验证当场指出：把非折行那支删掉它照样绿）。
        #    本文件 `get_app_state` 那类教训：**用一个能把两态分开的量**。
        hint = card["_hint_lbl"]
        assert int(hint.maximumNumberOfLines()) == 1, (
            f"hint 没关折行 —— 长文本会换行、第二行被静默吃掉（不留省略号）"
            f"（maximumNumberOfLines={hint.maximumNumberOfLines()}）")
        assert int(hint.lineBreakMode()) == NSLineBreakByTruncatingTail, (
            f"hint 截断方式不是尾部省略号：{hint.lineBreakMode()}")
        # 反面：状态行**必须**保持可折行（它是唯一会长的那一个）
        st = card["_status_lbl"]
        assert int(st.lineBreakMode()) == NSLineBreakByWordWrapping, (
            f"状态行被改成不折行了 —— 长状态会被截断：{st.lineBreakMode()}")
    finally:
        card["close"]()


@case("⭐ 精修整批失败时，`stats` 里要记下**原因**（原来只有两个数字）")
def t_polish_records_error_reason():
    """⭐ 2026-09-29 修。原来 `except Exception: failed += 1; continue` ——
    整节精修全挂时调用方只看到 `failed/batches` 两个数字，
    分不清是「API key 失效」/「429 或 5xx」/「截断导致 JSON 解析失败」——
    排障成本很高（而本模块的立身处就是"把丢内容变成可观测"）。

    ⚠️ 只留**第一条**：同一种失败整节重复，全存会撑爆 stats。
    """
    import polish
    entries = [dict(ts="10:00:00", en=f"e{i}", zh="z", asr="") for i in range(5)]
    st: dict = {}
    orig = polish._chat

    def boom(*a, **k):
        raise RuntimeError("401 Unauthorized")
    polish._chat = boom
    try:
        polish.polish_entries(entries, "k", "m", batch=5, stats=st)
    finally:
        polish._chat = orig
    assert st.get("failed") == 1, f"failed 计数不对：{st!r}"
    assert "401" in str(st.get("error") or ""), \
        f"没记下失败原因 —— 排障只剩两个数字：{st!r}"

    # 反面：**成功时不该有 error**（别修成"永远记一句"）
    st2: dict = {}
    polish._chat = lambda *a, **k: {"items": [{"i": i, "en": "E", "zh": "Z"}
                                              for i in range(5)]}
    try:
        polish.polish_entries([dict(e) for e in entries], "k", "m", batch=5,
                              stats=st2)
    finally:
        polish._chat = orig
    assert st2.get("error") == "" and st2.get("failed") == 0, \
        f"成功时不该记失败原因：{st2!r}"


@case("⭐ `polish_entries` 的 on_progress 是 (stage, done, total) 三元组")
def t_progress_shape():
    seen: list[tuple] = []
    entries = [dict(ts="10:00:00", en=f"e{i}", zh=f"z{i}", asr="", star=False)
               for i in range(5)]
    orig = polish._chat
    polish._chat = lambda *a, **k: {"items": [{"i": i, "en": "E", "zh": "Z"}
                                              for i in range(5)]}
    try:
        polish.polish_entries(entries, "k", "m", batch=5,
                              on_progress=lambda *a: seen.append(a))
    finally:
        polish._chat = orig
    assert seen, "on_progress 一次都没被调"
    for got in seen:
        assert len(got) == 3, f"该是三元组 (stage, done, total)，得到 {got!r}"
        stage, done, total = got
        assert isinstance(stage, str) and stage in polish.STAGE_NAME, (
            f"stage 该是 STAGE_NAME 里的机器名，得到 {stage!r}")
        assert isinstance(done, int) and isinstance(total, int)
    assert seen[-1][0] == "polish" and seen[-1][2] == 5, f"最后一条 {seen[-1]!r}"


@case("⭐⭐ 模型给非字符串的 en/zh -> 不抛（原来整节课精修中断）")
def t_polish_nonstring_fields():
    """⭐ 2026-09-29 修。`(it.get("en") or "").split()` —— `12 or ""` 是 **`12`**，
    不是 `""` → `.split()` 抛 `AttributeError`。而这一段在 `_chat` 的 try
    **之外** → **整节课的精修中断**（不只是那一条丢掉）。

    ⚠️ 上面已经挡了「`it` 不是 dict」—— 同一条纪律，字段也要挡。
    """
    entries = [dict(ts="10:00:00", en="orig", zh="原", asr="", star=False)]
    orig = polish._chat
    # 各种模型可能吐出来的脏形状
    for bad in ({"i": 0, "en": 12, "zh": 34},
                {"i": 0, "en": ["a", "b"], "zh": "好"},
                {"i": 0, "en": {"x": 1}, "zh": None}):
        polish._chat = lambda *a, **k: {"items": [bad]}
        try:
            got = polish.polish_entries([dict(e) for e in entries], "k", "m",
                                        batch=5)
        except Exception as e:                                 # noqa: BLE001
            raise AssertionError(f"{bad!r} 让精修抛了 {type(e).__name__}: {e}")
        finally:
            polish._chat = orig
        assert isinstance(got, list) and len(got) == 1, f"{bad!r} -> {got!r}"
    # 反面：**正常字符串照样要采纳**（别修成"一律丢掉"）
    polish._chat = lambda *a, **k: {"items": [{"i": 0, "en": " fixed ", "zh": "改"}]}
    try:
        got2 = polish.polish_entries([dict(e) for e in entries], "k", "m", batch=5)
    finally:
        polish._chat = orig
    assert got2[0]["en"] == "fixed", f"正常字符串没被采纳：{got2[0]!r}"


@case("stage 显示名只有一份表；未知名显示原名，不显示空白")
def t_stage_table():
    assert polish.progress_text("polish", 3, 10) == "精修 3/10…"
    assert polish.progress_text("who_knows", 1, 2) == "who_knows 1/2…", (
        "不认识的 stage 该显示原名 —— 空白看起来像卡住了")
    for k in ("polish", "polish_partial", "review"):
        assert k in polish.STAGE_NAME, f"{k} 不在 STAGE_NAME 里"


@case("⭐ `wrapup.measure_text_h` 与 `overlay._measure_text_h` **行为必须一致**")
def t_measure_text_h_agree():
    """§15 的一条旧账：同一段实现抄了**两份**（`overlay.py:256` / `wrapup.py:53`）。

    ⚠️ **为什么不合并**（`wrapup` 那份的 docstring 自己写了）：`overlay` 那份在
       **动画路径**上被每帧调用，搬动的收益不抵风险。⭐ **那条理由成立** ——
       所以这里**不合并**（不替作者改那个决定）。
    ⚠️⚠️ **但「行为必须保持一致」此前只写在注释里，没有任何东西在保证它。**
       改一份、忘另一份，表现是「某个界面静默裁掉一行」
       （`NSTextField` 超 `maximumNumberOfLines` 既不省略也不报错），
       而两边**各自的判据都不会红** —— 因为它们量的都是自己那份。
    → 所以钉的是**行为**（同输入必须同输出），不是钉源码文本。
    ⚠️ 变异验证（做实了）：把任一处的 `- 2.0` 去掉 / 把
       `NSStringDrawingUsesLineFragmentOrigin` 换成 0 -> 这条红。
    """
    import overlay
    import wrapup
    from AppKit import NSFont

    f = NSFont.systemFontOfSize_(13.0)
    cases = ["短",
             "一句话中文测试，看看折行高度对不对。",
             "A somewhat longer English sentence that must wrap at least once.",
             "混合 mixed 中英 text " * 6]
    for text in cases:
        for w in (60.0, 200.0, 640.0):
            a = overlay._measure_text_h(text, w, f)
            b = wrapup.measure_text_h(text, w, f)
            assert a == b, f"{text[:18]!r} @宽度{w}: overlay={a!r} wrapup={b!r}"


@case("⭐⭐ 没设笔记库：不问「存入 Obsidian 吗」、结论留住等点关闭、卡上写「笔记库」")
def t_no_vault_does_not_ask():
    """2026-10-12 朋友实测：没库时照样问「存入 Obsidian 吗？」，她点「存」，结论
    「没设库」在一张 3 秒就关的卡上 —— 她以为存好了，好几节课都没进 Obsidian。"""
    w = ow.ObsidianWriter(None, "TESTX", mode="ask")
    assert w.enabled and not w.writes_notes, "有记录、没库 → writes_notes 必须是 False"
    plan = main._wrapup_plan(w.enabled, w.writes_notes, w.mode)
    assert plan == "notice", f"没库还在问存不存：plan={plan!r}"
    w._n = 5
    asked = []
    msg = w.close(ask=lambda n: asked.append(n) or True)
    assert not asked, "没库时 close() 不该再问"
    assert "笔记库" in msg and w.session_path.name in msg, f"结论没说下次怎么办 / 记录在哪：{msg!r}"
    assert main._wrapup_hold(True, plan, msg), "没生成笔记那句必须留住，不能 3 秒自动关"
    # 对照：有库照旧问、成功照旧 3 秒退；失败照旧留
    with tempfile.TemporaryDirectory() as d:
        w2 = ow.ObsidianWriter(d, "TESTX", mode="ask")
        assert w2.writes_notes
        assert main._wrapup_plan(w2.enabled, w2.writes_notes, w2.mode) == "ask"
        assert not main._wrapup_hold(True, "ask", "📝 已存入 …")
        assert main._wrapup_hold(False, "ask", "")
        assert main._wrapup_plan(True, True, "yes") == "auto"
    # `--save-notes no`：连记录都没有，不是「没库」那条
    w3 = ow.ObsidianWriter(None, "TESTX", mode="no")
    assert main._wrapup_plan(w3.enabled, w3.writes_notes, w3.mode) == "auto"
    assert not main._wrapup_hold(True, "auto", "")


@case("记下的库路径不是绝对路径 → 当没设（不按安装目录解析）；remember 存绝对路径")
def t_vault_file_must_be_absolute():
    with tempfile.TemporaryDirectory() as root:
        cfg = ow.paths.vault_config(root=root)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text("Users/someone/Documents/Obsidian Vault\n", encoding="utf-8")
        assert ow.resolve_vault(None, env={}, root=root) is None, "相对路径被照用了"
        cfg.write_text("/Users/someone/Vault\n", encoding="utf-8")
        assert ow.resolve_vault(None, env={}, root=root) == "/Users/someone/Vault"
        ow.remember_vault("rel/vault", root=root)
        got = cfg.read_text(encoding="utf-8").strip()
        assert os.path.isabs(got) and got.endswith("rel/vault"), f"存成了 {got!r}"


def main_() -> int:
    print("=" * 60)
    for name, fn in CASES:
        try:
            fn()
        except AssertionError as e:
            print(f"  ❌ {name}\n      {str(e)[:220]}")
            CASES_FAIL.append(name)
        except Exception as e:                                 # noqa: BLE001
            print(f"  ❌ {name}\n      {type(e).__name__}: {str(e)[:200]}")
            CASES_FAIL.append(name)
        else:
            print(f"  ✅ {name}")
    print("=" * 60)
    print(f"{len(CASES) - len(CASES_FAIL)}/{len(CASES)} 通过")
    for n in CASES_FAIL:
        print(f"  ❌ {n}")
    shutil.rmtree(_SESSIONS_ISO, ignore_errors=True)
    return 1 if CASES_FAIL else 0


# ---------------------------------------------------------------- 精修默认关（2026-10-12）

@case("⭐⭐ `--polish` 的**默认值**是 off —— 精修不再必须，默认只生成笔记")
def t_polish_default_is_off():
    """⚠️ 判据走的是 `main.main()` **真解析一遍**（把 `run` 换掉），
    不是去源码里 grep 一句 `default="off"` —— 后者换个写法（或挪个位置）就假绿。"""
    from unittest import mock
    got: dict = {}
    with mock.patch.object(main, "run", lambda a: got.update(vars(a))), \
         mock.patch.object(sys, "argv", ["main.py"]):
        main.main()
    # 改坏：把 `--polish` 的 default 改回 "auto" -> 这条红。
    assert got.get("polish") == "off", f"默认变成了 {got.get('polish')!r}"


@case("⭐ `--polish auto` 仍然能开回来（代码与开关都留着）")
def t_polish_can_still_be_turned_on():
    from unittest import mock
    got: dict = {}
    with mock.patch.object(main, "run", lambda a: got.update(vars(a))), \
         mock.patch.object(sys, "argv", ["main.py", "--polish", "auto"]):
        main.main()
    assert got.get("polish") == "auto", got.get("polish")


@case("⭐⭐ 「没精修」不再在正文报警 —— 事实进抬头 `polish:`，正文只留异常")
def t_polish_off_has_no_body_warning():
    # 改坏：把 `_POLISH_NOTE["off"]` 改回那句 ⚠ -> 第一条红。
    assert ow._POLISH_NOTE["off"] == "", ow._POLISH_NOTE["off"]
    # ⚠️ 反过来：真正的异常三档**必须**还在（别顺手把它们一起清了）。
    for st in ("failed", "partial", "interrupted"):
        assert ow._POLISH_NOTE[st].strip(), f"{st} 那档被清空了"
    # 行为面：渲染一遍真笔记 —— off 那版正文里不该出现「未精修」，failed 那版必须有
    with tempfile.TemporaryDirectory() as d:
        w = _writer(d)
        e = [{"ts": "10:00:00", "en": "hello", "asr": "hello", "zh": "你好", "star": False}]
        off_txt = w._render_note(e, {}, polish_state="off")
        fail_txt = w._render_note(e, {}, polish_state="failed")
        assert "未精修" not in off_txt, off_txt[:300]
        assert "精修未生效" in fail_txt, fail_txt[:300]
        # ⭐ 事实没丢：抬头照旧记着这节精修成什么样
        assert "polish: off" in off_txt
        assert "polish: failed" in fail_txt


@case("⭐ 点了「不存」要说逐句记录在哪、怎么补；零句不多嘴")
def t_gave_up_hint():
    card, term = main._gave_up_hint("/x/sessions/2026-10-13_150815_ECON10740.md", "ECON10740", 520)
    assert "520" in card and "2026-10-13_150815_ECON10740.md" in card, card
    # 判据指向那条命令本身：脚本路径真实存在、参数是会话文件 + 课号
    import shlex
    cmd = shlex.split(term.splitlines()[-1])
    assert cmd[0] == sys.executable and os.path.exists(cmd[1]) and cmd[1].endswith("rebuild_note.py"), cmd
    assert cmd[2:] == ["/x/sessions/2026-10-13_150815_ECON10740.md", "ECON10740"], cmd
    # 路径带空格（.app 放在「应用程序 副本」之类的地方）也要能直接复制粘贴
    sp = main._gave_up_hint("/x/my sessions/a.md", "C", 1)[1].splitlines()[-1]
    assert shlex.split(sp)[2] == "/x/my sessions/a.md", sp
    assert main._gave_up_hint("/x/a.md", "C", 0) == ("", "")
    assert main._gave_up_hint(None, "C", 5) == ("", "")
    assert main._gave_up_hint("/x/a.md", None, 3)[1].endswith("<课号>")


# ---------------------------------------------------------------- 3.10：笔记那一步的补生成

def _journal_fixture(d, stem, *, note="pending", note_file="", h1="# ECON10790 · 2026-10-14 · 实时会话日志\n\n",
                     body="> [!abstract] 10:00:00\n> hello world\n\n",
                     tail=".pending.json"):
    """造一节课的现场：会话文件 + 残局 journal。返回 `(sess, mk)`。

    `tail` 给 `.pending.json`（默认）或 `.recovered.json` —— 后者是 `recover_pending`
    处理完改成的那名字，补笔记**必须也认它**（D25）。
    """
    sess = pathlib.Path(d) / (stem + ".md")
    sess.write_text(h1 + body, encoding="utf-8")
    mk = pathlib.Path(d) / (stem + tail)
    steps = {"transcode": "done", "report": "pending", "upload": "pending", "note": note}
    mk.write_text(__import__("json").dumps(
        {"stem": stem, "started": "x", "steps": steps, **({"note_file": note_file}
                                                          if note_file else {})},
        ensure_ascii=False), encoding="utf-8")
    return sess, mk


def _journal_pid(mk, pid) -> None:
    """往残局 journal 里塞一个 `pid`（真实 `TestSession` 开录时就这么写）。"""
    import json
    p = pathlib.Path(mk)
    j = json.loads(p.read_text(encoding="utf-8"))
    j["pid"] = pid
    p.write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")


def _dead_pid() -> int:
    """起一个子进程、等它退出，拿那个**已经死了**的 pid（不是编的）。"""
    import subprocess
    pr = subprocess.Popen([sys.executable, "-c", "pass"])
    pr.wait()
    return pr.pid


def _journal_steps(mk) -> dict:
    import json
    return (json.loads(pathlib.Path(mk).read_text(encoding="utf-8")).get("steps") or {})


def _wait(pred, timeout: float = 5.0) -> bool:
    """等一个条件成立（有界）—— 补生成跑在**后台线程**上，落笔是异步的。"""
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return pred()


@case("⭐⭐ 没有 journal / `note` 不是 pending -> 一条都不碰")
def t_note_resume_noop():
    with tempfile.TemporaryDirectory() as d:
        r = main.resume_pending_notes(d, online=lambda: True,
                                      rebuild=lambda *a, **k: {"ok": True})
        assert r == {"found": 0, "attempted": 0, "done": 0, "skipped": 0, "failed": 0}, r
        _sess, _mk = _journal_fixture(d, "2026-10-14_160000_ECON10790", note="done")
        r2 = main.resume_pending_notes(d, online=lambda: True,
                                       rebuild=lambda *a, **k: {"ok": True})
        assert r2["found"] == 0, r2


@case("⭐⭐ 下课点了「不存」→ journal 记 skipped，下次开机**不补**（Owen 10-19）")
def t_note_resume_user_said_no():
    import testmode as _tmod
    with tempfile.TemporaryDirectory() as d:
        _sess, mk = _journal_fixture(d, "2026-10-19_024046_测试")
        t = _tmod.TestSession.__new__(_tmod.TestSession)
        t._pending_marker = mk
        t.journal_note_skipped()
        assert _journal_steps(mk)["note"] == "skipped", _journal_steps(mk)
        calls = []
        r = main.resume_pending_notes(
            d, online=lambda: True,
            rebuild=lambda *a, **k: (calls.append(1), {"ok": True})[1])
        assert r["found"] == 0 and not calls, (r, calls)
        src = pathlib.Path(main.__file__).read_text(encoding="utf-8")
        i = src.index("give_up = (ans is False)")
        assert "tester.journal_note_skipped()" in src[i:i + 300], "点「不存」之后没记 skipped"


@case("⭐⭐ 后台 worker 还活着 -> 不补第二份（§12 第 2 条：活 worker 不许被当残局）")
def t_note_resume_skips_live_worker():
    import note_jobs as _nj
    stem = "2026-11-04_160000_ECON10790"

    def _run(jd):
        """一个干净的现场（补成功会把 journal 改成 done，所以每个分支各用一份）。"""
        d = tempfile.mkdtemp()
        _journal_fixture(d, stem)
        calls = []
        _ths: list = []
        r = main.resume_pending_notes(
            d, online=lambda: True, jobs_root=jd, threads=_ths,
            rebuild=lambda *a, **k: (calls.append(1), {"ok": True})[1])
        for _t in _ths:
            _t.join(5)
        return r, calls

    with tempfile.TemporaryDirectory() as jd:
        # ① 没有任务记录 -> 照常补
        r0, c0 = _run(jd)
        assert r0["attempted"] == 1 and c0, r0
        # ② 有活任务 -> 一条都不补
        assert _nj.claim(stem, root=jd) is True
        r1, c1 = _run(jd)
        # ⚠️ 变异验证：把 `if _nj.alive(...)` 那段删掉 -> attempted==1、calls 非空，这条红。
        assert r1["attempted"] == 0 and r1["skipped"] == 1 and not c1, (r1, c1)
        # ③ 任务结束了就该补
        _nj.finish(stem, root=jd)
        r2, c2 = _run(jd)
        assert r2["attempted"] == 1 and c2, (r2, c2)


@case("⭐⭐ D25 残局已改名成 `.recovered.json` -> 补笔记**照样扫到**（默认配置下不再空转）")
def t_note_resume_recovered_tail():
    with tempfile.TemporaryDirectory() as d:
        # ⚠️ 现场：`recover_pending` 已把 `.pending.json` 改名成 `.recovered.json`
        #    （音频全是 opus 时是**同步改名**），note 仍欠着。旧的 glob 只认前者。
        _sess, mk = _journal_fixture(d, "2026-10-14_160000_ECON10790",
                                     tail=".recovered.json")
        out_note = pathlib.Path(d) / "Lectures" / "2026-10-14_160000_ECON10790.md"
        out_note.parent.mkdir()
        seen = []

        def _fake_rebuild(sess, *, log=None, **k):
            seen.append(str(sess))
            out_note.write_text("note", encoding="utf-8")
            return {"ok": True, "note": str(out_note), "error": ""}

        _ths: list = []
        r = main.resume_pending_notes(d, online=lambda: True, rebuild=_fake_rebuild,
                                      jobs_root=d, threads=_ths)
        for _t in _ths:
            _t.join(5)
        # ⚠️ 变异验证：`main.resume_pending_notes` 的 glob 改回只认 `PENDING_TAIL`
        #    -> found==0、一个都不补（D25 的原症状）。
        assert r["found"] == 1 and r["attempted"] == 1 and seen, (r, seen)
        _wait(lambda: _journal_steps(mk).get("note") == "done")
        assert _journal_steps(mk)["note"] == "done", _journal_steps(mk)


@case("⭐⭐ `note_file` 记着、文件也在 -> 记 done，不重建")
def t_note_resume_already_written():
    with tempfile.TemporaryDirectory() as d:
        note = pathlib.Path(d) / "2026-10-14_ECON10790.md"
        note.write_text("note", encoding="utf-8")
        _sess, mk = _journal_fixture(d, "2026-10-14_160000_ECON10790", note_file=str(note))
        calls = []
        r = main.resume_pending_notes(
            d, online=lambda: True, jobs_root=d,
            rebuild=lambda *a, **k: (calls.append(1), {"ok": True})[1])
        # 改坏：把 `if nf and pathlib.Path(nf).is_file():` 那段删掉 -> 这条红（会重建）。
        assert r["done"] == 1 and r["attempted"] == 0 and not calls, (r, calls)
        assert _journal_steps(mk)["note"] == "done", _journal_steps(mk)


@case("⭐⭐ 离线 -> 什么都不记（下次启动再补），不重建")
def t_note_resume_offline():
    with tempfile.TemporaryDirectory() as d:
        _sess, mk = _journal_fixture(d, "2026-10-14_160000_ECON10790")
        calls = []
        r = main.resume_pending_notes(
            d, online=lambda: False,
            rebuild=lambda *a, **k: (calls.append(1), {"ok": True})[1])
        # 改坏：把 `if not on():` 那段删掉 -> 这条红（离线也去重建）。
        assert r["skipped"] == 1 and r["attempted"] == 0 and not calls, (r, calls)
        assert _journal_steps(mk)["note"] == "pending", _journal_steps(mk)


@case("⭐⭐ 在线 -> 后台补；成功记 done + note_file（**每节一次**）")
def t_note_resume_rebuild_ok():
    with tempfile.TemporaryDirectory() as d:
        _sess, mk = _journal_fixture(d, "2026-10-14_160000_ECON10790")
        out_note = pathlib.Path(d) / "Lectures" / "2026-10-14_ECON10790.md"
        out_note.parent.mkdir()
        seen = []

        def _fake_rebuild(sess, *, log=None, **k):
            seen.append(str(sess))
            out_note.write_text("note", encoding="utf-8")
            return {"ok": True, "note": str(out_note), "error": ""}

        _ths: list = []
        r = main.resume_pending_notes(d, online=lambda: True, rebuild=_fake_rebuild,
                                      jobs_root=d, threads=_ths)
        for _t in _ths:
            _t.join(5)
        assert r["attempted"] == 1 and seen and seen[0].endswith("ECON10790.md"), (r, seen)
        _wait(lambda: _journal_steps(mk).get("note") == "done")
        import json
        j = json.loads(mk.read_text(encoding="utf-8"))
        assert j["steps"]["note"] == "done" and j.get("note_file") == str(out_note), j
        # ⚠️ **每节一次**：再跑一遍不会再来（不再是 pending）
        r2 = main.resume_pending_notes(d, online=lambda: True, rebuild=_fake_rebuild)
        assert r2["found"] == 0 and len(seen) == 1, (r2, seen)


@case("⭐⭐ 重建失败 -> 记 failed（不再重试，免得每次开课都白跑）")
def t_note_resume_rebuild_fail():
    with tempfile.TemporaryDirectory() as d:
        _sess, mk = _journal_fixture(d, "2026-10-14_160000_ECON10790")
        _ths: list = []
        r = main.resume_pending_notes(
            d, online=lambda: True, jobs_root=d, threads=_ths,
            rebuild=lambda *a, **k: {"ok": False, "error": "没设库"})
        for _t in _ths:
            _t.join(5)
        assert r["attempted"] == 1, r
        _wait(lambda: _journal_steps(mk).get("note") == "failed")
        r2 = main.resume_pending_notes(d, online=lambda: True,
                                       rebuild=lambda *a, **k: {"ok": True})
        assert r2["found"] == 0, r2


@case("⭐⭐ 同日同课已有一份**不早于**会话文件的笔记 -> 跳过，绝不生成第二份")
def t_note_resume_existing_note():
    with tempfile.TemporaryDirectory() as d:
        _sess, mk = _journal_fixture(d, "2026-10-14_160000_ECON10790")
        vault = pathlib.Path(d) / "vault"
        (vault / "Lectures").mkdir(parents=True)
        note = vault / "Lectures" / "2026-10-14_161200_ECON10790.md"
        note.write_text("note", encoding="utf-8")          # 比会话文件新
        os.utime(note, (time.time() + 5, time.time() + 5))
        saved = ow.resolve_vault
        ow.resolve_vault = lambda cli=None, **k: str(vault)
        calls = []
        try:
            _ths: list = []
            r = main.resume_pending_notes(
                d, online=lambda: True, jobs_root=d, threads=_ths,
                rebuild=lambda *a, **k: (calls.append(1), {"ok": True})[1])
            for _t in _ths:
                _t.join(5)
        finally:
            ow.resolve_vault = saved
        # 改坏：把 `_note_looks_written` 那段删掉 -> 这条红（会多出一份笔记）。
        assert r["done"] == 1 and not calls, (r, calls)
        assert _journal_steps(mk)["note"] == "done", _journal_steps(mk)
        # ⚠️ 而**比会话文件旧**的笔记不算（那是上一节课的）—— 这时该去重建。
        os.utime(note, (time.time() - 3600, time.time() - 3600))
        _sess2, mk2 = _journal_fixture(d, "2026-10-14_170000_ECON10790")
        calls2 = []
        ow.resolve_vault = lambda cli=None, **k: str(vault)
        try:
            _ths2: list = []
            r2 = main.resume_pending_notes(
                d, online=lambda: True, jobs_root=d, threads=_ths2,
                rebuild=lambda *a, **k: (calls2.append(1), {"ok": False, "error": "x"})[1])
            for _t in _ths2:
                _t.join(5)
        finally:
            ow.resolve_vault = saved
        assert r2["attempted"] == 1 and calls2, (r2, calls2)
        # ⚠️ 等后台那条线程落完笔再走（不然 `TemporaryDirectory` 清理会撞上它的写）
        _wait(lambda: _journal_steps(mk2).get("note") == "failed")


@case("⭐ 认（课号, 日期）：抬头优先、文件名兜底、垃圾给空")
def t_session_course_date():
    # 改坏：把抬头那条正则删掉 -> 第一条红（只剩文件名兜底，改过名的会话就认不出）。
    assert main._session_course_date(
        pathlib.Path("x.md"), "# ECON10790 · 2026-10-14 · 实时会话日志\n\n") == (
            "ECON10790", "2026-10-14")
    assert main._session_course_date(
        pathlib.Path("2026-10-14_160000_ECON10740.md"), "（没有抬头）") == (
            "ECON10740", "2026-10-14")
    assert main._session_course_date(pathlib.Path("x.md"), "hello") == ("", "")


@case("⭐⭐ journal 里 pid 是**本进程** -> 这节还在上，不补、不动 journal")
def t_note_resume_self_pid():
    """⚠️⚠️ 真缺陷（11-18 起每节开课都报「笔记没补成」）：测试模式开课**先**写
    `<stem>.pending.json`（steps.note=pending + pid），后台 `_resume_notes_bg`
    后跑 → 把**正在上的这一节**当成上次的残局，拿空 `.md` 去 rebuild → 记 failed
    → 本节崩溃后下次启动**再也不补笔记**。
    改坏：去掉 `pid` 那条判活 -> 这条红（attempted=1、journal 变 failed）。"""
    with tempfile.TemporaryDirectory() as d:
        _sess, mk = _journal_fixture(d, "2026-11-20_100000_ECON10790")
        _journal_pid(mk, os.getpid())
        calls = []
        _ths: list = []
        r = main.resume_pending_notes(
            d, online=lambda: True, jobs_root=d, threads=_ths,
            rebuild=lambda *a, **k: (calls.append(1), {"ok": True})[1])
        # ⚠️ 先把后台线程等完再断言 —— 不然它落笔会撞上临时目录清理（红得看不清）。
        for _t in _ths:
            _t.join(5)
        note_step = _journal_steps(mk).get("note")
    assert r["found"] == 1 and r["skipped"] == 1, r
    assert r["attempted"] == 0 and not calls, (r, calls)
    assert note_step == "pending", note_step


@case("⭐⭐ journal 里 pid 已退出 -> 照常补（那是真的残局）")
def t_note_resume_dead_pid():
    with tempfile.TemporaryDirectory() as d:
        _sess, mk = _journal_fixture(d, "2026-11-20_110000_ECON10790")
        _journal_pid(mk, _dead_pid())
        out_note = pathlib.Path(d) / "Lectures" / "2026-11-20_110000_ECON10790.md"
        out_note.parent.mkdir()
        calls = []

        def _fake_rebuild(sess, *, log=None, **k):
            calls.append(str(sess))
            out_note.write_text("note", encoding="utf-8")
            return {"ok": True, "note": str(out_note), "error": ""}

        _ths: list = []
        r = main.resume_pending_notes(d, online=lambda: True, rebuild=_fake_rebuild,
                                      jobs_root=d, threads=_ths)
        for _t in _ths:
            _t.join(5)
        assert r["attempted"] == 1 and calls, (r, calls)
        _wait(lambda: _journal_steps(mk).get("note") == "done")
        assert _journal_steps(mk)["note"] == "done", _journal_steps(mk)


@case("⭐ journal 里没有 pid（老版本写的）-> 按原逻辑照常补")
def t_note_resume_no_pid():
    with tempfile.TemporaryDirectory() as d:
        _sess, mk = _journal_fixture(d, "2026-11-20_120000_ECON10790")
        _ths: list = []
        r = main.resume_pending_notes(
            d, online=lambda: True, jobs_root=d, threads=_ths,
            rebuild=lambda *a, **k: {"ok": False, "error": "x"})
        for _t in _ths:
            _t.join(5)
        assert r["attempted"] == 1, r
        _wait(lambda: _journal_steps(mk).get("note") == "failed")


@case("⭐ 开机那条路真的接了 `resume_pending_notes`（且失败不挡开课）")
def t_note_resume_wired():
    src = (pathlib.Path(__file__).resolve().parent.parent / "main.py").read_text(
        encoding="utf-8")
    assert "resume_pending_notes(_owmod.SESSIONS" in src, "开机那段没接上"
    # ⚠️ 它在 try/except 里（清残局不许挡住开课 —— 与 `recover_pending` 同一条纪律）
    i = src.index("resume_pending_notes(_owmod.SESSIONS")
    seg = src[i:i + 400]
    assert "except Exception" in seg, seg[:200]


@case("⭐⭐ `rebuild_note_for`：同一条管道（mode=no -> 接管 -> close），两个细节都在")
def t_rebuild_note_for_adapter():
    """⚠️ 与 `scripts/rebuild_note.py` **同一条管道**：构造 `mode="no"` 的 writer、
    接管成"已跑完的一节"、`close()`。这里用一个**假 writer** 钉住接线（真 writer 的
    行为归 `t_writer_*` 那些用例）。"""
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        # ⚠️ 末行**故意截断**（多字节汉字只剩半个）—— `errors="replace"` 那条判据。
        sess = d / "2026-10-14_160000_ECON10790.md"
        sess.write_bytes(
            b"# ECON10790 \xc2\xb7 2026-10-14 \xc2\xb7 \xe5\xae\x9e\xe6\x97\xb6\xe4\xbc\x9a\xe8\xaf\x9d\xe6\x97\xa5\xe5\xbf\x97\n\n"
            b"> [!abstract] 10:00:00\n> hello world \xe4\xb8")
        note = d / "vault" / "Lectures" / "2026-10-14_ECON10790.md"
        note.parent.mkdir(parents=True)
        got: dict = {}

        class _FakeW:
            inst = None

            def __init__(self, **kw):
                got["kw"] = kw
                self.vault_path = None
                _FakeW.inst = self

            def close(self):
                note.write_text("note", encoding="utf-8")     # 真 writer 就是在这写盘
                self.vault_path = note
                return "📝 已存入 Obsidian"

            @staticmethod
            def _parse(text):
                return [ln for ln in text.splitlines() if ln.startswith("> [!abstract]")]

        saved_w, saved_v = ow.ObsidianWriter, ow.resolve_vault
        ow.ObsidianWriter = _FakeW
        ow.resolve_vault = lambda cli=None, **k: str(d / "vault")
        try:
            r = main.rebuild_note_for(sess)
            # ⚠️ 变异验证：把 `errors="replace"` 去掉 -> 上面那段截断字节会让这条红。
            assert r["ok"] and r["note"] == str(note), r
            assert got["kw"]["mode"] == "no", got["kw"].get("mode")
            # ⚠️ 变异验证：把 `keypoints_fn=_kp.pick` 删掉 -> 这条红
            #    （补出来的笔记少一整节「最值得记的几句」，而且不报错 —— 2026-10-01 实测）。
            assert got["kw"].get("keypoints_fn") is not None, "没接 keypoints_fn"
            assert got["kw"].get("polish") is False, "补笔记不该偷偷跑精修（默认 off）"
            w = _FakeW.inst
            assert w.enabled is True and w.mode == "yes" and w.session_path == sess, (
                w.enabled, w.mode, w.session_path)
            assert w._n == 1 and w._course == "ECON10790" and w._date == "2026-10-14", (
                w._n, w._course, w._date)
            # 没有可读句段 -> 拒绝生成空笔记（**不许**白跑一遍 close）
            bare = d / "2026-10-14_161000_ECON10790.md"
            bare.write_text("# ECON10790 · 2026-10-14 · 实时会话日志\n\n（空）\n",
                            encoding="utf-8")
            _FakeW.inst = None
            r2 = main.rebuild_note_for(bare)
            # ⚠️ 变异验证：把 `if n == 0:` 那段删掉 -> 这条红（会建 writer 并 close）。
            assert (not r2["ok"]) and "空笔记" in r2["error"] and _FakeW.inst is None, r2
        finally:
            ow.ObsidianWriter, ow.resolve_vault = saved_w, saved_v


@case("⭐ `rebuild_note_for(glossary_path=…)`：不给 = 仓库根 glossary.txt；给了就透传（2026-12-08）")
def t_rebuild_note_for_glossary_path():
    """runner 每任务把术语表指到工作目录 —— 这里钉住两件事：默认值不变、
    给了就一学子透传给 `ObsidianWriter(glossary_path=…)`（不拼不改，路径语义归
    `translator.course_terms_path` 那一套）。"""
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        sess = d / "2026-12-08_160000_ECON10770.md"
        sess.write_text("# ECON10770 · 2026-12-08 · 实时会话日志\n\n"
                        "> [!abstract] 10:00:00\n> hello\n\n", encoding="utf-8")
        note = d / "vault" / "Lectures" / "2026-12-08_ECON10770.md"
        note.parent.mkdir(parents=True)
        got: dict = {}

        class _FakeW:
            def __init__(self, **kw):
                got["kw"] = kw
                self.vault_path = None

            def close(self):
                note.write_text("note", encoding="utf-8")
                self.vault_path = note
                return "ok"

            @staticmethod
            def _parse(text):
                return [ln for ln in text.splitlines() if ln.startswith("> [!abstract]")]

        saved_w, saved_v = ow.ObsidianWriter, ow.resolve_vault
        ow.ObsidianWriter = _FakeW
        ow.resolve_vault = lambda cli=None, **k: str(d / "vault")
        try:
            r = main.rebuild_note_for(sess)
            assert r["ok"], r
            # ⚠️ 默认值不变：桌面调用点不改，仍是仓库根 glossary.txt
            assert got["kw"]["glossary_path"] == str(
                pathlib.Path(main.__file__).with_name("glossary.txt")), got["kw"]
            r2 = main.rebuild_note_for(sess, glossary_path=str(d / "g" / "glossary.txt"))
            assert r2["ok"], r2
            # ⚠️ 给了就透传：路径不拼不改（runner 自己保证那份文件存在）
            assert got["kw"]["glossary_path"] == str(d / "g" / "glossary.txt"), got["kw"]
        finally:
            ow.ObsidianWriter, ow.resolve_vault = saved_w, saved_v


@case("⭐ `rebuild_note_for(recap_fn=…)`：不给 = None（今天的行为）；给了就一学子透传（2026-12-08）")
def t_rebuild_note_for_recap_fn():
    """网页 runner 把课前回顾的出口接回自己手里 —— 钉住：默认值不变（桌面一个字不变）、
    给了就透传给 `ObsidianWriter(recap_fn=…)`，不包不拆。"""
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        sess = d / "2026-12-08_160000_ECON10770.md"
        sess.write_text("# ECON10770 · 2026-12-08 · 实时会话日志\n\n"
                        "> [!abstract] 10:00:00\n> hello\n\n", encoding="utf-8")
        note = d / "vault" / "Lectures" / "2026-12-08_ECON10770.md"
        note.parent.mkdir(parents=True)
        got: dict = {}

        class _FakeW:
            def __init__(self, **kw):
                got["kw"] = kw
                self.vault_path = None

            def close(self):
                note.write_text("note", encoding="utf-8")
                self.vault_path = note
                return "ok"

            @staticmethod
            def _parse(text):
                return [ln for ln in text.splitlines() if ln.startswith("> [!abstract]")]

        def _fake_recap(payload):
            return {"course": "ECON10770", "points": []}

        saved_w, saved_v = ow.ObsidianWriter, ow.resolve_vault
        ow.ObsidianWriter = _FakeW
        ow.resolve_vault = lambda cli=None, **k: str(d / "vault")
        try:
            r = main.rebuild_note_for(sess)
            assert r["ok"], r
            # ⚠️ 默认值不变：不传 = None（今天的行为，一个回顾都不生成）
            assert got["kw"]["recap_fn"] is None, got["kw"]
            r2 = main.rebuild_note_for(sess, recap_fn=_fake_recap)
            assert r2["ok"], r2
            # ⚠️ 给了就透传：函数原样进 writer（不包不拆）
            assert got["kw"]["recap_fn"] is _fake_recap, got["kw"]
        finally:
            ow.ObsidianWriter, ow.resolve_vault = saved_w, saved_v


@case("⭐ 没设库 -> 照样补，落桌面「烤菠萝的笔记库/<课号>/」（3.10）")
def t_rebuild_note_for_no_vault():
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        sess = d / "2026-10-14_160000_ECON10790.md"
        sess.write_text("# ECON10790 · 2026-10-14 · 实时会话日志\n\n"
                        "> [!abstract] 10:00:00\n> hello\n\n", encoding="utf-8")
        saved_v = ow.resolve_vault
        ow.resolve_vault = lambda cli=None, **k: None
        try:
            r = main.rebuild_note_for(sess, desk_home=d)
        finally:
            ow.resolve_vault = saved_v
        lib = d / "Desktop" / "烤菠萝的笔记库" / "ECON10790"
        assert r["ok"] and (lib / "2026-10-14_ECON10790.html").exists(), r
        assert pathlib.Path(r["note"]).parent == lib, r


CASES_FAIL: list[str] = []

if __name__ == "__main__":
    sys.exit(main_())
