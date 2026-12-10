"""macOS 悬浮窗: 卡片式双语流动排版 + 流式打字机 + 文字描边。

布局(自下而上):
  ⌨ 输入行(单行可编辑, Enter 提交 / Esc 取消) —— 钉在面板最底部
  💡 术语行(钉在底部固定区, 不随句子走): **默认只列术语名**, 点一下才展开解析并钉住
  ▸ 草稿行(灰, 仅在没有流式时显示) / 草稿即时中文译文
  转录区 ×3: 每句 中文(18pt Medium, 最多两行)+ 英文(11pt Medium)
             最下是当前句(流式), 其上为历史 —— 上方旧、下方新。

背景: NSVisualEffectView 材质之上压一层半透明黑 scrim, 文字再加紧凑的黑色描边。
      材质在 drawRect 里绘制, 无法直接设背景色; 实测纯白底透过材质后亮度仍有
      0.363, 白字只有 2.54:1 —— 白底 PPT 上就看不清了。scrim 把底压暗, 描边
      负责把字从任意底色里切出来(字幕界通行做法: 轮廓比填充对比度更管用)。

按钮: 🌐 翻译开关 | ❓ 重点/没听懂 | ✕ 退出(走回调, 不硬杀进程)
     鼠标穿透不在面板上(开启后窗口忽略鼠标事件, 按钮会集体失效), 只从菜单栏 🎧 切换。
调用约定: main.py 保证所有方法都在主线程调用。
"""
from __future__ import annotations

import math
import os
import pathlib
import time
import typing

import motion
import panel
import objc_own
import text_diff
import caption_flow
import lang_gate
import uitokens

try:
    from AppKit import NSRunLoop, NSDate
    _HAS_APPKIT = True
except Exception:          # noqa: BLE001
    _HAS_APPKIT = False

# 模块级无 AppKit 依赖, 可安全直接导入。`LineLog` 给每行一个**身份号** —— 跨段半句合并
# 靠它把「尾句那一行 + 下一段首行」按身份定位（行号会漂, 见 `transcript_view.LineLog`）。
from transcript_view import LineLog, TranscriptView

# ---- 几何规范 ----
# 标定依据: 18pt Medium 的中文两行实测 42.0px, 故 47px 留 5px 余量。
# 全宽 628px 下一行约 33 个汉字; 实测 151 句真实定稿 p90=34 字、最大 56 字,
# 超过两行(66 字)的有 0 句 —— 两行覆盖 100% 观测数据。
#
# ⚠️ AppKit 的 NSTextField 里 NSLineBreakByTruncatingTail **强制单行、不换行**
#    (实测: 68 字中文在 Tail 模式下量得 21.0px = 一行, 在 WordWrapping 下 42.0px
#    = 两行)。所以"要换行又要省略号"在 AppKit 做不到 —— 想多行就必须用
#    WordWrapping + maximumNumberOfLines_(N)。原来的静默吞行 bug 正是
#    maxLines=1 + WordWrapping: 第二行被裁掉且没有省略号。
#    故: 多行标签(中文行/提升的英文行/展开态 💡)一律 WordWrapping;
#    单行标签(英文小字/收回态 💡)才用 TruncatingTail 拿省略号。
# ---- D 布局（2026-10-17 作者定版, 原型 artifact 5atKbvKuKib8uBLTGwhR8x v7）----
# 草稿不再单独放在面板底部, 而是并进转录区最底那一行（`caption_flow.caption_rows` 决定喂什么;
# 怎么画见 `transcript_view` 的「D 布局」）。`CLASSLIVE_LAYOUT=classic` 退回老布局。
LAYOUT_D = os.environ.get("CLASSLIVE_LAYOUT", "d").strip().lower() != "classic"
#: D: 转录区与术语行之间留的缝。
D_PIN_TAIL = 8.0
# 收回态显示几句: 老布局 2 历史 + 1 当前（草稿栏另占 71pt）; D 把草稿栏的高度还给转录区 → 4 句, 面板总高几乎不变。
VISIBLE_ROWS = 4 if LAYOUT_D else 3
WIDTH = uitokens.DEFAULT_WIDTH                    # 860（11-17 换皮前 660；用户拖过的尺寸记在 .window）
PAD = 16.0
#: 每行英文小字那一格：一行 18（11pt 实测行高 14 + 余量 4）+ 再一行 14 = 两行
#: （3.11，Owen 10-19；`transcript_view.EN_SLOT_LINES`）。
ROW_EN_H = 19.0 + 15.0 + 12.0                     # 一行 15（12pt 实测）+ 余量 4、再一行 15、段间距 12（11-17 前 11pt：18+14+12）
#: 英文 → 自己的中文。3.11 拍图量墨迹（Owen 10-19「不要拥挤、要高级优雅」）：间距要分三级 ——
#: 中文行内 ≈3pt < 英文贴中文 ≈8pt < 段与段 ≈21pt（≥ 2×，分组一眼可读）。原来 5.0 时英文→中文 12pt、
#: 段间 17.5pt，两级只差 1.5×，英文看着像挂在上一段下面。
ROW_GAP = 1.0
#: 只英·校 / 纯转录档没有中文：英文提成大字、英文小字那格空着 —— 只留段间距（3.11，Owen 10-19）。
#: 不收的话每行底下空 44 pt。
ROW_EN_H_SOLO = 12.0
ROW_ZH_H = 52.0                                   # 每行中文两行 = 2 × LINE_H(23.5) + 5（3.11 前 47）
ROW_H = ROW_EN_H + ROW_GAP + ROW_ZH_H             # 99.0（11-17 英文 12pt 前 97.0；3.11 前 70.0）
GLOSS_H = 20.0                                    # 💡 解析: 收回态 = 一行(尾部省略)
#: 术语行在**最后一次命中**之后留多久（秒）就自己收起（钉住的不收）。3.10.1：Owen 10-19
#: 「出现术语的时候它不会自动隐藏」。⚠️ 不能短到「名字只活 1 句」（`terms()` 那条老教训：
#: 跟着每句清空 = 太快消失）—— 20 s ≈ 5–8 句，够看一眼、够点开。
TERM_SHOW_S = 20.0
GLOSS_H_BIG = 46.0                                # 💡 解析: 展开态 = 三行(实测 42.0)+ 余量
# 草稿块 = **2 行 roll-up**(2026-09-27 起, 原为 1 行)。
# 高度是**实测**的: 11pt 单行 14.00px / 两行 28.00px, 12.5pt 单行 15.00px / 两行 30.00px
# (_measure_text_h 量的)。沿用单行时代那档余量(英文 4px / 中文 5px), 不缩字号。
# 依据与全部一手引用: docs/RESEARCH-live-caption-rollup.md §8
DRAFT_H = 32.0                                    # 2 行英文小字(28.00 实测 + 4 余量)
DRAFT_ZH_H = 35.0                                 # 2 行中文草稿(30.00 实测 + 5 余量)
# 为什么是 2 行、为什么只有底行可变、为什么断点要滞回 —— 依据见
# docs/RESEARCH-live-caption-rollup.md §8(逐条一手核过)。最短的出处:
#  · BBC §21.5 逐字「Two-lines of scrolling text should be used.」
#  · 47 CFR §15.119: 整行上移; 顶出的行「erased from memory and from the display」
#  · BBC §21.5:「`ebutts:multiRowAlign` should be avoided … since it can result in
#    lines being moved horizontally whenever a new word appears」← 断点滞回治的就是这个
ROLL_LINES = 2
ROLL_BREAK_WINDOW = 0.30      # 断点只在这段"理想点之前"的区间里挑
ROLL_HYSTERESIS = 8           # 底行长度与上一帧相差在此以内 -> 沿用旧断点(字符)
_CLAUSE_CHARS = ",;:，；：、—–"   # 从句边界锚点(中英都收: 草稿译文是中文)
#: 「讲一下」按钮（Owen 2026-11-17：段落总结做成了，按钮删掉；「提问或追问…」输入框与问答**保留**）。
#: ⚠️ 只拿掉按钮这个入口；问答线程 / 答案接管照常，由输入框触发。
ASK_BTN = False
#: ❓「重点 / 没听懂」按钮（Owen 2026-11-17 换皮后：「可以把问号暂时去掉」）。
#: ⚠️ 只拿掉顶栏这个入口；`_lost` / 旁路文件 `sessions/<同名>.lost.jsonl` / 课后指回都不动，改回 True 即恢复。
LOST_BTN = False
#: 档位胶囊的悬停说明（zh 档另有一句，见 `_sync_trans_button`）。
TRANS_TIP = ("点一下切换:\n"
             "  双语     —— 矫正英文错听 + 出中文\n"
             "  只英·校  —— 只矫正英文, 不出中文")
INPUT_H = 26.0                                    # ⌨ 单行输入框(含下方 1px 细线)
INPUT_GAP = 6.0                                   # 输入框与它上面那行(💡)的间隔
#: D 布局：鼠标进窗时字幕整体上让这么多，给输入框腾地方（不盖住最新一行）。
INPUT_LIFT = INPUT_H + INPUT_GAP
RULE_H = 1.0                                      # 输入框下方的细线: 取代填充块
RULE_A = 0.18                                     # 细线静止不透明度(白)
RULE_A_FOCUS = 0.45                               # 细线聚焦不透明度(白) —— 提到草稿那一档

# ---- 答案接管(Phase 3) ----
# 答案**接管转录区**渲染, 而不是新开一个槽位: 一段真实答案是 2000/1500/3150 字符
# (实测 3 轮 completion_tokens 499/375/786), 按 13pt 折行就有 250-535px —— 比收起态
# 的整个转录区(210px)还高, 连展开态(440px)都能吃满。只有"本来就最大的那块区域"
# 装得下。接管也顺带让"新字幕顶掉答案"不可能发生: 渲染源被整个换掉, 而 _history
# 只由 finalize() 追加、_render 从不碰它 —— 字幕在后台继续累积, 退出接管即重现。
GLOSS_PREFIX = ("EN：", "EN:")                     # 英文辅助行前缀(ANSWER_SYSTEM 锁定全角)
# 答案折行的上限。行槽的大字位是按"18pt 两行"标定的(ROW_ZH_H=47.0): 实测 18pt
# 一行 = 21.0px, 两行 = 42.0px, 三行 = 63.0px —— 所以阈值取在两行与三行之间。
# 答案沿用同一档, 读起来就是"更长的字幕卡片", 不需要任何新排版机制。
ANSWER_TEXT_H = 45.0


def _pinned(gloss_h: float) -> float:
    """底部固定区高度(⌨ 输入行 + 💡 + 英文草稿 + 中文草稿 + 各条间隔)。
    💡 会随展开/收回改变行数, 所以它是参数而非常量 —— 面板总高才不会算错。
    输入行必须算进来: _pinned 同时喂 PINNED_H / BASE_H / _apply_mode 的总高重算,
    漏掉任何一处, 面板高度与实际内容就会错位(输入框被裁掉或盖住滚动区)。"""
    if LAYOUT_D:
        # ⭐ 3.11（Owen 10-19「字幕几乎占满整个卡片」）：术语行挪进顶栏、输入框只在鼠标进来时
        #    从底部滑出（字幕整体上让 `INPUT_LIFT`，见 `_lift_tick`）—— 底部固定区只剩一条缝。
        return D_PIN_TAIL
    return INPUT_H + INPUT_GAP + gloss_h + 4 + DRAFT_H + DRAFT_ZH_H + 4


PINNED_H = _pinned(GLOSS_H)                     # = 127.0 收回态固定区(不含 8px 间隔)
BOTTOM_PAD = 12.0
HEADER_H = 34.0                                   # 顶部按钮条(与正文不重叠)
BASE_H = BOTTOM_PAD + PINNED_H + 8 + HEADER_H     # = 181.0(收起态除转录区外的固定高度)
HEIGHT = BASE_H + VISIBLE_ROWS * ROW_H            # = 391.0
# ⚠️ 上面三个数**是派生量**，唯一定义点在 `_pinned` / 这几个常量 —— 2026-09-28 审查
#    发现它们还写着改行数之前的旧值（98/152/362，那是 1 行草稿时代）。数错了会让人
#    拿错误的基准去核对布局。**改常量时顺手重算这三个注释**（当场这么算出来的：
#    26+6+20+4+32+35+4 = 127；12+127+8+34 = 181；181+3×70 = 391）。
#    ⚠️ 上面三个注释是**老布局**的值；D 布局（默认）是 26+6+20+8 = 60；12+60+8+34 = 114；114+4×70 = 394。

# ---- 用户可缩放 ----
# 行高**随宽度变**: 窄窗里中文一行装不下, 需要更多行才不吞字。
# 分档来自**实测 p100**(用 _measure_text_h 对 4797 句真实中文定稿逐句量折行高度,
# 取每个宽度下的最大所需行数):
#     面板 >=620px -> 2 行 (47px)      >=440px -> 3 行 (68px)
#     面板 >=360px -> 4 行 (89px)      更窄   -> 5 行 (110px)
# 这样最窄到 280px 仍然**一句不吞**。
# ⚠️ 关键: 变的只是"等高的那个值", **所有行依然等高** —— 回收池依赖的不变量
#    ("所有行等高")没有被破坏, 所以换一组统一尺寸是安全的。
#: 中文一行的**固定行高**。18pt Medium 字体自带 21.0（117%，偏紧）；3.11 起 1.3 倍 = 23.5
#: （Butterick 120–145%；中文宜偏松）。渲染与量折行同一个值（`transcript_view._zh_attr` / `_measure_zh`）。
LINE_H = 23.5
LINE_TIERS = ((620.0, 2), (440.0, 3), (360.0, 4))
MAX_LINES = 5
# ⚠️ 下限取**两个约束里更紧的那个**：
#   · 文字: 实测 **280px** 时 5 行即可零吞字（行数需求随宽度**单调不增** → 320 仍零吞字）
#   · 顶栏: 6 个可见按钮 + 间距实测需要 **286px**，加两侧 pad → **318px**
#     （2026-09-28 加第 7 个按钮时量的。⚠️ 在这之前 280 也放不下 —— 只是被切的是
#      **隐藏**的 `↓ 最新`，看不出来；加了 ❓ 之后被切的是一个**看得见**的按钮。）
#   `test_panel.py` 有一条按宽度扫的断言钉住这条：任何可见按钮都不许跑到面板外。
MIN_WIDTH = 320.0
MIN_ROWS = 1                                      # 最少露 1 句(作者: "一个句子也没关系")
EDGE_BAND = 5.0                                   # 缩放抓取带宽(px)
# ---- 窗口类型开关 ----
# 两条配方都实测过, 改这一个常量即可整条切换。详见 docs/OVERLAY-RESIZE-REVIEW.md
#
#   "titled"     Titled | FullSizeContentView + 隐藏标题栏 + 隐藏红绿灯
#                -> **原生四角 + 四边 8 向缩放、原生缩放光标、原生 live resize**
#                (AppKit 对无边框窗口只注册四条边的缩放区, 四角完全没有)
#                代价: AppKit 会给 Titled 窗口自动加一个标题栏 visual effect view,
#                      在浅色系统下把材质染灰 —— 靠 setAppearance_(DarkAqua) 抵消
#                      (实测面板中心亮度 0.314 -> 0.113)。
#
#   "borderless" 纯无边框
#                -> 材质外观最干净(不依赖上面那个经验补偿)
#                代价: **四角不能原生缩放**, 要自己实现; 而且自己实现时
#                      `movableByWindowBackground` 会吞掉 mouseDown, 两者互斥
#                      (实测: movable=True 时 pump 只看得到 MouseEntered/Moved)
#                移动仍然可用: movable=True + 视图 mouseDownCanMoveWindow->True
#
# ⚠️ 何时该切回 "borderless": 如果 macOS 升级后 Titled 那套坏掉。
#    已知先例: Warp #12393 / #12389 (macOS 27.0 beta) —— 红绿灯与四角/边缘
#    全部对鼠标无反应(辅助功能 API 仍可缩放)。**但那条的根因是 Warp 自己
#    额外加了一层 mouseDragged/Up 转发**, 与 Titled 配方本身无关; 我们没那层转发。
#    Ghostty #7568 (macOS 26) 则是 `macos-titlebar-style = transparent` 失效。
WINDOW_STYLE = "titled"

# 尺寸记忆。与 .course / .deepseek_key 同级同风格(各自模块管自己的小文件)。
# 读不到/写不进一律 fail-soft —— 缩放是便利功能, 不能因为它让课上崩。
import paths as _paths                              # noqa: E402
# ⚠️ 走 `paths.install_state`：测试设 `CLASSLIVE_INSTALL_STATE_DIR` 就不碰真 `.window`（2026-12-03）。
WINDOW_STATE_FILE = _paths.install_state(".window", pathlib.Path(__file__).parent)


def _lines_for_width(w: float) -> int:
    for thr, n in LINE_TIERS:
        if w >= thr:
            return n
    return MAX_LINES


def _zh_h_for(lines: int) -> float:
    return lines * LINE_H + 5.0                   # 2 行 = 52（3.11 前 2*21+5 = 47）


def _row_h_for(lines: int, solo: bool = False) -> float:
    return (ROW_EN_H_SOLO if solo else ROW_EN_H) + ROW_GAP + _zh_h_for(lines)

WEIGHT = 0.23                                     # NSFontWeightMedium
FLUSH_DT = 0.016                                  # 渲染合并闸门 = 一帧(约 60Hz)
#: 拖拽缩放那条**嵌套事件循环**的单次等待上限（秒）。只在整个 1 秒里**一个事件都没有**
#: 时才走得到，所以与跟手感无关；它的作用见 `_track_loop` 里那段（防主线程永久卡死）。
TRACK_TIMEOUT_S = 1.0

# ---- 三档模式(顶栏按钮循环切换) ----
# 为什么要三档而不是两档: 原来只有一个"译 开/关", 但**关掉后英文仍然过 DeepSeek 做
# 上下文矫正**(见 main.py `_emit` 的 `translating["on"]` 分支) —— 对"我根本不需要
# 翻译、也不想联 API"的人, 没有可选项。第三档把"完全不调 LLM"变成显式选择:
# 全程离线、零 API 成本、零首字延迟、也最省电。
#   both  双语     —— DeepSeek 矫正英文错听 + 出中文
#   en    只英·校  —— 只矫正英文, 不出中文(旧"译 关"的行为)
#   raw   纯转录   —— ASR 直出, 一个 LLM 请求都不发
#   zh    只转录   —— **中文课自动切过来的档**（L-2：连着 3 句中文 → 切这里）。
#                   行为与 `raw` 完全同形（`lang_gate.no_llm`），**但它照常上云识别**
#                   （Soniox 要认中文，关了就退回本地英文模型）；也不进胶囊循环 ——
#                   用户只能从它点回「双语」。
TRANS_MODE_TITLE = {"both": "双语", "en": "只英·校", "raw": "纯转录", "zh": "中文"}
# ⚠️ zh 胶囊写「中文」而不是「只转录」（Claude 11-17 定）：和「纯转录」只差一个字、一眼分不开；
#    「中文」两个字与「双语」同宽，直接说出这节课的样子（屏上只有中文原文）。
TRANS_MODE_DESC = {
    "both": "DeepSeek 矫正英文错听 + 出中文",
    "en": "只矫正英文, 不出中文",
    "raw": "完全不调 LLM, ASR 直出",
    "zh": "中文课(自动识别): 只出原文, 不翻译",
}
# 模式按钮做成「状态胶囊」：字是中性白，强调放在**底**上（浅白半透明胶囊），三档同一个样子、只换字。
# 为什么不按档上色（2026-10-11 作者嫌「双语」的绿色不好看）—— HIG 原话：
#   Toolbars「Reduce the use of … tinted controls」「prefer using the default monochromatic appearance」；
#   Color「To emphasize primary actions, apply color to the background rather than to symbols or text」
#        「Avoid redefining the semantic meanings of dynamic system colors」（绿 = 成功 / 黄 = 警告；
#        黄档还跟底部暖黄的术语行撞色）。
#   旁边的 ❓ / 讲一下 / 字幕 是**动作**（灰字），它是**状态** —— 胶囊把两类分开，不靠颜色区分档位。
#   质感靠**边缘一圈细高光 + 几乎透明的底**（macOS 新 Siri 玻璃、输入框下那排 Attach/Search 胶囊都这么做；
#   2026-10-11 作者看过 ohwow.design 后拍板）。只在用户碰它时动：悬停亮一档、切档时字淡入淡出 + 宽度过渡；
#   系统开了「减弱动态效果」就全不动。
MODE_CHIP_TEXT_ALPHA = 0.92
MODE_CHIP_BG_ALPHA = 0.09
MODE_CHIP_BG_HOVER_ALPHA = 0.16
MODE_CHIP_BORDER_ALPHA = 0.15     # 描边宽 = 1 物理像素（Retina 上 0.5pt）
MODE_CHIP_FONT_PT = 13.0          # 中等字重（HIG 正文默认字号）；同排动作按钮仍是 14pt 常规
MODE_CHIP_H = 22.0                # 圆角 = 高 / 2 → 整圆胶囊
MODE_CHIP_PAD = 10.0              # 在普通按钮 +10 之上再加 → 左右合计约 20pt
#: 「↓ N 句新的」——往回翻时浮在转录区右下角的提示。
#: ⚠️ 颜色 / 描边 / 圆角**复用** `MODE_CHIP_*`（同源，不另起 token）；只有尺寸单独
#: 定义，且**比模式胶囊小一档**（作者 10-17：「胶囊做得更紧凑一点，现在有点大」）。
#: 这四个数是**钉住的观感**：改它们 = 改样子，`tests/test_scroll_follow.py` 会红，
#: 必须是有意的（那个用例同时量「标题装得进这个框」）。
NEWLINE_FONT_PT = 12.0            # 字号（模式胶囊 13pt；`_ui_font` 自带 Medium 字重）
NEWLINE_H = 19.0                  # 高（模式胶囊 22）
NEWLINE_PAD = 6.0                 # 左右内边距（模式胶囊 10）
NEWLINE_MIN_W = 56.0              # 最小宽（「↓ 1 句新的」也得是个点得中的目标）
NEWLINE_INSET_B = 4.0             # 离转录区**底边**的距离（新内容那一头；原 6 → 4）
#: 箭头与文字的间距：**细空格**（普通空格在 12pt 下太开，作者要求「间距收紧」）。
#: ⚠️ 只进标题字符串，量宽/判据照旧量整串（没有第二套排版）。
NEWLINE_ARROW_GAP = "\u2009"
MODE_CHIP_ANIM_S = motion.STATE_S   # 切档：字淡入淡出 + 宽度过渡（时长统一在 motion.py）
MODE_CHIP_HOVER_S = motion.FEEDBACK_S
#: 切档时**整排 frame 过渡比文字淡换晚**这么多秒。来源: 字体/动效报告 §5 A7。
#: 理由: 同起同止 = 「字在动的同时框也在动」, 两个变化叠在一起读;
#: 错开一档是"一次只有一个东西在动"（design-taste-frontend §5 Motion MUST BE MOTIVATED）。
CHIP_FRAME_DELAY_S = 0.04
#: 档位小图标（SF Symbols）。默认关 —— 作者看了有/无两版对比图再定。
MODE_CHIP_ICONS = False
TRANS_MODE_SYMBOL = {"both": "character.bubble", "en": "textformat", "raw": "waveform",
                     "zh": "waveform"}          # zh 与 raw 同一个图标（行为同形，只差「上不上云识别」）

#: 胶囊点一下的**下一档**。纯函数（不碰 AppKit）—— `tests/test_lang_gate.py` 直接测它。
#: ⚠️ `zh` **不在循环里**：它是「自动语种」切出来的**一次性入口态**，用户点一下只能
#:    回 `both`（再从 both 走既有的 both → en → raw → both）。把 `zh` 塞进循环就得回答
#:    「手动进 zh 算不算手动换档（要不要置 `ever_off`）」，那是另一个决定，本单不做。
#: ⚠️ 原来直接 `order.index(self._trans_mode)` —— `zh` 不在元组里就是 **ValueError**（点一下就崩）。
# ⚠️ 2026-11-17 Owen：「纯转录」从胶囊里拿掉，只剩双语 ↔ 只英·校。`raw` 档本身**还在**
#    （`clctl mode:raw`、测试、旧调用方都能用，判据照旧），只是用户点胶囊到不了。
_TRANS_CYCLE = ("both", "en")


def next_trans_mode(mode: str) -> str:
    """胶囊轮换：`both ↔ en`；不在循环里的档（`zh` 自动切、`raw` 已从胶囊拿掉）点一下回 `both`。"""
    if mode not in _TRANS_CYCLE:
        return "both"
    return _TRANS_CYCLE[(_TRANS_CYCLE.index(mode) + 1) % len(_TRANS_CYCLE)]


def _reduce_motion() -> bool:
    # 留这个模块级名字是给测试打桩用的（`overlay._reduce_motion = lambda: False`）；读法在 motion.py。
    return motion.reduce_motion()

# pump() 每轮的让步窗口。**这是滚动跟手度的天花板**:
# 固定 8ms 让步会让 pump 只有 ~113Hz, 而此时触控板手势正以 120Hz 投递事件 ——
# 等于欠采样, 手感就是"帧率低"。改成两档: 手势期间热轮询, 空闲才让 8ms 省 CPU。
#
# ⚠️ 关键不是"本轮有没有事件", 而是"**最近**有没有事件"。若只在"本轮派发过事件"
#    时才不让步, 那么两批滚轮事件之间那一轮(队列空)会睡满 8ms, 下一批事件就在
#    队列里干等最多 8ms 才被排空 -> 视口更新被量化到 8ms 桶, 与 120Hz 手势拍频
#    = 肉眼所见的"卡顿"。所以要按"距上次事件多久"判定, 见 PUMP_ACTIVE_S。
#
# ⚠️ 但热档**不能真的什么都不做**: 不跑 run loop 时 CoreAnimation 不提交,
#    画面会**整个冻住**(实测: 让步=0 时滚到别处截图全空白)。
#    解 = `runUntilDate_(NSDate.distantPast())`: 立刻返回但**仍跑完一轮** run loop。
#    实测 0.003ms, 比睡 0.0001s(0.128ms)快 40×, 且截图内容正确 -> 零尾延迟。
#    (旧值 0.0002 的让步尾部实测能到 8ms 量级, 会把个别帧顶过 8.3ms 而掉帧。)
PUMP_IDLE_S = 0.008              # 热档让步的**兜底值**（≈ 120 Hz 周期）。⚠️ 正常路径不再用它 ——
                                 # 见 `_hot_wait_s()`：热档跟随窗口所在屏幕的刷新率；只有
                                 # 拿不到屏幕 / 刷新率坏值时才退回这个数（宁可多刷，不可少刷）。
PUMP_ACTIVE_S = 0.15             # 距上次事件在此窗口内 = 手势进行中 -> 热轮询

# ⭐ 3.9.7 省电（2026-10-16，同一段 240 s 真课回放，电池供电，A/B/A/B）:
#   现状（空闲也让 8 ms）：整机 7.56/7.10 W，中断唤醒 32387/32312 次，主线程 CPU 14.1/15.5 s。
#   只把空闲档改成 0.05 s：5.77/5.79 W、唤醒 9470/9488、主线程 9.7/9.9 s —— **省到了**，
#   但 0.05 会把「上滚」那种**逐帧推进**的动效拖到 ~20 fps，观感不能接受。
#   → 分两档：「有东西在动」（见 `_motion_active()` 的清单）沿用**热档**
#     —— 一帧都不许慢（热档时长后来改成跟随屏幕刷新率，见下面那段）；「什么都没在动」才拉长到 `PUMP_IDLE_LONG_S`。
#   ⚠️ 新数据进来**不能等满**这段时间 —— 见 `wake()`（跨线程投一个 AppDefined 事件，
#      `_wait_interruptible()` 里的 `nextEventMatchingMask_untilDate_` 会立刻返回）。
PUMP_IDLE_LONG_S = 0.1           # 空闲（没有任何逐帧推进的东西在跑）的让步
PUMP_HIDDEN_S = 0.25             # 窗口不可见（收起 / 完全被遮挡 / 屏幕睡眠）的让步；仍靠 wake() 收数据
LOOP_YIELD_TOL_S = 0.005        # U1-A：让步实际耗时超出计划多少以内仍算让步（调度抖动）
LOOP_EV_MIN_S = 0.01            # U1-A 卡顿探针：派发慢于它的事件才记类型（噪声不记）
# ⭐ 3.9.7 追加（2026-10-16，作者）：热档让步**跟随窗口所在屏幕的刷新率**，别再写死 8 ms。
#   上面那行 `PUMP_IDLE_S = 0.008` 是 120 Hz 周期（8.33 ms）的近似。作者发现有人用
#   60 Hz 的 MacBook Air：8 ms 让步让 pump 跑 ~125 Hz —— 比面板快一倍，白烧 CPU，
#   一个像素都不多画；反过来在 120 Hz 屏上退到 16.7 ms 就每帧都晚半拍。
#   → 热档让步 = `1 / screen.maximumFramesPerSecond()`（120 Hz → 8.33 ms，60 Hz → 16.7 ms），
#     由 `_hot_wait_s()` 取、按**屏幕对象身份**备忘（见那里的 docstring）。
#   ⚠️ 只改**让步间隔**：动效时长 / 曲线一个字节没动（`probe_motion.py` 改前改后逐条一致）。
#: 让步档位（`_pump_tier()` 返回；`_pump_wait_s()` 与 `_yield_to_runloop()` 共用**同一份**判据）。
WAIT_GESTURE, WAIT_HOT, WAIT_IDLE, WAIT_HIDDEN = "gesture", "hot", "idle", "hidden"
#: ⭐ 3.9.8 ⑤：字幕视图采样（可见行数 / 档位行数 / 面板宽）的最小间隔 —— 1 Hz。
#: 它是统计量不是动画，每帧量等于白烧 CPU；采集器侧再按时间加权成"各档累计秒数"。
VIEW_SAMPLE_S = 1.0
#: `self._hot_screen` 的初值 —— `None` 是**合法缓存值**（拿不到屏幕），所以不能用它当"没算过"。
_HOT_UNSET = object()
#: `wake()` 投的 AppDefined 事件的 subtype —— 用来把「唤醒令牌」与真实事件分开
#: （真实事件照旧算「用户刚动过」，令牌不算，否则每来一帧数据都会把热档续 0.15 s）。
WAKE_SUBTYPE = 0x3970
#: `occlusionState` 的**更新延迟**：刚 `orderFrontRegardless` 之后要跑一轮 run loop 才
#: 反映真实可见性（实测：立刻读到的是旧的 8192）。这段时间内不据它降级。
_OCCLUSION_SETTLE_S = 0.5


def _is_wake_event(ev) -> bool:
    """这是 `wake()` 投的唤醒令牌吗（不是用户事件）。"""
    try:
        from AppKit import NSEventTypeApplicationDefined
        return (ev is not None and ev.type() == NSEventTypeApplicationDefined
                and int(ev.subtype()) == WAKE_SUBTYPE)
    except Exception:                                 # noqa: BLE001
        return False


def _screen_hot_wait(screen) -> float:
    """屏幕的刷新周期（秒）。拿不到屏幕 / 值 ≤0 / 异常 → `PUMP_IDLE_S`。

    ⭐ 3.9.7 追加：热档让步按屏幕刷新率走（见 `PUMP_IDLE_S` 下面那段）。
    ⚠️ **坏值一律退回热档兜底**（`PUMP_IDLE_S`）：宁可多刷一点，绝不因判不出来而少刷
       （少刷 = 动效被拖慢，正是这次要防的另一头）。
    """
    if screen is None:
        return PUMP_IDLE_S
    try:
        hz = float(screen.maximumFramesPerSecond())
    except Exception:                                 # noqa: BLE001
        return PUMP_IDLE_S
    if not (hz > 0.0) or hz == float("inf"):          # 0 / 负 / NaN(比较恒假) / inf 都是坏值
        return PUMP_IDLE_S
    return 1.0 / hz


# 白底可读性: 实测纯白底透过 HUDWindow 材质后亮度仍有 0.363(因材质最多把白
# 压掉约 64%), 白字对它只有 2.54:1 —— 这才是"白底看不清"的真因。
# 压一层 alpha 黑 scrim 后有效亮度 L=1-a(近似), 实测:
#   a=0.30 → 3.02:1   a=0.45 → 3.33:1   a=0.85 → 4.60:1
# 想纯靠填充色达到 AA(4.5:1) 需要 a≈0.85, 那等于放弃毛玻璃。
# 所以采用字幕界通行做法: 中等 scrim 压底 + 紧凑描边勾轮廓 —— 轮廓不透明度
# 决定可读性, 底子只需压暗到让轮廓有依托。实测在纯白 PPT 上清晰可读。
#
# 2026-09-24 用"黑底/白底双拍"复量(采样在转录区空白处, 面板 frame 内 55%W/62%H):
#     scrim  黑底    白底    透射率(Lw-Lb)  白字对比度(1.05/(Lw+0.05))
#     0.45   0.049   0.354   0.306          2.60:1   ← 改之前
#     0.38   0.056   0.401   0.345          2.33:1   ← 现在(用户要"透明感强一点点")
#     0.32   0.060   0.437   0.376          2.16:1
#     0.26   0.065   0.477   0.411          1.99:1
# ⚠️ 上面那行"a=0.45 → 3.33:1"是**旧配方**下测的, 与本次实测(2.60:1)对不上,
#    别引用那三个数。真数看这张表。可读性实际由描边(见 _make_shadow)承担,
#    纯白底上仍清晰; 但继续往下调 scrim 收益递减、白底最先失守, 0.32 是底线。
# ⚠️ 数值的唯一定义点在 `panel.py`（配方在那边）。**这里不放别名** ——
#    放了就等于同一个数字有两个看起来都权威的名字，下一个人有五成概率改错那一个。
#    要读它：`panel.SCRIM_ALPHA`。（下面注释里提到的 SCRIM_ALPHA 也是指那一个。）


# ---- 字体工厂（字幕/面板里 `NSFont.systemFontOfSize_weight_` 的**唯一出口**）----
# ⭐ 来源: 字体/动效报告 §5 方案 A1 / A2。
#
# **A1 等宽数字（tnum）**：现状的 SF Pro 数字是**比例宽度**——本轮实测 @18pt,
#   `MC = 12.5` 与 `MC = 18.7` 的行宽差 **0.70pt**、`MC = 111.1` 差 **2.64pt**。
#   实时字幕里数字每 1–2 秒刷一次, 整行会轻微**横向"呼吸"**。挂上
#   `kNumberSpacingType(6) = kMonospacedNumbersSelector(0)` 后 spread = **0.000**。
#   ⚠️ 它只改数字的**横向推进宽度**, 不动字面、不动行高 —— 所以 `LINE_H` /
#   `ROW_ZH_H` / `LINE_TIERS` 全部继续成立（报告 §6.1 明写了这个例外）。
#
# **A2 只做收拢**：把散落的同类构造（`_answer_font` / f_zh / f_en / f_big /
#   输入框 / `_label` / 模式胶囊）收进同一个工厂, **不换字体家族**。
#
# ⚠️ 量字体必须用代码里真正用的构造器（`systemFontOfSize_weight_`）——
#   `fontWithName_(".AppleSystemUIFont", …)` 会静默解析到别的字体（报告 §2.4 的坑）。
#
# **C3 标点挤压（`palt`）**：中文标点默认**全角**，`palt`（比例宽度）把标点与
#   汉字之间那份空白收紧 —— 报告 §3.5 实测同一批真句子省 **1.5% / 2.7% / 2.4%**，
#   W3C `clreq`「Compression Rules for Punctuation Marks」就是这么规定的
#   （<https://github.com/w3c/clreq>）；同族里 `halt`(半宽) 在系统 CJK 回退上
#   **实测 0 变化**，所以只用 `palt`。
#   常量取自 SDK `CoreText.framework/Headers/SFNTLayoutTypes.h`（本机核过）:
#   `kTextSpacingType = 22`、`kProportionalTextSelector = 0` —— pyobjc 的两个模块
#   （AppKit / CoreText）都**不导出**这两个名字，所以只能写字面量 + 这条出处。
#   ⚠️ 只改**横向推进宽度**、不动字面也不动行高 —— 与 A1 的 `tnum` 两条正交，
#   `LINE_H` / `ROW_ZH_H` / `LINE_TIERS` 全部继续成立（判据钉着行高不变）。
#: `_ui_font` 挂上去的 OpenType feature 表: `(type, selector)` 两项 ——
#: ① 等宽数字(A1) ② 中文标点挤压(C3)。常量值的一手出处就是上面两段注释里的
#: `SFNTLayoutTypes.h`（`kNumberSpacingType=6` / `kMonospacedNumbersSelector=0`、
#: `kTextSpacingType=22` / `kProportionalTextSelector=0`）。
#: ⚠️ 单列成常量是为了**判据能只换一项**（`tests/test_text_stability.py` 的 C3 那节
#: 把 22 那一项摘掉当"改前"用）—— 自己另建一份字体构造函数量出来的数**不可信**:
#: CoreText 对同一 (字号, 字重) 的字体有缓存, 先摸过一把**没挂 feature** 的同尺寸字体,
#: 之后 `fontWithDescriptor_size_` 出来的那份量到的就是**没挂 feature** 的宽度
#: （2026-10-16 实测, 连续两次复现；本函数这条路径不受影响）。
UI_FONT_FEATURES = ((6, 0), (22, 0))


def _ui_font(size: float, weight: float = WEIGHT):
    """系统字体（SF Pro / 汉字回退苹方）+ **显式等宽数字 + 中文标点挤压**。拿不到就原样回落。"""
    from AppKit import (NSFont, NSFontFeatureSettingsAttribute as _FEAT,
                        NSFontFeatureTypeIdentifierKey as _TYPE,
                        NSFontFeatureSelectorIdentifierKey as _SEL)
    f = NSFont.systemFontOfSize_weight_(float(size), float(weight))
    try:
        desc = f.fontDescriptor().fontDescriptorByAddingAttributes_({
            _FEAT: [{_TYPE: t, _SEL: s} for t, s in UI_FONT_FEATURES]})
        return NSFont.fontWithDescriptor_size_(desc, f.pointSize())
    except Exception:                           # noqa: BLE001 加不上就退回落(数字照旧, 只是会呼吸)
        return f


def _make_shadow():
    from AppKit import NSShadow, NSColor
    sh = NSShadow.alloc().init()
    # 紧凑高不透明描边: 在任意底色(纯白 PPT / 彩图)上把字从背景里切出来。
    # 旧值 blur 3.0 / α0.85 太糊, 浅底上反而脏。
    # 2026-10-16(A3, 报告 §5): 模糊 1.5 → **0.0**、α 0.80 → **0.85**, offset 不变。
    # 理由: 字幕可读性**由描边承担**(见上面 SCRIM 那段实测: 白底只有 2.33:1),
    # 而模糊阴影的边缘是软的 —— 无模糊 + 更高不透明度是 Netflix/BBC/ITV 那一档
    # 字幕的配方(ITV 逐字 "white text on a solid black background for optimum
    # legibility"), 也是本文件 247 行早就写下的结论。
    # 2026-10-17(Owen 并排看过选 C): 改成**不偏移的居中光晕** blur 1.5 / α0.75。
    # 偏移 (0, -1) 的硬描边只压在字的下沿: 身后是亮窗口时磨砂面板变成中灰,
    # 那条黑下沿就成了一道重影; 深色背景下面板近黑才看不出。居中光晕四周均匀, 不再有方向。
    sh.setShadowColor_(NSColor.blackColor().colorWithAlphaComponent_(0.75))
    sh.setShadowBlurRadius_(1.5)
    sh.setShadowOffset_((0.0, 0.0))
    return sh


def _measure_text_h(text: str, width: float, font, line_h: float | None = None) -> float:
    """文本按给定宽度折行后的**实测**高度(px)。主线程调用(AppKit)。

    用 AppKit 自己的排版引擎量, 不猜字符宽度: 折行的判据必须与标签渲染时的
    换行规则**同源**, 否则会出现"我们以为放得下、标签却静默裁掉第三行"
    (NSTextField 在 maximumNumberOfLines 超限时不留省略号也不报错)。"""
    from AppKit import (NSAttributedString, NSMakeSize, NSFontAttributeName,
                        NSStringDrawingUsesLineFragmentOrigin, NSMutableParagraphStyle,
                        NSParagraphStyleAttributeName)
    at = {NSFontAttributeName: font}
    if line_h is not None:                       # 固定行高（中文那格，见 `LINE_H`）
        ps = NSMutableParagraphStyle.alloc().init()
        ps.setMinimumLineHeight_(line_h)
        ps.setMaximumLineHeight_(line_h)
        at[NSParagraphStyleAttributeName] = ps
    a = NSAttributedString.alloc().initWithString_attributes_(text, at)
    return a.boundingRectWithSize_options_(
        NSMakeSize(width, 1e7), NSStringDrawingUsesLineFragmentOrigin).size.height


def _measure_attr_h(attr, width: float) -> float:
    """**属性串**按宽度折行后的实测高度（px）。`_measure_text_h` 的属性串版。

    ⚠️ 为什么单开一个：知识点那种「一段话两种字重」用的是 `NSMutableAttributedString`，
       拿它去问单字体版会按纯文字量（字重不同 → 折行点不同 → 卡片高度会差一行）。
    """
    from AppKit import NSMakeSize, NSStringDrawingUsesLineFragmentOrigin
    return attr.boundingRectWithSize_options_(
        NSMakeSize(width, 1e7), NSStringDrawingUsesLineFragmentOrigin).size.height


def _text_width(text: str, font) -> float:
    """单行排版宽度(px), AppKit 实测。"""
    from AppKit import NSAttributedString, NSFontAttributeName
    return NSAttributedString.alloc().initWithString_attributes_(
        text, {NSFontAttributeName: font}).size().width


def _wrap_zh(text: str, label_w: float, font, final: bool) -> str:
    """转录区中文按词组折行(`linebreak.wrap`)。宽度口径与 NSTextField 对齐:
    单元格左右各留 2px → 实排可用 `label_w - 4`; 我们再留 2px 余量取 `label_w - 6`,
    宁可少放半个字也不能让 AppKit 再折一次(多出的那行会被档位静默裁掉)。"""
    import linebreak
    natural = max(1, int(round(_measure_text_h(text, label_w - 4, font, LINE_H) / LINE_H)))
    return linebreak.wrap(text, lambda s: _text_width(s, font), label_w - 6,
                          natural_lines=natural, final=final)


def rollup_lines(text, height, line_h, prev_base_len=None):
    """草稿文本 -> 至多两行的显示串(行间插 "\\n"), 外加底行长度供下帧滞回。

    ⚠️ 这是**纯函数**: 高度怎么量由调用方注入。生产环境传 AppKit 实测
    (`_measure_text_h`), 测试里传一个按字数算的假函数 —— 所以本函数不用起
    AppKit 就能验, 而验的正是"断点挑在哪"这个真会出错的地方。

    三条不变量:
    1. **尾锚定** —— 装不下从**前面**丢字。读到的永远是最新的那一截, 旧字是
       **整块**离场, 而不是从中间被挖掉。
    2. **一行不占两个槽** —— 放得下一行就只给一行(草稿短时不该出现空的上行)。
    3. **断点尽量不动** —— 新词进来时若沿用上一帧的断点仍合法, 就沿用;
       否则整行文字会随每个新词横向跳(BBC §21.5 点名的那件事)。

    返回 `(display, base_len)`:`base_len` 原样传回给下一帧的 `prev_base_len`。
    """
    # ⚠️ 先把文本里的**换行类字符**归一掉: 换行归我们的排版管, 文本不许自带。
    #    否则一个 `\n` / U+0085(NEL) / U+2029(PARA SEP) 就会让**单个字符**量出两行高
    #    (2026-09-27 实测: 11pt 下这两者都量到 28.00 = 两行), 于是下面"最长只占一行的
    #    后缀"会变成**空串** —— 那条路一旦走到, 兜底就只能端上整段(头锚定), 而 AppKit
    #    会把尾裁掉, 丢掉的正好是**最新的字**, 恰是本函数要防的。
    #    归一之后非空才**可证**: 任何单字符都只占一行。
    #    `str.split()` 一次覆盖 \t \n \v \f \r \x1c-\x1e \x85 与 U+2028/U+2029 —— 全部。
    text = " ".join(text.split())
    if not text:
        return "", None
    # 容差取**行高的 10%**, 不写死常数: 判据是 "高度 ≤ n × 行高", 而实测高度总是
    # 行高的整数倍, 所以阈值要落在"n 行"与"n+1 行"之间的空档里 —— 按行高缩放才
    # 始终落得进去; 写死 0.5px 时, 一旦行高不是整数(缩放/换字号)就会卡在边界上,
    # 把"两行放得下"判成放不下 → 后缀窗口白白缩短 → **丢内容**。
    eps = max(0.5, 0.1 * line_h)
    if height(text) <= line_h + eps:
        return text, None
    # 尾锚定: 最长"折成 `ROLL_LINES` 行放得下"的后缀。
    # ⚠️ 二分方向: 高度对**后缀长度**是单调的(越短越矮), 所以要找的是"最左边那个为真的
    #    下标", 不是"最大下标"。写成后者会把 lo 一路留在 0 —— 因为空后缀恒为真
    #    (height("") = 0), 于是"最长后缀"退化成**整个串**。
    # ⚠️ 行数从 `ROLL_LINES` 来, **别在这儿写死 2**: 写死就变成盒子(用 ROLL_LINES)
    #    与上限(用 2)两个定义点, 改 ROLL_LINES=3 会得到"三行的盒子 + 两行的上限"。
    a, b = 0, len(text)
    while a < b:
        mid = (a + b) // 2
        if height(text[mid:]) <= ROLL_LINES * line_h + eps:
            b = mid
        else:
            a = mid + 1
    s = text[a:]
    if not s:
        return "", None
    # 3) 上行能有多长(理想断点)
    a, b = 1, len(s)
    while a < b:
        mid = (a + b + 1) // 2
        if height(s[:mid]) <= line_h + eps:
            a = mid
        else:
            b = mid - 1
    ideal = a
    # 4) ⚠️ **下行自己也必须放得下一行** —— 光有第 2 步不够: "整段塞得进 2 行高度"
    #    不等于"从中间任意一点切开后两半各占一行"。漏掉这一步, 断点稍微靠前就会让
    #    下行溢出成第 3 行 —— 而第 3 行被 maximumNumberOfLines 静默吃掉(正是本文件
    #    头说的那个坑)。断点下界 = 让后缀恰好放得下一行的最小下标。
    a, b = 0, len(s)
    while a < b:
        mid = (a + b) // 2
        if height(s[mid:]) <= line_h + eps:
            b = mid
        else:
            a = mid + 1
    lo_ok = a
    # ⭐ 最长"只占一行"的后缀**不必另搜一遍**: 一行放得下 ⟹ 两行也放得下, 所以在
    #    text 上直搜出来的下标, 就是"s 的起点 + s 上的 lo_ok" —— 即 `s[lo_ok:]`。
    #    删掉那次二分省下约 **30%** 的测量(实测 8-9 次 / 共约 30 次), 且是**等价替换**
    #    (41,296 例真实数据 0 处不等价)。
    #    ⚠️ **它非空是可证的**, 靠的是开头那次归一化: 任何单字符都只占一行, 所以
    #    `lo_ok ≤ len(s) - 1` 必然成立。**别**再给它加 `or text` 之类的兜底 ——
    #    那会端上**整段**(头锚定), AppKit 再把尾裁掉, 丢的正是最新的字;
    #    一个"防呆"反而违反本函数的第 1 条不变量。
    one_line = s[lo_ok:]
    if lo_ok > ideal:
        # 一行 + 一行的组合根本拼不出来(极窄窗、或有个比整行还长的词):
        # 退回只显示最后一行。**丢的是最前面的字, 也就是 roll-up 本来就会丢的那部分**,
        # 而不是从中间挖掉一块。
        return one_line, None
    # 5) 候选断点, 降级链: ① 从句边界 ② 词边界 ③ 只好硬断
    floor = max(lo_ok, int(ideal * (1.0 - ROLL_BREAK_WINDOW)))
    clause = [i for i in range(ideal, floor - 1, -1) if s[i - 1] in _CLAUSE_CHARS]
    words = [i for i in range(ideal, floor - 1, -1) if s[i - 1].isspace()]
    cands = clause or words or [ideal]
    # 别把一两个词单独留在上行(Netflix: avoid having just one or two words on the top line)
    rich = [k for k in cands if len(s[:k].split()) > 2]
    if rich:
        cands = rich
    # 滞回: 在候选里挑**底行长度最接近上一帧**的那个。⚠️ 不能写成"先按容差过滤
    # 再取 max" —— 候选彼此只差几个字符, 那样两边通常同时入选, max 又把结果拉回原处,
    # 等于没做。这里 prev 只会把断点**往左拉**到候选范围内, 不会拉出窗口。
    k = max(cands)
    if prev_base_len is not None:
        near = [c for c in cands if abs((len(s) - c) - prev_base_len) <= ROLL_HYSTERESIS]
        if near:
            k = min(near, key=lambda c: abs((len(s) - c) - prev_base_len))
    top, base = s[:k].strip(), s[k:].strip()
    if not top or not base:
        return one_line, None
    return f"{top}\n{base}", len(base)


# ---------------------------------------------------------------- 课堂纲要的行
#: 纲要里「大字」那档用的字号 —— 与答案接管**同一个字号**（`_answer_font`，18pt）。
#: ⚠️ 刻意复用而不是另定一档：纲要和答案都是"正文级"的阅读材料，
#:    再切一个新字号只会多一个要维护的档位。


#: 「上次看到这里」那条分隔线的**唯一文案**。
#: ⚠️ 两处会用到它：`build_outline_rows` 插它、`_scroll_outline_to_divider` 找它 ——
#:    写成两个字面量的话，改一处文案滚动就会**静默失灵**（找不到那条 → 退化成滚到顶）。
OUTLINE_DIVIDER = "— 上次看到这里 —"

#: 章节条的字号与文字透明度。
#:
#: ⚠️⚠️ **单看这个 α 会误判可读性** —— 面板的设计是「**低 scrim + 黑描边**」：
#:    `_label` 给每个标签挂 `setShadow_(self._shadow)`（`_make_shadow`：居中光晕 黑 α0.75 /
#:    blur 1.5 / offset (0,0)），逐字「在任意底色（纯白 PPT / 彩图）上把字从背景里切出来」。
#:    ⚠️ **这一点本文件 228–252 行早有记录**（2026-09-24 黑底/白底双拍实测：
#:    scrim α0.38 → 白底之上白字对比度只有 **2.33:1**，而结论是
#:    「可读性**实际由描边承担**，纯白底上仍清晰」）。
#:    → ⭐ 所以 HIG 那条「小字 7:1」在这块面板上**本来就不适用**（面板有意用通透换对比度）。
#:      ⚠️ 我 2026-09-30 重测了一遍（满屏纯黑/纯白当底、上屏截图取样），
#:      数对得上（白底之上 2.7–3.5），**但把它当成新发现是错的 —— 它早就写在上面了。**
#:
#: 那这个 α 还量它干嘛 —— 量的是**它和邻居齐不齐**（沿用既有视觉词汇，不发明新的）：
#: 面板内部底色**跟着底走**（实测 纯黑底 `#100d0e` L=0.0043 / 纯白底 `#686566` L=0.1321，差 30.7 倍），
#: 12pt 的小字在这两端分别是：
#:
#: | α | 黑底之上 | 白底之上 | |
#: |---|---|---|---|
#: | 0.50（`_draft_lbl`） | 5.34 | 2.73 | |
#: | **0.65（本条）** | **8.38** | **3.49** | 落在邻居中间 ✅ |
#: | 0.78（`_draft_zh`） | 11.79 | 4.26 | |
#:
#: ⚠️ 用白色而**不是**暖黄 —— 暖黄已被术语行占着（`_gloss_lbl`），HUD 章说「use color sparingly」。
CHAPTER_FONT_SIZE = 12.0
CHAPTER_TEXT_ALPHA = 0.65
#: 章节条开头那个功能名（画成 `uitokens.TEXT_3`，后面的标题是 `TEXT_2`）。两个空格 = 稿里的 gap。
CHAPTER_LEAD = "实时总结  "
#: 章节条左边的分栏小图标（SF Symbols；稿里那个「左右两栏」的框）。
CHAPTER_ICON = "sidebar.right"
CHAPTER_ICON_PT = 12.0
CHAPTER_ICON_GAP = 6.0
#: 术语胶囊（稿 `.term`）：术语名与解析之间的分隔 / 没钉住时的提示 / 胶囊的底、边与内边距。
GLOSS_SEP = "   "
#: 右栏「收起」按钮的字号（与右栏标题同一档的小字）。
PANE_CLOSE_PT = 12.0
GLOSS_OPEN = "点开解析"
GLOSS_PILL_BG = 0.07
GLOSS_PILL_BORDER = 0.10
GLOSS_PILL_PAD = 10.0
GLOSS_PILL_H = 22.0
EAR_D = 6.0                       # 「在听」小点直径(pt)
EAR_GAP = 6.0                     # 小点与章节条之间
EAR_ON_ALPHA = 0.85               # 听到人声
EAR_QUIET_ALPHA = 0.22            # 安静(仍看得见: 「它在, 只是现在没人说话」)
#: VAD 翻回「没人声」之后小点**再亮这么久**才开始灭（VAD 自己已有 0.35 s hangover）。
#: 2026-10-14 离线量（两段 10 分钟真课音频喂 `vad.Segmenter`）：现状每分钟切 13.5–13.7 次、
#: 其中 5.0–5.6 次是「暗不到 1 秒又亮」—— 就是作者说的「一下亮一下不亮」。
#: 再保持 0.45 / 0.8 / 1.2 s → 每分钟切 4.5–5.9 / 2.9–4.3 / 2.3–3.1 次；取 0.8（短暗降到 0.6–1.2 次/分）。
EAR_HOLD_S = 0.8

# 顶栏按钮「鼠标不在就淡出」（2026-10-14 作者拍板，`docs/PLAN-396.md` §2）：
#   上两小时课，❓ / 讲一下 / 双语 / – / ✕ 一直在视线里；鼠标进悬浮窗才出来。
#   ⚠️ 「在听」小点、章节条、字幕**不跟着藏**（它们是内容 / 状态，不是控件）。
BAR_GRACE_S = 3.0      # 刚开课先亮着这么久，让人知道按钮在哪
BAR_LEAVE_S = 0.4      # 鼠标出去后再等这么久才淡出（擦边划过不闪）
# 「–」藏起字幕后贴在屏幕边上的小把手（点一下叫回来）。比菜单栏图标好找：刘海挤不掉它。
TAB_W = 22.0
TAB_H = 56.0
TAB_TUCK = 8.0         # 往屏幕外藏进去的宽度 → 贴边那侧的圆角看不见，像从边上长出来
TAB_IDLE_ALPHA = 0.55  # 平时半透明，别在 PPT 边上抢眼；鼠标进去 1.0


def edge_tab_frame(win, vis) -> tuple[tuple[float, float], tuple[float, float], str]:
    """把手放哪：贴**离字幕窗中心更近**的左 / 右屏幕边，竖直方向对齐字幕窗中线（夹在可见区内）。

    `win` / `vis` 都是 `((x, y), (w, h))`（AppKit 坐标，y 向上；`vis` = 屏幕 `visibleFrame`，
    已扣掉菜单栏和程序坞）。回 `(origin, size, "left" | "right")`。纯函数，判据直接喂数。
    """
    (wx, wy), (ww, wh) = win
    (vx, vy), (vw, vh) = vis
    side = "left" if wx + ww / 2 < vx + vw / 2 else "right"
    x = vx - TAB_TUCK if side == "left" else vx + vw - TAB_W + TAB_TUCK
    y = wy + wh / 2 - TAB_H / 2
    y = max(vy + 8.0, min(y, vy + vh - TAB_H - 8.0))
    return (x, y), (TAB_W, TAB_H), side
#: 章节条**至少**要有这么宽才显示（计划 §9.8 的三个条件之一）。
#: ⚠️ 低于它时标签和点击区**一起隐藏** —— 半个标题比没有标题更让人分心，
#:    而且点击区太小会变成"点不中"的挫败源。
CHAPTER_MIN_W = 90.0

# ---- 一些事儿 / 课前回顾（2026-10-17，原型 proto_duty / proto_recap 已拍板）----
#: 角落小卡：压在**最上面那条旧字幕**上（旧行正在滚走，覆盖代价最小；绝不压正在变的两行）。
CHIP_H = 22.0
CHIP_GAP = 4.0                    # 与转录区顶边的距离
#: ⭐ 小卡的两个亮度档（作者 2026-10-17：「新条目到达时亮起，约 8 秒没人理就自动降到
#: 低亮度（不消失，仍可点），再来新条目重新亮起；全部处理完淡出」）。
#: ⚠️ 低亮度**不是消失**：小卡是「一些事儿」唯一的常驻入口，暗到看不清等于把人关在外面 ——
#:    0.55 是磨砂上小字的最低可读档（调研 §⑥ 那张实测 α 表，见 ui-research.md）。
CHIP_ALPHA_HOT = 0.92
CHIP_ALPHA_DIM = 0.55


def chip_compact(n: int) -> str:
    """小卡**暗档**那行字（纯函数）：`一些事儿 2` —— 亮档才写全标题。

    ⚠️ 2026-10-19 作者报「长条不会自己缩回去」：暗档原来照样是整条
       `类型 · 标题 · 日期 +N`，只是变淡 —— 一直横在字幕上。暗档改成只留计数。
    """
    return f"一些事儿 {int(n)}" if int(n) > 0 else ""


def chip_alpha(now: float, hot_until: float) -> float:
    """小卡此刻该多亮（**纯函数** = 这条策略的唯一定义点）。

    亮过 `hot_until` → 低亮度档；否则亮档。**永远 > 0**：降到低亮度不等于收起。
    """
    return CHIP_ALPHA_HOT if now < hot_until else CHIP_ALPHA_DIM


def chip_pending_ids(items) -> set:
    """待处理条目的 id 集合（纯函数）—— 与小卡上那行字无关，只数**没处理的**。"""
    return {str(x.get("id") or "") for x in (items or ())
            if isinstance(x, dict) and x.get("action") == "pending"} - {""}


def chip_new_pending(prev, items) -> bool:
    """有没有**新**的待处理条目（纯函数）：小卡据此重新亮起（`_chip_lit`）。

    ⚠️ 判据是 **id 集合的差**，不是那行字变了没有 —— 两条标题一模一样的课务
       （`+1` 的计数又没跨过 `limit`）不该让第二件事悄悄暗着。
    """
    return bool(chip_pending_ids(items) - set(prev or ()))
#: 卡片（接管转录区的那块）的内边距与排版。
CARD_PAD = 14.0
CARD_TITLE_SZ = 13.0
CARD_SUB_SZ = 10.5
CARD_TEXT_SZ = 12.5
CARD_META_SZ = 10.5
#: ⭐ 卡片里**所有**按钮 / 胶囊：高度、左右内边距、字号（作者 2026-10-17 定的口径）。
#: 为什么 28：macOS 的**标准控件高度就是 28**（HIG 的 regular control size），
#: 而作者还要「命中区 ≥28」—— 可见胶囊 = 命中区 = 28，一处都不用猜。
CARD_BTN_H = 28.0
CARD_BTN_PAD_X = 10.0            # 胶囊里的左右留白（作者：≥10pt，判据直接量它）
CARD_BTN_FONT = 12.5
#: role → `(填充, 描边, 字色, 字重)` —— **全 app 按钮 / 胶囊的唯一配色表**。
#: `primary` = 有底的胶囊（记下）；`secondary` = ghost；`plain` = 纯文字；
#: `chip-on / chip-off` = 类型胶囊的两档（选中态用 **primary 的填充**，不只是描边）。
BTN_STYLE = {
    "primary":   (0.19, 0.36, 0.98, 0.23),
    "secondary": (0.05, 0.13, 0.66, None),
    "plain":     (0.00, 0.00, 0.55, None),
    "chip-on":   (0.19, 0.36, 0.98, 0.23),
    "chip-off":  (0.03, 0.09, 0.62, None),
}
#: 字重 Medium（0.23）—— 「主按钮比次按钮明显」靠填充与字重，不靠放大字号。
BTN_WEIGHT_MED = 0.23

CARD_ROW_H = 24.0                 # 老口径（只剩 `CARD_FOOTER_H` 还引用它，见下）
CARD_BLOCK_GAP = 6.0
CARD_LINE_SZ = 17.0               # 卡片正文实测一行高（12.5pt ≈ 15px + 余量）
#: 卡片底部给按钮留的高度（**永远钉在底部** —— 裁掉出口等于把人关在卡片里）。
#: = 胶囊高 + 上下各 4pt（按钮行本身还要 2pt 的块间距）。
CARD_FOOTER_H = CARD_BTN_H + 8.0
#: 同一行相邻两颗按钮之间的间距（作者：统一 8pt）。
CARD_BTN_GAP = 8.0
#: 收尾汇总一行的行高（标题 + 原话一行小字）。
CARD_DUTY_ROW_H = 34.0
#: 卡片最多显示几条（点开逐条看的设计：一屏一条，其余进收尾汇总）。
CARD_POINTS_MAX = 6
CARD_STARS_MAX = 3
CARD_OPEN_MAX = 2
CARD_DUTY_MAX = 3

#: ⭐ 「上卡下字幕」（作者 2026-10-17 拍板，评估了外部意见「卡片下方 160pt 空毛玻璃」）：
#: 卡片钉在转录区**顶边**、字幕在它下面继续滚（原来卡片占了整窗、课上改卡片就看不到字幕）。
#: 这三个常数是那条规矩的全部数字（几何判据直接量它们，见 `test_duty_card_ui`）。
CARD_SUB_GAP = 10.0               # 卡片底 → 字幕区顶 的间距
CARD_SUB_ROWS_MIN = 2             # 卡片下方**至少**留几行字幕（× 当前 `_row_h`）
CARD_MAX_FRAC = 0.60              # 卡片最高占转录区的比例（超过就**卡片内部滚动**）
CARD_MIN_H = 96.0                 # 卡片绝对下限（极端小窗时别压成一条线）

# ══════════════════════════════════════════════════════════════════════════════
# 卡片视觉 —— **方案 A（零色相极简）**，作者 2026-10-17 拍板（B「跟随系统强调色」不做）。
#
# 依据（Apple HIG materials / buttons / color + 三个同类 app 的做法，全文见
# `scratchpad/recap/ui-research.md`）：
#   · 层次**只用字的白 alpha 与一道发丝边**表达 —— 不铺深色底块、不用实心大白块。
#     磨砂上「一屏一块深色」是 thick 材质的语义（压住底图），卡片只是面板里的一区。
#   · 一屏 1–2 个 primary；主按钮要有**看得见的底**（作者定的 0.18–0.20），
#     次按钮 ghost（极轻的底 + 一道边），第三档是纯文字。
#   · 小字（10.5–11pt）alpha **≥ 0.55** —— 磨砂上的可读下限（ui-research §⑥ 那张 α 表）。
# ══════════════════════════════════════════════════════════════════════════════
CARD_HAIRLINE = 0.07             # 卡片容器：只有这一道边（不再填深色底）
CARD_LABEL_ALPHA = 0.70          # 分区标题（作者 2026-10-17：与正文太接近 → 提一档）
CARD_LABEL_SZ = 12.5             # 分区标题字号（它要**比正文大**才立得住层级）
CARD_LABEL_WT = 0.30             # 分区标题字重 Semibold（正文 Regular / 知识点名 Medium）
CARD_LABEL_GAP = 6.0             # 分区标题之上多留一点空 —— 分组靠间距，不靠色块
CARD_META_ALPHA = 0.56           # 元信息 / 副标题

#: 输入框：外壳高 = 按钮高（同一行才齐），左右内边距 8pt，日期框按内容定宽。
FIELD_FILL = 0.035
#: 外壳描边那两档 α —— **不在这里另起数字**：就是 panel 那套聚焦指示的两档
#: （静止 / 聚焦），见 `panel.FOCUS_RING_IDLE` / `panel.FOCUS_RING_ON`。
FIELD_BORDER = panel.FOCUS_RING_IDLE
FIELD_BORDER_FOCUS = panel.FOCUS_RING_ON
FIELD_RADIUS = 8.0
#: 输入框左右内边距。⭐ 作者 2026-10-17：要**跟上面类型胶囊的文字左缘对齐**。
#: ⚠️ 为什么是 8 而不是胶囊的 10：两条渲染路径的**墨迹**起点不一样 ——
#:    胶囊（NSButton，居中段落）居中算的是**墨迹**，文字左缘落在 frame.x + 10.45；
#:    输入框（NSTextFieldCell）从**字框**起点画，墨迹还要再进去约 2.5pt。
#:    于是 8 + 2.5 ≈ 10.45 才是屏幕上同一条竖线（实测，判据在
#:    `tests/test_duty_card_ui.py::test_输入框文字垂直居中且左缘与胶囊对齐` 里量墨迹）。
FIELD_PAD_X = 8.0
#: 编辑态那行字的微调：字段编辑器（NSTextView）的行盒与 cell 的 drawing rect 差约这么多
#: （实测：不补 → 打字时文字比静止态高 1.25pt；补上后中线差 0.25pt）。**量出来的，不是猜的**。
FIELD_EDITOR_NUDGE = 1.25
CARD_DATE_W = 132.0              # 日期框：按内容定宽（ISO 日期 + 内边距），不拉满整行
#: 分区标题前的小图标（SF Symbols，**单色**、跟文字同一色阶）。
CARD_SYMBOL_PT = 11.0

#: 按钮的三档层级（HIG：一屏 1–2 个 prominent，其余用**样式**分层）。
BTN_ROLES = ("primary", "secondary", "plain")


def card_button_specs(specs) -> list:
    """`(label, code[, role])` → 一律三元的 `(label, code, role)`（**纯函数**）。

    缺省（老调用点）：**第一个是 primary、其余 secondary**。
    ⚠️ 作者 2026-10-17 点名的规矩：层级要**每个按钮自己声明**，别再靠位置猜 ——
       「全部忽略」这种批量放弃永远不许落到 primary（`_wrapup_card_fill` 显式写 plain）。
    """
    out = []
    for i, spec in enumerate(specs or []):
        label, code = str(spec[0]), str(spec[1])
        role = str(spec[2]) if len(spec) > 2 else ("primary" if i == 0 else "secondary")
        if role not in BTN_ROLES:
            role = "secondary"
        out.append((label, code, role))
    return out


#: 卡片里"文字自己就说完了"的块（值直接写进标签）；其余块由各自的 place 函数填。
_CARD_TEXT_KINDS = frozenset({"label", "note", "text", "quote", "meta", "point"})

#: ⭐⭐ 卡片里**会折行**的块（2026-10-18 审查 C8）：`_card_make` 给这几类造的标签是
#: `setMaximumNumberOfLines_(0)` + WordWrapping（可无限折行），所以量高 / 摆位也必须按
#: **折行**算 —— 否则 `_card_block_h` 一律按单行算，超出一行的内容被 AppKit **静默裁掉**
#: （无省略号），卡片高度与文档高度也一起低估（内容既显示不全、也滚不出来）。
#: ⚠️ 影响面是主要新增界面：一些事儿卡片的「原话」quote、课前回顾的知识点（多个 ×2 行）、
#:    stars/open/duties 那些整句 `_card_text`。
#: ⚠️ 这是**唯一**的"哪些块折行"定义点 —— `_card_add` 用它填 `blk["wrap"]`，
#:    `_card_block_h` 只读 `blk["wrap"]`。
_CARD_WRAP_KINDS = frozenset({"note", "text", "point", "quote"})


def _card_line_h(font) -> float:
    """卡片里某字号的一行高（同 `_layout` 里章节条那个算法）。"""
    try:
        return float(math.ceil(font.ascender() - font.descender() + font.leading()))
    except Exception:                                     # noqa: BLE001
        return CARD_LINE_SZ


class _Pair(typing.NamedTuple):
    """`(大字, 小字)` —— 具名元组（2026-10-01 审查 F18）。

    ⚠️ `_push(*_pair(…), when)` 与返回长度**绑死**：改成 3 元组就 TypeError，
       而 AppKit 会把异常吞掉 → 表现成「点了纲要没反应」。具名之后 pyright
       能替我们把关（原来它报的口径不一致正是这个结构没有名字）。
    ⚠️ 仍然是 2 元组，`*` 解包行为**逐字不变**。
    """
    big: str
    small: str


def fold_rows(text, fits, split) -> list:
    """一段文字 → 折成若干**大字行**。**纯函数**：测量由调用方注入。

    ⚠️ 形状照 `rollup_lines`（模块级、不 import AppKit、`fits`/`split` 由调用方给）——
       **不起窗口就能单测**，验的正是"断点挑在哪"这个真会出错的地方。

    ⚠️ 生产传进来的 `fits` / `split` 包装 `_answer_fits` / `_answer_split_to_fit`。
       那两个**只读** `self._tv.text_width()` 与 `self._answer_font`，
       **不读写任何可变的 `_answer_*` 状态**（2026-09-30 核实）→ 给纲要复用是安全的。
       ⚠️ **包装层也不许读写 `_answer_*`** —— 一旦写了，纲要和答案会互相踩。

    ⚠️ `split(word)` 的契约是「返回**一个**能放下的最长前缀」（不是列表），
       所以超长词要**循环切**，不是切一次就完事（第一版就写错成切一次）。

    规则：按词贪心装行；一个词**自己**就放不下时循环 `split` 切它。
    ⚠️ 空串 → **空列表**（不是 `[""]` —— 那会白白多出一个空行槽）。
    ⚠️ 一个字都切不下来（`split` 返回空串）时**整词独占一行**：宁可溢出被系统裁掉，
       也不在这儿丢字（同 `_answer_split_to_fit` 自己那条「切而不是丢」的纪律）。
    """
    text = " ".join(str(text or "").split())
    if not text:
        return []
    if fits(text):
        return [text]
    rows: list = []
    cur = ""
    for word in text.split(" "):
        cand = f"{cur} {word}" if cur else word
        if fits(cand):
            cur = cand
            continue
        if cur:
            rows.append(cur)
            cur = ""
        rest = word
        while rest and not fits(rest):
            piece = split(rest) or ""
            if not piece or len(piece) >= len(rest):
                break                          # 切不动 -> 交给下面兜底
            rows.append(piece)
            rest = rest[len(piece):]
        cur = rest
    if cur:
        rows.append(cur)
    return rows


def build_outline_rows(outline, seen_t, mode, fold) -> list:
    """纲要的原材料 → `[(大字, 小字), …]`。**纯函数**（不起窗口也能单测）。

    ⚠️ **行序即屏幕顺序**：`TranscriptView` 的文档视图**不翻转**，
       `items[0]` 在**最上方**（`_place` 用 `count - 1 - level` 取值）
       → **列表第一个元素就是屏幕上最上面那行**。

    ⭐ **排法①（作者 2026-09-30 拍板）：中文当大字、英文原句降小字。**
       与**直播字幕一致**（那边中文那行也更大）—— 沿用既有视觉词汇。
       ⚠️ 这条**偏离了计划 §9.3 的原规格**（那里写「大字为英文句」）；
          作者的决定更晚，计划那一节**已同步改掉**。
       ⚠️ `en` 和 `src` **一个都没丢**：可追溯性靠小字那行。
       ⚠️ **没有 `zh` 时退回英文当大字** —— `zh` 缺失不该让内容消失。

    ⚠️ 不调模型的档（`raw` 纯转录 / `zh` 中文课只转录）→ **空列表**。
    ⚠️ `mode == "en"`（只英·校）→ **所有中文小字留空**，大字也退回英文。
    ⚠️ 行一律是 `(大字, 小字)` **二元组**；折行之后**只有第一行挂小字**
       （小字是这条的注解，重复挂等于刷屏）。
    """
    if lang_gate.no_llm(mode):
        return []
    only_en = (mode == "en")
    out: list = []          # [(大字, 小字)]
    at: list = []           # 每行挂一个「这一行是什么时刻」（给分隔线定位）；空串 = 没有时刻

    def _push(big, small="", when=""):
        rows = fold(big)
        for i, r in enumerate(rows):
            out.append((r, small if i == 0 else ""))
            at.append(when if i == 0 else "")

    def _terms(s):
        """术语对照。⚠️ `en` 档下**整段留空**（那时小字里一个中文都不该有）。"""
        if only_en:
            return ""
        return " · ".join(f"{a} {b}" for a, b in (s.get("terms") or []))

    def _sub(*parts):
        return " · ".join(p for p in parts if p)

    def _pair(x, terms: str, flag: str = "", prefix: str = "") -> tuple:
        """⭐ **排法① 的唯一定义点**：`(大字, 小字)`。

        ⚠️⚠️ 合成句与原子要点**必须都走这一条**。2026-09-30 作者实测反馈
           「AI 总结现在**只有中文，英文完全没有了**」——
           合成句那一处把英文降到了小字，而**原子那一处只挂术语**
           （`terms` 在真实数据里常常是空的）→ 英文整条消失。
           这就是「**一条纪律两处定义**」的坑：分开写就一定会分叉。
        ⚠️ 字面从 `en` 或 `text` 取 —— 合成句用 `en`、原子用 `text`，
           两个键名不同**只是因为它们是两个数据类**，排法上没区别。
        ⚠️ `en` 档：`zh` 在这里被抹空 → 大字**退回英文**、小字不再重复英文
           （计划 §9.3 逐字：「所有中文小字留空，**大字也退回英文**」）。
        ⚠️ `prefix` 只有原子用（`"• "`）；合成句不带前缀。
        """
        en = (x.get("en") or x.get("text") or "").strip()
        zh = "" if only_en else (x.get("zh") or "").strip()
        return _Pair(f"{prefix}{zh or en}", _sub(en if zh else "", terms, flag))

    # ① 课务置顶，**最新的在上**（后进来的先看到）
    for d in reversed(list(outline.get("deadlines") or [])):
        _push(f" 📌  {d.get('quote', '')}",
              _sub(f"{d.get('t', '')} · 待确认",
                   "已改期" if d.get("changed") else ""),
              d.get("t") or "")

    # ② 离线空档
    for g in outline.get("gaps") or []:
        # ⚠️ 按 `state` 分文案（2026-10-01 深度审查）：`failed` = 这一窗的内容模型
        #    消化不了（毒窗放行），**不是离线** —— 混着写会让排查方向整个错。
        _why = "这一窗内容没能生成" if g.get("state") == "failed" else "离线"
        _push(f"（{g.get('t_from', '')}–{g.get('t_to', '')} 未生成：{_why}）",
              "", g.get("t_from") or "")

    # ③ 章节：**按时间排**（`lo` 小的在前），不是按 id —— id 是产出顺序
    chs = outline.get("chapters") or {}
    for cid in sorted(chs, key=lambda k: (chs[k].get("lo") or 0, str(k))):
        c = chs[cid]
        # ⭐ **章标题也照排法①**（作者 2026-09-30：「中文占比再提高一点」）：
        #    大字 = 中文标题，英文标题降小字。⚠️ 与合成句同一条排法 ——
        #    标题用英文、正文用中文会让整节读起来**一上一下**。
        _c_zh = "" if only_en else (c.get("title_zh") or "")
        _push(f"▍{_c_zh or c.get('title') or '（无标题）'}",
              _sub(c.get("title") if _c_zh else "",
                   f"{c.get('t0', '')}–{c.get('t1', '')}",
                   "临时" if c.get("status") == "interim" else ""),
              c.get("t0") or "")
        sents = c.get("sentences") or []
        if sents:
            for s in sents:
                flag = {"board": "⚠ 依赖板书或图，转录不完整",
                        "discussion": "课堂讨论"}.get(s.get("flag"), "")
                _push(*_pair(s, _terms(s), flag), c.get("t0") or "")
        else:
            # ⚠️ 没有合成句（还没合成 / 合成失败）→ **退回它的原子要点**，不是留空
            for a in _atoms_in(c, outline):
                _push(*_pair(a, _terms(a), prefix="• "), c.get("t0") or "")
        # 落在本章时间段里的 ❓
        for m in outline.get("marks") or []:
            if (c.get("t0") or "") <= str(m) <= (c.get("t1") or ""):
                _push(f"❓ 你在 {m} 标记了这里", "", str(m))

    # ④ 进行中的章 —— ⚠️ **推**出来的，不是新状态：
    #    `_outline` 里没有 `current_*` 字段（§9.1 的数据结构就那六个键），
    #    加字段**超出计划**。所以这里用「**没被任何已合成章覆盖**的原子」反推。
    covered = set()
    for c in chs.values():
        lo, hi = c.get("lo") or 0, c.get("hi") or 0
        covered.update(range(lo, hi + 1))
    live = [a for a in (outline.get("atoms") or [])
            if ((a.get("src") or [0])[0] not in covered)]
    if live:
        wins = outline.get("windows") or []
        topic = (wins[-1].get("topic") if wins else "") or "当前主题"
        _push(f"▍{topic} · 进行中")
        for a in live:
            _push(*_pair(a, _terms(a), prefix="• "))

    # ⑤ 「上次看到这里」分隔线 —— 插在**第一条时刻晚于 `seen_t`** 的行**之前**。
    #    ⚠️ 时刻单独记在 `at[]` 里，**不从渲染出来的文字里反解** ——
    #       标题行的 `t0–t1` 是个带破折号的串，用小字去 split 找会漏（第一版就是这么写错的）。
    if seen_t:
        pos = next((i for i, t in enumerate(at) if t and t > seen_t), None)
        if pos is not None:
            out.insert(pos, (OUTLINE_DIVIDER, ""))

    # ⑥ ⭐ **空状态**（计划 §9.11）—— 一行都没有时**不许留白一片**。
    #    impeccable / Operate 逐字：「Empty states that **teach the interface**,
    #    not『nothing here.』」。所以要说清**现在是什么情况、在等什么**。
    #    ⚠️ **只有两支** —— 计划 §9.11 里那第三支（「有 gap 且 state=pending」）
    #       **2026-09-30 查明是死代码，已删**：上面第 ② 步对**每一个** gap 都
    #       `_push` 一行（那行文案永远非空，而 `fold_rows` 只在空串时返回 `[]`）
    #       → 有 gap 时 `out` 必然非空 → 这一整块根本进不去。
    #       ⭐ 计划想要的那句话**本来就送达了**，而且送得更好：② 那行带**具体时间段**
    #          `（15:30–15:35 未生成：离线）`，且**有章节时也照常出现**。
    #       ⚠️ 「纯转录档」那一支也走不到这儿 —— `_toggle_outline` 直接返回。
    if not out:
        if outline.get("windows"):
            # ⚠️ 两句都**以功能名开头**（作者 2026-09-30：占位要一直说到有总结为止）——
            #    只给「已 N 句」的话，用户不知道这行属于哪个功能。
            _push(f"▍ AI 实时总结 · 已 {outline['windows'][-1].get('hi') or 0} 句"
                  f" · 等主题稳定后出章节")
        else:
            # 连窗口都没有 = 刚开课头几十秒。**这是「第一次打开」那一档** ——
            # 要说清「这里会有东西」，不是「什么都没有」。
            _push("▍ AI 实时总结 · 内容会自动出现在这里")
    return out


def _atoms_in(c, outline) -> list:
    """落在这章 `[lo, hi]` 里的原子。**纯函数**（`build_outline_rows` 的小helper）。"""
    lo, hi = c.get("lo") or 0, c.get("hi") or 0
    return [a for a in (outline.get("atoms") or [])
            if lo <= (a.get("src") or [0])[0] <= hi]


# ---- 草稿上滚的动效(机制 = 自己驱动 f(t), 见 docs/PLAN-roll-motion.md §4.2 路 A) ----
# 时长: **三方独立收敛** —— 我们 §11 的 macOS 惯例 0.20-0.35s · 现成动效体系的 standard
# 档 280-350ms · CFR §15.119 的上限 ≤0.433s。另: 系统默认 `NSAnimationContext.duration`
# 实测是 0.25s(一手量的)。取 0.28s, 落在三者之内且离法典上限留 0.15s 余量。
ROLL_DURATION_S = motion.MOVE_S   # 0.28 —— 定义点已收进 motion.py(全应用一套时长)
ROLL_EASE_POW = motion.EASE_POW   # ease-out-cubic 的指数; 见 roll_ease 的 docstring


def roll_ease(t: float) -> float:
    """归一化时间 -> 进度 [0, 1]。**ease-out-cubic 的闭式**: `1 - (1-t)³`。

    ⚠️ 为什么不用 `cubic-bezier(0.16, 1, 0.3, 1)`(那是现成动效体系给"快进软着陆"的控制点):
    机制定了「**自己驱动 f(t)**」之后, "交给 AppKit 解析控制点"那条路就不存在了 ——
    而贝塞尔缓动**要数值反解 x(t)**(迭代求根), 一个纯函数为此多带一个迭代器不划算。
    ease-out-cubic 是**闭式、单调、端点精确**(0→0, 1→1), 性格也一致:
    **起步快、软着陆**, 正是字幕要的「尽快就位、然后静止」(§11「rests 才让动作落地」)。

    `t` 在 [0,1] 外**夹取** —— 调用方不必自己防(动效的开始/结束帧天然会越界一点点)。
    """
    return motion.ease_out(t)


def roll_offset(t: float, line_h: float) -> float:
    """归一化时间 -> 该帧的位移(px)。上滚**恰好一个行高**(见 §2)。

    ⚠️ 判据 ② 是**几何的**(整块位移 == 一个行高), 不是字符层面的 ——
    原方案写的「上一行字符串逐字不变」**是错的**: CFR §15.119 通篇没有约束
    "已在上方的行"的内容(我做过负向核查, 0 处命中), 而它所有改字符的机制
    **都作用在游标上**; CEA-608 里内容之所以不变, 是因为**人工速录只向前打** ——
    我们对滑动窗口重复解码, 那个前提不存在。理由见方案 §3.4。
    """
    return roll_ease(t) * float(line_h)


def _make_button_target(on_click):
    """返回一个 ObjC 按钮目标。**定义点已经搬到 `panel.make_button_target`。**

    ⚠️ 原来这里是三份逐字节相同的拷贝（本处、`whatsnew._make_target`、`panel` 那份），
       它们共用 `objc_own` 的同一个 key —— 也就是说**改其中任意一份的闭包体，
       三处行为会一起变，但只有先被调用的那一份的实现生效**，另外两份成了摆设。
       2026-09-28 OCR 审计指出这一点，现在只剩 `panel` 那一份真实现。
    """
    return panel.make_button_target(on_click)


def _xy(p) -> tuple:
    """把 PyObjC 返回的点统一成 (x, y) 浮点元组。

    ⚠️ 同一类坑在本文件踩过多次: `CGEventGetLocation` / `NSEvent.mouseLocation`
    / `NSEvent.locationInWindow` 在 PyObjC 里返回的**不一定是结构体**(有的是元组),
    直接写 `.x` 会 AttributeError —— 而 PyObjC 会把这类异常**静默吞掉**,
    症状是"代码看着在、其实一次都没跑"。所有取点的地方一律过这个函数。
    """
    try:
        return float(p.x), float(p.y)
    except AttributeError:
        return float(p[0]), float(p[1])


def _make_center_cell():
    """一个把单行文字**垂直居中**画的 `NSTextFieldCell`（作者 2026-10-17 点名的那类修法）。

    ⚠️ 为什么必须有它：`NSTextFieldCell` 默认把文字**贴着 frame 顶**画。框高 28、字 12.5 时
       实测墨水中心在 7.25（框中心 14）—— 就是作者看到的「文字贴顶、下面空一大截」。
       重写 `drawingRectForBounds_` 把**行盒**摆到中线；`titleRectForBounds_` 跟着走，
       判据才能直接量「文字 rect 中心 == 框中心」。
    ⚠️ 类名由 `objc_own` 管（全项目 ObjC 子类只此一处定义），别在这里写死类名。
    """
    from AppKit import NSTextFieldCell, NSMakeRect

    def _line_h(cell) -> float:
        f = cell.font()
        return float(f.ascender()) - float(f.descender())

    def drawing_rect(self, rect):                       # noqa: N802
        r = NSTextFieldCell.drawingRectForBounds_(self, rect)
        try:
            line = _line_h(self)
            if line > 0.0:
                y = rect.origin.y + (rect.size.height - line) / 2.0
                # ⚠️ 左右也用**整宽**：cell 默认还留了约 2.5pt 的横向内边距，
                #    留着的话"输入框文字左缘 == 胶囊文字左缘"会差出这 2.5pt
                #    （作者 2026-10-17 量的就是这条竖线）。外边距由外壳的 `FIELD_PAD_X` 给。
                return NSMakeRect(rect.origin.x, y, rect.size.width, line)
        except Exception:                               # noqa: BLE001
            pass
        return r

    def title_rect(self, rect):                         # noqa: N802
        return drawing_rect(self, rect)

    return objc_own.own("CardFieldCell", NSTextFieldCell, {
        "drawingRectForBounds_": drawing_rect,
        "titleRectForBounds_": title_rect,
    })


def _make_input_delegate(on_submit, on_cancel):
    """输入框委托: 回车/Esc 走 control:textView:doCommandBySelector:。

    ⚠️ 不用 target/action: 后者在 Tab 与失焦时也会触发(换个焦点 = 误提交)。
    收到的 selectors 是运行时字符串: `insertNewline:`(Return) / `cancelOperation:`(Esc)。
    PyObjC 把 `control:textView:doCommandBySelector:` 映射成下划线形式的方法名。

    ⚠️ **刻意不实现 `controlTextDidBeginEditing_` / `…EndEditing_`**: 实测 Begin 在
    真实启动路径下从不触发(见 show()), 拿它做聚焦反馈会得到一个永远不亮的界面。
    细线与光标一律由 `_sync_focus_look()` 在 pump 里按状态同步。
    """
    from AppKit import NSObject

    def do_command(self, control, textview, selector):      # noqa: N802
        if selector == "insertNewline:":
            cb = getattr(self, "_on_submit", None)
        elif selector == "cancelOperation:":
            cb = getattr(self, "_on_cancel", None)
        else:
            return False                    # 方向键/Tab/⌘C 等交给默认实现
        if cb:
            cb()
        return True

    d = objc_own.own("InputDelegate", NSObject, {
        "control_textView_doCommandBySelector_": do_command}).alloc().init()
    d._on_submit = on_submit
    d._on_cancel = on_cancel
    return d


def _make_click_view(on_click):
    """覆盖用的透明点击区: 落在 frame 内的鼠标点击回调 on_click()。

    ⚠️ 不用"空标题的 NSButton": NSButtonCell 在没有可见内容的区域可能返回
    NSCellHitNone, hitTest 直接把它漏掉 —— 我们要的恰恰是一块**没有内容**的
    矩形。NSView 只看 frame, 稳。

    ⚠️ acceptsFirstMouse 必须 True: 面板是 NonactivatingPanel, 从不激活 app,
    默认实现会把"非 key 窗口上的第一次点击"吞掉用于激活 —— 那正好是用户
    唯一的那次点击。
    """
    from AppKit import NSView

    def accepts_first_mouse(self, event):       # noqa: N802
        return True

    def mouse_down(self, event):                # noqa: N802
        cb = getattr(self, "_cb", None)
        if cb:
            cb()

    v = objc_own.own("ClickView", NSView, {
        "acceptsFirstMouse_": accepts_first_mouse,
        "mouseDown_": mouse_down,
    }).alloc().initWithFrame_(((0, 0), (0, 0)))
    v._cb = on_click
    return v



def _open_wrapup_card(ov, wrapup_mod, status: str):
    """建收尾卡、放到悬浮窗旁边；建不起来返回 `None`（收尾照走，只是没卡）。

    模块级而不是方法：`tests/test_wrapup.py` 拿最小替身当 `self` 直接驱动 `Overlay.ask_save`。
    """
    card = wrapup_mod.build(title="收尾")
    if card is None:
        return None
    ov._wrapup_card = card
    card["set_status"](status)
    try:
        panel.place_beside(ov._panel, card["panel"])
    except Exception:                                     # noqa: BLE001
        pass
    return card

def _pineapple_icon(pt: float = 16.0, scale: int = 2):
    """菜单栏的菠萝图标：**模板图**（只有黑与透明，系统负责明暗 / 选中态上色，见
    `_install_status_item` 的 HIG 引文）。SF Symbols 里没有菠萝，所以用 `NSBezierPath` 现画：
    实心外圈的圆角果身 + 镂空菱格 + 五片宽叶（照作者 10-14 给的参考图）。尺寸在 2x 位图上逐像素看过
    （格距 3.1、条宽 0.8：再密 16pt 上孔糊掉）。画不出来回 `None`，由调用方退回 SF 耳机。
    ⚠️ 坐标按 18pt 画布写、整体缩到 `pt`（默认 16 = SF `headphones` 在菜单栏的尺寸，实测 16×16）。
    """
    try:
        from AppKit import (NSBezierPath, NSBitmapImageRep, NSColor, NSDeviceRGBColorSpace,
                            NSGraphicsContext, NSImage)
        from Foundation import NSMakePoint, NSMakeRect, NSMakeSize
        px = int(pt * scale)
        rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, px, px, 8, 4, True, False, NSDeviceRGBColorSpace, 0, 0)
        rep.setSize_(NSMakeSize(pt, pt))
        ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        NSGraphicsContext.saveGraphicsState()
        try:
            NSGraphicsContext.setCurrentContext_(ctx)
            from AppKit import NSAffineTransform
            t = NSAffineTransform.transform()
            t.scaleBy_(pt / 18.0)
            t.concat()
            from AppKit import NSCompositingOperationClear, NSCompositingOperationCopy
            NSColor.blackColor().set()

            def cut(path, w):                    # 在已画的墨上挖一圈透明（叶与叶、格与格之间的缝）
                ctx.setCompositingOperation_(NSCompositingOperationClear)
                path.setLineWidth_(w)
                path.stroke()
                ctx.setCompositingOperation_(NSCompositingOperationCopy)

            x, y, w, h, r, ring = 4.9, 0.5, 8.2, 9.5, 3.7, 1.0     # 果身

            def leaf(base, tip, wid, bend=0.0, cut_w=0.0):
                bx, by = base
                dx, dy = tip[0] - bx, tip[1] - by
                ln = math.hypot(dx, dy)
                nx, ny = -dy / ln, dx / ln               # 法向
                mx, my = bx + dx * 0.45 + nx * bend, by + dy * 0.45 + ny * bend   # 鼓起处（bend = 往外弯）
                leaf_p = NSBezierPath.bezierPath()
                leaf_p.moveToPoint_(NSMakePoint(bx + nx * 0.2, by + ny * 0.2))
                c = NSMakePoint(mx + nx * wid, my + ny * wid)
                leaf_p.curveToPoint_controlPoint1_controlPoint2_(NSMakePoint(*tip), c, c)
                c = NSMakePoint(mx - nx * wid, my - ny * wid)
                leaf_p.curveToPoint_controlPoint1_controlPoint2_(NSMakePoint(bx - nx * 0.2, by - ny * 0.2), c, c)
                leaf_p.closePath()
                if cut_w:
                    cut(leaf_p, cut_w)
                leaf_p.fill()

            # 叶冠：五片宽叶，从后往前画；前面的叶先挖一圈缝再填，16pt 上才分得开片。
            #    ⚠️ 2026-10-14 第三版（作者给了参考图：实心外圈 + 镂空菱格 + 中叶直立、外侧两片外弯成钩）。
            #       前两版是「描边椭圆 + 细线菱格 + 细长叶」，16pt 上菱格糊、叶冠像一撮草。
            #    ⚠️ 叶冠**连着**果身（作者：「不要有空格」）：叶根扎进外圈里，所以**先画叶冠、后画果身** ——
            #       前叶挖的那圈缝会啃掉外圈顶上一截，果身后画才把它补回来。
            top = y + h - 0.5                            # 叶根落在外圈（厚 1.0）里
            leaf((8.6, top), (5.4, 16.2), 1.3, bend=-0.4)
            leaf((9.4, top), (12.6, 16.2), 1.3, bend=0.4)
            leaf((8.4, top), (3.3, 13.3), 1.05, bend=-1.2, cut_w=1.0)
            leaf((9.6, top), (14.7, 13.3), 1.05, bend=1.2, cut_w=1.0)
            leaf((9.0, top), (9.0, 17.8), 1.55, cut_w=1.1)

            # 果身：实心圆角矩形 → 挖空里面留 1pt 外圈 → 里面画两组斜条，剩下的就是菱形孔
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(x, y, w, h), r, r).fill()
            inner = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(x + ring, y + ring, w - 2 * ring, h - 2 * ring), r - ring, r - ring)
            ctx.setCompositingOperation_(NSCompositingOperationClear)
            inner.fill()
            ctx.setCompositingOperation_(NSCompositingOperationCopy)
            NSGraphicsContext.saveGraphicsState()
            inner.addClip()
            grid = NSBezierPath.bezierPath()
            grid.setLineWidth_(0.8)
            cx, cy, s = x + w / 2, y + h / 2, 3.1 * math.sqrt(2)
            for i in range(-4, 5):
                o = (i + 0.5) * s                # 偏半格：正中是一颗孔，不是交叉点
                grid.moveToPoint_(NSMakePoint(cx + o - 12, cy - 12)); grid.lineToPoint_(NSMakePoint(cx + o + 12, cy + 12))
                grid.moveToPoint_(NSMakePoint(cx + o - 12, cy + 12)); grid.lineToPoint_(NSMakePoint(cx + o + 12, cy - 12))
            grid.stroke()
            NSGraphicsContext.restoreGraphicsState()
        finally:
            NSGraphicsContext.restoreGraphicsState()
        img = NSImage.alloc().initWithSize_(NSMakeSize(pt, pt))
        img.addRepresentation_(rep)
        img.setTemplate_(True)
        img.setAccessibilityDescription_("ClassLive")
        return img
    except Exception:                                     # noqa: BLE001
        return None


class Overlay:
    def __init__(self, on_quit=None, on_translate=None, on_submit=None,
                 on_ask=None, on_new_topic=None, on_lost=None, note=None,
                 on_vis=None, on_wait=None, on_view=None, on_power_event=None,
                 on_duty=None, on_feature=None):
        # ⚠️ 窗口 chrome / 材质 / scrim 那几样已经搬进 panel.py 了，这里的名字要
        #    跟着删干净 —— 留着会让「材质在哪配的」这个问题仍然答成 overlay.py，
        #    等于配方原料还散在两个文件里。
        from AppKit import (NSMakeRect, NSColor, NSTextField,
                            NSWindowStyleMaskBorderless,
                            NSWindowStyleMaskNonactivatingPanel,
                            NSWindowStyleMaskResizable, NSWindowStyleMaskTitled,
                            NSWindowStyleMaskClosable, NSWindowStyleMaskFullSizeContentView,
                            NSWindowTitleHidden,
                            NSTextAlignmentLeft, NSFont, NSLineBreakByWordWrapping,
                            NSLineBreakByTruncatingTail, NSView)

        self._width = WIDTH
        self._height = HEIGHT
        # ---- 用户缩放状态 ----
        # 收回态/展开态的转录区高度各自记住用户拖出来的值(None = 用默认)。
        # 为什么要分开记: 展开/收回会把面板高度整个重算, 如果只记一个值,
        # 用户在收回态调好的高度一按「展开」就没了。
        self._collapsed_scroll_h = VISIBLE_ROWS * ROW_H
        # 当前生效的行尺寸(随宽度变, 见 _apply_row_metrics)。默认 = 2 行那一档。
        self._row_h = ROW_H
        self._zh_h = ROW_ZH_H
        self._expanded_h_user: float | None = None
        # pump 里轮询面板实际尺寸的缓存。**刻意不用 NSWindowDelegate 的
        # windowDidResize:** —— 本仓库既定做法是轮询而非观察者(见
        # transcript_view.tick 的说明: 观察者是弱引用 GC 陷阱 + 会在我们自己
        # 的 setFrame 期间重入)。缩放是低频事件, 每帧比两个浮点几乎免费。
        self._last_panel_size: tuple[float, float] | None = None
        # 只有用户真的拖过才写 .window。见 _sync_panel_size 里的说明。
        self._user_resized = False
        # 我们自己调 setFrame（展开 / 答案接管）时置真 —— 让 _sync_panel_size
        # 别把我们自己的改动当成用户拖了窗口。见该函数的说明。
        self._programmatic_resize = False
        self._on_quit = on_quit or (lambda: None)
        self._on_lost = on_lost or (lambda: None)
        self._on_translate = on_translate or (lambda on: None)
        self._on_submit = on_submit or (lambda q: None)
        self._on_ask = on_ask or (lambda: None)
        self._on_new_topic = on_new_topic or (lambda: None)
        #: ⭐ 「一些事儿」的决定出口：`fn(action, item)`，action ∈ `"save" | "ignore" | "undo"`。
        #:    ⚠️ **只在这一个口子上跑** —— 卡片只回决定，写提醒事项 / 落盘 / 撤销全在 `main`。
        #:    它是 AppKit 主线程回调，所以实现必须 O(1) 返回（重活交 worker）。
        self._on_duty = on_duty or (lambda _a, _it: None)
        #: ⭐ **功能使用度**（作者 2026-10-17）—— `fn(name, data)`：悬浮窗里"用没用
        #:    某个功能"那条线（卡片出现 / 记下 / 忽略 / 改字段 / 回顾出现 / 收起…）。
        #:    ⚠️ 与 `_note`（UI 使用度的**计数**）不是一回事：这个带字段（类型 / 来源 /
        #:      距出现多少秒），汇总进 `report.json` 的 `feature_usage`。
        #:    ⚠️ **绝不带任何文本内容** —— 白名单在 `feature_usage.clean()`（`_feature` 里过）。
        #:    ⚠️ 默认 `None`（`main` 不装采集器就传 `None`）：`_feature` 第一件事就是
        #:      `is None` 早退 —— 普通模式下**零开销、零行为**，与那七个 `on_*` 同规矩。
        self._on_feature = on_feature
        #: ⭐ **UI 使用度**（测试模式采集面 ⑦）—— 每次交互报一声给采集器。
        #:    ⚠️ 与上面那七个 `on_*` 不是一类：那些**干活**，这个**只记账**。
        #:    形状（一个名字字符串）与 `testmode.TestSession.note_ui` 对齐。
        #:    ⚠️ 默认空 lambda：不装采集器时**零开销、零行为**（这是刻意的）。
        #:    ⚠️ 它跑在 AppKit 主线程回调里 → **调用方必须 O(1) 不阻塞**
        #:       （`note_ui` 就是一次 dict 自增）。
        self._note = note or (lambda _name: None)
        # ⭐ 3.9.8 采集钩子（①②④⑤）—— 与 `note` 同一套纪律：**全部默认 `None`**，
        #    即"不装采集器就一个字节都不动"。为什么是 `None` 而不是空 lambda：
        #    ①②④ 都在 **pump 每轮** 的路径上（每秒几十次），`is not None` 比一次
        #    空函数调用更便宜，而且"没装"这个状态在源码里一眼看得见。
        #    ⚠️ **overlay 绝不 import testmode** —— 回调由 `main` 注入（同 `note`）。
        #: ① 可见性变化：`fn(visible: bool)`（能耗分桶 / ⑤ 视图计时收口）。
        self._on_vis = on_vis
        #: ① pump 一档的实际等待：`fn(tier: str, seconds: float)`。
        self._on_wait = on_wait
        #: ⑤ 视图采样（每秒最多一次）：`fn(rows, lines, panel_w)`。
        self._on_view = on_view
        #: ④ 系统 / 屏幕睡眠唤醒：`fn(name: str)`（进测试报告的 `events`）。
        self._on_power_event = on_power_event
        #: ⑤ 上次视图采样的时刻（`_sample_view` 用它限流到 1 Hz）。
        self._view_t_last = 0.0
        # 全量历史(不再 deque(maxlen=3) —— 展开态要能翻到更早的句子)。
        # 一节课 544 句约 <200KB, 无需上限。
        # ⚠️ `_history` 就是 `_log.rows` **本身**（同一个 list 对象）—— 跨段半句合并经
        #    `_log` 原地改它（追加 / 按身份替换），所以这里**不许再给它赋新 list**。
        self._log = LineLog()
        self._history: list = self._log.rows
        #: 正在流式的这一句的说话人字母（`set_live_speaker`；定稿后清空）。
        self._live_spk = ""
        self._dirty = False
        self._urgent = False
        self._last_flush = 0.0
        self._last_ev_t = 0.0        # 上次派发事件的时间(决定让步时长, 见 pump)
        #: 热档让步 = 屏幕刷新周期（见 `_hot_wait_s`）。按**屏幕对象身份**备忘：
        #: 同一块屏的 `maximumFramesPerSecond` 是常量，换屏必然换对象 → 身份一变就重算。
        self._hot_screen = _HOT_UNSET
        self._hot_wait = PUMP_IDLE_S
        self._closed = False         # close() 幂等标志(✕ / Ctrl+C / 正常结束)
        # ---- 可见性（3.9.7 省电）：窗口在不在屏幕上、屏幕睡没睡 --------------------
        # 不可见时只保留「派发事件」一条活路（找回路/菜单栏还要能用），
        # 渲染、tick、housekeeping 全停，让步拉到 `PUMP_HIDDEN_S`。
        # ⚠️ 不可见**不停**采音 / VAD / 定稿 / 翻译 / 落盘 —— 只停「画」与「草稿识别」。
        self._visible = True         # 由 `_refresh_visibility()` 现算（pump 每轮调）
        self._presented = False      # 窗口**真的给过屏幕**吗（`show()` / `_set_hidden(False)`）——
                                     # 没给过就不拿 occlusionState 判（它那时恒为「不可见」）
        #: 最近一次 `orderFrontRegardless` 的时刻。`occlusionState` 要跑一轮 run loop 才更新，
        #: 刚显示时会读到**旧值**（「不可见」）—— 在那之后的一小段里不据此降级，
        #: 否则「刚显示」会被误判成「被盖住」，恢复被推迟一轮。
        self._presented_t = 0.0
        self._screens_sleeping = False   # NSWorkspace screensDidSleep/Wake 通知写它
        self._hidden_t0 = None       # 进入「不可见」的时刻（None = 可见）
        self._hidden_total_s = 0.0   # 累计不可见秒数（测试模式 ui 块 `hidden_s`）
        self._no_animate = False     # 恢复可见那一帧：强制 `_animate_ok()` 为假 → 一帧画完整屏、不起跑动画
        self._vis_obs = []           # 可见性通知的 observer（强引用，防 GC）
        # ⭐ 隐藏 / 置顶（2026-10-14 作者：「最小化隐藏、不抢最前排」）。都只管**这次运行**，不落盘 ——
        #    下节课打开照旧是看得见、在最前（上课时忘了自己藏过字幕比多点一下更糟）。
        self._hidden = False
        self._on_top = True
        # ⚠️ 收尾循环靠这个决定「pump 还是 sleep」（见 `main._spin`）——
        #    不能拿 `args.ui == "overlay"` 当判据：`_load_overlay` 失败时会静默回退
        #    `TerminalUI()`，那时 args 还写着 overlay → 每轮调空 pump、一次 sleep 都没有。
        self.drives_appkit = True
        self._cur_zh = ""
        self._cur_en = ""
        self._streaming = False
        self._cur_en_seed = ""      # 定稿流式时英文行的占位（ASR 原句），见 seed_en
        self._draft_over = False    # 定稿流式时草稿是更新一段的 → 照常显示，见 draft_over_stream
        self._draft = ""
        # 让位节奏（`caption_flow` 文件头「让位节奏」）：这句定稿开始流式的时刻 / 上一句定稿
        # 上屏的时刻 / 这句是不是并进上一行的短尾巴（流式一开始就定，定稿时照办）/ 到点重画
        self._final_t0 = None
        self._last_final_t = None
        self._merge_live = False
        self._flow_due = None
        self._tail_merge = False    # 短尾巴并行只在 Soniox 实时识别时开（`set_tail_merge`）
        self._next_gap = None       # 下一句与上一句之间的音频停顿（`next_gap`；用一次就清）
        self._row_n = 0             # 最后一行里并了几句（`caption_flow.JOIN_MAX`）
        self._join_on = caption_flow.JOIN_ON   # 「连着讲就并成一段」，见 caption_flow.JOIN_ON
        #: ⭐ 3.11 端点换行：上一句之后 Soniox 报过**句间**端点没有（`endpoint`；定一次就清）
        self._ep_since = False
        #: D 布局：字幕区底边此刻上让了多少（0 ↔ `INPUT_LIFT`，跟着输入框淡入淡出动画走）
        self._lift = INPUT_LIFT if LAYOUT_D else 0.0
        self._lift_anim: tuple | None = None    # (t0, from, to)
        #: 下一句接不接在最后一行后面：`None` = 还没定；**第一次上屏前**定，定了不改
        self._draft_join: bool | None = None
        self._merge_join = False    # 这次并行是「连着讲」那条（定稿时还要再量一次装不装得下）
        self.join_undone = 0        # 估的时候装得下、真译文装不下 → 撤回并行的次数（观测用）
        self._seed_zh = ""          # 这句定稿开始时手边的草稿译文（`caption_rows(bridge_zh=)`）
        self._shadow = _make_shadow()
        self._targets = []        # ⚠️ 必须常驻: NSControl.setTarget_ 是弱引用,
                                  # 不保存就会被 Python GC 回收 -> target() 变 None -> 点击失效
        self._label_cache = {}    # 标签文本缓存, 见 _set_cached

        # ---- 答案接管状态(Phase 3) ----
        # ⚠️ 命名: `_pinned` 已被"底部固定区高度"占用, `_pinned_term` 是术语,
        #    答案一律用 `_answer*` 前缀, 三者互不干扰。
        # 折行状态机(全部随增量推进, 不做全量重排):
        #   _answer_text   累积的原文(answer_done 时用来与完整回答对账)
        #   _answer_rows   已定稿的行 [(大字, 小字)] —— 答案行的唯一真源
        #   _answer_pend   当前**未闭合的源行**原文(模型换行才算闭合)
        #   _answer_fold   上面这段里已被折进折行状态机的字符数
        #   _answer_pr     当前源行已闭合的行(下一个词放不下才闭合)
        #   _answer_pw     当前源行里还没落行的词
        self._answer_on = False
        self._answer_text = ""
        self._answer_rows: list = []
        self._answer_pend = ""
        self._answer_fold = 0
        self._answer_pr: list = []
        self._answer_pw: list = []
        self._mode_before_answer = True     # 接管前是"收起"吗(dismiss 时还原)
        self._tv_mode = "cap"               # 转录区喂的是: "cap" 字幕 / "ans" 答案 / "outline" 纲要

        # ---- 实时总结的课堂纲要（计划 §9.1）----
        #: 纲要开着没有。⚠️ 它和 `_answer_on` **互斥**（打开纲要会先清掉答案，见 §9.4）。
        self._outline_on = False
        #: `summary_update` 累积出来的原材料。**只在主线程读写**。
        #: ⚠️ `chapters` 是**按 id 的字典**（正式版要能顶掉同 id 的临时版）。
        self._outline = {"deadlines": [], "chapters": {}, "atoms": [],
                         "windows": [], "gaps": [], "marks": []}
        #: 打开那一刻生成的行。**打开期间冻结** —— 不在读者眼皮底下挪动文字。
        self._outline_snapshot: list = []
        #: 上次打开纲要的时刻（`HH:MM:SS`）—— 给「上次看到这里」那条分隔线用。
        self._outline_seen_t = None
        #: 上次打开之后有没有新的**正式**章节（章节条那个小圆点）。
        self._outline_new = False
        #: 打开纲要**之前**是不是收起态（关上时还原到它，而不是无条件展开）。
        self._mode_before_outline = True
        #: 章节条：标签 + 盖在上面的透明点击区（造法照 `_gloss_hit`，见 `_layout`）。
        self._chapter_lbl = None
        self._chapter_hit = None
        # 上一轮是否已经 answer_done。追问时用它判断"这是一轮新的回答" ——
        # 不重置的话新一轮的流式增量会**接在上一轮答案后面**, 屏上是两轮粘在一起
        # (实测: 4 行的答案涨到 8 行, 直到 answer_done 对账才恢复)。
        self._answer_finished = False

        # 尺寸记忆要在建面板**之前**读 —— 初始 frame 就用它, 否则会先闪一下默认尺寸。
        self._load_window_state()

        # ---- 窗口类型: 见模块顶部的 WINDOW_STYLE 开关 ----
        # ⚠️ `NonactivatingPanel` **两条路都必须保留** —— 实测去掉它, 窗口在 app
        # 非激活时 `occlusionState` 丢掉 Visible 位(8194->8192), **界面完全不可见**。
        # ⚠️ `Resizable` 必须**构造时**给, 不能运行时改: NSWindow.h:341 原文说改
        # styleMask 会重建视图层级(无边框与有标题栏的顶层视图是不同子类)。
        if WINDOW_STYLE == "titled":
            style = (NSWindowStyleMaskTitled | NSWindowStyleMaskClosable
                     | NSWindowStyleMaskResizable | NSWindowStyleMaskFullSizeContentView
                     | NSWindowStyleMaskNonactivatingPanel)
        else:
            style = (NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
                     | NSWindowStyleMaskResizable)
        # ---- 建窗口 + 配 chrome。配方与 ObjC 类都在 panel.py（**唯一定义点**）----
        # ⚠️ `on_resize` 构造时就得给：live resize 期间靠窗口委托重排内容。
        fp = panel.build(
            NSMakeRect(0, 0, self._width, self._height), style,
            on_background_click=self._on_drag_layer_mousedown,
            on_resize=self._sync_panel_size)
        self._panel, self._ve = fp.window, fp.glass
        self._scrim, self._drag_layer = fp.scrim, fp.drag
        self._win_delegate = fp.resize_delegate
        # ⚠️ 下面还有一大片继续用短名 `ve`（重构前它就是个局部变量）。
        #    别因为「self._ve 已经有了」就把这行删掉 —— 删了会在 __init__ 后半段
        #    抛 NameError，而且是在**构造真 Overlay 时**才暴露（tests/test_panel.py 抓到过）。
        ve = self._ve
        # ⚠️ `setDelegate_` 是**弱引用** —— 得有人替它保命，否则被 GC 掉、
        #    拖拽期间内容又冻回去，而且**完全不报错**。
        #    替它保命的是上面那行 `self._win_delegate`（强引用实例属性，全文件只此一处、
        #    不会被清空）。这里再 append 进 `_targets` 是**沿用原有的双保险写法**，
        #    不是为了 fp 本身 —— fp 里另外三个视图由窗口层级持着，不需要这里再留一份。
        self._targets.append(self._win_delegate)
        # 宽度下限见 MIN_WIDTH 的实测依据。
        # ⚠️ **不设 `setContentResizeIncrements_`** —— 试过按 ROW_H 吸附高度, 手感是
        # "拖 30px 没反应、突然跳 70px", 作者的原话是"完全不跟手"。缩放要像拉窗口一样
        # 连续跟手, 所以让高度自由; 视口底部露半行字是可接受的(滚动视图本来就该这样)。
        self._panel.setContentMinSize_((MIN_WIDTH, self._min_height()))
        # ⚠️ 轮询缓存必须在这里就用**真实 frame** 初始化。留成 None 的话, 第一次
        # _sync_panel_size 必然判成"尺寸变了" -> 把构造本身误记成"用户拖过" ->
        # 于是光是构造+close() 就会往仓库写 .window(跑一次测试落一个文件)。
        _f0 = self._panel.frame()
        self._last_panel_size = (_f0.size.width, _f0.size.height)
        # 藏标题文字 + 标题栏透明 —— 配合 Titled|FullSizeContentView 就是"看着无边框、
        # 行为是正常窗口"。这两条与 fullSizeContentView 互为前提(Apple 文档原文)。
        if WINDOW_STYLE == "titled":
            self._panel.setTitleVisibility_(NSWindowTitleHidden)
            self._panel.setTitlebarAppearsTransparent_(True)
        # 红绿灯只存在于 Titled 窗口; borderless 下 standardWindowButton_ 全返回
        # None, 这个调用是安全的空操作, 所以不额外加条件。
        # 走自己的转发方法（**统一入口**）—— `show()` 里那次重藏也走它。
        self._hide_traffic_lights()

        self._NSFont, self._NSTF = NSFont, NSTextField
        # 答案折行的实测字体: 必须与转录区大字位用的是**同一个** 18pt Medium,
        # 否则量出来的行高与标签实际排版对不上, 折行判据就是假的。
        self._answer_font = _ui_font(uitokens.ZH_PT)
        # 存成实例属性而不靠局部作用域: 后面 _set_rule_focus / _on_input_focus
        # 是**方法**, 那里没有 __init__ 的局部名 —— 早先直接写 NSColor 会 NameError,
        # 且被 except 吞掉, 症状是"细线永远不上色"这种完全静默的失败。
        self._NSColor = NSColor
        self._align, self._wrap = NSTextAlignmentLeft, NSLineBreakByWordWrapping
        self._trunc = NSLineBreakByTruncatingTail

        # ---- 转录区: 聊天式滚动 + 视图回收 ----
        # 收回态与展开态共用同一个 NSScrollView(收回=钉在底部只露 3 行、滚轮被吞)。
        # 不做两套渲染器: 收回态占 99% 使用时间, 让它跑在旧代码上等于把 bug
        # 藏在你不看的地方。
        self._collapsed = True
        self._scroll_y = BOTTOM_PAD + PINNED_H
        self._scroll_h = self._collapsed_scroll_h
        self._pinned = PINNED_H
        self._expanded_h = self._expanded_scroll_h()
        f_zh = (_ui_font(uitokens.ZH_PT),
                NSColor.whiteColor(), NSLineBreakByWordWrapping)
        f_en = (_ui_font(uitokens.EN_PT),
                NSColor.whiteColor().colorWithAlphaComponent_(uitokens.TEXT_EN), self._trunc)
        f_big = (_ui_font(uitokens.ZH_PT),
                 NSColor.whiteColor(), NSLineBreakByWordWrapping)
        #: 「↓ N 句新的」（往回翻时浮在转录区右下角）。⚠️ 先置 None: TranscriptView 的
        #: `on_follow_change` 回调可能在 `_btn_new` 建好之前就被调（构造期的
        #: `set_collapsed(True)` 会走 `scroll_to_bottom`），`_sync_newline_pill` 里
        #: `getattr(self, "_btn_new", None)` 兜住那一下。
        self._btn_new = None
        self._pill_w = 0.0
        self._tv = TranscriptView(
            ve, self._label, f_zh, f_en, f_big,
            self._width, PAD, ROW_EN_H, ROW_GAP, ROW_ZH_H, ROW_H,
            max_scroll_h=self._expanded_h,
            measure=_measure_text_h, zh_line_h=LINE_H,
            wrap_zh=lambda t, w, final, _f=f_zh[0]: _wrap_zh(t, w, _f, final),
            on_follow_change=self._on_tv_follow_change)
        self._tv.set_collapsed(True)      # 初始收回态: 滚轮必须从一开始就被吞掉
        self._tv.set_d_style(LAYOUT_D)
        # 载入的宽度可能是窄窗(上次拖过) -> 立刻按它定行尺寸, 否则会先用 2 行的
        # 默认尺寸画一帧, 再跳成 4/5 行。默认宽度下这个调用是空操作。
        self._apply_row_metrics(self._width)

        # ⚠️ maxLines 必须给 ROLL_LINES(=2): 原先是 1, 而 1 + WordWrapping 正是本
        # 文件头说的"静默吞行、不给省略号"那套配置 —— 两个草稿标签一直是那个状态,
        # 所以长草稿被裁得无声无息。见 rollup_lines 的 docstring。
        self._draft_lbl = self._label(11.0, NSColor.whiteColor().colorWithAlphaComponent_(uitokens.DRAFT_EN),
                                      ROLL_LINES)
        ve.addSubview_(self._draft_lbl)
        self._draft_base_len = None       # 上一帧底行长度 -> rollup_lines 的断点滞回
        self._draft_box_y_en = self._draft_box_y_zh = 0.0    # 盒底边, 由 _layout 填
        self._draft_cache = {}            # 每槽的 (键 -> 折行结果), 见 _roll_into
        # 草稿的即时中文译文(尽早可见; 定稿后被正式卡片取代)
        self._draft_zh = self._label(12.5, NSColor.whiteColor().colorWithAlphaComponent_(uitokens.DRAFT_ZH),
                                     ROLL_LINES)
        self._draft_zh_val = ""
        self._draft_zh_base_len = None
        ve.addSubview_(self._draft_zh)
        self._clock = time.monotonic      # 动效的时钟(可注入: 测试按帧断言)
        # ⚠️ 动画**只在有人逐帧推它时**才起跑。收尾冲刷循环(main.py 文件播完 / ✕ 之后
        #    那 15 s)只调 drain()、不调 pump() —— 那时起跑的上滚会停在「新行藏在底边下」
        #    那一帧, 末句看不见, 直到收尾卡开始 pump 才跳到终点。判据: 最近 0.25 s 内
        #    pump 过。冲刷循环里直接落到终态。
        self._last_pump_t = -1e9
        # ⚠️ `not self._no_animate`: 窗口重新可见那一帧由 `_on_became_visible()` 置真，
        #    让所有「起跑」判据退回**终态**那一支（跳过积压的动画），见它。
        self._tv._animate_ok = lambda: (not self._no_animate
                                        and self._clock() - self._last_pump_t < 0.25)
        self._draft_fade_t0 = None        # 草稿让位的淡出起点, 见 _render_draft
        self._draft_shown = False         # 上一帧草稿栏有没有字
        #: ⭐ **改字淡换**（报告 §5 方案 C1）: 草稿这一槽正在淡入的那一段。
        #:    形状 `key -> (整串, runs, 起跑时刻)` —— 只对**前面已显示的词被改**起跑;
        #:    末尾追加 / 换行变了 / 减弱动态效果 → 一个字节都不进这里(见 `_set_draft_text`)。
        self._draft_rev: dict = {}

        # ---- 单行输入框(Phase 1: 只把文字交给回调, 问答引擎是 Phase 2) ----
        # 钉在面板最底部(见 _layout 的自下而上游标)。不用 _label(): 那个强制
        # setEditable_(False)。⚠️ setDelegate_ 与 setTarget_ 一样是**弱引用** ——
        # 委托对象必须进 _targets 保命, 否则被 GC 后回车直接没反应。
        # 裸 NSTextField 即可: 实测非 key 面板上的首次点击能正常拿到 field editor
        # (NSControl 对控件默认 acceptsFirstMouse=YES), 不需要子类。
        #
        # 视觉: 与面板里其它文字**同一套规则**, 不填背景色。
        # 既定决策是"可读性由紧凑描边承担而非填充色"(见 SCRIM_ALPHA 注释), 其它
        # 内容都是直接浮在玻璃上、靠描边立住; 一个黑方块会立刻读成贴上去的外来
        # 控件。改成字段下方一条 1px 细线: 平时近乎隐形, 聚焦时才亮 —— 它的身份
        # 是"字幕流里一条可以打字的线", 不是表单框。
        self._input = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 0, 0))
        self._input.setEditable_(True)
        self._input.setSelectable_(True)
        self._input.setBezeled_(False)
        self._input.setBordered_(False)
        self._input.setDrawsBackground_(False)
        # ⚠️ 系统聚焦环（用户的强调色蓝环）在这条输入行上是**没有替代品**时的**禁**项：
        #    Apple HIG 允许"用背景/边框表示聚焦"时关掉它。本行的替代就是它**自己那条
        #    细线**（`_input_rule`：白 α0.18 → 聚焦 0.45）—— 同一种语言，所以关得。
        #    关环的写法（常量、别写数字）统一在 `panel.no_focus_ring` 一处。
        panel.no_focus_ring(self._input)
        self._input.setFont_(_ui_font(14.0))
        self._input.setTextColor_(NSColor.whiteColor())
        self._input.setMaximumNumberOfLines_(1)
        self._input.setLineBreakMode_(self._trunc)      # Tail 模式强制单行(见顶部注释)
        self._input.setStringValue_("")
        self._input.setShadow_(self._shadow)            # 与所有其它文字同一描边
        self._input.setToolTip_("Enter 提交 · Esc 取消")
        try:
            from AppKit import NSAttributedString, NSForegroundColorAttributeName
            self._input.setPlaceholderAttributedString_(
                NSAttributedString.alloc().initWithString_attributes_(
                    "提问或追问…",
                    {NSForegroundColorAttributeName:
                     NSColor.whiteColor().colorWithAlphaComponent_(0.50)}))
        except Exception:                               # noqa: BLE001
            self._input.setPlaceholderString_("提问或追问…")
        self._input_delegate = _make_input_delegate(
            self._submit_input, self._cancel_input)
        self._targets.append(self._input_delegate)      # 保持强引用, 防 GC
        self._input.setDelegate_(self._input_delegate)
        ve.addSubview_(self._input)
        # 细线: 1px NSView, 颜色随焦点切换(见 _on_input_focus / _on_input_blur)。
        # 用与 scrim 同一个 pattern(setWantsLayer_ + layer().setBackgroundColor_)。
        self._input_rule = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 0, 0))
        self._input_rule.setWantsLayer_(True)
        self._focus_look_on = None          # 未知 -> 第一次 _sync_focus_look 必然生效
        self._set_rule_focus(False)
        ve.addSubview_(self._input_rule)
        # 术语行(命中术语表时显示); 钉在面板底部, 不随句子滚动。
        # 默认**只列术语名**, 完整解析要点击才展开(见 _on_gloss_click)。
        # 颜色: 2026-11-17 Owen 定「统一成白色, 不要琥珀色」→ 白 α0.86 (比正文中文 α1.0 退半档,
        # 靠字号 11.5 与钉底位置区分, 不靠色相)。
        self._gloss_lbl = self._label(
            11.5, NSColor.whiteColor().colorWithAlphaComponent_(0.86), 1,
            self._trunc)
        # 术语胶囊的底（稿 `.term`：白 α0.07 底 + 0.5pt 白 α0.10 边、整圆）。⚠️ 垫在术语标签**下面**。
        self._gloss_pill = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 0, 0))
        self._gloss_pill.setWantsLayer_(True)
        _pl = self._gloss_pill.layer()
        _pl.setCornerRadius_(GLOSS_PILL_H / 2)
        _pl.setBackgroundColor_(NSColor.whiteColor().colorWithAlphaComponent_(GLOSS_PILL_BG).CGColor())
        _pl.setBorderWidth_(0.5)
        _pl.setBorderColor_(NSColor.whiteColor().colorWithAlphaComponent_(GLOSS_PILL_BORDER).CGColor())
        self._gloss_pill.setHidden_(True)
        ve.addSubview_(self._gloss_pill)
        ve.addSubview_(self._gloss_lbl)
        self._terms: list = []        # 当前句命中的 (术语, 解析), 不随 finalize 清空
        self._terms_until = 0.0       # 术语行到这个时刻自己收起（`TERM_SHOW_S`；钉住的不收）
        self._pinned_term = None      # 被点开并钉住的术语 -> 解析永久留在屏上
        # ❓ 一行点拨（计划 §G1）: (文字, 到期的 monotonic)。占**术语行那一格**,
        # 到期自动让回术语 —— 不另开一行, 面板高度与布局一点不动。
        self._hint: tuple[str, float] | None = None
        # 透明点击区盖在术语行上(最后加入 = 在最上层)。
        self._gloss_hit = _make_click_view(self._on_gloss_click)
        ve.addSubview_(self._gloss_hit)

        # ---- 右栏「实时总结」（2026-11-17 Owen：左字幕 · 分割线 · 右总结，一章一段）----
        # 打开时面板**往右长** `summary_pane.PANE_W`，`self._width` 始终是**左边字幕栏**的宽度
        # （`_sync_panel_size` 减掉 `_pane_w`）—— 于是字幕、顶栏、行高、存窗口尺寸的 31 处 `_width`
        # 一处都不用改。⚠️ 右栏不读写 `_answer_*` / `_outline_*`，和答案接管、纲要互不相踩。
        import summary_pane as _sp
        self._pane = _sp.SummaryPane(ve, self._shadow, _ui_font)
        self._pane_w = 0.0
        self._split_on = False
        # 右栏右上角的「收起」（11-17 Owen：「实时总结那里应该有一个收回的地方」）。
        # 和顶栏章节条同一个开关（`_toggle_split`）；只在右栏开着时显示，不进 `_bar`（不跟着鼠标淡出）。
        self._btn_pane_close = self._button("收起", self._toggle_split, "收起实时总结")
        try:
            self._btn_pane_close.setFont_(_ui_font(PANE_CLOSE_PT))
            self._btn_pane_close.setContentTintColor_(
                NSColor.whiteColor().colorWithAlphaComponent_(uitokens.TEXT_2))
        except Exception:                                 # noqa: BLE001
            pass
        self._btn_pane_close.setHidden_(True)

        # ---- 「在听」小点 ----
        # 顶栏最左一颗 6pt 圆点: 听到人声(VAD 判有声)时亮、安静时暗。为的是开课头几秒 ——
        # 首个中文要 ~2.4 s 才出来, 那之前面板是空的, 看不出它到底在不在收音。
        # 只有两态、只在**变了**时动一次(motion.STATE_S 淡变), 不做随音量起伏的波形:
        # 那要逐帧重画, 而 3.9.4 刚量过比 3.9.3 多耗电 21%。
        from AppKit import NSView as _NSView
        self._ear = _NSView.alloc().initWithFrame_(NSMakeRect(0, 0, EAR_D, EAR_D))
        self._ear.setWantsLayer_(True)
        self._ear.layer().setCornerRadius_(EAR_D / 2)
        self._ear.layer().setBackgroundColor_(NSColor.whiteColor().CGColor())
        self._ear.layer().setOpacity_(EAR_QUIET_ALPHA)
        self._ear.setToolTip_("亮 = 正在收到人声")
        ve.addSubview_(self._ear)
        self._hearing = False          # 小点现在**显示**的状态（不是 VAD 的原始值）
        self._heard_at = -1e9          # 最后一次 VAD 判有人声的时刻（`self._clock`）

        # ---- 章节条（计划 §9.8）----
        # 摆在收起态/展开态**顶栏的最左侧**，位置在 `_layout` 里算（要用到按钮摆完后的 `x`）。
        # ⚠️ 透明点击区**后加** —— 它是 `ve` 的最后一个 subview，会盖在标签上面，
        #    这是有意的（同 `_gloss_hit`：裸标签收不到鼠标）。
        # ⚠️ 它的 `mouseDown_` 由 `_make_click_view` 接管 —— 这一点关系到
        #    `mouseDownCanMoveWindow`：**视图自己实现了 `mouseDown_` 时 AppKit 就不会
        #    把事件拿去拖窗口**（CLAUDE.md 那条清单项：「自己接管 mouseDown_ 或显式设
        #    `mouseDownCanMoveWindow -> False`，任取其一」）。
        self._chapter_lbl = self._label(
            CHAPTER_FONT_SIZE,
            NSColor.whiteColor().colorWithAlphaComponent_(CHAPTER_TEXT_ALPHA),
            1, self._trunc)
        ve.addSubview_(self._chapter_lbl)
        # 分栏小图标（取不到符号 → None，章节条照旧只有字）。⚠️ 要在点击区**之前**加，点击区盖住它。
        self._split_icon = self._symbol_icon(ve, CHAPTER_ICON, CHAPTER_ICON_PT, uitokens.TEXT_2)
        if self._split_icon is not None:
            self._split_icon.setHidden_(True)
        self._split_icon_on = None
        self._chapter_hit = _make_click_view(self._on_chapter_click)
        ve.addSubview_(self._chapter_hit)
        self._chapter_lbl.setHidden_(True)
        self._chapter_hit.setHidden_(True)
        #: 菜单栏那一项（`_install_status_item` 里建）。⚠️ 先给 `None` ——
        #: 那个函数整段包在 `try` 里（拿不到状态栏图标是**已知**的失败模式），
        #: 不给初值的话 `set_trans_mode` 会在那条路上 `AttributeError`。
        self._mi_outline = None

        # 面板按钮只保留"永远点得到"的两个。
        # 鼠标穿透不能放在面板上: 开启后窗口忽略所有鼠标事件, 按钮会集体失效(单向死锁),
        # 所以穿透只从菜单栏 🎧 切换。
        self._through = False
        self._trans_mode = "both"        # both | en | raw | zh, 见 next_trans_mode / TRANS_MODE_TITLE
        self._engine_warn = False        # 云端翻译降级中(菜单栏图标提示用)
        self._btn_trans = self._button(
            TRANS_MODE_TITLE["both"], self._cycle_translate, TRANS_TIP)
        self._chip_anim = False          # 下一次 _layout 是否把胶囊宽度变化做成过渡（只有用户点击才置位）
        self._chip_frame_gen = 0         # A7: 延迟 frame 过渡的代数号 —— 旧的批次到点后自动作废
        self._style_mode_chip()
        self._sync_trans_button()
        # ❓「重点 / 没听懂」: 给**这一刻**打一个时间锚, 落到旁路文件
        # `sessions/<同名>.lost.jsonl`, 课后指回前面那几句。
        # ⭐ 2026-09-29 合并: 原来还有一个 ⭐「标记重点」, 和它其实是**同一个动作**
        #    （都是"这一刻值得回头看"）, 只是落到两个地方、还要用户去猜区别。
        #    实测（2026-09-29 重测）`sessions/` 里 **97 份真实课堂记录**，
        #    按 ⭐ 的一共**只有 3 下**（2 个文件各 1–2 下）。
        #    ⚠️ 早先这里写的是「675 个会话里只有 2 下」—— `675` 数的是**全目录**
        #       （含 600+ 个 `_TEST` 残留），且那个数早已漂移。结论不变。
        #    → 一个按钮、一个旁路文件、一个意思。
        #    ⚠️ **历史会话里的 `⭐ Exam Focus` 抬头必须照旧渲染** ——
        #    那是 `obsidian_writer._TS` 的事, 删的只是按下去的那个按钮。
        self._btn_lost = self._button(
            "❓", self._lost,
            "重点 / 没听懂(记下这一刻)\n"
            "  两个意思都按它 —— 课后会指回前面那几句")
        # ❓ 用系统符号（SF Symbols `questionmark`，不带圈 —— 作者定）而不是 emoji：emoji 是**彩色**的（红问号），
        #    系统改不了它的颜色，整排只有它跳色；模板符号跟着同排文字的单色走（同菜单栏图标那条 HIG）。
        #    取不到符号（老系统）就留着 emoji。
        self._symbolize(self._btn_lost, "questionmark", "重点 / 没听懂")
        self._btn_close = self._button("✕", self._quit, "退出")        # 「–」隐藏：窗口收进菜单栏，转写、录音、落盘都照常（同 Apple「实时字幕」的菜单栏用法）。
        #   系统那种最小化做不了：本 app 是 `.accessory`（没有 Dock 图标），最小化的窗口无处可去。
        self._btn_hide = self._button(
            "–", self._hide_window, "隐藏字幕（录音照常）\n  找回：点屏幕边上的小菠萝，或菜单栏菠萝 →「显示字幕」")
        # ✕ 与 – 并排时必须同一套画法：字符 ✕ 跟着字体走，粗细对不上 SF Symbol 的 minus
        self._symbolize(self._btn_hide, "minus", "隐藏字幕", size=13.0)
        self._symbolize(self._btn_close, "xmark", "退出", size=13.0)
        # 答案接管期间显示「字幕」的位置:
        # 「讲一下」= 用固定问题开一轮讲解; 「字幕」= 清掉问答线程并回到字幕。
        self._btn_ask = self._button(
            "讲一下", self._ask,
            "把刚讲的这一段讲清楚(中文讲解, 关键处留一行 EN：英文原文)")
        self._btn_topic = self._button(
            "字幕", self._new_topic, "结束当前问答线程, 回到字幕")
        # ⭐ 「回顾」：课前回顾的回头路（原型 §淡出与回看：教授开口自动淡出，
        #    顶栏留一颗按钮原样叫回来）。只有真有回顾数据时才显示。
        self._btn_recap = self._button(
            "回顾", self._recap_toggle,
            "上节课的知识点 / 重点 / 待办（教授开口后自动收起）")
        self._btn_recap.setHidden_(True)
        # ⚠️ 「展开/收回」按钮已删(2026-09-24)。它原本承担的是"解锁滚动"——
        # 而滚动权限已与收起/展开解耦(见 transcript_view.set_collapsed), 现在
        # **拉窗口 = 看几句, 滚动 = 往回翻**, 两者正交, 不需要这个按钮。
        # `_apply_mode` 保留: **答案接管**仍在用它自动展开/还原(见 answer 接管那段)。
        # 顶栏按钮按**右对齐**摆放(列表为左->右顺序), 实际 x/宽度在 _layout() 现算:
        # 宽度 = sizeToFit + 内边距(图标保底 28px 点击区)。旧代码硬编码 x, "展开"
        # 占 [W-170,W-108] 而"译 开"占 [W-130,W-74], **交叉 22px**, 渲染出来糊成
        # 一团("展开译 开")。自适应宽度后中英换字都不会重叠。
        # ⚠️ 2026-09-30：**`↓ 最新` 删了** —— 它的活并进了「字幕」
        #    （`_new_topic` 现在也 `scroll_to_bottom()`）。
        #    ⚠️ 顺带的好处：`❓` 成了最左那个按钮，**章节条多出约 90px 可用宽度**
        #    （原来那份宽度被一个不可点的隐藏按钮吃掉 —— 见下面 `_layout` 的注释）。
        self._bar = [self._btn_recap, self._btn_lost, self._btn_ask, self._btn_topic,
                     self._btn_trans, self._btn_hide, self._btn_close]
        if not ASK_BTN:
            self._btn_ask.setHidden_(True)
            self._bar.remove(self._btn_ask)          # 不进顶栏 = 不占位、不跟着淡入
        if not LOST_BTN:
            self._btn_lost.setHidden_(True)
            self._bar.remove(self._btn_lost)
        # ---- 「↓ N 句新的」（往回翻时的提示，2026-10-17）----
        # ⭐ 为什么要有它: 「闲置 6s 自动回底」删了（见 `transcript_view` 文件头
        #    「视口归谁」）—— 新内容在下面**静默累积**，读者得有个**看得见**的出口:
        #    这是唯一的回底入口（另一个是用户自己滚到底）。它浮在转录区右下角
        #    （新内容那一头），只在"往回翻 **且** 下面真攒了定稿"时出现。
        self._btn_new = self._button("", self._to_latest, "回到最新一句（有 N 句新的）")
        self._btn_new.setHidden_(True)
        self._style_newline_pill()
        self._sync_trans_button()
        self._install_bar_hover()
        self._install_status_item()               # 菜单栏: 鼠标穿透开关 + 退出
        self._install_reopen()

        # ---- 一些事儿 / 课前回顾（2026-10-17）----
        # 三块共用**同一块接管区**（`self._card_view`）—— 一次只开一块，`_card_kind` 说是哪块。
        # ⚠️ 为什么接管转录区而不是新开窗口：答案 / 纲要已经是这个做法（一块最大的区域、
        #    渲染源整个换掉、字幕在后台照常累积）—— 不引入第二套窗口生命周期。
        self._card_kind = ""                   # "" | "duty" | "wrapup" | "recap"
        self._card_view = None                 # 懒建（没有这些功能的课一个 view 都不建）
        #: 卡片**内部**那个滚动区（作者 2026-10-17「上卡下字幕」：卡片高了就在卡里滚）。
        #: 内容块都挂在 `_card_doc` 上；`_card_view` 只当外框（发丝边）+ 钉住页脚按钮。
        self._card_scroll = None
        self._card_doc = None
        #: 下一次 `_card_relayout` 把卡片内部滚回**顶部**（只在开卡时置真；平时不动 ——
        #: 用户滚到哪就是哪）。
        self._card_scroll_top = False
        #: 开卡前字幕区的滚动位置 + 跟随状态（`(origin_y, at_bottom)`；关卡还原）。
        self._card_sub_scroll = None
        self._card_fields: list = []           # 卡片里可编辑的输入框（`_is_editing` 要看）
        #: 输入框 → 它的聚焦指示句柄（`panel.FocusBorder`）—— 每帧 `_sync_focus_look`
        #: 按**每个框自己**的编辑状态调 `set_focus`（不这么存的话普通 `NSTextField`
        #: 实例上挂不住属性，见 `panel.focus_field` 的 docstring）。
        self._card_focus: dict = {}
        self._card_blocks: list = []           # 本次卡片建出来的子视图（关的时候撤掉）
        self._card_pending: list = []          # 待摆的块（`_card_relayout` 消费）
        self._card_title = ""
        self._card_sub_text = ""
        self._card_status_lbl = None
        self._session_course = ""              # 这节课是谁（卡片副标题 / 推算依据）
        self._session_day = None
        #: 卡片的**延迟重画**标志 —— 见 `_card_defer()`（绝不在点击回调里拆视图）
        self._card_redo = False
        #: 一些事儿的投影（`main` 从板子推过来；主线程读写）
        self._duty_items: list = []
        self._duty_open_id = ""                # 卡片当前打开哪一条
        #: 点完「记下 / 忽略」后几时自动翻页 / 收起（0 = 不排；见 `motion.DUTY_DONE_HOLD_S`）
        self._duty_done_at = 0.0
        self._card_shut = False                # 「收起」被点 → 下一帧关卡（同 `_card_redo`）
        self._duty_wrapup = []                 # 收尾汇总那批条目
        self._duty_wrapup_done = True          # 收尾汇总处理完了吗（main 的等待判据）
        #: 课前回顾：`_recap_data` 是 recap.card() 的产物（行）；`_recap_on` = 现在在屏上。
        self._recap_data = None
        self._recap_on = False
        self._recap_touched = False            # 用户手动收起来过（不再自动弹）
        #: ⭐ 功能使用度（测试模式）：回顾**上屏**那一刻（monotonic）—— 教授开口自动淡出时
        #:    报「距出现多少秒」。`None` = 这次没记（老路径 / 已经报过了）。
        self._recap_t0 = None
        #: ⭐ 上一次渲染出来的是**哪几块**（`_recap_fill` 里按 rows 填）—— 「出现」那条
        #:    事件要带它（作者要看"有哪几块"，而块名是封闭词表，不是文本）。
        self._recap_blocks: list = []
        #: 角落小卡：图标（SF Symbols 单色，见 `_symbol_icon`）+ 标签 + 透明点击区
        #: （标签/点击区的造法同 `_chapter_lbl` / `_gloss_hit`）
        self._chip_icon = self._symbol_icon(self._ve, "pin", CARD_META_SZ, CHIP_ALPHA_HOT)
        self._chip_lbl = self._label(
            CARD_META_SZ, NSColor.whiteColor().colorWithAlphaComponent_(CHIP_ALPHA_HOT),
            1, self._trunc)
        self._chip_hit = _make_click_view(self._chip_click)
        ve.addSubview_(self._chip_lbl)
        ve.addSubview_(self._chip_hit)
        self._chip_lbl.setHidden_(False)     # 可见性由 `_chip_apply` 管（0 档淡完才 setHidden_）
        self._chip_lbl.setAlphaValue_(0.0)
        self._chip_hit.setHidden_(True)
        self._chip_text = ""
        #: 小卡的两个亮度档的状态：此刻该显示吗 / 已经落到哪一档 / 亮到几时。
        self._chip_show = False
        self._chip_alpha = 0.0
        self._chip_hot_until = 0.0
        self._chip_compact = False           # 暗档 = 只写「一些事儿 N」（`chip_compact`）
        self._chip_pend = set()              # 上次见到的那批待处理 id（认"新条目"）

        self._layout()
        self._move_to_corner()

    # ---- 构造辅助 ----
    def _label(self, size, color, maxlines, break_mode=None):
        lbl = self._NSTF.alloc().initWithFrame_(((0, 0), (0, 0)))
        lbl.setEditable_(False); lbl.setSelectable_(False)
        lbl.setBezeled_(False); lbl.setDrawsBackground_(False)
        # 系统字体(AppleSystemUIFont)已自动把拉丁/数字解析到 SF Pro、汉字到苹方,
        # 并自带中英间距(实测 +2.25px)。显式点名 PingFang SC 反而是降级。
        # 真正的杠杆是字重: Medium 比 Regular 在汉字上多 10.9% 墨量(宽度不变)。
        lbl.setFont_(_ui_font(size))       # A1/A2: 唯一出口(见 `_ui_font` 的注释)
        lbl.setTextColor_(color)
        lbl.setStringValue_("")
        lbl.setAlignment_(self._align)
        lbl.setMaximumNumberOfLines_(maxlines)
        lbl.setLineBreakMode_(break_mode or self._wrap)
        lbl.setShadow_(self._shadow)          # 黑描边: 白底 PPT 上也清晰
        return lbl

    def _button(self, title, cb, tooltip: str = ""):
        from AppKit import NSMakeRect
        b = panel.make_button(NSMakeRect(0, 0, 60, 24))
        b.setTitle_(title); b.setBordered_(False)
        b.setFont_(self._NSFont.systemFontOfSize_(14))
        if tooltip:
            b.setToolTip_(tooltip)

        def _clicked():
            # 点按钮不是"要打字" -> 先交还 key, 再做事。否则面板会把用户在自己
            # app 里按的快捷键吃掉(见 _release_focus 的键盘回归说明)。
            self._release_focus()
            cb()

        target = _make_button_target(_clicked)
        self._targets.append(target)          # 保持强引用, 防 GC(否则 target 变 None)
        b.setTarget_(target); b.setAction_("clicked:")
        self._ve.addSubview_(b)
        return b

    def _install_status_item(self):
        """菜单栏图标: 穿透模式下面板忽略鼠标事件, 只能从这里切回来/退出。

        ⚠️ **图标用模板图，不用 emoji。** HIG › The menu bar › Menu bar extras 逐字：

        > 「**Consider using a symbol to represent your menu bar extra.**」
        > 「Both interface icons and symbols **use black and clear colors** to define
        >   their shapes; the system can apply other colors to the black areas in each
        >   image **so it looks good on both dark and light menu bars, and when your
        >   menu bar extra is selected**.」

        emoji 是**彩色**的 → 系统改不了它的颜色 → **深色菜单栏上不适配、被选中时也不变**。
        模板图（黑 + 透明）才会跟随菜单栏明暗与选中态。
        """
        # ⚠️⚠️ **必须先把 `_status` 置成 `None` 再进 try**（2026-09-30 OCR 审查发现）。
        #    它在 try **内部**才被赋值（1152），而 except 分支要读它（`_status is not None`
        #    那行）—— 上面那个 `import` 或 `statusItemWithLength_` 一抛，
        #    `_status` **从未被赋值** → **handler 自己抛 AttributeError** →
        #    `_install_status_item` 抛出 → `Overlay.__init__` 失败 →
        #    `main._load_overlay` **静默回退 TerminalUI**：悬浮窗整个消失，
        #    屏上只剩终端，而理由要翻日志才看得见 —— 与"软失败"的意图正好相反。
        #    ⚠️ 同文件**别处都用了防御式取**（`close()` 的 `getattr(self, "_status", None)`、
        #       `_toggle_through` 同款）—— 约定就是这么写的，只有这一处漏了。
        self._status = None
        try:
            from AppKit import (NSStatusBar, NSVariableStatusItemLength,
                                NSMenu, NSMenuItem, NSImage)
            self._status = NSStatusBar.systemStatusBar().statusItemWithLength_(
                NSVariableStatusItemLength)
            btn = self._status.button()
            # 🍍 菠萝（2026-10-14 作者要的）：SF Symbols 没有菠萝 → 自己画一张模板图；画不出来退回耳机。
            icon = _pineapple_icon() or NSImage.imageWithSystemSymbolName_accessibilityDescription_(
                "headphones", "ClassLive")
            if icon is not None:
                # ⚠️ `setTemplate_(True)` 是**必须的** —— 不设的话系统不会替它上色，
                #    深色菜单栏上就是一团黑。
                icon.setTemplate_(True)
                btn.setImage_(icon)
                btn.setTitle_("")
            else:
                # fail-soft：拿不到 SF Symbol 时退回 emoji（老系统 / 符号被移除），
                # **宁可图标不适配，也不能没有图标** —— 穿透模式下这是唯一的入口。
                btn.setTitle_("🎧")
            menu = NSMenu.alloc().init()

            # ⭐ 隐藏 / 置顶排最上：字幕藏起来之后，这里是唯一找回它的地方（同穿透那条）。
            self._mi_hide = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "隐藏字幕", None, "")
            t5 = _make_button_target(self._toggle_hidden)
            self._targets.append(t5)
            self._mi_hide.setTarget_(t5); self._mi_hide.setAction_("clicked:")
            menu.addItem_(self._mi_hide)
            self._mi_top = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "保持在最前", None, "")
            t6 = _make_button_target(self._toggle_on_top)
            self._targets.append(t6)
            self._mi_top.setTarget_(t6); self._mi_top.setAction_("clicked:")
            self._mi_top.setState_(1)
            self._mi_top.setToolTip_("关掉后别的窗口可以盖住字幕；想找回它点「显示字幕」")
            menu.addItem_(self._mi_top)
            # ⭐ 2026-12-02「区分说话人」课上开关（默认关）：Soniox 连上后 `bind_diarize` 才点得动
            #    （没走云端识别的课 = 灰着）。只管这一节；默认值在设置窗（同「保持在最前」的规矩）。
            self._mi_diar = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "区分说话人", None, "")
            t7 = _make_button_target(self._toggle_diarize)
            self._targets.append(t7)
            # ⚠️ 灰着靠「不给 action」（同「实时总结」那项：setEnabled 会被 autoenable 覆盖）
            self._mi_diar.setTarget_(t7); self._mi_diar.setAction_(None)
            self._mi_diar.setState_(0)
            self._mi_diar.setToolTip_(
                "开：换人说话时字幕标出 A / B。\n"
                "可能会随机生成一些词语，平时建议关闭，按需开启。\n"
                "切换时识别重连一下（约 1 秒）；只管这一节，默认值在「设置」里。")
            menu.addItem_(self._mi_diar)
            menu.addItem_(NSMenuItem.separatorItem())

            self._mi_through = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "开启鼠标穿透", None, "")
            t1 = _make_button_target(self._toggle_through)
            self._targets.append(t1)
            self._mi_through.setTarget_(t1); self._mi_through.setAction_("clicked:")
            menu.addItem_(self._mi_through)

            # ⭐ 「课堂纲要」—— 章节条的**备用入口**（计划 §9.9）。
            #    它**不占顶栏宽度、永远点得到**：顶栏挤到放不下章节条时，它就是唯一入口。
            #    ⚠️ 摆位在「开课前的准备…」**之前** —— 三个都是"对这次运行做的事"，
            #       而纲要是**课中**用的，比"开课前的准备"更常按到。
            mi_outline = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            # ⚠️ 名字与顶栏那个入口**必须一致** —— 同一个功能两个名字，
            #    用户会以为是两件事（作者 2026-09-30：「入口标签写成实时总结」）。
            "实时总结", None, "")
            # ⭐ 2026-11-17 Owen：纲要并进右栏 → 菜单项和章节条开的是**同一个**右栏
            #    （课务 / 断档 / ❓ 都在右栏里了）。旧纲要的代码还在，只是不再有入口。
            t4 = _make_button_target(self._toggle_split)
            self._targets.append(t4)
            mi_outline.setTarget_(t4); mi_outline.setAction_("clicked:")
            self._mi_outline = mi_outline        # ⚠️ 常驻：置灰 / 恢复要按它
            menu.addItem_(mi_outline)

            # ⭐ 「开课前的准备…」—— 上课中再拖课件用的（作者 2026-09-26 的决定）。
            #    放在穿透与退出之间：三个都是「对这次运行做的事」，退出在最下（惯用位置）。
            mi_prep = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "开课前的准备…", None, "")
            t3 = _make_button_target(self._open_prep)
            self._targets.append(t3)
            mi_prep.setTarget_(t3); mi_prep.setAction_("clicked:")
            menu.addItem_(mi_prep)

            mi_quit = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("退出", None, "")
            t2 = _make_button_target(self._quit)
            self._targets.append(t2)
            mi_quit.setTarget_(t2); mi_quit.setAction_("clicked:")
            menu.addItem_(mi_quit)

            self._status.setMenu_(menu)
        except Exception as e:                # noqa: BLE001
            # ⚠️ 走到这里时 `statusItemWithLength_` 可能**已经成功**、图标已经挂在
            # 菜单栏上了 —— 后面任何一步（建菜单项 / setTarget_ / setMenu_）失败都会
            # 跳到这里。直接 `= None` 会**丢掉引用**，而 close() 只在 `_status` 非 None
            # 时才 removeStatusItem_ → 留下一个**永远清不掉的孤儿图标**：
            # 点它没反应（没有菜单），而它偏偏是穿透模式下**唯一的恢复入口**。
            # 所以先把已创建的撤掉，再置 None。(2026-09-24 OCR 分块审计发现。)
            # ⚠️ **而且必须出声**（2026-09-28 审查指出）：软失败不等于静默
            #    —— 同 `_open_prep` 那条。用户侧的表现是「点菜单栏图标没反应」，
            #    没有这一行就查不出为什么。
            print(f"⚠ 菜单栏图标没建起来（{type(e).__name__}: {e}）—— "
                  f"穿透模式下就没有恢复入口了", flush=True)
            try:
                if self._status is not None:
                    from AppKit import NSStatusBar
                    NSStatusBar.systemStatusBar().removeStatusItem_(self._status)
            except Exception:                 # noqa: BLE001
                pass
            finally:
                self._status = None

    def _open_prep(self):
        """上课中再拖课件 —— 从菜单栏开「开课前的准备」面板。

        ⚠️ **`on_start=None`。** 上课中打开的面板**不该**给「开始上课」按钮：
        那会去写 `.course`，还会试着再起一份录音。见 `entry_panel._make_card`。

        ⚠️ **不起事件循环。** 这个 app 的循环已经在跑；AppKit 的调用只能在主线程，
        而本方法是菜单项的 action —— 它本来就在主线程上。
        （`entry_panel.build()` 从不起循环，起循环的只有那几个一次性探针脚本。）

        ⚠️ **面板起不来不许影响正在上的这节课。** 所以这里不弹窗、不往外抛 ——
        课还在录，那是第一位的。
        ⚠️⚠️ **但"软失败"不等于"静默"**（`PLAN-entry-panel §8.1 #14`）：原来只在
        `CLASSLIVE_DEBUG` 下才 `traceback.print_exc()` → **默认路径上用户点了菜单栏
        那一项、什么都没发生、也没留下任何痕迹**，排查时无从下手。
        → 现在**无条件**往 stderr 打一行（`cl` 那条路终端看得见；`.app` 从访达起时
        进统一日志），`DEBUG` 下再叠 traceback。
        ⚠️ 刻意**不走 `self.notice()`** —— 那会把菜单栏图标从 🎧 改成 ⚠️，而那个图标
        **已经**表示"云端降级中"；把两种完全不同的警告挤进同一个图标是**稀释信号**。
        """
        self._release_focus()              # 同按钮：别把用户在自己 app 里按的快捷键吃掉
        try:
            import entry_panel
            entry_panel.open_panel(on_start=None)
        except Exception as e:             # noqa: BLE001
            import sys as _sys
            print(f"⚠ [overlay] 开课前准备的面板起不来："
                  f"{type(e).__name__}: {str(e)[:120]}"
                  f"（课照常在录；要完整栈设 CLASSLIVE_DEBUG=1）", file=_sys.stderr,
                  flush=True)
            if os.environ.get("CLASSLIVE_DEBUG"):
                import traceback
                traceback.print_exc()

    def _move_to_corner(self):
        from AppKit import NSScreen
        # 用面板自己所在屏幕的 visibleFrame, 与展开时的 clamp 保持同一坐标系
        scr = self._panel.screen().visibleFrame() if self._panel.screen() \
            else NSScreen.mainScreen().visibleFrame()
        self._panel.setFrameOrigin_((scr.origin.x + scr.size.width - self._width - 40,
                                     scr.origin.y + 78))

    # ---- 输入框 ----
    def _is_editing(self) -> bool:
        """用户此刻是否真的在输入框里打字。

        field editor 存在 = 正在编辑。NSTextField 拿到焦点时 first responder 是
        AppKit 临时建的 field editor(NSTextView), **不是输入框自己** —— 所以判据
        不是 `firstResponder() is self._input`。

        ⚠️ 出错时返回 **True**(不是 False): 这个值决定"面板能不能保持 key",
        返回 False 会让不变量在没有可靠依据的情况下**主动抢走焦点** —— 正在打字
        时被抢是最坏的失败模式。检测不出来就当作在打字, 保守。"""
        try:
            if self._input.currentEditor() is not None:
                return True
        except Exception:                     # noqa: BLE001
            return True
        # ⚠️ 2026-10-17：卡片里也可能有输入框（一些事儿的标题 / 日期）—— 同样算"在打字"，
        #    否则那条「键盘不自留」的不变量会在用户改标题改到一半时把焦点抢走。
        for _key, fld, _box in getattr(self, "_card_fields", []):
            try:
                if fld.currentEditor() is not None:
                    return True
            except Exception:                             # noqa: BLE001
                return True
        return False

    def _set_rule_focus(self, on: bool) -> None:
        """细线: 白 α0.18(静止) <-> 白 α0.45(聚焦)。

        ⚠️ **刻意不用暖黄**。这个 app 的层次轴是**白字 alpha**, 不是色相
        (正文 1.00 / 英文 0.80 / 草稿 0.50); 而暖黄在这个世界里**已经被术语行占用** ——
        让它同时表示"聚焦"会稀释那个信号。复用已承载语义的强调色是稀释, 不是节省。
        所以聚焦只沿用自己的语言: 把细线提到草稿那一档(光标同理, 见 _on_input_focus)。
        """
        try:
            c = self._NSColor.whiteColor().colorWithAlphaComponent_(
                RULE_A_FOCUS if on else RULE_A)
            self._input_rule.layer().setBackgroundColor_(c.CGColor())
        except Exception:                     # noqa: BLE001
            pass

    def _on_input_focus(self) -> None:
        self._set_rule_focus(True)
        try:
            # 光标显式设白。⚠️ **不设的话 AppKit 给的是 Catalog 语义色
            # `System textInsertionPointColor`** —— 实测 sRGB (0.0, 0.478, 1.0),
            # 即系统蓝, 比暖黄更外来。
            # ⚠️ 且 setInsertionPointColor_ 在 NSTextField 上**不存在**(实测),
            # 它在 NSTextView 上 —— 必须经 field editor 设。
            ed = self._input.currentEditor()
            if ed is not None:
                ed.setInsertionPointColor_(self._NSColor.whiteColor())
        except Exception:                     # noqa: BLE001
            pass

    def _on_input_blur(self) -> None:
        self._set_rule_focus(False)

    def _sync_focus_look(self) -> None:
        """按**实际编辑状态**同步细线与光标。每帧调一次, 状态没变就直接返回。

        ⚠️ 为什么不用委托的 `controlTextDidBeginEditing_`/`…EndEditing_`:
        实测**从不触发**(见 show() 里的说明) —— `orderFrontRegardless()` 时
        AppKit 已经把 field editor 装成了 first responder, "开始编辑"这个状态
        转换根本没发生过, 那个回调永远等不到。委托回调不可依赖, 所以改成在
        pump 里比对状态: **一个机制覆盖**「点进来 / 点出去 / 提交 / Esc /
        程序自己退让」全部路径, 而不是逐个交互点打补丁。"""
        on = self._is_editing()
        if on == self._focus_look_on:
            return
        # ⚠️ **标志要放在副作用之后写**（2026-09-28 审查指出）：`_on_input_focus` /
        #    `_on_input_blur` 内部把异常全吞了，先写标志的话，万一那一刻
        #    `layer()` 取不到 / `currentEditor()` 为空导致设置失败，标志已经变成
        #    "已同步" → 之后每帧都在上面那个 `return` 直接返回、**永不重试**
        #    —— 正是本文件反复提到的「细线永不上色、完全静默」那类失败。
        if on:
            self._on_input_focus()
        else:
            self._on_input_blur()
        self._card_fields_focus_look(on)
        self._focus_look_on = on

    def _card_fields_focus_look(self, on: bool) -> None:
        """卡片输入框的聚焦态：**正在编辑的那一格**，白细框提亮一档（`FIELD_BORDER_FOCUS`）。

        ⚠️ 原来是「`on` 为真就把**所有**外壳提亮」—— 作者 2026-10-17 要去掉蓝环时
           顺手核对，发现那和 docstring 说的「正在编辑的那一格」对不上：⌨ 输入行
           在打字时两张卡的外壳也一起亮。现在**逐框读它自己的编辑状态**
           （`currentEditor()` 非空 = 这一格在编辑），`on` 只当"整块区域在编辑"的总闸。
        ⚠️ 与主输入框同一套机制（每帧比对状态 —— 委托回调实测从不触发，见上面）。
           `panel.focus_field` 的事件钩子也会切同一个句柄，两条路都调它、都幂等。
        """
        if not getattr(self, "_card_fields", None):
            return
        handles = getattr(self, "_card_focus", None) or {}
        for _key, fld, _box in self._card_fields:
            h = handles.get(fld)
            if h is None:
                continue
            editing = False
            if on:
                try:
                    editing = fld.currentEditor() is not None
                except Exception:                         # noqa: BLE001
                    editing = False
            try:
                h.set_focus(editing)
            except Exception:                             # noqa: BLE001
                pass
            if editing:
                self._set_editor_inset(fld)

    def _set_editor_inset(self, fld) -> None:
        """编辑中把**字段编辑器**的正文压到与静止态同一高度。

        ⚠️ 手工量过：静止时文字在框内 8.5..20（居中 cell 的功劳）；一进编辑态，
           字段编辑器（NSTextView）铺满整框、正文贴顶（1.5..12.5）—— 点进输入框
           文字会**跳一下**。把它的 `textContainerInset` 上边距设成 (框高-行高)/2 就齐了。
        """
        try:
            ed = fld.currentEditor()
            if ed is None:
                return
            f = fld.font()
            line = float(f.ascender()) - float(f.descender())
            top = max(0.0, (float(fld.frame().size.height) - line) / 2.0
                      + FIELD_EDITOR_NUDGE)
            # ⚠️ `NSSize` 的语义是 (width=水平, height=垂直) —— 写成 (top, 0) 会去改**左右**
            #    边距（实测返回 width=top、height=0），垂直纹丝不动。
            ed.setTextContainerInset_((0.0, top))
        except Exception:                                 # noqa: BLE001
            pass

    def _release_focus(self):
        """主动把 key window 交还出去。

        ⚠️ 为什么每次交互都要调: override canBecomeKeyWindow=True 之后, AppKit
        不再查询 needsPanelToBecomeKey —— 点面板任何地方(包括顶栏按钮)都可能让
        面板成为 key window, 于是**用户在自己 app 里按的键会被面板吃掉**
        (改之前面板永远不会 key, 所以这条回归是本次改动引入的)。
        "用户没在打字"的一切交互结束后都必须退让。
        """
        # ⚠️ 两个调用**分开** try: 合在一起时 makeFirstResponder_ 抛错会连
        # resignKeyWindow 一起跳过 —— 面板留在 key 状态, 而不变量下一帧再调一次,
        # 变成无界重试(实测模拟: 400 帧调 400 次仍未释放)。
        try:
            self._panel.makeFirstResponder_(None)
        except Exception:                     # noqa: BLE001
            pass
        try:
            self._panel.resignKeyWindow()
        except Exception:                     # noqa: BLE001
            pass

    def _submit_input(self):
        """回车: 取文字 -> 清空 -> **重新装上 field editor**(连续输入), 交出去。

        ⚠️ 这里刻意**不**调 _release_focus()。连续输入(Phase 3)要求提交后能接着打
        下一问, 而每次追问都要重新点一次输入框是实测确认的现状。

        ⚠️ 代价: 它与 pump() 里那条"键盘不自留"不变量正面冲突 —— 那条的判据是
        `isKeyWindow() and not _is_editing()`, 输入框一旦保持焦点, `_is_editing()`
        恒为真, 不变量就再也不触发, 面板可以无限期保持 key window, 于是"点面板空白
        处之后别的 app 按键被吞"那个 Phase 1 修过的 bug 有复活的口子。
        取舍(作者定案): 提交动作本身就是"我正在跟这个框交互"的强信号, 此刻让出
        焦点是错的 —— 所以让不变量在编辑态下显式让位, 靠三条护栏兜住:
          ① 进编辑态的**唯一**入口是用户真的点输入框: show() 显式清过一次
             (见 show()), 顶栏按钮与术语行点击都会 _release_focus;
          ② Esc(_cancel_input) 是显式的"我打完了"出口, 仍然让出 key;
          ③ 切到别的 app 会自然夺走 key(面板是 NonactivatingPanel, 从不激活 app)。
        仍未验证(自动化测不了): 连续问 3 轮后切到浏览器按方向键/空格是否正常。
        若被吞 -> 退回"提交后让出焦点"的旧行为, 或改成"答案流结束后再让出"。"""
        text = (self._input.stringValue() or "").strip()
        self._input.setStringValue_("")
        import hidden_switch
        said = hidden_switch.handle(text) if text else None
        if said is not None:                  # 暗号：不当问题发出去，状态写回一行
            self.notice(said, warn=False)
        elif text:
            self._note("submit")
            self._on_submit(text)
        # 放在回调**之后**: 回调抛错也不能把焦点丢掉(否则下一问又要重新点一次)。
        try:
            self._panel.makeFirstResponder_(self._input)
        except Exception:                     # noqa: BLE001
            pass

    def _cancel_input(self):
        """Esc: 清空 + 交还焦点 —— 连续输入的唯一显式出口。"""
        self._input.setStringValue_("")
        self._release_focus()

    def _place_tv(self) -> None:
        """转录区的 frame（底边上让 `_lift`）+「↓ N 句新的」。卡片开着时由 `_card_relayout` 摆。"""
        if not self._card_kind:
            lift = float(self._lift)
            self._tv.set_frame(self._scroll_y + lift, max(self._row_h, self._scroll_h - lift))
        self._sync_newline_pill()

    def _lift_target(self) -> float:
        return INPUT_LIFT if (LAYOUT_D and getattr(self, "_bar_shown", True)) else 0.0

    def _lift_tick(self, now: float) -> bool:
        """pump 每帧：输入框淡入 → 字幕底边上让 `INPUT_LIFT`；淡出 → 落回去。返回是否还在动。

        ⭐ Owen 10-19：输入框不许盖住最新一句 —— 它出来时字幕整体往上让，而不是压在字幕上。
        时长同输入框的淡变（`motion.STATE_S` / `EXIT_S`），减弱动态效果时一步到位。
        """
        to = self._lift_target()
        a = self._lift_anim
        if a is None or a[2] != to:
            if abs(self._lift - to) < 0.01:
                self._lift_anim = None
                return False
            a = self._lift_anim = (now, float(self._lift), to)
        t0, frm, to = a
        dur = motion.STATE_S if to > frm else motion.EXIT_S
        p = 1.0 if (motion.reduce_motion() or dur <= 0) else min(1.0, (now - t0) / dur)
        e = 1.0 - (1.0 - p) ** 3                        # ease-out
        v = frm + (to - frm) * e
        if abs(v - self._lift) >= 0.25 or p >= 1.0:
            self._lift = to if p >= 1.0 else v
            self._place_tv()
        if p >= 1.0:
            self._lift_anim = None
            return False
        return True

    def _place_header_text(self) -> None:
        """顶栏左边那段文字：「在听」小点 + 章节条 +（D 布局）术语行。

        按钮由 `_layout` 摆（`_hdr_left` = 最左按钮左边缘）；这里只摆文字 —— 术语换内容时
        `_render` 也调它（术语宽度变了，章节条要跟着让）。
        """
        from AppKit import NSMakeRect
        pad = PAD
        left = getattr(self, "_hdr_left", self._width - pad)
        avail = left - pad
        _ctext = self._chapter_bar_text()
        # 三个条件**全**满足才显示；否则标签和点击区**一起**隐藏（计划 §9.8）。
        # 「在听」小点占顶栏最左, 章节条往右让出 EAR_D + EAR_GAP
        _ear_y = float(math.floor(self._height - 28 + (24 - EAR_D) / 2))
        self._ear.setFrame_(NSMakeRect(pad, _ear_y, EAR_D, EAR_D))
        _cx = pad + EAR_D + EAR_GAP
        avail -= EAR_D + EAR_GAP
        # ⭐ 3.11 D：术语行住在顶栏**右边**（紧贴最左按钮），章节条让出它的宽度。
        #    术语最多占一半；没有术语时章节条照旧占满。
        _gw = 0.0
        if LAYOUT_D:
            _gtext = self._label_cache.get("gloss") or ""
            if _gtext:
                try:
                    _gw = float(math.ceil(self._gloss_lbl.attributedStringValue().size().width)) + 6.0
                except Exception:                         # noqa: BLE001
                    _gw = avail * 0.5
                # 上限：章节条要多宽就留多宽（至少给它一半），剩下的都给术语
                _cap = avail * 0.5
                try:
                    from AppKit import NSFontAttributeName, NSString
                    _cfit = float(NSString.stringWithString_(_ctext).sizeWithAttributes_(
                        {NSFontAttributeName: self._chapter_lbl.font()}).width) + 8.0
                    _cap = max(_cap, avail - _cfit - 8.0)
                except Exception:                         # noqa: BLE001
                    pass
                _gw = min(_gw, float(math.floor(_cap)))
            _glh = float(math.ceil(self._gloss_lbl.font().ascender()
                                   - self._gloss_lbl.font().descender()
                                   + self._gloss_lbl.font().leading()))
            _gy = float(math.floor(self._height - 28 + (24 - _glh) / 2))
            _pp = GLOSS_PILL_PAD if _gw else 0.0          # 胶囊左右内边距（没术语时不占）
            _gx = float(math.floor(left - _gw - _pp - 4.0)) if _gw else float(math.floor(left))
            self._gloss_lbl.setFrame_(NSMakeRect(_gx, _gy, _gw, _glh))
            # 胶囊 = 点击区（同一组数）：标签量宽时多给的 6pt 余量不算进胶囊右侧内边距
            _pw = _gw + 2 * _pp - 6.0 if _gw else 0.0
            _pill = getattr(self, "_gloss_pill", None)
            if _pill is not None:
                _pill.setHidden_(not _gw)
                if _gw:
                    _pill.setFrame_(NSMakeRect(_gx - _pp, float(math.floor(self._height - 28 + (24 - GLOSS_PILL_H) / 2)),
                                               _pw, GLOSS_PILL_H))
            self._gloss_hit.setFrame_(((_gx - _pp, self._height - 28), (_pw, 24)))
            avail -= _gw + (8.0 + 2 * _pp + 4.0 if _gw else 0.0)
        _cshow = (bool(_ctext) and avail >= CHAPTER_MIN_W
                  and not lang_gate.no_llm(self._trans_mode))
        if self._chapter_lbl is not None:
            self._chapter_lbl.setHidden_(not _cshow)
        if self._chapter_hit is not None:
            self._chapter_hit.setHidden_(not _cshow)
        _icon = getattr(self, "_split_icon", None)
        if _icon is not None:
            _icon.setHidden_(not _cshow)
        _hit_x = _cx
        if _cshow and _icon is not None:
            _iw = CHAPTER_ICON_PT + 2.0
            _icon.setFrame_(NSMakeRect(_cx, float(math.floor(self._height - 28 + (24 - _iw) / 2)), _iw, _iw))
            if self._split_icon_on is not self._split_on:
                self._split_icon_on = self._split_on
                try:
                    _icon.setContentTintColor_(self._NSColor.whiteColor().colorWithAlphaComponent_(
                        uitokens.TEXT if self._split_on else uitokens.TEXT_2))
                except Exception:                         # noqa: BLE001
                    pass
            _cx += _iw + CHAPTER_ICON_GAP
            avail -= _iw + CHAPTER_ICON_GAP
        if _cshow:
            # ⚠️ **宽度必须 `floor`** —— 可用宽度是「从右边缘逐个减 `sizeToFit()` 出来的
            #    按钮宽」累减得到的，**几乎必然是小数**；不取整会让标签和点击区落在
            #    **半像素**上 → 文字发虚（`RESEARCH-macos-aesthetic.md §7` 的指纹表）。
            #    ⚠️ 取整之后标签与点击区**用同一个数**（同框），别各算各的。
            _shown = CHAPTER_LEAD.strip() if self._split_on else _ctext   # 右栏开着：标题在右栏里了，只留功能名
            if self._chapter_lbl.stringValue() != _shown:
                motion.fade_swap(self._chapter_lbl)      # 新章节换标题：淡换，不跳（2026-10-14）
                self._chapter_lbl.setStringValue_(_shown)
            # 上色按（字, 右栏开没开）缓存：占位「实时总结」开 / 关右栏时字不变、颜色要变
            if getattr(self, "_chapter_attr_key", None) != (_shown, self._split_on):
                self._chapter_attr_key = (_shown, self._split_on)
                self._chapter_attr(_shown)
            # ⚠️ 标签 / 点击区只占**文字实际宽度**（11-17 Owen：点顶栏空白处也弹出总结 —— 范围太大）。
            try:
                _fit = float(math.ceil(self._chapter_lbl.attributedStringValue().size().width)) + 4.0
            except Exception:                             # noqa: BLE001
                _fit = avail
            _cw = float(math.floor(min(avail, _fit)))
            # ⚠️ 标签**不能**和按钮一样给 24 高的框: NSTextField 把文字**贴顶**画,
            #    NSButton 把标题**竖直居中** —— 同一个 24 高的行里, 12pt 的章节字
            #    会比右边按钮字高出 5pt(2026-10-13 拍图量墨迹中心: 35.25 vs 40.25pt)。
            #    框高取这个字号的一行高、在行里居中, 两边就落在同一条中线上。
            _lh = float(math.ceil(self._chapter_lbl.font().ascender()
                                  - self._chapter_lbl.font().descender()
                                  + self._chapter_lbl.font().leading()))
            # floor 而非 round: 奇数余量时往下取那半点 —— 量过, round 仍比按钮高 1pt。
            _ly = float(math.floor(self._height - 28 + (24 - _lh) / 2))
            self._chapter_lbl.setFrame_(NSMakeRect(_cx, _ly, _cw, _lh))
            self._chapter_hit.setFrame_(((_hit_x, self._height - 28), (_cx - _hit_x + _cw, 24)))

    def _chapter_attr(self, text: str) -> None:
        """章节条上色：开头的功能名暗一档（`TEXT_3`）、标题亮一档（`TEXT_2`）；右栏开着时功能名全亮。
        ⚠️ `stringValue()` 不变（判据 / 缓存都读它）—— 这里只换成同字的富文本。"""
        try:
            from AppKit import (NSAttributedString, NSFontAttributeName, NSForegroundColorAttributeName,
                                NSMutableAttributedString, NSMutableParagraphStyle,
                                NSParagraphStyleAttributeName, NSShadowAttributeName)
            W = self._NSColor.whiteColor()
            ps = NSMutableParagraphStyle.alloc().init()
            ps.setLineBreakMode_(self._trunc)
            base = {NSFontAttributeName: self._chapter_lbl.font(), NSParagraphStyleAttributeName: ps,
                    NSShadowAttributeName: self._shadow}
            lead = CHAPTER_LEAD.strip()
            if self._split_on:
                parts = [(text, uitokens.TEXT)]
            elif text.startswith(CHAPTER_LEAD):
                parts = [(CHAPTER_LEAD, uitokens.TEXT_3), (text[len(CHAPTER_LEAD):], uitokens.TEXT_2)]
            elif lead in text:                            # 占位「实时总结」：功能名亮一档
                i = text.index(lead) + len(lead)
                parts = [(text[:i], uitokens.TEXT_2), (text[i:], uitokens.TEXT_3)]
            else:
                parts = [(text, uitokens.TEXT_2)]
            out = NSMutableAttributedString.alloc().init()
            for seg, a in parts:
                if seg:
                    out.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
                        seg, {**base, NSForegroundColorAttributeName: W.colorWithAlphaComponent_(a)}))
            self._chapter_lbl.setAttributedStringValue_(out)
        except Exception:                                 # noqa: BLE001
            pass

    # ---- 展开 / 收回 ----
    def _gloss_h(self) -> float:
        """💡 解析高度: 收回态一行(尾部省略), 展开态最多四行铺满完整解析
        (锁定决策)。草稿两行不随模式变化, 所以固定区增量就是这两者之差。"""
        return GLOSS_H if self._collapsed else GLOSS_H_BIG

    def _pinned_h(self) -> float:
        return _pinned(self._gloss_h())

    def _expanded_scroll_h(self) -> float:
        """展开态: **面板总高** = 屏可见高的 60%(锁定决策), 转录区 = 总高 - 固定区。
        固定区要用展开态的 💡 行高(三行), 否则总高会超。留 20px 上下余量以便裁剪。

        ⚠️ 构造期调用时面板可能还没 orderFront, screen() 会是 None —— 那时退到
        主屏, **不要**退到某个写死的高度: 这个返回值还决定了滚动池大小 K
        (K = ceil(h/row_h)+2), 猜小了会在展开后露出空白行。"""
        from AppKit import NSScreen
        if self._expanded_h_user is not None:
            # 用户自己拖过展开态高度, 听他的 —— 但**地板仍然要过**: 否则在展开态把
            # 高度拖小之后, 按「展开」会让窗口比收回态还矮, 按钮语义直接反了。
            # (实测: 展开 518 -> 展开态拖到 292 -> 收回 362 -> 再展开只有 292。)
            return max(self._expanded_h_user, self._collapsed_scroll_h + self._row_h)
        scr = self._panel.screen() or NSScreen.mainScreen()
        vis_h = scr.visibleFrame().size.height if scr else 900.0
        total = min(0.60 * vis_h, vis_h - 40)
        # ⚠️ 展开必须**至少多露出一行**。用户把收回态拖得比"屏高 60%"还高时,
        # 光按屏高算会让展开态比收回态还矮 -> 按「展开」什么都不发生, 按钮像坏的。
        # (回归测试 R7 就是这么抓到的: 残留尺寸 521 时 assertGreater 失败。)
        return max(2 * self._row_h,
                   self._collapsed_scroll_h + self._row_h,
                   total - BOTTOM_PAD - _pinned(GLOSS_H_BIG) - 8 - HEADER_H)

    def _apply_mode(self, collapsed: bool):
        """切换收起/展开。面板原点在左下、向上长高, 所以**顶边保持不动**,
        否则顶栏按钮会跟着跳。

        ⚠️ 顶栏的「展开」按钮已删, 所以现在**只有答案接管会调它**
        (答案出现时展开、退出接管时还原)。保留它是因为那条路径仍需要这个能力。
        """
        from AppKit import NSScreen
        self._collapsed = collapsed
        # 展开高度现场重算, 不用 __init__ 里那个 —— 那时面板可能还没落到目标屏幕,
        # _expanded_scroll_h 会退化到 900px 兜底值, 复用就会算出错的总高。
        self._expanded_h = self._expanded_scroll_h()
        self._scroll_h = self._collapsed_scroll_h if collapsed else self._expanded_h
        self._pinned = self._pinned_h()
        new_h = BOTTOM_PAD + self._pinned + 8 + HEADER_H + self._scroll_h
        self._height = new_h
        self._tv.set_collapsed(collapsed)

        f = self._panel.frame()
        top = f.origin.y + f.size.height
        oy = top - new_h
        # ⚠️ screen() 可能为 None(面板还没 orderFront)。答案出现时的自动展开是在
        # 这个前提下也会走到这条路径的, 直接 .visibleFrame() 会 AttributeError 并把
        # 整个按钮回调打死 —— 取不到屏幕就不夹取, 只保持顶边不动。
        scr = self._panel.screen() or NSScreen.mainScreen()
        if scr is not None:
            vis = scr.visibleFrame()
            oy = max(vis.origin.y + 20,
                     min(oy, vis.origin.y + vis.size.height - new_h - 20))
        # ⚠️ 置标志再改 frame，最后**必须**在 finally 里复位：AppKit 会在
        # setFrame_display_ **内部同步**回调 windowDidResize → _sync_panel_size。
        # 那一刻下面那句缓存回写还没执行，缓存还是旧尺寸 —— 没有这个标志的话，
        # _sync_panel_size 会把我们自己展开误判成用户拖了窗口。
        self._programmatic_resize = True
        try:
            self._panel.setFrame_display_(
                ((f.origin.x, oy), (self._width + self._pane_w, new_h)), True)
        finally:
            self._programmatic_resize = False
        # ⚠️ 必须回写轮询缓存: 这是**我们自己**改的 frame, 不是用户拖的。
        # 不回写的话下一轮 pump 的 _sync_panel_size 会把它当成用户缩放,
        # 于是展开时那个屏高 60% 的高度会被记成"用户拖出来的展开态高度"。
        # ⚠️ 要读**真实 frame** 而不是我们算的 new_h: AppKit 可能按
        # contentMinSize / resizeIncrements 微调落地高度, 记成 new_h 就会留下
        # 一个对不上的缓存值, 下一轮 sync 又把它当成用户拖拽(踩过: 跑一次
        # 回归测试就往仓库落一个 .window)。
        _fa = self._panel.frame()
        self._last_panel_size = (_fa.size.width, _fa.size.height)
        self._layout()

    # ---- 用户缩放 ----
    def _load_window_state(self) -> None:
        """读回上次的窗口尺寸。fail-soft: 读不到/格式坏就用默认, 绝不抛。"""
        try:
            raw = WINDOW_STATE_FILE.read_text(encoding="utf-8").strip().lower()
            w_s, h_s = raw.split("x")
            w, h = float(w_s), float(h_s)
        except Exception:                     # noqa: BLE001
            return
        # 换过屏幕、手改坏了、或存了个荒唐值 -> 退回默认, 别把面板放到屏外
        if not (MIN_WIDTH <= w <= 8000.0 and self._min_height() <= h <= 8000.0):
            return
        # ⚠️ 还要按**当前屏幕**夹一次: 在外接大屏上调好的尺寸, 拔掉显示器后再启动
        # 会让面板出屏。实测 `.window=900x4000` 时上下都出屏, **顶栏的展开/退出按钮
        # 点不到 = 退不出程序**。这里只夹尺寸, 原点由 _move_to_corner 负责。
        from AppKit import NSScreen
        scr = NSScreen.mainScreen()
        if scr is not None:
            vis = scr.visibleFrame()
            w = min(w, max(MIN_WIDTH, vis.size.width - 40.0))
            h = min(h, max(self._min_height(), vis.size.height - 40.0))
        self._width, self._height = w, h
        self._collapsed_scroll_h = max(
            ROW_H, h - BOTTOM_PAD - PINNED_H - 8 - HEADER_H)

    def _save_window_state(self) -> None:
        # 尺寸 == 默认时没什么可记的 —— 直接不写文件。
        # ⚠️ 这一条也是**测试隔离**的关键: 回归测试里 R8(答案接管)会改面板尺寸,
        # 于是 `_user_resized` 被置真、close() 就往仓库落一个 `.window`。跑一次测试
        # 落一个文件, 而且残留值会改变下一次运行的行为。
        # ⚠️ 比的是**要写出去的值**(收回态高度), 不是 self._height ——
        # self._height 在答案接管时是展开态的高度(实测 518), 拿它比永远不等,
        # 守卫形同虚设。踩过。
        if (abs(self._width - WIDTH) < 0.5
                and abs(BASE_H + self._collapsed_scroll_h - HEIGHT) < 0.5):
            # ⚠️⚠️ **回到默认值时要把残留的状态文件删掉，不能只是不写。**
            #    「不写」只在**从来没写过**时才等价于「记住默认」：用户上一轮拖成 900、
            #    这一轮又拖回默认 660，文件里还留着 900 → 下次启动 `_load_window_state`
            #    又把它读回来 —— 用户**最后一次选择**被静默丢弃（2026-09-28 审查指出）。
            try:
                WINDOW_STATE_FILE.unlink(missing_ok=True)
            except OSError:                    # noqa: BLE001
                pass
            return
        try:
            # 存**收回态**的高度, 不是 self._height: 收回态占 99% 使用时间, 是用户
            # 平时看到的样子。存 self._height 的话, 在展开态退出 -> 下次启动的
            # 收回态会莫名其妙变很高(踩过: 存下来是 620x521 而不是 620x292)。
            WINDOW_STATE_FILE.write_text(
                f"{self._width:.0f}x{BASE_H + self._collapsed_scroll_h:.0f}\n",
                encoding="utf-8")
        except Exception:                     # noqa: BLE001
            pass

    def _min_height(self) -> float:
        """最小高度 = 固定区 + MIN_ROWS 行。行高随宽度变, 所以它必须现算。"""
        return BASE_H + self._row_h * MIN_ROWS

    def _apply_row_metrics(self, width: float) -> None:
        """按当前宽度算行尺寸并推给转录区(窄窗中文要更多行才不吞字)。"""
        lines = _lines_for_width(width)
        # 答案 / 纲要接管时照旧给小字那格留位（它们有「EN：」小字行）
        solo = (getattr(self, "_trans_mode", "both") != "both"
                and getattr(self, "_tv_mode", "cap") == "cap")
        zh_h, row_h = _zh_h_for(lines), _row_h_for(lines, solo)
        if abs(row_h - self._row_h) < 0.5:
            return
        self._row_h, self._zh_h = row_h, zh_h
        self._tv.set_row_metrics(zh_h, lines, ROW_EN_H_SOLO if solo else ROW_EN_H)
        # 行高变了 -> 最小高度也变了, 得同步给窗口, 否则缩不到新下限
        try:
            self._panel.setContentMinSize_((MIN_WIDTH + getattr(self, "_pane_w", 0.0), self._min_height()))
        except Exception:                     # noqa: BLE001
            pass

    def _hide_traffic_lights(self) -> None:
        """转发到 `panel.hide_traffic_lights` —— 实现在配方那边（**唯一定义点**）。

        保留这个方法名是因为 `show()` 里也要再调一次（红绿灯的**位置**会在 resize
        后自己复位，社区实证）。为什么用 setHidden_ 而不是 removeFromSuperview、
        为什么循环写 0..7 —— 全在 `panel.hide_traffic_lights` 的 docstring 里。
        """
        panel.hide_traffic_lights(self._panel)

    # ---- 窗口级鼠标分派(移动 + 缩放, 含四角) ----
    def _zone_(self, lx: float, ly: float, w: float, h: float):
        """点 (lx,ly)(面板内坐标, y 向上) 落在哪个缩放区; 不在最外一圈则 None。"""
        e = EDGE_BAND
        left, right = lx < e, lx > w - e
        bottom, top = ly < e, ly > h - e
        if top and left:
            return "tl"
        if top and right:
            return "tr"
        if bottom and left:
            return "bl"
        if bottom and right:
            return "br"
        if left:
            return "l"
        if right:
            return "r"
        if top:
            return "t"
        if bottom:
            return "b"
        return None

    def _resized_frame(self, zone: str, start, dx: float, dy: float):
        """按 zone 决定哪条边跟手, **对边固定** —— 与正常窗口一致。

        `start` 是 mouseDown 时的 frame; `dx/dy` 是 AppKit 屏幕坐标增量(y 向上)。
        """
        from AppKit import NSScreen
        sx, sy = start.origin.x, start.origin.y
        sw, sh = start.size.width, start.size.height
        right, top = sx + sw, sy + sh
        # 右栏开着时最小宽 = 字幕栏最小宽 + 右栏（这里是自己 setFrame，AppKit 的 contentMinSize 管不到）
        w = max(MIN_WIDTH + getattr(self, "_pane_w", 0.0),
                sw + dx if "r" in zone else (sw - dx if "l" in zone else sw))
        h = sh + dy if "t" in zone else (sh - dy if "b" in zone else sh)
        h = max(self._min_height(), h)
        x = right - w if "l" in zone else sx
        y = sy if "t" in zone else top - h
        scr = self._panel.screen() or NSScreen.mainScreen()
        if scr is not None:
            vis = scr.visibleFrame()
            x = max(vis.origin.x, min(x, vis.origin.x + vis.size.width - w))
            y = max(vis.origin.y, min(y, vis.origin.y + vis.size.height - h))
        return ((x, y), (w, h))

    def _track_loop(self, zone, start, mouse0) -> None:
        """**嵌套事件循环**: 自己抽拖拽事件, 不依赖主循环。

        ⚠️ 这是本功能的关键(2026-09-24 实测): 原生拖边缘缩放时 AppKit 进入它自己的
        事件跟踪循环, **我们的主循环被卡住 1239.8ms**(实测: 空闲期 pump 最大间隔
        9.6ms, 拖拽期 1239.8ms)。所以"在 pump 里轮询尺寸再重排"这条路**根本跑不到**
        —— 窗口框在动、内容冻着, 松手才跳一下。手感就是作者说的"卡顿不够丝滑"。
        嵌套循环跑在 `NSEventTrackingRunLoopMode` 里, 事件立刻到手, 每一步都**同步**
        重排 -> 真正跟手。这也是 Cocoa 社区做自定义窗口缩放的经典手法。

        ⚠️ mask 必须**同时**含 LeftMouseDragged 与 LeftMouseUp: 只匹配前者的话
        松手后循环会一直转下去(表现为"手松了还在缩")。
        """
        from AppKit import (NSLeftMouseDraggedMask, NSLeftMouseUpMask,
                            NSEventTrackingRunLoopMode, NSDate, NSEvent,
                            NSEventTypeLeftMouseUp)
        win = self._panel
        mask = NSLeftMouseDraggedMask | NSLeftMouseUpMask
        while True:
            e = win.nextEventMatchingMask_untilDate_inMode_dequeue_(
                mask, NSDate.dateWithTimeIntervalSinceNow_(TRACK_TIMEOUT_S),
                NSEventTrackingRunLoopMode, True)
            if e is None:
                # ⚠️⚠️ **超时兜底**（2026-09-28 审查指出）：原来是 `NSDate.distantFuture()`
                #     —— 无上限等待，`e is None` 那条分支**永远不会命中**，唯一出口是
                #    真的收到 LeftMouseUp。而这个循环跑在**主线程**上：
                #     只要那一下 mouseUp 没送到本窗口（拖拽中途弹了系统/别的 App 的模态框、
                #     ⌘-Tab 切走、或被另一个跟踪循环吃掉），主循环就**永久卡死** ——
                #     字幕停摆，且与 `close()` 注释里担心的「退不出程序」是同一类后果。
                #     本仓库在探针里踩过同一个形状（`cl_resize_probe.py`）。
                #    ⭐ 判据用「左键还按着吗」而不是计时：`pressedMouseButtons()` 的
                #      bit0 就是左键。真拖拽时它一直置位 → 继续等；松了却没收到事件
                #      → 收工走人。（1 秒只在**没有事件**时才会走到，跟手感无关。）
                if not (NSEvent.pressedMouseButtons() & 1):
                    break
                continue
            if e.type() == NSEventTypeLeftMouseUp:
                break
            mx, my = _xy(NSEvent.mouseLocation())
            dx, dy = mx - mouse0[0], my - mouse0[1]
            # 只有 "resize" 一种模式(移动由 AppKit 的 movableByWindowBackground
            # 自己处理, 不走这里)。原先还有个 "move" 分支, 全仓无调用点, 已删。
            new = self._resized_frame(zone, start, dx, dy)
            win.setFrame_display_(new, True)
            self._sync_panel_size()            # 每一步同步重排 -> 丝滑

    def _on_drag_layer_mousedown(self, event) -> bool:
        """拖拽层收到 mouseDown: 在**最外一圈(含四角)**就自己跑嵌套循环缩放,
        否则返回 False 让调用方走 AppKit 原生的 performWindowDragWithEvent_(移动)。

        ⚠️ 四角必须自己来: AppKit 对无边框窗口**只给四条边注册缩放区, 四角没有**
        (实测: 四角有缩放光标, 但拖拽完全无反应)。
        """
        from AppKit import NSEvent
        f = self._panel.frame()
        mx, my = _xy(NSEvent.mouseLocation())
        zone = self._zone_(mx - f.origin.x, my - f.origin.y,
                           f.size.width, f.size.height)
        if not zone:
            return False
        self._track_loop(zone, f, (mx, my))
        return True

    def _sync_panel_size(self) -> None:
        """轮询面板实际尺寸; 用户拖过就把布局跟上。

        兼顾两条路径：
        · **轮询**（每帧比两个浮点，近乎免费）—— 覆盖非拖拽期间的变化；
        · **windowDidResize 委托** —— 原生缩放期间 AppKit 在自己的跟踪循环里回调它，
          而那时轮询**根本跑不到**（实测 pump 相邻两次调用间隔 1239.8ms）。
          委托是 live resize 唯一的正规钩子。

        ⚠️ 委托会在 `setFrame_display_` **内部同步**回调进来，所以调用方若是在
        程序性改尺寸，必须先置 `_programmatic_resize`（见 _apply_mode）。

        ⚠️ 宽度变化会**连带改行高**(窄窗中文要更多行才不吞字, 见 _apply_row_metrics)。
        回收池依赖的不变量是"所有行**等高**", 不是"行高 == 70" —— 换一组统一尺寸
        是安全的, 池的容量会跟着重算。
        """
        try:
            f = self._panel.frame()
        except Exception:                     # noqa: BLE001
            return
        size = (f.size.width, f.size.height)
        if size == self._last_panel_size:
            return
        old_w = self._width                   # ⚠️ 必须在覆盖 _width **之前**取
        self._last_panel_size = size
        self._width, self._height = max(MIN_WIDTH, size[0] - getattr(self, "_pane_w", 0.0)), size[1]
        scroll_h = max(self._row_h, self._height - BOTTOM_PAD - self._pinned - 8 - HEADER_H)
        self._scroll_h = scroll_h
        # ⚠️ 只有**用户拖出来的**尺寸才值得记。没有这个守卫的话，光是构造 + close()
        # 就会往仓库里写 .window —— 跑一次回归测试就落一个文件，而且残留值会改变
        # 下一次运行的行为（测试结果依赖上次留下的状态）。**这个坑踩过两次。**
        #
        # `_programmatic_resize` 这一层是第三次：前两次修补（下面那句缓存回写、
        # 以及 _save_window_state 改成比"要写出去的值"）只堵住了**轮询**路径。
        # 后来为 live resize 加了 windowDidResize 委托，它会**同步**回调进本函数 ——
        # 于是我们自己展开面板（答案接管 / 收起展开）时，这里又把用户调好的高度
        # 顶掉成接管态的高度，并让 .window 被写出去。（2026-09-24 OCR 分块审计发现）
        if not self._programmatic_resize:
            self._user_resized = True
            # 回写给他**当前所在的那个态**：收回态调好的高度不该按一次「展开」就消失。
            if self._collapsed:
                self._collapsed_scroll_h = scroll_h
            else:
                self._expanded_h_user = scroll_h
        # 宽度变了 -> 先按新宽度定行尺寸(窄窗中文要更多行), 再推宽度、重折答案。
        # 顺序要紧: 行高决定槽位容量, 槽位容量又决定答案行够不够放。
        if abs(self._width - old_w) > 0.5:
            self._apply_row_metrics(self._width)
        self._tv.set_width(self._width)
        # 宽度变了 -> 答案行必须**重折**: `_answer_rows` 是按折行**当时的宽度**实测
        # 出来的, 宽度一变就是陈的。窗口缩窄后每行需要更多行, 超过槽位容量
        # (ROW_ZH_H) 的部分会被 AppKit **静默截断**(不留省略号)。
        # ⚠️ MIN_WIDTH 只保护**字幕**(字幕每次按新宽度重渲), **不保护答案**(答案是
        # 缓存值) —— 这是 2026-09-24 代码审计抓出来的漏网路径。
        if abs(self._width - old_w) > 0.5:
            self._answer_refold()
        # ---- 课堂纲要：同一处、同一个理由（计划 §9.7）----
        # ⚠️ `_outline_snapshot` 同样是**按折行当时的宽度**实测出来的**缓存值** ——
        #    宽度一变就是陈的，超过槽位的部分会被 AppKit **静默截断**（不留省略号）。
        #    理由逐字同上：`MIN_WIDTH` 保护的是**字幕**（每次按新宽度重渲），
        #    **不保护这些缓存行**。
        # ⚠️ 插在这儿是因为 `_answer_refold()` 的调用点**就这一处**，
        #    两者本来就是同一件事（宽度变了 → 缓存的行要重折）。
        if self._outline_on and abs(self._width - old_w) > 0.5:
            self._outline_snapshot = self._build_rows()
            # ⚠️ 置成 `None` **不是**"清空" —— `_render` 里那句
            #    `if self._tv_mode != "outline"` 据此判"要重新灌一次"。
            #    不置的话下一帧走 else 分支、**新快照根本不会上屏**。
            self._tv_mode = None
            self._scroll_outline_to_divider()
        self._layout()

    def _layout(self):
        from AppKit import NSMakeRect
        pad = PAD
        w = self._width - 2 * pad
        if getattr(self, "_pane", None) is not None and self._pane_w > 0:
            self._pane.set_frame(self._width, BOTTOM_PAD, self._pane_w,
                                 max(0.0, self._height - BOTTOM_PAD - 10))
        _pc = getattr(self, "_btn_pane_close", None)
        if _pc is not None:
            _pc.setHidden_(not (self._split_on and self._pane_w > 0))
            if not _pc.isHidden():
                import summary_pane as _sp
                _pcw = 40.0
                # 与右栏标题那一行（「实时总结 · N 段」）同高，右边缘对齐正文右缘
                _pc.setFrame_(NSMakeRect(self._width + self._pane_w - _sp.GUTTER - _sp.SCROLLER_ROOM - _pcw,
                                         self._height - 32, _pcw, 22))
        y = BOTTOM_PAD
        gh = self._gloss_h()
        # ⌨ 输入行钉在面板最底部。y 从这里往上走, 与 _pinned() 的加和顺序必须
        # 逐项一致(输入行 + 间隔 + 💡 + 间隔 + 草稿 + 间隔 + 草稿译文),
        # 否则面板总高与内容会错位。
        # 细线在输入框正下方 1px, 输入框占剩下的 INPUT_H - RULE_H —— 文字底部贴着
        # 细线, 细线即"基线"。两者高度之和仍等于 INPUT_H, 所以 _pinned() / BASE_H /
        # 高度重算都不用动。
        self._input_rule.setFrame_(NSMakeRect(pad, y, w, RULE_H))
        self._input.setFrame_(NSMakeRect(pad, y + RULE_H, w, INPUT_H - RULE_H))
        y += INPUT_H + INPUT_GAP
        # 💡 钉在固定区顶部: 收回态一行(尾部省略), 展开态三行铺满完整解析。
        # 文字不变, 只改 frame 高度/行数上限/换行模式 —— 一份字符串两态通用。
        # (AppKit: 要换行必须 WordWrapping; 单行才用 TruncatingTail 拿省略号。)
        if LAYOUT_D:
            # 术语行在顶栏（`_place_header_text`）：一行、尾部省略，展开态也不变高
            self._gloss_lbl.setMaximumNumberOfLines_(1)
            self._gloss_lbl.setLineBreakMode_(self._trunc)
            gh = 0.0
        else:
            self._gloss_lbl.setMaximumNumberOfLines_(1 if self._collapsed else 3)
            self._gloss_lbl.setLineBreakMode_(
                self._trunc if self._collapsed else self._wrap)
            if getattr(self, "_gloss_attr_collapsed", None) is not self._collapsed:
                self._gloss_attr_collapsed = self._collapsed
                self._gloss_attr()                     # 收起 / 展开切换：富文本的换行方式跟着换
            self._gloss_lbl.setFrame_(NSMakeRect(pad, y, w, gh))
            self._gloss_hit.setFrame_(NSMakeRect(pad, y, w, gh))     # 点击区与术语行同框
        # ⚠️ 草稿标签的 frame **只有 `_roll_into` 一个写者**(贴底 + 按实际行数收缩)。
        #    这里只算底边, 然后请它来摆 —— **别在这儿自己 setFrame_**。
        #    为什么: `_layout` 会被 `_sync_panel_size`(**pump 每帧** + live resize 的
        #    每一步)反复调用, 而 `_render_draft` 只在脏标记时跑。所以只要这里也写一次
        #    frame, 屏上有 1 行草稿时**拖动缩放面板**就会每一步把它撑回整盒高 →
        #    文字停在**顶行**, 与「贴底、1→2 行时旧行向上搬」的 roll-up 语义相反,
        #    而且会一直错到下一次草稿更新(~1s)。(2026-09-27 OCR 抓出。)
        #
        # ⭐ 竖排顺序**与定稿一致**: 双语时英文在上、中文在下(`transcript_view.EN_LINE_ON_TOP`,
        #    三条同行评审研究: 唯一能改变 L2 行注意分配的是「哪一行在上面」)。
        #    原来草稿是中文在上 —— 定稿那一下上下顺序整个翻过来, 读的位置跟着跳。
        #    ⚠️ 只英 / 原文两档没有中文草稿: 英文留在**下面那格**(紧贴术语行),
        #    否则它下面空着一格 35pt。按档位定、不按「此刻有没有中文」定 ——
        #    后者会让英文在每句中文草稿到来时上跳一次。
        base = y + gh + 4
        import transcript_view as _tvmod     # 运行时读: 想回退顺序只改那一个常量
        if self._trans_mode == "both" and not _tvmod.EN_LINE_ON_TOP:
            self._draft_box_y_en = base
            self._draft_box_y_zh = base + DRAFT_H + 4
        elif self._trans_mode == "both":
            self._draft_box_y_zh = base
            self._draft_box_y_en = base + DRAFT_ZH_H + 4
        else:
            self._draft_box_y_en = base
            self._draft_box_y_zh = base + DRAFT_H + 4
        self._render_draft()
        self._scroll_y = BOTTOM_PAD + self._pinned
        # ⭐ 「上卡下字幕」（作者 2026-10-17）：没卡时转录区就是整段；**卡片开着时**
        #    由 `_card_relayout` 摆（它才知道卡片最终多高 —— 两处都写就等于两个写点，
        #    哪天两份算术分了家，卡片底与字幕顶就会差几个像素）。
        self._place_tv()                   # 转录区 +「↓ N 句新的」（底边让出 `_lift`）
        # 顶栏: 从右边缘往左摆(列表是左->右顺序, 故 reversed)。sizeToFit 取文字
        # 实际宽度, 加内边距; 图标(⭐/✕)保底 28px 点击区 —— 它们的字形只有 15-24px,
        # 直接按字宽会给一个点不中的小目标。
        gap = 6.0
        # ⚠️ **先算总宽**：放不下时把**隐藏**按钮从这一行里去掉。
        #    顶出去。实测(2026-09-28, 宽 280 = `setContentMinSize_` 的下限, 拖得到)：
        #    `↓ 最新` 占 x=-79..-22(整块在面板外)、`❓` 被挤到 x=-16..18 **左半被切**。
        #    加这个按钮之前只切隐藏的那个；加了之后切到一个**看得见**的，那是退化。
        pairs = []
        for b in self._bar:
            # ⚠️ sizeToFit 只拿来**量**文字宽，量完立刻把 frame 还原：它会当场改写 frame
            #    （裸文字宽、矮一截），不还原的话 `_place_bar` 的过渡就从这个缩水的 frame 起跑，
            #    切档时胶囊先闪窄再长开。
            old = b.frame()
            if b is self._btn_trans:
                _chip_old = old
            b.sizeToFit()
            fit_w = b.frame().size.width
            b.setFrame_(old)
            extra = MODE_CHIP_PAD if b is self._btn_trans else 0.0
            pairs.append((b, max(fit_w + 10.0 + extra, 28.0)))
        need = sum(w + gap for _, w in pairs)
        row = pairs
        if self._width - pad - need < pad:
            row = [(b, w) for b, w in pairs if not b.isHidden()]
        x = self._width - pad
        frames = []
        for b, w in reversed(row):
            x -= w
            if b is self._btn_trans:        # 胶囊 22 高、在 24 的行里竖直居中
                frames.append((b, NSMakeRect(x, self._height - 27, w, MODE_CHIP_H)))
            else:
                frames.append((b, NSMakeRect(x, self._height - 28, w, 24)))
            x -= gap
        self._place_bar(frames, _chip_old)
        # ---- 章节条摆进**最左按钮左边的空档**（计划 §9.8）----
        # ⚠️⚠️ 算术：循环体**最后还减了一个 `gap`**，所以结束时
        #    `x` = 最左按钮的左边缘 **− gap**。→ 左边缘 = `x + gap`，
        #    可用宽度 = `(x + gap) - pad`。
        #    ⚠️ 计划 §1.3① 更正过原稿的写法：原稿是 `x - pad`，
        #       那会**多算一个 gap、少算 pad** → 章节条压到最左那个按钮上。
        self._hdr_left = x + gap           # 最左按钮的左边缘（章节条 / 术语只能摆在它左边）
        self._place_header_text()
        # 右栏开着时拖拽 / 缩放层也铺到右栏底下：否则右边缘与右上/右下角拖不动（右栏的视图仍压在它上面）
        self._drag_layer.setFrame_(((0.0, 0.0), (self._width + getattr(self, "_pane_w", 0.0), self._height)))
        self._ve.setFrame_(self._panel.contentView().bounds())
        self._scrim.setFrame_(self._ve.bounds())
        # ---- 角落小卡（一些事儿）与接管卡片 -------------------------------------
        # 小卡压在**最上面那条旧字幕**上（原型 §①：旧行正在滚走，覆盖代价最小；
        # 绝不压正在变的那两行）。它在转录区**内部**的右上角，跟着转录区的几何走。
        cw = 0.0
        icon_w = 0.0
        if self._chip_text and not self._card_kind and not self._chip_show:
            self._chip_lit()                 # 收起 → 显示：先亮起（量宽要按全标题量）
        if self._chip_text:
            try:
                self._chip_lbl.setStringValue_(self._chip_label())
                self._chip_lbl.sizeToFit()
                icon_w = (float(CARD_META_SZ) + 2.0 + 5.0) if self._chip_icon is not None else 0.0
                cw = min(float(self._chip_lbl.frame().size.width) + 18.0 + icon_w,
                         self._width - 2 * PAD)
            except Exception:                             # noqa: BLE001
                cw = 0.0
        show_chip = bool(self._chip_text) and cw > 40.0 and not self._card_kind
        self._chip_show = show_chip
        self._chip_hit.setHidden_(not show_chip)
        if self._chip_icon is not None:
            self._chip_icon.setHidden_(not show_chip)
        if not show_chip:
            self._chip_apply(0.0)            # 收起 = 淡出（alpha 到 0，不 setHidden_）
        if show_chip:
            _cx = self._width - PAD - cw
            _cy = self._scroll_y + self._scroll_h - CHIP_H - CHIP_GAP
            _ch = max(CHIP_H - 6.0, _card_line_h(self._chip_lbl.font()))
            if self._chip_icon is not None:
                _iw = float(CARD_META_SZ) + 2.0
                self._chip_icon.setFrame_(
                    ((_cx + 9.0, _cy + (CHIP_H - _iw) / 2.0), (_iw, _iw)))
            self._chip_lbl.setFrame_(
                NSMakeRect(_cx + 9.0 + icon_w, _cy + (CHIP_H - _ch) / 2.0,
                           max(10.0, cw - 18.0 - icon_w), _ch))
            self._chip_hit.setFrame_(((_cx, _cy), (cw, CHIP_H)))
        if self._card_view is not None and self._card_kind:
            # 卡片的**位置与大小都由 `_card_relayout` 写**（高度随内容，不再是整块转录区）
            self._card_relayout()

    def show(self):
        from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
        # ⚠️ 这里原来有一份**私有的** `_install_edit_menu`（缺 undo/redo）—— 2026-10-01
        #    审查 F28 确认它是**死代码**：`panel.build()` 先跑的
        #    `panel.install_edit_menu`（全 app 唯一一份、随 mainMenu 幂等）总会先生效，
        #    那份看到 mainMenu 非空就返回。已删除 —— 别再长出第二份，
        #    ⌘C/V/⌘A 走 `panel.py` 那一条（`panel.build()` 里装）。
        self._panel.orderFrontRegardless()
        self._presented = True        # 从这一刻起 occlusionState 才有意义（见 _compute_visible）
        self._presented_t = time.monotonic()
        # ⭐ 首屏必须显式同步一次：`_visible` 初值就是 True，第一次
        #    `_refresh_visibility()` 会发现「没变化」直接 return，断言永远拿不上。
        self._sync_display_awake(True)
        self._hide_traffic_lights()   # 红绿灯会自己回来(社区实证), 每次显示都再藏一遍
        # ⚠️ 必须显式清掉 first responder。实测: orderFrontRegardless 之后 AppKit 会
        # **自动**把输入框的 field editor 装成 first responder —— 于是 `_is_editing()`
        # 从启动那一刻起就恒为 True, pump 里那条"键盘不自留"不变量被**永久短路**,
        # 一次都不会触发。踩过: 三轮验证全绿, 因为都用手动 makeFirstResponder_ 驱动,
        # 没复现"启动即编辑态"这个真实状态。清掉之后, 只有用户真的点了输入框才进编辑态。
        self._release_focus()
        self._wire_visibility()

    # ---- 可见性（3.9.7 省电）----------------------------------------------------
    def _wire_visibility(self) -> None:
        """订阅「窗口可见性」的变化 —— 被**完全遮挡** / 屏幕睡眠。

        ⚠️ `NSWindowDidChangeOcclusionStateNotification` 走默认通知中心 + window 作 object；
           `NSWorkspaceScreensDidSleepNotification` / `…Wake` 必须挂在
           `NSWorkspace.notificationCenter()` 上（用默认中心会**静默收不到** ——
           与 `PLAN-roll-motion.md` §0.1 记的那条同源）。
        ⚠️ 通知**只是提前**：真正的判据在 `_refresh_visibility()`（pump 每轮现读
           `occlusionState`）—— 通知丢了、平台不同、测试里根本没装窗口，都还能工作。
        ⚠️ observer 存进 `self._vis_obs` **强引用**，否则被 GC 后静默失效。
        """
        try:
            from AppKit import (NSNotificationCenter, NSNotificationQueue,
                                NSWindowDidChangeOcclusionStateNotification,
                                NSWorkspace, NSWorkspaceScreensDidSleepNotification,
                                NSWorkspaceScreensDidWakeNotification,
                                NSWorkspaceWillSleepNotification,
                                NSWorkspaceDidWakeNotification)
        except Exception:                                 # noqa: BLE001
            return
        try:
            nc = NSNotificationCenter.defaultCenter()
            self._vis_obs.append(nc.addObserverForName_object_queue_usingBlock_(
                NSWindowDidChangeOcclusionStateNotification, self._panel, None,
                lambda _n: self._refresh_visibility()))
        except Exception:                                 # noqa: BLE001
            pass
        try:
            ws_nc = NSWorkspace.sharedWorkspace().notificationCenter()
            self._vis_obs.append(ws_nc.addObserverForName_object_queue_usingBlock_(
                NSWorkspaceScreensDidSleepNotification, None, None,
                lambda _n: self._screens_event(True, "screen_sleep")))
            self._vis_obs.append(ws_nc.addObserverForName_object_queue_usingBlock_(
                NSWorkspaceScreensDidWakeNotification, None, None,
                lambda _n: self._screens_event(False, "screen_wake")))
            # ⭐ 3.9.8 ④：**整个系统**睡眠 / 唤醒也记一笔 —— 它是"中间几十分钟没声音"
            #    最像的成因，而屏幕那条通知在合盖时**不一定**发。跟着 `events` 落进报告。
            self._vis_obs.append(ws_nc.addObserverForName_object_queue_usingBlock_(
                NSWorkspaceWillSleepNotification, None, None,
                lambda _n: self._power_event("system_sleep")))
            self._vis_obs.append(ws_nc.addObserverForName_object_queue_usingBlock_(
                NSWorkspaceDidWakeNotification, None, None,
                lambda _n: self._power_event("system_wake")))
        except Exception:                                 # noqa: BLE001
            pass

    def _screens_event(self, sleeping: bool, name: str) -> None:
        """屏幕睡眠 / 唤醒：先更新可见性（既有行为），再给采集器报一声（3.9.8 ④）。"""
        self._set_screens_sleeping(sleeping)
        self._power_event(name)

    def _power_event(self, name: str) -> None:
        """⭐ 3.9.8 ④ 睡眠 / 唤醒 → 采集器（`main` 注入的 `note_event`）。**绝不抛**。"""
        if self._on_power_event is None:
            return
        try:
            self._on_power_event(name)
        except Exception:                                 # noqa: BLE001
            pass

    def _set_screens_sleeping(self, sleeping: bool) -> None:
        self._screens_sleeping = bool(sleeping)
        if not self._screens_sleeping:
            self._presented_t = time.monotonic()      # 屏幕刚醒：occlusionState 同样是旧值
        self._refresh_visibility()

    def _compute_visible(self) -> bool:
        """此刻窗口算不算「看得见」。收起 / 屏幕睡 / 被完全遮挡 → 否。

        ⚠️ 只认 `occlusionState` 的 **Visible 位**：部分遮挡仍是 True（Apple 的语义），
           「完全被盖住」才是 False —— 那正是没有理由继续画的时刻。
        ⚠️ **窗口还没上过屏**（`show()` 之前 / 测试里直接构造）时不拿 occlusion 判：
           一个没 orderFront 过的 NSWindow 的 `occlusionState` 恒为「不可见」，
           拿它当判据会把「还没显示」误判成「用户把它藏了」→ 一帧都不画。
        ⚠️ 刚 `orderFrontRegardless` / 屏幕刚醒时 `occlusionState` 是**旧值**（要跑一轮
           run loop 才更新）→ `_presented_t` 之后那一小段里不据此降级。
        ⚠️ 判不出来时**当作看得见**（宁可多画，不许把字幕冻住）。
        """
        if self._closed or self._hidden or self._screens_sleeping:
            return False
        if not self._presented:
            return True
        try:
            from AppKit import NSWindowOcclusionStateVisible
            if self._panel.occlusionState() & NSWindowOcclusionStateVisible:
                return True
        except Exception:                                 # noqa: BLE001
            return True
        return (time.monotonic() - self._presented_t) < _OCCLUSION_SETTLE_S

    def _sync_display_awake(self, vis: bool) -> None:
        """按悬浮窗可见性持有/释放显示器断言。幂等、永不抛（`power` 自己兜底）。"""
        try:
            import power as _power
            ok = _power.set_display_awake(bool(vis))
            if vis and not ok:
                print("⚠ 显示器常亮断言没拿上（不影响录音/字幕）", flush=True)
        except Exception:                             # noqa: BLE001
            pass

    def _refresh_visibility(self) -> None:
        """现算可见性；变化时记时并处理「恢复」。pump 每轮调（通知只是提前）。"""
        vis = self._compute_visible()
        if vis == self._visible:
            return
        self._visible = vis
        self._sync_display_awake(vis)
        # ⭐ 3.9.8 ①：可见性**刚变**才回调一次（不是每轮）—— 能耗分桶就挂在这里。
        if self._on_vis is not None:
            try:
                self._on_vis(vis)
            except Exception:                         # noqa: BLE001  采集坏了不许影响渲染
                pass
        if vis:
            self._on_became_visible()
        else:
            self._hidden_t0 = time.monotonic()
            self._on_became_hidden()

    def _on_became_hidden(self) -> None:
        """刚变成看不见：不做什么 —— 渲染/tick 在 `_pump_once` 里按 `self._visible` 跳过。

        ⚠️ **不停**采音 / VAD / 定稿 / 翻译 / 落盘；停的只是「画」。
        """

    def _on_became_visible(self) -> None:
        """刚变回看得见：累积不可见时长 + **一帧画完整屏**（跳过所有积压动画，直接落位）。"""
        if self._hidden_t0 is not None:
            self._hidden_total_s += max(0.0, time.monotonic() - self._hidden_t0)
            self._hidden_t0 = None
        self._land_everything()

    @property
    def hidden_seconds(self) -> float:
        """累计不可见秒数（含**当前还没结束**的那一段）—— 收尾进测试模式 ui 块 `hidden_s`。"""
        t = self._hidden_total_s
        if self._hidden_t0 is not None:
            t += max(0.0, time.monotonic() - self._hidden_t0)
        return t

    @property
    def visible(self) -> bool:
        """窗口此刻看得见吗（`pump` 每轮现算）。

        ⚠️ 给**后台线程**读的：`main.partial_worker` 据此停草稿识别、草稿译文线程据此
           不发请求。它是一个普通 bool 的读，不加锁（GIL 下够用；只判"要不要做"）。
        """
        return bool(self._visible)

    def _land_everything(self) -> None:
        """把所有**逐帧推进**的东西直接推到终态，然后按当前 `_history` 立刻画一帧。

        隐藏期间 `drain()` 照常收数据、`_history` 照常长 —— 只是没画。恢复时
        「积压的那几秒动画」没有意义（用户没看见），所以跳过它、直接落位：
        旧写法会让最后一帧的上滚/淡出从头跑 0.28 s，屏上先演一段「历史回顾」。
        `self._no_animate` 保证这一帧里任何「起跑」判据都退回终态那一支。
        """
        self._no_animate = True
        try:
            self._tv._end_roll()          # 上滚 / 半句合并位移
            self._draft_end_fade()        # 草稿让位淡出
            self._draft_rev_normalize()   # 草稿改字淡换（属性串要收回普通串）
            self._draft_shown = False     # 别把「隐藏前那份草稿」当成本帧刚变空 → 又起跑一次淡出
            # 小卡：隐藏期间它可能已经过点 —— 直接落到此刻该在的那一档（别补播淡变）。
            self._chip_apply(chip_alpha(self._clock(), self._chip_hot_until)
                             if self._chip_show else 0.0)
            self._mark_dirty(urgent=True)  # 立刻 _render() 一帧（`_flush_if_due` 里 urgent 无条件 flush）
        finally:
            self._no_animate = False

    def wake(self) -> None:
        """叫醒主循环的等待（`pump` 里那次让步）。**跨线程安全**。

        Apple 文档（`NSApplication.postEvent(_:atStart:)`）逐字：
        `This method can also be called in subthreads. Events posted in subthreads
        bubble up in the main thread event queue.` —— 所以后台线程可以调它。

        ⚠️ **不能**用 `CFRunLoopWakeUp`：实测它**打断不了**本次这个等待写法
        （0.5 s 的 `nextEventMatchingMask_untilDate_` / `runUntilDate_` 都照样睡满），
        只有「投一个事件」能让 `nextEventMatchingMask_untilDate_` 立刻返回
        （实测 0.5 s → **0.054 s**）。判据：`tests/test_pump_idle.py`。
        """
        try:
            from AppKit import NSApp, NSEvent, NSEventTypeApplicationDefined
            app = NSApp()
            if app is None:
                return
            app.postEvent_atStart_(
                NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                    NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None,
                    WAKE_SUBTYPE, 0, 0), True)
        except Exception:                                 # noqa: BLE001
            pass

    def overflow_stats(self) -> dict:
        """只读转发 `TranscriptView.overflow_stats()`（收尾时 `main` 交给测试报告）。"""
        return self._tv.overflow_stats()

    def close(self) -> None:
        """撤掉面板与菜单栏图标。**幂等**, 可重复调用(✕ / Ctrl+C / 正常结束都会走)。

        ⚠️ 为什么必须有: 退出后 main 还要走"是否存入 Obsidian"的 `input()` 询问,
        那是**主线程上的阻塞**。旧代码从不关面板 -> 窗口留在屏上且不再刷新(主循环
        已退出, 没人再 pump), 用户看到的就是"点了 ✕ 就卡死"; 而面板是
        NSFloatingWindowLevel + CanJoinAllSpaces, 全屏 PPT 时它跟着走、终端提示
        被压在后面, 根本看不到那个提问。

        ⚠️ orderOut 之后必须**跑一轮 run loop**(distantPast)让 AppKit 把这下提交出去 ——
        紧接着就阻塞在 input() 上的话, 窗口可能还留在屏幕上(同 pump() 里那个
        "不跑 run loop 就不提交"的坑)。
        """
        if getattr(self, "_closed", False):
            return
        self._closed = True
        # ⭐ 显式释放显示器断言 —— 不依赖 orderOut 的遮挡通知是否恰好派发。
        self._sync_display_awake(False)
        # 先收一次尺寸再落盘: 用户拖完**立刻**按 ✕ 时, pump 可能还没来得及轮询到。
        self._sync_panel_size()
        if self._user_resized:
            self._save_window_state()
        try:
            self._panel.orderOut_(None)
        except Exception:                     # noqa: BLE001
            pass
        self._edge_tab_hide()
        status = getattr(self, "_status", None)
        if status is not None:
            try:
                from AppKit import NSStatusBar
                NSStatusBar.systemStatusBar().removeStatusItem_(status)
            except Exception:                 # noqa: BLE001
                pass
            self._status = None
        if _HAS_APPKIT:
            try:
                from AppKit import NSRunLoop, NSDate
                NSRunLoop.currentRunLoop().runUntilDate_(NSDate.distantPast())
            except Exception:                 # noqa: BLE001
                pass

    def add_draft(self, en: str):
        self._draft = en
        # ⭐ 课前回顾让位：教授开口了（第一条有效草稿）。⚠️ O(1) 早退（`_recap_on` 为假时
        #    一个分支就走完）—— `add_draft` 在 drain 里被高频调用，这里不许做别的。
        if self._recap_on and en and len(en.strip()) >= 2:
            self._recap_maybe_hide()
        self._mark_dirty(urgent=True)

    def draft_zh(self, zh: str):
        """草稿的即时中文译文(定稿到来前的先看版)。"""
        self._draft_zh_val = zh or ""
        self._mark_dirty(urgent=True)

    def terms(self, hits) -> None:
        """本句命中的术语 [(术语, 解析), ...]。

        **不直接显示解析**: 屏幕上只出现术语名(便宜、不抢阅读), 点一下才展开并钉住
        (见 _on_gloss_click)。`_terms` 也**不随 finalize 清空** —— 术语每 ~10 句才
        命中一次, 若跟着每句清空, 名字只活 1 句就没了, 这才是"太快消失"的真因。
        钉住的术语(_pinned_term)更不会被新命中的术语顶掉。
        """
        self._terms = list(hits or [])
        self._terms_until = self._clock() + TERM_SHOW_S
        self._mark_dirty(urgent=True)

    def _terms_tick(self, now: float) -> None:
        """pump 每帧：术语行过了 `TERM_SHOW_S` 没新命中 → 收起（钉住的、点拨占着的不动）。"""
        if self._terms and self._pinned_term is None and now >= self._terms_until:
            self._terms = []
            self._mark_dirty()

    def show_hint(self, text: str, ttl: float) -> None:
        """❓ 按下后的反馈 / 一行点拨, 占术语行 `ttl` 秒。空串 = 清掉。

        ⚠️ 主线程调用(`_lost` 与 `main.drain()`)。到期由 `pump()` 判, 这里不起定时器。"""
        self._hint = (text, time.monotonic() + ttl) if text else None
        self._mark_dirty(urgent=True)

    def _on_gloss_click(self):
        """点术语行: 未钉 -> 钉住当前术语展开解析; 已钉 -> 取消, 退回术语名列表。
        点拨在显示时, 点一下只是收起它 —— 不去切钉住的术语(那是另一件事)。"""
        if self._hint is not None:
            self._hint = None
            self._release_focus()
            self._mark_dirty(urgent=True)
            return
        self._pinned_term = None if self._pinned_term is not None \
            else (self._terms[0] if self._terms else None)
        self._release_focus()        # 点这里也会让面板变 key(见 _release_focus)
        self._mark_dirty(urgent=True)

    def _gloss_text(self) -> str:
        if self._hint is not None:               # 点拨让钉住的术语暂时让位, 到期自动回来
            return self._hint[0]
        if self._pinned_term is not None:
            t, note = self._pinned_term
            return f"{t}{GLOSS_SEP}{note}"
        if self._terms:
            return " · ".join(t for t, _ in self._terms) + GLOSS_SEP + GLOSS_OPEN
        return ""

    def _gloss_attr(self) -> None:
        """术语胶囊上色（2026-11-17 换皮，照稿 `.term`）：术语名全亮 + 半粗、解析 / 「点开解析」退一档。
        ❓ 点拨整句白（它是反馈）。⚠️ 只换富文本，`stringValue()` 与 `_label_cache["gloss"]` 不变。"""
        text = self._label_cache.get("gloss") or ""
        if not text:
            return
        try:
            from AppKit import (NSAttributedString, NSFontAttributeName, NSForegroundColorAttributeName,
                                NSMutableAttributedString, NSMutableParagraphStyle,
                                NSParagraphStyleAttributeName, NSShadowAttributeName)
            W = self._NSColor.whiteColor()
            ps = NSMutableParagraphStyle.alloc().init()
            # 老布局展开态的术语行是三行折行（`_layout`）—— 富文本的段落样式会盖掉标签自己的设置，得跟它一致
            ps.setLineBreakMode_(self._trunc if (LAYOUT_D or self._collapsed) else self._wrap)
            f = self._gloss_lbl.font()
            fb = _ui_font(f.pointSize(), 0.3)                                   # Semibold
            if self._hint is not None or GLOSS_SEP not in text:
                parts = [(text, f, uitokens.TEXT)]
            else:
                head, tail = text.split(GLOSS_SEP, 1)
                parts = [(head, fb, uitokens.TEXT), (GLOSS_SEP + tail, f,
                         uitokens.TEXT_3 if tail == GLOSS_OPEN else uitokens.TEXT_2)]
            out = NSMutableAttributedString.alloc().init()
            for seg, font, a in parts:
                out.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
                    seg, {NSFontAttributeName: font, NSParagraphStyleAttributeName: ps,
                          NSShadowAttributeName: self._shadow,
                          NSForegroundColorAttributeName: W.colorWithAlphaComponent_(a)}))
            self._gloss_lbl.setAttributedStringValue_(out)
        except Exception:                                 # noqa: BLE001
            pass

    def _final_started(self, en: str) -> None:
        """这句定稿开始上屏（`seed_en` / 第一个增量）：记时刻、定它是不是短尾巴。只定一次。"""
        if self._final_t0 is not None:
            return
        if self._recap_on:                                # 定稿开始 = 教授开口（更硬的信号）
            self._recap_maybe_hide()
        self._final_t0 = self._clock()
        self._seed_zh = self._draft_zh_val
        since = (self._final_t0 - self._last_final_t) if self._last_final_t is not None else None
        self._merge_live, self._merge_join = self._merge_decide(en, since, self._seed_zh)

    def _merge_decide(self, en: str, since, zh_guess: str) -> tuple:
        """这句并不并进上一行 →（并不并, 是不是「连着讲」那条）。停顿只用一次。

        ⭐ 3.10.1「连着讲就并成一段」：中文还没译出来，拿**这句的草稿译文**估装不装得下
           （`_seed_zh`）；定稿时 `finalize` 拿真译文再量一次，装不下就照旧开新行。
        """
        self._next_gap = None
        decided, self._draft_join = self._draft_join, None
        if not (self._tail_merge and self._log.rows):
            return False, False
        if self._live_spk != (self._log.labels[-1] if self._log.labels else ""):
            return False, False            # 换了人：不同人的话不并成一行（草稿阶段并过也拆开）
        if decided is not None:            # 草稿阶段已经定了（已经照这个上过屏）—— 不改，改了就是跳
            return decided, decided
        if caption_flow.is_tail(en, since):
            return True, False
        if self._join_on:                  # 草稿一直没上过屏：此刻按同一条规矩定
            j = self._join_decide()
            return j, j
        return False, False

    def _join_decide(self) -> bool:
        """下一句接不接在最后一行后面（3.11 端点换行）。读一次就清掉端点标记。

        另起一行 ⇐ 上一句之后 Soniox 报过句间端点（老师讲完一口气）或最后一行中文已经写满档位行数。
        ⭐ 2026-10-21：`Okay?` / `So` 这类口头禅开头，即使有端点也先并进上一行，
        避免 1 词草稿新起一行再被 final 并回去；内容词开头（如 `Now a new topic...`）
        仍按端点/写满另起一行。
        """
        ep, self._ep_since = self._ep_since, False
        if not (self._join_on and self._tail_merge and self._log.rows):
            return False
        if self._log.labels and self._log.labels[-1]:
            return False                   # 上一行是别人（说话人 B…）说的：下一句草稿另起一行
        pe, pz = self._log.rows[-1]
        # 没有中文（只英·校 / 纯转录 / 译文失败）：英文提成大字，按**英文大字**的行数判写满。
        # ⚠️ 不能拿 `zh_lines("")`（= 0 → 永远没满 → 一整段并成一行被截，10-19 只英档实测）；
        #    也不能干脆不接（每句都推一次上滚，语速快时一秒多滚一次，Owen「有点跳」）。
        n = self._tv.zh_lines(pz) if pz else self._tv.big_lines(pe)
        if n >= self._tv.lines_tier():
            return False
        if caption_flow.is_tail_start(self._draft):
            since = ((self._clock() - self._last_final_t)
                     if self._last_final_t is not None else None)
            if since is None or since <= caption_flow.GAP_S:
                return True
        return not ep

    def endpoint(self, between: bool) -> None:
        """`main`：Soniox 报了一个端点（`between` = 落在两句之间，不是一句话说到一半）。"""
        if between:
            self._ep_since = True

    def next_gap(self, gap_s) -> None:
        """`main`：下一句定稿与上一句之间的**音频停顿**（秒；Soniox 词时间戳算的）。"""
        try:
            self._next_gap = None if gap_s is None else float(gap_s)
        except (TypeError, ValueError):
            self._next_gap = None

    def set_tail_merge(self, on: bool) -> None:
        """短尾巴（"Okay?"）并进上一行：`main` 在这节课建了 Soniox 流时打开。

        ⚠️ 只给 Soniox：它逐句封口，"Okay?" 这种口头禅会单独封成一句；本地路径按 VAD 段出句，
           没有这个形状 —— 一直开着反而会把本地的短句（含一大批判据夹具）并掉。
        """
        self._tail_merge = bool(on)

    def stream_zh(self, delta: str):
        self._final_started(self._cur_en_seed or self._cur_en)
        self._streaming = True
        self._cur_zh += delta
        self._mark_dirty()

    def stream_en(self, delta: str):
        # ⚠️ **这里刻意不置 `_streaming`**（与 `stream_zh` 不对称）—— 2026-09-28 OCR
        #    审查把这一点列为「要么补上、要么写明」，我选**写明**：
        #    它现在的实际效果是「**只英·校**模式下英文答案在流时，底部草稿行仍然留在屏上」
        #    （中文流式时会立刻清空两槽 —— `_render_draft` 的 `active = not _streaming`）。
        #    ⚠️ 这是作者调过观感的地方（`both` 模式下 `stream_zh` 已经把标志置上了，
        #    所以两种模式的差别**只**出现在"只英·校"那一档），**改它等于改界面行为**：
        #    要改先跟作者确认，别由审查代劳。
        self._cur_en += delta
        self._mark_dirty()

    def seed_en(self, text: str):
        """这句定稿的 ASR 原句：模型先吐 ZH 后吐 EN，中文打字时英文行用它占位，`finalize` 换成修正版。"""
        self._cur_en_seed = text or ""
        self._final_started(self._cur_en_seed)
        self._mark_dirty()

    def hearing(self, flag: bool) -> None:
        """VAD 此刻判有人声吗(主循环每块音频调一次)。**快亮慢灭 + 保持**，只在显示状态变了时动一次。

        有人声 → 立刻亮（`motion.ATTACK_S` 淡入）；没人声 → 距最后一次人声超过 `EAR_HOLD_S`
        才灭（`motion.RELEASE_S` 慢慢退）。不做呼吸 / 随音量起伏：那是整节课不停的动画
        （WWDC13/712「消除持续动画」；3.9.4 量过逐帧重画多耗电 21%）。
        """
        now = self._clock()
        if flag:
            self._heard_at = now
            want = True
        else:
            want = self._hearing and (now - self._heard_at) <= EAR_HOLD_S
        if want == self._hearing:
            return
        self._hearing = want
        lay = self._ear.layer()
        to = EAR_ON_ALPHA if want else EAR_QUIET_ALPHA
        try:
            from Quartz import CABasicAnimation
            anim = CABasicAnimation.animationWithKeyPath_("opacity")
            # ⚠️ 起点取**正在显示**的值（presentationLayer）：灭到一半又亮时从半亮接着走，不跳
            pres = lay.presentationLayer()
            anim.setFromValue_(pres.opacity() if pres is not None else lay.opacity())
            # 「减弱动态效果」：状态含义要留（Apple Reduced Motion 评估标准）→ 缩成短溶解，不删
            rm = motion.reduce_motion()
            anim.setDuration_(min(0.1, motion.ATTACK_S) if rm
                              else (motion.ATTACK_S if want else motion.RELEASE_S))
            anim.setTimingFunction_(motion.ca_timing() if want else motion.ca_timing_inout())
            lay.addAnimation_forKey_(anim, "ear")
        except Exception:                                 # noqa: BLE001
            pass
        lay.setOpacity_(to)

    def set_live_speaker(self, label: str) -> None:
        """正在流式的这一句是谁说的（`""` = 主讲 / 没开分离；"B"、"C"… = 别人）。"""
        label = str(label or "")
        if label != self._live_spk:
            self._live_spk = label
            self._mark_dirty(urgent=True)

    def draft_over_stream(self, flag: bool):
        """`main` 判的：定稿流式期间屏上草稿是不是更新一段的（是 → 草稿栏不藏）。只在变了时重画。"""
        flag = bool(flag)
        if flag != self._draft_over:
            self._draft_over = flag
            self._mark_dirty(urgent=True)

    def finalize(self, en: str, zh: str, *, clear_draft: bool = True,
                 speaker: str = "") -> int | None:
        """`clear_draft=False`: 屏上已是**更新一段**的草稿(旧段定稿晚到), 别擦掉它。

        返回这一行的**身份号**（给跨段半句合并定位用；`fragment_merge` 的 `tail_tok` /
        `next_tok` 就是它）。没上屏（两个都空）→ `None`。
        """
        if not zh and not en:
            return None
        now = self._clock()
        if self._final_t0 is None:            # 没流式就直接定稿（只英档 / 失败兜底）：此刻判
            since = (now - self._last_final_t) if self._last_final_t is not None else None
            self._merge_live, self._merge_join = self._merge_decide(en, since, zh)
        spk = str(speaker or "")
        if self._merge_live and self._log.rows and spk != (self._log.labels[-1] if self._log.labels else ""):
            self._merge_live = False         # 换了人：另起一行（`_merge_decide` 时字母可能还没到）
        if self._merge_live and self._log.rows:
            # 短尾巴（"Okay?"）/ 连着讲的下一句接在上一行后面 —— 与流式期 `caption_rows` 的显示逐字一致
            pe, pz = self._log.rows[-1]
            tok = self._log.amend_last(f"{pe} {en}".strip(), f"{pz}{zh}")
            self._row_n += 1
        else:
            tok = self._log.append(en, zh, spk)
            self._row_n = 1
        self._live_spk = ""
        self._final_t0, self._merge_live, self._seed_zh = None, False, ""
        self._merge_join = False
        self._last_final_t = now
        self._cur_zh, self._cur_en, self._streaming = "", "", False
        self._cur_en_seed, self._draft_over = "", False
        if clear_draft:
            self._draft = ""
            self._draft_zh_val = ""
            self._draft_base_len = self._draft_zh_base_len = None    # 断点滞回一起清
        self._mark_dirty(urgent=True)
        return tok

    def replace_merge(self, tail_tok: int, next_tok: int, en: str, zh: str) -> bool:
        """跨段半句合并的落点：把尾句那一行换成合并译文、**并吞掉**下一段首句那一行。

        一次 `replace_pair` 原子改两行（按**身份**定位 —— 从触发到重翻回来之间屏上
        可能又插了别的行）。返回是否真的改了；失败（行已被别的路径改过）→ `False`，
        屏上原样、不报错。
        ⚠️ 只在**内存 `_history`** 上改：`.md` 不动（三方契约），旁路由 `writer.mark_merge` 记。
        ⚠️ 答疑 / 纲要接管期间也**照改 `_history`**：接管只换渲染源、从不碰 `_history`
        （`_clear_answer` 的"字幕不会丢"就是靠这一条），所以改的是**历史缓冲**本身，
        退出接管时自然显示合并后的那一行。手动回看（未跟随）同理 —— 同长度变短不触发上滚。
        ⭐ 少一行 + 尾句文字被换**两件事都要过渡**（`_paint` 里 `grew<0` 那支原来什么都不做：
        上面的行瞬移下来一行、尾句文字直接换 —— 已显示文字被改 = 分心, CHI 2023 N=123）。
        落点由 `TranscriptView._paint` 自己按行数对账, 这里只把"删了第几行"递过去。
        """
        if not self._log.replace_pair(tail_tok, next_tok, en, zh):
            return False
        self._tv.note_merge(self._log.last_deleted)
        self._mark_dirty(urgent=True)
        return True

    # ---- 答案接管(Phase 3) ----
    # 一条线程两个入口(「讲一下」按钮 / 输入框追问), 共用一块渲染区: 答案活跃时
    # 转录区喂**答案行**, 否则喂字幕行。为什么是接管而不是新开一块: 见模块顶部
    # GLOSS_PREFIX 那一段(真实答案比整个转录区还高, 没有别的槽位装得下)。
    def answer_delta(self, delta: str):
        """答案流式增量。

        ⚠️ **非紧急** mark_dirty(与 stream_zh 同规矩): 16ms 合并闸门本来就是给流式
        增量用的; urgent 只留给离散事件(接管开始 / answer_done / 退出接管)。"""
        if not delta:
            return
        if self._answer_finished:
            # 上一轮已经结束 -> 这是**新一轮**的第一个增量。先清掉上一轮的答案,
            # 否则两轮会粘成一段读不通的文字(实测: 4 行涨到 8 行, 直到
            # answer_done 对账才恢复)。
            # 取舍: **一轮显示一轮的答案**。追问本身就说明上一轮已经看过 ——
            # 继续堆在屏上只会把两轮混起来。完整线程仍然全部落进 Obsidian
            # 笔记与终端日志, 不丢。
            self._answer_reset()
        self._answer_enter()
        self._answer_feed(delta)
        self._mark_dirty()

    def answer_done(self, question: str, text: str):
        """一轮回答结束。`text` 是引擎给的**完整**回答, 以它为准对账: 失败路径
        (没 key / 云端异常 / 上下文超限)一个字都不流, 全部内容只在这一次调用里。

        (question 只有日志/落盘用途, 渲染只用回答正文。)"""
        text = text or ""
        if not text and not self._answer_text:
            # 空回答 -> **不要**进入接管。接管会把渲染源换成 0 行的答案: 屏幕整个
            # 空掉、字幕被藏起来、面板还自动展开, 而且**没有任何自动恢复路径**
            # (实测: 5 句字幕不可见 + 面板 362→519, 只能靠「字幕」救回来)。
            # 一个字都没产出, 就当这一轮没发生过。
            return
        self._answer_enter()
        got = self._answer_text
        if text and text != got:
            if text.startswith(got):
                self._answer_feed(text[len(got):])
            else:                             # 对不上就以引擎的完整版为准
                self._answer_reset()
                self._answer_feed(text)
        self._answer_feed("", flush=True)     # 收尾: 最后那条没有换行的源行也要闭合
        self._answer_finished = True          # 下一轮的增量据此判断"该重置了"
        self._mark_dirty(urgent=True)

    # ---------------------------------------------------------------- 课堂纲要
    def summary_update(self, payload) -> None:
        """`drain()` 在**主线程**调它 —— 把一条实时总结的 payload 并进 `_outline`。

        ⚠️⚠️ **这里绝不做文字测量**（测量只在 `_render` 里）——
           `drain()` 的「不阻塞不变量」管着主线程，量一次文字几十微秒 ×N 就看得见。
        ⚠️ **纲要开着时不重建行**（快照冻结）—— **不在读者眼皮底下挪动文字**。
           关掉再打开就会刷新。这一条只影响观感，不影响正确性。
        ⚠️ `payload` 的形状由 `live_summary.LiveSummarizer.emit` 定（计划 §8.2 那张表）。
           形状不对一律**当没发生**，不抛 —— 它在 `drain()` 里，抛了会打死主循环。
        """
        p = payload if isinstance(payload, dict) else {}
        k = p.get("kind")
        if k == "chapter":
            c = p.get("chapter") or {}
            if not isinstance(c, dict) or c.get("id") is None:
                return
            # ⚠️ **按 `id` 覆盖** —— 正式版要能顶掉同 id 的临时版（§6.2 的 `version` 约定）
            self._outline["chapters"][c["id"]] = c
            # ⭐ **只认正式章**：临时版每 4 分钟一刷，拿它点亮小圆点 = 一直亮着
            if (c.get("status") == "final" and not self._outline_on
                    and not getattr(self, "_split_on", False)):     # 右栏开着 = 正看着，不亮点
                self._outline_new = True
        elif k == "deadline":
            self._merge_deadline(p)
        elif k == "gap":
            self._outline["gaps"].append(dict(p))
        elif k == "atoms":
            self._outline["atoms"].extend(p.get("items") or [])
        elif k == "window":
            self._outline["windows"].append(dict(p))
        # 右栏吃整份纲要（章节 + 课务 + 断档 + ❓，2026-11-17 Owen：纲要并进右栏）→ 哪种 payload 都刷一次；
        # 内容没变 `SummaryPane.update` 自己早退（比签名），不会白重排。
        if getattr(self, "_split_on", False):
            self._pane.update(self._outline)
        # ⚠️⚠️ **必须自己补一次 `_layout()`**（2026-09-30 实测，**不补章节条永远不出现**）：
        #    章节条那一行是**布局**的一部分（文字 + 显隐 + 宽度都算在 `_layout` 里），
        #    而 `_layout` **只在尺寸/档位变化时**才被调 —— `_sync_panel_size` 是**轮询**，
        #    面板尺寸没变就**早退**，压根到不了 `_layout`。
        #    实测：喂了窗口/章节、`_chapter_bar_text()` 也算得出正确文案，
        #    但标签一直是 `hidden=True` / `0×0`（`_layout` 被调 **0 次**）。
        #    ⚠️ 探针里之所以看得见，是因为它 `_open_outline()` → `_apply_mode` 顺带跑了
        #       `_layout` —— **真跑里没有那一步**。
        #    ⚠️ 代价可忽略：`summary_update` 是**每条 payload 一次**（一节几十次），
        #       不是每帧；`_layout` 里就是几个 `sizeToFit()`。
        self._layout()
        self._mark_dirty(urgent=True)

    def _merge_deadline(self, p) -> None:
        """课务合并：`src` **有交集**就算同一条（计划 §9.2 / §10.1 的同一条规则）。

        ⚠️ `source` **两个都记**（`"regex/model"`）—— 正则那条一两秒就上屏、
           模型那条晚几十秒，两条**都真实发生过**。合成一条反而说不清是哪来的。
        ⚠️ `changed` 取**或**：任一条说是改期，就是改期。
        """
        src = set(p.get("src") or ())
        for d in self._outline["deadlines"]:
            if src and (set(d.get("src") or ()) & src):
                srcs = [x for x in str(d.get("source", "")).split("/") if x]
                if p.get("source") and p["source"] not in srcs:
                    srcs.append(p["source"])
                d["source"] = "/".join(srcs)
                d["changed"] = bool(d.get("changed") or p.get("changed"))
                return
        self._outline["deadlines"].append(dict(p))

    # ══════════════════════════════════════════════════════════════════════════
    # 一些事儿 + 课前回顾（2026-10-17 作者拍板 · 原型 proto_duty / proto_recap）
    #
    # 两块共用同一套「接管区」机制（`self._card_view`）：
    #   · 一些事儿：**角落小卡**（课上不打扰）→ 点开是可编辑卡片 → 收尾汇总
    #   · 课前回顾：教授开口前一直占着转录区，开口（第一条草稿/定稿）后淡出
    #
    # ⚠️ 纪律（`CLAUDE.md` / `.claude/rules/appkit-ui.md`）：
    #   · 所有方法都在**主线程**（`drain` / AppKit 回调）；
    #   · 卡片里的点击区一律走 `_make_click_view`（**自己实现 `mouseDown_`** ——
    #     磨砂面板上的裸视图默认会把点击当拖窗口，见 appkit-ui 雷区）；
    #   · 卡片上的输入框**不抢焦点**：面板本来就是 NonactivatingPanel，用户点进去才编辑；
    #   · 「减弱动态效果」时不做淡入淡出（`_recap_hide` 那一条）。
    # ══════════════════════════════════════════════════════════════════════════

    # ---- 一些事儿：投影 / 角落小卡 ----
    def duty_update(self, items) -> None:
        """`main` 把板子的当前内容推过来（认到新候选 / 用户改了决定都走这里）。

        ⚠️ 主线程，O(条数)：只是**重画一行字 + 一次 `_layout`**（卡片开着时可能重摆一次卡）。
        """
        self._duty_items = list(items or [])
        # ⭐ 有新条目 → 小卡重新亮起（`motion.CHIP_HOT_S` 秒后降到低亮度，见 `_chip_tick`）。
        lit = chip_new_pending(self._chip_pend, self._duty_items)
        if lit:
            self._chip_lit()
        self._chip_pend = chip_pending_ids(self._duty_items)
        txt = ""
        try:
            import duty as _duty
            txt = _duty.chip_text(self._duty_items)
        except Exception:                                 # noqa: BLE001
            txt = ""
        if txt != self._chip_text or lit:
            self._chip_text = txt
            self._layout()
            self._mark_dirty(urgent=True)
        if self._card_kind == "duty" and self._duty_open_id:
            it = self._duty_get(self._duty_open_id)
            if it is None:
                self._card_close()                        # 那条没了（撤销 / 清空）
            elif self._duty_sig(it) != getattr(self, "_duty_card_sig", None):
                self._card_defer()                        # 下一帧重画（见 `_card_defer`）
        elif self._card_kind == "wrapup":
            self.duty_wrapup_sync(self._duty_items)

    @staticmethod
    def _duty_sig(item) -> tuple:
        return tuple(str(item.get(k) or "") for k in
                     ("id", "action", "reminders", "reason", "type", "title",
                      "date", "time"))

    def _chip_click(self) -> None:
        """点角落小卡 → 打开最新的那条（原型：一屏最多一条，点开逐条看）。"""
        self._note("duty_chip")
        self._release_focus()
        pend = self._duty_pending()
        if pend:
            self._duty_open(pend[-1].get("id") or "")

    # ---- 角落小卡：亮 / 暗两档（策略见 `motion.CHIP_HOT_S` 与 `chip_alpha`）----
    def _chip_lit(self) -> None:
        """小卡**亮起**并续 `motion.CHIP_HOT_S` 秒：新条目到达、或它从收起转回显示时调。"""
        self._chip_hot_until = self._clock() + motion.CHIP_HOT_S
        self._chip_compact = False
        self._chip_apply(CHIP_ALPHA_HOT)

    def _chip_label(self) -> str:
        """小卡此刻那行字：亮档 = 全标题；暗档 = `一些事儿 N`（`chip_compact`）。"""
        if self._chip_compact:
            return chip_compact(len(self._duty_pending())) or self._chip_text
        return self._chip_text

    def _chip_apply(self, alpha: float) -> None:
        """把整块小卡（字 + 点击区）推到某一档亮度。到点了是**降到暗档**，不是收起。

        ⚠️ 走 Core Animation（同 `_set_bar_shown`）：起跑那一帧提交，之后由渲染服务器跑。
           窗口重新可见那一帧（`_no_animate`）、或「减弱动态效果」下，直接落位不做淡变。
        ⚠️ 落到 0 档要**真的收起来**（`setHidden_`）：留着"透明但在"的视图会占住右上角那
           一小块鼠标（拖窗口 / 滚轮在那儿失灵）。收起只发生**淡出跑完之后**，
           所以看得见的那 0.2 s 里它还在 —— 淡出跑完前又有新条目的话会被再点亮、不收。
        """
        alpha = float(alpha)
        if abs(alpha - float(self._chip_alpha)) < 0.01:
            return
        self._chip_alpha = alpha
        gone = alpha <= 0.01
        if getattr(self, "_no_animate", False) or motion.reduce_motion():
            self._chip_lbl.setAlphaValue_(alpha)
            if self._chip_icon is not None:
                self._chip_icon.setAlphaValue_(alpha)
            self._chip_lbl.setHidden_(gone)
            if self._chip_icon is not None:
                self._chip_icon.setHidden_(gone)
            return
        self._chip_lbl.setHidden_(False)                  # 要淡就先把字放出来
        if self._chip_icon is not None:
            self._chip_icon.setHidden_(False)
        try:
            from AppKit import NSAnimationContext

            def _done():
                if self._chip_alpha <= 0.01:              # 淡出跑完了才收；中途亮起就不收
                    self._chip_lbl.setHidden_(True)
                    if self._chip_icon is not None:
                        self._chip_icon.setHidden_(True)

            def _fade(ctx):
                ctx.setDuration_(motion.STATE_S)
                self._chip_lbl.animator().setAlphaValue_(alpha)
                if self._chip_icon is not None:
                    self._chip_icon.animator().setAlphaValue_(alpha)
            NSAnimationContext.runAnimationGroup_completionHandler_(_fade, _done)
        except Exception:                                 # noqa: BLE001
            self._chip_lbl.setAlphaValue_(alpha)
            if self._chip_icon is not None:
                self._chip_icon.setAlphaValue_(alpha)
                self._chip_icon.setHidden_(gone)
            self._chip_lbl.setHidden_(gone)

    def _chip_tick(self, now: float) -> None:
        """pump 每帧：亮档到点 → 降到低亮度（**不消失、仍可点**）。

        ⚠️ 只有正在显示时才动它；收起态（`_chip_show=False`）由 `_layout` 管成 0。
           `_chip_apply` 自己抵挡重复调用 —— 到点之后每帧都是一次 float 比较。
        """
        if self._chip_show:
            self._chip_apply(chip_alpha(now, self._chip_hot_until))
            compact = now >= self._chip_hot_until
            if compact != self._chip_compact:
                self._chip_compact = compact     # 亮 → 暗：长条缩成「一些事儿 N」
                self._layout()
                self._mark_dirty(urgent=True)

    def _duty_get(self, rid: str):
        for x in self._duty_items:
            if x.get("id") == rid:
                return x
        return None

    def _feature(self, name: str, **data) -> None:
        """⭐ **功能使用度**（测试模式）：报一条动作 —— `fn(name, data)`。

        ## 三条纪律（与 `_note` 一样，但更硬）

        1. ⚠️⚠️ **绝不带任何文本内容**（作者 2026-10-17 点名）：标题 / 原话 / 日期值
           一个字都不进。`feature_usage.clean()` 是那道闸 —— 不在白名单里的字段
           **在这里就被丢掉**，调用点手滑也漏不出去（判据：`tests/test_feature_usage.py`）。
        2. 跑在 AppKit 主线程回调里 → **O(1)**、自己吞异常（`note_*` 同一条规矩：
           采集坏了不许影响用户点按钮）。
        3. 默认 `None` = 不装采集器 = 一次调用都不发生（`main` 普通模式传 `None`）。

        ⚠️ `feature_usage` 是懒 import（只在真报事件时付一次）：`overlay` 的模块级
           import 越少越好（它要在窗口起来之前就加载）。
        """
        if self._on_feature is None:
            return
        try:
            import feature_usage as _fu
            item = _fu.clean(name, data)
            if item is not None:
                self._on_feature(item[0], item[1])
        except Exception:                                 # noqa: BLE001
            pass

    def _duty_pending(self) -> list:
        return [x for x in self._duty_items if x.get("action") == "pending"]

    # ---- 一些事儿：可编辑卡片 ----
    def _duty_open(self, rid: str) -> None:
        it = self._duty_get(rid)
        if it is None:
            return
        self._note("duty_card")
        # ⭐ 功能使用度：卡片出现（**类型 + 来源** —— 作者要知道是正则那条先上屏的
        #    还是模型那条；两者都不是文本）。⚠️ 空值会被 `feature_usage.clean` 丢掉。
        self._feature("duty.card", type=str(it.get("type") or ""),
                      src=str(it.get("source") or ""))
        self._duty_open_id = rid
        self._card_open("duty")
        self._duty_card_fill(it)

    def _duty_card_fill(self, item) -> None:
        """重画整张卡（字段值取自条目 —— 用户改过的以板子为准）。"""
        import duty as _duty
        self._duty_card_sig = self._duty_sig(item)
        course = str(getattr(self, "_session_course", "") or "")
        # ⭐ 3.11.1：模型路径给的是一句**摘要**（`atom` 的 `text`），不是逐字原话。
        #    卡片上再写「原话」就是把转述冒充引用 —— 标签与引号都跟着 `quote_kind` 走。
        _kind = str(item.get("quote_kind") or
                    ("paraphrase" if item.get("source") == "model" else "verbatim"))
        _ts = str(item.get("t") or "")
        sub = " · ".join(x for x in (
            course or "这节",
            ((f"原话 {_ts}" if _kind == "verbatim" else f"说于 {_ts}") if _ts else ""),
            f"来源 {item.get('source') or '—'}") if x)
        self._card_reset("一些事儿", sub, action=("收起", self._duty_shut))
        # 类型（四选一，点一下立刻生效；可再点回来）
        self._card_label("类型")
        self._card_chips(_duty.TYPES, str(item.get("type") or "其他"),
                         lambda t: self._duty_pick_type(t))
        # 标题 / 日期
        self._card_label("标题")
        self._card_field("title", str(item.get("title") or ""))
        self._card_label("日期")
        val = str(item.get("date") or "")
        if item.get("time"):
            val = (val + " " + str(item["time"])).strip()
        side = _duty.fmt_when(item, day=self._session_day)
        if item.get("date") and item.get("inferred"):
            side = (side + " · 推算") if side else "推算"
        self._card_field("date", val, side=side)
        conv = self._duty_conv_line(item)
        if conv:
            self._card_note(conv)
        # 原话 / 转述（只读 + 时间戳）
        self._card_label("原话（只读）" if _kind == "verbatim" else "转述（模型 · 只读）")
        src_ids = ", ".join(str(x) for x in (item.get("src") or []))
        _q = str(item.get("quote") or "")
        self._card_quote((f"“{_q}”" if _kind == "verbatim" else _q),
                         " · ".join(x for x in (
                             str(item.get("t") or ""),
                             f"来源 {item.get('source') or '—'}",
                             f"第 {src_ids} 句" if src_ids else "") if x))
        # 动作
        # ⭐ 层级自己声明（作者 2026-10-17）：`记下` 是唯一 primary（有底的胶囊），
        #    `忽略` / `下一条` 走 plain（它们原来共用一块 0.07 的灰底 + 0.80 白字，
        #    一屏三颗都在喊）；`撤销` 是次按钮（它只在已处理的条目上出现，独苗）。
        acts = ([("记下", "save", "primary"), ("忽略", "ignore", "plain")]
                if item.get("action") == "pending" else [("撤销", "undo", "secondary")])
        if len(self._duty_pending()) > 1:
            acts.append(("下一条", "next", "plain"))
        self._card_actions(acts, lambda a, r=item: self._duty_act(a, r))
        st = _duty.status_line(item)
        if st:
            self._card_note(st, _duty.status_symbol(item))
        self._card_done()

    def _duty_conv_line(self, item) -> str:
        """日期那行小字：算出来的写算式（原型「已换算」那一行），算不出的说明白。"""
        if item.get("date") and item.get("inferred") and item.get("phrase"):
            try:
                import duty_when as _dw
                w = _dw.resolve(str(item.get("quote") or ""), day=self._session_day)
                if w is not None:
                    return _dw.explain(w, day=self._session_day)
            except Exception:                             # noqa: BLE001
                return ""
        if item.get("undecided"):
            return "原话只说到这个范围，指不出具体哪一天 —— 先留空，或你补一个。"
        if not item.get("date"):
            return "原话没提日期：留空也行，或你补一个。"
        return ""

    def _duty_pick_type(self, t: str) -> None:
        """类型 chip 被点：**立刻**写进板子（可撤销 = 再点回来）。"""
        self._release_focus()
        it = self._duty_get(self._duty_open_id)
        if it is None:
            return
        self._note("duty_type")
        self._on_duty("type", {**it, "type": str(t)})
        self._card_defer()

    def _duty_act(self, action: str, item) -> None:
        """卡片上的按钮：`save` / `ignore` / `undo` / `next` —— 全走 `main` 那一个出口。

        ⚠️ 字段值**在这里现取**（标题 / 日期输入框），随动作一起交出去 ——
           用户改完标题直接点「记下」是最自然的顺序。
        """
        self._release_focus()
        if action in ("save", "ignore", "next"):
            # ⭐ 功能使用度：**改没改**（作者 2026-10-17：只记"改了没"，**不记改成了什么**）。
            #    ⚠️ 比较完立刻把值丢掉 —— 进事件流的只有两个布尔。
            #    ⚠️ `next` 也记（改了字段又翻走，是真实发生过的动作）。
            cur = self._card_read_fields()
            t_ch = str(cur.get("title") or "") != str(item.get("title") or "")
            d_ch = (str(cur.get("date") or "") != str(item.get("date") or "")
                    or str(cur.get("time") or "") != str(item.get("time") or ""))
            if t_ch or d_ch:
                self._feature("duty.edit", title=bool(t_ch), date=bool(d_ch))
        if action == "next":
            self._feature("duty.next")
            pend = self._duty_pending()
            if pend:
                nxt = pend[0]
                if nxt.get("id") == item.get("id") and len(pend) > 1:
                    nxt = pend[1]
                self._duty_open(nxt.get("id") or "")
            return
        payload = {**item, **self._card_read_fields()}
        self._note("duty_" + action)
        # ⭐ 功能使用度：`duty.save` / `duty.ignore`（**没有** `duty.undo` —— 撤销不是
        #    作者要看的三个动作之一；它另有 `_note("duty_undo")` 那条 UI 计数）。
        self._feature("duty." + action)
        self._on_duty(action, payload)
        # ⭐ 记下 / 忽略之后：结果停 `DUTY_DONE_HOLD_S` 秒（可撤销）→ 翻到下一条 / 收起
        #    （`_duty_tick`）。撤销 = 回到待处理，不翻页。
        self._duty_done_at = (self._clock() + motion.DUTY_DONE_HOLD_S
                              if action in ("save", "ignore") else 0.0)
        self._card_defer()

    def _duty_shut(self) -> None:
        """卡片右上角「收起」：**下一帧**关（`_pump_once` 消费，同 `_card_defer` 的理由）。"""
        self._note("duty_shut")
        self._release_focus()
        self._duty_done_at = 0.0
        self._card_shut = True
        self._mark_dirty(urgent=True)

    def _duty_tick(self, now: float) -> None:
        """pump 每帧：处理完的那条停够了 → 翻到下一条待处理；没有了就收起卡片。

        ⚠️ 那条又回到待处理（撤销）就不走 —— 用户还在看它。
        """
        if not self._duty_done_at or now < self._duty_done_at:
            return
        self._duty_done_at = 0.0
        if self._card_kind != "duty":
            return
        cur = self._duty_get(self._duty_open_id)
        if cur is not None and cur.get("action") == "pending":
            return
        pend = [x for x in self._duty_pending() if x.get("id") != self._duty_open_id]
        if pend:
            self._duty_open(pend[0].get("id") or "")
        else:
            self._card_close()

    def duty_reminder_result(self, rid: str, ok: bool, reason: str) -> None:
        """提醒事项写完（成功 / 失败）—— 卡片上那句状态改口（失败**写明原因**）。"""
        for i, x in enumerate(self._duty_items):
            if x.get("id") == rid:
                it = dict(x)
                it["reminders"] = "ok" if ok else "failed"
                it["reason"] = str(reason or "")
                self._duty_items[i] = it
                if self._card_kind == "duty" and self._duty_open_id == rid:
                    if not ok:
                        self._duty_done_at = 0.0          # 失败：停在这儿，让人看见原因
                    self._duty_card_fill(it)
                elif not ok and not self._card_kind:
                    self._duty_open(rid)                  # 卡已收起 → 失败要重新摆出来
                return

    # ---- 一些事儿：收尾汇总（下课一次性确认）----
    def duty_wrapup_show(self, items) -> bool:
        """摆出**收尾汇总**卡（原型 §④）。没有待处理条目 → 不显示、返回 `False`。

        ⚠️ 非阻塞：`main` 用 `duty_wrapup()`（它 pump 到用户处理完），
           探针用这一对 `show` / `finish` —— 否则探针没法在卡还在屏上时截图。
        """
        pend = [x for x in (items or []) if x.get("action") == "pending"]
        if not pend or self._closed:
            return False
        self._duty_wrapup = [dict(x) for x in (items or [])]
        self._duty_wrapup_done = False
        self._card_open("wrapup")
        self._wrapup_card_fill()
        # ⭐ 功能使用度：收尾汇总**真的出现了**（0 条待确认时上面已经早退 —— 不出现
        #    就没有这条事件，正好是真话）。
        self._feature("duty.wrapup", n=len(self._duty_wrapup), pending=len(pend))
        return True

    def duty_wrapup(self, items, *, timeout: float = 20.0) -> int:
        """下课：**漏处理的一次性确认**。主线程调用、自己 pump。

        返回「处理掉的条数」。没有待处理条目 → 立刻返回 0。
        ⚠️ 超时**不是错误**：没确认的条目不写任何地方（笔记里标「未确认」），
           所以走开也不会丢东西 —— 与 `ask_save`（超时按"存"）正好相反，
           因为这里的默认动作是"什么都不做"。
        """
        if not self.duty_wrapup_show(items):
            return 0
        deadline = time.monotonic() + timeout
        while not self._duty_wrapup_done:
            if self._closed or time.monotonic() >= deadline:
                break
            self.pump()
            time.sleep(0.05)
        if not self._duty_wrapup_done and not self._closed:
            # ⭐ 功能使用度：**超时**（20s 没人理）—— 关窗不算超时（那是另一回事）。
            #    `left` = 还剩几条没确认（0 条的超时不会出现：那样早就不显示这张卡了）。
            self._feature("duty.wrapup.timeout", left=sum(
                1 for x in self._duty_wrapup if x.get("action") == "pending"))
        self.duty_wrapup_finish()
        return sum(1 for x in self._duty_wrapup
                   if x.get("action") in ("saved", "ignored"))

    def duty_wrapup_finish(self) -> None:
        """收摊：放行等待（`main` 的 `duty_wrapup` 或探针）并把卡收掉。"""
        self._duty_wrapup_done = True
        if self._card_kind == "wrapup":
            self._card_close()

    def _wrapup_card_fill(self) -> None:
        items = list(self._duty_wrapup or [])
        pend = [x for x in items if x.get("action") == "pending"]
        done = [x for x in items if x.get("action") != "pending"]
        self._card_reset("下课了",
                         f"一些事儿 · 这节课识别到 {len(items)} 条"
                         f"（{len(done)} 已处理 · {len(pend)} 待确认）")
        if not items:
            self._card_text("这节课没有课务候选。")
        for it in items[:8]:
            self._card_duty_row(it)
        self._card_note("没确认的不会写进任何地方（笔记里标「未确认」）。")
        # ⚠️ 按钮**放最后一个块** —— `_card_relayout` 把最后那个按钮块钉在卡片底部，
        #    一屏放不下时被裁的只会是内容，出口永远点得到。
        # ⭐ 层级自己声明（作者 2026-10-17）：「全部忽略」是**批量放弃**，永远不是 primary
        #    （它原来是一块白色实心，被点名「突兀」）；「完成」是安静的次按钮。
        # ⭐ 作者 2026-10-17：页脚放**右下角**、与每行「忽略」同一条右缘（原来在左下，
        #    被 ghost 按钮的内边距顶进去 ~14pt，看起来像缩进错位）。
        specs = [("全部忽略", "all", "plain")] if pend else [("完成", "done", "secondary")]
        self._card_actions(specs, lambda a: self._wrapup_act(a), align="right")
        self._card_done()

    def _wrapup_act(self, action: str, rid: str = "") -> None:
        self._release_focus()
        if action == "all":
            pend = [it for it in list(self._duty_wrapup or [])
                    if it.get("action") == "pending"]
            for it in pend:
                self._on_duty("ignore", it)
            # ⭐ 功能使用度：一次性放掉了几条（`n` = 真的动过的条数，不是卡上总数）。
            self._feature("duty.wrapup.all", n=len(pend))
            self._card_defer()
            return
        if action == "done":
            self._duty_wrapup_done = True
            return
        it = next((x for x in (self._duty_wrapup or []) if x.get("id") == rid), None)
        if it is None:
            return
        # ⭐ 功能使用度：**收尾里的**逐条动作（与卡片上的 `duty.save/ignore` 分开 ——
        #    作者要分得清"平时处理的"和"收尾补处理的"）。
        self._feature("duty.wrapup.save" if action == "save" else "duty.wrapup.ignore")
        self._on_duty("save" if action == "save" else "ignore", it)
        self._card_defer()

    def duty_wrapup_sync(self, items) -> None:
        """收尾汇总期间 `main` 推来的最新板子 —— 就地换掉那批条目并重画。"""
        if self._card_kind != "wrapup":
            return
        # ⚠️ 处理状态没变就别重画整张卡（用户可能正要点那一行）。
        new = [dict(x) for x in (items or [])]
        old = self._duty_wrapup or []
        sig = tuple((x.get("id"), x.get("action")) for x in new)
        if sig == tuple((x.get("id"), x.get("action")) for x in old):
            return
        self._duty_wrapup = new
        self._card_defer()

    # ---- 课前回顾 ----
    def set_session(self, *, course: str = "", day=None) -> None:
        """这节课是谁（课号 + 上课日）—— 卡片副标题与「推算」都用它。主线程。"""
        self._session_course = str(course or "")
        self._session_day = day

    def recap_show(self, data, *, course: str = "", day=None) -> None:
        """开课时把上一节的回顾摆进转录区（`main` 在第一条字幕前调）。

        ⚠️ **没有回顾数据就不显示**（首节课 C1：什么都不弹）—— 连按钮都不点灯。
        """
        if not data:
            return
        if course:
            self._session_course = str(course)
        if day is not None:
            self._session_day = day
        self._recap_data = dict(data)
        self._recap_touched = False
        self._btn_recap.setHidden_(False)
        self._recap_on = True
        self._card_open("recap")
        if self._recap_fill():
            self._recap_announce()

    def recap_update(self, data) -> None:
        """📄「今天可能讲什么」晚 1–2 秒补进来（课件抽文本在 worker 上跑）。"""
        if not data:
            return
        opened = False
        if self._recap_data is None:
            self._recap_data = dict(data)
            self._btn_recap.setHidden_(False)
            if not self._recap_on and not self._recap_touched:
                self._recap_on = True
                self._card_open("recap")
                # ⚠️ 这条也是一次「回顾出现」：开课时没有回顾数据（首节课 / 上一节没记录）
                #    → `recap_show` 什么都没摆；1–2 秒后这条数据才把卡**真的**弹出来。
                opened = True
        else:
            self._recap_data.update(dict(data))
        if self._recap_on:
            if self._recap_fill() and opened:
                self._recap_announce()

    def _recap_fill(self) -> bool:
        """把回顾渲染进卡。回 `True` = **真上屏了**（调用方靠它决定记不记「出现」）。"""
        try:
            import recap as _recap
            # ⭐ 2026-10-17（作者）：duties 按**今天**过滤（`self._session_day` =
            #    开课时 `main` 给的今天）—— 存下来的那份可能已经旧了。
            rows = _recap.card(self._recap_data or {}, day=self._session_day)
        except Exception as e:                            # noqa: BLE001
            print(f"⚠ 课前回顾渲染失败({str(e)[:60]}); 不显示")
            self._card_close()
            return False
        # ⭐ 功能使用度：这次到底有哪几块（键序 = 报告里那行字的顺序）。
        self._recap_blocks = [k for k in ("points", "stars", "open", "duties", "today")
                              if rows.get(k)]
        self._card_reset("课前回顾",
                         f"{rows.get('course') or ''} · 上一节 {rows.get('date') or ''}",
                         action=("收起", self._recap_dismiss))
        # ⚠️ 分区标题的图标一律走 **SF Symbols 单色**（作者 2026-10-17：emoji 全换掉，
        #    跟文字同一色阶）—— 符号名由这里给，拿不到符号就只剩文字（不空洞）。
        if rows.get("points"):
            self._card_label("上节的知识点（按讲的顺序）", "book")
            for i, pt in enumerate(rows["points"][:CARD_POINTS_MAX], 1):
                # ⚠️ 名字与解释**同一行**（原型 `.rlist li` 的排法）：六个知识点 ×2 行
                #    在 60% 屏高的卡片里才放得下别的块。名字 Medium + 解释常规做层级。
                self._card_point(i, str(pt.get("name") or ""), str(pt.get("explain") or ""))
        if rows.get("stars"):
            self._card_label("最值得记的重点", "star")
            for s in rows["stars"][:CARD_STARS_MAX]:
                self._card_text("· " + str(s))
        if rows.get("open"):
            self._card_label("上节没解决的", "questionmark.circle")
            for s in rows["open"][:CARD_OPEN_MAX]:
                self._card_text("· " + str(s))
        if rows.get("duties"):
            self._card_label("临近的一些事儿", "pin")
            for d in rows["duties"][:CARD_DUTY_MAX]:
                when = str(d.get("when") or "")
                self._card_text(f"· {d.get('type') or ''} {d.get('title') or ''}"
                                + (f"　{when}" if when else ""))
        if rows.get("today"):
            self._card_label("今天可能讲什么", "doc.text")
            for t in rows["today"][:2]:
                self._card_text("· " + str(t))
        self._card_done()
        return True

    def _recap_dismiss(self, reason: str = "manual") -> None:
        """手动点掉 / 教授开口后自动淡出 → 顶栏留「回顾」可回看。

        ⚠️ `reason`（2026-10-17 加）**只影响测试模式的那条记录**，行为一字不变：
           `"manual"` = 卡上那颗「收起」；`"auto"` = 教授开口后淡出；
           `"toggle"` = 顶栏「回顾」按钮收起来的（它算"展开/收起次数"，**不是**
           "手动收起" —— 作者要看的是两颗不同的东西）。
        """
        if reason == "manual":
            self._feature("recap.dismiss")
        self._recap_touched = True
        self._recap_on = False
        self._card_close()

    def _recap_announce(self) -> None:
        """回顾**上屏**了 —— 记一条（`recap.shown`）。三条开卡路径共用（出现次数才算对）。"""
        self._recap_t0 = time.monotonic()
        self._feature("recap.shown", blocks=list(self._recap_blocks or ()))

    def _recap_toggle(self) -> None:
        if self._recap_on:
            self._feature("recap.toggle", on=False)
            self._recap_dismiss("toggle")
        elif self._recap_data is not None:
            self._note("recap_open")
            self._feature("recap.toggle", on=True)
            self._recap_on = True
            self._card_open("recap")
            if self._recap_fill():
                self._recap_announce()

    def _recap_maybe_hide(self) -> None:
        """教授开口（第一条有效草稿 / 定稿）→ 回顾让位（同 `EXIT_S` 的淡出节奏）。"""
        if not self._recap_on:
            return
        self._note("recap_auto_hide")
        # ⭐ 功能使用度：**距出现多少秒**（作者问的是"教授讲多久之后回顾才让位"）。
        #    ⚠️ 动画开始前就算 —— 那 0.2s 的淡出不该算进"出现时长"。
        self._feature("recap.auto_hide", s=(time.monotonic() - self._recap_t0)
                      if self._recap_t0 is not None else None)
        self._recap_t0 = None
        try:
            from AppKit import NSAnimationContext
            if not motion.reduce_motion() and self._card_view is not None:
                def _fade(ctx):
                    ctx.setDuration_(motion.EXIT_S)
                    self._card_view.animator().setAlphaValue_(0.0)
                NSAnimationContext.runAnimationGroup_completionHandler_(
                    _fade, lambda: self._recap_dismiss("auto"))
                self._card_view.setAlphaValue_(1.0)
                return
        except Exception:                                 # noqa: BLE001
            pass
        self._recap_dismiss("auto")                       # 「减弱动态效果」/ 起不来 → 直接换

    # ---- 卡片里的小积木（都只是 `_card_add` 的薄包装）----
    def _card_label(self, text: str, symbol: str = "") -> None:
        """分区标题（可选一个 **SF Symbols** 单色小图标 —— 与文字同一色阶）。

        ⚠️ `symbol` 是符号**名**（`book` / `star` / `pin`…），不是 emoji：
           作者 2026-10-17 拍板「emoji 全换单色 SF Symbols，跟文字同色阶」。
        """
        self._card_add("label", text, symbol=symbol)

    def _card_note(self, text: str, symbol: str = "") -> None:
        """卡片上的一行说明（可配一个 **SF Symbols** 单色小图标 —— 同分区标题那一套）。"""
        self._card_add("note", text, symbol=symbol)

    def _card_text(self, text: str, *, strong: bool = False, alpha: float = 0.0) -> None:
        self._card_add("text", text, strong=strong,
                       alpha=alpha or (0.88 if strong else 0.78))

    def _card_point(self, num: int, name: str, expl: str) -> None:
        """知识点一行：**名字 Medium + 解释常规、同一行**（作者：字重对比拉出层级）。

        ⚠️ 属性串（一段文字两种字重）—— 字号走 `_ui_font`，颜色只走白 alpha 两档，
           不另起一套排版语言。`blk["text"]` 留纯文字版（量高 / 调试用）。
        """
        plain = f"{num} {name}" + (f"：{expl}" if expl else "")
        attr = None
        try:
            from AppKit import NSMutableAttributedString, NSAttributedString
            a = NSMutableAttributedString.alloc().init()
            a.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
                f"{num} ", {"NSFont": _ui_font(CARD_TEXT_SZ),
                            # ⚠️ 序号也要过可读下限（0.62）：太暗时磨砂会把底下的暖色透上来，
                            #    白字读起来像"黄的"（2026-10-17 在截图上抓到）。
                            "NSColor": self._NSColor.whiteColor().colorWithAlphaComponent_(0.62)}))
            a.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
                name, {"NSFont": _ui_font(CARD_TEXT_SZ, BTN_WEIGHT_MED),
                       "NSColor": self._NSColor.whiteColor().colorWithAlphaComponent_(0.93)}))
            if expl:
                a.appendAttributedString_(NSAttributedString.alloc().initWithString_attributes_(
                    f"：{expl}", {"NSFont": _ui_font(CARD_TEXT_SZ),
                                  "NSColor": self._NSColor.whiteColor().colorWithAlphaComponent_(0.68)}))
            attr = a
        except Exception:                                 # noqa: BLE001
            attr = None                                   # 造不出属性串 → 退回纯文字
        self._card_add("point", plain, attr=attr, name=name, expl=expl)

    def _card_quote(self, text: str, meta: str) -> None:
        self._card_add("quote", text)
        self._card_add("meta", meta)

    def _card_field(self, key: str, value: str, *, side: str = "") -> None:
        self._card_add("field", key=key, value=value, side=side)

    def _card_chips(self, labels, chosen: str, on_pick) -> None:
        self._card_add("chips", chips=list(labels), chosen=str(chosen), on_pick=on_pick)

    def _card_actions(self, specs, on_act, *, align: str = "left") -> None:
        """按钮行。`align="right"` = 这一排**贴右**（收尾卡的页脚用它，与行内按钮同一条右缘）。"""
        self._card_add("buttons", buttons=list(specs), on_act=on_act, align=align)

    def _card_duty_row(self, item) -> None:
        """一整行的收尾条目（视图由 `_card_place_duty_row` **一次**造好并缓存）。"""
        self._card_add("duty_row", duty_row=dict(item))

    def _card_field_done(self) -> None:
        """输入框里按了回车 / Esc —— 结束编辑、交还 key（面板不自留键盘）。"""
        try:
            self._panel.makeFirstResponder_(None)
        except Exception:                             # noqa: BLE001
            pass
        self._release_focus()

    def _card_read_fields(self) -> dict:
        """现取卡片里两个输入框的值 → `{"title":…, "date":…, "time":…}`。"""
        out: dict = {}
        for key, fld, _box in getattr(self, "_card_fields", []):
            try:
                val = str(fld.stringValue() or "").strip()
            except Exception:                             # noqa: BLE001
                continue
            if key == "title":
                out["title"] = val
            elif key == "date":
                out["date"] = val[:10]
                out["time"] = val[10:].strip()
        return out

    # ---- 接管区的公共机制 ----
    def _ensure_card_view(self):
        if self._card_view is None:
            from AppKit import NSView
            v = NSView.alloc().initWithFrame_(((0, 0), (0, 0)))
            v.setWantsLayer_(True)
            try:
                # ⚠️ 2026-10-17 作者：「底下的色块太丑」—— 那块 (0.09,0.09,0.11,0.55) 的
                #    深色底**删了**。卡片只是面板里的一区（thin 材质的语义是给交互元素，
                #    thick 才是"压住底图"），现在只留一道发丝边把这一区框出来。
                layer = v.layer()
                layer.setCornerRadius_(12.0)
                scale = self._backing_scale()
                layer.setBorderWidth_(1.0 / (scale or 2.0))
                layer.setBorderColor_(
                    self._NSColor.whiteColor().colorWithAlphaComponent_(CARD_HAIRLINE).CGColor())
            except Exception:                             # noqa: BLE001
                pass
            self._ve.addSubview_(v)
            self._card_view = v
            # ⭐ 卡片内容区：一个**内部**滚动视图（作者 2026-10-17「上卡下字幕」——
            #    卡片高于转录区约 60% 时内容在卡里滚，不再"整块藏掉"）。
            #    内容块挂 `_card_doc`；页脚按钮挂 `_card_view`（永远点得到，见 `_card_host`）。
            from AppKit import (NSScrollView, NSView, NSScrollElasticityAutomatic)
            sc = NSScrollView.alloc().initWithFrame_(((0.0, 0.0), (0.0, 0.0)))
            sc.setDrawsBackground_(False)              # 卡片只有发丝边，滚动区不许再铺底
            sc.setHasVerticalScroller_(True)
            sc.setAutohidesScrollers_(True)            # 不需要时不常驻（同转录区）
            try:
                sc.setVerticalScrollElasticity_(NSScrollElasticityAutomatic)
            except Exception:                          # noqa: BLE001
                pass
            doc = NSView.alloc().initWithFrame_(((0.0, 0.0), (0.0, 0.0)))
            sc.setDocumentView_(doc)
            sc.setHidden_(False)
            v.addSubview_(sc)
            self._card_scroll, self._card_doc = sc, doc
        return self._card_view

    def _card_host(self):
        """卡片里**内容块**的父视图 —— 卡片内部那个可滚动的文档（作者 2026-10-17）。

        ⚠️ 为什么不再直接用 `_card_view`：卡片高了要在**自己里面**滚（下面留字幕），
           内容得挂在文档视图上才滚得动。
        ⚠️ 页脚按钮**刻意**不在这里（`_card_place_buttons(..., host=…)` 指名给外框）：
           「记下 / 全部忽略」必须永远点得到，不许跟着内容滚出去。
        """
        self._ensure_card_view()
        return self._card_doc if self._card_doc is not None else self._card_view

    @staticmethod
    def _backing_scale() -> float:
        """发丝边宽 = 1 **物理**像素（Retina 上 0.5pt）—— 全 app 一套口径。"""
        try:
            from AppKit import NSScreen
            s = NSScreen.mainScreen()
            return float(s.backingScaleFactor()) if s else 2.0
        except Exception:                                 # noqa: BLE001
            return 2.0

    def _card_pill(self, v, *, h: float, fill: float, border: float,
                   radius: float | None = None) -> None:
        """给一个标签铺「轻底 + 发丝边」（胶囊 / 输入框 / 按钮的**唯一入口**）。

        ⚠️ 底色走 **layer**（`drawsBackground_` 关掉）：CALayer 的 `cornerRadius` 会裁它
           自己的背景色，而 NSTextField 自己画的底色不受圆角约束（会露出直角）。
        """
        try:
            v.setDrawsBackground_(False)
        except Exception:                                 # noqa: BLE001
            pass
        try:
            v.setWantsLayer_(True)
            layer = v.layer()
            layer.setCornerRadius_(float(radius if radius is not None else h / 2.0))
            layer.setBackgroundColor_(
                self._NSColor.whiteColor().colorWithAlphaComponent_(float(fill)).CGColor()
                if fill > 0 else None)
            scale = self._backing_scale()
            layer.setBorderWidth_(1.0 / (scale or 2.0) if border > 0 else 0.0)
            if border > 0:
                layer.setBorderColor_(
                    self._NSColor.whiteColor().colorWithAlphaComponent_(float(border)).CGColor())
        except Exception:                                 # noqa: BLE001
            pass

    def _symbol_icon(self, parent, name: str, pt: float, alpha: float):
        """造一个 **SF Symbols 单色**小图（`contentTintColor` 跟着白 alpha 走）。

        作者 2026-10-17：emoji 全换单色 SF Symbols，跟文字同一色阶。
        拿不到符号（没 AppKit / 系统没这个符号）→ `None`，调用方**退回纯文字**
        （绝不在屏幕上留一个当啷的空格）。
        """
        try:
            from AppKit import (NSImage, NSImageSymbolConfiguration, NSImageView,
                                NSImageScaleProportionallyDown)
            img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, name)
            if img is None:
                return None
            img = img.imageWithSymbolConfiguration_(
                NSImageSymbolConfiguration.configurationWithPointSize_weight_(float(pt), 0.23))
            if img is None:
                return None
            img.setTemplate_(True)                        # 模板图 → 下面那 tint 才生效
            iv = NSImageView.alloc().initWithFrame_(((0, 0), (pt + 2.0, pt + 2.0)))
            iv.setImage_(img)
            try:
                iv.setImageScaling_(NSImageScaleProportionallyDown)
            except Exception:                             # noqa: BLE001
                pass
            try:
                iv.setContentTintColor_(
                    self._NSColor.whiteColor().colorWithAlphaComponent_(float(alpha)))
            except Exception:                             # noqa: BLE001
                pass
            parent.addSubview_(iv)
            return iv
        except Exception:                                 # noqa: BLE001
            return None

    def _tv_scroll_state(self):
        """字幕区此刻的**滚动位置 + 跟随状态**（`(origin_y, at_bottom)`；取不到 → `None`）。

        ⚠️ 关卡时要还原的就是这一对（作者 2026-10-17：「滚动位置/跟随状态不乱」）——
           视口一高一矮，同一个 `origin` 指向的内容会变，所以还原要**在摆回全高之后**做。
        """
        try:
            clip = self._tv._scroll.contentView()
            return (float(clip.bounds().origin.y), bool(self._tv.is_at_bottom()))
        except Exception:                                 # noqa: BLE001
            return None

    def _tv_scroll_restore(self, st) -> None:
        """把字幕区还原到存下来的那个位置（`_tv_scroll_state` 的对手）。"""
        if not st:
            return
        origin, at_bottom = st
        try:
            if at_bottom:
                self._tv.scroll_to_bottom()               # 位置等价，还顺手把 _follow 摆回
                return
            clip = self._tv._scroll.contentView()
            doc_h = float(self._tv._doc.frame().size.height)
            clip.scrollToPoint_((0.0, min(max(0.0, origin),
                                           max(0.0, doc_h - clip.bounds().size.height))))
        except Exception:                                 # noqa: BLE001
            pass

    def _card_open(self, kind: str) -> None:
        """进卡片态：卡片钉在转录区**顶边**、字幕留在它下面继续滚（「上卡下字幕」）。

        ⚠️ 与旧版的两处不同（都**删掉**了，作者 2026-10-17 拍板）：
           · 不再 `_tv._scroll.setHidden_(True)` —— 字幕要留在卡片下面（不挡字幕）；
           · 不再自动 `_apply_mode(False)` —— **窗口不随卡片伸缩**（判据：开关卡片
             前后 `_panel.frame()` 完全相等）。
        ⚠️ 尺寸只在**进入**时改一次（旧版那记「同答案接管的纪律」的话仍成立：`_apply_mode`
           会取 NSScreen、重设全部 subview frame、整窗重绘 —— 每块内容都调一次等于
           每帧重建面板。这里已经不再调它，但**每帧不重摆**这条纪律照旧）。
        """
        self._ensure_card_view()
        self._card_kind = kind
        self._card_clear_blocks()
        self._card_fields = []
        self._card_focus = {}
        self._card_scroll_top = True          # 新卡：内容从**顶部**看起
        self._card_sub_scroll = self._tv_scroll_state()   # 存下字幕区的滚动位置
        self._card_view.setHidden_(False)
        self._layout()
        self._mark_dirty(urgent=True)

    def _card_close(self) -> None:
        self._card_kind = ""
        self._duty_open_id = ""
        self._duty_done_at = 0.0
        self._card_shut = False
        self._duty_wrapup_done = True
        self._card_clear_blocks()
        self._card_fields = []
        self._card_focus = {}
        if self._card_view is not None:
            self._card_view.setHidden_(True)
        self._layout()                        # 转录区恢复**全高**（`_card_sub_h` 见没卡）
        self._tv_scroll_restore(self._card_sub_scroll)
        self._card_sub_scroll = None
        self._card_scroll_top = False
        self._mark_dirty(urgent=True)
        # ⚠️ 关了才刷新小卡：卡片开着时它藏起来了（`_layout` 里那个 `not _card_kind`）
        self.duty_update(self._duty_items)

    def _card_clear_blocks(self) -> None:
        for v in self._card_blocks:
            try:
                v.removeFromSuperview()
            except Exception:                             # noqa: BLE001
                pass
        self._card_blocks = []
        self._card_pending = []

    # ---- 卡片排版：一个自上而下的游标 ------------------------------------------
    #
    # 一块 = `{"kind": …, "view": …, "extra": …}`；`view` 在**加块时**造一次，
    # `_card_relayout()` 只写 frame（宽度变了要重排：`_layout` 每帧会调它）。
    def _card_reset(self, title: str, sub: str = "", *, action=None) -> None:
        """起一张卡：标题（+ 右上角小动作，原型 `rcap-x` 那个「收起」）+ 副标题。"""
        self._card_clear_blocks()
        self._card_title = str(title or "")
        self._card_sub_text = str(sub or "")
        self._card_hdr_act = None
        self._card_add("title")
        if action:
            self._card_add("hdr_action", text=str(action[0]), on_act=action[1])
            self._card_hdr_act = self._card_pending[-1]
        self._card_add("sub")

    def _card_add(self, kind: str, text: str = "", *, size: float = CARD_TEXT_SZ,
                  alpha: float = 0.78, strong: bool = False, wrap: bool = False,
                  key: str = "", value: str = "", side: str = "",
                  chips=None, chosen: str = "", on_pick=None,
                  buttons=None, on_act=None, duty_row=None, meta: str = "",
                  align: str = "left", symbol: str = "", attr=None,
                  name: str = "", expl: str = "") -> None:
        blk = {"kind": kind, "text": str(text or ""), "size": size, "alpha": alpha,
               "strong": strong,
               # ⭐⭐ C8：折行由**块类型**推出来（不是调用方那个默认 False 的形参）——
               #    量高（`_card_block_h`）与摆位（`_card_relayout`）都读它。
               "wrap": bool(wrap) or kind in _CARD_WRAP_KINDS,
               "key": key, "value": value,
               "side": str(side or ""), "chips": chips, "chosen": chosen,
               "on_pick": on_pick, "buttons": buttons, "on_act": on_act,
               "duty_row": duty_row, "meta": str(meta or ""), "align": str(align),
               "view": None,
               "extra": None, "rows": [], "symbol": str(symbol or ""),
               "attr": attr, "name": str(name or ""), "expl": str(expl or ""),
               "icon": False, "h": 0.0, "h_w": 0.0, "box": None, "fld": None,
               "mid": 0.0}
        blk["view"] = self._card_make(blk)    # 视图由各自的 maker 登记进 `_card_blocks`
        if blk["view"] is not None and blk["kind"] in _CARD_TEXT_KINDS:
            if attr is not None:
                blk["view"].setAttributedStringValue_(attr)
            else:
                blk["view"].setStringValue_(blk["text"])
        if blk["kind"] == "title":
            blk["view"].setStringValue_(self._card_title)
        elif blk["kind"] == "sub":
            blk["view"].setStringValue_(self._card_sub_text)
        self._card_pending.append(blk)

    def _card_make_field(self, blk):
        """输入行那块的**装配**：外壳 + 内缩字段 + （日期）右侧那行「推算」说明。"""
        box, fld = self._card_field_box(str(blk["value"] or ""))
        d = _make_input_delegate(lambda f=fld: self._card_field_done(),
                                 lambda f=fld: self._card_field_done())
        self._targets.append(d)               # ⚠️ setDelegate_ 是弱引用，必须保命
        fld.setDelegate_(d)
        self._card_fields.append((blk["key"], fld, box))
        blk["fld"] = fld
        if blk["side"]:
            blk["extra"] = self._card_new_label(CARD_META_SZ, CARD_META_ALPHA)
        blk["box"] = box
        return box

    def _card_make(self, blk):
        kind = blk["kind"]
        if kind == "title":
            return self._card_new_label(CARD_TITLE_SZ, 0.95, strong=True)
        if kind == "sub":
            return self._card_new_label(CARD_SUB_SZ, CARD_META_ALPHA)
        if kind == "label":
            lbl = self._card_new_label(CARD_LABEL_SZ, CARD_LABEL_ALPHA,
                                       weight=CARD_LABEL_WT)
            if blk.get("symbol"):
                iv = self._symbol_icon(self._card_host(), blk["symbol"],
                                       CARD_SYMBOL_PT, CARD_LABEL_ALPHA)
                if iv is not None:
                    self._card_blocks.append(iv)      # ⚠️ 谁建的谁进清单 —— 关卡片时要收干净
                    blk["extra"] = iv
                    blk["icon"] = True
            return lbl
        if kind == "note":
            lbl = self._card_new_label(CARD_META_SZ, CARD_META_ALPHA, wrap=True)
            if blk.get("symbol"):
                iv = self._symbol_icon(self._card_host(), blk["symbol"],
                                       CARD_META_SZ + 1.0, CARD_META_ALPHA)
                if iv is not None:
                    self._card_blocks.append(iv)
                    blk["extra"] = iv
                    blk["icon"] = True
            return lbl
        if kind == "text":
            return self._card_new_label(blk["size"], blk["alpha"], strong=blk["strong"],
                                        wrap=True)
        if kind == "point":
            return self._card_new_label(CARD_TEXT_SZ, 0.88, wrap=True)
        if kind == "quote":
            return self._card_new_label(CARD_TEXT_SZ, 0.78, wrap=True)
        if kind == "meta":
            return self._card_new_label(CARD_META_SZ, CARD_META_ALPHA)
        if kind == "field":
            return self._card_make_field(blk)
        if kind == "hdr_action":
            lbl = self._card_new_label(10.5, 0.45)
            lbl.setStringValue_(blk["text"])
            hit = _make_click_view(lambda b=blk: (self._release_focus(),
                                                   b["on_act"]() if b["on_act"] else None))
            self._card_host().addSubview_(hit)
            self._card_blocks.append(hit)
            blk["extra"] = hit
            return lbl
        return None                                      # chips / buttons / duty_row

    def _card_new_label(self, size, alpha, *, strong=False, wrap=False, weight=None):
        lbl = self._label(size, self._NSColor.whiteColor().colorWithAlphaComponent_(alpha),
                          0 if wrap else 1, self._wrap if wrap else self._trunc)
        if strong or weight is not None:
            # ⚠️ 走 `_ui_font`（tnum + palt 的唯一出口）—— 裸 `NSFont.systemFontOfSize_weight_`
            #    会被 `test_fontmotion_A` 判成"又抄了一份没有 tnum 的字体"（A2 收拢）。
            lbl.setFont_(_ui_font(size, 0.4 if strong else float(weight)))
        lbl.setTextColor_(self._NSColor.whiteColor().colorWithAlphaComponent_(alpha))
        self._card_host().addSubview_(lbl)
        self._card_blocks.append(lbl)         # ⚠️ 谁建的谁进清单 —— 关卡片时要收干净
        return lbl

    def _card_btn_style(self, b, role: str) -> None:
        """按 role 刷一颗胶囊的**层**（填充 / 描边 / 字色 / 字重）—— 唯一配色入口。"""
        fill, border, fg, weight = BTN_STYLE.get(str(role), BTN_STYLE["secondary"])
        try:
            b.setFont_(_ui_font(CARD_BTN_FONT, weight) if weight else _ui_font(CARD_BTN_FONT))
        except Exception:                                 # noqa: BLE001
            pass
        try:
            b.setContentTintColor_(
                self._NSColor.whiteColor().colorWithAlphaComponent_(float(fg)))
        except Exception:                                 # noqa: BLE001
            pass
        try:
            title = b.title()
            if title:
                from AppKit import (NSMutableAttributedString, NSMutableParagraphStyle,
                                    NSTextAlignmentCenter)
                a = NSMutableAttributedString.alloc().initWithString_(str(title))
                # ⚠️⚠️ 属性串里的**段落样式**决定对齐 —— 不写它，`setAlignment_` 白设，
                #     文字照样贴左（作者这轮报的头号问题，2026-10-17 实测）。
                para = NSMutableParagraphStyle.alloc().init()
                para.setAlignment_(NSTextAlignmentCenter)
                a.addAttributes_range_({"NSFont": b.font(),
                                        "NSColor": self._NSColor.whiteColor()
                                        .colorWithAlphaComponent_(float(fg)),
                                        "NSParagraphStyle": para},
                                       (0, a.length()))
                b.setAttributedTitle_(a)
        except Exception:                                 # noqa: BLE001
            pass
        try:
            b.setWantsLayer_(True)
            layer = b.layer()
            layer.setCornerRadius_(CARD_BTN_H / 2.0)
            scale = self._backing_scale()
            layer.setBorderWidth_(1.0 / (scale or 2.0) if border > 0 else 0.0)
            if border > 0:
                layer.setBorderColor_(
                    self._NSColor.whiteColor().colorWithAlphaComponent_(border).CGColor())
            layer.setBackgroundColor_(
                self._NSColor.whiteColor().colorWithAlphaComponent_(fill).CGColor()
                if fill > 0 else None)
        except Exception:                                 # noqa: BLE001
            pass

    def _card_button(self, label: str, role: str, on_click, *, host=None):
        """卡片里**所有**按钮 / 类型胶囊的唯一工厂（作者 2026-10-17 点名）。

        复用的就是顶栏「双语」那套模式胶囊：**无边框 `NSButton` + 圆角层**
        （1 物理像素描边、圆角 = 高/2，同 `MODE_CHIP_*` 的做法），文字由 AppKit
        **水平垂直居中**（`NSTextAlignmentCenter`）—— 全 app 只有这一个函数造按钮，
        不许任何一处再自己拼「NSTextField + 背景」（那正是这轮几何 bug 的来源）。

        返回造好、接好 target/action、加进卡片的 `NSButton`（宽度由调用方摆）。

        ⚠️ `host` = 挂到哪个父视图（默认 `_card_host()` = 卡片内部那个滚动文档）。
           **页脚那一行必须传 `self._card_view`** —— 它要永远钉在卡片底部点得到，
           不然内容一滚，「记下 / 全部忽略」就被滚出视野（等于把人关在卡片里）。
        """
        from AppKit import (NSButtonTypeMomentaryChange, NSMakeRect,
                            NSTextAlignmentCenter)
        b = panel.make_button(NSMakeRect(0, 0, 10.0, CARD_BTN_H))  # 按压反馈同面板按钮
        b.setBordered_(False)
        try:
            b.setButtonType_(NSButtonTypeMomentaryChange)
        except Exception:                                 # noqa: BLE001
            pass
        b.setTitle_(str(label))
        b.setFont_(_ui_font(CARD_BTN_FONT))
        # ⚠️ 对齐要设到 **cell** 上（`NSButton.setAlignment_` 在这里不落地 —— 实测
        #    `cell().alignment()` 仍是 1=左对齐，正是作者看到的「文字贴左」）。
        try:
            from AppKit import NSTextAlignmentCenter
            b.cell().setAlignment_(NSTextAlignmentCenter)
        except Exception:                                 # noqa: BLE001
            pass
        b.setAlignment_(NSTextAlignmentCenter)            # ⚠️ 居中是判据（`test_duty_card_ui`）
        self._card_btn_style(b, role)
        target = _make_button_target(lambda: (self._release_focus(), on_click()))
        self._targets.append(target)                      # 强引用，防 GC
        b.setTarget_(target)
        b.setAction_("clicked:")
        (host if host is not None else self._card_host()).addSubview_(b)
        self._card_blocks.append(b)
        return b

    def _card_button_w(self, b, label: str) -> float:
        """一颗胶囊的整宽 = 文字宽 + 左右留白 ×2（判据：留白 ≥ `CARD_BTN_PAD_X`）。"""
        return _text_width(str(label), b.font()) + 2.0 * CARD_BTN_PAD_X

    def _card_field_box(self, value: str):
        """一个输入行：**外壳**（28 高的圆角层，就是按钮那一套）+ 内缩 8pt 的输入框。

        ⚠️ `NSTextField` 自己没有 padding 这一项 —— 用「外壳画底、字段内缩 8pt」实现，
           判据直接量 `字段.frame().x - 外壳.frame().x == FIELD_PAD_X`。
        返回 `(box, fld)`；**聚焦指示画在外壳上**（`panel.focus_border(host=box)`）：
        静止 / 聚焦两档 α 就是 `FIELD_BORDER` / `FIELD_BORDER_FOCUS`（= panel 那套）。
        ⚠️ 环的那一半也在同一个入口里关掉了（`panel.FOCUS_RING_*` 那段文件头讲了
           「关环 + 补替代」为什么是一件事的两半）—— 这里原来写的是
           `setFocusRingType_(0)`，**0 是 Default 不是 None**，蓝环一直在。
        """
        from AppKit import NSView, NSTextField, NSMakeRect
        box = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 10.0, CARD_BTN_H))
        box.setWantsLayer_(True)
        self._card_pill(box, h=CARD_BTN_H, fill=FIELD_FILL, border=FIELD_BORDER,
                        radius=FIELD_RADIUS)
        # ⚠️ 用 `panel.focus_field` **不是为了那几条事件钩子**（下面每帧的
        #    `_card_fields_focus_look` 才是权威）—— 是因为它一个入口就把「关环 +
        #    白细框」两半都做齐了，别再手写一遍那两条（曾经漏掉一半的那次见 docstring）。
        fld, handle = panel.focus_field(
            NSTextField, NSMakeRect(FIELD_PAD_X, 0.0, 10.0, CARD_BTN_H),
            radius=FIELD_RADIUS, host=box, key="CardField")
        if fld is None:
            fld = NSTextField.alloc().initWithFrame_(
                NSMakeRect(FIELD_PAD_X, 0.0, 10.0, CARD_BTN_H))
        if not hasattr(self, "_card_focus"):
            self._card_focus = {}
        self._card_focus[fld] = handle          # 句柄给每帧的聚焦同步读（见下）
        try:
            # ⚠️ 先把 cell 换掉、**再**设其余属性：这些 setter 都转发到 cell 上，
            #    顺序反了会把刚设好的打在旧 cell 上（贴顶那个毛病就回来了）。
            fld.setCell_(_make_center_cell().alloc().init())
        except Exception as e:                            # noqa: BLE001
            print(f"⚠ 输入框居中 cell 装不上({str(e)[:40]})；退回默认（文字会贴顶）")
        fld.setEditable_(True); fld.setSelectable_(True)
        fld.setBezeled_(False); fld.setBordered_(False)
        fld.setDrawsBackground_(False)
        # ⚠️⚠️ **环的类型挂在 cell 上** —— 上面那句 `setCell_()` 会把刚设好的
        #    `NSFocusRingTypeNone` 一起换掉（新 cell 的默认是 `Default`＝蓝环照画）。
        #    所以这一步必须放在**换 cell 之后**（2026-10-17 是本文件那条
        #    「窗口里所有输入框都没有系统环」的判据抓出来的：两格外壳都对、
        #    环类型却是 0）。
        panel.no_focus_ring(fld)
        fld.setFont_(_ui_font(12.5))
        fld.setTextColor_(self._NSColor.whiteColor())
        fld.setMaximumNumberOfLines_(1)
        fld.setLineBreakMode_(self._trunc)
        fld.setStringValue_(str(value or ""))
        box.addSubview_(fld)
        self._card_host().addSubview_(box)
        self._card_blocks.append(box)
        self._targets.append(box)                         # 强引用（同其他子视图）
        return box, fld


    def _card_defer(self) -> None:
        """把「重画当前卡片」排到**下一帧**（`pump` 里消费）。

        ⚠️ 为什么必须延迟：重画会 `removeFromSuperview` 掉整张卡的所有子视图，
           而这条路的入口常常是**这些子视图自己的点击回调**（「记下」「类型 chip」
           「忽略」）—— 在派发事件的回调里把视图拆掉是踩钢丝。排到下一帧就没有
           这个问题，代价是 ≤ 一帧（空闲档 0.1 s）的视觉延迟。
        """
        self._card_redo = True
        self._mark_dirty(urgent=True)

    def _card_refill(self) -> None:
        """按 `_card_kind` 重画当前卡片（`_card_defer` 的落点）。"""
        k = self._card_kind
        if not k:
            return
        if k == "duty":
            it = self._duty_get(self._duty_open_id)
            if it is None:
                self._card_close()
            else:
                self._duty_card_fill(it)
        elif k == "wrapup":
            self._wrapup_card_fill()
        elif k == "recap":
            self._recap_fill()

    def _card_done(self) -> None:
        """一块卡片内容填完了：摆一次 frame + 标脏（**每个 fill 的最后一步**）。

        ⚠️ 忘了它 = 卡片空白（子视图都造好了、frame 还停在 0×0）—— 实测踩过一次。
        """
        self._card_relayout()
        self._mark_dirty(urgent=True)

    @staticmethod
    def _text_baseline_off(view, height: float) -> float:
        """单行文本框里**基线**相对 frame 底边的偏移（AppKit 的 drawing rect + 字体 ascent）。

        ⚠️ 不能按 `ascender` 硬算：输入框换了居中 cell 之后行盒被摆到中线，基线跟着下移
           （实测 6.64 + 11.9 = 18.5，而不是 11.9）——「推算」那行要跟框内文字对齐，
           就得按**同一个口径**量。
        """
        try:
            from AppKit import NSMakeRect
            r = view.cell().drawingRectForBounds_(
                NSMakeRect(0.0, 0.0, max(20.0, float(view.frame().size.width)),
                           float(height)))
            return float(r.origin.y) + float(view.font().ascender())
        except Exception:                                 # noqa: BLE001
            try:
                return float(view.font().ascender())
            except Exception:                             # noqa: BLE001
                return float(height) / 2.0

    def _card_icon_w(self, blk) -> float:
        """块前面那个小图标占的横向（图标 + 间距）；没有图标 → 0。

        ⚠️ 量高与摆位**必须同一个口径**：量字时按整宽算、摆位时缩了 16pt，
           折行点就不同 → 卡片高度会差一行（底部那行被裁）。
        """
        return (float(CARD_SYMBOL_PT) + 2.0 + 5.0) if blk.get("icon") else 0.0

    def _card_block_h(self, blk, w: float) -> float:
        """一个块要占多高（px）。**按宽度备忘**在块自己身上（`h` / `h_w`）。

        ⚠️ 为什么备忘：`_card_relayout` 每帧都被 `_layout` 叫（上课时转录还在流，每帧都
           有 flush）—— 折行量字（`_measure_text_h`）不便宜，而卡片开着的时候块是**死的**
           （只在重画时整批重建）。宽度变了（拖窗口）才重算。
        """
        v = blk["view"]
        if blk["wrap"]:
            w = max(40.0, w - self._card_icon_w(blk))
            if blk.get("h_w") != round(w, 1):
                try:
                    attr = blk.get("attr")
                    if attr is not None:
                        h = float(_measure_attr_h(attr, w))
                    else:
                        h = float(_measure_text_h(str(v.stringValue() or ""), w, v.font()))
                except Exception:                         # noqa: BLE001
                    h = CARD_LINE_SZ
                blk["h_w"] = round(w, 1)
                blk["h"] = max(h, _card_line_h(v.font()))
            return float(blk["h"])
        if blk["kind"] == "field":
            return CARD_BTN_H
        return _card_line_h(v.font())

    def _card_natural_h(self, w: float, pending, footer) -> float:
        """整张卡**内容自然高度**（含内边距与页脚）—— 卡片高度跟着内容走（作者 2026-10-17）。

        ⚠️ 和 `_card_relayout` 用**同一个** `_card_block_h`：两处各算一套高度的话，
           卡片高度与内容会差一两个像素，看起来像"底下永远悬着一条空白"。
        """
        h = 2 * CARD_PAD
        for i, blk in enumerate(pending):
            kind = blk["kind"]
            if kind == "hdr_action":
                continue
            if kind == "sub" and not self._card_sub_text:
                continue
            if kind in ("chips", "buttons"):
                h += CARD_BTN_H + 2.0
                continue
            if kind == "duty_row":
                h += CARD_DUTY_ROW_H + 1.0
                continue
            v = blk["view"]
            if v is None:
                continue
            # ⚠️ 与 `_card_relayout` 同一份规则：分区标题之上多留 `CARD_LABEL_GAP`
            h += self._card_block_h(blk, w) + 2.0 + (
                CARD_LABEL_GAP if (kind == "label" and i > 0) else 0.0)
        h += CARD_FOOTER_H if footer is not None else 0.0
        return h

    def _card_plan(self) -> dict:
        """卡片 + 字幕区的**唯一一份几何**（作者 2026-10-17「上卡下字幕」）。

        返回 `{}`（没卡）或：

        | 键 | 是什么 |
        |---|---|
        | `card` | 卡片外框（面板坐标，钉转录区**顶边**） |
        | `doc_h` | 卡片**内容文档**高度（高过视口 = 卡片内部可以滚） |
        | `clip_h` | 内容视口高（= 卡片高 − 上下内边距 − 页脚） |
        | `shift` | 文档坐标 = 卡片坐标 + `shift`（页脚高；没页脚是 0） |
        | `pending` / `footer` | 摆块用的两份清单（页脚已从 `pending` 里摘出来） |

        ⚠️ **只有这一处**算「卡片多高、字幕让出多少」—— `_layout`（摆转录区）与
           `_card_relayout`（摆卡片）都问它。两处各算一套的话，卡片底与字幕顶会差
           几个像素（那种"底下悬着一条空白"的毛病作者已经点过一次）。
        ⚠️ 上限两条一起管：**转录区的 `CARD_MAX_FRAC`** 与 **至少留下
           `CARD_SUB_ROWS_MIN` 行字幕**（连 `CARD_SUB_GAP` 一起算）—— 超过哪条都
           在卡片**内部**滚，窗口不伸缩。
        """
        if self._card_view is None or not self._card_kind:
            return {}
        from AppKit import NSMakeRect
        region = max(1.0, float(getattr(self, "_scroll_h", 0.0) or 0.0))
        W = float(self._width) - 2 * PAD
        w = max(60.0, W - 2 * CARD_PAD)
        pending = list(self._card_pending)
        footer = None
        if pending and pending[-1]["kind"] == "buttons" and pending[-1]["buttons"]:
            footer = pending.pop()
        natural = self._card_natural_h(w, pending, footer)
        rows_h = CARD_SUB_ROWS_MIN * max(1.0, float(getattr(self, "_row_h", 0.0) or 1.0))
        cap = min(CARD_MAX_FRAC * region, region - rows_h - CARD_SUB_GAP)
        h = min(natural, max(CARD_MIN_H, cap))
        shift = CARD_FOOTER_H if footer is not None else 0.0
        clip_h = max(1.0, h - 2 * CARD_PAD - shift)
        # ⚠️ 文档坐标 = **内容盒**（不含上下内边距 —— 那两条内边距由视口在卡片里的
        #    位置实现）。这样"装得下"时 `doc_h == clip_h`，**一点滚动量都没有**；
        #    若把内边距也算进文档，装得下的卡也能多滚 2×CARD_PAD（拍图里看到过
        #    "内容明明不长却停在半中间"）。
        content_h = max(0.0, self._card_natural_h(w, pending, None) - 2 * CARD_PAD)
        doc_h = max(clip_h, content_h)
        return {"card": NSMakeRect(PAD, float(self._scroll_y) + region - h, W, h),
                "doc_h": doc_h, "clip_h": clip_h, "shift": shift,
                "x": CARD_PAD, "w": w, "pending": pending, "footer": footer}

    def _card_sub_h(self) -> float:
        """字幕区**此刻**该多高：卡片开着就让出「卡片 + 间距」，否则是整段转录区。

        （`_layout` 每帧问它一次；算术在 `_card_plan` 里，只有那一份。）
        """
        plan = self._card_plan()
        if not plan:
            return max(1.0, float(getattr(self, "_scroll_h", 0.0) or 0.0))
        return max(0.0, float(self._scroll_h) - plan["card"].size.height - CARD_SUB_GAP)

    def _card_scroll_to_top(self, doc_h: float, clip_h: float) -> None:
        """卡片内部滚回**顶部**（非翻转坐标系：origin.y = 0 是底部，顶部 = docH − 视口高）。"""
        try:
            clip = self._card_scroll.contentView()
            clip.scrollToPoint_((0.0, max(0.0, float(doc_h) - float(clip_h))))
        except Exception:                                 # noqa: BLE001
            pass

    def _card_relayout(self) -> None:
        """把已加的块自上而下摆成 frame，**并定卡片自己的 frame**（`_layout` 每帧叫它）。

        ⚠️ 卡片位置与大小**只由 `_card_plan` 写**（`_layout` 那边只摆转录区）：高度 =
           min(内容自然高, 上限)，钉在转录区**顶边**往下长。
        ⚠️ 内容挂在卡片**内部**的滚动文档上（`_card_host()`）：高过视口就在卡里滚，
           不再"整块藏掉"（作者 2026-10-17「上卡下字幕」）。
        ⚠️ **最后一行按钮钉在卡片底部**（`CARD_FOOTER_H`，挂在 `_card_view` 上而不是
           文档上）：内容滚它不滚 —— 把出口裁掉等于把人关在卡片里（实测踩过一次）。
        """
        plan = self._card_plan()
        if not plan:
            return
        from AppKit import NSMakeRect
        self._card_view.setFrame_(plan["card"])
        # ⭐ 字幕区跟着卡片的**实际高度**走（内容一变就重摆 —— 卡片变高，字幕区当场缩，
        #    不能等到下一帧 `_layout`）。算术只有 `_card_sub_h` 一份。
        self._tv.set_frame(float(self._scroll_y), self._card_sub_h())
        if self._card_scroll is not None and self._card_doc is not None:
            self._card_scroll.setFrame_(
                NSMakeRect(0.0, CARD_PAD + plan["shift"],
                           plan["card"].size.width, plan["clip_h"]))
            self._card_doc.setFrame_(
                NSMakeRect(0.0, 0.0, plan["card"].size.width, plan["doc_h"]))
            if self._card_scroll_top and plan["pending"]:
                # ⚠️ 只在**有内容**时滚这一次并清标记：开卡那一帧 `_layout` 先跑一遍
                #    （块还没加进来、文档高度≈0），提前清掉的话内容进来时就不滚了 ——
                #    表现为"卡片一开就停在半中间"（2026-10-17 拍图抓到的）。
                self._card_scroll_to_top(plan["doc_h"], plan["clip_h"])
                self._card_scroll_top = False     # 只滚这一次：之后用户滚到哪就是哪
        x = plan["x"]
        w = plan["w"]
        pending = plan["pending"]
        footer = plan["footer"]
        H = plan["doc_h"]
        y = H                                # ⚠️ 文档 = **内容盒**：块的上下内边距由视口
        bottom = 0.0                         #    在卡片里的位置实现（见 `_card_plan`）
        for i, blk in enumerate(pending):
            kind = blk["kind"]
            if kind == "sub" and not self._card_sub_text:
                continue
            v = blk["view"]
            if kind == "chips":
                y = self._card_place_chips(blk, x, y, w, bottom)
                continue
            if kind == "buttons":
                y = self._card_place_buttons(blk, x, y, w, bottom)
                continue
            if kind == "duty_row":
                y = self._card_place_duty_row(blk, x, y, w, bottom)
                continue
            if kind == "hdr_action":
                continue                 # 跟标题同一行，由标题那一块摆（见下面「标题块」）
            if v is None:
                continue
            if kind == "label" and i > 0:
                y -= CARD_LABEL_GAP      # 分组靠间距（与 `_card_natural_h` 同一条规则）
            h = self._card_block_h(blk, w)
            y -= h
            if y < bottom:
                # ⚠️ 到这儿的块**不该存在**（文档高度就是内容自然高，摆得下）——
                #    真到了只可能是高度算术与摆放算术分了家：藏掉它、别在旧 frame
                #    上露半行。作者 2026-10-17 之后正常路径靠**卡片内部滚动**兜住。
                try:
                    v.setHidden_(True)
                    if blk["extra"] is not None:
                        blk["extra"].setHidden_(True)
                except Exception:                         # noqa: BLE001
                    pass
                continue
            v.setHidden_(False)
            if kind == "title":
                # 标题那一行右上角可能有小动作（「收起」）—— 跟标题同一行、贴右
                act = getattr(self, "_card_hdr_act", None)
                aw = 0.0
                if act is not None and act.get("view") is not None:
                    aw = self._card_text_w(act["view"], act["text"]) + 16.0
                    ah = _card_line_h(act["view"].font())
                    act["view"].setHidden_(False)
                    act["view"].setFrame_(((x + w - aw + 8.0, y + (h - ah) / 2.0),
                                           (aw - 8.0, ah)))
                    if act["extra"] is not None:
                        act["extra"].setHidden_(False)
                        act["extra"].setFrame_(((x + w - aw, y), (aw, h)))
                v.setFrame_(((x, y), (max(60.0, w - aw), h)))
                y -= 2.0
                continue
            if kind == "field":
                # ⚠️ 宽度：标题满行；**日期按内容定宽**（`CARD_DATE_W`）——「不知道要填
                #    多少」的暗示来自一个拉满整行的框（HIG › Text fields：match the size
                #    of a text field to the quantity of anticipated text）。
                fw = CARD_DATE_W if blk["key"] == "date" else w
                fw = min(fw, w)
                v.setFrame_(((x, y), (fw, h)))
                # 字段在内缩 `FIELD_PAD_X` 处的整高：外壳画底、字段自己不带底
                blk["fld"].setFrame_(((FIELD_PAD_X, 0.0),
                                      (max(20.0, fw - 2.0 * FIELD_PAD_X), h)))
                if blk["side"] and blk["extra"] is not None:
                    side = blk["extra"]
                    sh = _card_line_h(side.font())
                    # ⭐ 与框内文字**同一基线**（作者 2026-10-17：原来低了约 4pt）——
                    #    两边的基线都按 `_text_baseline_off` 量，不靠"frame 居中"碰运气。
                    fld_y = float(blk["fld"].frame().origin.y)
                    # ⚠️ 两个口径各让一半：**基线**对齐是"读起来同一行"（作者点名的判据），
                    #    **中线**对齐是"看起来居中"（字号差了 2pt，两个不可能同时为零）。
                    #    各偏 ~0.5pt，两个判据都稳在 ≤1pt 以内。
                    # ⚠️ `fld.frame()` 是**相对外壳**的（外框内 y=0），要加回外框在卡里的 y
                    sy_base = (y + fld_y + self._text_baseline_off(blk["fld"], h)
                               - self._text_baseline_off(side, sh))
                    sy_center = (y + h / 2.0 - sh / 2.0)
                    sy = (sy_base + sy_center) / 2.0
                    side.setHidden_(False)
                    side.setStringValue_(blk["side"])
                    side.setFrame_(((x + fw + 8.0, sy),
                                   (max(40.0, x + w - (x + fw + 8.0)), sh)))
                elif blk["extra"] is not None:
                    blk["extra"].setHidden_(True)
                y -= 2.0
                continue
            icon = blk.get("extra") if blk.get("icon") else None
            if icon is not None:
                # 小图标：与文字同一色阶。单行**垂直居中**；折行的块**贴第一行**
                # （多行说明的图标居中会飘在中间那行旁边，读起来像少了半个字）。
                iw = float(CARD_SYMBOL_PT) + 2.0
                iy = y + h - iw if blk["wrap"] else y + (h - iw) / 2.0
                icon.setHidden_(False)
                icon.setFrame_(((x, iy), (iw, iw)))
                tx = x + iw + 5.0
                v.setFrame_(((tx, y), (max(60.0, x + w - tx), h)))
            else:
                v.setFrame_(((x, y), (w, h)))
            y -= 2.0
        if footer is not None:
            # ⚠️ `host=self._card_view`：页脚**不**进滚动文档 —— 永远钉在卡片底部。
            self._card_place_buttons(footer, x, CARD_PAD + CARD_FOOTER_H, w, CARD_PAD,
                                     host=self._card_view)

    def _card_place_chips(self, blk, x, y, w, bottom: float = CARD_PAD) -> float:
        """类型胶囊那一行：`考试 / 作业截止 / 调课 / 其他`。

        ⭐ 与按钮**同一个工厂**（`_card_button`）：选中 = `chip-on`（**primary 的填充** +
        更亮的描边 + Medium），没选中 = `chip-off`。文字居中与左右留白由工厂保证 ——
        这里只摆位，一个像素都不自己算。
        """
        row_h = CARD_BTN_H
        y -= row_h
        if y < bottom:
            return y
        if blk["extra"] is None:
            blk["extra"] = []
            for name in (blk["chips"] or []):
                btn = self._card_button(
                    str(name), "chip-off",
                    lambda n=name, b=blk: (b["on_pick"](n) if b["on_pick"] else None))
                blk["extra"].append([btn, str(name)])
        cx = x
        for btn, name in blk["extra"]:
            bw = self._card_button_w(btn, name)
            if cx + bw > x + w:
                btn.setHidden_(True)
                continue
            btn.setHidden_(False)
            btn.setFrame_(((cx, y), (bw, row_h)))
            self._card_btn_style(btn, "chip-on" if name == str(blk["chosen"])
                                 else "chip-off")
            cx += bw + CARD_BTN_GAP
        return y - 2.0

    def _card_place_buttons(self, blk, x, y, w, bottom: float = CARD_PAD, *,
                            host=None) -> float:
        """按钮那一行。

        ⭐ 每颗按钮的层级由**它自己声明**（`card_button_specs`）→ 工厂 `_card_button`：
        `primary` = 有底的胶囊、`secondary` = ghost、`plain` = 纯文字。
        ⚠️ 这里**不许**再出现「第一个 = 主按钮」那种按位置猜的写法（作者 2026-10-17）。
        """
        specs = card_button_specs(blk["buttons"])
        if not specs:
            return y
        y -= CARD_BTN_H
        if y < bottom:
            return y
        if blk["extra"] is None:
            blk["extra"] = []
            for label, code, role in specs:
                btn = self._card_button(
                    label, role,
                    lambda c=code, b=blk: (b["on_act"](c) if b["on_act"] else None),
                    host=host)
                blk["extra"].append([btn, str(label), str(code), str(role)])
        row_rects = blk.setdefault("rows", [])
        del row_rects[:]
        right = str(blk.get("align") or "left") == "right"
        # ⭐ 贴右时从右缘往左摆（第一颗仍是最左边那颗）—— 与行内按钮同一条右缘。
        placed = []
        bx = x + w if right else x
        for btn, label, _code, _role in blk["extra"]:
            bw = self._card_button_w(btn, label)
            if right:
                bx -= bw
                if bx < x:
                    btn.setHidden_(True)
                    continue
                placed.append((btn, bx, bw))
                bx -= CARD_BTN_GAP
            else:
                if bx + bw > x + w:
                    btn.setHidden_(True)
                    continue
                placed.append((btn, bx, bw))
                bx += bw + CARD_BTN_GAP
        for btn, px, bw in placed:
            btn.setHidden_(False)
            btn.setFrame_(((px, y), (bw, CARD_BTN_H)))
            row_rects.append((px, y, bw, CARD_BTN_H))
        return y - 2.0

    def _card_place_duty_row(self, blk, x, y, w, bottom: float = CARD_PAD) -> float:
        """收尾汇总里的一行：类型 · 标题 · 日期（+ 原话小字）+「记下 / 忽略」。

        ⚠️ 视图**只造一次**（缓存在 `blk["extra"]`）—— 本函数每帧都被 `_card_relayout`
           叫；上一版每帧新建一批标签，几秒就叠出几十层（作者看到的「两行高的方块」
           就是层叠 + 旧口径的高度一起造出来的）。
        按钮与**整行**垂直居中（两侧文字是两行，居中是这一行看起来最稳的锚）。
        """
        import duty as _duty
        item = blk["duty_row"]
        row_h = CARD_DUTY_ROW_H
        y -= row_h
        if y < bottom:
            return y
        if blk["extra"] is None:
            head = self._card_new_label(CARD_TEXT_SZ, 0.90)
            quote = self._card_new_label(CARD_META_SZ, CARD_META_ALPHA)
            btns: dict = {}
            if item.get("action") == "pending":
                for label, act, role in card_button_specs(
                        (("记下", "save", "primary"), ("忽略", "ignore", "plain"))):
                    btns[act] = self._card_button(
                        label, role,
                        lambda a=act, it=item: self._wrapup_act(a, it.get("id") or ""))
            else:
                tag = self._card_new_label(11.5, 0.45)
                tag.setStringValue_("已记" if item.get("action") == "saved" else "已忽略")
                btns["tag"] = tag
            blk["extra"] = {"head": head, "quote": quote, "buttons": btns}
        v = blk["extra"]
        when = _duty.fmt_when(item)
        v["head"].setStringValue_(
            f"{item.get('type') or '其他'} · {item.get('title') or ''}"
            + (f"　{when}" if when else ""))
        v["quote"].setStringValue_(
            f"“{_duty.clean_quote(item.get('quote') or '', limit=56)}”"
            + (f" · {item.get('t')}" if item.get("t") else ""))
        btns = v["buttons"]
        order = [k for k in ("save", "ignore") if k in btns] or ["tag"]
        widths = {}
        for k in order:
            widths[k] = (self._card_button_w(btns[k], btns[k].title())
                         if k != "tag" else 60.0)
        bx = x + w
        placed = []
        for k in reversed(order):             # 从右往左摆（右对齐）
            bw = widths[k]
            bx -= bw
            placed.append((k, bx, bw))
            bx -= CARD_BTN_GAP
        btn_left = bx + CARD_BTN_GAP
        mid_y = y + (row_h - CARD_BTN_H) / 2.0
        for k, px, bw in placed:
            b = btns[k]
            b.setHidden_(False)
            if k == "tag":
                th = _card_line_h(b.font())
                b.setFrame_(((px, y + (row_h - th) / 2.0), (bw, th)))
            else:
                b.setFrame_(((px, mid_y), (bw, CARD_BTN_H)))
        text_w = max(60.0, btn_left - x - 8.0)
        v["head"].setFrame_(((x, y + row_h - 18.0), (text_w, 16.0)))
        v["quote"].setFrame_(((x, y + 1.0), (text_w, 14.0)))
        blk["mid"] = y + row_h / 2.0       # 这一行的**垂直中线**（按钮的 midY 要对上它）
        return y - 1.0

    def _card_text_w(self, lbl, text: str) -> float:
        try:
            import AppKit
            size = AppKit.NSString.stringWithString_(str(text)).sizeWithAttributes_(
                {AppKit.NSFontAttributeName: lbl.font()})
            return float(size.width)
        except Exception:                                 # noqa: BLE001
            return float(len(str(text))) * 7.0

    def _fold_for_outline(self, text) -> list:
        """纲要的折行 —— 包 `_answer_fits` / `_answer_split_to_fit`。

        ⚠️ 那两个只读 `self._tv.text_width()` 与 `self._answer_font`，
           **不读写任何可变的 `_answer_*` 状态**（2026-09-30 核实）→ 复用是安全的。
           **这层包装也照办**：一旦这儿写了 `_answer_*`，纲要和答案就会互相踩。
        """
        return fold_rows(text, self._answer_fits, self._answer_split_to_fit)

    def _build_rows(self) -> list:
        """按**当前宽度**把 `_outline` 渲染成行。⚠️ 换宽度时要**重新调它**（见 `_sync_panel_size`）。"""
        return build_outline_rows(self._outline, self._outline_seen_t,
                                  self._trans_mode, self._fold_for_outline)

    def _scroll_outline_to_divider(self) -> None:
        """滚到「上次看到这里」那条；**没有就滚到顶**（计划 §9.6）。

        ⚠️ 文案取自 `OUTLINE_DIVIDER`（唯一定义点）—— 两处各写一遍的话，
           改一处文案滚动就会**静默失灵**（找不到 → 悄悄退化成滚到顶）。
        ⚠️⚠️ **滚完必须让 `tv` 标脏**（2026-09-30 实测，**忘了会整屏空白**）：
           两个滚动方法都会**回写** `_expected_origin`（那是防「程序滚动被
           `tick()` 误判成用户滚动、把跟随关掉」的，计划 §9.6 也这么要求），
           代价是 **`tick()` 随后看不出视口动过** → 那条重算回收池的分支进不去
           → 槽位停在**滚动前**的 level 区间上。
           实测：视口在 `y=1434`（文档顶），槽位却摆 `level 0–6`（文档底）
           → **一个槽位都不在可视区里，屏上什么都没有**。
           加这一句之后槽位落到 `20–24` ✅。
        ⚠️ 修在**这里**而不是 `transcript_view`：那是答案接管也在用的共享路径，
           在那边加一句会同时改掉答案的行为 —— 本计划不该顺手扩大改动面。
        """
        hit = next((i for i, (big, _s) in enumerate(self._outline_snapshot)
                    if big == OUTLINE_DIVIDER), None)
        if hit is None:
            self._tv.scroll_to_top()
        else:
            self._tv.scroll_to_index(hit)
        self._tv.mark_dirty(urgent=True)

    def _chapter_bar_text(self) -> str:
        """章节条那一行。**永远不返回空串** —— 它是**入口**，入口第一职责是能被找到。

        ⚠️ 用**开始时间**而不是"已进行 N 分钟" —— 那样**不需要定时刷新**
           （计划 §9.8 明写）。每分钟重画一次顶栏是白烧电、还会让文字跳。
        ⭐ 三档（作者 2026-09-30 拍板的「实时总结」）：
           有章节 → `实时总结  最新一章标题 · 10:09 起`
           有窗口没章节 → `实时总结  当前主题 · 10:09 起`
        ⭐ 2026-12-10 Owen 定：标题跟右栏同一条排法 —— 有中文用中文、「只看英文」档才用英文
           （原来永远用英文标题 + 英文 since + 精确到秒，中文界面里夹一句英文）；时间只留到分钟。
           什么都没有 → `实时总结`（**占位入口**，别让开课头几分钟找不到它；左边分栏小图标说明它能点。
           11-17 Owen：「点这里那三个字可以不要」—— 能简洁就简洁）
        ⭐ 2026-11-17 换皮：`▸` 换成左边的分栏小图标（`_split_icon`）；开头「实时总结」画暗一档
           （`_chapter_attr`），标题亮一档 —— 照 Owen 认可的稿。
        ⚠️ 第三档那句是**用户指引**，不是信息（作者 2026-09-30 追加）：
           「第一次打开还没有总结的时候显示 AI 实时总结点这里，直到有总结信息再替换掉」。
           所以要写清**功能名 + 动作**，光写「实时总结」看不出它可点。
        """
        chs = list((self._outline.get("chapters") or {}).values())
        # ⚠️ 2026-10-14 不再画「有新章节」的 ● —— 它和左边「在听」小点长得一样，两颗点同时亮
        #    分不清谁是谁（作者实测）。新章节靠章节条自己的标题换掉来提示；`_outline_new`
        #    这个状态仍照旧维护（R 测试钉着它的判据），只是不上屏。
        dot = ""
        # getattr：单测用只带 `_outline` 的假 self 调这个方法（见 test_live_summary ㊲）
        only_en = getattr(self, "_trans_mode", "both") == "en"

        def _pick(zh, en):
            return (en if only_en else (zh or en)) or ""

        def _since(t):
            return f" · {str(t)[:5]} 起" if t else ""

        if chs:
            c = max(chs, key=lambda x: (x.get("t0") or ""))
            return f"{dot}{CHAPTER_LEAD}{_pick(c.get('title_zh'), c.get('title')) or '（无标题）'}{_since(c.get('t0'))}"
        wins = self._outline.get("windows") or []
        topic = _pick(wins[-1].get("topic_zh"), wins[-1].get("topic")) if wins else ""
        if not topic:
            # ⭐ **还没有内容时也要有入口**（作者 2026-09-30）：
            #    原来返回空串 → 整条**隐藏** → 开课头几分钟**根本找不到入口**
            #    （实测反馈：「我进去没有看到面板」）。
            #    ⚠️ 它是**入口**，不是"信息" —— 入口的第一职责是**能被找到**。
            #    ⚠️ 面板窄时会被尾部截断（`▸ AI 实时总…`）—— 那是**既有行为**
            #       （有标题那两档一样会截），不单独为它放宽 90px 的门槛。
            return f"{dot}{CHAPTER_LEAD.strip()}"
        return f"{dot}{CHAPTER_LEAD}{topic}{_since(wins[-1].get('t'))}"

    def _on_chapter_click(self) -> None:
        """章节条被点 → 开关纲要。**主入口**（计划 §9.9）。

        ⚠️ 走 toggle 而不是 open —— 再点一下要能收起来，否则用户被关在里面出不去。
        ⭐ 2026-11-17 起章节条开关的是**右栏实时总结**（Owen：纲要并进总结）。
           课务 / 断档 / ❓ 标记都已进右栏；菜单栏那一项也改成开右栏。旧纲要代码还在，但已没有入口。
        """
        self._toggle_split()

    def _toggle_split(self) -> None:
        """开 / 关右栏。面板往右长 `PANE_W`（放不下就整体左移；屏太窄就压右栏）。"""
        import summary_pane as _sp
        if lang_gate.no_llm(self._trans_mode) and not self._split_on:
            return                       # 不调模型的档没有总结 —— 与纲要同一判据
        self._note("split")
        from AppKit import NSScreen
        f = self._panel.frame()
        cap_w = self._width
        if not self._split_on:
            pane_w = _sp.PANE_W
            x = f.origin.x
            scr = self._panel.screen() or NSScreen.mainScreen()
            if scr is not None:
                vis = scr.visibleFrame()
                room = vis.size.width - 40
                pane_w = max(200.0, min(pane_w, room - cap_w))
                right = vis.origin.x + vis.size.width - 20
                if x + cap_w + pane_w > right:
                    x = max(vis.origin.x + 20, right - cap_w - pane_w)
            self._split_x0 = f.origin.x             # 关上时还原（贴右边被左移过的话）
            self._split_on, self._pane_w = True, pane_w
            self._outline_new = False               # 章节条的小圆点 = 「有没看过的新章」→ 打开即看过
            self._pane.update(self._outline)
        else:
            # 打开时被左移过 → 回到原位；期间用户自己拖过窗口就尊重新位置（只在没动过时还原）
            x0 = getattr(self, "_split_x0", None)
            moved = getattr(self, "_split_x_open", None)
            x = x0 if (x0 is not None and moved is not None and abs(f.origin.x - moved) < 0.5) else f.origin.x
            self._split_on, self._pane_w = False, 0.0
        self._pane.set_visible(self._split_on)
        self._programmatic_resize = True
        try:
            self._panel.setContentMinSize_((MIN_WIDTH + self._pane_w, self._min_height()))   # 先放宽下限再缩
            self._panel.setFrame_display_(((x, f.origin.y), (cap_w + self._pane_w, f.size.height)), True)
        finally:
            self._programmatic_resize = False
        _fa = self._panel.frame()
        self._split_x_open = _fa.origin.x if self._split_on else None
        self._last_panel_size = (_fa.size.width, _fa.size.height)
        self._width = _fa.size.width - self._pane_w
        self._layout()
        if self._split_on:
            self._pane.text.scrollToEndOfDocument_(None)
        self._mark_dirty(urgent=True)

    def _toggle_outline(self) -> None:
        """纲要的主入口（章节条 / 菜单栏都调它）。

        ⚠️ **不调模型的档直接返回** —— 和章节条隐藏、菜单项置灰是**同一个判据**，
           三处必须一致；否则点了没反应，用户会以为功能坏了。
        """
        if lang_gate.no_llm(self._trans_mode):
            return
        self._note("outline")          # ⭐ 采集面 ⑦：纲要被打开/关掉了几次
        if self._outline_on:
            self._close_outline()
        else:
            self._open_outline()

    def _open_outline(self) -> None:
        """打开纲要。⚠️ **下面四步的顺序有语义，别调换。**"""
        # ① 答案接管正在显示 → 先清掉。
        #    `_clear_answer` 只清**屏上**的答案，`main.py` 里的问答历史不受影响。
        if self._answer_on:
            self._clear_answer()
        # ② **用当前宽度**生成快照
        self._outline_snapshot = self._build_rows()
        # ③ ⚠️ **然后**才更新 `seen_t` —— 顺序反了的话，快照会拿**新**值去画分隔线，
        #    于是「上次看到这里」永远落在最后一行（等于没有）。
        self._outline_seen_t = time.strftime("%H:%M:%S")
        # ④ 记下打开**之前**的档位；收起态先展开（纲要要的是一整屏）
        self._mode_before_outline = self._collapsed
        if self._collapsed:
            self._apply_mode(False)
        self._outline_on = True
        self._outline_new = False
        self._mark_dirty(urgent=True)

    def _close_outline(self) -> None:
        """关掉纲要。⚠️ 还原到**打开之前**那个档位，不是无条件收起。"""
        self._outline_on = False
        if self._collapsed != self._mode_before_outline:
            self._apply_mode(self._mode_before_outline)
        self._mark_dirty(urgent=True)

    def _answer_enter(self):
        """第一份答案内容到达 -> 进入接管(含自动展开)。"""
        if self._answer_on:
            return
        # ⚠️ **纲要开着时进来 = 让位，但别动尺寸**（计划 §9.4）：
        #    纲要已经把我们置成展开态了，所以还原点**直接继承它**
        #    （`_mode_before_outline`），并**跳过下面那次展开** ——
        #    `_apply_mode` 会取 NSScreen、重设全部 subview frame、整窗重绘，
        #    在白跑一次的同时还会把「打开纲要是收起态」那个记忆冲掉。
        if self._outline_on:
            self._outline_on = False
            self._mode_before_answer = self._mode_before_outline
            self._answer_on = True
            self._mark_dirty(urgent=True)
            return
        self._answer_on = True
        # 自动展开到既有的"展开态"(屏可见高 60%, 与 ▾ 展开 是同一个状态)。
        # ⚠️ **只在接管开始与结束时改窗口尺寸**: _apply_mode 会取 NSScreen、重设全部
        # subview frame、setFrame_display_(窗口 resize + 整窗重绘), 并让转录池按新高度
        # 重建 —— 按 token 调它等于每个增量把整个面板重建一次。
        # 用户原来的收起/展开选择记下来, 退出接管时还原。
        self._mode_before_answer = self._collapsed
        if self._collapsed:
            self._apply_mode(False)

    def _clear_answer(self):
        """退出接管: 清答案缓冲 + 还原面板状态 + 字幕重现(「字幕」按钮走这里)。

        **字幕不会丢** —— 这是接管方案的核心安全性质: _history 只由 finalize() 追加
        （外加跨段半句合并 `replace_merge` 按身份原地改两行，也走同一个 list），
        _render 从不碰它, 所以接管期间到达的句子一直在后台累积, 这里只是把渲染源
        换回它, 停下期间的字幕会一次性全部出现。"""
        if not self._answer_on and self._tv_mode == "cap":
            return
        self._answer_on = False
        self._answer_reset()
        if self._collapsed != self._mode_before_answer:
            self._apply_mode(self._mode_before_answer)
        self._mark_dirty(urgent=True)

    def _answer_reset(self):
        self._answer_text = ""
        self._answer_rows = []
        self._answer_pend = ""
        self._answer_fold = 0
        self._answer_pr = []
        self._answer_pw = []
        self._answer_finished = False

    def _answer_refold(self) -> None:
        """按**当前宽度**把答案重新折一遍。宽度变化时调用(见 _sync_panel_size)。

        只清折行产物, 不动 `_answer_text` —— 它是重折的输入, 也是 answer_done 对账
        的真源。实现上就是把它清空再喂回去, 复用 `_answer_feed` 这一条路径,
        不另写一套折行逻辑。
        """
        if not self._answer_on or not self._answer_text:
            return
        text = self._answer_text
        self._answer_rows = []
        self._answer_pend = ""
        self._answer_fold = 0
        self._answer_pr = []
        self._answer_pw = []
        self._answer_text = ""
        # ⚠️ `flush` 必须跟"答案流完了没"走，**不能恒为 True**：
        # 这个函数会在**流式期间**被触发（用户读答案时拖窗口改宽度 → _sync_panel_size
        # → 这里）。`flush=True` 会把**还在流式中的最后一行**当成已闭合提交，于是
        # 下次增量到来时它只能另起一行 —— 被 SSE 切开的半截词（"regres" + "sion"）
        # 就这样变成屏上两行。
        # 流完时（_answer_finished）才该 flush，否则最后一行反而会悬着不落行。
        # (2026-09-24 OCR 分块审计发现。)
        self._answer_feed(text, flush=self._answer_finished)

    def _answer_feed(self, delta: str, flush: bool = False):
        """把新到的答案文本喂进折行状态机。

        源行(模型输出的换行)一旦闭合就折成行**定稿**; 只有最后那条未闭合的源行会
        随增量重排, 而重排只从"还没落行的词"开始 —— 已闭合的行不再测量。
        (全量重排的代价是实测出来的: boundingRectWithSize_ 单次 66µs, 2000 字符的
         答案每来一个增量重排一次要 5-10ms, 而这是主线程 —— 它还背着音频循环。)"""
        if delta:
            self._answer_text += delta
            self._answer_pend += delta
        while True:
            raw = self._answer_take_closed_line(flush)
            if raw is None:
                break
            self._answer_commit_line(raw)
        self._answer_wrap_pending()

    def _answer_take_closed_line(self, flush: bool):
        """取出一条**已闭合的源行**原文(没有就 None), 并把它的词折进折行状态。"""
        s = self._answer_pend
        nl = s.find("\n", self._answer_fold)
        if nl < 0:
            if flush and s:
                nl = len(s)                   # 收尾: 结尾没有换行的那条也算闭合
            else:
                self._answer_fold_words()
                return None
        self._answer_pw.extend(s[self._answer_fold:nl].split())
        raw = s[:nl]
        self._answer_pend = s[nl + 1:]
        self._answer_fold = 0
        return raw

    def _answer_fold_words(self):
        """把未闭合区里的**完整词**折进 _answer_pw。

        ⚠️ 只折到最后一个空白为止: SSE 分片会把一个词切成两半, 把半个词当成一个
        词, 下一片到达时就会变成两个词("regres" + "sion")。"""
        s = self._answer_pend
        rest = s[self._answer_fold:]
        if rest and not rest[-1].isspace():
            j = max(rest.rfind(" "), rest.rfind("\t"))
            if j < 0:
                return
            rest = rest[:j + 1]
        if rest:
            self._answer_pw.extend(rest.split())
            self._answer_fold += len(rest)

    def _answer_commit_line(self, raw: str):
        """一条源行闭合: 把折好的词收成行, 提交进 _answer_rows。

        唯一的特例是 `EN：` 英文辅助行 —— 它是**上一行的小字**, 不是一张新卡片
        (这正是「中文为主 + 英文辅助」在行槽里的落法: 18pt 大字位 = 中文讲解,
        11pt 小字位 = EN：教授的原文措辞/术语)。"""
        self._answer_wrap_pending()           # 收尾时可能一次折进很多词, 先闭合能闭合的
        s = (raw or "").strip()
        pw = self._answer_pw
        pr = list(self._answer_pr)
        self._answer_pw, self._answer_pr = [], []
        if not s:
            return
        if s.startswith(GLOSS_PREFIX):
            rows = self._answer_rows
            if rows and not rows[-1][1]:
                rows[-1] = (rows[-1][0], s)
            else:
                rows.append((s, ""))          # 罕见: 没有上一行可挂 -> 自己占一行
            return
        if pw:
            # 到这里 pw 里的词必然**合起来放得下**: _answer_wrap_pending 只在
            # "下一个词加上去就放不下"时闭合, 而"单个词自己就放不下"的超长词
            # (长 URL / 长 CJK) 已经在 _answer_take_row 的空行分支里按字符切开了。
            pr.append(" ".join(pw))
        for r in pr:
            self._answer_rows.append((r, ""))

    def _answer_wrap_pending(self):
        w = self._answer_pw
        # ⚠️ 判据是 `while w` 而**不是** `while len(w) > 1`: 只剩一个词时，它也可能
        # 是"自己就放不下"的超长词(长 URL / 一长串 CJK)，必须交给 _answer_take_row
        # 切开；用 >1 会让它绕过 fit 判定，直接落到 _answer_commit_line 的
        # 无检查 append 上并被静默裁掉。单个放得下的词会让 _answer_take_row 返回
        # (None, w) 而正常 break —— 既不会提前闭合该等的行，也不会死循环。
        while w:
            row, rest = self._answer_take_row(w)
            if row is None:
                break
            self._answer_pr.append(row)
            w = rest
        self._answer_pw = w

    def _answer_take_row(self, words: list):
        """贪心收一行: 返回 (行文本, 剩余词); 还没法闭合就 (None, words)。

        ⚠️ 只在"下一个词已经到齐、且加上它就放不下"时才闭合 —— 文本只追加, 一个词
        一旦放不进当前行就**永远**放不进, 所以那一刻的 cur 就是定稿。于是每个词只
        参与一次测量, 增量代价与新增词数成正比, 不随答案总长增长。"""
        cur: list = []
        for i, w in enumerate(words):
            if not cur and not self._answer_fits(w):
                # ⚠️ 空行 + **单个词自己就放不下**。上面那条 `cur and ...` 判不到它
                # (cur 为空就直接 append)，于是这一行超出槽位会被**静默裁掉** ——
                # NSTextField 超过 maximumNumberOfLines 既不留省略号也不报错。
                # 实测触发阈值: 单个 token > 102 ASCII / > 68 CJK 字符
                # (长 URL、一长串汉字、无空格的语言都会踩到)。
                cut = self._answer_split_to_fit(w) or w[:1]   # 保底一个字符, 防死循环
                rest = w[len(cut):]
                return cut, ([rest] if rest else []) + words[i + 1:]
            cand = " ".join(cur + [w])
            if cur and not self._answer_fits(cand):
                return " ".join(cur), words[i:]
            cur.append(w)
        return None, words

    def _answer_split_to_fit(self, word: str) -> str:
        """把放不下的**无空格长词**按字符切成能放下的最长前缀(二分, O(log n) 次测量)。

        为什么是切而不是丢: 长 URL、长 CJK 串在课堂内容里真会出现(链接、引文、
        外文), 丢掉就是信息损失; 切开至少全都看得见。"""
        lo, hi, best = 1, len(word), 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if self._answer_fits(word[:mid]):
                best, lo = mid, mid + 1
            else:
                hi = mid - 1
        return word[:best]

    def _answer_fits(self, text: str) -> bool:
        """这段文本在当前文档宽度下折行后，**高度不超过 `ANSWER_TEXT_H`（45px）吗**。

        ⚠️⚠️ **判据是"高度"，不是"行数"**。这句 docstring 原来写的是
           「放得下 `ANSWER_MAX_LINES` 个视觉行吗」—— 而**全仓没有那个常量**
           （2026-09-30 现查；`ANSWER_TEXT_H = 45.0` 才是真实阈值，就在下面那行）。
           名字猜错的代价：后来者会去找一个不存在的旋钮，或者照 18pt 的字面去
           推"应该能放 N 行" —— 而真实上限是**量出来的像素高**，随字号/行距变。

        宽度取 TranscriptView 的**实测**文档宽度, 不是面板宽度猜出来的值: 展开态挂
        竖向滚动条时 clip 比面板窄十几 px, 猜宽了标签会静默裁掉第三行(NSTextField
        的 maxLines 超限既不留省略号也不报错 —— 见模块顶部那段)。"""
        if len(text) <= 24:
            # 最宽的字符在 18pt 下约 18px -> 24 字符 <= 432px, 一定只占一行。
            # 这是纯粹的快速路径: 它把大部分词从 66µs 的实测里省掉。
            return True
        try:
            h = _measure_text_h(text, self._tv.text_width() - 2.0, self._answer_font)
        except Exception:                     # noqa: BLE001
            return True                       # 量不出来就放行: 宁可多一行风险, 也别整段不显示
        return h <= ANSWER_TEXT_H

    def _answer_view_rows(self) -> list:
        """当前该渲染的行 = 已定稿行 + 未闭合源行的临时行。

        最后那行含尚未折行的残词(可能是个还没写完的词), 它就是打字机效果的来源。"""
        rows = list(self._answer_rows)
        rows.extend((r, "") for r in self._answer_pr)
        tail = " ".join(self._answer_pw)
        rest = self._answer_pend[self._answer_fold:].strip()
        if rest:
            tail = f"{tail} {rest}".strip()
        if tail:
            rows.append((tail, ""))
        return rows

    def _set_cached(self, key: str, lbl, text: str, *, fade: bool = False):
        """标签文本按 key 缓存, 相同就跳过写入。

        ⚠️ _render 每 16ms 就可能跑一次(答案流式期间每帧都会走到这), 而
        NSTextField.setStringValue_ 是 O(len) 的排版 + 重绘。与 transcript_view
        的槽位缓存同一个理由。"""
        if self._label_cache.get(key) == text:
            return
        if fade and key in self._label_cache:           # 首次写入不淡（那是开场，不是「换」）
            motion.fade_swap(lbl)
        self._label_cache[key] = text
        lbl.setStringValue_(text)

    # ---- 草稿的 2 行 roll-up ----
    def _set_draft_text(self, key, lbl, text: str, *, cjk: bool) -> None:
        """草稿槽位的文本写入。**改了前面已显示的词**时, 只让变化的那一段淡入。

        ⭐ C1/S2(报告 §5 · CHI EA 2023 的 Liu 等, **N=123**): 已显示的文字被改与
        疲劳/分心正相关; 只对**变化的 token**做平滑过渡, 未变的词一个都不动。
        退出条件(逐条都硬):
          · 末尾**纯追加** → 维持现状直接写(那是"长出来", 不是"被改");
          · 换行位置变了(`text_diff.same_breaks`) → 直接换(换行一动, 未变的词会整块
            搬到别的行上 —— 那正是同一篇点名的另一种分心);
          · `reduce_motion()` / 没人推帧(`_tv._animate_ok`) → 直接换。
        计数(「纯追加」/「改了前面的词」)进 `testmode` 现有的 block 机制 ——
        `self._note` 就是 `TestSession.note_ui`, 落进 `blocks.ui`, **不新开文件**。
        """
        if self._label_cache.get(key) == text:
            return
        old = self._label_cache.get(key) or ""
        self._label_cache[key] = text
        if old and text and old != text:
            appended = text.startswith(old)
            self._note("draft_append" if appended else "draft_rewrite")
            if not appended:
                runs = text_diff.diff_runs(old, text, cjk=cjk)
                if (runs and any(ch for _, ch in runs)
                        and self._draft_fade_ok()
                        and text_diff.same_breaks(old, text, runs)):
                    self._draft_rev[key] = (text, runs, self._clock())
                    self._draft_rev_paint(key, lbl)      # 立刻画出 α 起跑那一帧
                    return
        self._draft_rev.pop(key, None)
        # ⚠️ 无条件走普通串: 上一轮若停在属性串上, 这里一次 `setStringValue_` 就收回来
        #    (`setAttributedStringValue_` 会顶掉标签自己的字色/描边, 过渡态不能留)。
        lbl.setStringValue_(text)

    def _draft_fade_ok(self) -> bool:
        """这一次改字能不能做过渡: 有人逐帧推 tick(否则会停在半路) + 没开减弱动态效果。"""
        return self._tv._animate_ok() and not _reduce_motion()

    def _draft_rev_paint(self, key, lbl) -> None:
        """把「变化的那一段」按当前进度画出来; 走到头就换回普通串(过渡态只活 `STATE_S`)。

        ⚠️ `scripts/probe_motion.py` 的**腿③**会因为这个淡换看起来变差(帧数大幅超 8.3ms)
        —— 那是**紧循环里的时钟 artifact**: 那一腿用真时钟、每轮只花 ~0.02ms, 于是
        `STATE_S`(0.2s)要上万轮才走完, 淡换期间**每轮都重画**。真机上它只活 12 帧。
        本实现的每帧成本(实测, 本机): 构建属性串 0.025ms / 构建+写标签 0.029ms(最大 0.46);
        中文 diff 每次改字 **一次** 0.17ms。对照: 上滚那一支每帧 `_regeom` 0.073ms。
        """
        spec = self._draft_rev.get(key)
        if spec is None:
            return
        text, runs, t0 = spec
        a = motion.ease_out(motion.progress(t0, self._clock(), motion.STATE_S))
        if a >= 1.0:
            self._draft_rev.pop(key, None)
            lbl.setStringValue_(text)
            return
        lbl.setAttributedStringValue_(self._draft_rev_string(lbl, runs, a))

    def _draft_rev_normalize(self) -> None:
        """把还在淡换中的标签写回**普通串**（丢掉属性串）。

        ⚠️ 必须做: 属性串是**过渡态**, 留着它两个后果 —— ① 字色/描边不再是标签自己的;
        ② 更坏的是"文本没变"时 `_set_draft_text` 会**缓存命中直接返回**, 那一格就永久
        停在半透明的颜色上(见 `_render_draft` 让位淡出那一支)。
        """
        for key, lbl in (("draft", self._draft_lbl), ("draft_zh", self._draft_zh)):
            if key in self._draft_rev:
                self._draft_rev.pop(key, None)
                lbl.setStringValue_(lbl.stringValue())

    @staticmethod
    def _draft_rev_string(lbl, runs, a: float):
        """未变的 run 原样、变化的那几段用 α 的前景色 —— 一次属性串拼好。

        ⚠️ 为什么不是"叠一层覆盖 label"(报告 §5 给的另一个选项): 未变化的字必须
        **一个像素都不动**, 而这一条是**同一份排版**里只换字色 —— 位置在构造上就
        不可能漂。覆盖层要自己量前缀宽度、还要处理"变化段跨行", 那是第二套排版,
        两套排版迟早对不上(本仓库 `_layout`/`_roll_into` 都写着"量的尺与画的笔别漂开")。
        ⚠️ 代价: 过渡期间每帧重写**这一个**标签(至多 `STATE_S`=0.2s, 约 12 帧);
        草稿行最多 2 行(约 40 字)。而"每帧量宽度"那条路才是 `_roll_into` 注释里
        算过的 12% 帧预算那一档(每秒 ~120ms)。所以选便宜的这条。
        """
        from AppKit import (NSAttributedString, NSFontAttributeName,
                            NSForegroundColorAttributeName, NSShadowAttributeName,
                            NSColor, NSMutableAttributedString)
        base = lbl.textColor() or NSColor.whiteColor()
        plain = {NSFontAttributeName: lbl.font(), NSForegroundColorAttributeName: base}
        sh = lbl.shadow()
        if sh is not None:
            plain[NSShadowAttributeName] = sh          # 描边要跟着, 否则过渡期间字会"变糊"
        faded = dict(plain)
        faded[NSForegroundColorAttributeName] = base.colorWithAlphaComponent_(
            base.alphaComponent() * a)
        out = NSMutableAttributedString.alloc().init()
        for t, ch in runs:
            if t:
                out.appendAttributedString_(
                    NSAttributedString.alloc().initWithString_attributes_(
                        t, faded if ch else plain))
        return out

    def _render_draft(self) -> None:
        """草稿两槽按 `rollup_lines` 折成至多 2 行写进标签。

        ⚠️ 这里要调 AppKit 量高度(`_measure_text_h`), 所以**只能在主线程的渲染
        路径上**调 —— 别从后台线程顺手复用。量的尺子取自标签自己(`lbl.font()`),
        不另建一份字体, 否则"量的尺"和"画的笔"迟早漂开。

        ⚠️ 行高与盒子高度是**两件事**, 别互相顶替:
        · **行高**由字体决定, 实测 11pt = 14.00px / 12.5pt = 15.00px → 判定"放得下"用它;
        · **盒子高度** = `ROLL_LINES × 行高 + 余量` → 贴底收缩与 frame 用它。
        拿盒子配额(`box_h / ROLL_LINES`)当行高现在**恰好**也对(两者之间没有字符串会
        落进去), 但一改余量或加到第三行就判错 —— 而判错的后果正是"静默吞行"。
        """
        if LAYOUT_D:
            # D: 没有草稿栏 —— 草稿在转录区最底那一行（_render 喂 caption_flow）。
            if self._draft_shown or self._draft_lbl.stringValue() or self._draft_zh.stringValue():
                self._draft_lbl.setStringValue_(""); self._draft_zh.setStringValue_("")
                self._draft_shown = False
            return
        # 定稿流式时藏草稿栏（防同一句出现两次）；但草稿已是更新一段的就照常显示（main 判）
        active = not self._streaming or self._draft_over
        w = max(1.0, self._width - 2 * PAD)
        en = f"▸ {self._draft}" if (active and self._draft) else ""
        zh = self._draft_zh_val if (active and self._draft_zh_val) else ""
        # ⭐ **让位淡出**: 草稿从「有字」变「空」只有一个原因 —— 这句的定稿 / 译文开始上屏了
        #    (那一帧转录区正把新行从草稿的位置往上推, 见 TranscriptView._start_roll)。
        #    原来是一帧之内消失; 现在留着原字, 按 motion.EXIT_S 淡掉(离场比入场快)。
        #    ⚠️ 淡出期间**不碰文字和 frame**(只改 alphaValue): 一重排, 断点滞回已被
        #    finalize 清空, 两行会在淡出途中换个断法跳一下。新草稿来了就立刻收回、照常画。
        if en or zh:
            self._draft_end_fade()
        elif self._draft_shown and self._draft_fade_t0 is None and self._tv._animate_ok():
            self._draft_fade_t0 = self._clock()
        if self._draft_fade_t0 is not None:
            e = motion.ease_out(motion.progress(
                self._draft_fade_t0, self._clock(), motion.EXIT_S))
            if e < 1.0:
                a = 1.0 - e
                # 让位期间不叠"改字淡换"(两套 alpha 会打架); 属性串**必须收回来** ——
                # 留着它两个后果见 `_draft_rev_normalize`。
                self._draft_rev_normalize()
                self._draft_lbl.setAlphaValue_(a); self._draft_zh.setAlphaValue_(a)
                return
            self._draft_end_fade()
        self._draft_shown = bool(en or zh)
        self._draft_base_len = self._roll_into(
            "draft", self._draft_lbl, en, DRAFT_H, self._draft_box_y_en, w,
            self._draft_base_len)
        self._draft_zh_base_len = self._roll_into(
            "draft_zh", self._draft_zh, zh, DRAFT_ZH_H, self._draft_box_y_zh, w,
            self._draft_zh_base_len, cjk=True)
        # ⭐ 改字淡换的逐帧推进(只改那几段的前景色)。驱动与"让位淡出"同一条:
        #    `_pump_once` 看到 `_draft_fade_t0` 或 `_draft_rev` 非空就调本函数。
        for key, lbl in (("draft", self._draft_lbl), ("draft_zh", self._draft_zh)):
            if key in self._draft_rev:
                self._draft_rev_paint(key, lbl)

    def _draft_end_fade(self) -> None:
        if self._draft_fade_t0 is None:
            return
        self._draft_fade_t0 = None
        self._draft_lbl.setAlphaValue_(1.0); self._draft_zh.setAlphaValue_(1.0)

    def _roll_into(self, key, lbl, text, box_h, box_y, w, prev_base_len, *,
                   cjk: bool = False):
        """把一个草稿槽位按 2 行 roll-up 写进去; 返回新的底行长度(空则 None)。

        `cjk` 只影响**改字淡换**的分词(中文走 BudouX, 见 `text_diff`)。

        ⚠️ **贴底对齐**, 不是贴顶。CFR §15.119 的 roll-up 里 base row 在**底部**:
        新字从底行进、旧行被顶到上一行去。所以一行草稿要占**下面那一行**, 盒子
        上面那行留空等旧行搬过来 —— 这样"1 行 → 2 行"时旧行是**向上**走的, 与
        roll-up 同向; 贴顶则旧行不动、新行往下长, 到溢出时整块再跳一次。
        做法: 文字框高度按实际行数收缩, **底边不动**。
        """
        from AppKit import NSMakeRect        # 本文件一贯在方法内局部导入 AppKit
        if not text:
            self._draft_cache.pop(key, None)
            self._set_draft_text(key, lbl, "", cjk=cjk)
            lbl.setFrame_(NSMakeRect(PAD, box_y, w, box_h))
            return None
        # ⭐ **记忆化**。真正的开销窗口不是草稿(≤1/s), 而是**答案流式期间**: `answer_delta`
        # 走非紧急 `_mark_dirty`, `_render` 会跑到 ~60Hz, 而草稿文本一秒才换一次 ——
        # 不缓存就是每秒约 **120ms**(≈12% 帧预算)在**反复量一段逐字节没变的文字**(实测)。
        # 键必须含 `prev_base_len`: 滞回让输出依赖于它。`line_h` 由 (key, w) 决定
        # (字体是标签自带的、每槽固定), 所以不必进键。
        memo = (text, w, prev_base_len)
        hit = self._draft_cache.get(key)
        if hit is not None and hit[0] == memo:
            display, base_len = hit[1]
        else:
            font = lbl.font()
            # ⚠️ **真量行高**, 不用 `box_h / ROLL_LINES` 顶替 —— 那是盒子的**每行配额**
            # (含余量), 不是文字的行高。
            line_h = _measure_text_h("Hg", w, font)
            display, base_len = rollup_lines(
                text, lambda s: _measure_text_h(s, w, font), line_h, prev_base_len)
            self._draft_cache[key] = (memo, (display, base_len))
        used = display.count("\n") + 1
        # 文字框按**配额**收缩(贴底), 两行时的框高正好等于盒子高。
        # 不必 `min(box_h, ...)` —— `used ≤ ROLL_LINES` 由 `rollup_lines` 按 ROLL_LINES
        # 封顶保证; 写个 min 反而会把"盒子与上限不一致"这种错**盖住**。
        lbl.setFrame_(NSMakeRect(PAD, box_y, w, used * (box_h / ROLL_LINES)))
        self._set_draft_text(key, lbl, display, cjk=cjk)
        return base_len

    # ---- 渲染合并 ----
    # 现状: main.py::drain() 会把 streamq 排空, 而每个增量都触发一次完整 _render
    # (11 次无条件 setStringValue_)。一个音频 tick 内排空 N 个增量 = N 次全量重绘。
    # 改成脏标记 + 时间闸门: 一串增量合并成一次绘制, 硬事件(定稿/术语)立即换屏。
    def _mark_dirty(self, urgent: bool = False):
        self._dirty = True
        if urgent:
            self._urgent = True
        self._flush_if_due()

    def _flush_if_due(self):
        if not self._dirty:
            return
        if not self._visible:
            # 窗口看不见 -> 只记账、不画（`_dirty`/`_urgent` 留着，恢复那一帧无条件 flush，
            # 见 `_land_everything()`）。隐藏期间 `drain()` 照常收数据、`_history` 照常长。
            return
        if not self._urgent:
            now = time.monotonic()
            if now - self._last_flush < FLUSH_DT:
                return
            # ⚠️ 这里**不要**再写 `self._last_flush = now` —— 下面那一句无条件覆盖它
            #    （两者只差几微秒）。留着会让读者以为两处语义不同（2026-09-28 审查指出）。
        self._dirty = False
        self._urgent = False
        self._last_flush = time.monotonic()
        self._render()

    # ---- U1-A 卡顿探针：这一轮 pump 里「派发 / 让步」各占多少、最慢的事件是谁 ----
    #      只在主线程读写；类属性给默认值，旧测试 `__new__` 出来的对象也安全。
    _lp_dispatch = 0.0
    _lp_yield = 0.0
    _lp_total = 0.0
    _lp_ev = None

    @property
    def loop_times(self) -> tuple:
        """上一次 `pump()` 的 `(派发事件秒, 干活秒, 让步秒)`。主循环把「派发 + 干活」算进 pump，
        刻意让步那段不算。只读，无分配以外的副作用。"""
        d, y = self._lp_dispatch, self._lp_yield
        return d, max(0.0, self._lp_total - d - y), y

    @property
    def loop_event(self):
        """上一次 `pump()` 里最慢（≥ `LOOP_EV_MIN_S`）的事件 `(NSEvent 类型, 秒)`；没有则 None。"""
        return self._lp_ev

    def _send_timed(self, app, ev) -> None:
        """`app.sendEvent_(ev)` 加两次时钟：累加派发秒，并记最慢的那个事件。异常照旧外抛。"""
        t0 = time.monotonic()
        try:
            app.sendEvent_(ev)
        finally:
            dt = time.monotonic() - t0
            self._lp_dispatch += dt
            if dt >= LOOP_EV_MIN_S and (self._lp_ev is None or dt > self._lp_ev[1]):
                try:
                    self._lp_ev = (int(ev.type()), dt)
                except Exception:                         # noqa: BLE001
                    self._lp_ev = (-1, dt)

    def pump(self):
        """驱动 AppKit。⚠️ 必须显式排空 NSApplication 事件队列并 sendEvent_,
        否则真实鼠标点击会一直积压在 NSApp 队列里, 永远到不了窗口/按钮
        (实测: 只跑 NSRunLoop.runUntilDate_ 时事件仍在队列中)。

        顺序很重要(滚动流畅度):
          ① 先派发事件 —— 滚轮在这里移动 clip origin
          ② 立刻 tick + flush —— 把该重算的槽位算好、标签写好
          ③ **最后**才让步 —— 让 AppKit 把标签画到屏幕
        旧顺序是 ①→③→②, 等于"先空转 8ms 再写标签", 画面要等下一轮才更新,
        白白多一帧(8ms)延迟。

        ⭐ 3.9.7 让步分三档（见常量说明的实测数字），由 `_pump_tier()` / `_pump_wait_s()` 决定：
          手势中（距上次事件 < `PUMP_ACTIVE_S`）→ 零延迟（`runUntilDate_(distantPast)`）；
          **有东西在动**（`_motion_active()`）→ 屏幕刷新周期 `_hot_wait_s()`（120 Hz → 8.33 ms，
          与改动前 8 ms 同为「一屏一帧」）；
          什么都没在动 → `PUMP_IDLE_LONG_S`；窗口不可见 → `PUMP_HIDDEN_S`。
          后两档走 `_wait_interruptible()` —— 新数据靠 `wake()` 立刻打断，不等满。
        """
        if not _HAS_APPKIT:
            return
        # ⚠️ 每轮包一个 autorelease pool(2026-10-13 实测): 主循环是手写的, 没有
        #    `NSApp.run()` 替它每轮开关池 —— 每帧 setFrame/setAlpha/量字宽产生的临时
        #    对象**永远不释放**。1500 句「草稿→定稿」(动画开): 不包 +49.9 MB,
        #    只包 pump +13.9 MB, 整轮都包 +5.8 MB(≈ history 本身; 动画关 +7.8)。
        #    视图数始终不变 = 不是视图泄漏, 是池没排空。剩下那 8 MB 来自 pump 之外
        #    (drain 里的 finalize 等), 量级小, 没去动 main.py 的主循环。
        import objc
        self._lp_dispatch = 0.0
        self._lp_yield = 0.0
        self._lp_ev = None
        _t0 = time.monotonic()
        with objc.autorelease_pool():
            self._pump_once()
        self._lp_total = time.monotonic() - _t0

    def _motion_active(self) -> bool:
        """窗口可见时, 此刻有**逐帧推进**的东西在跑吗。

        有 → 让步保持热档 —— 屏幕刷新周期 `_hot_wait_s()`（120 Hz 上 = 8.33 ms，与 3.9.7
        之前写死的 8 ms 同为「一屏一帧」→ 动效顺滑度零变化）；
        没有 → `PUMP_IDLE_LONG_S`。⭐ 清单（**漏一个 = 那个动画被拖慢**）：
          ① 转录区上滚 / 半句合并位移 / D 布局的中文提亮与新字淡入 —— `_tv.animating`
             （`tick` 每帧推）
          ② 草稿「让位」淡出 —— `_draft_fade_t0 is not None`（`_render_draft` 每帧推）
          ③ 草稿「改字」淡换 —— `_draft_rev` 非空（`_draft_rev_paint` 每帧推）
          ④ 主窗有待 flush 的渲染 —— `_dirty` / `_urgent`（草稿上屏、流式增量、
             答案流式打字、定稿入列、术语、❓ 点拨…都经 `_mark_dirty` 落到这里；
             合并闸门 `FLUSH_DT` 只有 16 ms，不列它 = 流式文字掉到 10 fps）
          ⑤ 转录区自己有待 flush 的渲染 —— `_tv._dirty` / `_tv._urgent`
          ⑥ 顶栏到点要淡出 —— `_bar_hide_at is not None`（`_bar_tick` 的 TTL；
             不列它会把淡出的**起点**量化到 0.1 s）

        ⚠️ Core Animation 隐式动画（`motion.fade_property` / `fade_swap` / `CATransition` /
           `NSAnimationContext`）由渲染服务器跑，**不需要**热档 —— 但它们起跑那一帧要
           及时 commit：两档让步都仍「跑一轮 run loop」，提交照旧发生。
        ⚠️ `_hint` 到期 / `_chip_frames_later` 的 NSTimer 由**运行中的 run loop** 到点处理，
           长让步对它们的量化 ≤ `PUMP_IDLE_LONG_S`（0.1 s）；hint 是纯 TTL，
           chip 过渡由用户点击驱动（那一轮本来就在热档）。
        ⚠️ 角落小卡的「亮 → 暗」换档（`_chip_tick`）同样按 ≤0.1 s 量化 —— 它是**纯 TTL**
           且换的是亮度不是位置，晚 0.1 s 没人看得出来；起跑那帧照常 commit。
        """
        return bool(
            self._tv.animating                    # 上滚 / D 的中文提亮 / D 的新字淡入
            or self._draft_fade_t0 is not None
            or self._draft_rev
            or self._dirty or self._urgent
            or self._tv._dirty or self._tv._urgent
            or getattr(self, "_bar_hide_at", None) is not None
            or getattr(self, "_lift_anim", None) is not None
        )

    def _hot_wait_s(self) -> float:
        """热档（有东西在动）的让步 = 窗口所在屏幕的刷新周期；坏值 → `PUMP_IDLE_S`。

        ⭐ 为什么按屏幕刷新率：`PUMP_IDLE_S` 曾是写死的 8 ms。60 Hz 的 MacBook Air 上，
           8 ms 让步让 pump 跑 ~125 Hz —— 比面板快一倍，白烧 CPU 却一个像素都不多画；
           120 Hz 屏上退到 16.7 ms 又会每帧都晚半拍（掉帧）。
        ⚠️ **现读**而非订阅 `NSWindowDidChangeScreenNotification`：`panel.screen()` 是一次
           便宜的 msgSend，且**不可能漏**（通知会漏、还要管注册/注销与初始状态）。
           派生出的周期按**屏幕对象身份**备忘 —— 同一块屏的刷新率是常量，换屏必然换对象，
           身份一变就重算，所以既便宜又不会用错屏的周期。
        """
        try:
            screen = self._panel.screen()
        except Exception:                                 # noqa: BLE001
            screen = None
        if screen is not self._hot_screen:
            self._hot_screen = screen
            self._hot_wait = _screen_hot_wait(screen)
        return self._hot_wait

    def _pump_tier(self, now: float) -> str:
        """本轮走哪一档（`WAIT_*`）—— `_pump_wait_s()` 与 `_yield_to_runloop()` 的**同一份**判据。

        ⚠️ 判据只许有一份：热档让步现在是**屏幕刷新周期**（8.33 / 16.7 ms），拿它跟
           `PUMP_IDLE_S`（0.008）比大小会判错（60 Hz 的 0.0167 > 0.008）→ 热档被当成
           长档、走可打断等待，120 / 60 Hz 行为分叉。
        """
        if not self._visible:
            return WAIT_HIDDEN
        if now - self._last_ev_t < PUMP_ACTIVE_S:
            return WAIT_GESTURE
        if self._motion_active():
            return WAIT_HOT
        return WAIT_IDLE

    def _tier_wait_s(self, tier: str) -> float:
        """档位 → 让步秒数。0 = 手势热档（只跑一轮 run loop、不睡）。"""
        if tier == WAIT_GESTURE:
            return 0.0
        if tier == WAIT_HOT:
            return self._hot_wait_s()
        if tier == WAIT_HIDDEN:
            return PUMP_HIDDEN_S
        return PUMP_IDLE_LONG_S

    def _pump_wait_s(self, now: float) -> float:
        """本轮让步时长（秒）。0 = 手势热档（只跑一轮 run loop、不睡）。"""
        return self._tier_wait_s(self._pump_tier(now))

    def _wait_interruptible(self, app, mode, seconds: float, mask=None) -> None:
        """空闲 / 不可见档的让步：**可被 `wake()` 立刻打断**。

        ⚠️ 为什么不是 `runUntilDate_`：实测它**打不断** —— `CFRunLoopWakeUp`、
           `CFRunLoopPerformBlock`+WakeUp、往 NSApp 投事件，三种都照样把 0.5 s 睡满
           （`runUntilDate_` 处理完源还会回去睡到那个日期）。只有
           `nextEventMatchingMask_untilDate_` 收到事件时**立刻返回**（实测 0.5 s → 0.054 s）。
        `mask` 缺省 `NSEventMaskAny`：真实事件（鼠标 / 键盘 / 滚轮 / 找回路）也走这条 ——
        比原来「睡满再处理」**更早**派发；派发过的真实事件照旧把热档续上 0.15 s，
        所以手势手感与改动前一致。唤醒令牌不算用户事件（见 `_is_wake_event`）。
        ⚠️ `mask` 参数只为**判据**能把唤醒令牌单独隔离出来（环境里总有零星系统事件，
           不隔离的话「没 wake 也会早退」，那条判据就恒真、抓不住东西）。
        """
        from AppKit import NSEventMaskAny, NSDate
        try:
            ev = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
                NSEventMaskAny if mask is None else mask,
                NSDate.dateWithTimeIntervalSinceNow_(seconds), mode, True)
        except Exception:                                 # noqa: BLE001
            return
        if ev is None or _is_wake_event(ev):
            return
        try:
            self._send_timed(app, ev)
            self._last_ev_t = time.monotonic()            # 真实事件 = 用户刚动过 → 下一轮热档
        except Exception:                                 # noqa: BLE001
            pass

    def _yield_to_runloop(self, app, mode, now: float) -> None:
        """让步（见 `pump` 的三档）。⚠️ 手势档与热档用 `runUntilDate_` —— 与改动前
        **逐字同一条路**（热档只是把时长换成屏幕周期）；只有空闲/不可见两条长档换成
        可打断的 `_wait_interruptible`。

        ⭐ 3.9.8 ①：这一轮**实际**等了多久（不分档）累加给采集器 —— 答的是「pump 各档
        各占多少秒」。⚠️ `_t0` 只在装了钩子时才取（不装 = 一次 `is not None`）。
        """
        from AppKit import NSRunLoop, NSDate
        tier = self._pump_tier(now)
        _y0, _d0 = time.monotonic(), self._lp_dispatch    # U1-A：让步秒要扣掉其间派发的事件
        _t0 = time.monotonic() if self._on_wait is not None else 0.0
        rl = NSRunLoop.currentRunLoop()
        _plan = self._tier_wait_s(tier)                   # 这一档**计划**让多久（手势档 0）
        if tier == WAIT_GESTURE:
            # 手势中: 立刻返回, 但**仍跑完一轮 run loop** —— 不能真跳过,
            # 否则 CA 不提交、画面冻住(见常量说明的实测)。
            rl.runUntilDate_(NSDate.distantPast())
        elif tier == WAIT_HOT:
            rl.runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(_plan))
        else:
            self._wait_interruptible(app, mode, _plan)
        # U1-A：只有**计划内**的那段（+ 容差）算让步，超出的算干活 —— AppKit 可能在
        #    `runUntilDate_` 里跑 timer / CA 提交 / 跟踪循环，3 秒卡在那里不能被记成「刻意让步」。
        self._lp_yield += min(max(0.0, (time.monotonic() - _y0) - (self._lp_dispatch - _d0)),
                              _plan + LOOP_YIELD_TOL_S)
        if self._on_wait is not None:
            try:
                self._on_wait(tier, time.monotonic() - _t0)
            except Exception:                         # noqa: BLE001
                pass

    def _drain_events(self, app, mode) -> bool:
        """排空 NSApplication 事件队列并派发。返回**有没有真实事件**（`busy`）。

        ⚠️ `wake()` 投的**唤醒令牌**要丢掉、且**不算**「用户刚动过」—— 否则每来一帧数据
           都会把热档续 0.15 s，省电就白省了（见常量说明）。
        ⚠️ 必须显式排空并 `sendEvent_`，否则真实鼠标点击会一直积压在 NSApp 队列里、
           永远到不了窗口/按钮（实测：只跑 `NSRunLoop.runUntilDate_` 时事件仍在队列中）。
        """
        from AppKit import NSEventMaskAny
        busy = False
        while True:
            ev = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
                NSEventMaskAny, None, mode, True)
            if ev is None:
                break
            if _is_wake_event(ev):
                continue                  # 唤醒令牌不是用户事件
            self._send_timed(app, ev)
            busy = True
        return busy

    def _pump_once(self):
        from AppKit import NSApplication, NSDefaultRunLoopMode
        app = NSApplication.sharedApplication()
        mode = NSDefaultRunLoopMode
        busy = self._drain_events(app, mode)
        # 可见性**现算**（通知只是提前）。放在派发之后：菜单栏 / 「再打开一次」那条
        # 找回路正是在派发里把窗口叫回来的，这一轮就能按新状态画。
        self._refresh_visibility()
        if not self._visible:
            # 不可见：不 tick、不 flush、不 housekeeping；只保留**事件派发**
            # （找回路 / 菜单栏 / 点 ✕ 还要能用）与这一档让步。
            # ⚠️ 采音 / VAD / 定稿 / 翻译 / 落盘都在别的线程，不受这里影响。
            self._yield_to_runloop(app, mode, time.monotonic())
            return
        # 键盘不自留 —— 用**不变量**兜住所有路径, 而不是逐个交互点打补丁。
        # override canBecomeKeyWindow=True 之后, 点面板的**任何**非控件区域
        # (转录区 / 草稿行 / 顶栏空白 / 缝隙)都会让面板变成 key window 并赖在那里,
        # 于是用户在别的 app 里按的键被吃掉。独立验证实测确认了这四条路径都中招,
        # 而逐点补 _release_focus() 只能覆盖已知的那几个。
        # 判据: 只有真的在编辑输入框时, 面板才允许是 key。退让后 isKeyWindow()
        # 转 False, 本条不再触发(不是每轮都调)。
        if self._panel.isKeyWindow() and not self._is_editing():
            self._release_focus()
        self._sync_focus_look()      # 细线/光标跟着真实编辑状态走(委托回调不可靠)
        # 卡片重画一律**延迟到这一帧**（`_card_defer`）—— 绝不在点击回调里拆掉
        # 正在派发事件的那个视图。
        if self._card_shut:
            self._card_shut = False
            if self._card_kind:
                self._card_close()
        if self._card_redo:
            self._card_redo = False
            self._card_refill()
        self._duty_tick(self._clock())
        self._bar_tick(time.monotonic())
        self._lift_tick(time.monotonic())     # 输入框进出：字幕底边跟着让 / 落回
        # 角落小卡：亮档到点 → 降到低亮度（不消失）。纯状态转换，没到点就是一次比较。
        self._chip_tick(self._clock())
        # 用户拖过窗口边缘 -> 把宽度/转录区高度收进来并重排。放在 tick 之前:
        # tick 要基于更新后的几何算池, 顺序反了会画一帧旧几何。
        self._sync_panel_size()
        now = time.monotonic()
        self._terms_tick(self._clock())
        if self._hint is not None and now >= self._hint[1]:
            self._hint = None                    # 点拨到期 -> 术语行还给术语
            self._mark_dirty()
        if self._flow_due is not None and self._clock() >= self._flow_due:
            self._flow_due = None                # 让位节奏到点（`caption_rows.recheck_at`）
            self._mark_dirty(urgent=True)
        if busy:
            self._last_ev_t = now
        self._last_pump_t = self._clock()
        self._tv.tick()          # 跟随状态机(含滚动后的池重算) + 新行上滚的逐帧推进
        if self._draft_fade_t0 is not None or self._draft_rev:
            # 草稿让位的淡出 / 改字淡换的逐帧推进(都只改透明度, 见 _render_draft)
            self._render_draft()
        self._flush_if_due()
        self._sample_view(now)
        self._yield_to_runloop(app, mode, now)

    def _sample_view(self, now: float) -> None:
        """⭐ 3.9.8 ⑤：把「字幕区此刻能看到几行 / 中文几行档 / 面板多宽」报给采集器。

        ⚠️ **每秒最多一次**（`VIEW_SAMPLE_S`）—— 这是**统计量**，不是逐帧动画：
           每帧量它等于白烧 CPU。`_on_view` 不装时**立刻返回**（一次 attribute 读）。
        ⚠️ 视口行数 = `转录区高 / 整行高` 取整（`row_h` 含英文行 + 间距 + 中文行）。
        """
        if self._on_view is None or now - self._view_t_last < VIEW_SAMPLE_S:
            return
        self._view_t_last = now
        try:
            rows = int(self._scroll_h / self._row_h) if self._row_h > 0 else 0
            self._on_view(rows, _lines_for_width(self._width), float(self._width))
        except Exception:                             # noqa: BLE001  采样坏了不许影响渲染
            pass

    @property
    def screen_hz(self) -> float | None:
        """窗口所在屏幕的刷新率（Hz）；拿不到 → `None`。只读，给测试报告 `blocks.energy` 用。

        ⚠️ 与 `_hot_wait_s` 读的是**同一个** `maximumFramesPerSecond()`（热档让步就按它算）；
           这里不查缓存，因为只在收尾调一次。
        """
        try:
            screen = self._panel.screen()
            hz = float(screen.maximumFramesPerSecond()) if screen is not None else 0.0
        except Exception:                                 # noqa: BLE001
            return None
        if not (hz > 0.0) or hz == float("inf"):
            return None
        return hz

    # 收尾路径(main.py 文件播完后的冲刷循环)只调 drain()、不调 pump(),
    # 所以 mutator 自己会 _flush_if_due(); 那里每轮 sleep(0.02) > FLUSH_DT,
    # 末句仍会画出, main.py 无需改动。

    # ---- 按钮回调 ----
    def _quit(self):
        # 先撤窗口再回调: 用户点了 ✕, 必须**立刻**看到它消失。之后的收尾
        # (冲刷/询问是否存 Obsidian)会阻塞主线程, 窗口留着不动 = 看起来卡死。
        self.close()
        self._note("quit")
        self._on_quit()

    def _lost(self):
        # ⚠️ `_button()` 的 `_clicked` 已经先 `_release_focus()` 了。
        #    真正落盘那一步(mark_lost)只做"拼一行 + 写 + flush", 见它的 docstring。
        # ⭐ 顺带往纲要里记一笔（计划 §9.10）—— 它让纲要能画出
        #    「❓ 你在 时间 标记了这里」（`build_outline_rows` 按章的 `t0`–`t1` 认领）。
        # ⚠️ 放在 `_on_lost()` **之前**：那一步写盘失败也不该让纲要少一个标记
        #    （两者互不依赖，而且纲要这边是纯内存操作、不会抛）。
        self._outline["marks"].append(time.strftime("%H:%M:%S"))
        if getattr(self, "_split_on", False):               # 右栏开着 → 标记当场出现在段尾
            try:                                            # ⚠️ AppKit 排版会抛；右栏刷不出来也不能挡住下面落盘
                self._pane.update(self._outline)
            except Exception:                               # noqa: BLE001
                pass
        self._note("lost")
        # 回调返回真 = 已排队去提炼一句点拨(main 的 `_on_lost_pressed`); 默认回调返回 None。
        # 按下当场就有反馈 —— 10-09 那节 ❓ 0 次的原因之一就是按了没有任何动静。
        if self._on_lost():
            self.show_hint("❓ 已标记 · 正在提炼一句话…", ttl=20)
        else:
            self.show_hint("❓ 已标记 · 课后笔记里能找到这几句", ttl=6)

    def _ask(self):
        """「讲一下」: 用固定问题开一轮讲解。

        ⚠️ 这是 AppKit 主线程回调(pump -> sendEvent_ 派发进来的): 只能 queue.put /
        置标志 / 打印, **不许联网、不许 sleep、不许长持 qa_lock** —— 主线程同时还在
        跑音频循环与渲染, 在这里做任何慢事都是整条流水线停顿。
        (问题文本是常量: 转录底座由 answer_worker / answer_user_content 稍后附加。)"""
        self._note("ask")
        self._on_ask()

    def _new_topic(self):
        """「字幕」: 退出**任何一种**接管 + 清空问答线程 + **统一回到最新那句**。
        
        ⚠️⚠️ **2026-09-30 修的真 bug**（作者实测：「点字幕有时候不会切到字幕，
           还是会留在总结页面」）：原来只调 `_clear_answer()`，而它**不认纲要** ——
           它的早退条件判的是 `_answer_on` / `tv_mode`，`_outline_on` **压根不在它视野里**
           → **纲要开着时点「字幕」什么都不发生**。
        ⭐ 顺带按作者要求让它**统一回到最新那句**（原来那是另一个按钮「↓ 最新」的活）。
        ⚠️ 顺序：先关纲要（它会还原尺寸）→ 再清答案 → **最后**滚到底
           （滚早了会被后面那两次 `_apply_mode` 的重新布局顶掉）。
        """
        self._note("new_topic")
        self._on_new_topic()
        if self._outline_on:
            self._close_outline()
        self._clear_answer()
        self._tv.scroll_to_bottom()

    def _to_latest(self):
        """「↓ N 句新的」：回到底部跟着最新一句 —— **用户自己点的**，不是自动拽。

        ⚠️ 这是「回底」的两个入口之一（另一个是用户自己滚到底）。自动回底
        （闲置 6s）2026-10-17 删了，理由见 `transcript_view` 文件头「视口归谁」。
        """
        self._note("latest")
        self._tv.scroll_to_bottom()
        self._sync_newline_pill()

    def _on_tv_follow_change(self, _follow: bool) -> None:
        """TranscriptView 刚翻了跟随态（用户滚走 / 滚回底 / 接管）—— 同步那个提示。

        ⚠️ 它从 `tick` / `_paint` 里被调（AppKit 主线程），只许做**一次**便宜的状态
        同步：不改布局、不画（`_layout` / `_render` 各自还会再调一次 `_sync_newline_pill`）。
        """
        self._sync_newline_pill()

    def _style_newline_pill(self) -> None:
        """「↓ N 句新的」的外观：尺寸比模式胶囊小一档，**配方同源**（圆角 / 描边 / 底色
        都取 `MODE_CHIP_*` 那几个 token，不另起一套）。"""
        from AppKit import NSColor, NSScreen
        b = getattr(self, "_btn_new", None)
        if b is None:
            return
        try:
            b.setFont_(_ui_font(NEWLINE_FONT_PT))         # A2: 与字幕同一个字体出口
            b.setContentTintColor_(NSColor.whiteColor().colorWithAlphaComponent_(
                MODE_CHIP_TEXT_ALPHA))
            b.setWantsLayer_(True)
            lay = b.layer()
            lay.setCornerRadius_(NEWLINE_H / 2.0)         # 整圆胶囊，同模式胶囊的做法
            scale = NSScreen.mainScreen().backingScaleFactor() if NSScreen.mainScreen() else 2.0
            lay.setBorderWidth_(1.0 / (scale or 2.0))
            lay.setBorderColor_(NSColor.whiteColor().colorWithAlphaComponent_(
                MODE_CHIP_BORDER_ALPHA).CGColor())
            lay.setBackgroundColor_(NSColor.whiteColor().colorWithAlphaComponent_(
                MODE_CHIP_BG_ALPHA).CGColor())
        except Exception:                                 # noqa: BLE001 外观是锦上添花
            pass

    def _newline_pill_width(self, title: str) -> float:
        """这个标题要多宽（`sizeToFit` 实测 + 左右内边距，保底 `NEWLINE_MIN_W`）。

        ⚠️ `sizeToFit` 会**当场改写 frame**（裸文字宽），量完把 frame / 标题还原 ——
        调用方（`_sync_newline_pill`）随后会摆上正确的 frame。抽成方法是为了让判据
        能对**任意标题**量（「文字不被截断」，见 `tests/test_scroll_follow.py`）。
        """
        b = self._btn_new
        old_frame, old_title = b.frame(), b.title()
        try:
            b.setTitle_(title)
            b.sizeToFit()
            return max(float(b.frame().size.width) + 2.0 * NEWLINE_PAD, NEWLINE_MIN_W)
        finally:
            b.setTitle_(old_title)
            b.setFrame_(old_frame)

    def _sync_newline_pill(self) -> None:
        """「↓ N 句新的」的显隐 / 文字 / 位置。**提示**，不是自动回底。

        ⚠️ 每帧路径上（`_render`）也会调它 —— 所以文字没变时只读两个属性就返回；
        宽度只在文字变了时重量一次（见 `_newline_pill_width`）。
        """
        b = getattr(self, "_btn_new", None)
        if b is None:
            return
        n = self._tv.new_since_leave
        show = bool(n > 0) and not self._tv.following and not self._closed
        if show:
            title = f"↓{NEWLINE_ARROW_GAP}{n} 句新的"
            if b.title() != title:
                b.setTitle_(title)
                self._pill_w = 0.0
        if bool(b.isHidden()) == show:
            b.setHidden_(not show)
        if not show:
            return
        if self._pill_w <= 0.0:
            self._pill_w = self._newline_pill_width(b.title())
        # 右边缘与转录区右边缘对齐（本来就是 0 间隙，收不动）；只收底边那一档。
        b.setFrame_(((self._width - PAD - self._pill_w,
                      self._scroll_y + float(getattr(self, "_lift", 0.0)) + NEWLINE_INSET_B),
                     (self._pill_w, NEWLINE_H)))

    def _symbolize(self, b, symbol: str, label: str, size: float = 16.0) -> None:
        try:
            from AppKit import NSImage, NSImageOnly, NSImageSymbolConfiguration
            img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, label)
            if img is None:
                return
            img = img.imageWithSymbolConfiguration_(
                NSImageSymbolConfiguration.configurationWithPointSize_weight_(size, 0.23))   # medium：细问号比旁边 ✕ 显得轻
            b.setImage_(img)
            b.setImagePosition_(NSImageOnly)
            b.setTitle_("")
            b.setAccessibilityLabel_(label)
        except Exception:                                 # noqa: BLE001
            pass

    def _style_mode_chip(self):
        """模式胶囊的静态外观 + 悬停。外观只是锦上添花：任何一步拿不到都不影响按钮可用。"""
        from AppKit import NSColor, NSScreen
        b = self._btn_trans
        try:
            b.setFont_(_ui_font(MODE_CHIP_FONT_PT))   # A2: 与字幕同一个字体出口
            b.setContentTintColor_(NSColor.whiteColor().colorWithAlphaComponent_(MODE_CHIP_TEXT_ALPHA))
            b.setWantsLayer_(True)
            layer = b.layer()
            layer.setCornerRadius_(MODE_CHIP_H / 2.0)
            scale = NSScreen.mainScreen().backingScaleFactor() if NSScreen.mainScreen() else 2.0
            layer.setBorderWidth_(1.0 / (scale or 2.0))
            layer.setBorderColor_(NSColor.whiteColor().colorWithAlphaComponent_(MODE_CHIP_BORDER_ALPHA).CGColor())
            self._chip_hover(False, animate=False)
        except Exception:                                 # noqa: BLE001
            pass
        try:
            from AppKit import (NSTrackingActiveAlways, NSTrackingArea, NSTrackingInVisibleRect,
                                NSTrackingMouseEnteredAndExited)
            owner = panel.make_hover_owner(lambda inside: self._chip_hover(inside))
            self._targets.append(owner)                   # 强引用，防 GC
            area = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                ((0, 0), (0, 0)),
                NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect,
                owner, None)
            b.addTrackingArea_(area)
        except Exception:                                 # noqa: BLE001
            pass

    def _chip_hover(self, inside: bool, *, animate: bool = True):
        from AppKit import NSColor
        try:
            layer = self._btn_trans.layer()
            alpha = MODE_CHIP_BG_HOVER_ALPHA if inside else MODE_CHIP_BG_ALPHA
            if animate and not _reduce_motion():
                from Quartz import CABasicAnimation, CATransaction
                anim = CABasicAnimation.animationWithKeyPath_("backgroundColor")
                anim.setFromValue_(layer.backgroundColor())
                anim.setDuration_(MODE_CHIP_HOVER_S)
                anim.setTimingFunction_(motion.ca_timing())
                layer.addAnimation_forKey_(anim, "chipHover")
                CATransaction.flush()
            layer.setBackgroundColor_(NSColor.whiteColor().colorWithAlphaComponent_(alpha).CGColor())
        except Exception:                                 # noqa: BLE001
            pass

    def _place_bar(self, frames, chip_old):
        """摆顶栏按钮。用户刚点过胶囊（`_chip_anim`）且宽度变了 → 整排一起过渡，否则直接落位。

        ⭐ A7（报告 §5）: 过渡时**整排 frame 动画比文字淡换晚 `CHIP_FRAME_DELAY_S`** ——
        文字先淡换（`_sync_trans_button` 的 `CATransition`，t≈0），整排再挪到位。
        这样"字在动的同时框也在动"的双重心智负担被拆开。
        """
        animate = self._chip_anim and not _reduce_motion()
        self._chip_anim = False
        self._chip_frame_gen += 1         # 让上一批还没跑的延迟动画作废
        gen = self._chip_frame_gen
        new = dict((id(b), r) for b, r in frames).get(id(self._btn_trans))
        if animate and new is not None and abs(new.size.width - chip_old.size.width) > 0.5:
            frames = [(b, r) for b, r in frames]        # 延迟回调要留住这批 frame
            if not self._chip_frames_later(frames, gen):
                self._chip_frames_now(frames, gen)      # 排不进 run loop 就同步做
            return
        for b, r in frames:
            b.setFrame_(r)

    def _chip_frames_later(self, frames, gen) -> bool:
        """把整排 frame 过渡排到 `CHIP_FRAME_DELAY_S` 之后。排不进去返回 False。"""
        if CHIP_FRAME_DELAY_S <= 0.0:
            return False
        try:
            from AppKit import NSTimer
            NSTimer.scheduledTimerWithTimeInterval_repeats_block_(
                CHIP_FRAME_DELAY_S, False, lambda _t: self._chip_frames_now(frames, gen))
            return True
        except Exception:                               # noqa: BLE001 排不进去就同步做, 观感退一档
            return False

    def _chip_frames_now(self, frames, gen) -> None:
        """整排一起过渡（同一个 `NSAnimationContext` 分组）。延后到点上的那一批走这里。"""
        if gen != self._chip_frame_gen:
            return                                      # 40ms 内又切了一次档 → 这批已过时
        try:
            from AppKit import NSAnimationContext
            NSAnimationContext.beginGrouping()
            NSAnimationContext.currentContext().setDuration_(MODE_CHIP_ANIM_S)
            NSAnimationContext.currentContext().setTimingFunction_(motion.ca_timing())
            for b, r in frames:
                b.animator().setFrame_(r)
            NSAnimationContext.endGrouping()
            return
        except Exception:                               # noqa: BLE001
            pass
        for b, r in frames:
            b.setFrame_(r)

    def _sync_trans_button(self):
        """按钮文字直接写状态(三档同一个胶囊外观, 不靠颜色区分 —— 见 MODE_CHIP_* 的注释)。"""
        b = self._btn_trans
        if self._chip_anim and not _reduce_motion():
            try:                                          # 字淡入淡出（层上的一次性转场）
                from Quartz import CATransition, kCATransitionFade
                t = CATransition.animation()
                t.setType_(kCATransitionFade)
                t.setDuration_(MODE_CHIP_ANIM_S)
                t.setTimingFunction_(motion.ca_timing())
                b.layer().addAnimation_forKey_(t, "chipTitle")
            except Exception:                             # noqa: BLE001
                pass
        b.setTitle_(TRANS_MODE_TITLE[self._trans_mode])
        if self._trans_mode == "zh":                      # 唯一不是用户自己选的档（自动识别到中文课切过来）→ 悬停要说清怎么出去
            b.setToolTip_("中文 —— 识别到这是中文课, 只出原文\n点一下回双语")
        else:
            b.setToolTip_(TRANS_TIP)
        if MODE_CHIP_ICONS:
            try:
                from AppKit import NSImage, NSImageLeading, NSImageSymbolConfiguration
                img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
                    TRANS_MODE_SYMBOL[self._trans_mode], None)
                img = img.imageWithSymbolConfiguration_(
                    NSImageSymbolConfiguration.configurationWithPointSize_weight_(11.0, 0.0))
                b.setImage_(img)
                b.setImagePosition_(NSImageLeading)
                b.setImageHugsTitle_(True)
            except Exception:                             # noqa: BLE001
                pass

    def _cycle_translate(self):
        """在两种模式间切换: 双语 ↔ 只英文(矫正)（纯转录 11-17 起不在胶囊里）。

        单按钮循环而不是两个独立开关: 顶栏宽度不增, 且三态互斥本就是一个枚举,
        拆成两个布尔会造出一个无意义组合(译开 + AI 关 = 要中文但不调模型, 做不到)。

        ⚠️ `zh`（中文课自动切出来的只转录档）**不在循环里** —— 当前是它时点一下回到
        「双语」（下一档的计算在 `next_trans_mode`，纯函数，测试钉着）。"""
        self._chip_anim = True               # 只有用户点击才做过渡（程序改档、启动恢复都直接落位）
        self.set_trans_mode(next_trans_mode(self._trans_mode))

    def _toggle_translate(self):
        """[已弃用] 旧的两态切换。保留以免外部调用点报错, 内部改走 _cycle_translate。"""
        self._cycle_translate()

    @property
    def trans_mode(self) -> str:
        """当前**显示着的**翻译档。`main.drain()` 拿它跟 `trans["mode"]` 比 ——
        不一致就是「自动切 zh 了，屏幕该跟上」（AppKit 只在主线程碰）。"""
        return self._trans_mode

    def set_trans_mode(self, mode: str) -> None:
        """四档（见 `TRANS_MODE_TITLE`；`zh` = 中文课自动切的只转录档，不进胶囊循环）。
        旧接口 set_translating(bool) 仍可用, 会映射成 both/en —— 保持向后兼容。"""
        if mode not in TRANS_MODE_TITLE:
            return
        self._trans_mode = mode
        if mode != "both":
            # 不出中文: 清掉可能在途的草稿译文/术语, 别让它们留在屏上误导
            self._draft_zh_val = ""
            self._draft_zh_base_len = None
            self._terms = []
            self._pinned_term = None
            # ⚠️ 答案缓冲(_answer_*)刻意**不在这里清**: 讲解是独立入口, 不被这个开关
            # 替代、也不依赖它。往这个清理块里加答案状态就是把"译关仍可用"打掉。
        # ⭐ **不调模型的档（`raw` / `zh`）：纲要是死的**（`DESIGN.md:187`「纯转录 | 一个模型请求都不发」，
        #    那一档下 `drain()` 根本不喂数据 → 纲要永远是空的）。
        #    → 关掉已经开着的纲要，并把**章节条隐藏、菜单项置灰**，
        #      三处判据必须一致 —— 否则用户点了没反应，会以为功能坏了（计划 §9.9/§9.10）。
        if lang_gate.no_llm(mode):
            if self._outline_on:
                self._close_outline()
            if getattr(self, "_split_on", False):      # 右栏同理：没有模型就没有总结，开着只剩一块空板
                self._toggle_split()
        if self._mi_outline is not None:
            # ⚠️⚠️ **光 `setEnabled_(False)` 没用 —— 实测（判据 T25）被 `autoenable` 覆盖掉了。**
            #    `NSMenu` 默认 `autoenablesItems = True`：它**按 target 响不响应 action
            #    自动改 `enabled`**，而我们的 target 永远响应 `clicked:`
            #    → `raw` 档下 `isEnabled()` 实测仍然是 `True`。
            # ⭐ 所以改用 AppKit 认可的信号：**把 action 拿掉**。没有 action 的菜单项
            #    autoenable 就判它不可用 → 变灰且点不动 ✅；切回来时把 action 放回去。
            #    ⚠️ 不用 `menu.setAutoenablesItems_(False)` —— 那会连**其余三项**一起
            #       变成"必须显式 enable"，等于为了这一项改了整张菜单的规则。
            self._mi_outline.setAction_(
                None if lang_gate.no_llm(mode) else "clicked:")
        self._sync_trans_button()
        self._apply_row_metrics(self._width)   # 只英 / 纯转录档行高收起英文那格（换回双语再放开）
        # ⚠️ 换字后胶囊宽度要跟着重算：原来切档不重排，「双语」那份宽度装「纯转录」会少约 4pt
        #    （裸文字时看不出，有了胶囊底就露馅）。`_layout` 只是几个 sizeToFit，不贵。
        self._layout()
        self._mark_dirty(urgent=True)
        self._note("trans_mode")
        self._on_translate(mode)

    def set_translating(self, on: bool) -> None:
        """向后兼容旧调用点: 开=双语, 关=只英文(矫正)。"""
        self.set_trans_mode("both" if on else "en")

    def _hide_window(self):
        self._set_hidden(True)

    def _toggle_hidden(self):
        self._set_hidden(not self._hidden)

    def _install_reopen(self) -> None:
        """再打开一次 ClassLive（双击 .app / 启动台 / 聚焦 / 终端再敲 `cl`）= 把字幕叫回来。

        ⚠️ 为什么要有（2026-10-14 作者问）：「–」把字幕藏进菜单栏，可菜单栏图标**会被挤没** ——
           刘海屏上图标一多，放不下的直接藏在刘海后面，系统不给任何入口；穿透模式同理（只能从菜单栏关）。
           LaunchServices 对已在跑的 bundle 不起第二个进程，而是给它发「重新打开」（`aevt`/`rapp`）；
           `cl` 那条路被单实例锁拦下时也补发一个（`instance_lock.poke`）。收到就：显示 + 提到最前 + 关穿透。
        ⚠️ 本 app 没有 NSApp delegate，所以不走 `applicationShouldHandleReopen:`，直接向
           `NSAppleEventManager` 注册这一个事件；注册失败不影响上课（只是少一条找回路）。
        """
        try:
            from AppKit import NSAppleEventManager, NSObject

            # ⚠️ 回调挂在**实例**上（`_cb`），不写进类的命名空间：`objc_own.own` 同一个 key 只定义一次类，
            #    闭包写进类里 = 永远调第一个 Overlay 的 `_reopen`（判据连跑两个 Overlay 时抓到的）。
            def handle(this, event, reply):                   # noqa: ARG001
                f = getattr(this, "_cb", None)
                if f:
                    f()
            h = objc_own.own("ReopenHandler", NSObject,
                             {"handleReopen_withReplyEvent_": handle}).alloc().init()
            h._cb = self._reopen
            self._targets.append(h)                           # 强引用：事件管理器不替我们留着它
            NSAppleEventManager.sharedAppleEventManager() \
                .setEventHandler_andSelector_forEventClass_andEventID_(
                    h, "handleReopen:withReplyEvent:", 0x61657674, 0x72617070)   # 'aevt' / 'rapp'
        except Exception as e:                                # noqa: BLE001
            print(f"⚠ 「再打开 = 叫回字幕」没装上：{e}", flush=True)

    def _reopen(self) -> None:
        if self._closed:
            return
        self._note("reopen")
        if getattr(self, "_through", False):
            self._toggle_through()                            # 穿透着的话叫回来也点不动 → 一并关掉
        self._set_hidden(False)

    def _install_bar_hover(self) -> None:
        """顶栏按钮跟着鼠标进出淡入淡出。**只动 alpha，不动 `isHidden`** —— 「字幕」那颗按钮的
        显隐归答案接管管（`_layout` 也靠 `isHidden` 判放不放得下），两套别搅在一起。"""
        self._bar_inside = False
        self._bar_shown = True
        self._bar_hide_at = time.monotonic() + BAR_GRACE_S
        try:
            from AppKit import (NSTrackingActiveAlways, NSTrackingArea, NSTrackingInVisibleRect,
                                NSTrackingMouseEnteredAndExited)
            owner = panel.make_hover_owner(self._bar_hover)
            self._targets.append(owner)                   # 强引用，防 GC
            area = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                ((0, 0), (0, 0)),
                NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect,
                owner, None)
            self._panel.contentView().addTrackingArea_(area)
        except Exception:                                 # noqa: BLE001
            self._bar_hide_at = None                      # 装不上就一直亮着（宁可打扰，不能找不到 ✕）

    def _bar_hover(self, inside: bool) -> None:
        self._bar_inside = bool(inside)
        if inside:
            self._bar_hide_at = None
            self._set_bar_shown(True)
        elif self._bar_hide_at is None:
            self._bar_hide_at = time.monotonic() + BAR_LEAVE_S

    def _bar_tick(self, now: float) -> None:
        """pump 里每帧调：到点且鼠标真不在窗内才淡出（进出事件丢了也不会藏在鼠标底下）。"""
        at = getattr(self, "_bar_hide_at", None)
        if at is None or now < at:
            return
        self._bar_hide_at = None
        if self._bar_inside or self._mouse_in_panel():
            return
        # ⚠️ 正在输入框里打字、或框里还有没交的字 → 不藏（输入框也跟着淡出，藏了等于把正在写的问题抹掉）
        #    再约一次：打完字（交了 / Esc）鼠标早已不在窗里，不会再有「移出」事件来触发淡出
        if self._is_editing() or (self._input.stringValue() or "").strip():
            self._bar_hide_at = now + BAR_LEAVE_S
            return
        self._set_bar_shown(False)

    def _mouse_in_panel(self) -> bool:
        try:
            from AppKit import NSEvent, NSPointInRect
            return bool(NSPointInRect(NSEvent.mouseLocation(), self._panel.frame()))
        except Exception:                                 # noqa: BLE001
            return True                                   # 判不了就当在里面 = 不藏

    def _bar_views(self) -> list:
        """跟着鼠标淡入淡出的那些：顶栏按钮 + 底下「提问或追问…」输入框和它的细线（2026-10-14 作者加的）。"""
        return list(self._bar) + [v for v in (getattr(self, "_input", None), getattr(self, "_input_rule", None))
                                  if v is not None]

    def _set_bar_shown(self, shown: bool) -> None:
        if shown == getattr(self, "_bar_shown", True):
            return
        self._bar_shown = shown
        views = [(b, self._bar_alpha(b, shown)) for b in self._bar_views()]
        if motion.reduce_motion():
            for b, a in views:
                b.setAlphaValue_(a)
            return
        try:
            from AppKit import NSAnimationContext

            def _fade(ctx):
                ctx.setDuration_(motion.STATE_S if shown else motion.EXIT_S)
                for b, a in views:
                    b.animator().setAlphaValue_(a)
            NSAnimationContext.runAnimationGroup_completionHandler_(_fade, None)
        except Exception:                                 # noqa: BLE001
            for b, a in views:
                b.setAlphaValue_(a)

    def _bar_alpha(self, v, shown: bool) -> float:
        """鼠标在窗里全亮；不在时（2026-11-17 换皮，Owen 认可的稿）：
        顶栏按钮退到 `uitokens.BAR_IDLE_ALPHA`（还看得见、点得到）、档位胶囊是状态不退、
        「提问或追问…」输入框照旧整个藏（它要从底部滑出来，字幕底边跟着让 —— 见 `_lift_target`）。"""
        if shown:
            return 1.0
        if v is getattr(self, "_input", None) or v is getattr(self, "_input_rule", None):
            return 0.0
        if v is getattr(self, "_btn_trans", None):
            return uitokens.CHIP_IDLE_ALPHA
        return uitokens.BAR_IDLE_ALPHA

    def _set_hidden(self, hidden: bool) -> None:
        """字幕窗收进菜单栏 / 拿回来。**只动窗口**：录音、转写、落盘全不受影响（pump 照跑，只是画在看不见的窗上）。

        藏：0.16 s 淡出再 `orderOut`（`motion.EXIT_S`）；显：从透明 `orderFrontRegardless` 淡入
        （`motion.STATE_S`，不抢焦点，同 `show()`）。「减弱动态效果」下不做淡变。
        「显示字幕」同时会把窗口提到最前 —— 关了「保持在最前」、被别的窗口盖住时也靠它找回。
        """
        if self._closed:
            return
        p = self._panel
        self._hidden = bool(hidden)
        # 立刻按新状态现算可见性：藏 → 马上进「不可见」档（不画、不 tick）；
        # 显 → `orderFrontRegardless` 之后那一次（本函数末尾）会走 `_land_everything()`。
        self._refresh_visibility()
        self._note("hide" if hidden else "show")
        if hidden:
            self._edge_tab_show()
        else:
            self._edge_tab_hide()
        mi = getattr(self, "_mi_hide", None)
        if mi is not None:
            mi.setTitle_("显示字幕" if hidden else "隐藏字幕")
        status = getattr(self, "_status", None)
        if status is not None and not getattr(self, "_engine_warn", False):
            try:
                status.button().setToolTip_("ClassLive 正在转写 · 字幕已隐藏" if hidden else "")
            except Exception:                 # noqa: BLE001
                pass
        quick = motion.reduce_motion()
        try:
            from AppKit import NSAnimationContext
        except Exception:                     # noqa: BLE001
            NSAnimationContext = None
        if hidden:
            if quick or NSAnimationContext is None:
                p.orderOut_(None)
                return

            def _fade(ctx):
                ctx.setDuration_(motion.EXIT_S)
                p.animator().setAlphaValue_(0.0)

            def _done():
                # ⚠️ 淡出途中又点了「显示」→ 这次的收尾不许把它藏掉
                if self._hidden:
                    p.orderOut_(None)
                p.setAlphaValue_(1.0)
            NSAnimationContext.runAnimationGroup_completionHandler_(_fade, _done)
            return
        if quick or NSAnimationContext is None:
            p.setAlphaValue_(1.0)
            p.orderFrontRegardless()
        else:
            if not p.isVisible():
                p.setAlphaValue_(0.0)
            p.orderFrontRegardless()

            def _fade_in(ctx):
                ctx.setDuration_(motion.STATE_S)
                p.animator().setAlphaValue_(1.0)
            NSAnimationContext.runAnimationGroup_completionHandler_(_fade_in, None)
        self._hide_traffic_lights()           # 红绿灯每次 orderFront 后会回来（同 `show()`）
        self._release_focus()
        self._presented = True                # 显 → 窗口真的在屏上了
        self._presented_t = time.monotonic()  # occlusionState 要跑一轮 run loop 才更新（见 _compute_visible）
        self._refresh_visibility()            # 显 → 到这里窗口真的在屏上了 → 落位并画一帧

    def _edge_tab_show(self) -> None:
        """藏起字幕时，在屏幕边上留一个小把手（2026-10-14 作者：「再点一次 App 太麻烦，能不能吸在屏幕边上」）。

        点它 = 「显示字幕」。窗口是懒建、复用的；坐标每次按字幕窗当前位置重算（`edge_tab_frame`）。
        ⚠️ 失败只打印：把手是「多一条找回路」，菜单栏和再打开 app 两条照旧在。
        """
        try:
            from AppKit import (NSFloatingWindowLevel, NSImageView, NSMakeRect, NSScreen,
                                NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel, NSColor)
            tab = getattr(self, "_tab", None)
            if tab is None:
                fp = panel.build(NSMakeRect(0, 0, TAB_W, TAB_H),
                                 NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel)
                fp.glass.layer().setCornerRadius_(TAB_W / 2 - 1)
                fp.window.setMovableByWindowBackground_(False)
                fp.window.setLevel_(NSFloatingWindowLevel)       # 字幕关了「保持在最前」也不许被盖住
                try:
                    fp.window.setCollectionBehavior_(self._panel.collectionBehavior())   # 全屏 PPT 上也跟着
                except Exception:                                # noqa: BLE001
                    pass
                icon = _pineapple_icon(pt=17.0)
                if icon is not None:
                    iv = NSImageView.alloc().initWithFrame_(NSMakeRect(0, 0, TAB_W, TAB_H))
                    iv.setImage_(icon)
                    iv.setImageScaling_(2)                # NSImageScaleNone：露出来那截只有 14pt 宽，默认会把图缩小
                    iv.setContentTintColor_(NSColor.whiteColor())
                    fp.glass.addSubview_(iv)
                    tab_icon = iv
                else:
                    tab_icon = None
                click = _make_click_view(self._edge_tab_click)
                click.setFrame_(NSMakeRect(0, 0, TAB_W, TAB_H))
                click.setToolTip_("点一下叫回字幕")
                fp.glass.addSubview_(click)
                owner = panel.make_hover_owner(self._edge_tab_hover)
                from AppKit import (NSTrackingActiveAlways, NSTrackingArea, NSTrackingInVisibleRect,
                                    NSTrackingMouseEnteredAndExited)
                area = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
                    NSMakeRect(0, 0, TAB_W, TAB_H),
                    NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect,
                    owner, None)
                click.addTrackingArea_(area)
                self._targets.extend([fp, owner, click])        # 强引用，防 GC
                self._tab = tab = fp.window
                self._tab_icon = tab_icon
            f = self._panel.frame()
            scr = self._panel.screen() or NSScreen.mainScreen()
            v = scr.visibleFrame()
            (x, y), (w, h), side = edge_tab_frame(
                ((f.origin.x, f.origin.y), (f.size.width, f.size.height)),
                ((v.origin.x, v.origin.y), (v.size.width, v.size.height)))
            tab.setFrame_display_(NSMakeRect(x, y, w, h), True)
            iv = getattr(self, "_tab_icon", None)
            if iv is not None:                                   # 图标放在露出来的那一截正中
                vis_x = TAB_TUCK if side == "left" else 0.0
                iv.setFrame_(NSMakeRect(vis_x, 0, TAB_W - TAB_TUCK, TAB_H))
            self._tab_side = side
            tab.setAlphaValue_(TAB_IDLE_ALPHA)
            tab.orderFrontRegardless()
        except Exception as e:                                   # noqa: BLE001
            print(f"⚠ 屏幕边的找回把手没摆上：{e}", flush=True)

    def _edge_tab_hide(self) -> None:
        tab = getattr(self, "_tab", None)
        if tab is not None:
            try:
                tab.orderOut_(None)
            except Exception:                                    # noqa: BLE001
                pass

    def _edge_tab_click(self) -> None:
        self._note("edge_tab")
        self._set_hidden(False)

    def _edge_tab_hover(self, inside: bool) -> None:
        tab = getattr(self, "_tab", None)
        if tab is not None:
            tab.setAlphaValue_(1.0 if inside else TAB_IDLE_ALPHA)

    def _toggle_on_top(self):
        """「保持在最前」：开 = 浮动层（默认，全屏 PPT 上也看得见）；关 = 普通窗口，别的窗口能盖住它。"""
        from AppKit import NSFloatingWindowLevel, NSNormalWindowLevel
        self._on_top = not self._on_top
        self._panel.setLevel_(NSFloatingWindowLevel if self._on_top else NSNormalWindowLevel)
        self._note("on_top" if self._on_top else "not_on_top")
        mi = getattr(self, "_mi_top", None)
        if mi is not None:
            mi.setState_(1 if self._on_top else 0)

    def bind_diarize(self, fn, on: bool) -> None:
        """Soniox 连上后由 `main` 调：菜单「区分说话人」点了就 `fn(新状态)`（`StreamASR.set_diarize`，不阻塞）。"""
        self._diar_fn = fn
        mi = getattr(self, "_mi_diar", None)
        if mi is not None:
            mi.setState_(1 if on else 0)
            mi.setAction_("clicked:")               # 有 action 才点得动（autoenable 的规矩）

    def _toggle_diarize(self):
        mi = getattr(self, "_mi_diar", None)
        fn = getattr(self, "_diar_fn", None)
        if mi is None or fn is None:
            return
        on = not bool(mi.state())
        try:
            fn(on)
        except Exception:                           # noqa: BLE001
            return
        mi.setState_(1 if on else 0)
        self._note("diarize_on" if on else "diarize_off")

    def set_on_top(self, on: bool) -> None:
        """开课时按设置窗的默认值落位（`ui_prefs`）。和菜单「保持在最前」同一条路，只是不翻转。"""
        if bool(on) != self._on_top:
            self._toggle_on_top()

    def _toggle_through(self):
        """切换鼠标穿透(仅从菜单栏调用; 面板按钮在穿透后会失效)。"""
        self._through = not self._through
        self._panel.setIgnoresMouseEvents_(self._through)
        if getattr(self, "_status", None) and getattr(self, "_mi_through", None):
            self._mi_through.setTitle_(
                "关闭鼠标穿透" if self._through else "开启鼠标穿透")

    def notice(self, msg: str, warn: bool = False, still: str = ""):
        """引擎状态通知(云端降级/恢复), 由 main 经 streamq 转到主线程调用。

        字幕区不打断 —— 课上看的是内容; 状态走菜单栏图标(🎧→⚠️)加 tooltip,
        终端里留一份文字记录。`still` = 仍在生效的告警(翻译 / 转写各一路, 换行分隔):
        一路恢复、另一路还挂着时图标留 ⚠️, tooltip 换成还挂着的那几条。"""
        active = bool(still) or warn
        self._engine_warn = active
        status = getattr(self, "_status", None)
        if status is not None:
            try:
                btn = status.button()
                # ⚠️ 有图标时 title 只放告警（恢复 = 清空）；原来恢复时写回「🎧」，
                #    图标旁边就多挂一个耳机 emoji（菠萝图标上线时发现）。没图标才用字当图标。
                base = "" if btn.image() is not None else "🎧"
                btn.setTitle_("⚠️" if active else base)
                btn.setToolTip_((still or msg) if active else "")
            except Exception:                 # noqa: BLE001
                pass
        print(("⚠ " if warn else "✅ ") + msg, flush=True)

    # ---- 收尾卡（2026-09-28）----------------------------------------------
    # 为什么要有这一组：收尾原来是「关掉窗口 → 在终端里问 → 同步精修 11 分钟」
    # （精修 2026-10-12 起默认不跑；但收尾仍然跑在 worker 上，这组机制照旧需要），
    # 而收尾跑在 AppKit 主线程上 → 界面冻死、退不掉（实测挂过 4 小时 12 分）。
    # 现在窗口全程留着，✕ 就是退出口，问话与进度都在卡上。
    def wake_ask(self, away_s: float, timeout: float | None = None):
        """合盖醒来后的那张卡「还在上课吗？」（策略在 `lid_policy`）。**不阻塞**、主线程调。

        返回把手 `{"tick": fn, "close": fn}`：主循环每轮调 `tick()`，返回 `None`（还在等）/
        `"continue"` / `"end"`（点了下课或超时）。卡建不起来返回 `None`（调用方按「下课」走）。
        ⚠️ 不复用 `_wrapup_card`：下课之后收尾那张卡还要用那个槽位。
        """
        import lid_policy
        try:
            import wrapup as wrapup_mod
        except Exception:                                 # noqa: BLE001
            return None
        timeout = lid_policy.ANSWER_S if timeout is None else float(timeout)
        card = wrapup_mod.build(title="还在上课吗？")
        if card is None:
            return None
        try:
            panel.place_beside(self._panel, card["panel"])
        except Exception:                                 # noqa: BLE001
            pass
        ans: dict = {"v": None}
        card["set_status"](lid_policy.ask_text(away_s))
        card["set_buttons"]([("继续上课", lambda: ans.__setitem__("v", "continue")),
                             ("下课", lambda: ans.__setitem__("v", "end"))])
        deadline = time.monotonic() + timeout

        def tick():
            if ans["v"] is None:
                left = deadline - time.monotonic()
                if left > 0 and not self._closed:
                    card["set_hint"](lid_policy.hint_text(left))
                    return None
                ans["v"] = "end"                          # 超时 / 窗口被关 = 下课
            card["close"]()
            return ans["v"]

        card["set_hint"](lid_policy.hint_text(timeout))
        return {"tick": tick, "close": card["close"], "_card": card, "_ans": ans}

    def ask_save(self, n: int, timeout: float = 20.0, where: str = ""):
        """问「这笔笔记存不存」。**自己 pump ** —— 所以这些秒里窗口一直是活的。

        ⚠️ **问话必须留在主线程**，不能丢进 worker：实测「worker 线程里做 `input()`
           会偷走后续输入」（在第 2 个提示按的回车被第 1 个的孤儿 reader 吃掉）。
           而且 AppKit 本来就只能在主线程碰。

        返回 `True`=存 / `False`=不存（**只有这两种**）。

        ⚠️ **超时 = 存**（20 秒，2026-10-14 作者从 60 改短；同 `main.ASK_TIMEOUT_S`）；**问话期间关窗也 = 存**（2026-09-30 改）。
           两条与终端那条同一个纪律：「绝不能因为一次走开或误点丢掉整节课」。
           **要放弃必须显式点「不存」。**

        ⚠️⚠️ **「进来时窗口就已经关着」不算「问话期间被关」**（2026-09-30 补）。
           ✕ 是浮窗模式的**正常停止方式**，所以双击那条路走到这里时 `_closed`
           **本来就是 True**（`_quit` 先 `close()` 再回调）。上一版把循环条件写成
           `not self._closed` → **循环一次都不跑** → 卡上那句「存入 Obsidian 吗？」
           只活了 **85 毫秒**（本机实测）就被「正在收尾…」盖掉、按钮一起撤走 ——
           **用户根本来不及看见，等于每节课都不问**。
           → 只有**这次问话期间新关的窗**才提前收工（那条按「存」走，见下）。

        ⚠️⚠️ **为什么把「关窗」从「放弃」改成「存」**（2026-09-30，真事故）：
           朋友的机器上就这么丢了一节课的笔记 —— 课上完点 ✕ 停止，窗口**没撤**
           （`a96024f` 起窗口全程留着，它是唯一的退出口），旁边冒出一张卡问「存不存」，
           他**又点了一次 ✕** 想把窗口关掉 → 落进「放弃」那条 → 一个字笔记都没写。
           ⚠️ 卡上那句「关窗 = 放弃这份笔记」**没人会读**，而代价是整节课。
           那两次 ✕ 都**不是**"我要丢掉笔记"的意图 —— 所以现在只有**显式点「不存」**
           才算放弃。

        ⚠️ 顺带：`_closed` 一个标志扛两件事（「课已经停了」/「用户正看着卡说不存」）——
           **2026-09-29 那次只修了一半**（「进来时窗口已经关过」不算放弃），
           剩下那半（问话期间关窗）拖到 2026-09-30 才按上面那条改掉。
        """
        try:
            import wrapup as wrapup_mod
        except Exception:                                 # noqa: BLE001
            # 卡起不来不该让收尾停 —— 退回「默认存」，与终端超时同一条路。
            return True
        ans: dict = {"v": None}
        card = _open_wrapup_card(self, wrapup_mod, f"本次共记录 {n} 句双语。\n保存笔记吗？"
                                 + (f"\n📂 存到：{where}" if where else ""))
        if card is None:
            return True
        card["set_buttons"]([("保存", lambda: ans.__setitem__("v", True)),
                             ("不存", lambda: ans.__setitem__("v", False))])

        deadline = time.monotonic() + timeout
        # ⚠️⚠️ **进来之前就关着的窗不算数**（2026-09-30 修）。判据是「这次问话期间
        #    新关的窗」——同 2026-09-29 那半条的做法。写成 `not self._closed` 会让
        #    循环一次都不跑：卡建出来的 85 毫秒后就被改成「正在收尾…」，等于不问。
        already_closed = bool(self._closed)
        while ans["v"] is None and not (self._closed and not already_closed):
            left = deadline - time.monotonic()
            if left <= 0:
                break
            card["set_hint"](f"{left:.0f} 秒后自动保存")
            self.pump()
            time.sleep(0.05)

        if ans["v"] is None:
            # 超时 **或** 窗口被关掉 —— 两条都按「默认存」走（同一条纪律）。
            # ⚠️ 必须**和"点了存入"走同一段状态切换**：原来这里直接 `return True`，
            #    于是整个精修期间卡上一直留着「存入 / 不存」两个按钮（回调只写 `ans`，
            #    此后没人再读）和最后那句「0 秒后自动存入…」——
            #    用户点「不存」会以为反悔生效了。（2026-09-28 OCR 审计发现。）
            ans["v"] = True
        if ans["v"]:
            # 继续用它显示进度：切成「干活中」，不换卡（换卡会闪一下）。
            # ⚠️ 与 `wrapup_open` / `wrapup_progress` 用**同一句**（2026-10-12）：
            #    用户点完「存入」之后看到的就是这句话，不该先是「正在收尾…」
            #    再被下一句盖掉。
            card["set_status"]("正在生成笔记…")
            card["set_hint"]("")
            card["set_buttons"]([])
        else:
            card["close"]()
            self._wrapup_card = None
        return bool(ans["v"])

    def wrapup_open(self) -> None:
        """不问「存不存」时也要有张收尾卡（没设笔记库那条路）—— 结论要留在它上面等用户点关闭。"""
        try:
            import wrapup as wrapup_mod
            _open_wrapup_card(self, wrapup_mod, "正在生成笔记…")
        except Exception:                                 # noqa: BLE001
            pass

    def wrapup_begin(self, cancel) -> None:
        """进入「干活中」阶段。**现在什么都不做**（口子留着，调用点不动）。

        ⚠️⚠️ 这里原来装一个 **[跳过精修] 按钮**。2026-10-12 精修改成默认不跑
           （Owen：「精修不再必须，保留相关代码但不执行，只生成笔记」）——
           卡上就不该再出现一个「跳过一件根本不会发生的事」的按钮。
        ⚠️ **`cancel` 仍然有用**（所以参数留着）：Ctrl+C 与终端那条路照旧置位它，
           `writer.close(cancel=…)` 在**批次边界**放弃精修与复习层
           （见 `obsidian_writer.close` 的 docstring + `polish.polish_entries` 那段）。
           它必须跨线程，因为收尾跑在 worker 上、而 Python 的信号只在主线程跑（PEP 475）。
        """

    def wrapup_progress(self, stage: str, done: int, total: int) -> None:
        """⚠️ 这个**从工作线程被调** —— UI 回写一律回主线程（`CLAUDE.md` 的不变量）。

        形状照 `entry_panel._make_batch_card` 那份来：回调在工作线程里，`callAfter` 回主线程。
        ⭐ 3.11：进度**按完成量算**、阶段清单固定 5 行（`note_progress`），不再只写一句
           「正在生成笔记…」—— 计划 §6 的假进度问题（原来报的是「正在等第几块」）。
        """
        try:
            import note_progress as _np
            p = getattr(self, "_np_prog", None)
            if p is None:
                p = _np.Progress(course=str(getattr(self, "_np_course", "") or ""),
                                 history=_np.load_history(
                                     course=str(getattr(self, "_np_course", "") or "")))
                self._np_prog = p
            cur = getattr(self, "_np_stage", "")
            key = _np.stage_of(stage)
            if key != cur:
                self._np_stage = key
                p.begin(key)
            p.tick(key, int(done or 0), int(total or 0))
            self._np_render()
        except Exception:                                 # noqa: BLE001
            # ⚠️ 进度模型坏了退回旧的单行状态词 —— 绝不因为进度让收尾卡看起来卡住。
            self._wrapup_ui(self._wrapup_show, "正在生成笔记…")

    def _np_render(self) -> None:
        """把 `note_progress` 的快照画到卡上（状态行 + 阶段清单 + 提示行）。"""
        import note_progress as _np
        p = getattr(self, "_np_prog", None)
        if p is None:
            return
        snap = p.snapshot()
        head, rows, hint = _np.card_lines(snap, elapsed_s=p.elapsed())
        text = head + (("\n" + rows) if rows else "")
        self._wrapup_ui(self._np_show, text, hint or None)

    def _np_show(self, text: str, hint: str | None = None) -> None:
        """主线程：状态行（可多行清单）+ 提示行。"""
        card = getattr(self, "_wrapup_card", None)
        if card is None:
            return
        try:
            if hint is not None:
                card["set_hint"](hint)
        except Exception:                                 # noqa: BLE001
            pass
        card["set_status"](text)

    def wrapup_handed_off(self) -> None:
        """⭐ 3.11 F：笔记已经交给后台进程 —— 卡片改成「后台生成中」，可以关窗了。

        ⚠️ **这不是"完成"**：笔记还没有。文案必须让用户知道去哪里看结果
           （桌面笔记库 / Obsidian），而不是说「已保存」—— 那是假话。
        ⚠️ 工作线程不调它（只有主线程那条收尾路会调），所以这里不必再回主线程。
        """
        self._np_stage = "handoff"
        try:
            card = getattr(self, "_wrapup_card", None)
            if card is not None:
                card["set_status"]("笔记已交给后台生成")
                card["set_hint"]("可以关窗口了；写好后在笔记库里出现")
        except Exception:                                 # noqa: BLE001
            pass

    def wrapup_progress_finish(self, ok: bool = True) -> None:
        """收尾结束：给进度模型收口并把**本次各阶段耗时**写进历史（ETA 的样本）。

        ⚠️ 从工作线程调（同 `wrapup_done`）。失败时 `ok=False` —— 只影响最后那格。
        """
        try:
            import note_progress as _np
            p = getattr(self, "_np_prog", None)
            if p is None:
                return
            cur = getattr(self, "_np_stage", "")
            if cur:
                p.finish(cur, ok=bool(ok))
            if ok:
                p.all_done()
            else:
                p.fail("收尾失败")
            _np.save_timing(p.durations(), course=str(getattr(self, "_np_course", "") or ""))
        except Exception:                                 # noqa: BLE001
            pass

    def wrapup_done(self, ok: bool, msg: str) -> None:
        """⚠️ 同样**从工作线程被调**。看板不自动关 —— 由 main 决定去留。"""
        # ⚠️⚠️ **必须在这里同步置位，不能等 `_wrapup_finish` 去置。**
        #    `_wrapup_ui` 走 `AppHelper.callAfter`（= `performSelectorOnMainThread:
        #    withObject:waitUntilDone:NO`）—— **即使从主线程调也只是入队**，要等下一轮
        #    runloop 才执行。而调用方（main 的「失败留住」循环）紧接着就求值
        #    `wrapup_acknowledged()`，而那次求值**先于任何 `pump()`** → 此刻
        #    `_wrapup_finish` 还没跑，`getattr(..., True)` 的默认值 `True` 直接放行
        #    → 循环一次都不转：失败结论一闪而过、卡也没等到用户点「关闭」就被收掉。
        #    （2026-09-28 OCR 审计发现。）
        self._wrapup_acked = False
        self._wrapup_ui(self._wrapup_finish, bool(ok), str(msg or ""))

    def _wrapup_ui(self, fn, *a) -> None:
        """把一次 UI 回写送回主线程。**卡不在就静默** —— 收尾的显示不该反过来拦住收尾。"""
        from PyObjCTools import AppHelper

        def go():
            try:
                fn(*a)
            except Exception:                             # noqa: BLE001
                pass
        try:
            AppHelper.callAfter(go)
        except Exception:                                 # noqa: BLE001
            pass

    def _wrapup_show(self, text: str) -> None:
        card = getattr(self, "_wrapup_card", None)
        if card is not None:
            card["set_status"](text)

    def _wrapup_finish(self, ok: bool, msg: str) -> None:
        card = getattr(self, "_wrapup_card", None)
        if card is None:
            # ⚠️⚠️ **没有卡就没有「看没看见」可等 —— 必须在这里就置位。**
            #    `wrapup_done()` 是在**工作线程**里同步把 `_wrapup_acked` 置 False 的，
            #    而这条提前返回会让它永远停在 False → main 的「失败留住」循环
            #    `_spin(ack)` 会一直等到用户**关掉主窗口**才退出 —— 而屏上既没有卡、
            #    也没有「关闭」可点，看着就是**收尾卡住不动**。
            #    这条路可达：用户点「不存」之后 `_wrapup_card` 已是 None；
            #    或者 `import wrapup` / `wrapup.build()` 失败时也没有卡。
            #    （2026-09-28 审查指出。）
            self._wrapup_acked = True
            return
        try:
            # 自带图标的那句（📄 没设笔记库）不再叠一个 ✅ —— 它不是「成功」。
            mark = "" if msg.startswith("📄") else ("✅ " if ok else "⚠ ")
            card["set_status"](mark + (msg or "收尾结束"))
            card["set_hint"]("")
            # ⚠️ 留一个「关闭」按钮而不是自动消失：**失败时不能一闪而过**。
            #    作者 2026-09-28 选的是「成功自动退，失败留住」—— 去留由 main 决定，
            #    这里只保证两种情况下都有一个能点的出口，并把「点了」记下来。
            def ack():
                self._wrapup_acked = True
                card["close"]()
            self._wrapup_acked = False
            card["set_buttons"]([("关闭", ack)])
        except Exception:                                 # noqa: BLE001
            pass

    def wrapup_acknowledged(self) -> bool:
        """用户看完成功/失败的结论了吗（点了卡上的「关闭」）。

        ⚠️ 只有 Overlay 有「看没看见」这个概念 —— TerminalUI 那条路结论是直接
           `print` 的，从来不需要等确认，它的实现恒返回 True。
        """
        return bool(getattr(self, "_wrapup_acked", True))

    def wrapup_close(self) -> None:
        card = getattr(self, "_wrapup_card", None)
        if card is not None:
            try:
                card["close"]()
            except Exception:                             # noqa: BLE001
                pass
            self._wrapup_card = None


    # ---- 渲染 ----
    def _render(self):
        # 转录区(含历史/实时行/回收/跟随)整个交给 TranscriptView。
        # ⚠️ 一次 set_content 原子写完 —— 拆成 set_items + set_live 会让最新句
        #    既进历史又留在实时位, 屏上重复一行(见 TranscriptView.set_content)。
        #
        # 答案接管: 这里按"答案是否活跃"分支 —— 这是**唯一**喂 self._tv 的地方,
        # 所以答案要上屏只需要改这一处(Phase 3 的接管方案就建立在这条上)。
        # 切进/切出那一帧用 replace_items(整体替换, 不记追加): 条数从 N 条字幕变成
        # M 条答案行再换回来, 按差值记账会凭空多出 N-M 次"新句到达"(见它的注释)。
        if self._answer_on:
            rows = self._answer_view_rows()
            if self._tv_mode != "ans":
                self._tv_mode = "ans"
                self._tv.set_rows_verbatim(True)    # 行 = (大字中文讲解, 小字 EN：英文)
                self._apply_row_metrics(self._width)
                self._tv.set_scroll_hold(True)      # 读答案期间不许自动回底(坑 1)
                self._tv.replace_items(rows)
                # 答案是从第一行读起的**文档**, 不是"最新在最下"的字幕流
                self._tv.scroll_to_top()
            else:
                self._tv.set_content(rows, "", "", False)
        elif self._outline_on:
            # 课堂纲要接管（计划 §9.5）。⚠️ 插在答案**之后**、字幕**之前** ——
            # 那正是它的优先级：答案是一次性的深读，纲要是可反复回的骨架。
            if self._tv_mode != "outline":
                self._tv_mode = "outline"
                self._tv.set_rows_verbatim(True)    # 行 = (大字, 小字)，原样解释
                self._apply_row_metrics(self._width)
                self._tv.set_scroll_hold(True)      # 读纲要期间不许自动回底
                self._tv.replace_items(self._outline_snapshot)
                # ⚠️ 落点是**分隔线**，不是顶也不是底（`scroll_to_index` 里有三条约束）
                self._scroll_outline_to_divider()
            else:
                # ⚠️ 同答案那条：**别每帧 replace_items**。
                #    纲要没有流式增量，所以这里**什么都不做**就够 ——
                #    打开时已经填过一次，之后只有关掉再打开才会变（快照冻结）。
                pass
        elif self._tv_mode != "cap":
            self._tv_mode = "cap"
            self._tv.set_rows_verbatim(False)
            self._apply_row_metrics(self._width)
            self._tv.set_scroll_hold(False)
            self._tv.set_speakers(self._log.labels, self._live_spk)
            self._tv.replace_items(self._history)
            self._tv.scroll_to_bottom()
        else:
            # 流式中英文行用 ASR 原句占位（修正版的 EN 在 ZH 之后才来，`finalize` 时整句换上）；
            # ⚠️ 不往 `_cur_en` 里拼 —— `stream_en` 是追加的，拼进去会和修正版粘在一起。
            if LAYOUT_D:
                # D: 草稿并进最底那一行（四种组合 + 草稿桥, 见 caption_flow 文件头）
                # ⭐ 3.11 端点换行：下一句的草稿**第一次**要上屏（上一句已定稿下屏）→ 此刻定它
                #    接不接在最后一行后面；定了不改（封口 / 定稿都照这个走 —— 不跳）。
                _busy = bool(self._streaming or self._cur_zh or self._cur_en or self._cur_en_seed)
                if (self._draft_join is None and self._join_on and self._draft
                        and not _busy):
                    self._draft_join = self._join_decide()
                r = caption_flow.caption_rows(
                    self._history, cur_en=self._cur_en, cur_zh=self._cur_zh,
                    seed_en=self._cur_en_seed, streaming=self._streaming,
                    draft=self._draft, draft_zh=self._draft_zh_val,
                    draft_over=self._draft_over, now=self._clock(),
                    final_t0=self._final_t0, last_final_t=self._last_final_t,
                    merge_live=self._merge_live, bridge_zh=self._seed_zh,
                    draft_join=bool(self._draft_join))
                if (self._draft_join is None and _busy and self._draft_over and self._draft
                        and r.live_kind == "draft" and r.live_en == self._draft):
                    # 上一句译了太久（`HOLD_MAX_S`），下一句的草稿已经单独占了一行上屏 → 就是新行
                    self._draft_join = False
                self._flow_due = r.recheck_at
                self._tv.set_zh_expected(self._trans_mode == "both")
                self._tv.set_speakers(self._log.labels, self._live_spk)
                self._tv.set_content(r.items, r.live_en, r.live_zh, r.live_visible,
                                     r.live_kind)
            else:
                _en = (self._cur_en_seed or self._cur_en) if self._streaming else self._cur_en
                self._tv.set_speakers(self._log.labels, self._live_spk)
                self._tv.set_content(
                    self._history, _en, self._cur_zh,
                    bool(self._streaming or self._cur_zh or self._cur_en))
        # 草稿与 💡 术语解析钉在面板底部, 不参与滚动
        self._render_draft()
        # 「↓ N 句新的」：往回翻时下面又攒了几句定稿（`_set_items` 记的数）。
        # ⚠️ 放这里（而不是 `_set_items` 里）: 提示归宿主画, 视图只报数。
        self._sync_newline_pill()
        # 术语行 / ❓ 点拨换内容时淡换（2026-10-14 动效一轮：原来一下跳过去）
        _g_old = self._label_cache.get("gloss")
        self._set_cached("gloss", self._gloss_lbl, self._gloss_text(), fade=True)
        if self._label_cache.get("gloss") != _g_old:
            self._gloss_attr()
        if LAYOUT_D and self._label_cache.get("gloss") != _g_old:
            self._place_header_text()       # 术语在顶栏：宽度变了，章节条跟着让
        # 不再每次渲染都 orderFrontRegardless(会高频打扰窗口服务)
