"""课程卡片面板 —— 第二批的本体。

    双击 .app（或菜单栏 🎧）→ 这门课的卡片列表 → 点「开始上课」/ 往卡片上拖课件

## 它不做什么（这些是**刻意的**，不是没做完）

- **不碰 AppKit 之外的东西**：不读 `argv`、不读 `.course`、不碰音频。
  「开始上课」只调调用方给的 `on_start(course)` —— 谁去写 `.course`、谁去起录音，
  是调用方的事。这样面板**崩了也不会导致录不了课**（作者拍的第 1 条决定）。
- **不做常驻**：作者选了「菜单栏入口」，不做 watched folder。

## 每一步挂在哪条依据上

| 做法 | 依据 |
|---|---|
| **整张卡就是拖拽目标** | `docs/PLAN-entry-panel.md` §3.4。⭐ 有业界先例：NoteExpress 官方 wiki 逐字「直接将全文文件或者文件夹拖入目标文件夹」 |
| 悬停高亮**自己画**、**一次只高亮一张**、`draggingExited` 里撤掉 | HIG › Drag and drop 逐字三条（`RESEARCH-macos-aesthetic.md` §11） |
| 必须有一条**不用拖**的路（「选择文件…」） | HIG「Offer alternative ways to accomplish drag-and-drop actions」 |
| 长任务给进度、跑起来后可关窗 | HIG「keep them informed of its progress」+ Otter 的两段式 |
| 失败**逐文件**标、原因写在那一行 | Untitled UI / justfigma（§2.5 D） |
| 卡片内边距 **10pt** / 卡片间距 **10.5pt** / 行标签 **13pt** | System Settings 实测（2026-09-26），见 plan §2 补充 |
| ⚠️ 卡片靠**细描边**分界，不靠填充差 | 实测「填充差 ΔL = 0.012，界全靠那根 0.5 pt 描边」。⚠️ 这条**推翻了**我原来「把卡片做亮」的想法 |
| ⚠️ **没有进度条／没有 `8/10`** | §0.5.2 的草图里那个 `8/10` 隐含一个「准备度分母」，而**分母并不存在**。→ 只报真实事实，不编比率 |

## ⚠️ 卡片尺寸为什么是「算出来」而不是抄来的

系统卡片的「行高 42.5、卡高 = 行数 × 42.5」是**设置页那种一行一控件**的形状。
我们的卡是三行不同角色的内容（课号+课名 / 准备度 / 两个按钮），形状不同，
所以照抄那个公式会得到一个不成立的数。**抄的是内边距与行标签字号**（那两条与形状无关），
高度按内容累加。
"""
from __future__ import annotations

import datetime
import os
import pathlib
import re
import threading
import time
import typing

import courses
import motion
import objc_own
import panel
import paths
import ready
import timetable as T
import uitokens

#: 本地草稿识别开关文件（`cl` 读它；与 `entry_launch.DRAFT_CFG` 同一个）。模块级 = 测试能换成临时路径。
DRAFT_CFG = paths.install_state(".draft-engine", pathlib.Path(__file__).resolve().parent)


def _draft_read() -> bool:
    try:
        return DRAFT_CFG.read_text(encoding="utf-8").strip() != "off"
    except OSError:
        return True


def _draft_write(on: bool) -> bool:
    try:
        DRAFT_CFG.write_text("auto" if on else "off", encoding="utf-8")
        return True
    except OSError:
        return False


def _draft_model_ready() -> bool:
    try:
        import doctor
        import models
        d = models.path_of("nemotron")
        return bool(d) and doctor.model_present(d)
    except Exception:                                      # noqa: BLE001
        return False

# ── 尺寸（每条都有出处，见模块头）────────────────────────────────────
PAD = 20.0             # 面板内边距（实测：System Settings 20pt）
CARD_PAD = 10.0        # 卡片内边距（实测 10pt）
#: 右侧给细滚动条留的净空（= `panel.THIN_STRIP` 的命中带宽度）。
#: ⚠️ 卡片是满宽铺在滚动视图里的；按钮若贴到 `CARD_PAD`，最右 6pt 会压在
#:    滚动条的 16pt 命中带上（2026-10-21 实测：点「开始上课」被滚动条吃掉）。
SCROLLER_GUTTER = panel.THIN_STRIP
NUM_W = 15.0           # 卡号提示的宽度（`1`–`5`，小号低对比）
DIGIT_SLOTS = 5        # 数字键只到 5（路线图原话 `1`–`5`）
CARD_GAP = 10.5        # 卡片间距（实测 10.5pt）
CARD_H = 56.0          # 按内容累加，非抄来的（2026-10-12 按钮并进标题行：88 → 56）
CARD_RADIUS = 5.0      # 卡片圆角（实测 5pt）
# ── 课卡列表的一次性入场（A6）────────────────────────────────────────
# ⭐ 来源: 字体/动效报告 §5 方案 A6 / §4 第 9 行 —— 开课面板原先是**全 app 动效真空
#    最大的一块**（`NSAnimationContext` / `animator()` / `setDuration_` 命中 0）。
#    入场: 每张卡从**下方 6px** 升到位、α0→1, 时长 `motion.STATE_S`, 相邻卡错位
#    `motion.ENTER_STAGGER_S`(35ms)。**一次性、不循环**; `motion.reduce_motion()`
#    为真时整条跳过、直接落位（HIG「Make motion optional」）。
CARD_ENTER_DY = 6.0
HAIRLINE = 0.5         # 描边（实测 0.5pt；scale 2 上正好 1 设备像素）
TITLE_H = 34.0
PANEL_TITLE = "Pineapple"  # 面板标题（2026-11-18 对外名 Pineapple + 菠萝图标；内部仍叫 ClassLive。原「烤菠萝」2026-10-14）
BRAND_ICON = 18.0     # 标题前菠萝图标的边长
#: 菠萝图标框的左边 / 竖直微调（量墨迹定的，见 `_brand_icon` 调用处）：图标框自带 ~4.5pt 留白。
BRAND_X = PAD - 4.5
BRAND_DY = 6.5
#: 标题行最右三颗图标按钮（设置 / 导入课件 / 关闭）：各 `HEAD_BTN` 见方、间隔 4，离搜索框 8。
#: （圣诞季再多一颗 🎄，在设置左边，见 `_build` 里局部的 `HEAD_TOOLS_W`。）
HEAD_BTN = 24.0
HEAD_TOOLS_W = 3 * HEAD_BTN + 2 * 4.0 + 8.0
SETTINGS_TITLE = "设置"      # 齿轮按钮的标题 = 无障碍名（判据按它找）


XMAS_TITLE = "再看一遍圣诞动画"


def _xmas_tree_image(size: float = 17.0):
    """标题行那颗圣诞树：三层锯齿轮廓 + 树干，画成 template 图（跟着按钮 tint 变白）。

    ⚠️ SF Symbols 没有圣诞树（`tree` 是落叶树，Owen 11-30：「看起来很诡异」）→ 自己画。
       线宽 1.3 / 圆角拐点，跟 `doc.badge.plus`、`xmark` 那两颗的笔画粗细对齐。
    """
    from AppKit import NSBezierPath, NSColor, NSImage
    from Foundation import NSMakeRect, NSMakeSize

    def draw(_rect):
        k = size / 16.0
        pts = [(8, 15.2), (4.6, 11), (6.2, 11), (3.2, 7), (5, 7), (1.8, 3.2),
               (14.2, 3.2), (11, 7), (12.8, 7), (9.8, 11), (11.4, 11)]
        p = NSBezierPath.bezierPath()
        p.moveToPoint_((pts[0][0] * k, pts[0][1] * k))
        for x, y in pts[1:]:
            p.lineToPoint_((x * k, y * k))
        p.closePath()
        p.setLineWidth_(1.3)
        p.setLineJoinStyle_(1)                             # NSLineJoinStyleRound
        NSColor.blackColor().set()
        p.stroke()
        NSBezierPath.fillRect_(NSMakeRect(7.1 * k, 0.6 * k, 1.8 * k, 2.4 * k))   # 树干
        return True
    img = NSImage.imageWithSize_flipped_drawingHandler_(NSMakeSize(size, size), False, draw)
    img.setTemplate_(True)
    return img


def _xmas_on() -> bool:
    """标题行出不出那颗 🎄（重播圣诞动画）。季节外 / 模块坏了 = 不出，标题行和改前一模一样。"""
    try:
        import xmas
        return xmas.replay_ok()
    except Exception:                                      # noqa: BLE001
        return False
HEAD_TOOL_A = 0.5     # 图标按钮的白（不抢课号；悬停不另做 —— 系统按下态够用）
#: 后台任务行（3.11 F）：有后台笔记在生成时，落点条上方多这一行。
#: ⚠️ 高度是**预留的**（没有任务时整行隐藏、但空间还在）—— 面板高度在 build 时
#:    就定死了，运行中长高/缩高要重排整棵树（`refresh()` 只重画卡片，不动窗口）。
#:    宁可常驻 22pt 空白，也不要一个会在用户眼下跳动的窗口。
BG_H = 22.0
BG_LINE_W = 300.0     # 状态行右半：后台任务那句（左半是状态字，2026-11-18 页脚并进来）
WIDTH = 680.0
# 卡片区高度：**长到装下为止，但最多占屏幕 60%**。
# ⚠️ 原来写死 420（= 4.3 张卡），于是「5 门课」就必有半张卡被切在边上 ——
#    看上去像坏了。规则改成「先按内容长，超了就滚」，一个公式管两种情形，
#    不用做「≤N 静态 / >N 才滚」两套路径。
BODY_SCREEN_FRACTION = 0.60
# 整个面板最多占**可视区**（去掉菜单栏 / Dock）的这么多 —— 卡片区之外还有约 230pt 固定开销，
# 只限卡片区的话小屏上整块面板会顶出屏幕（`docs/PLAN-panel-slim-update.md` P1-c）。
PANEL_SCREEN_FRACTION = 0.92
PANEL_TOP_GAP = 116.0  # 面板顶边离可视区顶边（原来按整屏量 140 = 菜单栏 24 + 116）

# 卡片里的三个高度
L1_H, L2_H, BTN_H = 18.0, 16.0, 24.0
CARD_GAP_V = 8.0       # 卡片内：文字块 ↔ 结果列表 / 导入卡的按钮行
# 结果列表（plan §3.6）：跑完在**卡片里**展开，不是一个弹窗
RESULT_LEAD = 26.0     # 「本次加了 N 个」那一行
RESULT_ROW = 22.0      # 一个词一行

# ── 批量归档（plan §7.12）────────────────────────────────────────────
# 面板底部那条**常驻**落点条。⚠️ 常驻是刻意的：HIG › Drag and drop 逐字
# 「As much as possible, support drag and drop throughout your app」，而且
# 面板高度是按卡片数长出来的 —— **没有"空白处"可以拖**（§7.12 开头那条）。
DROP_H = 56.0          # ⚠️ 2026-09-28 从 44 抬到 96（作者：「那个统一的入口我感觉太小了」
                       #    —— 44pt 的页脚条读起来像说明文字，不像可操作的东西）；
                       #    2026-10-12 面板瘦身压回 56（= 一张卡那么高，提示 3 行并成 2 行）。
DROP_GAP = 8.0
#: 状态行露出来时窗口从底边多长的那一截（= 有状态行时卡片区的底 `bg_y + BG_H + DROP_GAP` − `PAD`，
#: `bg_y` = 10）。2026-11-18：状态行不常驻，没字时卡片区底边距与左右同为 `PAD`。
FOOT_EXTRA = 10.0 + BG_H + DROP_GAP - PAD
#: 开课面板比通用磨砂多压的那层黑、外沿描边的白（`_frame_polish`）。
FRAME_EXTRA_SCRIM = 0.22
FRAME_EDGE_A = 0.12
BATCH_ROW = 24.0       # 映射表一行
BATCH_HEAD = 18.0      # 组标题（「已认出归属」/「认不出来的」）
BATCH_SEP = 15.0       # 两组之间的分隔
BATCH_CHIP_W = 138.0   # 右侧课号选择器
BATCH_UNDECIDED = "未分类"
SEARCH_W = 220.0       # 标题行右侧搜索框的宽
#: 搜索框那圈**替代聚焦指示**的圆角（作者 2026-10-17：白色细框，圆角与控件一致）。
#: 2 倍屏上量着改的：`NSSearchField` 的 bezel 圆角 ≈ 6pt（框高 `TITLE_H-10` = 24）。
SEARCH_FOCUS_RADIUS = 6.0
SEARCH_ROW = 22.0      # 一条搜索结果一行
SEARCH_LIMIT = 80      # 一次最多显示多少条（`find` 会报 `truncated`）
READ_BEFORE = 2        # 点开一条命中时，往前给几句
READ_AFTER = 6         # 往后给几句 —— 一屏读得下，且够看出上下文
READ_LINE_H = 15.0     # 展开块每行的高度（与 `search_card_height` 成对）
IMPORT_ROW = 22.0      # 导入确认卡一行一门课
IMPORT_HEAD = 20.0     # 导入确认卡的标题行

# ── 新增课程（2026-09-28）────────────────────────────────────────────
# ⭐ 形状是 **inline row**：点「＋」让**底部那条自己**换成输入行，不是弹 sheet、
#    也不是在搜索框旁边再加一个常驻文本框。
#    ⚠️ 面板里原来那句「点右上角的「＋ 新增课程」」是**假的**（按钮不存在）——
#       本轮把按钮做出来，**同时**把那句话改成它真实的位置。两处共用下面这个常数，
#       所以改标题不会再把文案甩下（`tests/test_entry_panel.py` 钉住这条）。
ADD_TITLE = "＋ 新增课程"
ADD_PLACEHOLDER = "课号，如 ECON10740"
ADD_HINT = "回车建课 · Esc 取消"
# ── 测试模式开关（2026-09-30，`docs/PLAN-test-mode.md` §13.3）──────────
# ⭐ 2026-10-12 Owen：挪到就绪条上、紧跟「笔记库」（它也是一项全局设置，落点条只管「拖课件」这一件事）。
#    就绪条没建出来（`ready.items` 抛了）时才退回落点条右侧的老位置 —— 开关不许因此消失。
# ⚠️ 它**无边框**（`setBordered_(False)`），和右边那两颗**长得不一样是故意的**：
#    面板里表达「持久状态」的控件一律无边框（顶栏 🌐/❓/字幕、就绪条、卡片上可点的），
#    有边框的那几颗留给**动作**（「选择文件…」「＋ 新增课程」「新建/取消」）。
#    作者 2026-09-30 在「按钮 vs 勾选框」那轮拍的也是这条（§3.2）。
TEST_W = 104.0         # 开关宽（**实测文字 71.7pt** @12pt，两态同宽，余量足够点）
# ⚠️ 这几个 y 由 `DROP_H` 推出（顶部留 5 / 输入行 24 / 行距 3 / 反馈行 17 / 底部 7），
#    和 `card_height` 那条纪律一样：改 `DROP_H` 就要一起改这里，别各写一遍。
ADD_ROW_Y = DROP_H - 5.0 - 24.0          # 输入框 + 「新建/取消」那一行（= 27）
ADD_REPLY_Y = ADD_ROW_Y - 3.0 - 17.0     # 反馈那一行（`plan_add` 的 `text` 画在这儿，= 7）
#: 「＋新建课程」那个输入框的聚焦指示圆角（同 `SEARCH_FOCUS_RADIUS` 的理由，
#: 框高 `BTN_H`；`NSTextField` 的 bezel 圆角同为 ≈ 6pt）。
ADD_FOCUS_RADIUS = 6.0
# ── 就绪胶囊（2026-10-16，`docs/PLAN-396.md` §1）──────────────────
# ⭐ 原来**单占一行**的那条就绪条（`READY_H` = 40pt）并进标题行 —— 面板直接矮一行。
#    标题 2026-10-14 改名「烤菠萝」之后那行左轻右重（43pt vs 搜索框 218pt），
#    这颗胶囊正好补上搜索框左边的空当。
CHIP_H = 22.0          # 胶囊高（与搜索框同一行）
CHIP_PAD = 10.0        # 胶囊内左右留白
CHIP_GAP = 10.0        # 标题 ↔ 胶囊
CHIP_MIN_W = 56.0      # 再怎么裁也不许比它窄（再窄就只剩「… ▾」了）
#: 「点开有菜单」的尾巴。⚠️ 它是**形状**不是 emoji（同 `_MARK` 那条 HIG）。
CHIP_TAIL = "  ▾"


def chip_apply(btn, title: str, *, running: bool, max_w: float) -> None:
    """把已经裁好的 `title` 写上胶囊、并按文字宽摆好它的 frame。

    ⚠️⚠️ **先摆好 frame、再 `motion.render_status`**（2026-10-18 审查 D12）：
       `render_status` 里那三颗点按**当前** bounds 宽度居中定位（`motion._dots_at`
       用 `view.bounds().size.width`），而 CALayer 子层是**绝对坐标**、不会跟着 frame 挪 ——
       先渲染后改宽，点会按**旧宽度**定位（偏到文字中间或甩出右沿外），而且要一直留到
       下一次换字。所以顺序不能反。
    ⚠️ 宽度只用 `status_width`（文字 + 点占位）算，**不依赖旧 frame**，所以可以先算。
    """
    from AppKit import NSMakeRect
    f = btn.frame()
    w = min(motion.status_width(title, btn.font(), running=running) + 2 * CHIP_PAD,
            max_w)
    btn.setFrame_(NSMakeRect(f.origin.x, f.origin.y, max(w, CHIP_MIN_W), CHIP_H))
    motion.render_status(btn, title, running=running)


def no_captions(it: dict) -> bool:
    """「语音模型」那一格：云端转写关了、本机又没有识别模型 = **上课完全没有字幕**。**纯函数**。

    ⚠️ 2026-11-20（桌面 D1）删掉 Parakeet / Whisper 之后才有这一档：原来关云端 = 「全本地」，
       现在没装 Nemotron 时关云端就什么都没有 —— 必须画成警告，不许写「全本地」。
    """
    return (it.get("key") == "models" and it.get("state") == "ok"
            and bool(it.get("cloud_off")) and bool(it.get("no_local")))


def ready_item_bad(it: dict) -> bool:
    """这一项算不算「要处理」。**纯函数**。

    ⚠️ **不许只看 `state`**：`models` 齐了但缺识别模型（Nemotron，可选）时 `state` 是 `ok`，
       而那时点击**是有动作的**（再下 464 MB）—— 胶囊写「已就绪」就是撒谎。
    ⚠️ `unknown` 也算（麦克风查不到 / 笔记库未设 / 翻译引擎没配 key）：它们是**入口**，
       不进这一档用户就没地方点（`_CHIP_VERB` 那个动词说清了点它会干嘛）。
    """
    return it.get("state") != "ok" or bool(it.get("offer_draft")) or no_captions(it)


#: 只有一项不正常时，胶囊在它后面补的那个动词 = 点了会干嘛。
#: ⚠️ 没动词的（比如「更新」）就只写状态，别硬编一个动词出来。
_CHIP_VERB = {"mic": "去设置", "models": "下载", "engine": "填 key", "vault": "选文件夹"}


def ready_chip(items: list) -> tuple:
    """标题行那颗胶囊此刻写什么。**纯函数** → `(文字, 形态, 那一项的 key)`。

    形态三档（`PLAN-396` §1）：
      `ok`   全都正常 → 「✓  已就绪」（点开 = 菜单）
      `one`  **只有一项**要处理 → 直接写那一项 +「· 点了会干嘛」（点一下就修，**不开菜单**）
      `many` 两项及以上 → 「N 项要处理」（点开 = 菜单，菜单里逐项）
    ⚠️ **不用颜色表达状态** —— 三档全靠文字与 `CHIP_TAIL` 那个 ▾ 区分
       （同 `ready_item_text` 上方那条 HIG：形状 + 文字，不只靠颜色）。
    """
    bad = [it for it in items if ready_item_bad(it)]
    if not bad:
        return ("✓  已就绪", "ok", "")
    if len(bad) == 1:
        it = bad[0]
        text = ready_item_text(it)
        verb = _CHIP_VERB.get(it.get("key", ""), "")
        # ⚠️ 「下载中…」不许再挂一个「· 下载」—— 那是在教用户去点一个正在跑的东西。
        if verb and it.get("state") != "busy":
            text = f"{text}  ·  {verb}"
        return (text, "one", it.get("key", ""))
    return (f"{len(bad)} 项要处理", "many", "")


def chip_fit(text: str, tail: str, max_w: float, measure) -> str:
    """把胶囊文字裁进 `max_w`：超了就逐字去尾加「…」。**纯函数**。

    `measure(s) -> 宽度`（判据拿个假 measure 就能盖，不用起窗口）。
    ⚠️⚠️ `tail`（「  ▾」）**永远保留** —— 它是「点开有东西」的**唯一**提示，
       裁掉它就得到一个看着不能点的胶囊。这就是「窄面板下也放得下」的实现：
       挤的是文字，不是那颗 ▾，更**不是**旁边的搜索框。
    """
    if measure(text + tail) <= max_w:
        return text + tail
    head = text
    while head and measure(head + "…" + tail) > max_w:
        head = head[:-1]
    return head + "…" + tail


def text_width(s: str, font) -> float:
    """一段字在 `font` 下量出来多宽（胶囊排版用）。"""
    from AppKit import NSAttributedString, NSFontAttributeName
    return float(NSAttributedString.alloc().initWithString_attributes_(
        s, {NSFontAttributeName: font}).size().width)

# ⚠️⚠️ **状态一律「形状 + 文字」，不许只靠颜色** ——
#    `[一手]` HIG › Accessibility（2025-03-07）逐字：「**Offer visual indicators,
#    like distinct shapes or icons, in addition to color**」。
#    这也是为什么每一项都带一个词，而不是一个小圆点。
# ⚠️ 「未配」这类**可选未做**不许画成警告 —— HIG 没有这个概念，跨应用约定是
#    中性次要文字，「never red, never a warning triangle」。所以它用 `○` 不用 `⚠`。
_MARK = {"ok": "✓", "todo": "○", "warn": "⚠", "unknown": "—", "busy": "◌"}

# 每一项的短名字。⚠️ 长名字会把 680pt 的面板撑爆 —— 短名 + 状态词就够，
#    详情交给点击之后的动作。
_READY_NAME = {"mic": "麦克风", "models": "语音模型", "engine": "翻译引擎",
               "vault": "笔记库", "update": "更新"}


def ready_item_text(it: dict) -> str:
    """就绪条上**一项**的那句话。**纯函数**（判据盖这里，不用起窗口）。

    形状：`<形状标记> <名字>  <短状态>`
    ⚠️ 形状标记在前、文字在后 —— 标记是给"扫一眼"的，文字是给"看明白"的，
       两者都不能省（见上面 HIG 那条）。
    """
    mark = _MARK.get(it.get("state", "unknown"), "—")
    if no_captions(it):
        mark = _MARK["warn"]             # 状态是 ok（模型清单齐），但上课会没字幕 → 警告
    if it.get("key") == "update" and it.get("state") == "todo":
        mark = "↑"                       # 「有东西可以装」，不是「没做完的待办」
    name = _READY_NAME.get(it.get("key", ""), it.get("key", ""))
    short = ready_short(it)
    # ⭐ **正常时只写名字**（2026-10-14 作者：一排「已允许 / 已就绪 / 已设」像诊断日志）：
    #    「✓」已经说了「没问题」，再跟一个状态词是重复。⚠️ 不正常时状态词**照留** ——
    #    `○ / ⚠ / —` 加一个词才说得清哪里不对、点了会干嘛（上面 HIG 那条：不只靠形状）。
    #    「更新」那格不省：它的「已是最新 / 已装好」是点完之后的回话。
    if it.get("state") == "ok" and it.get("key") != "update" and not no_captions(it):
        if it.get("key") == "engine":
            name, short = f"{short}翻译", ""                 # 「翻译引擎  云端」→「云端翻译」
        elif it.get("key") == "models":
            # 「✓ … 缺识别模型」读着自相矛盾（拍图看过）→ 那一种照留一句更短的
            short = {"已就绪": "", "已就绪 · 全本地": "全本地",
                     "已就绪 · 识别模型未装（推荐）": "可加识别模型"}.get(short, short)
        else:
            short = ""
    return f"{mark}  {name}  {short}" if short else f"{mark}  {name}"


def ready_short(it: dict) -> str:
    """状态词 —— **要短**（一行放三项）。太长就在 `find` 之前先折在这里。

    ⚠️ 进度**不报百分比**：`[一手]` HIG › Progress indicators（2023-09-12）
       「**Don't switch from the circular style to the bar style**」+
       「**Keep progress indicators moving**」。而我们拿不到字节数
       （`update.run_step` 是 subprocess + `capture_output`）→ 只能给状态词。
       Apple 自己那颗 SS 也是「Checking for updates…」这种**状态词 + 转圈**，
       而不是一根假进度条。
    """
    st = it.get("state")
    if it.get("key") == "models":
        if st == "todo":
            return f"缺 {it.get('detail', '').split('还差 ')[-1] or ''}".strip() or "缺"
        if st == "warn":
            return "有旧版"
        if st == "busy":
            return "下载中…"
        if it.get("cloud_off"):
            if it.get("no_local"):
                return "云端已关 · 上课没字幕"   # 没本地模型时关云端 = 什么都没有（不许写「全本地」）
            return "已就绪 · 全本地"         # 关了云端转写要看得见（它不再是常驻开关）
        return "已就绪 · 识别模型未装（推荐）" if it.get("offer_draft") else "已就绪"
    if it.get("key") == "update":
        if st == "busy":
            return "更新中…"
        if st == "warn":
            return "装不上"
        if it.get("kind") == "unfinished":
            return "没装完"
        if it.get("kind") == "done":
            return it.get("detail") or "已是最新"
        return (it.get("detail", "").split()[-1:] or ["有新版"])[0]
    if it.get("key") == "engine":
        # ⚠️ 只有云端一条路了（本地 mlx 引擎 2026-11-20 删掉）→ 不存在"本地"这个状态。
        return "云端" if st == "ok" else "没配 key"
    if it.get("key") == "vault":
        # ⚠️ 「未设」不是错误 —— 笔记照写 `sessions/`（`ready.vault_item` 那条）
        return {"ok": "已设", "warn": "找不到了"}.get(st, "未设")
    return {  # mic
        "ok": "已允许", "todo": "未授权", "warn": "被拒",
        "unknown": "查不到", "busy": "询问中",
    }.get(st, "—")


def update_outcome(r: dict, can_restart: bool) -> tuple[str, dict | None, bool]:
    """面板「更新」跑完后怎么收：`(状态行, 那一格的新状态 | None = 回到原样可重试, 要不要重开)`。**纯函数**。

    `r` 是 `update.apply()` 的返回值。⚠️ `ok` 但带 `user_msg` = 代码没问题、收尾（补依赖 / 模型）没成 ——
    那一格不能写「已是最新」，要留着让人再点（2026-10-12 外部审查：状态行和按钮自相矛盾）。
    ⚠️ 做完了就**换掉那一格的状态**（`kind="done"`），不只换标题：只换标题时再点一下，
       点击走的还是面板打开时那份「没装完」，又弹一遍「装依赖」（2026-10-12 Owen 实测）。
    """
    def done(word: str) -> dict:
        return {"key": "update", "state": "ok", "kind": "done", "detail": word}
    if r.get("pulled"):
        if can_restart:
            return "装好了 —— 正在重开面板", None, True
        return "装好了 —— 关掉面板再打开就是新版本", done("已装好"), False
    if r.get("ok") and not r.get("user_msg"):
        return "已经是最新的了", done("已是最新"), False
    return r.get("user_msg") or "更新没成功 —— 现在的版本照常能用", None, False


def update_click_plan(it: dict, updating: bool) -> str:
    """点「更新」那一格该做什么：`busy` / `done` / `blocked` / `unfinished` / `available`。**纯函数**。"""
    if updating:
        return "busy"
    k = it.get("kind")
    return k if k in ("done", "blocked", "unfinished") else "available"


def ready_line_text(items: list) -> str:
    """整条就绪条上所有项拼成一行（`·` 分隔）。给状态行/终端用。"""
    return "　·　".join(ready_item_text(i) for i in items)


def test_mode_title(on: bool) -> str:
    """测试模式开关上那句话。**纯函数**（判据盖这里，不用起窗口）。

    ⚠️ **就两态、没有附加说明、也没有图标** —— 作者 2026-09-30 拍板砍掉了
       「开 · 留音频」那半句（`docs/PLAN-test-mode.md` §3.5），
       同一天又砍掉了 🎙（原话：「不要 emoji」）。
    ⭐ 代价：界面上**看不出「开 = 会录音 + 会上传」**。这是**有意砍的**，
       **别哪天把它当成"用户不知道"的 bug 来修**。
    ⚠️ 信息量全压在「开/关」两个字上 → 所以**不许靠颜色或图标**帮它表达状态
       （没有 switch 先例，也不要系统勾选框，见 §3.2）。
    ⚠️ 两态**字数相同** → 文字宽度一模一样（实测 71.7pt）→ 切换时按钮不抖。
    """
    return f"测试模式：{'开' if on else '关'}"


#: 「云端转写」不再是落点条上的常驻开关（2026-10-12 Owen：默认就是开，不必摆一颗关的按钮），
#: 2026-10-16 起它是**标题行胶囊菜单**顶层那颗勾选项（`PLAN-396` §1）—— 要关的人点一下就找得到。
CLOUD_ASR_TITLE = "云端转写 · 英文更准"
CLOUD_ASR_TIP = "音频会发给 Soniox / Groq / 阿里云转写，换更准的英文；取消勾选 = 全本地（要先下本地识别模型）"


def cloud_item(*, cloud_on: bool, locked: bool) -> dict:
    """胶囊菜单顶层那颗「云端转写」勾选项。**纯函数**。

    ⚠️ `locked`（`CLASSLIVE_CLOUD_ASR=0`）= 显示未勾、点不动、**标题说清是谁关的** ——
       不显示的话用户找不到它、也不知道为什么这次全本地（原开关的同一条，R7）。
    """
    return {"key": "cloud", "enabled": not locked,
            "checked": bool(cloud_on) and not locked,
            "title": ("云端转写（已被 CLASSLIVE_CLOUD_ASR=0 关闭）" if locked
                      else CLOUD_ASR_TITLE)}


def models_menu(it: dict, *, downloading: bool = False, draft_mb: str = "") -> list[dict]:
    """「语音模型」那一行的**子菜单**（胶囊菜单里点开它）。**纯函数**。

    每项 `{key, title, checked, enabled}`。⚠️ **「云端转写」不在这里了**（2026-10-16）——
       它挪到胶囊菜单的顶层、和「测试模式」并排（`cloud_item`）。
    """
    if it.get("state") == "todo":
        first = {"key": "required", "title": "下载缺的模型", "enabled": not downloading}
    elif it.get("offer_draft"):
        first = {"key": "draft", "title": f"推荐下载识别模型（{draft_mb}）" if draft_mb
                 else "推荐下载识别模型", "enabled": not downloading}
    elif it.get("state") == "busy" or downloading:
        first = {"key": "info", "title": "正在下载…", "enabled": False}
    else:
        first = {"key": "info", "title": "模型都已就绪", "enabled": False}
    return [{"checked": False, **first}]


def popup_menu(menu, view) -> None:
    """在 `view` 正下方弹出 `menu`（同步：选完才返回）。判据把它换掉，拿到菜单直接点项。"""
    from AppKit import NSMakePoint
    y = view.frame().size.height + 4.0 if view.isFlipped() else -4.0
    menu.popUpMenuPositioningItem_atLocation_inView_(None, NSMakePoint(0.0, y), view)


SWITCH_GAP = 2.0       # 落点条右侧两颗开关上下叠放时的间距


def switch_y(slot: int, n: int) -> float:
    """落点条右侧开关列里第 `slot` 颗（0 = 最上）的 y。`n` = 一共几颗。

    ⚠️ 视图的 frame 与判据共用这一个式子（同 `card_height` 的纪律）：
       只有 1 颗时与原来「垂直居中」逐点相同，所以没开云端开关的面板一像素不动。
    """
    if n <= 1:
        return (DROP_H - BTN_H) / 2.0
    total = n * BTN_H + (n - 1) * SWITCH_GAP
    base = (DROP_H - total) / 2.0
    return base + (n - 1 - slot) * (BTN_H + SWITCH_GAP)


# ── 颜色 ────────────────────────────────────────────────────────────
# ⚠️ **深色模式的卡片配色没有实测过**（System Settings 跟随系统外观，本机是浅色，
#    改外观属于「不擅自改系统设置」）。所以下面这几个值是**从实测比例推的**，
#    不是量到的 —— 别把它们当测量值引用。
CARD_FILL_A = 0.045    # 卡片填充：比面板底色略亮（"内容浮起来"）
# 卡片描边 —— **分界的主力**（实测：系统卡片的填充差只有 ΔL 0.012，界全靠描边）。
# ⚠️ 但**数值不是量到的**：系统那根是 **0.5pt @ ≈黑 4%**，量在**浅色不透明**底上；
#    我们是**深色半透明**材质、且背后可能是任意内容，同一个常数搬过来会偏弱。
#    所以取了 0.10（白）—— **这是推的，不是测的**，深色模式那组值本轮没量。
CARD_LINE_A = 0.10
HILITE_A = 0.16        # 拖拽悬停
SEL_LINE_A = 0.32      # 选中那张卡的描边（普通卡 `CARD_LINE_A`）
DIM = 0.62             # 次要文字（白字降 alpha）


def _later(fn, *a):
    """把 UI 重建**推迟到下一轮 runloop**。

    ⚠️⚠️ **绝不能在按钮的 action 里拆掉那个按钮自己所在的视图树。**
       作者 2026-09-26 实测报的症状：**删到最后一个会卡顿 → 之后「删」和「撤销」
       都点不动 → 第二次尝试又正常**。

       机制：`NSButton` 的点击走 `NSCell` 的**跟踪循环**
       （`trackMouse:inRect:ofView:untilMouseUp:` —— 那是一个**模态事件循环**），
       我们的 action 是从那个循环**里面**被调用的。此刻 `refresh()` 把卡片
       （连同那个按钮）`removeFromSuperview` 掉 —— 跟踪循环还在栈上，
       而它的视图已经不在窗口里了，AppKit 卡在那儿。
       → **主线程被占住 → 所有按钮都没反应**（不只是被点的那个），
         这正好解释「第二次又正常」（那时点的是新建的按钮）。

       ⚠️ 同一件事的另一面：`_target` 对象**只被卡片的 `_targets` 引用**，
          而它此刻**正在执行自己的方法**。同步拆树 = 在方法执行期间把 `self` 释放掉。

       → 推迟一轮：那时跟踪循环已经退干净、按钮也不再是 sender 了。
         用 `AppHelper.callAfter`（＝ `performSelectorOnMainThread:…waitUntilDone:NO`），
         **仍在主线程**，只是晚一个 runloop 周期（毫秒级，看不出延迟）。
    """
    from PyObjCTools import AppHelper
    AppHelper.callAfter(fn, *a)


class Handles(typing.NamedTuple):
    """`build()` 的把手。**调用方必须留住它**（里面有被弱引用的 delegate/target）。"""
    window: typing.Any
    close: typing.Callable[[], None]
    refresh: typing.Callable[[], None]
    set_status: typing.Callable[..., None]
    # 批量归档的**程序化入口** —— 拖拽那条路走不到验收跑器里（没有真拖拽），
    # 而 `probe_entry_panel.py` 必须能把这条链路整个跑一遍。同 `refresh` 的理由：
    # 外部调用方需要一个戳面板的口子。⚠️ 生产路径不调它。
    start_batch: typing.Callable[[list], bool]
    # 同理：搜索那条路也走不到验收跑器里（没有真键盘输入）。
    search: typing.Callable[[str], None]
    # 同理：新增课程也走不到（没有真键盘）—— 「敲入 X 然后回车」的程序化版本。
    # ⚠️ 它**与手输同一条路**（`submit_add`），判断仍在 `courses.plan_add`。
    add_course: typing.Callable[[str], None]
    # 同理：导入课表那条路也走不到跑器里（要真拖一个 `.ics`）。
    # ⚠️ 它**只解析、不落盘** —— 建课要人点「新建这些课」。
    import_timetable: typing.Callable[[list], None]
    # 删课那条路**也**走不到跑器里：右键菜单点不了，而确认框是模态的（会把跑器卡住）。
    # → 这个入口跳过确认框（`ask=False`），**其余全同**（`courses.delete` + `delete_msg`）。
    # ⚠️ 生产路径永远 ask=True。
    delete_course: typing.Callable[..., None]
    # 同理：「开始分类」那张卡上的按钮，跑器与测试也点不到 ——
    # 而它是**唯一**能验「免费按文件名认出来的那几份，不许被模型结果覆盖」那条判据的入口
    # （2026-09-28 OCR 审计发现过一个正好相反的静默丢失）。
    start_classify: typing.Callable[[], None]
    #: 面板里那两个输入框 —— 交给焦点守卫**每 0.5 秒兜底同步**一次它们的聚焦指示。
    #: 即时响应由 `panel.focus_field` 的事件钩子管（`becomeFirstResponder` /
    #: `textDidEndEditing_`）；这一拍管钩子没来的漏网（面板失 key、程序化
    #: `makeFirstResponder_(None)`、框被藏起来等）。
    focus_fields: tuple
    #: 「设置…」窗的程序化入口（跑器里点不到品牌菜单）。⚠️ 生产路径走菜单。
    open_settings: typing.Callable[[], None] = lambda: None


S = {                              # 同进程只允许一个面板（菜单栏/双击两条入口可能都来）
    "panel": None,
    "result": {},                  # 课号 -> {added, not_added, failed, removed, undo}
}


#: 开课前那次**自动安装**的总时长上限（Owen 2026-11-17 定 20 s）。
# ⚠️ 它是"人在旁边等"的上限，不是网络的上限：到点就按失败收、按钮恢复、课照上 ——
#    拖过 20 秒的更新不值得让人在开课前盯着。
AUTO_INSTALL_BUDGET_S = 20.0


def _stale(gen, key: str) -> bool:
    """「这一代的工作线程还许不许回写？」—— **统一判据**（2026-10-01 质量审查）。

    ⚠️ 一律用**对象身份**：`S[key]` 每次重开都换一个新 dict，`is` 判的是
       「还是不是我这一代」。比原来逐字段比对（`q` / `course`…）**更紧**、
       而且不会再漏字段 —— 同一件事原来有四种写法（两条字段判、两条身份判）。
    ⚠️ 调用方要**先捕获**自己那代的对象：`gen = S[key] = {...}`。
    """
    return S.get(key) is not gen


# ══════════════════════════════════════════════════════════════════════
# 纯逻辑（可单测，不碰 AppKit）
# ══════════════════════════════════════════════════════════════════════
def card_title(r: courses.Readiness) -> str:
    """卡片第一行。

    ⚠️ **术语表首行通常已经带课号**（`# ECON10730 Data Analysis for Economists(经济数据分析)`
    → `courses._title` 返回整行）。再加一遍就会出现
    `ECON10730   ECON10730 Data Analysis…` —— 2026-09-26 跑第一遍时就是这样。
    """
    t = (r.title or "").strip()
    if not t:
        return r.course
    # ⚠️ 判据要带**词边界**，不能只 `startswith(课号)` ——
    #    否则课号是别门课前缀时会误判（`ECON1074` vs 标题 `ECON10740 X`：
    #    `"ECON10740 X".startswith("ECON1074")` 是 True，于是前缀该加却没加）。
    # ⚠️⚠️ 而那个边界**只认 ASCII 字母数字**（2026-09-28 审查指出）：
    #    中文也是 `isalnum()`，于是 `ECON10740经济学原理` 会被判成
    #    「课号是更长课号的前缀」→ 课号拼了两遍。紧跟中文正是"课号 + 课名"的常态写法。
    # 显示用：包着中文的半角括号换全角 —— `Sociology(社会学导论)` → `Sociology（社会学导论）`
    #    （全角括号自带字面空白，不用再补空格；术语表原文不动）
    t = _CJK_PARENS.sub(lambda m: f"（{m[1].strip()}）", t)
    rest = t[len(r.course):] if t.startswith(r.course) else None
    if rest is not None and (not rest or not (rest[0].isascii() and rest[0].isalnum())):
        return t
    return f"{r.course}   {t}"


_CJK_PARENS = re.compile(r"\s*\(([^()]*[\u3400-\u9fff][^()]*)\)")


#: 卡片标题里课名的白字 alpha（比次要文字 DIM 0.62 实一档：课名要读得清，只是让课号先跳出来）。
TITLE_NAME_ALPHA = 0.74


def _style_title(label, course: str) -> None:
    """卡片标题：课号粗白（高亮），课名降一档（次要色、常规字重）—— 两样原来同色同重挤在一行。

    ⭐ 2026-10-18 作者改：原来是课号降一档、课名粗白；选课时先认课号，反过来。

    只改外观：`stringValue()` 还是 `card_title(r)` 原文（阅读顺序判据靠它）。失败就保持原样。
    """
    try:
        from AppKit import (NSColor, NSFont, NSFontAttributeName,
                            NSForegroundColorAttributeName, NSLineBreakByTruncatingTail,
                            NSMutableAttributedString, NSMutableParagraphStyle,
                            NSParagraphStyleAttributeName)
        text = label.stringValue()
        if not text.startswith(course) or len(text) == len(course):
            return
        para = NSMutableParagraphStyle.alloc().init()
        para.setLineBreakMode_(NSLineBreakByTruncatingTail)
        s = NSMutableAttributedString.alloc().initWithString_attributes_(text, {
            NSFontAttributeName: NSFont.systemFontOfSize_(13.0),
            NSForegroundColorAttributeName: NSColor.whiteColor().colorWithAlphaComponent_(TITLE_NAME_ALPHA),
            NSParagraphStyleAttributeName: para})
        s.addAttributes_range_({
            NSFontAttributeName: NSFont.boldSystemFontOfSize_(13.0),
            NSForegroundColorAttributeName: NSColor.whiteColor()},
            (0, len(course)))
        label.setAttributedStringValue_(s)
    except Exception:                                     # noqa: BLE001
        pass


def _short_date(d: str | None) -> str:
    """`2026-09-25` → `9/25`。卡片上不需要年份，卡上窄。形状不对就原样返回。"""
    if not d:
        return "从没上过"
    try:
        _y, m, dd = d.split("-")
        return f"{int(m)}/{int(dd)}"
    except (ValueError, AttributeError):
        return d


def _num(v, unit: str) -> str:
    """计数 + 单位。**`None`（读不出）画 `—`，不是 0** —— `courses.py` 模块头第 3 条。

    ⚠️ 提到模块级是因为它现在有**两个**用户：卡片第二行与删除确认框
       （那个框里的数字是**破坏性操作之前**给人看的，读失败被显示成 `0`
       等于说"没有课件会被动"）。
    """
    return f"{v} {unit}" if v is not None else f"— {unit}"


def readiness_line(r: courses.Readiness) -> str:
    """卡片第二行。**每个数都可能是「未知」** —— 那时画 `—` 而不是 0。

    ⚠️ 「未知」与「零」的区别是刻意的：把读失败显示成 0，
    等于跟用户谎称「这门课一个词都没有」（`courses.py` 模块头第 3 条）。
    """
    return (f"{_num(r.materials, '份课件')} · {_num(r.terms, '条术语')}"
            f" · 上次上课 {_short_date(r.last_session)}")


def last_course_of(rows) -> str | None:
    """「上次那门」= **最近一次真上过课**的那门（`last_session` 是 ISO 日期，可直接比）。

    没有历史 → `None`（回车什么都不做，不猜）。
    """
    best = None
    for r in rows:
        d = getattr(r, "last_session", None)
        if d and (best is None or d > best[0]):
            best = (d, r.course)
    return best[1] if best else None


#: 不当作「选课键」的修饰符：⌘ / ⌃ / ⌥（Shift 不算 —— `1` 和 `!` 是两回事，
#: 而 `charactersIgnoringModifiers` 在 Shift 下仍给 `1`，所以用字符本身判断就够）。
_KEY_MODS = (1 << 20) | (1 << 18) | (1 << 19)

# ── 「最可能那门」：预选与回车共用的唯一口径（2026-10-18）──────────────
#: 课表里「马上要开」的窗口（分钟）。现在没在上的课，`SOON_MIN` 分钟内要开的也算
#: 「就是它」—— 学生走进教室落座那几分钟里按回车，命中的正是下一节。
SOON_MIN = 20.0


class Likely(typing.NamedTuple):
    """「最可能那门」+ 为什么。`why` 画在**选中那张卡**的第二行（`_make_card` 的 `why`）。

    `tier` 是**证据强度**，不是排序（2026-11-18 首页改版加的，给 `home_model` 用）：
      · `"now"`  —— 课表上**正开着**（强证据，可以出顶部条并给「开始」按钮）；
      · `"soon"` —— 课表上 `SOON_MIN` 分钟内要开（强证据，同上）；
      · `"last"` —— 只是**上次上过**那门（弱证据：只在那格标「上次」，**不许**重排、
                   **不许**出顶部条 —— 顶部条要「现在就该上」才成立）。
    `start` 是①②档那节的**开始时刻**（`Suggest` 的钟点来源）；③档 `None`。
    ⚠️ 两个字段都是**纯加字段**，`why` 文案与取值口径一字未动 —— 现有调用方不受影响。
    """
    course: str
    why: str
    tier: str = ""
    start: datetime.datetime | None = None


def likely_course(entries, when, *, last_used=None, soon_min=SOON_MIN) -> Likely | None:
    """`when` 这一刻最可能该上的那门。**纯函数**（课表 / 时刻 / 上次那门全从入参来）。

    排序（作者 2026-10-18 定的口径 —— 取代原来「课表 now + 历史同周同点」那两条信号）：
      ① 课表里**正开着**的时段：`Slot.minutes` 写了时长就按真实覆盖算
         （含跨过整点的长课）；没写（0）就退回「同一小时」那条老口径；
      ② 课表里 **`soon_min` 分钟内**要开的时段（取最近的那个）；
      ③ 都没有 → `last_used`（最近一次真上过课的那门）；
      ④ `last_used` 也没有 → `None`（**没有证据就不猜**：回车什么都不做，不挑第一张卡）。
    ⚠️ 每一档同时报到 `Likely.tier`（`now` / `soon` / `last`）与 `Likely.start` ——
       首页要区分**强证据**（①②，可以出顶部条）与**弱证据**（③，只标「上次」）。
       那两档的判据本身没变，只是**多报了一个字段**。
    ⚠️ 双周课 / 停课日走 `Slot.on_week()` —— 那条规则的唯一定义点在 `timetable.Slot`。
    ⚠️ 并列时取**更晚开始**的那个（同时段两门时，"刚开的那节"更可能是现在这节），
       再并列按课号排 —— 同一个输入永远给同一个答案。
    """
    covering, soon = [], []
    for code, slots in entries or ():
        code = str(code)
        for s in slots or ():
            if s.weekday != when.weekday() or not s.on_week(when.date()):
                continue
            start = when.replace(hour=s.hh, minute=s.mm, second=0, microsecond=0)
            if start > when:
                if (start - when).total_seconds() <= soon_min * 60.0:
                    soon.append((start, code, s))
                continue
            if (when - start).total_seconds() < (s.minutes or 60) * 60.0:
                covering.append((start, code, s))
    if covering:
        _start, _code, _s = max(covering, key=lambda x: (x[0], x[1]))
        return Likely(_code, f"课表上 {_s.hh:02d}:{_s.mm:02d} 是这门",
                      "now", _start)
    if soon:
        _start, _code, _s = min(soon, key=lambda x: (x[0], x[1]))
        return Likely(_code, f"课表上 {_s.hh:02d}:{_s.mm:02d} 就要上这门",
                      "soon", _start)
    if last_used:
        return Likely(str(last_used), "上次上的是这门", "last")
    return None


def key_intent(char, order, chosen=None, *, editing=False, modifiers=0) -> tuple[str, str] | None:
    """一个**按键** -> 该做什么：`("select", 课号)` / `("start", 课号)`；`None` = 不处理。

    ⚠️ 输入框有焦点时一律不处理 —— 在搜索框里打 `1` 必须只是打一个 `1`，
       在「新增课程」那行里按回车必须只是**建课**（`_on_key` 把 `editing` 传进来，
       它的判据是「任何 field editor」，不是某一个框）。
    ⚠️ 带 ⌘ / ⌃ / ⌥ 的也不处理：那是系统快捷键，不是选课。
    ⚠️ 数字只认 `1`–`5`（`DIGIT_SLOTS`）—— 面板上看得见的提示也只画五张。
    ⭐ **回车 = 开始上课**（2026-10-18 作者口径）：用的是 `chosen` —— 点过的那张 /
       预选的「最可能那门」（`likely_course`）。没有它 → `None`，事件照常往下走
       （**不猜第一张卡**）。
    """
    if editing or not char or (int(modifiers) & _KEY_MODS):
        return None
    ch = str(char)
    if ch in "12345":
        i = int(ch) - 1
        return ("select", order[i]) if i < len(order) and i < DIGIT_SLOTS else None
    if ch in ("\r", "\n"):
        return ("start", chosen) if chosen in (order or ()) else None
    return None


def key_intent_from_event(event, order, chosen=None, *, editing=False) -> tuple[str, str] | None:
    """真实 `NSEvent` -> 动作（判据用假事件对象也能喂）。

    事件形状读不出来 → `None`（不抢键）。
    """
    try:
        char = event.charactersIgnoringModifiers()
        mods = int(event.modifierFlags())
    except Exception:                                     # noqa: BLE001
        return None
    return key_intent(char, order, chosen, editing=editing, modifiers=mods)


def body_height(n: int, screen_h: float, *, card_h: float = CARD_H) -> float:
    """卡片区高度：**先按内容长，超过屏幕 60% 才开始滚**。

    一个公式管两种情形 —— 不做「≤N 静态 / >N 才滚」两套路径（那会在第 N+1 门课
    上出现断崖，而且两套路径迟早只维护一套）。
    """
    natural = max(1, n) * (card_h + CARD_GAP) - CARD_GAP
    cap = max(card_h + CARD_GAP, screen_h * BODY_SCREEN_FRACTION)
    return min(natural, cap)


def fit_body(body_h: float, overhead: float, visible_h: float, card_h: float) -> float:
    """卡片区再按**整块面板**封一次顶：`overhead + 卡片区 ≤ 可视区 × 0.92`，但至少留一张卡。"""
    return max(card_h, min(body_h, visible_h * PANEL_SCREEN_FRACTION - overhead))


def panel_y(h: float, vis_y: float, vis_h: float) -> float:
    """面板左下角的 y（AppKit 左下原点）：顶边离可视区顶 `PANEL_TOP_GAP`，放不下就贴着可视区底边。"""
    return vis_y + max(0.0, vis_h - h - PANEL_TOP_GAP)


def empty_card_height() -> float:
    """零课程那张提示卡的高度：一行标题 + 其余各一行（与 `refresh` 里的排版同一组常数）。"""
    n = len(empty_state_lines())
    return CARD_PAD + L1_H + (n - 1) * L2_H + CARD_PAD


def empty_state_lines() -> list:
    """零课程时那张卡上要说的话。**纯函数**（判据盖这里，不用起窗口）。

    ⚠️ 今天这里是**一片空白**：`body_height(0)` 老老实实留了 `CARD_H` 那么高，
       然后什么也不画 —— 用户盯着一个空面板，不知道下一步干什么。
       （2026-09-28 由探索代理核实：`refresh()` 画零张卡，一个字都不说。）

    ⚠️ **两条路都要给**，而且顺序有讲究：先「新建」是因为它才是本面板原来缺的那个
       （`docs/PLAN-entry-panel.md:542` 记着这个缺口）；拖课件那条本来就能用，
       但用户不知道 —— 顺带说出来。

    ⚠️⚠️ **文案里的按钮名与位置必须与真的对得上。** 上一版这里写的是
       「点右上角的「＋ 新增课程」」，而**那个按钮根本不存在** —— 空状态在教用户
       去点一个不存在的东西。现在按钮有了，位置是**底部那条**（`ADD_TITLE` 与
       按钮共用同一个常数，改标题不会把这句话甩下）。
    """
    return ["还没有课",
            f"① 点下面的「{ADD_TITLE}」，输一个课号（如 ECON10740）",
            "② 或者把课件拖进下面那个虚线框 —— 会自动建课"]


def kept_added(entry) -> list[str]:
    """结果列表里**还在表里**的那些（已删的不再列）。

    ⚠️ 头部那个「本次加了 N 个」和这个列表**必须同源** —— 两处各算一遍迟早对不上，
       而计数撒谎会直接让用户失去信任（`PLAN-entry-panel.md` §2.5 C 的
       Anki「18 added, **148 updated**」与 LingQ「says 1 new word but it does not」两次）。
    """
    e = entry or {}
    gone = set(e.get("removed") or ())
    return [t for t in (e.get("added") or []) if t not in gone]


def skipped_terms(entry) -> list[str]:
    """「已在表里 / 你删过」的候选词 —— `prep.skipped_existing` 的原样列表（去重保序）。

    ⚠️ 与 `kept_added` 同一条纪律：**列表和计数必须同源**。头部那个「K 个已在表里 /
       你删过」和展开后的列表都从这一份数据算，不另存一个数。
    """
    out: list[str] = []
    seen: set[str] = set()
    for t in ((entry or {}).get("skipped_existing") or ()):
        if not isinstance(t, str):
            continue
        s = t.strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def export_not_added(course: str, terms, *, root=None, today=None) -> pathlib.Path:
    """把「没加」的候选词写成**能直接贴进术语表**的文本；返回文件路径。

    落 `<课程目录>/没加的术语_<YYYY-MM-DD>.txt`（`paths.course_dir`，即
    `~/.classlive/courses/<课号>/`）。文件是一行一个词、`#` 开头是注释 ——
    与 `glossary/<课号>.txt` 的语法相同，挑中的词可以原样贴过去。

    ⚠️ 路径**必须走 `paths.course_dir`**（课程目录布局的唯一定义点）——
       面板里已经有过「自己拼路径 → 注入点失效 → 写到真实目录」的事故。
    ⚠️ 失败**照旧往外抛**：调用方要把它变成一句人话（静默当成「导出了」更坏）。
    """
    import datetime as _dt
    day = _dt.date.today().isoformat() if today is None else str(today)
    p = paths.course_dir(course, root=root) / f"没加的术语_{day}.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# {course} · 没自动加入术语表的候选词 · {day}",
             f"# 要用的词直接贴进 glossary/{course}.txt（一行一个）", ""]
    lines += [str(t) for t in (terms or ()) if str(t).strip()]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def reveal_in_finder(path) -> None:
    """在访达里选中这个文件。**只在主线程调**（按钮 action 本来就在主线程）。

    ⚠️ 失败往外抛 —— 调用方把它变成状态行；「导出了但找不到」比不导出更糟。
    """
    from AppKit import NSWorkspace
    from Foundation import NSURL
    NSWorkspace.sharedWorkspace().activateFileViewerSelectingURLs_(
        [NSURL.fileURLWithPath_(str(path))])


def abort_msg(code) -> str:
    """prep 的 abort 代号 -> **人话**。

    ⚠️ 文案的**唯一定义点是 `prep.ABORT_MSG`**（9 条，多条还带「**术语表一个字没动**」
       —— 那正是用户此刻最要知道的事）。这里只做**取值 + 兜底**，不重写文案。
    ⚠️ 兜底返回**代号本身**：宁可难看也别给空白 —— 空白会被读成"没出错"。
    """
    if not code:
        return ""
    try:
        import prep as prep_mod
        return prep_mod.ABORT_MSG.get(str(code)) or str(code)
    except Exception:                                     # noqa: BLE001
        return str(code)


def failure_text(fr) -> str:
    """一条失败记录 -> **一行人话**：`⚠️ 文件名 — 原因`。

    ⭐ **纯函数**（可单测，不用 AppKit）。喂它 `prep.FileReport`
      （字段：`path, status, chars, blocks, skipped_shapes, ocr_pages, error`）。

    ⚠️ 已有数据里就有原因 —— `entry_panel.py` 原来只 `len()` 它，所以用户看到
       「N 个文件失败」而**不知道是哪个、为什么**（`PLAN-entry-panel §3.6` 三条硬要求
       里差的那两条；调研抄的措辞是 `'Upload failed' is not a message`）。
    ⚠️ 取 `error` 优先、`status` 兜底。实测 `failed` 只会是 `empty`/`unreadable`/
       `unsupported` 三种，而这三条的 `error` **全都非空**（`extract.py` 里那三个
       `return ExtractResult(...)`）→ 兜底**实践中走不到**，留它是安全网。
    ⚠️ 必须**单行**：那一行的框只有 16pt 高，换行会被静默吃掉（异常串里常带换行）。
    """
    p = getattr(fr, "path", None)
    name = getattr(p, "name", None) or str(p or "").rsplit("/", 1)[-1] or "(未知文件)"
    why = (getattr(fr, "error", "") or "") or (getattr(fr, "status", "") or "")
    why = " ".join(str(why).split())
    return f"⚠️ {name} — {why}" if why else f"⚠️ {name}"


def result_header(entry) -> str:
    """结果区那一行。**计数从 `kept_added` 来**，不另存一个数、也不另算一遍。"""
    e = entry or {}
    parts = [f"本次加了 {len(kept_added(e))} 个"]
    if e.get("removed"):
        parts.append(f"已删 {len(e['removed'])}")
    if e.get("not_added"):
        parts.append(f"另有 {len(e['not_added'])} 个没加")
    if skipped_terms(e):
        parts.append(f"{len(skipped_terms(e))} 个已在表里/你删过")
    if e.get("failed"):
        parts.append(f"⚠️ {len(e['failed'])} 个文件失败")
    if e.get("aborted"):
        # ⚠️ 头部**只给状态**，人话落在结果区的行里（`abort_msg` 那 9 条是整句，
        #    塞进这行紧凑的 `　·　` 串里会把它撑爆）。
        parts.append("⚠️ 没跑完")
    return "　·　".join(parts)


def bg_row_text(active, *, now=None) -> str:
    """后台任务行的文字（**纯函数**，不碰 AppKit）。空列表 -> 空串（整行隐藏）。

    形状：`后台生成笔记：ECON10790 · 复习层 · 已用 3:12`；多于一节时在末尾加「（共 N 节）」。
    ⚠️ 阶段名走 `note_progress.STAGES` 的**唯一定义点**（`note_jobs` 存的就是那里的键）；
       认不出的键原样显示 —— 不许显示空白（用户会以为卡死了）。
    ⚠️ 时间只到分钟（`3:12`），且是**已用**不是「还要」—— 后台没有 ETA（没人在看表，
       而且 ETA 的历史是主进程写的，worker 不读它）。
    """
    act = list(active or [])
    if not act:
        return ""
    top = act[0]
    stage = str(top.get("stage") or "")
    label = stage
    try:
        import note_progress as _np
        label = dict(_np.STAGES).get(stage, stage)
    except Exception:                                     # noqa: BLE001
        label = stage
    course = str(top.get("course") or top.get("stem") or "")
    # `note_jobs.active()` 不带 course（记录里没有）—— 从 stem 里认（`<日期>_<时间>_<课号>`）
    if not top.get("course") and "_" in course:
        course = course.rsplit("_", 1)[-1]
    used = ""
    if now is not None and top.get("started_at") is not None:
        try:
            used = _elapsed_text(max(0.0, float(now) - float(top["started_at"])))
        except (TypeError, ValueError):
            used = ""
    parts = [f"后台生成笔记：{course or '这节课'}", label or "准备中"]
    if used:
        parts.append(f"已用 {used}")
    line = "　·　".join(parts)
    if len(act) > 1:
        line += f"（共 {len(act)} 节）"
    return line


def _elapsed_text(s: float) -> str:
    """秒 → `3:12` / `1:02:03`（同 `note_progress.elapsed_text` 的口径，不 import 它）。"""
    total = max(0, int(s))
    h, m, sec = total // 3600, (total % 3600) // 60, total % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _short_home(p: str) -> str:
    """把绝对路径里的家目录缩成 `~`。状态行只有一行，全路径会把它撑爆。

    ⚠️ **必须带分隔符边界**（2026-09-28 审查指出）：只判 `startswith(家目录)` 的话，
       家目录 `/Users/owen` 会把同级的 `/Users/owen2/…` 缩成 `~2/…`。
       这个字符串正是 `delete_msg` 里那句「课件留在 …」—— 路径说错等于原件找不着。
    """
    s = str(p)
    h = os.path.expanduser("~")
    if s == h or s.startswith(h + os.sep):
        return "~" + s[len(h):]
    return s


def delete_msg(course: str, res) -> str:
    """删完一门课后，状态行上那句话。**纯函数**（判据盖这里，不用起窗口）。

    ⚠️⚠️ **必须说出"什么没被删"**：`sessions/` 里的上课记录**一个字节都不动**，
       而删了课再建同名，那些记录会**自己接回来**（`courses.session_files` 按课号
       后缀匹配）。不说的话用户会以为"删了就全没了" —— 那是**文案撒谎**，
       同 `empty_state_lines` 那次（教用户去点一个不存在的按钮）。
    ⚠️ 「只删课号」时课件**不在废纸篓里**，它在保留区 —— 所以那句话要写出**去哪儿找**，
       否则等于把原件藏起来了（而它可能是唯一副本）。
    """
    f = res.get("facts") or {}
    errs = [str(e) for e in (res.get("errors") or [])]
    if errs:
        return f"⚠️ {course} 没删干净：{'；'.join(errs)}"
    kept = res.get("kept")
    if kept:
        head = "已从面板移除，术语表进了废纸篓"
        tail = f"课件留在 {_short_home(kept)}"
    elif res.get("trashed"):
        head, tail = "已进废纸篓", "能拖回来"
    else:
        return f"{course}：没什么可删的（本来就不在）"
    mid = f"{f['sessions']} 节上课记录没动" if f.get("sessions") else ""
    return f"{course}：{head}" + "".join(f" · {x}" for x in (mid, tail) if x)


def card_height(entry=None, *, show_skipped: bool = False) -> float:
    """卡片高度 —— **按内容累加推导，不是抄一个数**。

    ⚠️ 它必须和 `_make_card` 里那些 `y` 用**同一组常数**推出来。抄一个固定高度的话，
       加了结果列表之后内容会**溢出卡片**，而且**不报错**（只是画到框外面）。

    ⚠️⚠️ **`card_height(None) == CARD_H` 那条断言不是锁** —— 我一开始以为它是，
       实测：把整个算式换成 `h = 88.0`（写死）**照样全绿**，因为硬编码的 88 恰好
       等于正确值。真正的锁在 `tests/test_panel.py`：**把卡片建出来，断言没有子视图
       超出 `card_height(entry)`** —— 那条不管你常数怎么改都成立。

    `show_skipped` = 「已在表里 / 你删过」那组**展开**了吗（默认收起）：收起时只算
    那一行「展开」的入口，展开后每个词再各占一行。

    无结果时的算式（= `CARD_H` 那个 56）：
        上内边距 10 + 两行标题（18 + 16+2） + 下内边距 10
    ⚠️ 按钮（开始上课 / 不是这门？）**不占高度**：2026-10-12 起它们右对齐、
       垂直居中在那两行文字旁边（`docs/PLAN-panel-slim-update.md` P1-a）。
    """
    h = (CARD_PAD                                     # 上
         + L1_H + L2_H + 2.0                          # 课号+课名 / 准备度
         + CARD_PAD)                                  # 下
    if entry is not None:
        # ⚠️⚠️ **这里的项数必须与 `_make_card` 里那几圈行循环逐项对应** ——
        #     两处是同一件事的两个定义点，没有机制保证同步，只有
        #     `tests/test_panel.py` 那条「没有子视图超出卡片高度」能兜住（它要求
        #     夹具里**真的有**这些内容，否则兜不住）。
        #     2026-09-28 加 `failed` / `not_added` / `aborted` 三档时就是成对改的。
        _sk = skipped_terms(entry)
        n = (len(kept_added(entry))                        # 加了（每条一个「删」按钮）
             + (1 if entry.get("undo") else 0)             # 撤销
             + len(entry.get("failed") or [])              # 失败（逐文件，带原因）
             + len(entry.get("not_added") or [])           # 没加（逐条）
             + (1 if _sk else 0)                           # 「已在表里/你删过」展开入口
             + (len(_sk) if show_skipped else 0)           # 展开后的逐条
             + (1 if entry.get("aborted") else 0))         # 没跑完的人话
        h += RESULT_LEAD + n * RESULT_ROW
    return h


def split_verdicts(verdicts) -> tuple[list, list]:
    """`classify.suggest()` 的结果 → `(已认出归属, 认不出来的)`。

    ⚠️ **高度算式与排版循环都从这一个结果来** —— 各自 `filter` 一遍迟早对不上，
       而对不上表现为「有的行画到卡片外」，**不报错**（同 `card_height` 那条纪律）。
    ⚠️ 判据是 `v.course` 真值，不是 `source`：机械层与模型层都会给课号，
       而未分类那条路 `course` 恒为 `None`。
    """
    return ([v for v in verdicts if v.course],
            [v for v in verdicts if not v.course])


def group_for_archive(rows) -> dict:
    """`[(路径, 选择器给的课号), …]` → `{课号: [路径, …]}`。

    ⚠️⚠️ **「未分类」不进结果 —— 这就是"未分类不排队"那条规矩的唯一定义点。**
       分错课会污染那门课的术语表（之后**每一句翻译都在用错术语**，且要到课上才发现），
       所以认不出来的那些必须留在原处，一份都不许被静默归档。

    ⚠️ 空标题也算未分类（模型/机械层都答 `None` 时，选择器就停在这个字面上）。
    """
    out: dict = {}
    for path, title in rows:
        t = str(title or "").strip() or BATCH_UNDECIDED
        if t == BATCH_UNDECIDED:
            continue
        out.setdefault(t, []).append(path)
    return out


def read_span(line: int, *, before: int = READ_BEFORE, after: int = READ_AFTER) -> tuple:
    """命中行 → 交给 `find.read` 的闭区间（**1-based**）。**纯函数** —— 判据指得到它。

    ⚠️ **窗口是面板定的，不是 `find.read` 定的。** 它自己的上限是 200 行 / 6000 字符
       （那是给模型看的量级），直接铺进卡片会撑爆。面板要的是"这一句的前后文"。
    """
    n = int(line)
    return max(1, n - before), n + after


def open_block_lines(text) -> int:
    """展开块占**几行** —— 高度与排版**共用同一份文本**，所以两边必然一致。

    ⚠️ 别改成"估一个行数"：算多算少**都不报错**，卡片会空一截或把内容挤出去
       （同 `search_card_height` / `card_height` 那条纪律）。
    """
    return len(text.splitlines()) if text else 0


# `find.read` 的输出是**给模型看的**：`> [!abstract] 14:08:06` 抬头 +
# `> **EN**:` / `> **ZH**:` / `> **ASR**:` 三个字段。铺给人读会碎。
_QUOTE = re.compile(r"^>\s?")
_TS_LINE = re.compile(r"^> \[!abstract\]\s*(.*)$")
_FIELD = re.compile(r"^>\s?\*\*(EN|ZH|ASR)\*\*:\s*(.*)$")


def clean_read_text(text: str) -> str:
    """`find.read` 的输出 → 面板里**给人读**的样子。**纯函数**（2026-09-29 作者拍板）。

    - 抬头 `# 文件名 第 X–Y 行` **留着** —— 它回答「这段来自哪、第几行」，
      那正是展开这一步的意义（`find.read` 的 docstring：命中只是提示，读全文是另一步）
    - `> [!abstract] 14:08:06` → `14:08:06` · `> **EN**: x` → `x`
    - ⭐ **同一时间块里 ASR 与 EN 一字不差就整行丢掉** —— 会话文件里这很常见，
      不丢就是同一句话连读两遍。

    ⚠️ 这条**必须按字段比，不能按相邻行比**（2026-09-29 判据抓出来的）：
       真实顺序是 `EN / ZH / ASR`，EN 与 ASR **隔着 ZH**，相邻去重永远不会触发。
    """
    out: list = []
    en: str | None = None
    for ln in (text or "").splitlines():
        m = _TS_LINE.match(ln)
        if m:
            en = None                                    # 新的一句，EN 基准重置
            out.append(m.group(1).rstrip())
            continue
        f = _FIELD.match(ln)
        if f:
            field, body = f.group(1), f.group(2).strip()
            if field == "EN":
                en = body
            elif field == "ASR" and body and body == en:
                continue                                 # 与 EN 一字不差 —— 不读两遍
            if body:
                out.append(body)
            continue
        s = _QUOTE.sub("", ln).rstrip()
        if s and out and s == out[-1]:
            continue
        out.append(s)
    return "\n".join(out)


def search_card_height(n: int, open_lines: int = 0) -> float:
    """搜索结果卡的高度 —— **与 `_make_search_card` 的排版循环成对**。

    ⚠️ 同 `card_height` / `batch_card_height` 那条纪律：别抄固定值。
       行数是**搜出几条**决定的，写死就会溢出（且**不报错**，只是画到框外）。
    ⚠️ `open_lines` 必须与循环里**真的画了几行**同源（都来自 `open_block_lines`）。
    """
    return (CARD_PAD + max(n, 1) * SEARCH_ROW + open_lines * READ_LINE_H + CARD_PAD)


def _make_search_card(hits, *, width, open_idx=None, open_text=None,
                      on_open=None, targets=None):
    """搜索结果列表。返回 `(视图, targets)`。**排一行是一条命中**。

    ⚠️ 排版一律**从顶部往下**（y 递减，卡片是非翻转坐标）—— 同 `_make_card`。
    ⚠️ `on_open` 给定时，命中那行的**正文变成按钮**（点它就地展开 / 收起原文）。
       ⚠️ 无边框 `NSButton` 是本仓库既有的可点做法（`_make_card` 同款），
          它自己接管点击 —— **不必碰 `mouseDownCanMoveWindow` 那个雷**。
       ⚠️ 回来的 target 必须由调用方持有（`setTarget_` 是**弱引用**）。
    """
    from AppKit import NSColor, NSFont, NSView, NSMakeRect

    spans = (open_text or "").splitlines()
    h = search_card_height(len(hits), open_block_lines(open_text))
    inner_w = width - 2 * CARD_PAD
    view = NSView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, width, h))
    view.setWantsLayer_(True)
    view.layer().setCornerRadius_(CARD_RADIUS)
    view.layer().setBorderWidth_(HAIRLINE)
    white = NSColor.whiteColor()
    view.layer().setBorderColor_(white.colorWithAlphaComponent_(CARD_LINE_A).CGColor())
    view.layer().setBackgroundColor_(white.colorWithAlphaComponent_(CARD_FILL_A).CGColor())

    meta_w, line_w = 178.0, 46.0
    body_x = CARD_PAD + meta_w + line_w
    body_w = max(40.0, inner_w - meta_w - line_w)
    y = h - CARD_PAD
    for i, hit in enumerate(hits or [None]):
        y -= SEARCH_ROW
        if hit is None:                                   # 空结果：说一句话，别留白板
            view.addSubview_(panel.make_label(
                "没搜到 —— 换个词试试", NSMakeRect(CARD_PAD, y + 4.0, inner_w, 16.0),
                12.0, alpha=DIM))
            continue
        who = " · ".join(x for x in (hit.course, hit.date) if x) or "—"
        view.addSubview_(panel.make_label(
            who, NSMakeRect(CARD_PAD, y + 5.0, meta_w - 8.0, 15.0), 10.0,
            alpha=DIM, truncate=True))
        view.addSubview_(panel.make_label(
            f"L{hit.line}", NSMakeRect(CARD_PAD + meta_w, y + 5.0, line_w - 6.0, 15.0),
            10.0, alpha=DIM))
        rect = NSMakeRect(body_x, y + 4.0, body_w, 16.0)
        if on_open is None:
            view.addSubview_(panel.make_label(hit.text or "", rect, 12.0, truncate=True))
        else:
            b = panel.make_button(rect)
            b.setTitle_(hit.text or "")
            b.setBordered_(False)
            b.setAlignment_(0)                            # 左对齐（NSTextAlignmentLeft）
            b.setFont_(NSFont.systemFontOfSize_(12.0))
            try:
                b.setContentTintColor_(white.colorWithAlphaComponent_(
                    0.98 if i == open_idx else 0.86))
            except Exception:                             # noqa: BLE001
                pass
            t = _target(lambda k=i: on_open(k))
            b.setTarget_(t)
            b.setAction_("act:")
            if targets is not None:
                targets.append(t)
            view.addSubview_(b)
        if i == open_idx:
            for ln in spans:                              # 展开块：与 open_block_lines 同源
                y -= READ_LINE_H
                view.addSubview_(panel.make_label(
                    ln, NSMakeRect(CARD_PAD, y + 2.0, inner_w, 13.0), 11.0,
                    alpha=0.70, truncate=True))
    return view, (targets or [])

def timetable_files(files) -> list:
    """从拖进来的一堆文件里挑出**课表**。**纯函数** —— 判据指得到它。

    ⚠️ 只按扩展名挑，**不按内容** —— 拖错一个 `.ics` 进去最坏是"认不出课"，
       而按内容猜（比如试着解析每个文件）会让一次误拖变成一次静默的解析尝试。
    """
    return [p for p in (files or [])
            if str(p).lower().endswith((".ics", ".ical"))]


def drop_split(paths) -> tuple[list, list]:
    """拖进来的一串 → `(课表, 其余)`。**纯函数。**

    ⚠️ 抽出来是因为「**哪些算课表、剩下哪些**」是本文件里唯一处分流判断，
       而它原来是内联在 `run_prep` 里的一行 —— `run_prep` 要起整个面板才能跑，
       于是那一行**没有任何判据**（本文件一直被这种事咬）。

    ⚠️ **`其余` 不是「能归档的」** —— 它是「不是课表的那部分」，里面可能有
       `.txt` / 文件夹这种**两条下游都不收**的东西。谁用它谁自己再过一遍
       `extract.is_supported`（`run_prep` 走的就是那条）。
    """
    ics = timetable_files(paths)
    return ics, [p for p in (paths or []) if p not in ics]


def acceptable(paths) -> bool:
    """这一串拖进来的，**面板收不收** —— 悬停高亮与松手分流**共用这一条**。纯函数。

    ⚠️ 存在的理由同 `extract.is_supported`：两个入口（底部落点条 / 课程卡片）各写一份
       判据，用户就会看到「高亮说能收、松手说不要」。
    ⚠️ 它是**并集**，因为下游有**两条**：
       · 课件 → `run_prep`（判据是 `extract.is_supported`，走 `expand` 摊平）
       · `.ics` → `run_import`（判据是 `timetable_files`，**只看扩展名**）
       少了任何一条都会出错，而且方向相反：
       · 只判课件 → 拖 `.ics` **不高亮**（说"收不了"），松手**却真导入了**（2026-09-29 实测）；
       · 只判课表 → 拖 pdf 不高亮，松手却归档了。
       ⚠️ 这正是 `REVIEW §9.2 #5` 那条的镜像 —— 那次是"高亮着却收不了"，
          这次是"不高亮却收下了"。两种都源自「悬停判的和松手做的是两件事」。
    """
    from extract import expand as _expand
    return bool(_expand(paths)[0]) or bool(timetable_files(paths))


def ics_course_row(c, *, known=None) -> dict:
    """`timetable.Course` → 导入确认卡的一行。**纯函数。**

    `state`：`new`（会新建）· `exists`（这门课已经有了）· `bad`（课号形状不对）。
    ⚠️ 判据是 `courses.plan_add` —— **别在这里再写一份**（它才是「能不能建」的
       唯一定义点，`cl course` 与新增课程那条路共用它）。
    """
    import courses as C
    want = T.suggest_code(c.name) or c.name
    plan = C.plan_add(want, list(known or ()))
    action = plan.get("action")
    # ⚠️ `plan_add` 的四个动作是 `bad` / **`exists`** / `pick` / `create` ——
    #    **`exists` 是「已经有这门课了」，`pick` 是「多命中、要你挑」**，两个都要算「已有」。
    #    第一版只判了 `pick` → 现成的课全被标成「课号形状不对，跳过」，而它一个字都没说错。
    state = "new" if action == "create" else (
        "exists" if action in ("exists", "pick") else "bad")
    whens = []
    for s in sorted(c.slots, key=lambda x: (x.weekday, x.hh, x.mm)):
        d = "一二三四五六日"[s.weekday]
        extra = f" 每{s.interval}周" if s.interval > 1 else ""
        whens.append(f"周{d} {s.hh:02d}:{s.mm:02d}{extra}")
    return {"name": c.name, "want": want, "state": state,
            "when": " · ".join(sorted(set(whens))) or "（没说时间）",
            "events": c.events}


def import_card_height(rows) -> float:
    """导入确认卡的高度 —— **与 `_make_import_card` 的排版循环逐项对应**。

    ⚠️⚠️ **必须留出底部按钮行**（2026-09-29 修的）：`_make_import_card` 在行循环
       结束后把「新建这些课」/「取消」画在 `y = CARD_PAD`，而循环推导出的**最后
       一行 y 也正好是 `CARD_PAD`** → 最后一门课那行**与按钮叠在一起**。
       对照 `card_height`：有按钮时它额外加了 `CARD_GAP_V + BTN_H`。
    """
    return (CARD_PAD + IMPORT_HEAD + max(len(rows or []), 1) * IMPORT_ROW
            + CARD_GAP_V + BTN_H + CARD_PAD)


def _make_import_card(rows, *, width, warn, on_confirm, on_cancel, targets=None):
    """导入确认卡。返回 `(视图, targets)`。**确认之前一个字节都不落盘。**

    ⚠️ 回来的 target 必须由调用方持有（`setTarget_` 是**弱引用**）。
    """
    from AppKit import NSColor, NSFont, NSView, NSMakeRect

    h = import_card_height(rows)
    inner_w = width - 2 * CARD_PAD
    view = NSView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, width, h))
    view.setWantsLayer_(True)
    view.layer().setCornerRadius_(CARD_RADIUS)
    view.layer().setBorderWidth_(HAIRLINE)
    white = NSColor.whiteColor()
    view.layer().setBorderColor_(white.colorWithAlphaComponent_(CARD_LINE_A).CGColor())
    view.layer().setBackgroundColor_(white.colorWithAlphaComponent_(CARD_FILL_A).CGColor())
    targets = targets if targets is not None else []

    def _btn(text, x, y, w, action, primary=False):
        b = panel.make_button(NSMakeRect(x, y, w, BTN_H))
        (panel.style_primary if primary else panel.style_secondary)(b, text, size=12.0)
        t = _target(action)
        b.setTarget_(t)                                  # ⚠️ 弱引用 —— 靠 targets 留
        b.setAction_("act:")
        targets.append(t)
        view.addSubview_(b)

    y = h - CARD_PAD
    y -= IMPORT_HEAD
    n_new = sum(1 for r in rows or [] if r["state"] == "new")
    view.addSubview_(panel.make_label(
        f"认出了 {len(rows or [])} 门课 —— 新建其中 {n_new} 门？",
        NSMakeRect(CARD_PAD, y, inner_w, IMPORT_HEAD - 4.0), 12.0, truncate=True))
    for r in rows or [None]:
        y -= IMPORT_ROW
        if r is None:
            view.addSubview_(panel.make_label(
                "这份课表里没认出任何课程", NSMakeRect(CARD_PAD, y + 4.0, inner_w, 16.0),
                11.0, alpha=DIM))
            continue
        tag = {"new": "", "exists": "（已有）", "bad": "⚠️ 课号形状不对，跳过"}[r["state"]]
        view.addSubview_(panel.make_label(
            f"{r['want']}{tag}", NSMakeRect(CARD_PAD, y + 4.0, 200.0, 16.0), 11.0,
            alpha=(1.0 if r["state"] == "new" else DIM), truncate=True))
        view.addSubview_(panel.make_label(
            r["when"], NSMakeRect(CARD_PAD + 208.0, y + 4.0, inner_w - 208.0, 16.0),
            11.0, alpha=DIM, truncate=True))
    y = CARD_PAD
    # 主按钮在最右（macOS 惯例；2026-10-13 与收尾卡、课程卡统一）
    _btn("取消", width - CARD_PAD - 200.0, y, 92.0, on_cancel)
    _btn("新建这些课", width - CARD_PAD - 100.0, y, 100.0, on_confirm, primary=True)
    if warn:
        view.addSubview_(panel.make_label(
            "；".join(warn)[:120], NSMakeRect(CARD_PAD, y + 4.0, inner_w - 216.0, 16.0),
            10.0, alpha=DIM, truncate=True))
    return view, targets


def batch_card_height(verdicts) -> float:
    """映射卡高度 —— **按内容累加推导**，与 `_make_batch_card` 的排版循环成对。

    ⚠️ 同样别抄一个固定值：行数是**拖进来几份**决定的，写死就会溢出（且不报错）。
    ⚠️ 与 `card_height` 一样：`batch_card_height([])` 恰好是"只有标题 + 上下内边距"，
       那条不是锁；真锁在 `tests/test_panel.py` 的「没有子视图掉出卡片底部」。
    """
    hit, left = split_verdicts(verdicts)
    # ⚠️ 每一项都必须与 `_make_batch_card` 的排版循环**逐项对应** —— 包括
    #    「`hit` 为空时**不画**那个组标题」这一条。不对应的症状是**高度算多一截
    #    而循环没画**（或反过来），卡片会空一截或把内容挤出去，都**不报错**。
    h = CARD_PAD
    if hit:
        h += BATCH_HEAD + len(hit) * BATCH_ROW
    if left:
        h += BATCH_SEP + BATCH_HEAD + len(left) * BATCH_ROW
    return h + CARD_PAD


def progress_text(stage: str, done: int, total: int) -> str:
    """进度文案。stage 是 `prep` 给的机器名，这里只做**显示**。

    ⚠️ **表只有一份，在 `prep.STAGE_NAME`。** 原来这里自己抄了一张，于是它漂了：
       `append` 文案不一致、`notes` 成了**死键**、而 `build` 落到 `names.get` 的兜底
       → **把英文原名显示给用户**（本仓库明令的「一条纪律两处定义」，`SCRIM_ALPHA` 同款）。
    ⚠️ 不认识 stage 也不要显示空白 —— 宁可显示原名，也别让人以为卡住了。
    """
    try:
        import prep as prep_mod
        names = prep_mod.STAGE_NAME
    except Exception:                                     # noqa: BLE001
        names = {}
    label = names.get(stage, stage)
    return f"{label} {done}/{total}…" if total > 0 else f"{label}…"


def summarize(res) -> str:
    """跑完一行话。**计数必须和实际相符**（Anki / LingQ 都因计数撒谎失去信任，§2.5 C）。"""
    if getattr(res, "aborted", False):
        return "没跑完"
    parts = [f"加了 {len(getattr(res, 'added', []) or [])} 个词"]
    na = getattr(res, "not_added", None)
    if na:
        parts.append(f"另有 {len(na)} 个没加")
    sk = getattr(res, "skipped_existing", None)
    if sk:
        parts.append(f"{len(sk) if not isinstance(sk, int) else sk} 个已在表里")
    if getattr(res, "notes_added", None):
        parts.append(f"释义 +{res.notes_added}")
    return "，".join(parts)


# ══════════════════════════════════════════════════════════════════════
# AppKit
# ══════════════════════════════════════════════════════════════════════
def _flipped_doc_class():
    """文档视图必须**翻转**（y=0 在顶部），否则卡片从下往上堆。"""
    from AppKit import NSView
    return objc_own.own("EntryDoc", NSView, {"isFlipped": lambda self: True})


def _button_class():
    """按钮目标。**动作挂在实例上，不挂类上。**

    ⚠️⚠️ **别把回调写进 `objc_own.own()` 的 namespace。** 它按 key 缓存类 ——
    第二次调用拿回的是**同一个类**，于是那个闭包仍是第一次建卡时的那个，
    结果是**每张卡的按钮都触发第一张卡的动作**（今天 5 门课，点哪张都进同一门）。
    仓库既有写法是挂在实例上：`v._cb = fn` + `getattr(self, "_cb")`（见 `panel.py`）。
    """
    from AppKit import NSObject

    def act(self, _sender):
        fn = getattr(self, "_fn", None)
        if fn is None:
            return
        try:
            fn()
        except Exception as e:                            # noqa: BLE001
            # ⚠️⚠️ **AppKit 会吞掉 action 里的异常** —— 症状是「点了没反应」，
            #     和「按钮根本没接上」一模一样，而且**单元测试全绿也照样发生**
            #     （它们测的是被调用的那个函数，不是接线）。
            #     2026-09-26 实测踩到：`_make_card` 调 `on_delete(t)` 只传了词，
            #     而 `do_delete(course, term)` 要两个 → `TypeError` 被吞 →
            #     **点「删」静默无效**。端到端点一下才发现。
            #     → 所以这条路径**出声**，代价只是出错时多打一行。
            import traceback
            print(f"[entry_panel] 按钮动作出错（点了不会有反应）："
                  f"{type(e).__name__}: {e}", flush=True)
            if os.environ.get("CLASSLIVE_DEBUG"):
                traceback.print_exc()

    return objc_own.own("EntryBtn", NSObject, {"act_": act})


def _target(fn):
    """把一个 Python 回调包成能塞给 `setTarget_` 的对象。

    ⚠️ **调用方必须留住它** —— `setTarget_` 是**弱引用**，被 GC 掉就静默不响应。
    所以返回的对象由卡片自己存在 `_targets` 里。
    """
    t = _button_class().alloc().init()
    t._fn = fn
    return t


def _sever(card) -> None:
    """断掉一张卡片上那几条 Python 引用（`do_close` 的清环用）。**每条各自 try。**

    ⚠️⚠️ **容错在这里是必需的，而且必须是「每条各自」的。** 2026-09-28 实测抓到：
       `doc` 里的卡片**不全是 Python 子类** —— 零课程的空状态卡、搜索结果卡、
       批量映射卡都是**裸 `NSView`**（`NSView.alloc().initWithFrame_(…)`），
       而裸 ObjC 对象**不接受任意 Python 属性**：
           `_targets = []` → `AttributeError: 'NSView' object has no attribute '_targets'`
       原来这四条摆在**同一个 `try`** 里，于是**一张裸视图就把后面全部跳过**：
       断环、清 `S["batch"]`/`S["search"]`、`win.setContentView_(None)` 一条都不做，
       而异常被那句 `except Exception: pass` 吞掉 —— **什么都不报**。

       两个症状（都不是"少做一点"，是坏掉）：
       1. **每开/关一次泄漏一整个面板** —— 正是这段代码当初存在的理由；
          `win._entry_targets` 没断 → target → `do_close` 闭包 → `win`，环还在。
       2. **关掉再打开还停在上次的批量/搜索/新增模式**（`S` 是模块级的）。

       ⚠️ 触发它的路径正是「**零课程首次打开 → 关窗**」—— 新用户走的第一条路。
       判据在 `tests/test_entry_panel.py` ⑬（`S["add"]` 是这整段清理的哨兵）。
       📌 这个形状**有成文依据**：PEP 8 反对裸 `except:`，ruff 干脆把它设成 lint 规则
       （`S110 try-except-pass`）。这里不是「要容错就随便吞」，是**每条各自 try**。

    ⚠️ 为什么除了 `_targets` 还要断那三个落点回调：**它们是另一条环** ——
       卡片 → `_on_drop` → `run_prep` → `set_status` → 状态标签 → `ve` → 子树 → 卡片。
       那一圈**不含 `win`**（所以窗口能回收），但它自己是个**孤岛**，
       `gc` 收不回（实测：只 `setContentView_(None)` 时 3 轮后仍有 16 个 DropTarget）。
    """
    for attr, val in (("_targets", []), ("_on_enter", None),
                      ("_on_drop", None), ("_on_exit", None), ("_on_click", None)):
        try:
            setattr(card, attr, val)
        except Exception:                                     # noqa: BLE001
            pass                                              # 裸视图：本来就没有这些


def _scroll_undo_into_view(doc, course) -> bool:
    """把 `course` 那张卡的「撤销」行滚进视野。返回是否真滚了。

    ⚠️ **HIG › Undo and redo 逐字要求 `Show the results of an undo or redo.`** ——
       不滚的话，`kept_added` 有 20 条时「撤销」落在**视口之外**，用户
       **以为没生效、反复撤**（`PLAN-entry-panel §8.1 #7` 点名的那条）。
    ⚠️ 目标是**那一行可见**，不是"滚到底"：撤销行下面还有失败/没加那些行、以及
       卡片底部的按钮区 —— 滚到底会把按钮顶出视野。
    ⚠️ 坐标换算交给 AppKit（`convertRect_toView_`）：**卡片自身是非翻转的**（内容从
       卡片顶往下排），而**文档视图是翻转的**（`EntryDoc.isFlipped`）—— 手算这个
       必然错，别自己加加减减。
    """
    for card in doc.subviews():
        if getattr(card, "_course", None) != course:
            continue
        lbl = getattr(card, "_undo_lbl", None)
        if lbl is None:
            return False
        try:
            doc.scrollRectToVisible_(lbl.convertRect_toView_(lbl.bounds(), doc))
            return True
        except Exception as e:                            # noqa: BLE001
            # 滚不动不影响"删除已经生效"这件事 —— 说一句就够，别把它变成失败
            print(f"⚠ 滚到「撤销」行失败({type(e).__name__}: {str(e)[:50]})；"
                  f"删除本身已生效", flush=True)
            return False
    return False


def entrance_timeline(n: int) -> list[tuple[float, float]]:
    """课卡错位入场的 `(延迟秒, 起跑位移px)` 表。**纯函数**（A6 的判据, 不碰 AppKit）。

    ⚠️ 位移的**正负**由施加者按宿主视图的翻转方向决定（见 `_stagger_in`）——
       这里只给"每张卡错开多少、离终位多远", 与坐标轴无关。
    """
    return [(i * motion.ENTER_STAGGER_S, CARD_ENTER_DY) for i in range(max(0, int(n)))]


def _stagger_in(views) -> None:
    """课卡列表一次性错位入场（A6, 报告 §5）。

    每张卡: `+CARD_ENTER_DY` px → 0、α 0 → 1, 时长 `motion.STATE_S`,
    相邻错位 `motion.ENTER_STAGGER_S`。⚠️ **一次性, 不循环**; 系统开了
    「减弱动态效果」→ 直接落位（只保证 α1, 不加任何动画）。

    实现用**显式 CAAnimation + `beginTime`** 而不是 `NSAnimationContext` ——
    后者没有 delay 参数, 而"错位"正是这一步的全部内容。
    `fillMode = backwards` 让每张卡在轮到自己之前就停在起点（否则它先以终态
    闪一下再动）。
    """
    views = [v for v in views if v is not None]
    if not views:
        return
    if motion.reduce_motion():
        for v in views:
            try:
                v.setAlphaValue_(1.0)                 # 直接落位: 不位移、不淡入
            except Exception:                         # noqa: BLE001
                pass
        return
    try:
        from Quartz import CABasicAnimation, CACurrentMediaTime, kCAFillModeBackwards
    except Exception:                                 # noqa: BLE001 拿不到 CA 就直接落位
        return
    t0 = CACurrentMediaTime()
    for i, v in enumerate(views):
        try:
            v.setWantsLayer_(True)
            lay = v.layer()
            if lay is None:
                continue
            # 起点在**下方** 6px。层的 y 轴方向跟着宿主视图的翻转走(AppKit 会把
            # layer.geometryFlipped 与 view.isFlipped 对齐) —— 直接读宿主, 不猜。
            host = v.superview()
            dy = CARD_ENTER_DY if (host is not None and host.isFlipped()) else -CARD_ENTER_DY
            begin = t0 + i * motion.ENTER_STAGGER_S
            for key, frm, to in (("opacity", 0.0, 1.0),
                                 ("transform.translation.y", float(dy), 0.0)):
                a = CABasicAnimation.animationWithKeyPath_(key)
                a.setFromValue_(frm)
                a.setToValue_(to)
                a.setDuration_(motion.STATE_S)
                a.setBeginTime_(begin)
                a.setFillMode_(kCAFillModeBackwards)   # 轮到自己之前停在起点
                a.setTimingFunction_(motion.ca_timing())
                lay.addAnimation_forKey_(a, "enter_" + key)
        except Exception:                              # noqa: BLE001 入场是锦上添花, 坏了不影响功能
            continue


def _make_card(r: courses.Readiness, *, on_start, on_drop_files, width,
               entry=None, on_delete=None, on_undo=None, on_delete_course=None,
               hinted=False, why=None, on_select=None, index=None,
               on_export=None, show_skipped=False, on_toggle_skipped=None,
               start_note=""):
    """一张卡 = 一个落点 + 两行内容（+ 跑过之后的结果列表）。

    `hinted` = **选中的那张**（课表猜的，或用户点过的）：只有它画「开始上课」。
    `why` = 课表为什么猜它 —— 画在**这张卡**的第二行（原来在底栏，离卡太远，2026-10-14）。
    `on_select(course)` = 点没选中的卡 → 选中它（整张卡就是点击目标，卡上不再各挂一颗按钮）。
    `index` = 卡号（1 起）。**只在前 5 张画**，它是数字键选课的可见提示（小号、低对比）。
    `on_export()` = 「导出清单」按钮的动作（`not_added` 非空时才出现）。
    `show_skipped` / `on_toggle_skipped()` = 「已在表里 / 你删过」那组的展开态与开关
    （默认收起；展开后逐条列出）。
    """
    from AppKit import NSColor, NSFont, NSMakeRect

    holder: dict = {}

    def _bg(alpha, *, animate=False):
        """卡片的填充不透明度。**悬停/离开**那两次走 `motion.FEEDBACK_S` 的过渡。

        ⭐ C2（报告 §5）: 原来是**瞬变** —— 与顶栏胶囊的悬停（`overlay._chip_hover`，
        同一个 `motion.FEEDBACK_S`）不一致，而两者是同一个面板上的同一类反馈。
        ⚠️ 构造时那一次（`_bg(CARD_FILL_A)`）**不许动**: 层上还没有值，
        `fade_property` 会从**模型值**起跑，那一次起跑没有意义、还多一次合成。
        """
        v = holder.get("view")
        if v is None:
            return
        try:
            if animate:
                motion.fade_property(v.layer(), "backgroundColor", motion.FEEDBACK_S)
            v.layer().setBackgroundColor_(
                NSColor.whiteColor().colorWithAlphaComponent_(alpha).CGColor())
        except Exception:                              # noqa: BLE001 悬停是锦上添花
            pass

    # ⚠️ 高亮在 `on_enter` / `on_exit` / `on_drop` **三处**都要管：
    #    落点成功时**不会**再收到 `draggingExited:`，只在 exit 里撤会留下一张
    #    永久高亮的卡（见 `panel.make_drop_target` 的说明）。
    def _enter(pb):
        # ⚠️ 判据是 `acceptable()` —— 「面板收不收」的**唯一定义点**（与落点条共用）。
        #    它比"摊平后有能抽的"宽：下游有**两条**（课件走 `prep`、`.ics` 走
        #    `run_import`），少了 `.ics` 那条就会「不高亮却收下了」（2026-09-29 实测）。
        #    更早的错法（原来只看 `bool(panel.file_paths(pb))` → 文件夹、`.txt`
        #    全高亮说"能收"）见 `REVIEW §9.2 #5`。
        #    ⚠️ 拒的时候**也要不高亮**：HIG 逐字要求"收不了时给显式反馈（`circle.slash`）、
        #       **别给高亮**" —— 只改返回值会留下"高亮着但收不了"。
        ok = acceptable(panel.file_paths(pb) or [])
        _bg(HILITE_A if ok else CARD_FILL_A, animate=True)
        return ok

    def _exit():
        _bg(CARD_FILL_A, animate=True)

    def _drop(paths):
        _bg(CARD_FILL_A, animate=True)
        return on_drop_files(r.course, paths)

    view = panel.make_drop_target(_enter, _drop, _exit)
    holder["view"] = view
    # ⚠️ 高度用 `card_height(entry)`，**不是 `CARD_H`** —— 有结果列表的卡会更高。
    ch = card_height(entry, show_skipped=show_skipped)
    view.setFrame_(NSMakeRect(0.0, 0.0, width, ch))
    view._course = r.course
    view._tag = r.course
    view._targets = []

    view.setWantsLayer_(True)
    view.layer().setCornerRadius_(CARD_RADIUS)
    view.layer().setBorderWidth_(HAIRLINE)
    view.layer().setBorderColor_(
        NSColor.whiteColor().colorWithAlphaComponent_(CARD_LINE_A).CGColor())
    _bg(CARD_FILL_A)
    if hinted and on_start is not None:
        # 选中态不只靠那颗按钮认：描边亮一档（零色相，`PLAN-entry-panel §0.5.1`）
        view.layer().setBorderColor_(
            NSColor.whiteColor().colorWithAlphaComponent_(SEL_LINE_A).CGColor())

    # 卡片内容右侧让出滚动条命中带；卡片背景仍铺满，视觉上少一条“按钮贴边”。
    inner_w = width - 2 * CARD_PAD - SCROLLER_GUTTER

    # ── 按钮：右对齐，垂直居中在标题那两行旁边（不占自己的一行）──────────
    # ⚠️ 「开始上课」**只在调用方能兑现时才建**。
    #    `on_start is None` = 这个面板是**上课中**从菜单栏打开的，那时再「开始一节课」
    #    没有意义、而且有害（会去写 `.course` 并试着再起一份录音）。
    #    同 `prep.prepare` 的 `chat=None` / `build_fn=None`：**能兑现才给，不给就不画**。
    acts: list = []                                   # (标题, 宽, 动作)，从左到右
    if on_start is not None:
        # ⭐ **预选的那张卡，按钮标题自己说清楚**（作者 2026-09-29 的 ③）。
        #    `[一手]` Microsoft HAX G11 逐字：「**Make clear why the system did what it
        #    did**」—— 不说清楚的话，"为什么这张排第一"对用户就是猜的，
        #    而认错课的代价是**整节课术语表全错**。
        # ⭐ 2026-10-14 改成「选中 → 开始」：原来**每张卡**一颗「开始上课」（7 颗一模一样的胶囊），
        #    外加预选卡上的「不是这门？」+「开始上课 · 就是这门」。现在一屏只有**一颗**，挂在
        #    选中的那张上；纠错（HAX G9「efficient correction」）= 直接点别的卡，一下就换过去。
        #    理由从按钮文案挪到卡片第二行（HAX G11「make clear why」—— 离它说的那张卡最近）。
        #    ⚠️ 开课是重操作（立刻开录），所以「点卡片」只选中、**不**开课。
        if hinted and start_note:
            # ⭐ 3.11.6：开课前**正在自动装新版本**时，那颗主按钮换成不可点的状态行
            #    —— 「正在更新到 X…」。`action=None` = 只画不接（`mk` 里据此 `setEnabled_(False)`）。
            acts.append((start_note, 150.0, None))
        elif hinted:
            acts.append(("开始上课", 92.0, lambda: on_start(r.course)))
        elif on_select is not None:
            view._on_click = lambda: on_select(r.course)
    # ⚠️ 原来这里还有一个「选择文件…」（单课加课件）。2026-09-28 删掉 ——
    #    作者说「卡片看着太繁杂」。能力没丢：拖到卡上 = 加到那门课；不想拖 → 底部统一入口。
    acts_w = sum(w for _t, w, _a in acts) + 8.0 * max(len(acts) - 1, 0)
    num_w = NUM_W if (index is not None and 1 <= index <= DIGIT_SLOTS) else 0.0
    text_w = inner_w - num_w - (acts_w + 12.0 if acts else 0.0)

    # ⚠️⚠️ **从上往下排。** 卡片是**非翻转**坐标（y 向上），所以「往下」= y **递减**。
    #    第一版让结果块从卡片底部往上长 —— 于是**列表是倒的**（最后加的排最上面），
    #    而且**头部跑到了列表下面**（2026-09-26 跑第一遍看出来的）。
    #    → 凡是「按阅读顺序排」的内容块，一律从顶部往下算，别从底部往上堆。
    y = ch - CARD_PAD
    y -= L1_H
    # ⚠️ 两行都 `truncate=True`：按钮占走右边之后，长课名不截就会折行、第二行被静默吃掉。
    if num_w:
        # 数字键的可见提示：小号、低对比。**不抢标题的阅读顺序** ——
        # 它只是「按 1–5 也能选」的提示，选中状态仍由描边和主按钮表达。
        view.addSubview_(panel.make_label(
            str(index), NSMakeRect(CARD_PAD, y, NUM_W, L1_H), 10.0, alpha=0.32))
    _t = panel.make_label(
        card_title(r), NSMakeRect(CARD_PAD + num_w, y, text_w, L1_H), 13.0, bold=True,
        truncate=True)
    _style_title(_t, r.course)
    view.addSubview_(_t)
    y -= (L2_H + 2.0)
    view.addSubview_(panel.make_label(
        (f"{why} · " if (hinted and why) else "") + readiness_line(r),
        NSMakeRect(CARD_PAD, y, text_w, L2_H), 11.0, alpha=DIM,
        truncate=True))

    # 按钮的竖直中心 = 文字块（标题 + 准备度）的中心。⚠️ 与上面两行同一组常数推出。
    def mk(title, x, action, y=CARD_PAD, w=92.0, h=BTN_H):
        b = panel.make_button(NSMakeRect(x, y, w, h))
        # ⭐ 一屏只有**一颗**主按钮：选中那张卡的「开始上课」（2026-10-13 设计评审：
        #    原来五张卡十几颗按钮一样重，眼睛找不到起点）。其余一律次要胶囊 —— 与收尾卡 /
        #    功能介绍卡同一套（`panel.style_primary` / `style_secondary`）。
        if hinted and title.startswith("开始上课"):
            panel.style_primary(b, title, size=12.0)
        else:
            panel.style_secondary(b, title, size=12.0)
        if action is None:
            # 「正在更新到 X…」这类**状态按钮**：只画不接。⚠️ 不设 action 就是不可点，
            # 但还得说清楚为什么点不动 —— 灰掉 + tooltip。
            b.setEnabled_(False)
            b.setToolTip_("更新装完面板会自己重开")
            return b
        t = _target(action)
        b.setTarget_(t)                                 # ⚠️ 弱引用 —— 靠 _targets 留住
        b.setAction_("act:")
        view._targets.append(t)
        return b

    btn_y = ch - CARD_PAD - (L1_H + L2_H + 2.0) / 2.0 - BTN_H / 2.0
    x = width - CARD_PAD - SCROLLER_GUTTER - acts_w
    for title, w, action in acts:
        view.addSubview_(mk(title, x, action, y=btn_y, w=w))
        x += w + 8.0

    # ── 结果列表（plan §3.6）────────────────────────────────────────
    # ⚠️ **就在卡片里，不是一个弹窗** —— 这是相对「一个文件夹」的真优势，
    #    也是调研里那条真空（没有一个产品把「导入结果 + 回头删」做进主界面）。
    if entry is not None:
        y -= CARD_GAP_V
        y -= RESULT_LEAD
        # ⭐ 「导出清单」（`PLAN-entry-panel §3.6` 那格 ⬜）：摆在**结果头那一行**的右侧 ——
        #    它属于「没加」这一组，贴在头行上比另占一整行更近；也省掉一次高度记账。
        #    ⚠️ 只在**真有没加的词**时才建：空清单按钮是在请用户导出一个空文件。
        _na = entry.get("not_added") or []
        _exp_w = 84.0 if (_na and on_export is not None) else 0.0
        view.addSubview_(panel.make_label(
            result_header(entry),
            NSMakeRect(CARD_PAD, y + 6.0,
                       inner_w - (_exp_w + 10.0 if _exp_w else 0.0),
                       RESULT_LEAD - 6.0), 11.0, alpha=DIM, truncate=True))
        if _exp_w:
            view.addSubview_(mk("导出清单", width - CARD_PAD - SCROLLER_GUTTER - _exp_w,
                                on_export, y=y + 3.0, w=_exp_w,
                                h=RESULT_LEAD - 8.0))
        # 「没跑完」的人话紧跟头部 —— **它是那一屏的头版**（读序上不该被埋在最后）。
        # ⚠️ 与 `card_height` 的项数**成对**，见那里的注。
        if entry.get("aborted"):
            y -= RESULT_ROW
            view.addSubview_(panel.make_label(
                abort_msg(entry["aborted"]),
                NSMakeRect(CARD_PAD, y + 3.0, inner_w, 16.0), 11.0, alpha=DIM,
                truncate=True))
        for t in kept_added(entry):
            y -= RESULT_ROW
            view.addSubview_(panel.make_label(
                t, NSMakeRect(CARD_PAD, y + 3.0, inner_w - 52.0, 16.0), 12.0,
                truncate=True))               # ⚠️ 长词条名会被静默换行吃掉第二行
            # ⚠️ 「删」**不做确认框**（HIG › Alerts 逐字：「Avoid displaying alerts for
            #    common, undoable actions, even when they're destructive」；理由是同一条
            #    「A confirmation on an obvious action teaches people to dismiss
            #    confirmations reflexively」）—— 改成**撤销**，见下面那一段。
            view.addSubview_(mk("删", width - CARD_PAD - SCROLLER_GUTTER - 44.0,
                                (lambda t=t: on_delete(t)) if on_delete else (lambda: None),
                                y=y + 1.0, w=44.0, h=RESULT_ROW - 6.0))
        undo = entry.get("undo")
        if undo:
            y -= RESULT_ROW
            _undo_lbl = panel.make_label(
                f"已删除 {undo.get('text', '')}",
                NSMakeRect(CARD_PAD, y + 3.0, inner_w - 76.0, 16.0), 11.0, alpha=DIM,
                truncate=True)
            view.addSubview_(_undo_lbl)
            # ⚠️ **存下来**：删完之后要把它滚进视野 —— 见 `_scroll_undo_into_view`。
            #    只留最近一次删除的撤销（一层），所以一个卡片一个引用就够。
            view._undo_lbl = _undo_lbl
            view.addSubview_(mk("撤销", width - CARD_PAD - SCROLLER_GUTTER - 68.0,
                                on_undo or (lambda: None),
                                y=y + 1.0, w=68.0, h=RESULT_ROW - 6.0))
        # ⚠️ 下面两组**没有按钮**（它们不是可操作项，是要看的信息），所以能用满 `inner_w`。
        # ⚠️ 都传 `truncate=True` —— 不传的话默认是 `wraps=True`，超长文本会被**静默换行
        #    吃掉第二行**（`panel.make_label` 的 docstring 记了这条实测）。
        for fr in (entry.get("failed") or []):
            y -= RESULT_ROW
            view.addSubview_(panel.make_label(
                failure_text(fr),
                NSMakeRect(CARD_PAD, y + 3.0, inner_w, 16.0), 11.0, alpha=DIM,
                truncate=True))
        for t in (entry.get("not_added") or []):
            y -= RESULT_ROW
            view.addSubview_(panel.make_label(
                t, NSMakeRect(CARD_PAD, y + 3.0, inner_w, 16.0), 12.0,
                truncate=True))
        # ⭐ 「已在表里 / 你删过」那组（`PLAN-entry-panel §3.6`）：从「只给计数」改成
        #    **默认收起、点开看列表**。⚠️ 收起态也占一行（那是入口），所以
        #    `card_height` 里 1 + (展开时 len) 与这里逐项对应。
        _sk = skipped_terms(entry)
        if _sk:
            y -= RESULT_ROW
            view.addSubview_(panel.make_label(
                ("▾ " if show_skipped else "▸ ") + f"已在表里 / 你删过 {len(_sk)} 个",
                NSMakeRect(CARD_PAD, y + 3.0, inner_w - 64.0, 16.0), 11.0, alpha=DIM,
                truncate=True))
            view.addSubview_(mk("收起" if show_skipped else "展开",
                                width - CARD_PAD - SCROLLER_GUTTER - 56.0,
                                on_toggle_skipped or (lambda: None),
                                y=y + 1.0, w=56.0, h=RESULT_ROW - 6.0))
        if show_skipped:
            for t in _sk:
                y -= RESULT_ROW
                view.addSubview_(panel.make_label(
                    t, NSMakeRect(CARD_PAD, y + 3.0, inner_w, 16.0), 12.0,
                    truncate=True))
        # 排完之后 y 应当**恰好**等于 `CARD_PAD + BTN_H`（`card_height` 的算式保证）。
        # 对不上就是算式与坐标漂了 —— 那正是 `tests/test_panel.py` 第 ⑥ 组在量的东西。

    # ── 右键菜单：删除课程（2026-09-28）──────────────────────────────
    # ⭐ 为什么是右键：`[一手]` HIG › Context menus 现行版逐字 ——「A context menu provides
    #    access to functionality that's directly related to an item, **without cluttering
    #    the interface**」。作者刚因为"看得太繁杂"删掉卡上那个「选择文件…」，
    #    不能再往卡上加常驻按钮。**右键零视觉重量。**
    # ⚠️⚠️ **用 `setMenu_()`，别想给视图类加 `menuForEvent_`。** 卡片的类是
    #    `panel.make_drop_target` 里 `objc_own.own("DropTarget", …)` 建的那个，而
    #    `objc_own.own` **按 key 缓存类**：第二次调用拿回同一个类、**新 namespace 被丢弃**
    #    （`make_drop_target` 注释里记着这条）。所以"从这边加个方法"是**静默无效**的。
    #    `setMenu_` 不需要子类化。2026-09-28 实测：面板**没被激活**时真右键也能到达视图
    #    （`menuForEvent_` 被调用，事件类型 3）。
    # ⚠️ `NSMenuItem` 的 target 也是**弱引用**（同 `NSButton.setTarget_`）→ 必须挂进
    #    `view._targets`。漏了就是「点菜单项静默没反应」，而 AppKit 不报错。
    #    `do_close` 的 `_sever` 会把它一起断掉（否则又是一条环）。
    # ⚠️⚠️ **`_target(…)` 的返回值必须在同一条语句里就绑到变量上。**
    #    2026-09-28 实测踩到：本来写的是
    #        `_mi.setTarget_(_target(lambda: …))`  +  下一句 `view._targets.append(_mi.target())`
    #    —— 那个临时对象**语句一结束就被回收**（`setTarget_` 不持有它），于是下一句
    #    拿到的是 `None`，`_targets` 里存的也是 `None`：菜单项**没有 target** →
    #    菜单**变灰点不动**（`autoenablesItems` 默认开，它沿响应链找能响应 `act:` 的，
    #    找不到就禁用）。**而所有单测全绿** —— 它们测的是函数，不是接线。
    #    可复现的判据：`item.target() is None`（`tests/test_entry_panel.py` ⑬ 钉了这条）。
    if on_delete_course is not None:
        from AppKit import NSMenu, NSMenuItem
        _mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "删除课程…", "act:", "")
        _del_t = _target(lambda: on_delete_course(r.course))
        _mi.setTarget_(_del_t)
        view._targets.append(_del_t)
        _menu = NSMenu.alloc().init()
        _menu.addItem_(_mi)
        view.setMenu_(_menu)

    return view


# ── 首页「格子」稿（2026-11-18 Owen 定「1 · 格子」；原型 `classlive-web-spike` `/home4`）──────
# ⭐ 三条从原型带过来的规矩：
#    ① **格子顺序永不因为猜测而变**（数字键 = 位置；NN/g 空间记忆：建议另放一处，原位照旧）；
#    ② 顶部那块「现在该上」**只在强证据**（课表 now / soon）时出现；弱证据（上次那门）只在原格亮一档；
#    ③ 一屏只有**一块实心白**：顶部块里的「开始上课」。其余全靠白的不同透明度分层。
CELL_H = 84.0          # 一格：课号 / 课名 / 一条事实，三行（原型 84px）
CELL_PX, CELL_PY = 16.0, 12.0
SHEET_RADIUS = 12.0
SHEET_FILL_A = 0.035   # 整张表一块底，格与格之间只有发丝线 —— 不是 N 张一模一样的圆角卡
SHEET_LINE_A = 0.07
CELL_HOT_A = 0.06      # 选中 / 课表那门 / 上次那门
CELL_DROP_A = 0.10     # 拖拽悬停
FEAT_H = 76.0
FEAT_FILL_A = 0.07
FEAT_BTN_W, FEAT_BTN_H = 96.0, 32.0
HOME_GAP = 12.0
GUIDE_H = 64.0
KEY_A = 0.22           # 数字键提示：在，但不抢
CELL_DROP_TEXT = "松手，加到这门课"


def home_body_height(n: int, *, feat: bool, guide: bool) -> float:
    """首页卡片区的**自然**高度（不含课后结果卡）：顶部块 + 引导块 + ⌈n/2⌉ 行格子。

    ⚠️ 与 `refresh()` 里的排版**同一组常数**（`card_height` 那条纪律）。
    """
    rows = max(0, int(n)) // 2 + 1          # 末尾永远有一格「＋ 新增课程」
    h = rows * CELL_H
    if feat:
        h += FEAT_H + HOME_GAP
    if guide:
        h += GUIDE_H + HOME_GAP
    return h


def tile_sub(tile, *, selected: bool, picked: bool, can_start: bool,
             start_note: str = "") -> tuple[str, bool]:
    """格子第三行：`(文字, 是否提亮)`。**一格只说一件事。**

    选中且能开课 → 说下一步怎么做（再点一下 / 回车）；否则给一条事实：
    下次课（有课表）→ 上次上过（没课表）→ 空。
    """
    if selected and can_start:
        if start_note:
            return start_note, True
        if picked:
            return "再点一下开始上课", True
        if tile.mark == "last":
            return "上次上的这门，回车继续", True
    fact = tile.next_slot or (f"{tile.last_text}上过" if tile.last_text else "")
    return fact, bool(selected or tile.mark)


def _layer_fill(view, alpha, *, radius=0.0, animate=False):
    """白 × alpha 的底色（可选圆角）。悬停 / 拖拽的变化走 `motion.FEEDBACK_S`（同课卡 `_bg`）。"""
    from AppKit import NSColor
    try:
        view.setWantsLayer_(True)
        lay = view.layer()
        if radius:
            lay.setCornerRadius_(radius)
        if animate:
            motion.fade_property(lay, "backgroundColor", motion.FEEDBACK_S)
        lay.setBackgroundColor_(NSColor.whiteColor().colorWithAlphaComponent_(alpha).CGColor())
    except Exception:                                  # noqa: BLE001 底色是锦上添花
        pass


def _attach_delete_menu(view, course, on_delete_course):
    """右键「删除课程…」—— 同 `_make_card` 那段（⚠️ target 弱引用，必须挂进 `view._targets`）。"""
    if on_delete_course is None:
        return
    from AppKit import NSMenu, NSMenuItem
    _mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("删除课程…", "act:", "")
    _t = _target(lambda: on_delete_course(course))
    _mi.setTarget_(_t)
    view._targets.append(_t)
    _menu = NSMenu.alloc().init()
    _menu.addItem_(_mi)
    view.setMenu_(_menu)


def _make_cell(tile, *, width, sub, strong, hot, on_click, on_drop_files,
               show_key=True, on_delete_course=None, add_cell=False):
    """一个格子 = 一个落点 + 三行字。点击走 `view._on_click`（`panel.make_drop_target` 的 mouseDown）。

    `add_cell=True` = 奇数门课时补齐的那一格「＋ 新增课程」（不是落点）。
    """
    from AppKit import NSMakeRect
    base_a = CELL_HOT_A if hot else 0.0
    holder: dict = {}

    def _enter(pb):
        ok = acceptable(panel.file_paths(pb) or [])
        _layer_fill(holder["view"], CELL_DROP_A if ok else base_a, animate=True)
        if ok and holder.get("sub") is not None:
            holder["sub"].setStringValue_(CELL_DROP_TEXT)
        return ok

    def _exit():
        _layer_fill(holder["view"], base_a, animate=True)
        if holder.get("sub") is not None:
            holder["sub"].setStringValue_(sub)

    def _drop(paths):
        _exit()
        return on_drop_files(tile.code, paths)

    if add_cell:
        view = panel.make_drop_target(lambda pb: False, lambda paths: False)
    else:
        view = panel.make_drop_target(_enter, _drop, _exit)
    holder["view"] = view
    view.setFrame_(NSMakeRect(0.0, 0.0, width, CELL_H))
    view._course = "" if add_cell else tile.code
    view._tag = view._course
    view._targets = []
    _layer_fill(view, base_a)
    if on_click is not None:
        view._on_click = on_click
    inner = width - 2 * CELL_PX
    top = CELL_H - CELL_PY
    if add_cell:
        view.addSubview_(panel.make_label(
            ADD_TITLE, NSMakeRect(CELL_PX, top - L1_H, inner, L1_H), 13.0,
            alpha=uitokens.TEXT_3, truncate=True))
        return view
    key_w = 16.0 if show_key else 0.0
    _t = panel.make_label(tile.code, NSMakeRect(CELL_PX, top - L1_H, inner - key_w, L1_H),
                          13.0, bold=True, truncate=True)
    view.addSubview_(_t)
    if show_key and tile.key is not None:
        _k = panel.make_label(str(tile.key), NSMakeRect(width - CELL_PX - key_w, top - L1_H,
                                                        key_w, L1_H), 11.0, alpha=KEY_A)
        try:
            _k.setAlignment_(2)                        # NSTextAlignmentRight
        except Exception:                              # noqa: BLE001
            pass
        view.addSubview_(_k)
    title = _CJK_PARENS.sub(lambda m: f"（{m[1].strip()}）", tile.title or "")
    if title.startswith(tile.code):
        title = title[len(tile.code):].strip()
    view.addSubview_(panel.make_label(
        title, NSMakeRect(CELL_PX, top - L1_H - 2.0 - L2_H, inner, L2_H), 12.0,
        alpha=uitokens.TEXT_2, truncate=True))
    _s = panel.make_label(sub, NSMakeRect(CELL_PX, CELL_PY - 2.0, inner, L2_H), 11.0,
                          alpha=uitokens.TEXT_2 if strong else uitokens.TEXT_3, truncate=True)
    holder["sub"] = _s
    view.addSubview_(_s)
    _attach_delete_menu(view, tile.code, on_delete_course)
    return view


def _make_sheet(cells, *, width):
    """两列格子拼成**一整张表**：一块底、圆角在外框、格间 0.5pt 发丝线。返回 `NSView`（未翻转）。"""
    from AppKit import NSMakeRect, NSView
    n_rows = max(1, (len(cells) + 1) // 2)
    h = n_rows * CELL_H
    col_w = width / 2.0
    sheet = NSView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, width, h))
    _layer_fill(sheet, SHEET_FILL_A, radius=SHEET_RADIUS)
    try:
        sheet.layer().setMasksToBounds_(True)
        # ⭐ 外沿一圈与格间同色的发丝线（2026-11-18）：表的边靠线定住，不靠背景透出来的明暗。
        from AppKit import NSColor
        sheet.layer().setBorderWidth_(HAIRLINE)
        sheet.layer().setBorderColor_(
            NSColor.whiteColor().colorWithAlphaComponent_(SHEET_LINE_A).CGColor())
    except Exception:                                  # noqa: BLE001
        pass
    for i, c in enumerate(cells):
        row, col = divmod(i, 2)
        c.setFrame_(NSMakeRect(col * col_w, h - (row + 1) * CELL_H, col_w, CELL_H))
        sheet.addSubview_(c)
    lines = [NSMakeRect(col_w - HAIRLINE / 2.0, 0.0, HAIRLINE, h)]
    lines += [NSMakeRect(0.0, h - r * CELL_H - HAIRLINE / 2.0, width, HAIRLINE)
              for r in range(1, n_rows)]
    for rect in lines:
        ln = NSView.alloc().initWithFrame_(rect)
        _layer_fill(ln, SHEET_LINE_A)
        sheet.addSubview_(ln)
    return sheet


def _make_feat(sug, title, *, width, on_start, start_note, on_drop_files):
    """顶部「现在该上」那块：课号 + 课名 | 相对时间 + 唯一一颗实心白「开始上课」。整块也是落点。"""
    from AppKit import NSMakeRect
    holder: dict = {}

    def _enter(pb):
        ok = acceptable(panel.file_paths(pb) or [])
        _layer_fill(holder["view"], CELL_DROP_A + 0.04 if ok else FEAT_FILL_A, animate=True)
        if ok:
            holder["rel"].setStringValue_(CELL_DROP_TEXT)
        return ok

    def _exit():
        _layer_fill(holder["view"], FEAT_FILL_A, animate=True)
        holder["rel"].setStringValue_(sug.rel)

    def _drop(paths):
        _exit()
        return on_drop_files(sug.code, paths)

    view = panel.make_drop_target(_enter, _drop, _exit)
    holder["view"] = view
    view.setFrame_(NSMakeRect(0.0, 0.0, width, FEAT_H))
    view._course = sug.code
    view._tag = "feat"
    view._targets = []
    _layer_fill(view, FEAT_FILL_A, radius=SHEET_RADIUS)
    pad = 16.0
    btn_w = (150.0 if start_note else FEAT_BTN_W) if on_start is not None else 0.0
    rel_w = 120.0
    text_w = width - 2 * pad - btn_w - rel_w - 24.0
    view.addSubview_(panel.make_label(sug.code, NSMakeRect(pad, FEAT_H - pad - 24.0, text_w, 24.0),
                                      20.0, bold=True, truncate=True))
    t = _CJK_PARENS.sub(lambda m: f"（{m[1].strip()}）", title or "")
    if t.startswith(sug.code):
        t = t[len(sug.code):].strip()
    view.addSubview_(panel.make_label(t, NSMakeRect(pad, pad - 1.0, text_w, L1_H), 13.0,
                                      alpha=uitokens.TEXT_2, truncate=True))
    x_btn = width - pad - btn_w
    rel = panel.make_label(sug.rel, NSMakeRect(x_btn - 12.0 - rel_w, (FEAT_H - L2_H) / 2.0 - 1.0,
                                               rel_w, L2_H), 12.0, alpha=uitokens.TEXT_2,
                           truncate=True)
    try:
        rel.setAlignment_(2)                           # 右对齐，贴着按钮
    except Exception:                                  # noqa: BLE001
        pass
    holder["rel"] = rel
    view.addSubview_(rel)
    if on_start is not None:
        b = panel.make_button(NSMakeRect(x_btn, (FEAT_H - FEAT_BTN_H) / 2.0, btn_w, FEAT_BTN_H))
        if start_note:
            panel.style_secondary(b, start_note, size=12.0)
            b.setEnabled_(False)
            b.setToolTip_("更新装完面板会自己重开")
        else:
            panel.style_primary(b, "开始上课", size=13.0)
            t_ = _target(lambda: on_start(sug.code))
            b.setTarget_(t_)
            b.setAction_("act:")
            view._targets.append(t_)
        view.addSubview_(b)
    return view


def _make_guide(*, width):
    """全新用户（一门课什么都没有）那块引导：一句做什么 + 一句淡的「再拖课表会怎样」。"""
    from AppKit import NSMakeRect, NSView
    v = NSView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, width, GUIDE_H))
    _layer_fill(v, CELL_HOT_A, radius=SHEET_RADIUS)
    pad = 16.0
    v.addSubview_(panel.make_label("先把这学期的课件拖进来，会自动分到各门课。",
                                   NSMakeRect(pad, GUIDE_H / 2.0 + 1.0, width - 2 * pad, L1_H),
                                   13.0, truncate=True))
    v.addSubview_(panel.make_label("再拖一份课表 .ics，到点就会把要上的那门放在最上面。",
                                   NSMakeRect(pad, GUIDE_H / 2.0 - L2_H - 3.0, width - 2 * pad, L2_H), 12.0,
                                   alpha=uitokens.TEXT_3, truncate=True))
    return v


def _icon_button(rect, symbol: str, title: str):
    """标题行的图标按钮（SF Symbol，只画图）。**标题照设**：它是无障碍名，判据也按它找。"""
    from AppKit import NSColor, NSImage
    b = panel.make_button(rect)
    b.setBordered_(False)
    b.setTitle_(title)
    b.setToolTip_(title)
    try:
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, title)
        if img is not None:
            try:
                from AppKit import NSImageSymbolConfiguration
                img = img.imageWithSymbolConfiguration_(
                    NSImageSymbolConfiguration.configurationWithPointSize_weight_(13.0, 0.0))
            except Exception:                          # noqa: BLE001
                pass
            b.setImage_(img)
            b.setImagePosition_(1)                     # NSImageOnly
        b.setContentTintColor_(NSColor.whiteColor().colorWithAlphaComponent_(HEAD_TOOL_A))
    except Exception:                                  # noqa: BLE001 没有 SF Symbols → 退回文字
        pass
    return b


DROP_ALL_TEXT = "松手，自动分到各门课"
DROP_ALL_SUB = "拖到某一门上，就只加给那门"


def _frame_polish(fp) -> None:
    """开课面板的底：比通用磨砂**更实**一档 + 一圈 0.5pt 白描边（2026-11-18 Owen「边框颜色过渡诡异」）。

    ⚠️ 病根：通用 scrim 0.38 压在 HUD 材质上，窗口后面是什么颜色就透出什么 —— 卡片表四周那圈
       边距里，后面终端的亮字 / 暗处被糊成**一块一块的渐变**，读起来像边框在变色。
       → 这一个面板额外压一层黑（`FRAME_EXTRA_SCRIM`），边距读成均匀的一块深色；
       外沿补 0.5pt 白描边（`FRAME_EDGE_A`），窗口轮廓靠线而不是靠背景对比。
    ⚠️ 只改本面板（`panel.SCRIM_ALPHA` 是悬浮窗 / 介绍卡共用的常量，别动）。
    """
    try:
        from AppKit import (NSColor, NSView, NSViewHeightSizable, NSViewWidthSizable)
        glass = fp.glass
        extra = NSView.alloc().initWithFrame_(glass.bounds())
        extra.setWantsLayer_(True)
        extra.layer().setBackgroundColor_(
            NSColor.blackColor().colorWithAlphaComponent_(FRAME_EXTRA_SCRIM).CGColor())
        extra.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        # 紧贴通用 scrim 之上、拖窗层之下（drag 要留在最上面收空白处的点击）
        glass.addSubview_positioned_relativeTo_(extra, -1, fp.drag)   # NSWindowBelow
        for v in (glass, fp.scrim, fp.drag):
            v.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        lay = glass.layer()
        lay.setBorderWidth_(HAIRLINE)
        lay.setBorderColor_(NSColor.whiteColor().colorWithAlphaComponent_(FRAME_EDGE_A).CGColor())
    except Exception:                                          # noqa: BLE001 观感层，失败照常用
        pass


def _apply_resize_masks(fp, root, *, sc, strip, h) -> None:
    """窗口可缩放后各视图怎么跟（2026-11-18）。规则只看**建好时的位置**，不逐个点名：

    · 卡片区 `sc` → 宽高都跟（重排由 `_layout()` 管）；动作条 → 宽跟、贴底；
    · 其余：上半截的（标题行）贴顶、下半截的（状态行）贴底；
      右半边的（搜索框 / 导入 / 关闭 / 后台任务）贴右，左边的贴左；横跨过半宽的跟着变宽。
    """
    try:
        from AppKit import (NSViewHeightSizable, NSViewMaxXMargin, NSViewMaxYMargin,
                            NSViewMinXMargin, NSViewMinYMargin, NSViewWidthSizable)
    except Exception:                                          # noqa: BLE001
        return

    def _rule(v, W, H):
        f = v.frame()
        x, y, w, hh = f.origin.x, f.origin.y, f.size.width, f.size.height
        m = NSViewMinYMargin if (y + hh / 2.0) > H / 2.0 else NSViewMaxYMargin
        if w > W * 0.5:
            m |= NSViewWidthSizable
        elif x + w / 2.0 > W / 2.0:
            m |= NSViewMinXMargin
        else:
            m |= NSViewMaxXMargin
        v.setAutoresizingMask_(m)

    try:
        root.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        W = float(root.bounds().size.width)
        for v in list(root.subviews()):
            if v is sc:
                v.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
            elif v is strip:
                v.setAutoresizingMask_(NSViewWidthSizable | NSViewMaxYMargin)
                sw = float(v.bounds().size.width)
                for c in list(v.subviews()):
                    _rule(c, sw, float(v.bounds().size.height) * 2.0)   # 条内只分左右，竖直贴底
            else:
                _rule(v, W, float(h))
    except Exception:                                          # noqa: BLE001
        pass


def _drop_overlay(view):
    """整窗落点的那层提示（拖到空白处时出现）：深底 + 内缩 8pt 的虚线框 + 居中两行字。

    ⚠️ 是 **CALayer**（挂在整窗落点视图的层上、`zPosition` 顶到最上），**不是视图** ——
       视图会参与拖拽的命中查找，盖在格子上面时拖到格子上的文件就被它截走了。层不参与命中。
    画不出来回 `None`（拖拽照样能收，只是没有这层提示）。
    """
    try:
        from AppKit import NSColor, NSFont
        from Quartz import CALayer, CAShapeLayer, CATextLayer, CGPathCreateWithRoundedRect
        view.setWantsLayer_(True)
        b = view.bounds()
        w, h = float(b.size.width), float(b.size.height)
        scale = 2.0
        try:
            scale = float(view.window().backingScaleFactor()) if view.window() else 2.0
        except Exception:                              # noqa: BLE001
            pass
        ov = CALayer.layer()
        ov.setFrame_(b)
        ov.setZPosition_(1000.0)
        ov.setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.11, 0.93).CGColor())
        dash = CAShapeLayer.layer()
        dash.setFrame_(b)
        dash.setPath_(CGPathCreateWithRoundedRect(((8.0, 8.0), (w - 16.0, h - 16.0)),
                                                  SHEET_RADIUS, SHEET_RADIUS, None))
        dash.setFillColor_(None)
        dash.setStrokeColor_(NSColor.whiteColor().colorWithAlphaComponent_(0.35).CGColor())
        dash.setLineWidth_(1.0)
        dash.setLineDashPattern_([6.0, 4.0])
        ov.addSublayer_(dash)
        for text, size, alpha, dy, weight in ((DROP_ALL_TEXT, 15.0, 1.0, 4.0, 0.3),
                                              (DROP_ALL_SUB, 12.0, 0.55, -22.0, 0.0)):
            t = CATextLayer.layer()
            t.setString_(text)
            t.setFont_(NSFont.systemFontOfSize_weight_(size, weight))
            t.setFontSize_(size)
            t.setForegroundColor_(NSColor.whiteColor().colorWithAlphaComponent_(alpha).CGColor())
            t.setAlignmentMode_("center")
            t.setContentsScale_(scale)
            t.setFrame_(((0.0, h / 2.0 + dy), (w, size + 6.0)))
            ov.addSublayer_(t)
        ov.setHidden_(True)
        view.layer().addSublayer_(ov)
        return ov
    except Exception:                                  # noqa: BLE001
        return None


def _brand_icon(rect):
    """标题前的菠萝（菜单栏同一个模板图，染白）。画不出来 → `None`，标题照常只有字。"""
    try:
        import overlay
        from AppKit import NSColor, NSImageView
        img = overlay._pineapple_icon(pt=rect.size.width, scale=2)
        if img is None:
            return None
        iv = NSImageView.alloc().initWithFrame_(rect)
        img.setTemplate_(True)
        iv.setImage_(img)
        iv.setContentTintColor_(NSColor.whiteColor())
        return iv
    except Exception:                                  # noqa: BLE001
        return None


def _make_batch_card(verdicts, *, width, course_names):
    """待确认的映射表。返回 `(view, rows)`，`rows = [(路径, 选择器), …]`。

    两组：**已认出归属** / **认不出来的**（分隔线 + 降透明度）。

    ⚠️⚠️ **「认不出来的」那组不许预填猜测。** `[论文]` AAAI-22（Bondi et al.）四组
       消息对照实测，逐字：「participants are **significantly less accurate when the
       prediction is shown**」（57.8% vs 60.2%，**p = 0.003**）、「exposing humans to
       **incorrect** predictions of an AI makes them **even more likely to be
       incorrect**」。机制怀疑是 anchoring。
       我们这里"认不出来"的那些**恰恰最可能是模型会猜错的**，所以那一组的选择器
       一律停在「未分类」，理由那列照写原因，**不写"我猜是 X"**。

    ⚠️ 排版一律**从顶部往下**（y 递减，卡片是非翻转坐标）—— 同 `_make_card` 那条；
       反过来堆会让列表倒过来（那次事故的说明在 `_make_card` 里）。
    """
    from AppKit import (NSBox, NSBoxSeparator, NSColor, NSFont, NSPopUpButton,
                        NSView, NSMakeRect)

    hit, left = split_verdicts(verdicts)
    h = batch_card_height(verdicts)
    inner_w = width - 2 * CARD_PAD
    white = NSColor.whiteColor()

    view = NSView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, width, h))
    view.setWantsLayer_(True)
    view.layer().setCornerRadius_(CARD_RADIUS)
    view.layer().setBorderWidth_(HAIRLINE)
    view.layer().setBorderColor_(
        white.colorWithAlphaComponent_(CARD_LINE_A).CGColor())
    view.layer().setBackgroundColor_(
        white.colorWithAlphaComponent_(CARD_FILL_A).CGColor())

    # 三列：文件名 | 理由 | 课号。理由列给足宽度 —— 它是作者复核**唯一的依据**，
    # 挤成 7 个字（等于看不见）就白做了。
    chip_x = CARD_PAD + inner_w - BATCH_CHIP_W
    why_w = 150.0
    why_x = chip_x - 10.0 - why_w
    name_w = max(40.0, why_x - CARD_PAD - 12.0)

    rows: list = []
    y = h - CARD_PAD

    def head(text):
        nonlocal y
        y -= BATCH_HEAD
        view.addSubview_(panel.make_label(
            text, NSMakeRect(CARD_PAD, y, inner_w, BATCH_HEAD - 2.0), 11.0, alpha=DIM))

    def row(v, dim):
        nonlocal y
        y -= BATCH_ROW
        view.addSubview_(panel.make_label(
            pathlib.Path(v.path).name,
            NSMakeRect(CARD_PAD, y + 4.0, name_w, 16.0), 12.0,
            alpha=(DIM if dim else 1.0), truncate=True))
        view.addSubview_(panel.make_label(
            v.why, NSMakeRect(why_x, y + 5.0, why_w, 15.0), 10.0,
            alpha=DIM * 0.9, truncate=True))
        # ⚠️ 选择器**从不预设"最佳猜测"** —— 见 docstring 那条 AAAI-22。
        p = NSPopUpButton.alloc().initWithFrame_pullsDown_(
            NSMakeRect(chip_x, y + 1.5, BATCH_CHIP_W, 21.0), False)
        p.addItemsWithTitles_([BATCH_UNDECIDED] + list(course_names))
        want = (0 if not v.course else
                (list(course_names).index(v.course) + 1
                 if v.course in list(course_names) else 0))
        p.selectItemAtIndex_(want)
        p.setFont_(NSFont.systemFontOfSize_(11.0))
        p.setControlSize_(1)                                       # small
        view.addSubview_(p)
        rows.append((v.path, p))

    if hit:
        head("已认出归属")
        for v in hit:
            row(v, dim=False)
    if left:
        y -= BATCH_SEP
        sep = NSBox.alloc().initWithFrame_(
            NSMakeRect(CARD_PAD, y + BATCH_SEP / 2.0, inner_w, 1.0))
        sep.setBoxType_(NSBoxSeparator)
        view.addSubview_(sep)
        head("认不出来的")
        for v in left:
            row(v, dim=True)

    return view, rows


def _mic_perm() -> str:
    """麦克风权限四态。⚠️ 查不出来给 `"unknown"`，**绝不因此拦人** ——
    `notice.mic_permission` 那条注释逐字：「调用方**必须按老行为继续**」。"""
    try:
        import notice
        return notice.mic_permission()
    except Exception:                                      # noqa: BLE001
        return "unknown"


def _has_api_key() -> bool:
    """配没配云端 key。⚠️ 纯本地读（env + 一个文件），不联网、不验证 ——
    验真要花一次 1-token 请求，那是用户点了「设置」之后的事。"""
    try:
        from cloud_translator import load_api_key
        return bool(load_api_key(None))
    except Exception:                                      # noqa: BLE001
        return False


def _draft_wanted() -> bool:
    try:
        import draft_engine
        return draft_engine.want_model()
    except Exception:                                      # noqa: BLE001
        return False


def _ready_dismissed(state_root) -> bool:
    try:
        return ready.dismissed(root=state_root)
    except Exception:                                      # noqa: BLE001
        return False


def pick_folder(*, start: str | None = None, message: str = "") -> str | None:
    """弹系统「选文件夹」框 → 选中的路径；取消 / 弹不出来 → `None`。

    ⚠️ **判据必须把这个函数换掉** —— 真 `runModal()` 会阻塞测试
       （`tests/test_entry_panel.py` 的 ㉑ 就是 monkeypatch 它）。
    ⚠️ 与 `_pick_batch_files`（选课件）同一套先例：`NSOpenPanel.openPanel()` +
       `runModal()`，只在主线程调（系统弹窗自己转事件循环，不算"联网/sleep"）。
    """
    from AppKit import NSOpenPanel
    p = NSOpenPanel.openPanel()
    p.setCanChooseFiles_(False)
    p.setCanChooseDirectories_(True)
    p.setAllowsMultipleSelection_(False)
    if message:
        p.setMessage_(message)
    if start:
        from Foundation import NSURL
        p.setDirectoryURL_(NSURL.fileURLWithPath_(start))
    if p.runModal() == 1 and p.URLs():
        return str(p.URLs()[0].path())
    return None


def _vault_now(state_root=None) -> str | None:
    """当前解析到的笔记库路径。**与 `main.run()` 同一条路**
    （`obsidian_writer.resolve_vault` 是唯一定义点）：`--vault` → `$OBSIDIAN_VAULT`
    → 记住的那个 → `None`。

    ⚠️ `root=state_root` **必须传** —— 否则测试沙盒里这一格读的是用户真身
       （`~/.classlive/vault`），隔离就是假的。
    """
    try:
        from obsidian_writer import resolve_vault
        return resolve_vault(root=state_root)
    except Exception:                                     # noqa: BLE001
        return None


def _vault_autodetect(state_root=None) -> tuple:
    """没设过笔记库时**自动找一次**（8-F；设计见 `docs/RESEARCH-entry-and-export.md §9.1`）。

    返回 `(该算的库路径 or None, 要贴状态行的一句话 or "")`：

      · **恰好 1 个**候选 → **自动设上**（唯一写盘处是 `~/.classlive/vault`，
        `root=state_root` 隔离；**读回来验证**，写失败当没找到 —— 界面不许撒谎）；
      · **多个** → **绝不猜**：不设，给一句话（点开时选择框会预指向最近那个）；
      · 0 个 / 探测炸了 → `(None, "")`，与没有这个功能时一模一样。

    ⚠️ 整段**不许抛** —— 它在面板构造路径上，任务只是"锦上添花"；
       探测失败让就绪条整个消失，方向反了。
    """
    try:
        cands = ready.vault_candidates()
        if not cands:
            return None, ""
        if len(cands) > 1:
            return None, (f"找到 {len(cands)} 个 Obsidian 库 —— "
                          f"点就绪条最后的「笔记库」挑一个（先指到最近打开的那个）")
        only = str(cands[0])
        from obsidian_writer import remember_vault
        remember_vault(only, root=state_root)
        ok = (paths.vault_config(root=state_root)
              .read_text(encoding="utf-8").strip() == only.strip())
        if not ok:
            return None, ""
        return only, f"找到你的 Obsidian 库：{only} —— 已设为笔记库（要换再点一下这一格）"
    except Exception:                                     # noqa: BLE001
        return None, ""


def build(*, on_start=None, glossary=None, sessions_dir=None, state_root=None,
          on_close=None, prepare_fn=None, suggest_fn=None,
          trash_fn=None, on_test_mode=None, test_mode=False,
          on_cloud_asr=None, cloud_asr=False, cloud_asr_locked=False,
          on_restart=None) -> Handles | None:
    """建并显示面板。**失败返回 `None`**（调用方不必管 —— 同 `whatsnew.build`）。

    `prepare_fn` 是**验收用的注入点**，默认就是真的 `prep.prepare`：
    验收「拖一张卡」这条链路时，真跑会**写术语表 + `term_notes.json` + 调 DeepSeek 花钱**，
    所以那种验收必须能换掉它（同 `prep.prepare` 自己的 `chat=` / `build_fn=` 口子）。
    ⚠️ 具体签名见 `_run_prep` 里那一处调用 —— **只此一处**。

    `on_test_mode` 是测试模式开关的落点（**面板自己不写盘**，同 `on_start` 那条：
    谁去写 `.test-mode` 是调用方的事）—— 传 `None` = **不建那颗开关**
    （上课中从菜单栏打开的那档：课早在录了，开关没有意义）。
    `test_mode` 是它的**当前值**（调用方从盘上读来）。
    `on_cloud_asr` / `cloud_asr` 是「云端转写」的落点与当前值 —— 它在「语音模型」那一格的菜单里（勾选项）
    （`None` = 那一格照旧点了就下模型、没有菜单；**面板不写盘**）。`cloud_asr_locked=True`（环境变量强制关）
    = 显示未勾且点不动。
    `on_restart()`：就绪条上「更新」装好了新代码之后调 —— 本进程里的模块是旧的，
    调用方该退出并重开（`entry_launch.RESTART`）。`None` = 只提示用户关掉重开。

    ⚠️ 构造失败**不能**吞掉 `objc_own.ObjcNameCollision`：那是程序缺陷，
       被吞掉会静默变成「面板打不开」，查起来极难（`objc_own.py` 文件头那次事故）。
    """
    try:
        return _build(on_start=on_start, glossary=glossary, sessions_dir=sessions_dir,
                      state_root=state_root, on_close=on_close, prepare_fn=prepare_fn,
                      suggest_fn=suggest_fn, trash_fn=trash_fn,
                      on_test_mode=on_test_mode, test_mode=test_mode,
                      on_cloud_asr=on_cloud_asr, cloud_asr=cloud_asr,
                      cloud_asr_locked=cloud_asr_locked, on_restart=on_restart)
    except objc_own.ObjcNameCollision:
        raise
    except Exception:                                     # noqa: BLE001
        if os.environ.get("CLASSLIVE_DEBUG"):
            import traceback
            traceback.print_exc()
        return None


def _build(*, on_start, glossary, sessions_dir, state_root, on_close,
           prepare_fn=None, suggest_fn=None, trash_fn=None,
           on_test_mode=None, test_mode=False,
           on_cloud_asr=None, cloud_asr=False, cloud_asr_locked=False,
           on_restart=None) -> Handles:
    from AppKit import (NSColor, NSFont, NSScreen, NSSearchField,
                        NSTextField,
                        NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel)
    from Foundation import NSMakeRect

    root = pathlib.Path(__file__).resolve().parent
    glossary = pathlib.Path(glossary) if glossary else root / "glossary.txt"
    sessions_dir = pathlib.Path(sessions_dir) if sessions_dir else root / "sessions"
    # 🎄 季节内标题行多一颗图标 → 搜索框 / 标题往左让一格（`HEAD_TOOLS_W` 在本函数里是局部名）
    xmas_on = _xmas_on()
    HEAD_TOOLS_W = globals()["HEAD_TOOLS_W"] + ((HEAD_BTN + 4.0) if xmas_on else 0.0)

    def load():
        names = courses.list_courses(glossary, state_root=state_root)
        return [courses.readiness(glossary, c, sessions_dir=sessions_dir,
                                  state_root=state_root) for c in names]

    if on_start is not None:
        _start_now = on_start

        def on_start(course):
            # ⚠️ 更新进行中（拉代码 / 装依赖）不许开课：录课进程会读到一半新一半旧的文件。
            try:
                import update as _upd
                _swapping = _upd.APPLYING.is_set()
            except Exception:                          # noqa: BLE001
                _swapping = False
            if _swapping:
                # ⚠️ 超时恢复了按钮，但换代码那一两秒刚好在进行 —— 这时开课会读到半新半旧的文件
                _status("正在换代码，几秒后再点「开始上课」")
                return
            if S.get("updating"):
                _tgt = S.get("update_target") or ""
                _status(f"正在更新到 {_tgt}…装完会自己重开，再点「开始上课」" if _tgt
                        else "正在更新 —— 装完会自动重开面板，再点「开始上课」（约 1–3 分钟）")
                return
            # ⭐ 3.11.6：点了「开始上课」= 用户已经决定要上课 —— 开课前那次**自动安装**
            #    必须立刻作废（它写在判断里：`update.panel_auto_install(..., started=…)`）。
            S["started"] = True
            _close_offer()                 # 「有新版本」卡跟着开课一起收掉（不理它 = 下课后自动装）
            _start_now(course)

    rs = load()
    # ⭐⭐ **预选「最可能那门」**（plan §5.4.4）。口径**只有一条**，在 `likely_course`：
    #    课表里正开着 / `SOON_MIN` 分钟内要开 → 否则最近一次真上过课的那门。
    #    ⚠️ **只改顺序、只改选中态**，**一个状态都不写**（`courses.set_attribution`
    #       那种都不碰）—— 认错课的代价是"那门课每一句翻译都在用错词"（§2.4 B 已定）。
    def _likely():
        """此刻「最可能那门」—— build 时算一次、导入课表时重算一次，不开计时器。

        ⚠️ 任何读失败 = **不猜**（2026-10-01 审查 #24）：预选是锦上添花的功能，
           而这里的读路径按 store 的口径**会抛**（`timetable.json` 坏 / 版本不认识）
           —— 原来裸奔时一个坏文件能让**整个开课面板起不来**（只剩一条 traceback）。
           ⚠️ 修法是接住**并出声**，不是把坏文件当空（后者会让下次写入覆盖真内容）。
        """
        import store
        _at = datetime.datetime.now()
        # ⭐ 首页（`home_model.build`）要用**同一份**课表和**同一个时刻** —— 存下来，
        #    否则顶部块（home_model 算）和回车开的那门（这里算）可能跨过一个边界而分叉。
        S["tt"] = ([], _at)
        try:
            ent = T.load(store.load_json(paths.timetable(root=state_root), {}))
        except (store.StoreError, OSError) as e:
            print(f"⚠ 课表读不出来（{type(e).__name__}: {str(e)[:70]}）"
                  f"—— 这次不做课表预选", flush=True)
            return None
        S["tt"] = (ent, _at)
        return likely_course(ent, _at, last_used=last_course_of(rs))

    S["likely"] = _likely()

    def pick(course):
        """点一张没选中的卡 → 选中它（2026-10-14 取代「不是这门？」：纠错 = 直接点对的那张）。

        ⚠️ 不写任何持久状态 —— 下一次开面板重新按课表/历史算，这是**每节课**的事。
        ⚠️⚠️ **必须 `_later`**：这是卡片 `mouseDown_` 里调的，同步 `refresh()` 会把正在
           处理事件的那张卡整块拆掉（同「不是这门？」2026-09-29 那次，机制见 `_later`）。
        """
        S["picked"] = course
        _later(refresh)

    def _selected_course():
        """此刻「开始上课」会开的那门：**用户点过的那张 → 否则预选的那张**。

        ⚠️ 与 `refresh()` 里算卡片选中态的那个式子（`_sel`）**同源** ——
           两处各写一份的话，回车的课和按钮的课会不是同一门（而那种错不出声）。
        """
        lk = S.get("likely")
        return S.get("picked") or (lk.course if lk else None)

    def _on_key(event):
        """数字键 `1`–`5` → 选中那门；**回车 → 用选中的那门直接开始上课**。

        ⚠️ 输入框有焦点、带 ⌘/⌃/⌥、或面板不在台上时**原样放行** ——
           在搜索框里打 `1` 必须只是打一个 `1`，在「新增课程」那行里按回车必须只是**建课**
           （`_win_is_editing` 的判据是「任何 field editor」，不是某一个框）。
        ⭐ 回车与卡片上那颗「开始上课」**走同一个 `on_start`** ——
           "直接确认并进入最可能那节"就是这一条（2026-10-18 作者口径）。
        """
        try:
            if not _win_hot(win):
                return event
            editing = _win_is_editing(win)
            got = key_intent_from_event(event, S.get("order") or [],
                                        _selected_course(), editing=editing)
        except Exception as e:                            # noqa: BLE001
            # AppKit 会吞 action 里的异常（HANDBOOK 那条）—— 这里自己出声，
            # 否则症状就是「按数字没反应」而日志里一个字都没有。
            print(f"[entry_panel] 数字键选课出错：{type(e).__name__}: {e}", flush=True)
            return event
        if got is None:
            return event
        kind, course = got
        if kind == "start":
            if on_start is not None:
                on_start(course)                           # == 卡片按钮那条路
            return None                                    # 吃掉这个键
        pick(course)
        return None                                        # 吃掉这个键

    def _install_key_monitor():
        """挂本地键盘监视。**先摘旧的** —— 面板可能被 build 多次（测试/重新打开）。

        ⚠️ 只监视 `keyDown`，且 `_on_key` 自己按「窗口在台上 + 不在编辑」
           两条判据决定放不放行。返回的 monitor 必须留住，`do_close` 里摘掉。
        ⚠️ `S["key_handler"]` 是给判据的把手（monitor 对象拿不回 handler）——
           `do_close` 里要和 monitor 一起清。
        """
        from AppKit import NSEvent, NSEventMaskKeyDown
        old = S.pop("key_monitor", None)
        if old is not None:
            try:
                NSEvent.removeMonitor_(old)
            except Exception:                             # noqa: BLE001
                pass
        try:
            S["key_monitor"] = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                NSEventMaskKeyDown, _on_key)
            S["key_handler"] = _on_key
        except Exception as e:                            # noqa: BLE001
            print(f"⚠ 数字键选课没挂上（{type(e).__name__}: {e}）—— 鼠标点卡照旧",
                  flush=True)

    # ⚠️ 用 `visibleFrame`（去掉菜单栏 / Dock），不是 `frame` —— 后者会让面板钻到 Dock 底下。
    _vis = NSScreen.mainScreen().visibleFrame()
    _card_h = CELL_H if rs else empty_card_height()
    if rs:
        # ⭐ 首页格子稿：⌈n/2⌉ 行格子 + 顶部块（强证据才有）+ 引导块（全新用户）。
        #    超过屏幕 60% 才滚 —— 同 `body_height` 的封顶。
        import home_model as _hm
        _lk0 = S.get("likely")
        _nat = home_body_height(
            len(rs), feat=bool(_lk0 and getattr(_lk0, "tier", "") in ("now", "soon")),
            guide=_hm._first_run(rs))
        body_h = min(_nat, max(_card_h, _vis.size.height * BODY_SCREEN_FRACTION))
    else:
        body_h = body_height(len(rs), _vis.size.height, card_h=_card_h)
    # ── 就绪条（2026-09-28）──────────────────────────────────────────
    # ⚠️ 算它要问权限、stat 四个模型目录 —— 都在本地、没网络。实测 ~85ms
    #    （其中 Qwen3 那条走 HF cache 的 `try_to_load_from_cache`，占大头）。
    #    面板打开不是一个热路径，先同步算；真变慢了再说（见 `ready.model_states`）。
    ready_items = []
    vault_auto_msg = ""
    if not _ready_dismissed(state_root):
        try:
            vault_now = _vault_now(state_root)
            if not vault_now:
                # 8-F：从没设过 → 自动找一次（唯一候选设上；多个绝不猜）
                vault_now, vault_auto_msg = _vault_autodetect(state_root)
            ready_items = ready.items(
                perm=_mic_perm(), states=ready.model_states(root=state_root),
                has_key=_has_api_key(), vault=vault_now,
                draft_wanted=_draft_wanted())
        except Exception:                                  # noqa: BLE001
            ready_items = []                               # 算不出来不该拦住面板

    # ⚠️ 高度**从下往上推**：页脚 → 落点条 → 滚动区 → 标题。改任何一条边距时，
    #    `h` 与视图的 y **用的是同一组常数**，不是各写一遍（`card_height` 那条纪律）。
    # ⭐ 2026-10-16（`PLAN-396` §1）：就绪那一格并进标题行，这里**不再有它就绪条那一行**的
    #    高度（原来 `READY_H` = 40pt）。就绪项没算出来时也走这条 —— 与改前逐点相同。
    # ⭐ 3.11 F：后台任务行常驻预留（`BG_H`）—— 有任务时显示文字 + 「停止」，
    #    没有时整行隐藏但**空间保留**（理由见 `BG_H`）。y 与高度同一组常数。
    # ⭐⭐ 2026-11-18 首页格子稿：**没有页脚、没有常驻虚线框**。
    #    从下往上：状态行（`BG_H`，状态字 + 后台任务）→ 卡片区 → 标题行。
    #    动作条（原落点条：批量确认 / 搜索 / 新增课程那一行）**只在那几种模式下出现**，
    #    出现时**占卡片区底部** `DROP_H + DROP_GAP`（`_layout_modes` 把滚动区抬上去）——
    #    所以窗口高度按「正常模式」算，正常模式不留一条空着的动作条。
    bg_y = 10.0                          # 状态行贴底：多数时候是空的，别让它撑出一大截空白
    # ⭐⭐ 2026-11-18 Owen「底下太宽」：状态行**不常驻**。没字时卡片区直接落到 `PAD`
    #    （与左右同宽）；有状态字 / 后台任务时窗口从底边长出 `FOOT_EXTRA`、状态行露出来
    #    （`_foot_sync`）。`drop_y` 是**有状态行时**的卡片区底；没有时是 `PAD`（`_bottom()`）。
    drop_y = bg_y + BG_H + DROP_GAP
    sc_y = PAD
    if rs:
        # 动作条出现时卡片区还得剩下至少一行格子
        body_h = max(body_h, CELL_H + DROP_H + DROP_GAP)
    body_h = fit_body(body_h, sc_y + 8.0 + TITLE_H + PAD,
                      _vis.size.height, _card_h)
    h = sc_y + body_h + 8.0 + TITLE_H + PAD

    # ⭐ 2026-11-18 Owen：窗口要能拖边缩放。borderless + Resizable = 四边可拖（同悬浮窗）。
    from AppKit import NSWindowStyleMaskResizable
    mask = (NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
            | NSWindowStyleMaskResizable)
    _rz: dict = {"cb": None}
    # ⚠️⚠️ `S` 是**模块级**的（同进程只一个面板，但会反复开/关）—— 本面板这几个状态键
    #    每次建面板都要清回初值，否则上一个面板留下的 `foot=True` / `closed=True` 会带进来。
    S.update(foot=False, foot_anim=False, closed=False, mode=False)
    fp = panel.build(NSMakeRect(0.0, 0.0, WIDTH, h), mask,
                     on_resize=lambda: _rz["cb"] and _rz["cb"]())
    win, ve = fp.window, fp.glass
    S["resize_delegate"] = fp.resize_delegate     # ⚠️ setDelegate_ 是弱引用：留住，否则回调静默失效
    _frame_polish(fp)
    _glass_base = len(ve.subviews())     # scrim + 拖窗层：整窗落点不收它们（见 `drop_all`）
    # ⚠️ borderless 默认没有阴影（Titled 的 overlay 才有）—— 同 whatsnew 的处理，
    #    留在调用点、不进 panel.py 的配方。
    win.setHasShadow_(True)
    # ⚠️ 这一句**没有**解决聚焦环（2026-09-29 实测）：设上之后
    #    `becomesKeyOnlyIfNeeded` 读回来确实是 `True`、`isKeyWindow` 也确实变 `False`，
    #    **但 `firstResponder` 仍是那个 `NSTextView`（搜索框的 field editor），蓝环照画**。
    #    → 学到一条：**聚焦环是按「控件是不是第一响应者」画的，和窗口 key 不 key 无关。**
    #    保留它是因为「面板弹出不抢 key」本身是想要的行为；治环的是搜索框那对
    #    `refusesFirstResponder`。
    try:
        win.setBecomesKeyOnlyIfNeeded_(True)
    except Exception as _e:                                   # noqa: BLE001
        print(f"⚠ 面板不抢 key 的开关没设上：{_e}")

    # 标题在批量模式下会换字 —— 存进 holder，别让 `refresh()` 摸不到它。
    # ⚠️ 2026-09-28 起标题右边多了个搜索框，所以标题**只占左边那段**。
    title_lbl = panel.make_label(
        # ⚠️ 竖直位置是**量出来的**：原来 `+6 / 高 28` 让字的中线比搜索框高 8.25pt（拍图量墨迹，
        #    2026-10-14）。现在与搜索框同一条中线（同法复量 ≤0.5pt）。
        PANEL_TITLE, NSMakeRect(BRAND_X + BRAND_ICON + 6.0, h - PAD - TITLE_H + 1.75,
                                 WIDTH - 2 * PAD - SEARCH_W - HEAD_TOOLS_W - 16.0 - BRAND_ICON, 24.0),
        15.0, bold=True)
    ve.addSubview_(title_lbl)
    # ⭐ 菠萝图标（对外名 Pineapple，2026-11-18）。竖直位置与标题字同一条中线（拍图量过再调）。
    # ⭐ 2026-11-18 Owen「菠萝跟字没对齐」：量墨迹（2x 截图）—— 原来菠萝墨迹中线比「Pineapple」
    #    大写字中线低 3.5pt、左边墨迹比格子表外沿往里 4.5pt。现在：竖直按**大写字中线**对齐
    #    （`BRAND_DY`），左边墨迹与格子表外沿同一条竖线（`BRAND_X`）。
    _brand = _brand_icon(NSMakeRect(BRAND_X, h - PAD - TITLE_H + 1.75 + BRAND_DY, BRAND_ICON, BRAND_ICON))
    if _brand is not None:
        ve.addSubview_(_brand)
    # ⭐ 品牌（菠萝 + Pineapple）本身是菜单入口：模型 / 更新 / 云端转写 / 测试模式 / 功能介绍。
    #    全都就绪时**不另挂一颗「✓ 已就绪」胶囊**（状态只在要处理时出现，`_refresh_chip`）。
    _bp = panel.make_label(PANEL_TITLE, NSMakeRect(0.0, 0.0, 10.0, 24.0), 15.0, bold=True)
    _bp.sizeToFit()
    brand_btn = panel.make_button(NSMakeRect(
        BRAND_X - 4.0, h - PAD - TITLE_H + 2.0, BRAND_ICON + 6.0 + float(_bp.frame().size.width) + 8.0,
        28.0))
    brand_btn.setBordered_(False)
    brand_btn.setTitle_("")
    brand_btn.setToolTip_("状态与设置")
    _brand_t = _target(lambda: _chip_menu(anchor=brand_btn))
    brand_btn.setTarget_(_brand_t)
    brand_btn.setAction_("act:")
    S["brand_target"] = _brand_t
    ve.addSubview_(brand_btn)

    # ── 标题行右侧：全局搜索（`find.search()`，plan §2.3）──────────────
    # ⚠️⚠️ **这是本面板第一个文本输入控件** —— 在此之前它从不变成 key window。
    #    于是「面板赖在 key 上、吃掉用户在别的 app 里按的键」这条**从今天起才存在**。
    #    解法照 `overlay` 那条**不变量**（它逐字写着「用不变量兜住所有路径,
    #    而不是逐个交互点打补丁」）：**只有真的在编辑时才允许是 key**。
    #    ⚠️ `overlay` 靠每帧 `pump()` 跑它，本面板没有 pump → 用轮询定时器。
    # ⭐⭐ 聚焦环（那个蓝圈）**在这一行关掉了** —— 用 `panel.focus_field`：
    #    它一个入口做齐两半：① `NSFocusRingTypeNone`（**用常量**，见 `panel.no_focus_ring`
    #    为什么写数字会翻车）；② 补上替代指示 —— 一圈白细框（白 α0.18 → 聚焦 0.55），
    #    聚焦/失焦由控件自己的 `becomeFirstResponder` / `textDidEndEditing_` 驱动
    #    （为什么是这两条而不是 resign、也不是委托回调，见 `panel._focus_hooks`）。
    #    ⚠️ 2026-09-29 那次以「去环不补替代 = W3C F78」为由放弃 —— 现在**补上了替代**，
    #       那条理由不再成立；作者 2026-10-17 拍板去掉系统蓝环。
    # ⚠️ `refusesFirstResponder` 那对**保留**：它治的本就不止环，还有「面板一弹出来
    #    就抢 key」——那是本段的主题（guard 那条不变量）。环交给 `panel` 了。
    search_field, _search_focus = panel.focus_field(
        NSSearchField,
        NSMakeRect(PAD + WIDTH - 2 * PAD - SEARCH_W - HEAD_TOOLS_W, h - PAD - TITLE_H + 4.0,
                   SEARCH_W, TITLE_H - 10.0),
        radius=SEARCH_FOCUS_RADIUS, key="EntrySearch")
    search_field.setPlaceholderString_("搜索转录 / 笔记…")
    search_field.setFont_(NSFont.systemFontOfSize_(12.0))
    # ⭐ **开局拒绝当第一响应者**，等面板真的上屏之后再放行 —— 这是「弹出不抢 key」那一步。
    #    机制（本机实测，2026-09-29）：**聚焦环是按「控件是不是第一响应者」画的，
    #    和窗口 key 不 key 无关** —— 把窗口弄成不 key（`becomesKeyOnlyIfNeeded`）后
    #    `isKeyWindow=False` 了，`firstResponder` 仍是这个框的 field editor，环照画。
    #    所以要在**控件这一层**拒绝，而不是在窗口那一层。
    # ⚠️ 这是 AppKit 社区的既有配方（SO 7024224 最高赞）：**开局 `refusesFirstResponder=YES`，
    #    出现之后再改回 `NO`** —— 不放回去的话用户**点它也没反应**（键盘永远进不去）。
    search_field.setRefusesFirstResponder_(True)
    # ⚠️⚠️ **别碰 `setBezeled_` / `setDrawsBackground_`。** 2026-09-29 试过一次，
    #     两件事同时发生：
    #     ① 那个蓝框**一点没变** —— 它是**聚焦环**，和 bezel 是分开画的两样东西；
    #     ② ⚠️ **搜索图标压到占位文字上** —— `NSSearchFieldCell` 给放大镜留的内边距
    #        是挂在 bezel 那套布局里的，关掉 bezel 就一起没了。
    #
    # ⭐ **那个蓝环的正解 = 关掉 + 补替代**（作者 2026-10-17 拍板，`panel.focus_field` 做齐）。
    # ⚠️ 但**改环的颜色**这条路仍然是死的：Apple 没有设色的 API（`NSFocusRingType`
    #    只有三个枚举、无颜色参数），它**就是用户的系统强调色**（HIG 逐字
    #    「the system applies their chosen color… **replacing your accent color**」）——
    #    所以只能关，不能改色；而关掉之后**必须**有替代指示（W3C F78 那条）→ 白细框。
    #    ⚠️ 窗口那边「弹出不抢 key」的 `setBecomesKeyOnlyIfNeeded_` 照旧留着 —— 理由
    #       也照旧（见上），它俩现在是**两件事**，别再混起来。
    # ⚠️⚠️ **`_target(…)` 的返回值必须留住。** 写成一行 `setTarget_(_target(…))` 的话，
    #     那个临时对象**语句一结束就被回收** → `target()` 变成 `None` →
    #     **回车静默无反应**，而 AppKit 不报任何错。`_target()` 的 docstring 讲的就是
    #     这个形状，这里是全文**唯一**漏掉的一处（其余八处都显式留了引用）。
    #     2026-09-28 OCR 审计抓出；本机实测复核：不保留时 `field.target()` 就是 `None`。
    #     ⚠️ **只存局部变量不够** —— `_build` 一返回局部就没了，必须挂到活到面板结束的
    #     容器上（`S`），并在 `do_close` 里像 `S["batch"]` 那样清掉。
    _search_t = _target(lambda: run_search(search_field.stringValue()))
    search_field.setTarget_(_search_t)
    S["search_target"] = _search_t
    search_field.setAction_("act:")            # NSSearchField 的回车走 action
    search_field.setSendsWholeSearchString_(True)   # 回车才发，别边打边搜
    ve.addSubview_(search_field)

    # ── 就绪胶囊（2026-09-28 起是就绪条；2026-10-16 并进标题行）──────────
    # `[一手]` HIG › Feedback 逐字：「Consider integrating status feedback into your
    # interface. When status feedback is available **near the items it describes**,
    # people get important information without having to take action or leave their
    # current context.」—— 这条就是它贴着标题行、而不是弹一个向导的理由。
    # ⭐ 形态见 `ready_chip`：全正常 =「✓ 已就绪 ▾」；只有一项 → 直接写那一项（点一下就修）；
    #    两项及以上 →「N 项要处理 ▾」。
    ready_by_key: dict = {it.get("key"): it for it in ready_items}
    # 云端转写的当前值（勾选项在胶囊菜单里；`cloud_asr_locked` = 环境变量强制关）
    ca_on = [bool(cloud_asr) and not cloud_asr_locked]
    if on_cloud_asr is not None and "models" in ready_by_key:
        ready_by_key["models"]["cloud_off"] = not ca_on[0]
    # ⚠️ 胶囊的把手。`btn` = `None` 表示这一档没有胶囊（就绪项没算出来）
    #    —— 那时「测试模式」退回落点条（见那一段）。
    chip: dict = {"btn": None, "kind": "ok", "key": "", "max_w": 0.0, "targets": []}

    # ── 测试模式开关（2026-09-30；2026-10-16 起 = 胶囊菜单里的勾选项）──────
    # ⭐ 定义搬到这儿（原来在落点条那一段）：胶囊菜单要用它，而菜单可能在面板建好
    #    之后**任何时候**被点开 —— 状态活在闭包里，进退两条路共用同一份。
    # ⚠️ 状态**不进模块级的 `S`**：`S` 是跨面板共享的，而开关的初值每次都由调用方
    #    从盘上读（`entry_launch.read_test_mode`）。
    tm_on = [bool(test_mode)]
    tm_holder: dict = {"btn": None}      # 退回落点条时的那颗按钮（就绪项没算出来那一档）

    def toggle_test_mode() -> None:
        """翻一次测试模式，**当场落盘**。

        ⚠️ **失败要弹回原状** —— 盘上没写成就显示「开」，用户会以为在采集，
           其实什么都没记。同 `.course` 那次事故的形状（2026-09-29，
           `entry_launch` 的 `UNSAVED`）：**界面说的和盘上写的是两件事**。
        ⚠️ 回调**同步调**：它只写一个几字节的文本文件，不碰视图树 ——
           `_later` 那条纪律管的是「别在 action 里拆自己所在的视图」，这里不适用。
        """
        on = not tm_on[0]
        ok = True
        try:
            ok = on_test_mode(on) is not False
        except Exception:                                  # noqa: BLE001
            ok = False
        if not ok:
            set_status("⚠ 测试模式没存下来（.test-mode 写不了）—— 这次不算数")
            return
        tm_on[0] = on
        b = tm_holder.get("btn")
        if b is not None:
            try:
                b.setTitle_(test_mode_title(on))
            except Exception:                              # noqa: BLE001
                pass

    def _refresh_chip() -> None:
        """按 `ready_by_key` 现在这份重画胶囊。**每次状态变了就调它**（纯函数在 `ready_chip`）。

        ⚠️ 状态只认 `ready_by_key` 这一份 —— 只改标题不改状态的话，下次点开菜单还按旧状态出项
           （「更新」那格 2026-10-12 踩过的坑，同族）。
        """
        btn = chip.get("btn")
        if btn is None:
            return
        text, kind, key = ready_chip(list(ready_by_key.values()))
        chip["kind"], chip["key"] = kind, key
        tail = "" if kind == "one" else CHIP_TAIL
        # ⚠️ 裁字的上限要**先扣掉胶囊自己的左右留白** —— 否则量出来正好占满的标题，
        #    加上留白之后比框宽 20pt，`NSCell` 会再裁一次，把尾巴那颗 ▾ 也吃掉。
        # ⭐ 2026-10-18：还在跑的状态词（「下载中…」）尾巴挂三颗点 → 裁字的预算
        #    先让出点的那一份（`motion.dots_reserve`），不然点会伸出胶囊外。
        _raw_running = motion.is_running(text)
        reserve = motion.dots_reserve() if _raw_running else 0.0
        title = chip_fit(text, tail, chip["max_w"] - 2 * CHIP_PAD - reserve,
                         lambda s: text_width(s, btn.font()))
        # ⚠️⚠️ 裁过字的标题尾部也有「…」，但它说的是「**被裁了**」，不是「还在跑」——
        #     这一档显式传 `running=False` 把点关掉（`chip_fit` 的省略号照留）。
        _body = title[:len(title) - len(tail)] if tail else title
        _running = _raw_running and _body == text
        # ⭐ 换字走 `motion.render_status`：交叉淡换 + 还在跑时挂点（点由渲染层管）。
        #    ⚠️ 摆 width / setFrame_ / render_status 三者的**顺序**在 `chip_apply` 里，
        #       别在这里拆开（D12：先渲染后改宽 = 三颗点按旧宽度定位）。
        chip_apply(btn, title, running=_running, max_w=chip["max_w"])
        # ⭐ 2026-11-18：全都正常 → 胶囊不出现（「✓ 已就绪」是噪音）；菜单从品牌那里进。
        btn.setHidden_(kind == "ok")

    def _set_item(key: str, it: dict) -> None:
        """换掉某一项的状态并重画胶囊（主线程）。**改的是 `ready_by_key` 那份**。"""
        ready_by_key[key] = it
        _refresh_chip()

    def _set_models(**changes) -> None:
        """改「语音模型」那一格的状态并重画胶囊（主线程）。"""
        it = ready_by_key.setdefault("models", {"key": "models"})
        it.update(changes)
        _refresh_chip()

    def _download_required() -> None:
        """把那三件必下的补齐。**在后台线程跑**，主线程只回写文字。

        ⚠️⚠️ **只下 `required=True` 的。** 可选的 Qwen3（938 MB）**必须由用户点**
           —— 作者 2026-09-28 的口径，也是 `doctor`/`update` 那条「大模型要不要下
           是用户的决定」。这里与 `update.run_step("models")` 用同一套口径。
        ⚠️ **不占 `S["busy"]`** —— 那是 prep 的串行器。占着它，用户在这十几分钟里
           就没法拖课件配课表了，而 HIG 那条恰恰说「别让大下载挡住 onboarding」。
        """
        if S.get("downloading"):
            return
        S["downloading"] = True
        _status("正在下语音模型 —— 你可以同时配课表 / 拖课件")

        def work() -> None:
            try:
                import doctor
                import update as update_mod
                left = [m for m in doctor.MODELS
                        if m.required and not doctor.model_present(m.path)]
                if not left:
                    _later(lambda: _set_models(state="ok", detail="已就绪"))
                    _later(_status, "语音模型已经齐了")
                    return
                for m in left:
                    # ⚠️ 进度只能是**行级**（`download_model` 是 subprocess +
                    #    capture_output），所以转圈 + 换状态词，不做假的百分比条。
                    r = update_mod.download_model(
                        m, say=lambda s: _later(_status, s))
                    if not r["ok"]:
                        _later(_status, r["error"])
                        return
                _later(lambda: _set_models(state="ok", detail="已就绪"))
                _later(_status, "语音模型齐了 —— 启动！")
            except Exception as e:                         # noqa: BLE001
                _later(_status, f"下载失败：{str(e)[:70]}")
            finally:
                S["downloading"] = False

        threading.Thread(target=work, daemon=True).start()

    def _open_key_entry() -> None:
        """点「翻译引擎」→ 填 key（DeepSeek + Jev）。**校验在后台线程跑。**

        ⚠️ 这是 AppKit 主线程回调：`notice.ask_text` 自己 `runModal`（既有做法，
           它会跑 runloop），**但校验要真调一次 API —— 那个必须丢到后台**。
        ⚠️ 校验用**真调一次**而不是"看格式像不像"：前者还能分清
           「key 不对」和「配额用完了」，后者两件事都报"看起来没问题"。
        ⚠️ **两栏都空 = 合法选择**，不是错误（HIG：配置必须能推迟）。
        """
        import keyentry
        # ⚠️⚠️ **这一行不能省**（2026-09-30 实测抓到的真 bug）：本模块**没有**
        #    模块级的 `notice`，另外两处用它都各自 `import`，唯独这里漏了 ——
        #    于是点「翻译引擎」**一跑就 `NameError`**，而 AppKit 把 action 里的
        #    异常**吞掉** → 用户看到的是「点了没反应」，跟「按钮没接上」一模一样。
        #    从 3.8.0 起一直如此（`pyright` 的 `reportUndefinedVariable` 一跑就报）。
        import notice

        # ⚠️ **已存的 key 要回填**（2026-10-01 作者实测反馈：填完重开变空白，
        #    以为没存上）。安全框里回填显示的是圆点 —— 不是明文，但"有东西"。
        try:
            from cloud_translator import load_api_key
            cur_ds = load_api_key(None) or ""
        except Exception:                                 # noqa: BLE001
            cur_ds = ""
        cur_jv = keyentry.load_jev(root=state_root)

        got = notice.ask_text(
            keyentry.DIALOG_TITLE, keyentry.DIALOG_MESSAGE,
            keyentry.dialog_fields(cur_ds, cur_jv),
            fallback=None)
        if got is None:
            return
        ds = (got.get("deepseek") or "").strip()
        jv = (got.get("jev") or "").strip()
        if not ds and not jv:
            _status(keyentry.status_line(False, False))
            return
        _status("正在验证…")

        def work() -> None:
            # ⚠️ **验不过的不落盘** —— 存一把不能用的 key 只会让用户以为配好了，
            #    而真正上课时才发现是坏的（fail-soft 会把症状藏起来）。
            lines: list = []
            keep_ds = keep_jv = ""
            if ds:
                okd, md = keyentry.validate_deepseek(ds)
                lines.append(f"{'✅' if okd else '❌'} Key "
                             + (md if okd else f"用不了（{md}）"))
                keep_ds = ds if okd else ""
            if jv:
                okj, mj = keyentry.validate_jev(jv)
                lines.append(f"{'✅' if okj else '❌'} Jev key "
                             + (mj if okj else f"用不了（{mj}）"))
                keep_jv = jv if okj else ""
            okk, msg = keyentry.save(deepseek=keep_ds, jev=keep_jv, root=state_root)
            # ⚠️ **写盘失败也要把校验结果一起说出来** —— 不然用户只看到
            #    "没写进去"，会以为是 key 的问题。
            lines.append(msg if okk else f"❌ {msg}")
            _later(_status, " · ".join(lines))
            if okk and keep_ds:
                # 胶囊就地变「云端翻译」—— 不用重开面板
                _later(_set_item, "engine", {"key": "engine", "state": "ok",
                                             "detail": "云端翻译（推荐）"})
        threading.Thread(target=work, daemon=True).start()

    def _open_vault_picker() -> None:
        """点「笔记库」—— 选个文件夹**就地**设好（不用重开面板）。

        ⚠️ 弹窗走模块级的 `pick_folder`（判据把它换掉用）。取消 = 什么都不动。
        ⚠️ **界面不许撒谎**（同测试模式开关那条）：写没写进盘，以
           `paths.vault_config()` 那份**读回来**为准，不认"我以为写了"。
        """
        from obsidian_writer import remember_vault
        start = _vault_now(state_root)
        message = "选笔记库文件夹（Obsidian 库最合适）—— 笔记会写进它的 Lectures/"
        if not start:
            # 8-F：先看自动找的结果（唯一候选在 build 那一步就该设上了，
            #      走到这儿多半是"多个候选不猜"那一档）——
            #      起点指到最近打开 / 最新的那个，并在框里说清找到了几个。
            try:
                cands = ready.vault_candidates()
            except Exception:                              # noqa: BLE001
                cands = []
            if cands:
                start = str(cands[0])
                if len(cands) > 1:
                    message = (f"找到 {len(cands)} 个 Obsidian 库 —— "
                               f"先指到最近打开的那个；也可以选别的文件夹")
            else:
                # 智能起点：iCloud 的 Obsidian 容器（Mac 上最常见的库位置）
                ic = (pathlib.Path.home()
                      / "Library/Mobile Documents/iCloud~md~obsidian/Documents")
                start = str(ic) if ic.is_dir() else str(pathlib.Path.home())
        got = pick_folder(start=start, message=message)
        if not got:
            return
        remember_vault(got, root=state_root)
        try:
            ok = (paths.vault_config(root=state_root)
                  .read_text(encoding="utf-8").strip() == got.strip())
        except OSError:
            ok = False
        if not ok:
            _status("没记住（写盘失败）—— 这次先不生效，回头再试")
            return
        _set_item("vault", ready.vault_item(got))
        hint = ("" if (pathlib.Path(got) / ".obsidian").is_dir()
                else "（没找到 .obsidian —— 笔记会写进它的 Lectures/）")
        _status(f"笔记库设好了：{got}{hint}")

    def _download_draft() -> None:
        """下可选的识别模型（Nemotron，464 MB）。**只在用户点了之后**（纪律 3 的同族）。"""
        if S.get("downloading"):
            return
        S["downloading"] = True
        _prev_state = (ready_by_key.get("models") or {}).get("state", "ok")
        _set_models(state="busy")
        _status("正在下识别模型（464 MB）—— 下完断网也有英文转录")

        def work() -> None:
            ok = False
            try:
                import models as models_mod
                import update as update_mod
                r = update_mod.download_model(
                    models_mod.NEMOTRON, say=lambda s: _later(_status, s))
                ok = bool(r["ok"])
                _later(_status, "识别模型装好了 —— 下节课生效" if ok else r["error"])
            except Exception as e:                         # noqa: BLE001
                _later(_status, f"下载失败：{str(e)[:70]}")
            finally:
                S["downloading"] = False
                _later(lambda: _set_models(state=_prev_state, offer_draft=not ok,
                                           **({"no_local": False} if ok else {})))

        threading.Thread(target=work, daemon=True).start()

    def _on_update_click() -> None:
        """点「更新」那一格。⚠️ 主线程回调：弹框（模态、自己转 runloop）+ 起线程，不联网。"""
        import notice
        it = ready_by_key.get("update") or {}
        kind = update_click_plan(it, bool(S.get("updating")))
        if kind == "busy":
            _status("正在更新，别关面板 —— 装完会自动重开")
            return
        if kind == "done":
            _status("已经是最新的了")
            return
        if kind == "blocked":
            notice.alert("这次更新装不上", it.get("detail", ""), gui=True)
            return
        if kind == "unfinished":
            pick = notice.alert(
                "上次更新还没装完",
                f"{it.get('detail', '')}\n\n现在装要 1–3 分钟，期间面板别关。",
                buttons=("现在装完", "以后再说"), fallback="以后再说", gui=True)
            if pick == "现在装完":
                _run_update()
            return
        latest = S.get("update_offer", {}).get("latest", "")
        summary = S.get("update_offer", {}).get("summary", "")
        pick = notice.alert(
            f"有新版本 {latest}",
            (summary + "\n\n" if summary else "")
            + "现在更新：1–3 分钟，装好面板会自己重开。\n"
              "下课后自动装：这节课照旧用现在的版本，下课退出时在后台装好。",
            buttons=("现在更新", "下课后自动装", "以后再说"), fallback="以后再说", gui=True)
        if pick == "现在更新":
            _run_update()
        elif pick == "下课后自动装":
            import update as update_mod
            ok = update_mod.defer_to_exit(latest)
            _status(f"好 —— 下课退出时自动装 {latest}" if ok
                    else "没记下来（写不进 ~/.classlive）—— 下次打开面板再点一次")

    def _run_update(*, auto_target: str = "", budget_s: float | None = None) -> None:
        """装新版本 —— 卡片上「立即更新」和开课前的**自动安装**走的是**同一条**路。

        `auto_target` 非空 = 开课前查到新版本后自动触发（Owen 2026-11-17）：
          · 状态行说「正在更新到 X…」，卡片上那颗「开始上课」换成不可点的同一句话；
          · **不装依赖、不下模型**（那条路已经保证没有这类步骤，见 `update.BLOCKING_STEPS`）；
          · **总时长 `budget_s`（20 s）**：到点按失败收，按钮恢复，课照上。
        ⚠️ 超时 → 置 `update.APPLY_CANCEL`：后台线程若还在 fetch，`pull()` 写 journal 前看到它就不换代码；
           若已经在换（`update.APPLYING`，本地 merge 一两秒），「开始上课」暂挡到换完。
        """
        prev = S.get("apply_thread")
        if prev is not None and prev.is_alive():
            # OCR 11-17：上一轮（超时那次）的线程还在跑 —— 这时清掉取消标记，它就会把代码换了
            #    却没人收尾。等它自己结束（git 有超时，最多一两分钟）。
            _status("上一次更新还在收尾，过一会儿再点「立即更新」")
            return
        S["updating"] = True
        try:
            import update as _upd
            _upd.APPLY_CANCEL.clear()                      # 上一轮确实结束了，才从「没取消」开始
            _upd.SWAPPED.clear()
        except Exception:                                  # noqa: BLE001
            pass
        if auto_target:
            S["update_target"] = auto_target
        _set_item("update", {"key": "update", "state": "busy"})
        _status(f"正在更新到 {auto_target}…" if auto_target
                else "正在更新 —— 别关面板，装好会自己重开")
        if auto_target:
            # 主按钮那一行换成不可点的「正在更新到 X…」（`_make_card` 的 `start_note`）。
            # ⚠️ 必须 `_later`：这里正处在按钮/卡片自己的回调里，同步重建卡会把它拆掉。
            _later(refresh)
        done = threading.Event()

        def work() -> None:
            try:
                import update as update_mod
                r = update_mod.apply(on_line=lambda s: _later(_status, s),
                                     models=not auto_target)
            except Exception as e:                         # noqa: BLE001
                r = {"ok": False, "pulled": False,
                     "user_msg": f"更新出错：{type(e).__name__}: {str(e)[:60]}"}
            if not claim():                                # 已经按超时收过了
                return
            _later(_auto_update_done if auto_target else _update_done, r)

        claim_lock = threading.Lock()

        def claim() -> bool:
            """收尾只许一方认领（OCR 11-17：is_set 再 set 不是原子的，到点那一瞬两边都会收尾）。"""
            with claim_lock:
                if done.is_set():
                    return False
                done.set()
                return True

        th = threading.Thread(target=work, daemon=True)
        S["apply_thread"] = th
        th.start()
        if auto_target and budget_s:
            def guard() -> None:
                if done.wait(budget_s):
                    return
                try:
                    import update as _upd
                    swapped = _upd.SWAPPED.is_set()
                except Exception:                          # noqa: BLE001
                    swapped = False
                if swapped:
                    # OCR 11-17：代码已经换成新的、只是收尾超时 —— 这时说「没更新成」是假话，
                    #    还会让人在收尾跑着时开课。不认领，等 work() 自己收（成功就照常重开面板）。
                    _later(_status, f"新版本 {auto_target} 已换上，正在收尾…")
                    return
                if not claim():
                    return
                try:
                    import update as _upd
                    _upd.APPLY_CANCEL.set()                # 还没换代码 -> 别换了（见 `update.pull`）
                except Exception:                          # noqa: BLE001
                    pass
                _later(_auto_update_timeout, auto_target, budget_s)
            threading.Thread(target=guard, name="auto-update-budget", daemon=True).start()

    def _auto_update_done(r: dict) -> None:
        """开课前那次自动安装的收尾：成功 → 照旧重开面板（重开后出「已更新到 X」卡）；
        失败 → **恢复「开始上课」**、说一句人话，「有新版本」卡照旧出。"""
        S["updating"] = False
        S.pop("update_target", None)
        _refresh_chip()
        _later(refresh)                                   # 主按钮变回「开始上课」
        if not r.get("ok"):
            _status(f"没更新成（{_why_short(r)}）—— 照常上课，下课后再装")
            _offer_after_failed_auto()
            return
        msg, item, restart = update_outcome(r, on_restart is not None)
        _status(msg)
        if restart and on_restart is not None:
            on_restart()
            return
        if item is not None:
            ready_by_key["update"] = item
        _refresh_chip()

    def _auto_update_timeout(latest: str, budget_s: float) -> None:
        S["updating"] = False
        S.pop("update_target", None)
        _refresh_chip()
        _later(refresh)
        _status(f"没更新成（超过 {budget_s:g} 秒没装完）—— 照常上课，下课后再装 {latest}")
        _offer_after_failed_auto()

    def _offer_after_failed_auto() -> None:
        """自动装没成 → 「有新版本」卡照旧出（它一出来就记了「下课后自动装」的同意）。"""
        if S.get("update_gen") is None:
            return                                         # 面板已经关了（do_close 置 None）—— 别往空面板上排卡
        offer = S.get("update_offer") or {}
        # OCR 11-17：`_run_update` 把「更新」那格改成了 busy —— 失败 / 超时要放回「有新版本 X」，
        #    不然胶囊一直写「更新中…」，和状态行「没更新成」打架。
        try:
            it = ready.update_item(offer) if offer else None
        except Exception:                                  # noqa: BLE001
            it = None
        if it is not None:
            ready_by_key["update"] = it
        else:
            ready_by_key.pop("update", None)
        _refresh_chip()
        if offer.get("kind") == "available":
            _later(_offer_card, offer, S.get("update_gen"))

    def _why_short(r: dict) -> str:
        """失败原因**一句**（状态行只放得下一句）。取 `user_msg` 第一行，实在没有就说「没连上」。"""
        line = ((r.get("user_msg") or r.get("error") or "").strip().splitlines() or [""])[0]
        line = line.strip().strip("。.、 ")
        return line[:40] or "没连上"

    def _update_done(r: dict) -> None:
        S["updating"] = False
        msg, item, restart = update_outcome(r, on_restart is not None)
        _status(msg)
        if restart and on_restart is not None:
            on_restart()
            return
        if item is not None:
            ready_by_key["update"] = item
        _refresh_chip()

    def _toggle_cloud_asr() -> None:
        """菜单里点了「云端转写」：翻一次、当场落盘（`entry_launch` 写 `cloud-asr.json`）；写失败不翻。"""
        if cloud_asr_locked or on_cloud_asr is None:
            return
        on = not ca_on[0]
        if not on and (ready_by_key.get("models") or {}).get("no_local"):
            # ⚠️ 没本地模型时关云端 = 上课完全没字幕 → 先问；问不到人（fallback）= 保持开着
            import notice
            pick = notice.alert(
                "关掉云端转写前，先下本地识别模型",
                "这台 Mac 上还没有本地识别模型。现在关掉云端转写，上课会完全没有字幕。\n\n"
                "本地模型 464 MB，下好后可以关掉云端（音频不出机器），断网时也有英文转录。",
                buttons=("保持云端开", "下载本地模型"), fallback="保持云端开", gui=True)
            if pick == "下载本地模型":
                _download_draft()
            else:
                _status("云端转写保持开着")
            return
        try:
            ok = on_cloud_asr(on) is not False
        except Exception:                                  # noqa: BLE001
            ok = False
        if not ok:
            _status("⚠ 云端转写的选择没存下来 —— 这次不算数")
            return
        ca_on[0] = on
        _set_models(cloud_off=not on)
        _status("云端转写已开 —— 定稿英文更准" if on else "云端转写已关 —— 这台机器上全本地")  # 没本地模型时上面已拦下

    def _models_submenu(keep: list):
        """「语音模型」那一行的子菜单 —— 模型的事（下载缺的 / 下载草稿）。

        ⚠️ **「云端转写」不在这里**：它是胶囊菜单的**顶层勾选项**（`PLAN-396` §1），
           和「测试模式」并排 —— 两个开关放一处，找起来只有一条路。
        ⚠️ 没有可点项（都齐了 / 正在下）时**不给子菜单** —— 那一行自己就是状态。
        """
        from AppKit import NSMenu, NSMenuItem
        import models as models_mod
        acts = {"required": _download_required, "draft": _download_draft}
        specs = [s for s in models_menu(ready_by_key.get("models") or {},
                                        downloading=bool(S.get("downloading")),
                                        draft_mb=ready._mb(models_mod.NEMOTRON.mb))
                 if s.get("key") in acts]
        if not specs:
            return None
        sub = NSMenu.alloc().init()
        sub.setAutoenablesItems_(False)
        for spec in specs:
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(spec["title"], "act:", "")
            mi.setEnabled_(spec["enabled"])
            fn = acts.get(spec["key"])
            if fn is not None:
                tg = _target(fn)
                mi.setTarget_(tg)
                keep.append(tg)
            sub.addItem_(mi)
        return sub

    def _chip_menu(anchor=None) -> None:
        """点胶囊：弹**原生 `NSMenu`** —— 每一项一行 + 分隔线 + 两个勾选项。**主线程**。

        点哪一项就做它现在做的事（`on_ready_click` 原样复用 —— 那四条路一个都没重写）。
        ⚠️ 菜单项的 target 是**弱引用**：不挂住就是「点了没反应，也不报错」→ 挂到 `S` 上。
        """
        from AppKit import NSMenu, NSMenuItem
        b = anchor if anchor is not None else chip.get("btn")
        if b is None:
            return
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        keep: list = []
        for it in list(ready_by_key.values()):
            key = it.get("key", "")
            mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                ready_item_text(it), "act:", "")
            sub = _models_submenu(keep) if key == "models" else None
            if sub is not None:
                mi.setSubmenu_(sub)
            elif key == "models":
                mi.setEnabled_(False)          # 都齐了 / 正在下：这一行只是状态
            else:
                tg = _target(lambda k=key: on_ready_click(k))
                mi.setTarget_(tg)
                mi.setAction_("act:")
                keep.append(tg)
            menu.addItem_(mi)
        menu.addItem_(NSMenuItem.separatorItem())
        # ⭐ 2026-11-29 Owen：云端转写 / 测试模式 / 功能介绍搬进「设置」窗（`settings_panel`），
        #    菜单只留「要处理的项」+ 一条「设置…」入口（⌘, 是 Mac 上设置的惯例快捷键）
        si = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("设置…", "act:", ",")
        tg = _target(_open_settings)
        si.setTarget_(tg)
        keep.append(tg)
        menu.addItem_(si)
        S["chip_menu_targets"] = keep      # ⚠️ 弱引用：得活到菜单关掉之后
        popup_menu(menu, b)

    def _open_settings() -> None:
        """「设置…」：全局开关和配置集中的那个窗（`settings_panel`）。**主线程**。

        开关的回调要回答「存下来没有」（False → 设置窗里的开关弹回去）：复用菜单原来那两条路，
        它们自己会写盘、写状态行、失败不翻。按钮类（选文件夹 / 填 key / 下载）原样复用。
        """
        import settings_panel
        old = S.pop("settings_card", None)
        if old:
            try:
                old["close"]()
            except Exception:                              # noqa: BLE001
                pass

        def set_cloud(on: bool) -> bool:
            if on != ca_on[0]:
                _toggle_cloud_asr()
            return ca_on[0] == on

        def set_test(on: bool) -> bool:
            if on_test_mode is None:
                return False
            if on != tm_on[0]:
                toggle_test_mode()
            return tm_on[0] == on

        def models_fix() -> None:
            on_ready_click("models")

        import ui_prefs
        prefs = ui_prefs.read(root=state_root)

        def set_draft(on: bool) -> bool:
            ok = _draft_write(on)
            if ok:
                _status("本地草稿识别：" + ("开（下节课生效）" if on else "关（下节课生效）"))
            return ok

        def set_on_top(on: bool) -> bool:
            return ui_prefs.write("on_top", bool(on), root=state_root)

        def set_show_zh(on: bool) -> bool:
            return ui_prefs.write("translate", "both" if on else "en", root=state_root)

        def set_diarize(on: bool) -> bool:
            return ui_prefs.write("diarize", bool(on), root=state_root)

        eng = ready_by_key.get("engine") or {}
        mod = ready_by_key.get("models") or {}
        if mod.get("state") == "todo":
            m_act = "下载"
        elif mod.get("offer_draft") and mod.get("state") != "busy":
            m_act = "下载识别模型"
        else:
            m_act = ""
        groups = settings_panel.rows(
            vault=_vault_now(state_root),
            engine_text=("已配好 · 云端翻译" if eng.get("state") == "ok"
                         else "还没填通行码 / key —— 不填只有英文字幕"),
            engine_ok=eng.get("state") == "ok",
            models_text=(ready_short(mod) or "已就绪") if mod else "—",
            models_action=m_act,
            cloud_on=ca_on[0], cloud_locked=bool(cloud_asr_locked) or on_cloud_asr is None,
            cloud_tip="定稿英文送云端识别，更准；关掉后音频不出这台 Mac",
            test_on=tm_on[0] if on_test_mode is not None else None, has_tour=True,
            draft_on=_draft_read(), draft_ready=_draft_model_ready(),
            on_top=prefs["on_top"], show_zh=prefs["translate"] == "both", diarize=prefs["diarize"])
        card = settings_panel.build(groups, {
            "vault": _open_vault_picker, "engine": _open_key_entry, "models": models_fix,
            "cloud": set_cloud, "test": set_test if on_test_mode is not None else None,
            "tour": lambda: show_tour(root=state_root),
            "draft": set_draft, "on_top": set_on_top, "show_zh": set_show_zh, "diarize": set_diarize,
        }, over=win)
        if card:
            S["settings_card"] = card

    def on_chip_click() -> None:
        """点标题行那颗胶囊。**主线程**。

        ⚠️ 形态**当场重算**（不是读建面板时那一份）—— 下载中途状态变了，
           胶囊可能已经从「一项」变成「已就绪」，两条路的动作不一样。
        """
        _text, kind, key = ready_chip(list(ready_by_key.values()))
        if kind == "one":
            on_ready_click(key)            # 只有一项 → 点一下就修，**不弹菜单**
        else:
            _chip_menu()

    def on_ready_click(key: str) -> None:
        """修某一项 —— 胶囊自己（「只有一项」那一档）和菜单里的那一行都走这里。

        ⚠️ 这是 AppKit 主线程回调（按钮 action）：**只许置标志 / 起线程 / 打印**，
           不许在这儿联网、sleep、下载 —— 同 `overlay._ask` 上方那条纪律。
        """
        if key == "mic":
            try:
                import notice
                if notice.mic_permission() == "denied":
                    notice.open_mic_settings()
                    _status("已打开系统设置 —— 在「隐私与安全性 → 麦克风」里打开 ClassLive")
                    return
            except Exception:                              # noqa: BLE001
                pass
            _status("麦克风没问题就不用管它；被拒时点这里会打开系统设置")
        elif key == "models":
            # ⚠️ 2026-10-16：胶囊「只有一项」那一档点它就是**修它**（不是先弹菜单）——
            #    菜单里模型那几项现在挂在胶囊菜单的「语音模型」子菜单上。
            if ready_by_key.get("models", {}).get("state") == "todo":
                _download_required()
            elif ready_by_key.get("models", {}).get("offer_draft"):
                _download_draft()
            else:
                _download_required()
        elif key == "update":
            _on_update_click()
        elif key == "engine":
            # ⚠️ 2026-09-30 起**真的能点了** —— 之前在的那句注释写着
            #    「这一版**只说明，不做**…不假装能点」。现在开一个填 key 的框。
            _open_key_entry()
        elif key == "vault":
            _open_vault_picker()

    if ready_items:
        # ── 标题行：就绪胶囊（`PLAN-396` §1）──────────────────────────
        # ⚠️ x 由**实测的标题宽**推出来（标题旁边，不是固定坐标）—— 标题改字也不会压到它。
        _probe_lbl = panel.make_label(PANEL_TITLE, NSMakeRect(0.0, 0.0, 10.0, 24.0),
                                      15.0, bold=True)
        _probe_lbl.sizeToFit()
        chip_x = PAD + BRAND_ICON + 6.0 + float(_probe_lbl.frame().size.width) + CHIP_GAP
        # ⚠️ 右沿必须停在搜索框左边再留 10pt —— 胶囊再长也不许挤到搜索框上去
        #    （`chip_fit` 就按这个上限裁）。
        chip["max_w"] = max(CHIP_MIN_W,
                            (PAD + WIDTH - 2 * PAD - SEARCH_W - HEAD_TOOLS_W - 10.0) - chip_x)
        _btn = panel.make_button(
            NSMakeRect(chip_x, h - PAD - TITLE_H + 2.75, CHIP_MIN_W, CHIP_H))
        _btn.setBordered_(False)
        # ⚠️ **中性的胶囊**：一层很淡的白底 + 细描边。不画绿点/红点 ——
        #    状态由文字与 ▾ 说（`ready_item_text` 上方那条 HIG）。
        _btn.setWantsLayer_(True)
        _btn.layer().setCornerRadius_(CHIP_H / 2.0)
        _btn.layer().setBackgroundColor_(
            NSColor.whiteColor().colorWithAlphaComponent_(CARD_FILL_A).CGColor())
        _btn.layer().setBorderWidth_(HAIRLINE)
        _btn.layer().setBorderColor_(
            NSColor.whiteColor().colorWithAlphaComponent_(CARD_LINE_A).CGColor())
        _btn.setFont_(NSFont.systemFontOfSize_(12.0))
        try:
            _btn.setContentTintColor_(NSColor.whiteColor().colorWithAlphaComponent_(0.92))
            _btn.setAlignment_(1)                       # 居中
            # ⚠️ 裁字正路是 `chip_fit`（判据盖得住）；这条只是 AppKit 侧的最后一道保险。
            _btn.cell().setLineBreakMode_(4)            # NSLineBreakByTruncatingTail
            _btn.cell().setTruncatesLastVisibleLine_(True)
        except Exception:                               # noqa: BLE001
            pass
        chip["btn"] = _btn
        _chip_t = _target(on_chip_click)
        _btn.setTarget_(_chip_t)
        _btn.setAction_("act:")
        # ⚠️⚠️ target 必须**活到面板结束**：`setTarget_` 是弱引用，
        #     挂在局部变量上 → `_build` 一返回就被回收 → **点了没反应，也不报错**
        #     （2026-09-28 实测过同形的坑）。
        # ⚠️⚠️ **别把 target 存进 `chip` 那个 dict**（`chip["targets"] = [...]`）：
        #     那会造出一个 `target → _fn → 闭包 → chip → target` 的环，而环里有一个
        #     PyObjC 实例 —— `gc` 穿不过它，于是**每次开面板漏一颗 target**
        #     （2026-10-16 本机实测：`tests/test_panel.py` ⑧ 3 轮 4 颗 / 9 轮 13 颗）。
        #     只挂 `S`（`do_close` 里有一个统一的断环表）就没有这个环。
        S["chip_targets"] = [_chip_t]
        ve.addSubview_(_btn)
        _refresh_chip()

        if vault_auto_msg:
            # ⚠️ 走 `callAfter` 排队：这一行还在 `build()` 里跑，而 `S["panel"]`
            #    要到 build 返回前才挂上（`_status` 查的是"当前面板"）——
            #    直接调会写进上一个面板或写进空气。排到 run loop 起来之后再落。
            try:
                from PyObjCTools import AppHelper
                AppHelper.callAfter(_status, vault_auto_msg)
            except Exception:                              # noqa: BLE001
                pass

    # ── 开课面板上的小卡（「已更新到 X」/「有新版本」/「推荐下载识别模型」）──────────
    #    ⭐ 2026-10-14 作者定：三张卡同一个画法（`whatsnew.build`），**一次只出一张**，排队；
    #       关掉一张再出下一张。开课 / 关面板时整队收掉（`_close_offer`）。
    def _close_offer() -> None:
        xp = S.pop("xmas_proc", None)                      # 点 🎄 起的那次重播：开课 / 关面板一起收
        if xp is not None:
            try:
                xp.kill()
            except Exception:                              # noqa: BLE001
                pass
        sc = S.pop("settings_card", None)                  # 开课 / 关面板时设置窗一起收
        if sc:
            try:
                sc["close"]()
            except Exception:                              # noqa: BLE001
                pass
        S.pop("card_queue", None)
        S.pop("card_trash", None)
        S.pop("offer_kind", None)
        S.pop("offer_make", None)
        c = S.pop("offer_card", None)
        if c:
            try:
                c["close"]()
            except Exception:                              # noqa: BLE001
                pass

    def _pump_cards() -> None:
        if S.get("offer_card"):
            return
        q = S.get("card_queue") or []
        while q:
            kind, make = q.pop(0)
            c = make()
            if c:
                S["offer_card"], S["offer_kind"], S["offer_make"] = c, kind, make
                return

    def _card_done(fn):
        """卡上按钮的回调：先让出「当前卡」的位置，再干正事，下一轮 runloop 出队里的下一张。"""
        def go() -> None:
            # ⚠️ 卡不能当场放掉：这正在它自己按钮的跟踪循环里（同 `_later` 那条）→ 先挪进回收篮，
            #    关面板 / 开课时（`_close_offer`）一起放
            S.setdefault("card_trash", []).append(S.pop("offer_card", None))
            S.pop("offer_kind", None)
            S.pop("offer_make", None)
            fn()
            _later(_pump_cards)
        return go

    def _queue_card(kind: str, make, *, preempt: tuple = ()) -> None:
        """排一张卡。`make()` 返回 `whatsnew.build` 的产物（失败 None = 跳过）。
        `preempt`：当前显示的是这几种就先收掉它、排到这张后面（「有新版本」比「已更新」要紧）。"""
        q = S.setdefault("card_queue", [])
        if S.get("offer_kind") == kind or any(k == kind for k, _ in q):
            return
        if S.get("offer_kind") in preempt:
            c = S.pop("offer_card", None)
            pk, pm = S.pop("offer_kind", None), S.pop("offer_make", None)
            if c:
                try:
                    c["close"]()
                except Exception:                          # noqa: BLE001
                    pass
            q.insert(0, (kind, make))
            if pm is not None:
                q.insert(1, (pk, pm))
        else:
            q.append((kind, make))
        q.sort(key=lambda it: it[0] == "xmas")            # 圣诞动画永远最后（稳定排序，其余顺序不变）
        _pump_cards()

    def _updated_card() -> None:
        """升级后第一次打开面板：「已更新到 X」+ 这几版的看点（每版一次）。主线程。

        ⭐ 取代课上悬浮窗旁边那张长日志卡（2026-10-14 作者：「取消原来的更新日志」）。
        判据 `whatsnew.updated_from`（全新安装 / 降级 / 同版都不弹）；弹之前就把 `.update-seen`
        写成当前版本 —— 每版只弹一次，不管点没点「知道了」。
        """
        import changelog
        import whatsnew
        root = pathlib.Path(__file__).resolve().parent
        try:
            cur = (root / "VERSION").read_text(encoding="utf-8").strip()
            text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        except OSError:
            return
        fp = whatsnew.seen_flag_path()
        try:
            seen = fp.read_text(encoding="utf-8").strip() if fp.exists() else ""
        except OSError:
            seen = ""
        start = whatsnew.updated_from(seen, cur, changelog.versions(text))
        if seen != cur and (start or not seen):
            try:
                fp.write_text(cur, encoding="utf-8")        # 全新安装：种下，下次升级才有起点
            except OSError:
                pass
        gs = changelog.groups(text, start, cur) if start else []
        if not gs:
            return
        _queue_card("updated", lambda: whatsnew.build(
            f"已更新到 {cur}", f"自 {start} 以来的更新", gs, icon="sparkles",
            buttons=[("完整更新日志", _card_done(lambda: whatsnew._open(whatsnew.release_url())),
                      "secondary"),
                     ("知道了", _card_done(lambda: None), "primary")], over=win))

    def _draft_card() -> None:
        """本地识别模型（Nemotron）没装 → **推荐**一次。主线程。

        ⚠️ **2026-11-20（桌面 D1）之后它是可选的**（Owen 改口）：没装也能上课，全走云端。
           所以这张卡的口气是「推荐」，不是「必装」—— 好处一句话说清：
           **断网 / 云端识别失败时仍有英文转录**（草稿不再回改是附带的）。
        ⚠️ 「稍后」= 真的不下（Owen 2026-11-20 选 B）：下课退出 / 关面板时**不再**静默下 464 MB；
           下次打开面板还没装就再提一次。
        ⚠️ `CLASSLIVE_DRAFT_ENGINE=off` 的人不提醒（`ready.draft_wanted` → `_draft_wanted`）。
        """
        if S.get("downloading"):
            return
        try:
            import doctor
            import models as models_mod
            if doctor.model_present(models_mod.NEMOTRON.path) or not _draft_wanted():
                return
            size = models_mod.NEMOTRON.size
        except Exception:                                  # noqa: BLE001
            return
        import whatsnew
        _queue_card("draft", lambda: whatsnew.build(
            "推荐下载：识别模型（464 MB）", "断网时也能有英文转录",
            # ⚠️ body 是纯文本，不渲染 Markdown —— 别写 `**`（11-20 截图里星号原样露出来）。
            body=(f"平时字幕走云端。装上之后，断网或云端识别出问题时也还有英文转录；"
                  f"课上的中文草稿也基本不再改来改去（实测回改 5.7% → 0.6%）。"
                  f"下载{size.replace(' MB', '\u00a0MB')}，最好连着 Wi-Fi。"),   # 不间断空格：数字和 MB 不折开
            note="不装也能正常上课（全走云端）。点「现在下载」才会下，下节课生效。",
            buttons=[("稍后", _card_done(lambda: _status("好，先不下（顶上「语音模型」那格随时能下）")),
                      "secondary"),
                     ("现在下载", _card_done(_download_draft), "primary")],
            over=win))

    def _offer_card(offer: dict, gen) -> None:
        """查到新版本 → 「有新版本」卡：分版本、带标签的看点 +「稍后」/「立即更新」。主线程。

        ⭐ 2026-10-14 作者：**不管怎么选，退出之后都自动装**。所以卡一出来就记下同意
           （`defer_to_exit`）—— 这也盖住了 `manual` 版本：用户已经在卡上看过这几版的说明了。
           「稍后」只是关卡；直接开课也一样（卡跟着收掉）。
        ⚠️ 每次打开面板、只要还有新版本就弹（作者：这版是必要的更新）；装上了自然不再弹。
        """
        if _stale(gen, "update_gen"):
            return
        import update as update_mod
        import whatsnew
        latest, cur = offer.get("latest", ""), offer.get("current", "")
        if latest:
            update_mod.defer_to_exit(latest)
        gs = offer.get("groups") or []

        def now() -> None:
            S.pop("card_queue", None)                      # 更新完面板会重开，排着的卡不用出了
            _run_update()

        _queue_card("available", lambda: whatsnew.build(
            f"有新版本 {latest}", f"自 {cur} 以来的更新", gs, icon="sparkles",
            body="" if gs else "完整说明见仓库里的 CHANGELOG.md",
            note="点「稍后」或直接开课都行：下课关掉 ClassLive 后会在后台自动装好。",
            buttons=[("稍后", _card_done(lambda: _status(f"好 —— 下课关掉后自动装 {latest}")),
                      "secondary"),
                     ("立即更新", _card_done(now), "primary")],
            over=win), preempt=("updated", "draft"))

    def _show_update(offer: dict, gen) -> None:
        """后台查完新版本，回到主线程把「更新」接进胶囊（它自己会写进那一行 / 菜单里）。

        ⭐ 2026-10-16（`PLAN-396` §3 那格）：改前是**往就绪条末尾接一颗按钮**，
           现在是**接进 `ready_by_key`** → 胶囊当场重画。选「接进来」而不是「另立一颗常驻的」，
           理由写在报告里：① 入口不丢（只有它有动作时胶囊自己会写出它 ——
           「↑ 更新 3.9.0」/「⚠ 更新 装不上」，两项以上时进「N 项要处理」）；
           ② 标题行保持「标题 + 一颗胶囊 + 搜索框」，不再有第二个控件跟搜索框抢宽度。
        """
        if _stale(gen, "update_gen"):
            return                                        # 面板已经关了 / 重开了
        it = ready.update_item(offer)
        if it is None:
            return
        S["update_offer"] = offer
        if chip.get("btn") is None:                       # 这一档没有胶囊（就绪项没算出来）
            return
        ready_by_key["update"] = it
        _refresh_chip()

    def _queue_xmas(gen) -> None:
        """圣诞开场动画（`xmas/`，2026-11-30～12-10，每天第一次）：排在所有小卡后面，前面的卡关掉才播。

        ⭐ Owen 2026-11-29：单独进程播（`xmas.launch`），这里只占卡位、等进程退出再放行下一张。
           开课 / 关面板时 `_close_offer` 调 `close` = 杀掉播放进程。节日过了删这个函数和两处调用。
        """
        if _stale(gen, "card_gen") or S.get("started") or S.get("xmas_queued"):
            return
        S["xmas_queued"] = True

        def make():
            import threading
            import xmas
            proc = xmas.launch(flag=paths.xmas_played(root=state_root))   # ⚠️ 跟面板同一个根（跑器隔离）
            if proc is None:
                return None
            card: dict = {}

            def close() -> None:
                try:
                    proc.kill()
                except Exception:                          # noqa: BLE001
                    pass
            card["close"] = close

            def gone() -> None:                            # 主线程：进程退出了，让出卡位
                if S.get("offer_card") is card:
                    S.pop("offer_card", None)
                    S.pop("offer_kind", None)
                    S.pop("offer_make", None)
                    _pump_cards()
            threading.Thread(target=lambda: (proc.wait(), _later(gone)), daemon=True,
                             name="xmas-wait").start()
            return card
        _queue_card("xmas", make)

    if on_start is not None:
        # 「已更新到 X」/「识别模型还没装（推荐）」：
        # 本地就能判断，面板一出来就排上（下一轮 runloop，面板先上屏）
        card_gen = S["card_gen"] = object()
        _later(lambda: None if _stale(card_gen, "card_gen") else _updated_card())
        _later(lambda: None if _stale(card_gen, "card_gen") else _draft_card())
        # 圣诞动画：等查更新那边先出卡（「有新版本」要排在它前面），最多等 4 s；没有查更新就直接排
        S.pop("xmas_queued", None)
        if ready_items:
            try:
                from PyObjCTools import AppHelper
                AppHelper.callLater(4.0, _queue_xmas, card_gen)
            except Exception:                              # noqa: BLE001
                pass
        else:
            _later(_queue_xmas, card_gen)

    if on_start is not None and ready_items:
        # ⚠️ 只在**开课前**的面板上查（上课中从菜单栏打开的那档 `on_start=None` 不查：课在录，不该更新）。
        # ⚠️ `offer()` 会联网（git fetch，断网时最多等 TIMEOUT 秒）→ 后台线程；查不到 = 不显示。
        upd_gen = S["update_gen"] = object()

        def _probe_update() -> None:
            try:
                import update as update_mod
                offer = update_mod.offer()
            except Exception:                              # noqa: BLE001
                _later(_queue_xmas, card_gen)
                return
            if offer.get("kind") != "available":
                _later(_queue_xmas, card_gen)              # 没有「有新版本」卡 → 圣诞动画不用再等
            if offer.get("kind", "none") != "none":
                _later(_show_update, offer, upd_gen)      # 就绪条末尾那一格（先接上：卡片的「现在更新」要用它）
            if offer.get("kind") != "available":
                return
            # ⭐⭐ 3.11.6（Owen 2026-11-17）：**开课前面板查出新版本 → 条件满足就当场装**。
            #    原来只在退出时装，而作者/朋友的版本常常发在两节课之间 —— 开课那次根本不触发。
            #    判据是纯函数（`update.panel_auto_install`），逐条可单测；这里只负责接线。
            try:
                steps = update_mod.pending_steps()
            except Exception:                              # noqa: BLE001
                steps = None                               # 算不出 -> 不自动装（fail-closed）
            plan = update_mod.panel_auto_install(offer, steps=steps,
                                                started=bool(S.get("started")))
            if not plan["go"]:
                if plan.get("why"):
                    # 没自动装也要留一句（「查到了、为什么没装」同样是排查要的痕迹）
                    try:
                        update_mod._log(f"面板没自动装：{plan['why']}")
                    except Exception:                  # noqa: BLE001
                        pass
                _later(_offer_card, offer, upd_gen)
                return
            _later(_auto_install, offer, upd_gen)

        def _auto_install(offer: dict, gen) -> None:
            """主线程：开课前的自动安装。⚠️ 绝不在这里干活 —— 装是后台线程（`_run_update`）。"""
            if _stale(gen, "update_gen") or S.get("started"):
                return
            _run_update(auto_target=offer.get("latest", ""),
                        budget_s=AUTO_INSTALL_BUDGET_S)

        threading.Thread(target=_probe_update, daemon=True).start()

    # ── 卡片区（可滚动；今天 5 门课用不到，但第 6 门不该引发断崖）──────
    from AppKit import NSView, NSViewWidthSizable
    doc = _flipped_doc_class().alloc().initWithFrame_(
        NSMakeRect(0.0, 0.0, WIDTH - 2 * PAD, max(body_h, len(rs) * (CARD_H + CARD_GAP))))
    doc.setAutoresizingMask_(NSViewWidthSizable)
    sc = panel.make_scroll_view(NSMakeRect(PAD, sc_y, WIDTH - 2 * PAD, body_h))
    sc.setDocumentView_(doc)
    ve.addSubview_(sc)

    # ── 底部常驻落点条：批量归档的入口（plan §7.12）────────────────────
    # ⭐ 常驻而不是"先点按钮再弹一个拖拽框"：HIG › Drag and drop 逐字
    #    「As much as possible, support drag and drop throughout your app」；
    #    而 HIG › Modality 逐字「Present content modally only when there's a
    #    clear benefit」判了那个弹框死刑 —— 它既不是 critical information 也不是 options。
    # ⚠️ 面板高度是按卡片数长出来的，**没有"空白处"可以拖** —— 所以这条得自己占位。
    strip_holder: dict = {"view": None, "hint": [], "actions": []}
    # ⚠️ 落点条上所有按钮的 target 集中在**一个**列表里，最后一次性挂给 `strip._targets`。
    #    原来每加一颗按钮就写一次 `strip._targets = [...]` —— 那是**覆盖**：
    #    后加的会把先加的挤掉 → 先建的那颗按钮静默失效（点了没反应，AppKit 不报错，
    #    单测也全绿，因为它们测的是被调用的函数不是接线）。同 `batch_rows` 那条。
    strip_targets: list = []
    # 映射表的 `[(路径, 选择器), …]` —— ⚠️ **不能挂在卡片视图上**：`_make_batch_card`
    # 返回的是纯 `NSView`，而纯 ObjC 对象**不接受任意 Python 属性**
    # （`card._rows = rows` 会 AttributeError，而它被 `callAfter` 吞掉 → 表永远不出现。
    #  卡片那条路能挂 `_targets` 是因为 `make_drop_target` 返回的是 `objc_own` 造的
    #  **Python 子类**）。放这里，作用域与面板同生共死。
    batch_rows: list = []
    W_IN = WIDTH - 2 * PAD

    def _strip_bg(alpha, *, animate=False):
        """落点条的填充不透明度。与课卡的 `_bg` **同一档、同一实现** —— 两者是
        同一个面板上的同一类反馈（"拖到这里能收"），节奏不一致读起来就是"各动各的"。"""
        v = strip_holder.get("view")
        if v is None:
            return
        try:
            if animate:
                motion.fade_property(v.layer(), "backgroundColor", motion.FEEDBACK_S)
            v.layer().setBackgroundColor_(
                NSColor.whiteColor().colorWithAlphaComponent_(alpha).CGColor())
        except Exception:                                 # noqa: BLE001
            pass

    def _drop_enter(pb):
        # ⚠️ 判据是 `acceptable()` —— 与卡片那条**共用同一个定义点**
        #    （`extract.is_supported` 只管"能不能被抽取"，而下游还有 `.ics`→`run_import`）。
        #    原来只看 `bool(file_paths(pb))` → 文件夹、`.txt` 全高亮说"能收"，
        #    松手才在 prep 里判 unsupported（`REVIEW §9.2 #5`）。
        ok = acceptable(panel.file_paths(pb) or [])
        _strip_bg(HILITE_A if ok else CARD_FILL_A, animate=True)
        return ok

    def _drop_exit():
        _strip_bg(CARD_FILL_A, animate=True)

    def _drop_batch(paths):
        _strip_bg(CARD_FILL_A, animate=True)
        return run_batch(paths)

    strip = panel.make_drop_target(_drop_enter, _drop_batch, _drop_exit)
    strip.setFrame_(NSMakeRect(PAD, drop_y, W_IN, DROP_H))
    strip.setWantsLayer_(True)
    strip.layer().setCornerRadius_(CARD_RADIUS)
    strip.layer().setBorderWidth_(HAIRLINE)
    strip.layer().setBorderColor_(
        NSColor.whiteColor().colorWithAlphaComponent_(CARD_LINE_A).CGColor())
    strip_holder["view"] = strip
    _strip_bg(CARD_FILL_A)
    ve.addSubview_(strip)

    # ⭐ 3.11 F：**后台任务行**（落点条上方）。有任务时显示「后台生成笔记：… · 已用 …」
    #    + 一颗「停止」；没有时整行隐藏（空间常驻，见 `BG_H`）。
    #    ⚠️ 数据源是 `note_jobs.active()`（pid + 心跳判活，与恢复函数同一个定义点）——
    #       面板只读它，不改状态。刷新挂在焦点守卫那 0.5 s 的拍子上（见 `_guard_tick`），
    #       这样任务跑完/挂掉时这一行自己会消失，不会留下「生成中」的假话。
    bg_holder: dict = {"label": None, "btn": None, "tick": 0, "stems": [],
                       "root": None}
    _bg_line = panel.make_label(
        "", NSMakeRect(PAD + W_IN - 56.0 - BG_LINE_W, bg_y + 2.0, BG_LINE_W, 16.0), 11.0,
        alpha=DIM, truncate=True)
    try:
        _bg_line.setAlignment_(2)        # 右对齐：贴着「停止」；左半行留给状态字
    except Exception:                    # noqa: BLE001
        pass
    _bg_line.setHidden_(True)
    bg_holder["label"] = _bg_line
    ve.addSubview_(_bg_line)

    def _bg_stop(_sender=None):
        """停掉后台任务（**只对任务记录里的 pid 发信号**，判据在 `note_jobs.stop`）。"""
        import note_jobs as _nj
        stems = list(bg_holder.get("stems") or [])
        done = 0
        for st in stems:
            try:
                if _nj.stop(st, root=bg_holder.get("root")):
                    done += 1
            except Exception:                             # noqa: BLE001
                pass
        set_status(f"已请后台停下（{done or '已不在'} 个任务）—— 写到一半的不会丢"
                   if done else "后台任务已经不在了")
        _later(refresh)

    _bg_btn = panel.make_button(NSMakeRect(PAD + W_IN - 52.0, bg_y + 1.0, 52.0, 20.0))
    _bg_btn.setBordered_(False)
    _bg_btn.setTitle_("停止")
    _bg_btn.setAttributedTitle_(panel.tinted_title("停止", 11.0, DIM))
    _bg_tgt = panel.make_button_target(_bg_stop)
    _bg_btn.setTarget_(_bg_tgt)
    _bg_btn.setAction_("act:")
    _bg_btn.setHidden_(True)
    bg_holder["btn"] = _bg_btn
    strip_targets.append(_bg_tgt)                          # 留住 target（弱引用）
    ve.addSubview_(_bg_btn)
    # ⚠️ 读端根也跟着面板走（探针 / 判据的 `state_root` 是隔离出来的）——
    #    不传的话隔离世界里的面板会去读真 `~/.classlive/note-jobs`。
    bg_holder["root"] = state_root
    S["bg"] = bg_holder

    # ⭐ 2026-11-18 首页格子稿：这一条不再是常驻的虚线落点框 —— 它只是**动作条**
    #    （批量确认 / 搜索 / 新增课程那一行），只在那几种模式下出现（`_layout_modes`）。
    #    「拖到空白处 = 自动分到各课」交给整窗那层（`_drop_overlay`）；「选择文件…」挪到
    #    标题行的导入图标；「＋ 新增课程」挪到格子末尾那一格；测试模式只在品牌菜单里。
    strip_holder["hint"] = []

    # ── 新增课程：底部那条**自己换成**输入行（2026-09-28）────────────────
    # ⭐ 形状是 **inline row**（提醒事项那种）：点「＋」让**同一块地方**变成输入行，
    #    不弹 sheet、也不在搜索框旁边再加一个**常驻**文本框 —— 面板里那个搜索框
    #    已经是「要打字的控件」的第一个例外，不要有第二个常驻的。
    # 📌 社区做法对得上（2026-09-28 调研）：这类就地输入行的通行写法是
    #    **控件建一次、只切 `setHidden_`**，而不是每次重建一个 —— 免得输入框在
    #    "文本 ↔ 输入框"之间换身份时丢焦点。下面四个控件就是建一次、`refresh()` 切显隐。
    #    （焦点也**要等视图真进了窗口再给**，所以给焦点的是 `refresh()`，不是 `open_add()`。）
    def open_add() -> None:
        """点「＋ 新增课程」—— 让底部那条换成输入行。**只切状态，不建任何东西。**"""
        _b = S.get("batch")
        if S.get("search") is not None or (_b is not None and not _b.get("need_course")):
            # ⚠️ 与批量/搜索**互斥**：那两种模式下这条的三个状态会同时亮出来。
            #    （正常路径走不到 —— 那两种模式里 ＋ 按钮本身是藏着的。）
            # ⭐ **例外：零课程那一档**（`need_course`）—— 那时这一行正是主线动作，
            #    文件已经拖进来了，用户要建课才能往下走。
            set_status("先确认或取消手上这一批，再新增课程")
            return
        S["add"] = True
        try:
            add_field.setStringValue_("")
            add_reply.setStringValue_(ADD_HINT)
        except Exception:                                 # noqa: BLE001
            pass
        # ⚠️ 焦点交给 `refresh()` 去给，而且是**一次性**的（它 `pop` 掉这个键）——
        #    在这里直接 `makeFirstResponder_` 会落在一个**还藏着的**文本框上。
        S["_focus_add"] = True
        _later(refresh)

    def close_add() -> None:
        """收起输入行。

        ⚠️ **必须把键盘还出去**（`_release_focus`）：藏掉一个正被编辑的文本框，
           焦点守卫要等最多 0.5 秒才发现 —— 那半秒里用户在别的 app 按的键被吃掉。
           （不用恒真：`makeFirstResponder_(None)` 一调，field editor 当场就掉了。）
        ⚠️ 隐藏与重画都交给 `_later(refresh)` —— **绝不能在按钮的 action 里拆视图树**
           （`_later` 那条：NSButton 的跟踪循环还在栈上）。
        """
        _b = S.get("batch")
        if _b is not None and _b.get("need_course"):
            # ⚠️ **这个模式下这颗按钮的标题是「开始分类」**（`refresh()` 改的）——
            #    文件已经拖进来了，「取消」在这儿没有意义。
            #    ⚠️ 改标题必须和改行为在**同一条分支**上，否则会出现
            #    「按钮写着开始分类、点了却把输入行收起来」。
            _start_classify()
            return
        if S.get("add") is None:
            return
        S["add"] = None
        S.pop("_focus_add", None)
        try:
            add_field.setStringValue_("")
        except Exception:                                 # noqa: BLE001
            pass
        _later(refresh)
        _release_focus()

    def submit_add() -> None:
        """回车 / 点「新建」。**判断交给 `courses.plan_add`，这里只执行。**"""
        if S.get("add") is None:
            return
        r = courses.plan_add(add_field.stringValue(),
                             courses.list_courses(glossary, state_root=state_root))
        if r["action"] != "create":
            # 没成的时候**行留着、字留着** —— 让他就地改，别把刚敲的弄丢
            add_reply.setStringValue_(r["text"])
            return
        try:
            made = courses.create(glossary_of(r["course"]), r["course"])
        except OSError as e:
            add_reply.setStringValue_(f"建不了：{e}")
            return
        _b = S.get("batch")
        if _b is not None and _b.get("need_course"):
            # ⭐ 零课程批量模式：建完课**立刻免费分一遍**（按文件名，0 次 API），
            #    然后**留在输入行里**让用户接着建下一门 —— 别把他踢出去。
            set_status(f"建好了：{r['course']} —— 名字里带它的课件已经归好，"
                       f"继续建下一门，或点「开始分类」")
            _recode_pending()
            return
        close_add()                       # ⚠️ 它自己会 `_later(refresh)`
        set_status(f"{'建好了' if made else '已经有'}：{r['course']}"
                   f" —— 拖课件进来，或点卡片上的「开始上课」")

    def add_course(text: str) -> None:
        """⭐ **验收跑器的程序化入口** —— 等价于「点 ＋ → 敲入 → 回车」。

        ⚠️ 与手输**走同一条路**（`submit_add`），不是另写一份判断 ——
           `start_batch` / `search` 两条也是这个理由（跑器里没有真键盘）。
        """
        if S.get("add") is None:
            open_add()
        add_field.setStringValue_(text)
        submit_add()

    # ⚠️ 三个 `def` 必须**在**建控件之前 —— `_target(close_add)` 是**提前求值**的，
    #    放到后面会 `UnboundLocalError`（它们是 `_build` 的局部名）。
    #    lambda 那几处倒是可以后置（调用时才查名），但别只对一半，读起来会以为有玄机。
    add_field, _add_focus = panel.focus_field(
        NSTextField,
        NSMakeRect(CARD_PAD, ADD_ROW_Y, W_IN - CARD_PAD - 208.0 - 8.0 - CARD_PAD,
                   BTN_H),
        radius=ADD_FOCUS_RADIUS, key="EntryAdd")
    add_field.setPlaceholderString_(ADD_PLACEHOLDER)
    add_field.setFont_(NSFont.systemFontOfSize_(13.0))
    _add_submit_t = _target(submit_add)
    add_field.setTarget_(_add_submit_t)     # ⚠️ 弱引用 —— 存进 `strip_targets` 留它
    add_field.setAction_("act:")           # ⚠️ 回车走 action —— 2026-09-28 实测过
    strip_targets.append(_add_submit_t)
    add_reply = panel.make_label(ADD_HINT, NSMakeRect(
        CARD_PAD, ADD_REPLY_Y, W_IN - 2 * CARD_PAD, 17.0), 11.0, alpha=DIM)

    _add_cancel = panel.make_button(
        NSMakeRect(W_IN - CARD_PAD - 208.0, ADD_ROW_Y, 100.0, BTN_H))
    panel.style_secondary(_add_cancel, "取消", size=12.0)
    _add_cancel_t = _target(close_add)
    _add_cancel.setTarget_(_add_cancel_t)                 # ⚠️ 弱引用 —— 靠这里留
    _add_cancel.setAction_("act:")
    # ⚠️⚠️ **Esc 靠这一行，不靠委托。** 2026-09-28 实测（真 Esc 键，CGEventPostToPid）：
    #    非激活面板里按 Esc，`controlTextDidEndEditing:` **一条都不触发**；
    #    同一个框上真 Return 键**会**触发（movement=0x10）且 action 也响。
    #    ⚠️ 网上流行的那句「movement == 0 就是用户按了 Esc」**连值都是错的** ——
    #    本机 SDK 一手（`AppKit/…/Headers/NSText.h:166-174`）逐字：
    #      `NSTextMovementReturn = 0x10` · **`NSTextMovementCancel = 0x17`** · `Other = 0`，
    #    而 0 那档的注释写着「movements that do not fall under any of the other values」。
    #    （我实测到的 movement=0 全部来自「焦点被挪走」—— 正好对上 `Other`。）
    #    换 `cancelOperation:` 也不行：`NSResponder.h:132` 逐字「NSResponder does not
    #    implement any of them. NSTextView implements a certain subset」，
    #    而整个 AppKit 头目录里 `cancelOperation` **只出现一处**（NSResponder.h:266 的协议声明）
    #    —— 实测调它确实抛 unrecognized selector。
    #    → 而「取消按钮设 `\x1b` 键等价」是 macOS 自己的机制（NSAlert 文档逐字：
    #      any button titled "Cancel" has a key equivalent of Escape），**当场就响**。
    #    ⚠️ 它藏起来时还吃不吃 Esc **没有可靠来源**（Apple 那句 "whether the view is hidden"
    #      讲的是 key view loop，不是 `performKeyEquivalent:`，别混用）——
    #      靠 `close_add()` 开头的空判兜住，行为上是无害的。
    _add_cancel.setKeyEquivalent_("\x1b")
    strip_targets.append(_add_cancel_t)

    _add_ok = panel.make_button(
        NSMakeRect(W_IN - CARD_PAD - 100.0, ADD_ROW_Y, 100.0, BTN_H))
    panel.style_primary(_add_ok, "新建", size=12.0)
    _add_ok_t = _target(lambda: submit_add())
    _add_ok.setTarget_(_add_ok_t)                         # ⚠️ 弱引用 —— 靠这里留
    _add_ok.setAction_("act:")
    strip_targets.append(_add_ok_t)

    strip_holder["add_widgets"] = [add_field, add_reply, _add_cancel, _add_ok]
    # ⚠️ 单独留一份引用：**零课程模式**要把它的标题改成「开始分类」——
    #    那一档下文件已经拖进来了，「取消」没有意义（见 `close_add`）。
    strip_holder["add_cancel"] = _add_cancel
    for _v in strip_holder["add_widgets"]:
        _v.setHidden_(True)                               # 默认不出现
        strip.addSubview_(_v)

    def _pick_batch_files():
        from AppKit import NSOpenPanel
        p = NSOpenPanel.openPanel()
        p.setAllowsMultipleSelection_(True)
        p.setCanChooseDirectories_(True)                  # 文件夹走 expand()
        p.setMessage_("选一堆课件 —— 会自动分到各课")
        if p.runModal() == 1:                             # NSModalResponseOK
            run_batch([str(u.path()) for u in p.URLs()])

    # ⭐ 导入（选一堆课件 / 课表 → 批量归档）：标题行，搜索框右边、关闭左边。
    _pick_btn = _icon_button(
        NSMakeRect(WIDTH - PAD - 2 * HEAD_BTN - 4.0, h - PAD - TITLE_H + 4.0, HEAD_BTN, HEAD_BTN),
        "doc.badge.plus", "导入课件 / 课表…")
    _pick_t = _target(_pick_batch_files)
    _pick_btn.setTarget_(_pick_t)                         # ⚠️ 弱引用 —— 靠这里留
    _pick_btn.setAction_("act:")
    strip_targets.append(_pick_t)
    ve.addSubview_(_pick_btn)

    # ⚙ 设置（Owen 2026-11-30「设置的入口在哪里？」——原来只藏在品牌菜单里）：导入图标左边。
    _gear_btn = _icon_button(
        NSMakeRect(WIDTH - PAD - 3 * HEAD_BTN - 8.0, h - PAD - TITLE_H + 4.0, HEAD_BTN, HEAD_BTN),
        "gearshape", SETTINGS_TITLE)
    _gear_t = _target(lambda: _open_settings())
    _gear_btn.setTarget_(_gear_t)                         # ⚠️ 弱引用 —— 靠这里留
    _gear_btn.setAction_("act:")
    strip_targets.append(_gear_t)
    ve.addSubview_(_gear_btn)

    # 🎄 重播圣诞动画（Owen 2026-11-30）：设置齿轮左边；季节外不建（`xmas.replay_ok`）。
    def _xmas_replay() -> None:
        old = S.get("xmas_proc")
        if old is not None and old.poll() is None:
            return                                        # 正在播，别叠第二个
        try:
            import xmas
            S["xmas_proc"] = xmas.replay()
        except Exception:                                  # noqa: BLE001
            S["xmas_proc"] = None
    if xmas_on:
        # 白色线条图标、跟导入 / 关闭同一套（Owen 2026-11-30：「设置成白的，不要颜色」）
        _xmas_btn = _icon_button(NSMakeRect(WIDTH - PAD - 4 * HEAD_BTN - 12.0,
                                            h - PAD - TITLE_H + 4.0, HEAD_BTN, HEAD_BTN),
                                 "", XMAS_TITLE)
        try:
            _xmas_btn.setImage_(_xmas_tree_image())
            _xmas_btn.setImagePosition_(1)                 # NSImageOnly
        except Exception:                                  # noqa: BLE001 画不出来 → 留文字标题
            pass
        _xmas_t = _target(_xmas_replay)
        _xmas_btn.setTarget_(_xmas_t)
        _xmas_btn.setAction_("act:")
        strip_targets.append(_xmas_t)
        ve.addSubview_(_xmas_btn)
        S["xmas_btn"] = _xmas_btn

    # ⚠️ **一次性挂上**（见 `strip_targets` 的说明）—— 别在上面每一处各写一遍。
    strip._targets = strip_targets

    def _batch_buttons():
        """批量模式下的动作区 —— **与提示**同一块地方**换着显示**（位置固定、永远看得见）。

        ⚠️ 不放进映射卡里：卡比视口高时按钮会滚出屏幕。
        """
        out = []
        for title, fn, x, w, primary in (
                # 主按钮在最右（macOS 惯例；2026-10-13 全面板统一）
                ("取消", _cancel_batch, W_IN - CARD_PAD - 100.0 - 8.0 - 100.0, 100.0, False),
                ("确认", _confirm_batch, W_IN - CARD_PAD - 100.0, 100.0, True)):
            b = panel.make_button(
                NSMakeRect(x, (DROP_H - BTN_H) / 2.0, w, BTN_H))
            (panel.style_primary if primary else panel.style_secondary)(b, title, size=12.0)
            t = _target(fn)
            b.setTarget_(t)
            b.setAction_("act:")
            b.setHidden_(True)
            strip.addSubview_(b)
            out.append((b, t))
        return out

    status_holder: dict = {"label": None}

    def set_status(text):
        """把状态行写成 `text`，并把它点亮成纯白。

        ⚠️⚠️ **这里刻意只有一个参数。** 原来有个 `alpha=1.0`，而调用点从 2026-09-29
           （`610dddf`）起一直按「显示秒数 / `0` = 不自动消失」的语义往那儿传
           —— 本函数**从来没有过计时逻辑**，于是那三处 `, 0)` 把文字设成了**全透明**：
           状态行一片空白（「正在验证…」和课表推测的理由用户根本看不见）。
           2026-10-12 全仓审查核实、逐点改掉。
           → **语义只留一种：状态文字一律可见。** 真要做「几秒后消失」，
             得先把那个计时器写出来，别再用一个不肯定的位置参数去暗示它。
        """
        lb = status_holder.get("label")
        if lb is None:
            return
        try:
            lb.setTextColor_(NSColor.whiteColor())
            # ⭐ 2026-10-18：换字走 `motion.render_status` —— 旧词上移淡出 / 新词从下方
            #    淡入（交叉淡换）；「还在跑」（尾部「…」）的状态词尾巴挂三颗静默点。
            #    ⚠️ 判据（⑲c）钉着本函数**只许一个实参** —— 别加 `running=` 之类的参数。
            motion.render_status(lb, text)
            lb.setHidden_(not str(text or "").strip())   # 空着时别挡住最底一行格子的点击
        except Exception:                                 # noqa: BLE001
            pass
        _fs = S.get("foot_sync")
        if _fs is not None:
            _fs()

    # ── 键盘焦点：**只允许在真的编辑时持有**（不变量，抄 overlay）────────
    # ⚠️ 判据本体在模块级 `_win_is_editing` / `_win_release_focus`（见文件末尾那段：守卫的
    #    每一拍必须是**模块级函数**，否则 `callLater` 会把它连同闭包一起挂在 run loop 上
    #    → 每开一次面板钉住一棵视图树）。这里只留一个薄包装给本函数体里的调用点用。
    def _release_focus() -> None:
        _win_release_focus(win)

    # ── 全库搜索（`find.search`，plan §2.3）──────────────────────────
    def run_search(q: str):
        """标题行搜索框回车 → 全库搜。**只读**，不改任何文件。"""
        q = (q or "").strip()
        import hidden_switch
        said = hidden_switch.handle(q)           # 上课中打暗号：只换识别模型，不搜
        if said is not None:
            set_status(said)
            return
        if not q:
            S["search"] = None
            set_status("已清除搜索")
            _later(refresh)
            return
        # ⚠️ 捕获**这一代**的对象（2026-10-01 质量审查：四处代际守卫收敛成 `_stale`）
        gen = S["search"] = {"q": q, "hits": [], "total": 0, "truncated": False,
                             "busy": True, "err": "", "open": None, "open_text": None}
        # ⚠️⚠️ **两个模式必须真互斥**（2026-09-29 修）。它们各从自己的入口进、
        #    不共用一个状态位，而 `refresh` 里是按 `ics → 搜索` 的顺序挨个 `return` 的
        #    —— 所以只设 `S["search"]` 是**不够**的：在导入卡上敲回车，`refresh` 会先撞上
        #    前面那支并 `return`，状态行报「命中 N 处」而屏上**毫无变化**。
        #    ⚠️ 选「进来就清掉另一个」而不是「把搜索那支提到最前」：后者要搬代码块，
        #       而且会让屏上优先级与实际入口脱节。
        #    （原来还有第三个「课次」模式，2026-10-13 随功能一起删了。）
        S["ics"] = None
        set_status(f"搜「{q}」…")
        _later(refresh)

        def work():
            try:
                import find as find_mod
                r = find_mod.search(q, limit=SEARCH_LIMIT)
                got = {"hits": r.hits, "total": r.total, "truncated": r.truncated}
            except Exception as e:                            # noqa: BLE001
                got = {"hits": [], "total": 0, "truncated": False,
                       "err": f"{type(e).__name__}: {e}"}
            if _stale(gen, "search"):                         # 期间又搜了别的 / 清掉了
                return
            gen.update(got)
            gen["busy"] = False
            from PyObjCTools import AppHelper
            AppHelper.callAfter(_search_ready)

        threading.Thread(target=work, daemon=True).start()

    def toggle_hit(i: int):
        """点一条命中：**就地展开 / 收起**那段原文（`find.read`）。

        ⚠️ 这是「命中的路径只是个提示，读全文是另一步」那半 —— 本仓库
           `find.read` 的 docstring 逐字引的就是 `silverstein/minutes` 的成例。
        ⚠️ 展开的是**会话/笔记原文**，不是 `find` 给模型的那种带抬头与截断警告的格式：
           面板只要「这一句的前后文」。
        """
        s = S.get("search")
        if not s or s.get("busy"):
            return
        if s.get("open") == i:
            s["open"], s["open_text"] = None, None
            _later(refresh)
            return
        hits = s.get("hits") or []
        if not (0 <= i < len(hits)):
            return
        import find as find_mod
        h = hits[i]
        try:
            s["open_text"] = clean_read_text(find_mod.read(h.path, *read_span(h.line)))
        except Exception as e:                                # noqa: BLE001
            s["open_text"] = f"⚠ 读不了这份原文：{type(e).__name__}: {e}"
        s["open"] = i
        _later(refresh)

    # ── 课表导入（把 `.ics` 拖进来）──────────────────────────────────
    def run_import(files: list):
        """⭐ **先解析给你看清楚，确认了才建课** —— 这一步一个字节都不落盘。

        ⚠️ **批量必确认**：业界对批量动作的通行做法，而且 Google / Apple 的日历
           导入**都没有撤销功能**（调研核过）→ 猜错了只能自己收拾。
        ⚠️ 解析在工作线程里（读文件 + 可能上兆的字节）。
        """
        # ⭐ 代际守卫（2026-10-01 审查 #13，同 `run_search` 那条）：把**这一代**的
        #    状态对象抓在手里 —— 取消/重拖会把它整个换掉，旧线程回来时**认对象**，
        #    不许 `S.get("ics")` 抓到新一代再覆盖（那会用旧批结果盖新批，
        #    确认后可能建错课）。
        gen = S["ics"] = {"rows": [], "warn": [], "slots": {}, "busy": True, "err": ""}
        _later(refresh)

        def work():
            keep: dict = {}
            try:
                known = courses.list_courses(glossary, state_root=state_root)
                rows, warn = [], []
                for f in files:
                    data = pathlib.Path(str(f)).read_bytes()
                    got, w = T.parse(data)
                    warn.extend(w)
                    for c in got:
                        r = ics_course_row(c, known=known)
                        rows.append(r)
                        # ⭐ 把**时段**留下来 —— 导入完 `.ics` 就扔的话，
                        #    §5.4.4 那个预选**没有数据源**（作者 2026-09-29 发现的缺口）。
                        if r["state"] != "bad":
                            keep.setdefault(r["want"], []).extend(c.slots)
                res = {"rows": rows, "warn": warn, "slots": T.dump(sorted(keep.items()))}
            except Exception as e:                            # noqa: BLE001
                res = {"rows": [], "warn": [],
                       "err": f"{type(e).__name__}: {e}"}
            if _stale(gen, "ics"):                            # 这一代已被取消/重拖顶掉
                return
            gen.update(res)
            gen["busy"] = False
            from PyObjCTools import AppHelper
            AppHelper.callAfter(refresh)

        threading.Thread(target=work, daemon=True).start()

    def confirm_import():
        """确认 → 真的建课。**只建 `state == "new"` 那些**（已有的跳过、坏的跳过）。"""
        s = S.get("ics")
        if not s or s.get("busy"):
            return
        made, failed = [], []
        for r in s.get("rows") or []:
            if r["state"] != "new":
                continue
            try:
                if courses.create(courses.glossary_file(glossary, r["want"]), r["want"]):
                    made.append(r["want"])
                else:
                    failed.append(r["want"])      # `"x"` 模式撞上已存在 → 没建成
            except Exception as e:                            # noqa: BLE001
                # ⚠️ 一门坏不影响其余，但**必须计数**（2026-10-01 审查 #14）：
                #    原来 `pass` 掉，状态行的「新建 N 门 + 跳过 M 门」对不上总数，
                #    用户看不出有一门消失了 —— 与下面那句注释自己的承诺相矛盾。
                failed.append(r["want"])
                print(f"⚠ 建课失败 {r['want']}：{type(e).__name__}: {str(e)[:60]}")
        S["ics"] = None
        # ⭐ **把时段存下来** —— 这是预选（§5.4.4）唯一的数据源。
        #    ⚠️ 只在用户**点了确认**之后写（前面一直没落盘）。
        if s.get("slots"):
            try:
                import store
                store.save_json(paths.timetable(root=state_root), s["slots"])
                S["likely"] = _likely()             # 立刻生效，不用重开面板
            except Exception as _e:                            # noqa: BLE001
                print(f"⚠ 课表存不下来（预选会没有数据源）：{_e}")
        # ⚠️ 有几个没建成也要说 —— 别让"新建了 3 门"读起来像"4 门都成了"
        _skip = len([r for r in (s.get("rows") or []) if r["state"] != "new"])
        set_status(f"新建了 {len(made)} 门课" +
                   (f"，跳过 {_skip} 门" if _skip else "") +
                   (f"，⚠ {len(failed)} 门没建成" if failed else ""))
        # ⚠️⚠️ **必须 `_later`**（2026-09-29 修）—— 这是导入确认卡上「新建这些课」
        #    那个 `NSButton` 的 action，同步 `refresh()` 会把 sender 所在的导入卡
        #    （连同 sender 自己）在 `NSCell` 的跟踪循环**还在栈上**时拆掉。
        #    症状见 `_later` 的说明：**主线程被占住 → 之后所有按钮都点不动**。
        _later(refresh)

    def cancel_import():
        S["ics"] = None
        _later(refresh)


    def _search_ready():
        s = S.get("search")
        if s is None:
            return
        if s.get("err"):
            set_status(f"搜索失败：{s['err']}")
        else:
            # ⚠️ 截断了就说出来 —— 别让一个被截断的结果读起来像"就这些"
            #    （`minutes` 的 retrieval.rs 逐字：截断会「let a negative result
            #    appear exhaustive when it is not」）。
            more = (f" · 只显示前 {len(s['hits'])} 条" if s.get("truncated") else "")
            set_status(f"「{s['q']}」命中 {s['total']} 处{more}")
        cur = S.get("panel")
        if cur is not None:
            cur.refresh()

    # ── 批量归档（plan §7.12）────────────────────────────────────────
    def run_batch(paths):
        """拖/选一堆文件 → 后台分类 → 映射卡。**只出建议，不写盘**（写盘归 `prep`）。

        ⭐ **零课程时一次模型都不调**（2026-09-28 加）—— 那时候选列表是空的，
        模型按 `classify.SYS` 的规矩**只能**答"都不属于"，跑 N 次纯粹烧钱，
        而用户拿到的是 N 行「未分类」。改成先让他把课建出来（见 `_pending_card`）。

        ⚠️ 这一档在业界也是同一个答案：`paperless-ngx` 没有可训练项时
        「**不训练，还把已有模型文件删掉**」、`DEVONthink` 的 Classify
        「**is disabled if DEVONthink is not sure enough**」、我们自己的
        `classify.py` 早就写着「宁可答空，不要硬凑」。
        """
        # ⭐ **落点条与卡片走同一条分流**（2026-09-29 补的这一半）。
        #    原来这里只 `_expand`，而 `.ics` 不在课件支持集里 → 拖课表到**底部落点条**
        #    时 `acceptable()`（高亮）说"收"、这里却回"这些都不收" ——
        #    **悬停判的和松手做的是两件事**，正是 `acceptable()` 的 docstring 里
        #    想消灭的那个形状。⚠️ 与 `run_prep` 同形，两处不许再分叉。
        #    ⚠️ 放在批量忙检查**之前**：导入有自己独立的忙状态，"另一批在核对"
        #       跟"能不能导入课表"是两件事（同 `run_prep` 的理由）。
        _ics, _rest = drop_split(paths)
        if _ics:
            run_import(_ics)
            if _rest:
                set_status(f"课表先导入了 —— 剩下这 {len(_rest)} 份课件请再拖一次")
            return True
        if S.get("batch") is not None:
            set_status("已经在核对这一批了 —— 先确认或取消")
            return False
        from extract import expand as _expand
        files, dropped = _expand(_rest)
        if not files:
            set_status("这些都不收（只认课件 PDF / PPTX / DOCX、课表 .ics；"
                       "文件夹取里面一层）")
            return False
        names = courses.list_courses(glossary, state_root=state_root)
        S["batch"] = {"verdicts": [], "busy": True, "total": len(files),
                      "dropped": len(dropped), "error": ""}
        if not names:
            S["batch"]["busy"] = False
            S["batch"]["need_course"] = True
            S["batch"]["pending"] = [str(p) for p in files]
            S["batch"]["matched"] = {}
            title_lbl.setStringValue_(f"准备归档 {len(files)} 份课件")
            set_status(f"还没有课 —— 先建课号，我再开始分（这 {len(files)} 份先放这儿）")
            # ⚠️ 让底部那条变成**输入行**：这一档下它才是主线动作。
            open_add()
            return True
        title_lbl.setStringValue_(f"准备归档 {len(files)} 份课件")
        _later(refresh)
        set_status(f"扫描 0/{len(files)}…")
        _classify(files)
        return True

    def _classify(files):
        """后台跑分类。**只出建议，不写盘。**（`run_batch` 与「开始分类」共用）"""
        S["batch"]["busy"] = True
        _later(refresh)

        def work():
            # ⚠️⚠️ **两个都要在开头抓下来**：
            #   · `got` 的预读 —— 零课程那条路先把「按文件名免费认出来的」放进去了，
            #     下面必须**接着往后加**（见 `suggest` 那句）；
            #   · `mine` 是**批次代际守卫** —— 这个线程比用户慢，期间用户完全可能
            #     「取消」再拖一批，那时 `S["batch"]` 已经换成**另一个 dict**。
            #     只判 `b is None` 的话，上一批的结果会**覆盖**用户正在核对的新批次，
            #     连 `busy` 一起置假 → 看着像"新批次跑完了"，其实内容是旧的。
            #     `run_search.work` 早就用 `s.get("q") != q` 防了同一件事。
            #
            # ⚠️⚠️ **`mine is None` 必须一起判**（2026-09-30 修，pyright 抓出来的）。
            #    只写 `S.get("batch") is not mine` 有个洞：用户在 `_classify` 与
            #    这个线程真正开跑之间点了「取消」→ `S["batch"] = None` →
            #    `mine` 也是 `None` → `None is not None` 判成 **False**（"没换过"）→
            #    **不返回** → 落到下面 `mine["verdicts"]` → `TypeError`。
            #    ⚠️ 这一格**只有"取消"这一条路**能撞到，而且线程是 daemon、
            #       异常没人接 —— 表现为"点了取消之后面板偶尔不刷新"，很难查。
            mine = S.get("batch")
            if mine is None:
                # ⚠️ **早退，不只是"最后别写回"**：下面那一大段会真干活 ——
                #    `load_api_key` 读盘、`courses.list_courses`、
                #    **`corpus.keywords()` 把每门课的转录全读一遍**（那是这里最贵的一步）。
                #    批次已经取消了还跑这些，纯属白干（而且下面 `S["batch"]["weak"]`
                #    会直接 `TypeError` 掉进 except，白跑完还得再报一次错）。
                #    这一格只在「`_classify` 与线程真正开跑之间被取消」时命中，
                #    窗口很小，但**它是唯一能保证下面那段一次都不跑的写法**。
                # ⚠️ 判据两处缺一不可（变异验证抓过）：删掉它 → `corpus.keywords`
                #    会被调；只删最后那句守卫 → 落到 `mine["verdicts"]` 崩。
                return
            got, err = list((mine or {}).get("verdicts") or []), ""
            try:
                import classify
                import corpus as corpus_mod
                from cloud_translator import load_api_key
                key = load_api_key(None)
                names = courses.list_courses(glossary, state_root=state_root)
                # ⭐ **课程描述优先用上课转录**（`corpus.py`）—— 实测每门课
                #    19%-56% 的词是它独有的（`monopoly` / `sociology` / `epistemology`…），
                #    远好过术语表那 12 条（拿它当尺子实测精确率只有 7-12%）。
                #    ⚠️ 读转录是 I/O（本机 2 MB）→ 放在**这个工作线程**里，别搬主线程。
                _words, _degraded = corpus_mod.keywords(
                    names, sessions_dir=sessions_dir)
                briefs = classify.briefs(
                    courses.glossary_dir(glossary), names,
                    corpus={c: corpus_mod.describe(v) for c, v in _words.items()})
                # ⚠️ **哪些课没有语料，界面上要说出来**（见 `_batch_ready`）——
                #    没术语表也没上课记录的课，描述退化成一个光秃秃的课号，
                #    判别力≈0，而用户有权知道自己"为什么它认不出来"。
                # ⚠️ `_degraded` 已经是「拿不出词表的课 + **为什么**」——
                #    它和"词表为空"是同一件事，**别再算一份 `no_corpus`**
                #    （两份清单迟早对不上，而这是"哪些课认不准"的清单）。
                # ⚠️⚠️ **写进捕获的那一份 `mine`，不是 `S["batch"]`**（2026-10-01 审核
                #    指出，pre-existing）：`S["batch"]` 此刻可能已经是**下一批**了 ——
                #    「取消后又重拖」会把 A 批的「认不准」名单**盖进 B 批的字典**，
                #    而 B 的卡片会拿它当自己的结果显示。
                mine["weak"] = dict(_degraded)
                mine["has_key"] = bool(key)
                # 顺带查一次代际：期间被取消 / 换批就别再往下跑 ——
                # 下一段就是真花钱的 `suggest`（这也保住了原来靠 TypeError 偶然做到的事）。
                if _stale(mine, "batch"):
                    return
                ask = classify.make_ask(key) if key else (lambda prompt: None)

                def prog(i, n, name):
                    # ⚠️ 在工作线程里被调 —— UI 回写一律回主线程（CLAUDE.md 的不变量）。
                    #    用 `_status`（查**当前**面板），不要捕获本代的 `set_status`。
                    from PyObjCTools import AppHelper
                    AppHelper.callAfter(_status, f"扫描 {i}/{n}：{name[:38]}")

                # ⚠️ `suggest_fn` 是**验收用的注入点**（同 `prepare_fn` 那条）——
                #    验收批量那条路时真跑会调 DeepSeek 花钱，所以要能换掉。
                suggest = suggest_fn or classify.suggest
                # ⚠️⚠️ **`+`：接着已有的 verdict 往后加，不能覆盖。** `suggest()` 内部是
                #     `out = []` 从零重建，而且只为传进去的 `files`（= 还没归好的那些）
                #     出 verdict —— 直接赋值会把免费认出来的那几份**静默丢光**
                #     （结果列表上它们凭空消失，用户刚看着它们被认出来）。
                #     上面那句预读本来就是为这个留的，注释写了意图而代码没照做。
                #     2026-09-28 OCR 审计发现。
                got = got + suggest(files, courses=names, course_briefs=briefs,
                                    head_of=classify.head_of, ask=ask,
                                    on_progress=prog)
            except Exception as e:                            # noqa: BLE001
                err = f"{type(e).__name__}: {e}"
            if _stale(mine, "batch"):                    # 期间被取消 / 换了一批
                return
            mine["verdicts"], mine["busy"], mine["error"] = got, False, err
            from PyObjCTools import AppHelper
            AppHelper.callAfter(_batch_ready)

        threading.Thread(target=work, daemon=True).start()
        return True

    def _recode_pending():
        """⭐ **免费**再分一遍：只按文件名里的课号（`classify.by_code`，0 次 API）。

        每建一门课就跑一次 —— 名字里带那个课号的文件立刻归好。
        用户建 3 门课就看到 3 批自动归位，**在花一分钱之前**。
        ⚠️ 这是**纯函数 + 字符串匹配**，不抽正文、不联网，所以可以随便跑。
        """
        b = S.get("batch")
        if b is None or not b.get("need_course"):
            return
        import classify
        names = courses.list_courses(glossary, state_root=state_root)
        hit = {}
        for p in b.get("pending") or []:
            c = classify.by_code(pathlib.Path(p).name, names)
            if c:
                hit[p] = c
        b["matched"] = hit
        _later(refresh)

    def _start_classify():
        """「开始分类」——**这一刻才第一次花钱**。

        只把**还没按文件名归好**的那些送去模型：已经免费的就不再问一遍。
        """
        b = S.get("batch")
        if b is None or not b.get("need_course"):
            return
        names = courses.list_courses(glossary, state_root=state_root)
        if not names:
            set_status("还没有课 —— 先在上面建一个课号，我再开始分")
            return
        matched = b.get("matched") or {}
        left = [p for p in (b.get("pending") or []) if p not in matched]
        # ⭐ 免费的先落成 verdict —— 它们**不经过模型**，理由也照实写。
        # ⚠️ 必须是 `classify.Verdict`（**不是 dict**）—— 下游全程用 `v.course`，
        #    给 dict 会 `AttributeError`，而它在工作线程里被 `_batch_ready` 吞掉。
        import classify as _cl
        b["verdicts"] = [_cl.Verdict(str(p), c, "文件名里有课号", "code")
                         for p, c in matched.items()]
        b.pop("need_course", None)
        b.pop("pending", None)
        _later(refresh)
        if not left:
            set_status(f"这 {len(b['verdicts'])} 份全都按文件名认出来了 —— "
                       f"核对后点确认（一次都没花钱）")
            _batch_ready()
            return
        set_status(f"开始认剩下的 {len(left)} 份…")
        _classify(left)

    def _pending_card(files, matched, *, width):
        """零课程时那张卡：**为什么分不了 + 建课就会自动归好**。纯装配，不碰状态。

        ⚠️⚠️ **它必须塞得进滚动区，而滚动区的高度是建面板时算死的。**
           零课程时 `body_height(0)` = **88pt**（一张卡的最小值），而那时还没有文件、
           窗口高度就定下来了。第一版画了「标题 + 说明 + 最多 5 行文件名」= 156pt
           → **真机截图里卡片被滚到底部，那句解释根本看不见**（离线判据全绿，
           因为它只断言"函数被调用"，不断言"看得见"）。
        ⭐ 所以这里**只留三行、不列文件**：文件在不在由**计数**回答就够了，
           逐份的细节等「开始分类」之后那张映射卡再说。
           ⚠️ 三行 = 20(内边距) + 18 + 16 + 16 = **70pt < 88** ✓
        """
        from AppKit import NSColor, NSMakeRect, NSView  # noqa: F811 闭包外层也 import 过；就近 import 是本文件惯例
        h = CARD_PAD * 2 + L1_H + L2_H * 2
        view = NSView.alloc().initWithFrame_(NSMakeRect(0.0, 0.0, width, h))
        view.setWantsLayer_(True)
        view.layer().setCornerRadius_(CARD_RADIUS)
        view.layer().setBorderWidth_(HAIRLINE)
        view.layer().setBorderColor_(NSColor.whiteColor()
                                     .colorWithAlphaComponent_(CARD_LINE_A * 0.7).CGColor())
        view.layer().setBackgroundColor_(NSColor.whiteColor()
                                         .colorWithAlphaComponent_(CARD_FILL_A * 0.5).CGColor())
        y = h - CARD_PAD
        y -= L1_H
        view.addSubview_(panel.make_label(
            "还没有课 —— 课件不知道往哪儿分",
            NSMakeRect(CARD_PAD, y, width - 2 * CARD_PAD, L1_H), 13.0, bold=True))
        y -= L2_H
        # ⚠️ 这句是**流程承诺**，必须与 `_start_classify` 的行为逐字对应：
        #    建课真的会先按文件名免费分，而模型要等用户点「开始分类」才跑。
        # ⚠️ **不许出现 markdown 星号** —— `panel.make_label` 画的是纯文本，
        #    星号会原样显示（我在本文件里犯这个错第三次了，真机截图才看出来）。
        view.addSubview_(panel.make_label(
            f"这 {len(files)} 份先放这儿。建一门课，名字里带那个课号的会立刻归好",
            NSMakeRect(CARD_PAD, y, width - 2 * CARD_PAD, L2_H), 11.0, alpha=DIM,
            truncate=True))
        y -= L2_H
        view.addSubview_(panel.make_label(
            (f"已按文件名归好 {len(matched)} 份 —— 继续建课，或点「开始分类」"
             if matched else "还没有按文件名认出来的 —— 建完课点「开始分类」"),
            NSMakeRect(CARD_PAD, y, width - 2 * CARD_PAD, L2_H), 11.0,
            alpha=1.0 if matched else DIM, truncate=True))
        return view

    def _batch_ready():
        b = S.get("batch")
        if b is None:
            return
        if b.get("error"):
            set_status(f"扫描失败：{b['error']}")
        else:
            hit = len([v for v in b["verdicts"] if v.course])
            tail = f"（另有 {b['dropped']} 份格式不收，没进表）" if b.get("dropped") else ""
            line = (f"认出 {hit} 份，{len(b['verdicts']) - hit} 份认不出来 —— "
                    f"核对后点确认{tail}")
            weak = b.get("weak") or {}
            if not b.get("has_key", True):
                # ⚠️ 没配 key 时每行的理由会是「模型没给出可解析的结果」——
                #    那是**我们自己的**机器话，用户读起来像"程序坏了"。
                #    在这里一次说清（而不是让 55 行都重复同一句废话）。
                line = "⚠️ 没配 key，只能按文件名分 —— " + line
            elif weak:
                # ⭐ 说**为什么**它认不准（没有记录 / 记录太短 / 不是英文转录）。
                #    只说"认它最不准"等于让用户去猜 —— 而三种原因的修法完全不同。
                items = [f"{c}（{why}）" for c, why in list(weak.items())[:2]]
                line += "　⚠️ 这几门认不准：" + "、".join(items)
            set_status(line)
        cur = S.get("panel")
        if cur is not None:
            cur.refresh()

    def _cancel_batch():
        S["batch"] = None
        set_status("已取消 —— 什么都没动")
        _later(refresh)

    def _confirm_batch():
        """把映射表上的选择**分组、排队**，然后踢第一门。

        ⚠️ **未分类的不进队列** —— 它们留在原处，一份都不会被静默归档。
        ⚠️ 队列由 `_done` 逐门排空（复用 `busy` 当串行器），**这里不自己跑 `prepare`** ——
           那会把这批"结果记进 `S['result']`"的逻辑抄第二份。
        """
        rows = list(batch_rows)
        pairs = []
        for path, popup in rows:
            try:
                pairs.append((path, popup.titleOfSelectedItem()))
            except Exception:                                 # noqa: BLE001
                pairs.append((path, BATCH_UNDECIDED))
        # ⚠️ 分组走**纯函数** —— 「未分类不排队」那条规矩在 `group_for_archive` 里，
        #    只有一处定义，也只有那一处需要判据。
        by_course = group_for_archive(pairs)
        # ⭐ **这里就是那本"免费标注集"的落点**（2026-09-28）——
        #    上面那个 `pairs` 本来就读到了每个下拉框的值，以前读完就扔。
        #    ⚠️ **只记录，不训练、不影响分类**：它先当**度量**用
        #    （「上了转录语料之后到底准了多少」），没有它就只能靠感觉。
        #    ⚠️ 记的是**用户的最终认定**，同时带上**模型当时说的**（`ai`）——
        #       有它才算得出"改对了几条"。
        try:
            _b = S.get("batch") or {}
            # ⚠️ 记的是 **`by_course` 里那些**（= 真的会被归档的），不是原始 `pairs`——
            #    「未分类」不在里面（`group_for_archive` 已经把它滤掉了），
            #    而"过滤规则"只有那一处定义，别再在这里重写一遍。
            _assigned = [(p, c) for c, ps in by_course.items() for p in ps]
            courses.record_batch(
                _assigned, root=state_root,
                ai={v.path: v.course for v in (_b.get("verdicts") or [])})
        except Exception as e:                                # noqa: BLE001
            # ⚠️ **出声**：它是唯一的度量来源，写不进去要说，别静默丢。
            print(f"⚠ 纠正日志没写成（{type(e).__name__}: {e}）—— "
                  f"这次归档照常，但少了一条可度量的数据", flush=True)
        S["batch"] = None
        if not by_course:
            set_status("一份都没归课 —— 什么都没动")
            _later(refresh)
            return
        for _p, _popup in rows:
            try:
                _popup.removeFromSuperview()
            except Exception:                                 # noqa: BLE001
                pass
        S["queue"] = sorted(by_course.items())                # 顺序稳定（按课号）
        n_course, n_file = len(S["queue"]), sum(len(v) for v in by_course.values())
        set_status(f"开始跑 {n_course} 门课 / {n_file} 份课件…")
        _later(refresh)
        # ⚠️⚠️ **先判 `busy` 再 `pop`。** `run_prep` 开头那句 `if S.get("busy"): return False`
        #    在**批量分类期间完全可达**（`S["busy"]` 是 prep 的串行器，
        #    而批量用的是 `S["batch"]["busy"]` —— 两回事）。
        #    原来写成 `run_prep(*S["queue"].pop(0))`：队首已经弹掉了、`run_prep` 却直接返回
        #    False → **整批里静默少掉一门**（映射表的行也移走了，状态行还写着「开始跑 N 门课」）。
        #    2026-09-28 OCR 审计发现。
        #    ⚠️ 早退时**不要**把队列丢掉 —— 正在跑的那门的 `_done` 会接着从
        #    `S["queue"]` 排空（它是在清完 `busy` **之后**才踢下一门的）。
        if S.get("busy"):
            set_status(f"另一门课还在跑 —— 这 {n_course} 门排在队列里等它，别关面板")
            return
        _kick_queue()

    strip_holder["actions"] = _batch_buttons()                # 建在函数定义之后

    # 搜索模式下那一块的动作区（**位置与批量那对完全重合** —— 换着显示，不同时出现）。
    _clr = panel.make_button(
        NSMakeRect(W_IN - CARD_PAD - 100.0, (DROP_H - BTN_H) / 2.0, 100.0, BTN_H))
    panel.style_secondary(_clr, "清除", size=12.0)
    _clr_t = _target(lambda: run_search(""))
    _clr.setTarget_(_clr_t)                                   # ⚠️ 弱引用 —— 靠这里留
    _clr.setAction_("act:")
    _clr.setHidden_(True)
    strip.addSubview_(_clr)
    strip_holder["search_btns"] = [(_clr, _clr_t)]

    # ── 几何：窗口能缩放之后，宽高一律**从当前窗口现算**（2026-11-18）────────
    #    ⚠️ build 时那组 `h` / `body_h` 只是**初始**尺寸；`refresh()` 与缩放回调都走这里，
    #       同一组常数（标题行 `8 + TITLE_H + PAD`、底 `_bottom()`、动作条 `DROP_H + DROP_GAP`）。
    _TOP_RESERVE = 8.0 + TITLE_H + PAD

    def _bottom() -> float:
        return drop_y if S.get("foot") else PAD

    def _cw() -> float:
        return float(ve.bounds().size.width) - 2 * PAD

    def _bh() -> float:
        return float(sc.frame().size.height)

    def _layout() -> None:
        """卡片区 / 动作条按当前窗口摆好。⚠️ 只动 frame，不重建卡片（那是 `refresh()`）。"""
        H = float(ve.bounds().size.height)
        bot = _bottom()
        cut = (DROP_H + DROP_GAP) if S.get("mode") else 0.0
        sc.setFrame_(((PAD, bot + cut), (_cw(), max(CELL_H / 2.0, H - bot - cut - _TOP_RESERVE))))
        _st = strip_holder.get("view")
        if _st is not None:
            _st.setFrame_(((PAD, bot), (_cw(), DROP_H)))

    def _on_resize() -> None:
        if S.get("foot_anim") or S.get("closed"):
            return                       # 状态行伸缩动画期间交给 autoresizing，结束后统一摆一次
        try:
            _w = round(float(ve.bounds().size.width), 1)
            if _w != S.get("_last_w"):
                S["_last_w"] = _w
                refresh()                # 宽变了：格子按新宽重建（一共十来个视图，拖动中也跟得上）
            else:
                _layout()
            _ovh = S.get("ov_holder") or {}
            _dall = S.get("drop_all")
            if _dall is not None and _ovh.get("ov") is not None:
                _ovh["ov"].removeFromSuperlayer()
                _ovh["ov"] = _drop_overlay(_dall)
        except Exception as _e:                               # noqa: BLE001
            # ⚠️ 别让异常逃回 AppKit 的缩放回调（PyObjC 会留着回溯 → 回溯帧攥着整棵视图树）
            if os.environ.get("CLASSLIVE_DEBUG"):
                print(f"⚠ 面板缩放重排失败：{type(_e).__name__}: {_e}", flush=True)

    _rz["cb"] = _on_resize

    def _foot_sync() -> None:
        """状态行要不要露出来：有状态字或后台任务 → 窗口从底边长出 `FOOT_EXTRA`；都没了 → 收回。

        ⚠️ 顶边不动（标题行不跳），只动底边；动画期间卡片区不跟着缩（`foot_anim` 挡掉重排），
           结束后 `_layout()` 一次摆正。
        """
        if S.get("closed"):
            return
        import objc as _objc
        with _objc.autorelease_pool():
            _foot_sync_body()

    def _foot_sync_body() -> None:
        _lb = status_holder.get("label")
        _bgl = (S.get("bg") or {}).get("label")
        want = bool(_lb is not None and str(_lb.stringValue() or "").strip()) or bool(
            _bgl is not None and not _bgl.isHidden())
        if want == bool(S.get("foot")):
            return
        S["foot"] = want
        d = FOOT_EXTRA if want else -FOOT_EXTRA
        try:
            f = win.frame()
            new = ((f.origin.x, f.origin.y - d), (f.size.width, f.size.height + d))
            S["foot_anim"] = True
            from AppKit import NSViewMinYMargin, NSViewWidthSizable
            sc.setAutoresizingMask_(NSViewMinYMargin | NSViewWidthSizable)
            # ⚠️ 只在 App 的 run loop 真在跑时做动画：没在跑（判据 / 探针）时 AppKit 会把动画挂起、
            #    窗口被动画攥住不释放（⑧ 开/关面板实测漏）。
            from AppKit import NSApp
            _anim = (bool(win.isVisible()) and not motion.reduce_motion()
                     and NSApp() is not None and bool(NSApp().isRunning()))
            win.setFrame_display_animate_(new, True, _anim)
        except Exception:                                     # noqa: BLE001
            pass
        finally:
            S["foot_anim"] = False
            try:
                from AppKit import NSViewHeightSizable, NSViewWidthSizable
                sc.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
            except Exception:                                 # noqa: BLE001
                pass
            _layout()

    # ⚠️ **同步**跑，不推迟：推迟（`callAfter`）的那一拍会把闭包连同整棵视图树钉在 run loop 上，
    #    开/关面板就漏（⑧ 实测 3 轮→9 轮多 9 个对象）。改窗口尺寸不拆视图树，没有 `_later` 那条重入顾虑。
    S["foot_sync"] = _foot_sync
    bg_holder["foot_sync"] = S["foot_sync"]

    def refresh():
        """重画（跑完 prep / 删词 / 撤销 / 批量扫描完 都走它）。

        ⚠️ **一处重建，不做增量打补丁。** 每张卡的高度不一样（有结果列表的更高），
           增量改高度是布局 bug 的温床；整块重画只有 ~10 张卡，代价可以忽略。
        ⚠️ 高度与坐标都从 `card_height()` / `batch_card_height()` 来 —— **同一个算式**，
           所以不会算错。
        ⚠️ 它同时负责**切换落点条的两个状态**（提示 ↔ 批量动作）—— 那是唯一需要
           "面板级"而非"卡片级"改动的东西，塞在这里比另开一条更新路径省事。
        """
        # ⚠️ 数字键只对**课程卡片**生效：下面几条模式各自 `return`，所以先把顺序清空，
        #    否则批量/搜索/导入卡上按 `1` 会去选中一张**看不见的**卡。
        S["order"] = []
        for sub in list(doc.subviews()):
            sub.removeFromSuperview()

        b = S.get("batch")
        s = S.get("search")
        a = S.get("add")
        # ⭐ 动作条只在模式里出现，出现时占卡片区底部（窗口高度不变，见 `bg_y` 那段）。
        _mode = (b is not None or s is not None or a is not None
                 or S.get("ics") is not None)
        strip.setHidden_(not _mode)
        S["mode"] = _mode
        _layout()
        for _v in strip_holder["hint"]:
            _v.setHidden_(b is not None or s is not None or a is not None
                          or S.get("ics") is not None)
        _need = bool(b is not None and b.get("need_course"))
        for _btn, _t in strip_holder["actions"]:
            # ⚠️ 零课程那一档**不显示**取消/确认 —— 那一行被输入行占了，
            #    两套按钮在同一块地方会**叠在一起**（y 区间真的重合）。
            _btn.setHidden_(b is None or _need)
        _ac = strip_holder.get("add_cancel")
        if _ac is not None:
            # ⚠️ 标题与行为必须一起改（行为在 `close_add` 的同名分支里）。
            _ac.setTitle_("开始分类" if _need else "取消")
        for _btn, _t in strip_holder.get("search_btns", []):
            _btn.setHidden_(s is None)
        # ── 新增课程那一行：显隐 + **一次性**把焦点给它 ────────────────────
        # ⚠️ 焦点在这里给，不在 `open_add()` 里：那一刻这几个视图还藏着，
        #    藏着的视图当第一响应者是很怪的状态。`pop` 保证只给一次 ——
        #    否则每次 `refresh()`（跑完 prep、删词…）都会把焦点从搜索框抢过来。
        for _v in strip_holder.get("add_widgets", []):
            _v.setHidden_(a is None)
        if S.pop("_focus_add", False) and a is not None:
            try:
                win.makeFirstResponder_(add_field)
            except Exception:                                 # noqa: BLE001
                pass

        _i = S.get("ics")
        if _i is not None:
            # ── 导入确认模式：**确认之前一个字节都不落盘** ──────────────
            title_lbl.setStringValue_("导入课表")
            if _i.get("busy"):
                doc.setFrameSize_((_cw(), max(_bh(), 120.0)))
                return
            if _i.get("err"):
                set_status(f"读课表失败：{_i['err']}")
            card, _imp_t = _make_import_card(
                _i.get("rows") or [], width=_cw(),
                warn=_i.get("warn") or [], on_confirm=confirm_import,
                on_cancel=cancel_import, targets=[])
            strip_holder["import_rows"] = _imp_t
            card.setFrameOrigin_((0.0, 0.0))
            doc.addSubview_(card)
            doc.setFrameSize_((_cw(),
                               max(_bh(), card.frame().size.height)))
            return

        if s is not None:
            # ── 搜索模式：卡片列表换成命中列表 ────────────────────────
            # ⚠️ 与批量模式**互斥**：`run_search` 不清 `S["batch"]`，但 `run_batch`
            #    也不清 `S["search"]`。两条路都从自己的入口进，不会同时开 ——
            #    真同时开了，这里是 search 优先，`strip` 会把批量那对按钮也亮着，
            #    所以上面那两圈 hidden 是**分开判**的（各按各的）。
            title_lbl.setStringValue_(f"搜索：{s.get('q', '')}")
            if s.get("busy"):
                doc.setFrameSize_((_cw(), max(_bh(), 120.0)))
                return
            # ⚠️ 回来的 targets **必须留住** —— `setTarget_` 是弱引用，
            #    GC 掉就是「点了没反应，也不报错」（本轮就绪条踩过同一形状）。
            card, _rows_t = _make_search_card(
                s.get("hits") or [], width=_cw(),
                open_idx=s.get("open"), open_text=s.get("open_text"),
                on_open=toggle_hit, targets=[])
            strip_holder["search_rows"] = _rows_t
            card.setFrameOrigin_((0.0, 0.0))
            doc.addSubview_(card)
            doc.setFrameSize_((_cw(),
                               max(_bh(), card.frame().size.height)))
            return

        if b is not None:
            # ── 批量核对模式：卡片列表整块换成映射表 ──────────────────
            title_lbl.setStringValue_(f"准备归档 {b.get('total', 0)} 份课件")
            if b.get("need_course"):
                # ⭐ **零课程：一次模型都没跑过。** 画说明卡，而不是一张
                #    N 行全是「未分类」的映射表（那样用户以为"分过了，都认不出"）。
                _pc = _pending_card(b.get("pending") or [], b.get("matched") or {},
                                    width=_cw())
                _pc.setFrameOrigin_((0.0, 0.0))
                doc.addSubview_(_pc)
                doc.setFrameSize_((_cw(),
                                   max(_bh(), _pc.frame().size.height)))
                return
            if b.get("busy") or not b.get("verdicts"):
                # ⚠️⚠️ **早退之前必须把映射表清空。** 映射表不在屏上时，
                #    `_confirm_batch` 那个按钮却是**可见可点**的，而它读的
                #    `batch_rows` 里可能还留着**上一批**的行 → 点下去会把上一批的
                #    路径重新分组入队再跑一次 prep，而 `prep._archive` 对
                #    「同名但大小不同」是加 `-2` 后缀（不跳过）→ 归档目录里出重复课件。
                #    （2026-09-28 OCR 审计发现；`_confirm_batch`/`_cancel_batch` 都不清它，
                #    只有 `do_close` 清。）
                batch_rows.clear()
                doc.setFrameSize_((_cw(), max(_bh(), 120.0)))
                return
            card, rows = _make_batch_card(
                b["verdicts"], width=_cw(),
                course_names=courses.list_courses(glossary, state_root=state_root))
            # ⚠️ **原地改 `batch_rows`，不要重新绑定** —— `_confirm_batch` 闭包抓的是
            #    同一个列表对象。写 `batch_rows = rows` 会让它变成 `refresh` 的局部变量，
            #    而 `_confirm_batch` 永远看到空表（且**不报错**，只是点了没反应）。
            batch_rows[:] = rows
            card.setFrameOrigin_((0.0, 0.0))
            doc.addSubview_(card)
            doc.setFrameSize_((_cw(),
                               max(_bh(), card.frame().size.height)))
            return

        # ── 正常模式：课程卡片 ────────────────────────────────────────
        title_lbl.setStringValue_(PANEL_TITLE)
        y = 0.0
        rows = load()
        # ⭐ 预选「最可能那门」：把它**排到第一**、并在卡上标出选中
        #    （描边亮一档 + 那颗唯一的「开始上课」）。口径只有一条 —— `likely_course`。
        #    ⚠️ **只改顺序** —— 不自动应用（`[一手]` Apple HIG 是「把最可能的放第一」，
        #       但它那句「select the first option by default」在这里被否掉了：
        #       认错课 = 整节课术语表全错，而作者拍的是「预选 + 显式纠错入口」）。
        _lk = S.get("likely")
        _hint = _lk.course if _lk else None
        # ⚠️⚠️ **不再把预选那门排到第一**（2026-11-18 首页格子稿）：格子位置 = 数字键，
        #    猜测一变位置就跳 —— NN/g 空间记忆那条。预选改由顶部块（强证据）/ 原格亮一档（弱证据）表达。
        # 数字键的顺序**与屏幕上显示的顺序同源**（就是这一份 rows）。
        S["order"] = [r.course for r in rows]
        # 选中的那张：用户点过的优先，否则预选的那张。⚠️ 点选**不重排** —— 卡片在手底下跳走更糟。
        # ⚠️ 与 `_selected_course`（回车走的那条）**同一个式子**，别只改一处。
        _sel = S.get("picked") or _hint
        if on_start is not None and rows and not _sel:
            # ⚠️ 只在「没有选中」时说话：有选中时理由已经在卡上，别盖掉状态行里别的消息
            set_status("点一门课选中，再点一下开始上课")
        if not rows:
            # ⭐ 零课程的空状态（2026-09-28）—— 原来这里是**一片空白**。
            from AppKit import NSColor, NSMakeRect, NSView
            _eh = empty_card_height()
            card = NSView.alloc().initWithFrame_(
                NSMakeRect(0.0, 0.0, _cw(), _eh))
            card.setWantsLayer_(True)
            card.layer().setCornerRadius_(CARD_RADIUS)
            # ⚠️ 虚线感的弱描边：它是**提示**不是内容，别长得和课程卡一样实
            card.layer().setBorderWidth_(HAIRLINE)
            card.layer().setBorderColor_(NSColor.whiteColor()
                                         .colorWithAlphaComponent_(CARD_LINE_A * 0.7).CGColor())
            card.layer().setBackgroundColor_(NSColor.whiteColor()
                                             .colorWithAlphaComponent_(CARD_FILL_A * 0.5).CGColor())
            _ly = _eh - CARD_PAD
            for _i, _txt in enumerate(empty_state_lines()):
                _ly -= (L1_H if _i == 0 else L2_H)
                card.addSubview_(panel.make_label(
                    _txt,
                    NSMakeRect(CARD_PAD, _ly, _cw() - 2 * CARD_PAD, L1_H),
                    13.0 if _i == 0 else 12.0, bold=(_i == 0),
                    alpha=1.0 if _i == 0 else DIM))
            doc.addSubview_(card)
            doc.setFrameSize_((_cw(), max(_bh(), _eh)))
            return
        import home_model
        _tt, _at = S.get("tt") or ([], datetime.datetime.now())
        hm = home_model.build(rows, _tt, _at, last_used=last_course_of(rows))
        by_code = {r.course: r for r in rows}
        _W = _cw()
        _note = (f"正在更新到 {S['update_target']}…" if S.get("update_target") else "")
        _picked = S.get("picked")
        _views: list = []
        if hm.suggest is not None and hm.suggest.code in by_code:
            _views.append(_make_feat(
                hm.suggest, getattr(by_code[hm.suggest.code], "title", "") or "",
                width=_W, on_start=on_start, start_note=_note, on_drop_files=run_prep))
        if hm.first_run:
            _views.append(_make_guide(width=_W))
        _cells: list = []
        for t in hm.tiles:
            _is_sel = (t.code == _sel)
            _sub, _strong = tile_sub(t, selected=_is_sel, picked=(_is_sel and _picked == t.code),
                                     can_start=on_start is not None, start_note=_note)
            if on_start is None:
                _click = None
            elif _is_sel:
                # 选中的那格再点一下 = 开课。⚠️ `_later`：这是 mouseDown 里调的，开课会拆面板。
                _click = (None if _note else (lambda c=t.code: _later(on_start, c)))
            else:
                _click = (lambda c=t.code: pick(c))
            _cells.append(_make_cell(
                t, width=_W / 2.0, sub=_sub, strong=_strong,
                hot=(_is_sel or bool(t.mark)), on_click=_click, on_drop_files=run_prep,
                show_key=(t.key is not None and t.key <= DIGIT_SLOTS),
                on_delete_course=delete_course))
        # 末尾永远一格「＋ 新增课程」（奇数门补齐那一格；偶数门另起一行，右边留空）
        _cells.append(_make_cell(
            hm.tiles[0], width=_W / 2.0, sub="", strong=False, hot=False,
            on_click=(lambda: _later(open_add)), on_drop_files=run_prep, add_cell=True))
        _views.append(_make_sheet(_cells, width=_W))
        # 课后结果（跑完 prep / 删词 / 撤销）：格子放不下列表 → 在表下面给那门一张整宽结果卡。
        for r in rows:
            entry = S["result"].get(r.course)
            if entry is None:
                continue
            _views.append(_make_card(
                r, on_start=None, on_drop_files=run_prep, width=_W, entry=entry,
                on_export=lambda c=r.course: export_not_added_list(c),
                show_skipped=(r.course in (S.get("expanded") or ())),
                on_toggle_skipped=lambda c=r.course: toggle_skipped(c),
                on_delete=lambda t, c=r.course: do_delete(c, t),
                on_undo=lambda c=r.course: do_undo(c),
                on_delete_course=delete_course))
        y = 0.0
        for v in _views:
            v.setFrameOrigin_((0.0, y))
            doc.addSubview_(v)
            y += v.frame().size.height + HOME_GAP
        y -= HOME_GAP
        doc.setFrameSize_((_W, max(y, _bh())))
        if not getattr(doc, "_enter_done", False):
            doc._enter_done = True
            _stagger_in(_views)
        # ⚠️ 滚**必须在重画之后**：上面那圈把旧卡片全 `removeFromSuperview` 了，
        #    所以只能拿**新**卡片的 `_undo_lbl`。意图是**一次性**的（`pop` 掉）。
        _want = S.pop("_undo_scroll", None)
        if _want:
            _scroll_undo_into_view(doc, _want)

    # ── 长任务：拖/选完就跑，跑起来后关窗也继续 ────────────────────
    def run_prep(course: str, files: list) -> bool:
        """拖进来的（或选中的）课件 → 跑 prep。

        ⚠️⚠️ **参数名叫 `files` 不是 `paths`** —— 第一版叫 `paths`，把模块 `paths`
           **遮蔽**了，于是 `paths.materials_dir(course)`（`state_root` 为空那支）
           变成「对列表取属性」→ `AttributeError`。而它发生在 `S["busy"] = True`
           **之后** → 那个异常一旦逃出，`busy` 永远卡 True，**这个进程再也拖不动**。
           ⚠️ 更毒的是：它在拖拽路径上被 `panel.make_drop_target` 的异常守卫吞掉
           （只在 `CLASSLIVE_DEBUG` 下出声）→ 松手后**毫无反应**。
           **验收跑器一直传 `state_root=ISO`，所以这条生产路径（`state_root=None`）
           从来没被跑到过。** → 隔离跑器会把「生产路径」整个绕过。
        """
        if not files:
            set_status("没读到文件路径 —— 看日志")
            return False
        # ⭐ **拖进来的是课表（`.ics`）→ 走去导入那条路**，不当课件处理。
        #    ⚠️ 放在 `S["busy"]` 检查**之前**：导入自己也有一条独立的忙状态，
        #       而"另一门课在跑"跟"能不能导入课表"是两件事。
        #    ⚠️ `.ics` 拖到**哪张卡上**都走同一条路 —— 导入本来就要你确认，
        #       卡片上那个课号在这条路上没有意义。
        _ics, _rest = drop_split(files)
        if _ics:
            run_import(_ics)
            # ⚠️⚠️ **混拖时课件那半边会掉**（2026-09-29）：`.ics` 先摘走就 `return`，
            #     剩下的 pdf/docx 从来没人处理。**本轮不修**（记为下一件，见
            #     `docs/PLAN-entry-panel.md §8.1` 的 `MIX` 那行），
            #     但**必须说出来** —— 原来是不说话地丢掉，用户看到"拖了 4 个文件、
            #     只有一个有反应"却不知道为什么。
            #     为什么不当场两条都跑：`run_import` 是**异步**的（起线程解析后就返回），
            #     紧接 `run_prep` 会让"确认卡还没点、课件已经在归档"两件事同时压在屏上，
            #     而且随后那张批量映射卡会把确认卡挤掉。串行要碰确认卡的生命周期 ——
            #     那是刚做完、还没被实机用过的东西，不值得为这个罕见场景动它。
            #     ⚠️ 真实使用里两者**时间上不重合**：课表开学导入一次，课件每周拖。
            if _rest:
                set_status(f"课表先导入了 —— 剩下这 {len(_rest)} 份课件请再拖一次")
            return True
        if S.get("busy"):
            set_status("另一门课还在跑 —— 等它完")
            return False
        S["busy"] = True

        # ⚠️⚠️ **面板不做归档 —— 那是 `prep._archive` 的活，别在这里再写一份。**
        #    第一版自己 `shutil.copy2` 拷进 `materials/`，两个后果：
        #    ① 它是**无条件覆盖**，而 `_archive` 的纪律是「同名但大小不同的加 `-2`
        #       后缀，**覆盖等于静默丢掉上一份课件**」→ 从面板拖入同名不同内容的
        #       第二份 → 上一份**无痕消失**；
        #    ② 它跑在 `prepare` **之前**，于是 `_archive` 看到的文件已经在归档目录里
        #       → 走「已在归档目录」分支 → **它那道保护永远触发不到**。
        #    → 直接把**源路径**交给 `prepare`（它自己 `_archive`，见 `prep._archive`）。
        # ⚠️⚠️ **`S["busy"] = True` 之后到工作线程起来之前，一句都不许抛。**
        #    这几句是真 I/O（`paths.course_dir` 里有 `iterdir()/is_dir()`，可抛
        #    OSError / 权限错），而它们在任何 try 之外、也还没进工作线程 ——
        #    异常会沿调用方（拖拽那条被 drop 守卫吞、`_confirm_batch` 里被 AppKit 吞）逃出去，
        #    于是 `busy` **永久为真**：之后每次拖入都被开头那句挡掉（说"另一门课还在跑"），
        #    而其实什么都没在跑，面板直到重启都救不回来（注释里记的第一版事故就是这个形状）。
        #    2026-09-28 OCR 审计发现。
        try:
            mats = paths.materials_dir(course, root=state_root)
            state_file = paths.prep_state(course, root=state_root)
            keep = [str(p) for p in files]
        except Exception as e:                            # noqa: BLE001
            S["busy"] = False
            set_status(f"{course}：路径算不出来（{type(e).__name__}: {e}）"
                       f" —— 这次没跑，再拖一次")
            return False

        set_status(f"{course}：抽文本 0/{len(keep)}…")

        def on_progress(stage, done, total):
            # ⚠️ 这个回调在**工作线程**里被调 —— UI 回写一律回主线程（CLAUDE.md 的不变量）
            # ⚠️ 用 `_status`（查**当前**面板），不要捕获本代的 `set_status` —— 见它的说明。
            from PyObjCTools import AppHelper
            AppHelper.callAfter(_status, progress_text(stage, done, total))

        def work():
            try:
                # ⚠️ 真 `prepare` 的调用**只此一处**（`prepare_fn` 的签名以这里为准）。
                if prepare_fn is not None:
                    res = prepare_fn(course, keep, on_progress=on_progress)
                else:
                    import prep as prep_mod
                    from cloud_translator import load_api_key
                    res = prep_mod.prepare(
                        course, keep,
                        glossary_dir=courses.glossary_dir(glossary),
                        state_path=state_file,
                        materials_dir=mats,
                        api_key=load_api_key(None) or "",
                        on_progress=on_progress)
                # ⚠️ 存**逐条列表**，不只是一个计数 —— 卡片里要能一条一条删。
                #    「计数和列表对不上」会让用户直接失去信任（§2.5 C 两次事故），
                #    所以两边都由 `kept_added()` 从这一份数据算出来。
                S["result"][course] = {
                    "added": list(getattr(res, "added", None) or []),
                    "not_added": list(getattr(res, "not_added", None) or []),
                    # ⚠️ 「已在表里 / 你删过」要能**展开看列表**（§3.6 那格），所以
                    #    存逐条、不存计数 —— 计数一律由 `skipped_terms()` 从这一份算。
                    "skipped_existing": list(getattr(res, "skipped_existing", None) or []),
                    "failed": list(getattr(res, "failed", None) or []),
                    "removed": set(),
                    "undo": None,
                    # ⚠️ abort 代号**存进 entry**：原来只进临时状态行，面板一关就没了。
                    #    存下来卡片才**持久**说得清"为什么没跑完"（人话在结果区的行里）。
                    "aborted": str(getattr(res, "aborted", "") or ""),
                }
                txt = summarize(res)
                if getattr(res, "aborted", False):
                    # ⚠️ 人话优先 —— 原来直接把代号拼上去，用户看到 `all_files_failed`
                    #    这种机器名（`§9.2 #5`）。
                    txt = f"{txt}（{abort_msg(getattr(res, 'aborted', ''))}）"
            except Exception as e:                        # noqa: BLE001
                txt = f"跑失败了：{type(e).__name__}: {e}"
            from PyObjCTools import AppHelper
            AppHelper.callAfter(_done, txt)

        def _done(txt):
            S["busy"] = False
            # ⚠️ 写给 / 重画**当前**打开的面板 —— 可能已经不是发起这次跑的那一个了。
            _status(f"{course}：{txt}")
            cur = S.get("panel")
            if cur is not None:
                cur.refresh()
            # ── 批量：接着踢下一门（plan §7.12）─────────────────────────
            # ⭐ 上面那句 `S["busy"] = False` 就是**串行器**：`run_prep` 开头那句
            #    `if S["busy"]: return False` 保证一次只跑一门。这里只要在它清空
            #    **之后**接着踢，不必另写一套并发控制，也不必自己再跑一遍
            #    `prep.prepare`（那会把"结果记进 S['result']"的逻辑抄第二份）。
            # ⚠️ 此时面板可能已经关了（`cur is None`）—— 队列照跑，只是不重画。
            _kick_queue()

        threading.Thread(target=work, daemon=True).start()
        return True

    def _kick_queue():
        """从 `S["queue"]` 里踢课 —— 跳过**没跑起来**的那几门（`run_prep` 返回
        False 时它自己已出声）。

        ⚠️ **唯一定义点**（2026-10-01 质量审查）：批量入口与每门收尾的 `_done`
           原来各写一份 —— 「弹了不看返回值」只会在其中一处被想起来，另一处
           静默停摆（审查 #55 修的是 `_done` 那半，入口那半还漏着）。
        返回 True = 有一门已交给工作线程（它自己的 `_done` 会接着踢下一门）。
        """
        queue = S.get("queue") or []
        while queue:
            if run_prep(*queue.pop(0)):
                return True
        S.pop("queue", None)
        return False

    # ⚠️ `choose_files(course)` —— 单课的文件选择器 —— 2026-09-28 删掉了：
    #    它只服务卡片上那个已删的「选择文件…」。**「不用拖」这条路没消失** ——
    #    底部统一入口有它自己的「选择文件…」（`_pick_batch_files`，还多选 + 收文件夹），
    #    选完在批量卡上指定课号即可。

    def do_close():
        S["closed"] = True
        # ⚠️ 缩放 / 状态行这几条闭包都攥着 win / ve / sc —— 关面板时一并断掉（⑧ 不许漏面板）
        _rz["cb"] = None
        S.pop("foot_sync", None)
        bg_holder.pop("foot_sync", None)
        _rd = S.pop("resize_delegate", None)
        try:
            win.setDelegate_(None)
            if _rd is not None:
                _rd._cb = None
        except Exception:                                 # noqa: BLE001
            pass
        try:
            win.orderOut_(None)
        except Exception:                                 # noqa: BLE001
            pass
        # ⚠️ 数字键监视器必须摘 —— 不然关掉面板之后它还在，闭包攥着 win，
        #    而且再开面板会**多挂一条**（`_install_key_monitor` 只认得 S 里最新那条）。
        _mon = S.pop("key_monitor", None)
        if _mon is not None:
            try:
                from AppKit import NSEvent
                NSEvent.removeMonitor_(_mon)
            except Exception:                             # noqa: BLE001
                pass
        S.pop("key_handler", None)      # 判据的把手 —— 与监视器同生共死（也是一个闭包引用）
        _close_offer()                   # 「有新版本」卡跟着面板走（它的按钮闭包也持着本面板）
        # ⚠️⚠️ **必须断环，否则每开/关一次漏掉一整个面板。**
        #     实测（审查代理量的，连跑两遍一致）：开/关 3 轮之后
        #     `{'Panel': 3, 'DropTarget': 15, 'EntryBtn': 18, 'EntryDoc': 3}`，
        #     `NSApp.windows()` 仍是 3 —— 关闭后面板不可见，但**整棵树都还活着**，
        #     连两次 `gc.collect()` 都收不回。
        #     环在哪：`win._entry_targets` → `target._fn = do_close` → 闭包持有 `win`；
        #     每张卡的 `_targets` → `_fn` = refresh/do_delete/do_undo → 持有 doc/ve/win。
        #     面板每次「开课前的准备」都要开关 → 一学期累积**无上界**。
        try:
            # ⚠️ 首页格子稿起格子嵌在 sheet 里（不是 `doc` 的直接子视图）→ 往下走一层。
            _sever(S.get("drop_all"))        # 整窗落点：回调 → run_batch → … → 面板
            S["drop_all"] = None
            for _card in doc.subviews():
                _sever(_card)                # ⚠️ 逐条各自 try —— 见 `_sever` 的说明
                for _cell in (_card.subviews() or ()):
                    _sever(_cell)
            win._entry_targets = []          # 断关闭按钮那条
            status_holder["label"] = None    # 断 `set_status` → 标签 → `ve` 那条
            # ⭐ 断焦点守卫那条（可能还有一拍在排队）：清窗口 + 换代号，双保险。
            # ⚠️⚠️ **`focus` 也要清**（2026-10-18 审查 C7）：它是**视图对象**的元组
            #     （含 layer / FocusBorder 句柄），`_GUARD` 自己的不变量是"只吃纯数据"。
            #     不清的话，面板关掉后最后一组输入框及其图层仍被模块级状态强引用，
            #     直到下一次 `_guard_start` 才被替换 —— 又是一条跨面板的环。
            _GUARD["win"] = None
            _GUARD["gen"] = _GUARD.get("gen", 0) + 1
            _GUARD["focus"] = ()
            _GUARD["bg"] = None
            _bg_h = S.pop("bg", None)
            if isinstance(_bg_h, dict):            # 断「面板 → 标签/按钮 → win」那条
                _bg_h["label"] = None
                _bg_h["btn"] = None
                _bg_h["stems"] = []
            # ⚠️ 落点条（批量入口）也要断 —— 它的 `_targets` 里那个 target 的
            #    `_fn` 是 `run_batch` → `_later(refresh)` → 闭包持有 `title_lbl`/`doc`
            #    → `ve` → `win`。与卡片那条**同一条环**，只是入口不同。
            strip._targets = []
            strip._on_enter = strip._on_drop = strip._on_exit = None
            # ⚠️ **落点条自己那三份 Python 引用也要断。** `strip._targets` 只断了
            #    「条 → target」，可 `strip_holder` 里还各攥着一份子视图与 target：
            #    `["actions"]` → target → `_confirm_batch` 闭包 → `win`。
            #    实测漏掉它：开/关 3 轮 144 个 `_ClassLive*`、9 轮 180 —— **随轮数增长**。
            strip_holder["view"] = None
            strip_holder["hint"] = []
            strip_holder["actions"] = []
            strip_holder["search_btns"] = []
            # ⚠️ 新增课程那一行的四个控件也要断 —— 它们的 target 里攥着
            #    `submit_add`/`close_add` 的闭包，而闭包持有 `add_field`/`strip`/`win`。
            #    与上面三条是**同一条环**（漏一条就漏一整个面板，且随开关轮数增长）。
            strip_holder["add_widgets"] = []
            # ⚠️ **`*_rows` 也要断**（2026-09-29 补）—— 它们是后加的
            #    几张卡的 target 容器（搜索命中 / 导入确认），只被写、没被读，
            #    作用就是留住弱引用的 target。
            #    漏掉的话：`holder → target → act 闭包 → refresh → doc/win` 是一条环，
            #    `gc` 收不回 —— 与上面 `["actions"]` 那条**同一形状**
            #    （那条注释里记着实测：开/关 3 轮 144 个 `_ClassLive*`、9 轮 180，
            #     **随轮数增长**）。⚠️ 这几张卡是裸 `NSView`，`_sever` 对它们只会
            #    `AttributeError` 后跳过 —— 所以只能靠这里断。
            strip_holder["search_rows"] = []
            strip_holder["import_rows"] = []
            # ⚠️ 新增模式是**模块级**的，跨面板存活 —— 不清的话，关掉面板再打开
            #    会直接落进「输入行开着」的状态（同 `S["batch"]`/`S["search"]` 那条）。
            S["add"] = None
            S.pop("_focus_add", None)
            # ⚠️ 批量状态是**模块级**的，跨面板存活 —— 不清的话，关掉面板再打开
            #    会直接落进"上次那批还没确认"的模式里。
            #    （`S["result"]` 是**故意**跨面板的，别把这条规矩套到它头上。）
            S["batch"] = None
            S["search"] = None
            # 「已在表里/你删过」的展开态是**这一块界面的**状态 —— 关掉就该回到默认收起。
            S.pop("expanded", None)
            # ⚠️ 「装完自动开始上课」只属于**这一个**面板：关了再开不许冒出一次没人点的开课。
            S.pop("start_after_update", None)
            # ⚠️ 导入那条也是**模块级**的，同上面三条 —— 2026-09-29 补。
            #    原来漏了它：`.ics` 拖进来、看到确认卡之后**直接关面板** →
            #    `S["ics"]` 残留 → 下次开面板 `refresh` 里 `_i = S.get("ics")` 非空
            #    → **又弹出一张陈旧的导入确认卡**（行数据还是上一轮的）。
            S["ics"] = None
            # ⚠️ 面板里那几个**弱引用 target 的锚点**（就绪胶囊 / 搜索框）也要断 ——
            #    它们不是状态，是"别让 target 被 GC 掉"的容器。留着就等于每次
            #    开关面板多留两个对象（与上面那几条同一条纪律）。
            S["chip_targets"] = None
            S["chip_menu_targets"] = None
            S["update_gen"] = None           # 后台查更新回来时认得出「面板已经关了」
            S["card_gen"] = None             # 排在下一轮 runloop 的小卡同理
            S["search_target"] = None
            S["brand_target"] = None         # 品牌菜单 / 功能介绍的 target 也持着本面板的闭包
            S["tour_target"] = None
            S.pop("queue", None)
            # ⚠️ 映射表那批选择器也要断 —— 它们自己抓着菜单，而菜单抓着 target。
            #    与卡片 `_targets` 是**同一类**孤岛（那次实测：只 setContentView_(None)
            #    时 3 轮后仍有 16 个 DropTarget）。
            batch_rows.clear()
            win.setContentView_(None)        # 丢掉整棵视图树
        except Exception as e:                            # noqa: BLE001
            # ⚠️ **出声。** 这一段一旦中断，后果是「泄漏一个面板 + 状态不清」，
            #    而它以前是**静默**的 —— 于是坏了几个月没人知道（见 `_sever` 的说明）。
            print(f"⚠ 关面板时清理没做完（{type(e).__name__}: {e}）"
                  f" —— 这次会留下一个面板对象，且模式状态没清", flush=True)
        # ⚠️⚠️ **必须 `close()`，不是 `orderOut_`**（后者只是让它不可见，对象照样活）。
        # ⚠️ 但 2026-09-28 补测：**`close()` 之后它照样留在 `NSApp.windows()` 里** ——
        #    连开/关 3 轮 → 3 个 `_ClassLivePanel`，`objc.autorelease_pool()` 也挡不住。
        #    根因是 `isReleasedWhenClosed()` 返回 **False**，而那是 **NSPanel 的默认值**
        #    （官方文档逐字：`NSWindow` 默认 true、**`NSPanel` 默认 false**）。
        # ⚠️⚠️ **别把它改成 True 来"修"这个 —— 那是坑。** PyObjC（非 ARC）下改成 True 会
        #    **过度释放**：pywebview #1799 在 macOS ARM64 上用 lldb 实证同一地址 dealloc
        #    两次，他们的修法**正是** `setReleasedWhenClosed_(False)`；GitHub 上 20+ 个
        #    Python 项目一致写 False。**False 才是这边公认的做法。**
        #
        # ⚠️ **这是一个已知的、没修的小账**（如实记，别读成"已经没问题"）：
        #    · 实测：每开/关一轮，`NSApp.windows()` 里**多留一个窗口对象**；
        #      逐个查身份 → 旧的那些**在 ObjC 侧活着、Python 侧已经没有对象**
        #      （N 个窗口里只有 1 个的 `id()` 出现在 `gc.get_objects()` 里）。
        #    · 但**它的视图树已经掏空了**（`setContentView_(None)` + `_sever` + 上面那圈
        #      `strip_holder[...] = []`）—— 会真正累积的那一大坨是这个，而它被断掉了
        #      （实测过：漏一条就随轮数增长）。剩下的是个**空壳 NSPanel**。
        #    · 频率：面板每次上课开一次，不是热路径。
        # ⭐ 社区对"反复开关的面板"给的答案**不是"释放"，是"复用"**：单例 + `orderOut_`
        #    + `releasedWhenClosed=False`（SO 13924105 就是这个场景）。我们其实**有**单例
        #    那条路（`open_panel` 会复用 `S["panel"]`），但 `do_close` 把窗口拆了，
        #    所以每次重开都是新建的。
        #    → **要真修就是改成"隐藏不销毁、复用时重建内容视图"**，那是独立一件事
        #      （本面板的清理逻辑是围着"销毁"写的），别顺手改。
        try:
            win.close()
        except Exception:                                 # noqa: BLE001
            pass
        S["panel"] = None
        S.pop("panel_key", None)
        if on_close:
            on_close()

    # ── 删词 / 撤销（`remove_terms` / `restore_lines` 的调用方）──────────
    def glossary_of(course):
        """这门课的术语表文件 —— **与 prep 写进去的是同一个答案**。

        ⚠️ **必须走 `courses.glossary_dir(glossary)`，不能写死 `root / "glossary"`。**
           第一版就是写死的 —— 后果是**`build(glossary=…)` 这个注入点根本没生效**：
           验收跑器以为自己在改 /tmp 的副本，**实际指向的是真实的 `glossary/`**。
           2026-09-26 那次没删到真东西，纯粹是因为那个词不在真文件里（运气，不是设计）。
           → 这也是「验收隔离」本身必须被验证的原因：**隔离跑器里的路径也得有人量**。

        ⚠️ 也别自己裸 join。`prep.course_glossary_path` 的 docstring 讲了为什么：
           裸 join 会在「`.course` 存的是短代号」时写到一个 translator 永远不加载的文件上，
           而两边都报成功。
        """
        import prep as prep_mod
        return prep_mod.course_glossary_path(courses.glossary_dir(glossary), course)

    def lock_of(course):
        """这门课的写入锁 —— **与 `prep.prepare()` 同一把**。

        ⚠️ 路径一律由 `prep.state_lock_path()` 算，**这里不许自己拼 `.lock`** ——
           拼第二份就会两边各拿各的锁：互斥**静默失效**，什么错都不报。
        ⚠️ 锁的就是 `prep-state.json.lock`，所以 `state_root` 必须与跑 prep 时一致
           （同 `glossary_of` 的道理：注入点必须真的生效）。
        """
        import prep as prep_mod
        return prep_mod.state_lock_path(paths.prep_state(course, root=state_root))

    def do_delete(course, term):
        """删掉结果列表里的一条。

        ⚠️ **不做确认框**（HIG › Alerts 逐字：常见且可撤销的动作不要弹确认，
        理由是那会训练用户条件反射地点掉确认，把真正重要的那个也一起点掉）。
        改成**可撤销** —— 卡片上会出现一行「已删除 X · 撤销」。

        ⚠️ 这一步**改的是手写文件**（`glossary/<课号>.txt`），是整套东西里唯一
        会碰用户手写内容的地方。所以：走 `prep.remove_terms`（带「除被删行外逐字不变」
        的闸门），并且撤销**按原位置插回**。
        ⚠️ 同步 I/O 跑在主线程上（按钮 action 本来就在主线程）。这个文件几十行，
        毫秒级 —— 不值得为它引一套线程。
        """
        entry = S["result"].get(course)
        if entry is None:
            return
        # ⚠️ **早拒**：prep 正在跑的时候不要动术语表。
        #    `prep._course_write_lock` 已经挡住了**破坏**（拿不到锁会抛，见 `d935d5a`），
        #    但那是"点下去、跑一圈、再报错"；早拒把话说在前面 ——
        #    用户不会先看到那一行从屏幕上消失、再看到一行失败。
        if S.get("busy"):
            set_status("正在跑准备 —— 等它完再删")
            return
        import prep as prep_mod
        try:
            res = prep_mod.remove_terms(glossary_of(course), [term],
                                        lock_path=lock_of(course))
        except prep_mod.GlossaryError as e:
            # ⚠️ 术语表自身的问题（**含「正被另一个写入器占用」**）——
            #    `LOCKED_MSG` 本来就是人话，别再往上叠一层类型名。
            set_status(f"删不掉：{e}")
            return
        except Exception as e:                            # noqa: BLE001
            set_status(f"删不掉：{type(e).__name__}: {e}")
            return
        if not res.removed:
            set_status(f"「{term}」不在表里 —— 可能已经被删过了")
            return
        entry["removed"].add(term)
        # ⚠️ **只留最近一次删除的撤销（一层）。** 多层的代价是另一套状态机，
        #    而这里真正要防的是「手滑删错一条」—— 一层够用，而且不会撒谎。
        entry["undo"] = {"text": term,
                         "entries": list(zip(res.positions, res.originals))}
        # ⚠️ 一次性意图：`refresh` 重画**之后**把这一行滚进视野（HIG：撤销的结果要看得见）。
        #    必须**推迟到重画之后** —— 重画是整块重建卡片，旧对象全没了。
        S["_undo_scroll"] = course
        set_status(f"已删除 {term} —— 卡片上有「撤销」")
        _later(refresh)                # ⚠️ **必须推迟** —— 见 `_later` 的说明

    def do_undo(course):
        entry = S["result"].get(course)
        u = (entry or {}).get("undo")
        if not u:
            return
        import prep as prep_mod
        try:
            n = prep_mod.restore_lines(glossary_of(course), u["entries"],
                                       lock_path=lock_of(course))
        except prep_mod.GlossaryError as e:
            set_status(f"撤销失败：{e}")
            return
        except Exception as e:                            # noqa: BLE001
            set_status(f"撤销失败：{type(e).__name__}: {e}")
            return
        if not n:
            set_status("撤销没写进去 —— 看日志")
            return
        entry["removed"].discard(u["text"])
        entry["undo"] = None
        set_status(f"已把「{u['text']}」放回原位置")
        _later(refresh)                # ⚠️ 同上：别在 action 里拆 sender 的视图

    def toggle_skipped(course):
        """展开 / 收起「已在表里 / 你删过」那组（默认收起）。

        ⚠️ 展开态存在 `S["expanded"]`（模块级、跨重画）—— 重画是**整块重建卡片**，
           把状态放在视图上会随旧卡片一起没。关面板时清掉，下次回来仍是默认收起。
        ⚠️ `_later`：这是按钮 action 里调的，同步 `refresh()` 会把 sender 整块拆掉。
        """
        exp = S.setdefault("expanded", set())
        if course in exp:
            exp.discard(course)
        else:
            exp.add(course)
        _later(refresh)

    def export_not_added_list(course):
        """「导出清单」：把没加的候选词写成文本，并在**访达里显示**它。

        ⚠️ 整段自己 try/except 并把结果写进状态行 —— 按钮 action 里的异常会被
           AppKit 吞掉（HANDBOOK 那条），症状是「点了没反应」而日志里没有痕迹。
        """
        entry = S["result"].get(course) or {}
        terms = list(entry.get("not_added") or [])
        if not terms:
            set_status(f"{course}：没有「没加」的候选词可导出")
            return
        try:
            p = export_not_added(course, terms, root=state_root)
            reveal_in_finder(p)
        except Exception as e:                            # noqa: BLE001
            set_status(f"{course}：清单没导成（{type(e).__name__}: {str(e)[:60]}）")
            return
        set_status(f"{course}：清单已存到 {_short_home(str(p))}（已在访达里显示）")

    # ⭐ 2026-11-18：页脚拆了 —— 状态字并进最底下那条状态行的左半（右半是后台任务）。
    #    默认**不说话**（原来那句「拖到某张卡上 = … · 拖到下面那个虚线框 = …」是说明书；
    #    拖进来时整窗那层会自己说，见 `_drop_overlay`）。
    status_holder["label"] = panel.make_label(
        "", NSMakeRect(PAD, bg_y + 2.0, W_IN - BG_LINE_W - 64.0, 18.0), 11.0, alpha=DIM,
        truncate=True)
    ve.addSubview_(status_holder["label"])

    # 「功能介绍」：随时重看那张介绍卡（Owen 2026-10-13 要的入口）—— 2026-11-18 起在品牌菜单里。
    tour_tgt = _target(lambda: show_tour(root=state_root))
    S["tour_target"] = tour_tgt

    # ⚠️⚠️ **关闭按钮曾两次踩同一个坑**（2026-09-26 作者实测「关闭无反应」）：
    #   1. 第一版是 `objc_own.own("EntryClose", …, {"close_": lambda …: do_close()})`
    #      + 一个**局部变量** `btn_tgt`。函数一返回就没人引用它 → 被 GC →
    #      而 `setTarget_` 是**弱引用** → `target()` 变成 `None` → **点了完全没反应，
    #      也不报错**。实测：连 `gc.collect()` 都不用，检查时它已经是 None 了。
    #   2. 同一个 key 的类**被缓存** → 面板关掉再开，那个 lambda 还是**第一次**的
    #      `do_close`，会去关一个已经不在的窗口。
    #   → 正确答案仓库里早就有：走 `_target()`（**回调挂实例**），
    #     并把 target **留住**（`_targets` 那份约定）。我在这里没照做。
    def _close_clicked() -> None:
        # ⚠️ 更新进行中不许关：关面板 = 进程退出，拉代码 / 装依赖会被拦腰砍断。
        if S.get("updating"):
            _status("正在更新，别关 —— 装好会自己重开（约 1–3 分钟）")
            return
        do_close()

    btn_tgt = _target(_close_clicked)
    # ⭐ 2026-11-18：关闭从页脚挪到标题行最右（✕）。与搜索框同一条中线。
    btn = _icon_button(NSMakeRect(WIDTH - PAD - HEAD_BTN, h - PAD - TITLE_H + 4.0,
                                  HEAD_BTN, HEAD_BTN), "xmark", "关闭")
    btn.setTarget_(btn_tgt)                             # ⚠️ 弱引用 —— 靠下面那行留住
    btn.setAction_("act:")
    ve.addSubview_(btn)
    win._entry_targets = [btn_tgt, tour_tgt]            # ← 留住它们，否则被 GC

    # ── 删除课程（2026-09-28）────────────────────────────────────────
    def delete_course(course: str, keep_materials: bool = False,
                      *, ask: bool = True) -> None:
        """删一门课。**右键菜单那条路与验收跑器那条路都走这里。**

        `keep_materials=True` = 「只删课号」（术语表进废纸篓、课件搬进保留区）。
        `ask=False` 跳过确认框 —— ⚠️ **只给验收跑器用**（跑器里没有真键盘，
        而模态框会把那个进程卡住）。菜单那条路**永远** ask=True。

        ⚠️⚠️ **弹窗只在 `.app` 里弹得出来**（`notice._can_alert()` = `CLASSLIVE_FROM_APP`，
           由 app 的 sitecustomize 设）。终端里 `cl` 也能开这个面板，那时 `alert()`
           **只打印**并返回 `fallback` —— 而这里 fallback 是「取消」，所以**不会误删**，
           但用户会对着面板等一个永远不出现的框。
           → 所以这里**先问 `_can_alert()`**，弹不出来就直说，别装作问过了。
           （这正是 `notice.alert` 那条「确认框必须显式给 fallback、且 fallback 要安全」的延伸。）
        ⚠️ **确认框的按钮顺序**：`notice.alert` 把**第一个**按钮设成默认键（实测 `\r`），
           而 HIG › Alerts 逐字要求「you don't want to make a Cancel button the default
           button」→ 默认键只能落在动作上。两个动作里**默认给破坏性小的那个**
           （「只删课号」），免得顺手一个回车就把课件也扔了。
        """
        # ⚠️⚠️ **早拒：prep 正在跑的时候不许删课。** 与 `do_delete`（删术语）同一条纪律，
        #    但这边更险 —— `do_delete` 还有 prep 写锁兜底，而 **`courses.delete`
        #    全程不取本课的写锁**。不早拒的后果是**半删**：术语表进了废纸篓、
        #    课件搬进了保留区，而 prep 收尾时照旧往原路径写回 / 往已搬走的目录写 notes
        #    → 删掉的课**半路又冒出来，内容还是残缺的**。
        #    （2026-09-28 OCR 审计发现；`S["busy"]` 是 prep 的串行器，跑一门十几分钟。）
        if S.get("busy"):
            set_status("正在跑准备 —— 等它完再删课")
            return
        if ask:
            import notice
            if not notice._can_alert():
                set_status("删课要在 ClassLive.app 里确认 —— 终端里弹不出框，这次没删")
                return
            f = courses.facts(glossary, course, sessions_dir=sessions_dir,
                              state_root=state_root)
            msg = (f"术语表 {_num(f['glossary_bytes'], '字节')}"
                   f" · 课件 {_num(f['materials'], '份')}")
            if f["sessions"]:
                # ⚠️ 这句是**必须说的**：删除**不碰**上课记录，而删了课再建同名，
                #    那些记录会自己接回来。不说 = 用户以为全没了（文案撒谎那类）。
                msg += f"\n{f['sessions']} 节上课记录不受影响（它们在 sessions/）"
            if f["materials"] is None:
                # ⚠️ 「读不出来」≠「没有」（courses 的口径）：当"没有"会少给
                #    「只删课号」这个选项（2026-10-01 审查 #28）—— 用户以为没有课件
                #    可保，一按「删除」把未知那堆也送进废纸篓。
                msg += "\n（课件数量这次读不出来 —— 按「可能还有」处理）"
            if f["materials"] or f["materials"] is None:
                what = notice.alert(f"删除「{course}」？", msg,
                                    buttons=("只删课号", "全部删除", "取消"),
                                    fallback="取消")
            else:
                # ⚠️ 没有课件时两档**完全一样** —— 别给一个不存在的选择，
                #    那是在骗人点（同 `empty_state_lines` 那条）。
                what = notice.alert(f"删除「{course}」？", msg,
                                    buttons=("删除", "取消"), fallback="取消")
            if what == "取消":
                set_status(f"{course}：没删，什么都没动")
                return
            keep_materials = (what == "只删课号")
        # ⚠️ 兜底（2026-10-01 审查 #27）：这条路的生产入口是右键菜单（AppKit action），
        #    异常会被**整个吞掉** → 用户看到"点了没反应"。这里接住并说人话；
        #    正常路径下异常多发生在动手之前（如路径/状态文件读失败）→ 不会删一半。
        try:
            res = courses.delete(glossary, course, sessions_dir=sessions_dir,
                                 state_root=state_root, keep_materials=keep_materials,
                                 trash_fn=trash_fn)
        except Exception as e:                                # noqa: BLE001
            set_status(f"{course}：删除没做成（{type(e).__name__}: {str(e)[:60]}）")
            return
        set_status(delete_msg(course, res))
        _later(refresh)

    # ⭐⭐ 整窗落点（2026-11-18 首页格子稿，取代常驻虚线框）：拖到**任何不是格子的地方** =
    #    自动分到各课（`run_batch`）。做法：一个铺满玻璃的落点视图，把之后加进来的视图**全收进来**
    #    当子视图 —— 拖拽的落点按「命中的视图 → 往上找注册了类型的祖先」查，所以
    #    格子（自己是落点）优先，空白处 / 标题行 / 滚动区空白都落到这一层。
    #    ⚠️ 玻璃最底下那两层（scrim、拖窗层）留在原处 —— 那是 `panel.build` 的载荷性顺序。
    _ov_holder: dict = {"ov": None}
    S["ov_holder"] = _ov_holder

    def _all_enter(pb):
        ok = acceptable(panel.file_paths(pb) or [])
        if ok and _ov_holder["ov"] is not None:
            _ov_holder["ov"].setHidden_(False)
        return ok

    def _all_exit():
        if _ov_holder["ov"] is not None:
            _ov_holder["ov"].setHidden_(True)

    def _all_drop(paths):
        _all_exit()
        return run_batch(paths)

    drop_all = panel.make_drop_target(_all_enter, _all_drop, _all_exit)
    drop_all.setFrame_(ve.bounds())
    drop_all._targets = []
    for _v in list(ve.subviews())[_glass_base:]:
        _v.removeFromSuperview()
        drop_all.addSubview_(_v)
    ve.addSubview_(drop_all)
    S["drop_all"] = drop_all
    _apply_resize_masks(fp, drop_all, sc=sc, strip=strip_holder.get("view"), h=h)
    try:
        # 最窄 = 设计宽（标题行放得下搜索框）；最矮 = 标题行 + 一行格子；最宽到 1100（两列再宽就散了）
        win.setContentMinSize_((WIDTH, PAD + CELL_H + _TOP_RESERVE))
        win.setContentMaxSize_((1100.0, float(_vis.size.height)))
    except Exception:                                         # noqa: BLE001
        pass
    S["_last_w"] = round(float(ve.bounds().size.width), 1)

    refresh()

    # 位置：屏幕中上（AppKit 左下原点）
    win.setFrameOrigin_((_vis.origin.x + (_vis.size.width - WIDTH) / 2.0,
                         panel_y(h, _vis.origin.y, _vis.size.height)))
    win.orderFrontRegardless()
    _ov_holder["ov"] = _drop_overlay(drop_all)          # 上屏之后再画：要拿到真的 backingScale
    # ⭐ 开课面板：数字键 `1`–`5` 选课；**回车 = 用选中的那门直接开课**（与卡片按钮同一条路，
    #    2026-10-18 起；以前回车只是选中）。只在有「开始上课」的那一档挂 ——
    #    上课中从菜单栏打开的面板不选课，别抢键。
    if on_start is not None:
        _install_key_monitor()
    # ⭐ 焦点守卫的链子**从这里起**（窗口刚上屏）—— 不是在定义处（见 `_guard_start`）。
    #    ⚠️ 把两个输入框一起交给它：这一拍管「钩子没来」的漏网（见 Handles）。
    _guard_start(win, focus_fields=(search_field, add_field))
    # ⭐ 面板**已经上屏**了 → 现在把搜索框放回"可以被点进焦点"的状态。
    #    过早放行 = 白做（AppKit 会在上屏那一刻把它设成第一响应者）；
    #    这一小段延时是必须的，和窗口建立初始第一响应者是同一个时刻的事。
    #    ⚠️ 放行**不是** promise 它会拿焦点 —— 只是允许用户点进去。
    from PyObjCTools import AppHelper as _AH
    _AH.callLater(0.2, lambda: search_field.setRefusesFirstResponder_(False))
    # ⚠️⚠️ **一律用关键字构造** —— 这里原先是按位置传的，2026-09-29 加
    #    `show_sessions` 时把参数插错了格：`open_sessions` 落进 `delete_course`、
    #    那个删课 lambda 落进 `show_sessions` → **调 `h.show_sessions('ECON10740')`
    #    实际执行的是删课**，而且一个错都不报（`NamedTuple` 位置构造对类型不做检查）。
    #    关键字构造让顺序不再有意义，整类 bug 消失。
    #    （`show_sessions` 本身 2026-10-13 随「课次」功能一起删了，这条规矩照旧。）
    return Handles(
        window=win,
        close=do_close,
        refresh=refresh,
        set_status=set_status,
        start_batch=run_batch,
        search=run_search,
        add_course=add_course,
        import_timetable=run_import,
        delete_course=lambda c, keep=False: delete_course(c, keep, ask=False),
        start_classify=_start_classify,
        focus_fields=(search_field, add_field),
        open_settings=_open_settings,
    )


# ── 键盘焦点守卫（模块级）────────────────────────────────────────────────
# ⚠️⚠️ **为什么必须是模块级、而且 state 里只放纯数据**：`AppHelper.callLater(f, …)` 会把
#    `f` **连同它闭进来的东西**一起挂在 run loop 上。窗口闭包 ⇒ 每开一次面板钉住一棵视图树，
#    而且**没有 run loop 的场景（测试）里那一拍永远不会执行**，泄漏是永久的：
#    `tests/test_panel.py` 第 ⑧ 节实测 3 轮 vs 9 轮 = [144, 153]（基线 [142, 142]）。
#    → 一拍只吃 `{"win", "gen", "waits"}` 这样的纯数据。

#: 守卫的续期状态（**唯一一份，只放纯数据**）。
#:   · `win`  —— 当前面板窗口；`do_close()` 置 None = **取消令牌**（那一拍醒来直接收手）。
#:   · `gen`  —— 面板代数。每次起链 +1，链子只认自己那一代：
#:     ⚠️ 没有它，上一代那条排队的 `callLater` 醒来会看见**新**窗口还可见 → 继续续期
#:     → 每开关一次面板就多一条永不退出的 2 Hz 链子（2026-10-12 审查指出）。
#:   · `waits` —— "窗口还不可见"已经等了几拍（`_GUARD_MAX_WAITS` 封顶）。
#:   · `focus` —— 要兜底同步聚焦框的那几个输入框。⚠️ **唯一不是纯数据的**（视图对象）——
#:     所以 `do_close()` **必须把它清回 `()`**（2026-10-18 审查 C7），否则面板关掉后
#:     最后一组输入框被模块级状态强引用到下次 `_guard_start`。
_GUARD: dict = {"win": None, "gen": 0, "waits": 0, "focus": ()}

#: 「还没上屏」最多等几拍（0.5 s/拍）。⚠️ 兜底用：窗口要是始终没上屏（构建成功但被丢弃 /
#: 被系统藏起来），守卫也不会变成**无界轮询**。10 拍 = 5 s，远大于上屏所需。
_GUARD_MAX_WAITS = 10


def _win_hot(win) -> bool:
    """这个窗口此刻**在不在台上**（可见 + 是 key）。判不出来 → `False`（保守：不吃键）。

    ⚠️ 单列成模块级函数有两个理由：
      · 与 `_win_is_editing` 同一条纪律 —— `_on_key` 的判据都得能被单独盯住；
      · 判据要能**换掉它**来驱动真的 `_on_key`（测试进程里窗口拿不到 key，
        而"回车有没有接到开始上课"这条只有驱动真处理器才验得动）。
    """
    try:
        return bool(win.isVisible()) and bool(win.isKeyWindow())
    except Exception:                                         # noqa: BLE001
        return False


def _win_is_editing(win) -> bool:
    """这个窗口是 key，是不是因为在输入框里编辑？

    ⚠️ 判据与 `overlay._is_editing` **同源但更强**：那边只问自己那一个 `_input`，
       这里问「**任何** field editor」—— 本面板会有**两个**文本框（搜索 + 新增课程），
       盯单个控件会漏掉另一个。

    ⚠️⚠️ **出错时返回 `True`，不是 `False`** —— 2026-09-28 修正。
       这里原来返回 `False`，而它自己的注释写着「判据抄 `overlay._is_editing`」——
       **判据抄了，倒向抄反了**，理由没跟着过来。overlay 那段逐字写着：
         「返回 False 会让不变量在没有可靠依据的情况下**主动抢走焦点** ——
           正在打字时被抢是最坏的失败模式。检测不出来就当作在打字, 保守。」
       → 两份拷贝各自漂、而且漂在**最不该漂的那一位**上，这正是本仓库
         「一条纪律两处定义」的同族事故。

    ⚠️ 参数是窗口（不是闭包）—— 见本段开头那条：守卫的每一拍必须是模块级函数。
    """
    try:
        fr = win.firstResponder()
        return bool(fr) and fr is not win and bool(fr.isFieldEditor())
    except Exception:                                         # noqa: BLE001
        return True                                           # 判不出来 = 当他在打字


def _win_release_focus(win) -> None:
    """把键盘还出去。

    ⚠️ 两个调用**分开 try** —— 合在一起时前一个抛错会连后一个都不做
       （`overlay._release_focus` 的注释逐字记过这条）。
    """
    try:
        win.makeFirstResponder_(None)
    except Exception:                                         # noqa: BLE001
        pass
    try:
        win.resignKeyWindow()
    except Exception:                                         # noqa: BLE001
        pass


def _sync_focus_border(field) -> None:
    """把一个输入框的聚焦指示同步到它当前的编辑状态。守卫每拍调（兜底），
    `panel.focus_field` 的事件钩子管即时那一下 —— 两条路调的是**同一个句柄**，都幂等。

    ⚠️ 收的是**控件**（句柄从 `field._focus_border` 取 —— 那是 `focus_field` 挂的）。
    ⚠️ 只读状态、**不夺焦点**（守卫那条不变量：检测不出来时什么都不做，绝不把焦点抢走）。
    """
    try:
        h = getattr(field, "_focus_border", None)
        if h is None:
            return
        editing = field.currentEditor() is not None
        if h.is_focused() != editing:
            h.set_focus(editing)
    except Exception:                                         # noqa: BLE001
        pass


def _guard_start(win, focus_fields=()) -> None:
    """起（或重起）守卫的链子 —— **在窗口上屏之后**调（`build()` 末尾 / `open_panel` 复用那条路）。

    ⚠️⚠️ 原来"定义完 `_focus_guard` 立刻调一次"，而那时窗口还没上屏：`isVisible()` 为 False
       → 那一版直接 `return`、**连末尾的 `callLater` 也一起跳过** → **这条守卫一次都没跑过**，
       docstring 里写的不变量从来没生效（2026-10-12 全仓审查核实）。
    ⚠️ `gen += 1`：给这一代编号（见 `_GUARD`）—— 上一次那条链子即使还有一拍在排队，
       醒来也会发现代号对不上而收手。
    """
    _GUARD["gen"] = _GUARD.get("gen", 0) + 1
    _GUARD.update(win=win, waits=0, focus=tuple(focus_fields))
    _GUARD["bg"] = S.get("bg")
    _GUARD["bg_tick"] = 0
    _guard_tick(_GUARD, _GUARD["gen"])


def _bg_paint(holder) -> None:
    """把后台任务行刷成当前状态（**模块级 + 只碰传进来的那几个视图**）。

    ⚠️ 数据源 `note_jobs.active()`（pid + 心跳判活）—— 与恢复函数**同一个定义点**；
       面板这里只读，不改任何任务状态。
    ⚠️ 任务跑完/挂掉 → 文字为空 → 整行隐藏。**不许留下「生成中」的假话**
       （那正是这个功能要消灭的东西）。
    ⚠️ 任何异常都只让这一拍不生效（`try` 在调用方）—— 面板不能因为读任务记录而坏。
    """
    if not holder:
        return
    lb, btn = holder.get("label"), holder.get("btn")
    if lb is None or btn is None:
        return
    try:
        import note_jobs as _nj
        act = _nj.active(root=holder.get("root"))
    except Exception:                                         # noqa: BLE001
        act = []
    text = bg_row_text(act, now=time.time())
    holder["stems"] = [str(x.get("stem") or "") for x in act if x.get("stem")]
    try:
        was = not lb.isHidden()
        lb.setStringValue_(text)
        lb.setHidden_(not text)
        btn.setHidden_(not text)
        holder["tick"] = holder.get("tick", 0) + 1
        if was != bool(text) and holder.get("foot_sync") is not None:
            holder["foot_sync"]()        # 后台任务行出现 / 消失 → 状态行伸缩
    except Exception:                                         # noqa: BLE001
        pass


def _guard_tick(state: dict, gen: int) -> None:
    """守卫的一拍。⚠️ **模块级 + 只吃纯数据**（理由见 `_GUARD` 那段）；`state` = `_GUARD`。

    `gen` = 调度这一拍时的那一代。**三个收手条件**，缺一不可：
      · `win is None` —— `do_close()` 已经关掉了（取消令牌）；
      · `gen` 对不上 —— 面板已经重建 / 被复用，这是上一代的链子；
      · 窗口一直不可见且等满 `_GUARD_MAX_WAITS` —— 兜底，别变成无界轮询。
    ⚠️ 正常路径上首拍就是可见的（链子起在 `orderFrontRegardless()` 之后）；`waits` 只在
       "不可见"时涨、可见时清零，只为"万一"存在。
    """
    from PyObjCTools import AppHelper
    win = state.get("win")
    if win is None or state.get("gen") != gen:
        return
    try:
        visible = bool(win.isVisible())
    except Exception:                                         # noqa: BLE001
        visible = False
    if visible:
        state["waits"] = 0
        # ⭐ 3.11 F：后台任务行跟着这一拍刷新（2 拍 ≈ 1 s —— 不用自己再起一条链子）。
        #    判据全在 `_bg_paint`；这里只负责"什么时候看"。
        state["bg_tick"] = state.get("bg_tick", 0) + 1
        if state["bg_tick"] % 2 == 0:
            _bg_paint(state.get("bg"))
        try:
            if win.isKeyWindow() and not _win_is_editing(win):
                _win_release_focus(win)
        except Exception:                                     # noqa: BLE001
            pass
        # ⭐ 聚焦指示的**兜底同步**（作者 2026-10-17 的白细框）：钩子那一刻没来的路径
        #    （面板失 key、程序化挪焦点、框被藏起来）在这里最多 0.5s 内自愈。
        for _f in state.get("focus", ()):
            _sync_focus_border(_f)
    else:
        state["waits"] = state.get("waits", 0) + 1
        if state["waits"] > _GUARD_MAX_WAITS:
            return
    AppHelper.callLater(0.5, _guard_tick, state, gen)


def _panel_key(kw) -> tuple:
    """面板复用判据：**界面结构**（有没有 `on_start` / `on_test_mode`）+ **读写目标**（那三个路径）。

    ⚠️ 为什么路径也要进键（2026-09-28 OCR 审计指出）：这三个参数**决定读哪儿写哪儿**。
       进了键之后，同一个进程里拿另一组根再开面板（隔离跑器与测试正是这么干的）
       会**重建**而不是复用 —— 复用的后果是：后面每一次增删改都写向**旧**路径，
       而本仓库有一条硬规矩「**测试必须隔离写端**」。不隔离就是写坏真数据。

    ⚠️ `str()` 归一化：调用方可能传 `Path` 也可能传 `str`，同一个位置不该因为
       类型不同就白重建一次。

    ⚠️ **别拿整个 `kw` 比** —— 里面还有数据类参数（如 whatsnew 的 payload），
       每次都可能不同，比进去就永远不复用、每次打开都白重建（实测踩到）。
    """
    parts = []
    for k in sorted(kw):
        v = kw[k]
        if callable(v):
            parts.append((k, "fn"))          # 只记"有没有" —— lambda 每次都是新的
        elif isinstance(v, (str, pathlib.Path)):
            parts.append((k, str(v)))        # 决定读哪儿写哪儿，归一化成 str
        elif v is None:
            parts.append((k, "-"))           # 缺席
        # 其余（bool / dict 之类的**数据**）不进键：不改界面结构、不改写端
    return tuple(parts)


def open_panel(**kw) -> Handles | None:
    """确保同进程只有一份面板（菜单栏 + 双击两条入口都可能来）。

    ⚠️⚠️ **按「有没有 `on_start`」定键，不是拿整个 `kw` 比。**
       最要命的一种：先在上课中从菜单栏开过（`on_start=None`，**故意不建**「开始上课」），
       那个面板还开着时再双击 `.app`（`on_start` 能兑现）——
       直接复用旧面板的话，**双击打开的面板没有「开始上课」按钮**。
       ⚠️ 但**别拿整个 `kw` 比**：调用方每次传一个新的 lambda 就永远不等，
       于是每次打开都白重建（实测踩到）。`on_start` 有没有，正是**改变界面结构**的那一项。
    """
    cur = S.get("panel")
    if cur is not None:
        if S.get("panel_key") == _panel_key(kw):
            cur.window.orderFrontRegardless()
            # ⚠️ 复用不重建面板 —— 守卫得自己重新上链（句柄跟着把手走）
            _guard_start(cur.window, focus_fields=getattr(cur, "focus_fields", ()))
            return cur
        cur.close()                       # 结构不同 -> 关掉重建（`S["result"]` 在模块级，不丢）
    h = build(**kw)
    S["panel"] = h
    S["panel_key"] = _panel_key(kw)
    return h


def show_tour(*, root=None) -> bool:
    """弹功能介绍卡（面板上「功能介绍」那颗按钮、`maybe_show_tour` 共用）。返回弹没弹出来。

    ⚠️ 一弹出来就记「看过这一版」—— 不等看完：用户可能直接点「开始上课」，进程随之退出，
       等 `on_done` 的话下次又弹（「弹一次」就成了「弹到看完为止」）。
    ⚠️ 卡片对象挂在 `S` 上：不留引用，窗口和按钮的 target 会被回收（同 `ready_targets`）。
    """
    import tour
    old = S.get("tour")
    if old is not None:
        try:
            old["close"]()
        except Exception:                                 # noqa: BLE001
            pass
    card = tour.build(on_done=lambda _f: S.pop("tour", None))
    if card is None:
        return False
    S["tour"] = card
    try:
        f = paths.tour_seen(root=root)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(tour.TOUR_VERSION, encoding="utf-8")
    except OSError:
        pass                                              # 记不下 = 下次再弹一次，不拦上课
    return True


def maybe_show_tour(*, root=None) -> bool:
    """双击 .app 打开开课面板时：没看过这一版介绍（新用户 / 升级）就弹一次。

    ⚠️ 只在双击那条路调（`entry_launch` 判 `CLASSLIVE_FROM_APP`）；终端 `cl` 和判据里不弹。
    ⚠️ 是在**开课前**弹，不是下课后 —— Owen 2026-10-13 定。
    """
    import tour
    try:
        seen = paths.tour_seen(root=root).read_text(encoding="utf-8")
    except OSError:
        seen = ""
    return tour.should_show(seen) and show_tour(root=root)


def _status(text) -> None:
    """把状态写进**当前**打开的那个面板 —— **不是**发起这次跑的那个。

    ⚠️ 跑 prep 中途关窗再开：旧的 `_done` 闭包捕获的是**旧面板**的 `set_status`/`refresh`
       → 结果写进一个已经 `orderOut` 的窗口 → **新面板永远看不到结果列表**，
       而 `busy` 已经清了 → 新面板里拖东西又被拒成「另一门课还在跑」= 幽灵在跑。
       → 一律走这里「查当前面板」，别捕获某一代。
    """
    h = S.get("panel")
    if h is not None:
        h.set_status(text)


def close_panel() -> None:
    h = S.get("panel")
    if h is not None:
        h.close()
