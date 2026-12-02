#!/usr/bin/env python3
"""**设置**窗口：全局开关和配置集中在这一处，开课面板只留课程和「开始上课」。

⭐ Owen 2026-11-29 定：「乱七八糟的功能不要全堆在主页面，放到设置页面」。第一批搬进来的五项：
   笔记库 · 翻译引擎（通行码 / key）· 语音模型 · 云端转写 · 测试模式（+ 功能介绍）。
   盘点见 `docs/reference/AUDIT-settings-inventory-20261129.md`。
⭐ 11-30 第二批：本地草稿识别（原来只能手写 `.draft-engine`）+「字幕窗」组（保持在最前 / 显示中文翻译 ——
   都是**开课时的默认值**，课上切的只管那一节，见 `ui_prefs` 文件头）。鼠标穿透刻意不放（开课就点不动）。

结构（同 `whatsnew`：画法和逻辑分开，判据盖纯函数那半）：
  · `rows(...)`  —— **纯函数**：现在该显示哪几行、每行的标题 / 说明 / 控件 / 状态
  · `build(...)` —— 画窗口；点了什么只调调用方给的回调（**本模块不写盘**，同 `entry_panel` 的约定）

行为：
  · 开关（云端转写 / 测试模式）当场生效、窗口不关；回调返回 False = 没存下来 → 开关弹回原状（界面不许撒谎）
  · 按钮（更改笔记库 / 填 key / 下载模型 / 功能介绍）会开别的窗口 → 先关设置再做
  · 构造失败返回 None（只是设置窗，不能因为它让面板起不来）；撞 ObjC 类名照抛（同 whatsnew）
"""
from __future__ import annotations

import os

import objc_own
import panel

WIDTH = 500.0
PAD = 20.0
ROW_H = 54.0
SECTION_GAP = 14.0
HEAD_H = 18.0
WELL_RADIUS = 10.0

TEST_MODE_NOTE = "开着时会录下这节课的音频，下课后上传给作者排查问题"
DRAFT_NOTE = "实时识别断线时由这台 Mac 接上字幕；关掉更省电"
ON_TOP_NOTE = "开课时浮在所有窗口上面；课上可从菜单栏临时关"
SHOW_ZH_NOTE = "关掉后开课只显示英文（已校对）；课上点顶栏胶囊可临时切"
#: ⭐ 2026-12-02 说话人分离（默认关）：开着在嘈杂教室会冒出老师没说的附和词（重放实测 50 句 vs 1 句）
DIARIZE_NOTE = "标出谁在说话；教室吵时会多出老师没说的「Okay」"
DIARIZE_TIP = ("开：换人说话时字幕标出 A / B。\n"
               "教室吵的时候，开着会冒出老师没说的「Okay」「Yeah」，平时建议关着。\n"
               "这里是开课时的默认；课上可从菜单栏「区分说话人」临时切（识别重连约 1 秒）。")


def _short_path(p: str | None) -> str:
    if not p:
        return "还没设 —— 笔记会写进 ~/.classlive/vault"
    home = os.path.expanduser("~")
    return "~" + p[len(home):] if p.startswith(home) else p


