#!/usr/bin/env python3
"""合盖策略的判据：`lid_policy`（纯逻辑）+ `main._lid_tick`（主循环那一步）+ `Overlay.wake_ask`（真卡）。

    ClassLive.app/Contents/MacOS/python tests/test_lid_policy.py
"""
from __future__ import annotations

import pathlib
import sys
import threading
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import _rootstate  # noqa: E402,F401  仓库根个人状态文件改落临时目录（必须在项目模块之前）
import lid_policy as L  # noqa: E402

RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print(("✅ " if ok else "❌ ") + name + (f"  {info}" if info and not ok else ""))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def main() -> int:
    # ── 纯逻辑 ─────────────────────────────────────────────
    c = Clock()
    w = L.LidWatch(clock=c)
    w.note("system_sleep"); c.t += 60; w.note("system_wake")
    check("睡 60 s → 不问", w.take() is None)
    w.note("system_sleep"); c.t += 90; w.note("system_wake")
    check("pending() 只看不取（main 靠它决定醒来是否立刻恢复 Soniox）", w.pending() and w.pending())
    check("睡 90 s → 问，而且给出这一觉秒数", w.take() == 90)
    check("取走后 pending() 为假", not w.pending())
    check("取一次就清掉", w.take() is None)
    w.note("system_sleep"); c.t += 50; w.note("system_sleep"); c.t += 50; w.note("system_wake")
    check("连着两次 sleep 没有 wake → 从第一次算（100 s 要问）", w.take() == 100)
    w.note("system_wake")
    check("没睡就 wake（启动时的残余通知）→ 不问", w.take() is None)
    w.note("screen_sleep"); c.t += 3600; w.note("screen_wake")
    check("只是屏幕黑了（没睡）→ 不问", w.take() is None)
    check("人话：45 秒 / 3 分钟 / 4 小时 19 分钟 / 2 小时",
          [L.away_text(x) for x in (45, 170, 15533, 7200)] == ["45 秒", "3 分钟", "4 小时 19 分钟", "2 小时"],
          str([L.away_text(x) for x in (45, 170, 15533, 7200)]))
    check("和网页版同一套数（90 s 问、60 s 自动下课）", (L.ASK_AFTER_S, L.ANSWER_S) == (90.0, 60.0))

    # ── 主循环那一步（假 UI，不起窗口）──────────────────────
    import main as M
    notes: list = []
    ev: list = []
    tester = types.SimpleNamespace(note_event=lambda k, d="", data=None: ev.append((k, d, data)))

    resumed: list = []

    def run(answers, appkit=True, has_ask=True):
        stop = threading.Event()
        c2 = Clock()
        lw = L.LidWatch(clock=c2)
        it = iter(answers)
        ui = types.SimpleNamespace(drives_appkit=appkit)
        asked: list = []
        if has_ask:
            ui.wake_ask = lambda away: (asked.append(away), {"tick": lambda: next(it), "close": lambda: None})[1]
        slot = {"h": None}
        lw.note("system_sleep"); c2.t += 600; lw.note("system_wake")
        for _ in range(6):
            M._lid_tick(lw, slot, ui, stop, tester, lambda m, warn=False: notes.append(m),
                        on_continue=lambda: resumed.append(1))
        return stop, asked

    stop, asked = run([None, None, "continue", None, None, None])
    check("醒来睡了 10 分钟 → 弹卡一次；点「继续上课」→ 不下课", asked == [600] and not stop.is_set(),
          f"{asked} {stop.is_set()}")
    check("点「继续上课」→ Soniox 恢复（on_continue 调一次）", resumed == [1], str(resumed))
    check("「继续」记进报告事件", ev and ev[-1][0] == "lid_ask" and ev[-1][1] == "continue", str(ev[-1:]))
    stop, _ = run([None, "end", None, None, None, None])
    check("点「下课」（或超时，tick 回 end）→ stopping 置位、不恢复 Soniox", stop.is_set() and resumed == [1])
    stop, asked = run([], appkit=False)
    check("终端 UI 问不了人 → 直接按下课走，不弹卡", stop.is_set() and asked == [], f"{asked}")
    check("没问就下课也记一笔 asked=False", ev[-1][2] == {"away_s": 600.0, "asked": False}, str(ev[-1]))

    # ── 真卡（AppKit，不进事件循环）────────────────────────
    from AppKit import NSApplication, NSButton
    NSApplication.sharedApplication()
    import overlay as O
    fake = types.SimpleNamespace(_closed=False, _panel=None)
    h = O.Overlay.wake_ask(fake, 600, timeout=60)
    check("（前置）卡建起来了", h is not None)
    if h is not None:
        card = h["_card"]
        txt = str(card["_status_lbl"].stringValue())
        check("卡上写「刚才合盖了 10 分钟。」（标题是「还在上课吗？」，不重复）", txt == "刚才合盖了 10 分钟。", txt)
        check("还在等 → tick 回 None、提示写倒计时", h["tick"]() is None
              and "秒后自动下课" in str(card["_hint_lbl"].stringValue()))
        btns = [b for b in card["_live"] if isinstance(b, NSButton)]
        btns[0].performClick_(None)
        check("点第一颗（继续上课）→ tick 回 continue、卡关掉", h["tick"]() == "continue"
              and not card["panel"].isVisible())
    h2 = O.Overlay.wake_ask(fake, 120, timeout=0)
    check("超时（0 s）→ tick 回 end", h2 is not None and h2["tick"]() == "end")

    bad = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} 通过")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