def rows(*, vault: str | None, engine_text: str, engine_ok: bool, models_text: str,
         models_action: str, cloud_on: bool, cloud_locked: bool, cloud_tip: str,
         test_on: bool | None, has_tour: bool, draft_on: bool | None = None,
         draft_ready: bool = True, on_top: bool | None = None,
         show_zh: bool | None = None, diarize: bool | None = None) -> list[dict]:
    """设置窗的内容。**纯函数**。

    返回分组列表：`[{"title": 组名, "rows": [行, …]}, …]`；每行
    `{key, title, note, control: "button"|"switch", label?(按钮字), on?(开关), enabled}`。
    `models_action`：`""` = 模型齐了（这一行只有说明、没有按钮）；否则是按钮上的字。
    `test_on=None` = 不出测试模式那一行（上课中从菜单栏开的面板：这节课早在录了，开关没意义）。
    `draft_on` / `on_top` / `show_zh` / `diarize` 为 `None` = 不出那一行（调用方不支持时）。
    行可带 `tip`：鼠标停在这一行上时的完整说明（`note` 一行放不下的）。
    `draft_ready=False` = 本地识别模型还没装：开关照样能拨（记住偏好），说明写清现在不起作用。
    """
    general = [{"key": "vault", "title": "笔记库", "note": _short_path(vault),
                "control": "button", "label": "更改…", "enabled": True}]
    asr = [
        {"key": "engine", "title": "翻译引擎", "note": engine_text,
         "control": "button", "label": "更改…" if engine_ok else "填写…", "enabled": True},
        {"key": "cloud", "title": "云端转写",
         "note": ("已被环境变量 CLASSLIVE_CLOUD_ASR=0 关闭" if cloud_locked else cloud_tip),
         "control": "switch", "on": cloud_on and not cloud_locked, "enabled": not cloud_locked},
        {"key": "models", "title": "语音模型", "note": models_text,
         "control": "button" if models_action else "none", "label": models_action,
         "enabled": bool(models_action)},
    ]
    if draft_on is not None:
        asr.append({"key": "draft", "title": "本地草稿识别",
                    "note": (DRAFT_NOTE if draft_ready else "识别模型还没装 —— 装好后才起作用"),
                    "control": "switch", "on": bool(draft_on), "enabled": True})
    if diarize is not None:
        asr.append({"key": "diarize", "title": "区分说话人", "note": DIARIZE_NOTE, "tip": DIARIZE_TIP,
                    "control": "switch", "on": bool(diarize), "enabled": True})
    cap = []
    if on_top is not None:
        cap.append({"key": "on_top", "title": "保持在最前", "note": ON_TOP_NOTE,
                    "control": "switch", "on": bool(on_top), "enabled": True})
    if show_zh is not None:
        cap.append({"key": "show_zh", "title": "显示中文翻译", "note": SHOW_ZH_NOTE,
                    "control": "switch", "on": bool(show_zh), "enabled": True})
    adv = [] if test_on is None else [
        {"key": "test", "title": "测试模式", "note": TEST_MODE_NOTE,
         "control": "switch", "on": test_on, "enabled": True}]
    if has_tour:
        adv.append({"key": "tour", "title": "功能介绍", "note": "再看一遍各个功能怎么用",
                    "control": "button", "label": "打开", "enabled": True})
    groups = [{"title": "通用", "rows": general},
              {"title": "翻译与识别", "rows": asr},
              {"title": "字幕窗", "rows": cap},
              {"title": "高级", "rows": adv}]
    return [g for g in groups if g["rows"]]


def height(groups: list[dict]) -> float:
    """窗口高度（与 `build` 里摆放同源 —— 改一处两处跟着动）。"""
    h = PAD + 26.0 + 12.0
    for i, g in enumerate(groups):
        h += (SECTION_GAP if i else 0.0) + HEAD_H + 6.0 + ROW_H * len(g["rows"])
    return h + 16.0 + 28.0 + PAD


def build(groups: list[dict], actions: dict, *, over=None):
    """画设置窗。`actions[key]`：按钮 → `fn()`；开关 → `fn(on) -> bool`（False = 没存下来）。

    返回 `{"panel", "close", "_targets"}`；失败返回 None。
    """
    try:
        from AppKit import (NSColor, NSMakeRect, NSSwitch, NSView,
                            NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel)
        h = height(groups)
        fp = panel.build(NSMakeRect(0, 0, WIDTH, h),
                         NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel)
        p, ve = fp.window, fp.glass
        p.setHasShadow_(True)
        targets: list = []
        inner = WIDTH - 2 * PAD

        def close() -> None:
            try:
                p.orderOut_(None)
            except Exception:                              # noqa: BLE001
                pass

        y = h - PAD - 26.0
        ve.addSubview_(panel.make_label("设置", NSMakeRect(PAD, y, inner, 24.0), 15.0, bold=True))
        y -= 12.0
        for gi, g in enumerate(groups):
            if gi:
                y -= SECTION_GAP
            y -= HEAD_H
            ve.addSubview_(panel.make_label(g["title"], NSMakeRect(PAD + 4.0, y, inner, 16.0),
                                            11.0, alpha=0.55))
            y -= 6.0
            n = len(g["rows"])
            well = NSView.alloc().initWithFrame_(NSMakeRect(PAD, y - ROW_H * n, inner, ROW_H * n))
            well.setWantsLayer_(True)
            well.layer().setCornerRadius_(WELL_RADIUS)
            well.layer().setBackgroundColor_(NSColor.colorWithWhite_alpha_(1.0, 0.06).CGColor())
            ve.addSubview_(well)
            for ri, r in enumerate(g["rows"]):
                ry = ROW_H * (n - 1 - ri)                  # well 内坐标（不翻转，从底往上）
                if ri:
                    line = NSView.alloc().initWithFrame_(
                        NSMakeRect(14.0, ry + ROW_H - panel.hairline(), inner - 28.0, panel.hairline()))
                    line.setWantsLayer_(True)
                    line.layer().setBackgroundColor_(NSColor.colorWithWhite_alpha_(1.0, 0.08).CGColor())
                    well.addSubview_(line)
                ctl_w = 0.0
                fn = actions.get(r["key"])
                if r["control"] == "switch":
                    sw = NSSwitch.alloc().initWithFrame_(NSMakeRect(inner - 14.0 - 40.0, ry + 15.0, 40.0, 24.0))
                    sw.setState_(1 if r.get("on") else 0)
                    sw.setEnabled_(bool(r.get("enabled")) and fn is not None)

                    def flip(sender=sw, fn=fn):            # target 回调不带 sender → 闭包持住开关本身
                        want = bool(sender.state())
                        ok = False
                        try:
                            ok = fn(want) is not False
                        except Exception:                  # noqa: BLE001
                            ok = False
                        if not ok:                         # 没存下来 / 被拦下 → 弹回去
                            sender.setState_(0 if want else 1)
                    tg = panel.make_button_target(flip)
                    sw.setTarget_(tg)
                    sw.setAction_("clicked:")
                    targets.append(tg)
                    if r.get("tip"):
                        sw.setToolTip_(r["tip"])
                    well.addSubview_(sw)
                    ctl_w = 40.0
                elif r["control"] == "button" and r.get("label"):
                    bw = max(64.0, 24.0 + 13.0 * len(r["label"]))
                    b = panel.make_button(NSMakeRect(inner - 14.0 - bw, ry + 13.0, bw, 28.0))
                    panel.style_secondary(b, r["label"], size=12.5)
                    b.setEnabled_(bool(r.get("enabled")) and fn is not None)

                    def go(fn=fn):
                        close()                            # 它会开别的窗口（选文件夹 / 填 key）→ 先让开
                        if fn is not None:
                            try:
                                fn()
                            except Exception:              # noqa: BLE001
                                if os.environ.get("CLASSLIVE_DEBUG"):
                                    import traceback
                                    traceback.print_exc()
                    tg = panel.make_button_target(go)
                    b.setTarget_(tg)
                    b.setAction_("clicked:")
                    targets.append(tg)
                    well.addSubview_(b)
                    ctl_w = bw
                tw = inner - 28.0 - ctl_w - 12.0
                title = panel.make_label(r["title"], NSMakeRect(14.0, ry + 27.0, tw, 18.0), 13.0)
                if r.get("tip"):
                    title.setToolTip_(r["tip"])
                well.addSubview_(title)
                note = panel.make_label(r.get("note") or "", NSMakeRect(14.0, ry + 9.0, tw, 16.0),
                                        11.0, alpha=0.6)
                note.setToolTip_(r.get("tip") or r.get("note") or "")
                well.addSubview_(note)
            y -= ROW_H * n

        done = panel.make_button(NSMakeRect(WIDTH - PAD - 80.0, PAD, 80.0, 28.0))
        panel.style_primary(done, "完成")
        tg = panel.make_button_target(close)
        done.setTarget_(tg)
        done.setAction_("clicked:")
        targets.append(tg)
        ve.addSubview_(done)

        if over is not None:
            try:
                f = over.frame()
                p.setFrameOrigin_((f.origin.x + (f.size.width - WIDTH) / 2.0,
                                   f.origin.y + f.size.height - h - min(80.0, max(16.0, (f.size.height - h) / 2.0))))
            except Exception:                              # noqa: BLE001
                pass
        p.orderFrontRegardless()                           # 不抢焦点（同 whatsnew）
        return {"panel": p, "close": close, "_targets": targets}
    except objc_own.ObjcNameCollision:
        raise
    except Exception:                                      # noqa: BLE001
        if os.environ.get("CLASSLIVE_DEBUG"):
            import traceback
            traceback.print_exc()
        return None
