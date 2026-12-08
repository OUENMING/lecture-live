"""课后笔记 v2：**教授讲什么就讲什么** + 从零基础讲到那个程度 + 课件核对（step 2/3）。

## 这一版与旧版的三处根本不同

| | 旧（`obsidian_writer.REVIEW_SYS`） | 新（本模块） |
|---|---|---|
| 输入 | 只有转录 | 转录 + **本课课件片段**（`materials.Materials`）+ 术语表 |
| 口径 | 「绝不引入外部知识」→ 只能复述（`docs/PLAN-notes-and-ui.md` §0 的病根） | 拆事实/理解：🎙 忠实 · 📖 课件 · 📚 标准理论，冲突按 📖>📚>🎙 裁定 |
| 版式 | 英文为主 + 每条 3 语言层次 | **中文连贯讲解**（直觉→定义→为什么→怎么用→例题→变式），术语写「中文（English term）」 |

## 作者的五条硬要求（2026-10-17，逐条落在 prompt 里）

1. **教授讲到的必须讲，一个不漏** —— `lecture_points`（带时间戳）是覆盖度清单，
   `sections` 是笔记小节；两者对照表进笔记 §覆盖度，可人查。
2. **从零基础讲到教授那个程度**：是什么（说人话）→ 为什么需要 → 考试怎么考 → 例题。
3. **教授没讲到的补基础**：`prereq` 字段（揉碎了讲前置概念）。
4. **题目扩展**：教授例题（`example`，含每步"为什么"）+ 变式（`variants`）+ 补全题（`faded`）。
5. **中文讲解为主**，术语首次出现「中文（English term）」；正确性三道核 + 「修正说明」。

## 三道 LLM 调用（每节课）

    review×N（按 70 句分块，带课件片段）  →  align×1（覆盖度 + 课件对齐）
                                          →  verify×1（数字/公式三道核）

⚠️ 全部**注入 `chat`**（`chat(system, user, max_tokens) -> dict`）：判据零网络、零真 key。
⚠️ 失败一律 fail-soft：某块失败只少那一块（旧版同款纪律），绝不抛。
"""
from __future__ import annotations
import copy
import dataclasses
import json
import os
import note_math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

REVIEW_CHUNK = 70           # 每块喂多少句（同旧版：块太大 JSON 会被截断）
REVIEW_WORKERS = 5
#: ⭐ 3.10.6：复习层**整段**的硬预算。到点还没回来的块丢掉，笔记照写（标部分生成）。
#:    原来没有总预算，单块 300 秒 × 3 次 = 最坏 15 分钟 —— 下课卡住的主要来源之一。
#: ⭐ 2026-11-30：300 → 600（同 `NOTE_DEADLINE_S` 90 → 150）：单次能等更久，整段也得放宽，否则后一波块会被砍成「部分生成」。
#: ⭐ 2026-12-08：`CLASSLIVE_REVIEW_BUDGET_S` 可覆盖（120–1800，坏值退默认）—— runner 单次等 200 s 时设 900，
#:    否则后一波块排不上（单块 3 次 × 160 s）。桌面不设。
def _review_budget() -> float:
    try:
        v = float(os.environ.get("CLASSLIVE_REVIEW_BUDGET_S", "") or 600.0)
    except ValueError:
        return 600.0
    return v if 120.0 <= v <= 1800.0 else 600.0


REVIEW_TOTAL_BUDGET_S = _review_budget()


class _DaemonExecutor(ThreadPoolExecutor):
    """工作线程是 **daemon**、且不登记进 `_threads_queues` 的线程池（3.11 退出用）。

    ⚠️ 为什么不能直接用 `ThreadPoolExecutor`（2026-11-03 实测）：预算到点 `review()`
       已经返回、笔记也落盘了，但一条还卡在 `chat`（单次上限 `NOTE_DEADLINE_S`）里的
       工作线程会把**进程退出**拖满 —— `concurrent.futures.thread._python_exit` 退出时
       join `_threads_queues` 里的**所有**线程（daemon 也 join），`threading._shutdown`
       再 join 非 daemon。实测：预算 0.3 s、chat 睡 3 s → 进程退出用了 3.1 s。
    ⚠️ 方法体抄自 CPython 3.12.13 的 `ThreadPoolExecutor._adjust_thread_count`，只改两处：
       `daemon=True`、不写 `_threads_queues`。仓库运行时固定在
       `ClassLive.app/Contents/`（3.12.13）—— 升级 Python 时要重新对一遍；
       行为由 `tests/test_note_v2.py::ReviewBudgetExit` 的退出计时判据盯着。
    """

    def _adjust_thread_count(self):
        import concurrent.futures.thread as _cft
        import weakref
        if self._idle_semaphore.acquire(timeout=0):
            return

        def weakref_cb(_, q=self._work_queue):
            q.put(None)

        num_threads = len(self._threads)
        if num_threads < self._max_workers:
            t = threading.Thread(
                name="%s_%d" % (self._thread_name_prefix or self, num_threads),
                target=_cft._worker,
                args=(weakref.ref(self, weakref_cb), self._work_queue,
                      self._initializer, self._initargs),
                daemon=True)
            t.start()
            self._threads.add(t)
REVIEW_MAX_TOKENS = 6000    # 关思考时的每块上限（旧口径，保留）
# ⭐ F11-9：**思考 low 档**的每类预算 —— 实测（test key，7 次真调用）：
#   review 块最大 content≈3964 / reasoning=4483（合计 7943）；repair 2332；verify 532；overview 223。
# 提案 = max(content) + max(reasoning)×1.5，向上取整到千。
# ⭐ F12：finish_reason 探针（5 片 × low/high）实测**两档各 1/5 撞 `length`**
#   （low completion=10998/reasoning 8046；high 10998/8935）——11000 太贴顶 → review 提到 14000。
REVIEW_MAX_TOKENS_THINKING = 14000   # 11000 时低档也会撞 length；high 曾到 10403（reasoning 8502）
REPAIR_MAX_TOKENS_THINKING = 4000    # 403 + 1929×1.5 ≈ 3297
VERIFY_MAX_TOKENS_THINKING = 2000    # 365 + 167×1.5 ≈ 616
OVERVIEW_MAX_TOKENS_THINKING = 1500  # 91 + 132×1.5 ≈ 289
SHORTEN_MAX_TOKENS_THINKING = 4000   # 未单独实测（输出≈一节的压缩）；按 review 比例保守给
# ⚠️ Worker（通行码）输出上限 **16384**（2026-10-18 14:42Z 部署）→ review 的 14000 不会被压。
#    仍保留"截断 → 关思考重来"兜底（见 llm_client.chat_json）。
ALIGN_MAX_TOKENS = 2000
VERIFY_MAX_TOKENS = 2500

#: 能画的图（**固定菜单**）—— 模型只选 kind + 给参数，画法是 `note_html` 里写死的。
#: 理由：让模型写绘图代码 = 让它在"正确性"上开出第二个战场；固定菜单里
#: 每一个 kind 都是由代码保证正确的（成本曲线/三次函数/供需图正好覆盖
#: 作者点名的三类：AC-MC、函数驻点、供需曲线）。
PLOT_KINDS = {
    "cost_curves": "TC=aq³+bq²+cq 的 AC 与 MC 曲线（标出 min AC 与 MC=AC 交点）。"
                   "params: {a,b,c}",
    "function_cubic": "三次函数 f(x)=ax³+bx²+cx+d 的曲线（标出驻点、凹凸、极值）。"
                      "params: {a,b,c,d}",
    "supply_demand": "线性供求：Qd=d0−d1·p、Qs=s0+s1·p（标出均衡点）。"
                     "params: {d0,d1,s0,s1}",
}

REVIEW_SYS = """你是课堂笔记写作者。给一名靠中文听英文课的本科生写**课后自学笔记** ——
目标是：**一个没去上课的学生，只看这份笔记就能把这段课学会**。

读者是谁：The reader is a Chinese-speaking first-year undergraduate at an English-taught
university. They attended this lecture but could not fully follow it; they have no textbook,
slides or recording — these notes are their only way to re-learn THIS lecture.
（课程不限经济学 —— 数学、CS、社会学都可以；按内容类型写，不套学科标签。）

输入：一段逐句中英转录（带 [HH:MM:SS] 时间戳）；可能另附**本课课件/试卷的检索片段**。

## 一、教授讲到的必须讲（覆盖度）
先把这段里教授讲的**每一个知识点**列进 `lecture_points`（一个不漏，带时间戳）；
再为**每一个**知识点写一节 `sections`。宁可小节多、不要合并知识点。

⚠️ 若用户消息里有【本课章节骨架】：**它就是这段课的知识点清单，粒度不许改** ——
   每个章都要有**至少一节** `sections`（节标题用章的标题起头），
   "要点"里列的每一条都要被某一节讲到、并原样（可整理成句）进 `lecture_points`。
   实时要点是课堂上一句句记下来的：**合并两条 = 丢内容**，宁可两小节。

## 二、每一节怎么写（一位懂这门课的老助教，给"来上过课但没完全跟上"的同学讲）
你是**懂这门课的人**：自信、具体、大白话 —— 助教课下给同学把这一节讲明白，
**由浅入深、娓娓道来**。不是学生复述课上听到的东西（"教授指出…"整节**最多出现一次**），
也不是教科书腔。
⚠️ **不要任何"装置"**：不写"本节的重点是："「必会三条」「先记住这三点」这类标语；
不写"首先…其次…最后…"的流水账链、不写"需要注意的是""值得一提""总而言之""这节课很重要"。
把话说进句子里，不要给句子上标签。
⚠️ **一遍说完**：同一个意思不许换个说法再说一遍（车轱辘话）；不把标题改成一句话当讲解；
前一段给过的背景，后一段不再重复。同一个数字/式子**全篇只在真正需要它的地方出现**。
⚠️ **过渡段 / 课务 / 学生提问这类"没在讲知识"的片段**：不许单独成段 —— 能并进邻段就一句话
带过，不能就索性不写。
⚠️ 正文里**不许写钟点时间戳**（`12:50:41` 这种）—— 时间在节标题上；要指位置写（第 N 节）。
⚠️ **有把握的语气**：普通陈述**不许**用"可能 / 大概 / 似乎 / 也许 / 应该是 / 大概率"对冲；
只有**真的核不出的数字或原话**才写一次「⚠ 课上没讲清：…」（一节最多一处）。
其余情况就笃定地写 —— 你懂这个内容。
⚠️ **能举例子就举例子**：每个概念配一个**具体例子**；**每个例子带标签**（HTML 与 md 里都看得见）：
　🎙 **课上**：题面/数字**逐字**来自转录或课件；对不上就不许贴。
　✏️ **自补**：你自己出的（半截的补全、或全新例子）—— 讲解/例题/变式/补全/自测哪里都能用，
　　　只要知识正确、数字从头到尾算得对（机械核会逐条重算）。
　🎙+✏️「按口述还原」：转录只留片段，但**有一个函数能复现每一个片段数字**，且能从头验到尾
　　　（求导/代入都复核得出）→ 可以还原，标签写 🎙+✏️「按口述还原」；复现不了就**只留片段**：
　　　🎙 写「课上算出 ≈2.89，函数没录全」，另配一个 ✏️ 自补例。
　　（一个道理，各科同构。经济例：片段只剩「2.89」与「60 乘它 + 500 除以它」，还原成
　　　`AC(q)=60q+500/q` → 取点 q*≈2.89、答案 P=AC(q*)≈346.4。物理例：片段只剩「2.5 秒」
　　　与「20 减 5 乘它」，还原成 `v(t)=20-5t` → 取点 t=2.5 s、答案 v=7.5。）
　⛔ **片段数字不许换角色**：2.89 是取点 q* 就不能当答案 —— 答案必须拿函数现算
　　（P=AC(q*)≈346.4，**不是** P≈2.89；物理同理：2.5 s 是时间，速度要拿 v(t) 现算）。
　✗ 反面例（把同一个数换个名字说两遍，不算还原）："最低为 2.89，所以答案就是 2.89"
⚠️ **极值题必须有真的最值点**：求导=0 且二阶条件成立；**不许**用 q→∞ 之类的极限充当最小值
（无穷远处的趋向值不是最小值）。没有最低点就明说"没有最低点"。
讲同一个道理的重复例子**只留一个**。
⚠️ **卡点**：老师哪一步是"跳着讲"的（默认你会、多数同学卡住的那一步），就在讲解的
行文里用一两句大白话把它补出来。**补什么由那一步本身决定，不要套用固定句式**；
只在真有跳步时写，不许当固定栏目；成块的前置知识仍走 `prereq`（两边不许说同一件事）。
⚠️ **开头句说"它是什么 / 为什么在意它"**，不许写"期末常考""考试要考""常考题型"这类应考话。
每节按这条线走（不用写小标题，把内容排成这个顺序就行）：
① 它是什么、为什么会在意它（大白话）→ ② 一个带真实数字的例子 → ③ 正式的说法/公式（LaTeX）
→ ④ 学生真正容易错的那一处（一句话点破）。
⚠️ **教一种能做的题的节**（求 / 推 / 分类），最后用**一句大白话**收口：看到什么样的题、
第一步做什么（数学/理科：「看到求极值的题，先写函数、令导数为零、再代回」；
非数学课：「看到『比较 A 和 B』，先定两个比较维度、再逐项对」）。
写进 `conclusion` 字段（渲染层接在正文末尾）；**不加标签**、不做表；
概念 / 历史 / 课务这类没有题型的节留空。
⚠️ **篇幅只设上限**（见用户消息里这段的"字数上限"）：写超是违规，**没写够不违规** ——
   绝不许为凑字数加话；宁可短。
⚠️ **不要退化成考点清单**：真正的列举（步骤、分类、对比项）才用 bullet，其余写成连贯段落。

**照着这个语感写**（两段**格式示范**，内容是别处的、照抄内容算错）：
> 利息本身也会生利息，所以"每年 5%、存三年"不是在 1000 欧上简单加 150 欧。举个例子：
> 1000 欧元按复利存三年是 1000×1.05³ ≈ 1157.6 欧，利息约 157.6 欧，比单利多 7.6 欧 ——
> 多出来的就是"利滚利"。写成式子就是 $FV = PV(1+r)^n$。最容易错的是把年数当加法：
> 1000×(1+5%×3) 算的是单利；两个都要会，但别混。
> 半衰期也不是"等它衰掉一半"，而是**每过一个半衰期、浓度乘一次 0.5**：从 100 份开始，
> 两个半衰期后剩 25 份 —— 写成式子就是 $N(t)=N_0(1/2)^{t/T}$。最容易错的是把"两个半衰期"
> 读成"剩一半的一半"之外再打一次折；先写清楚每个半衰期发生**一次**乘以 0.5，再代。

另外按需填：
- `q`：**本节回答的一个问题**（≤30 字，问句）—— 读者复习时只看这一问就该想起这一节。
- `cues`：1–3 条**线索问题**（≤25 字/条）：复习时盖住正文、只看问题自问自答用的 ——
  只问**概念 / 方法 / 结论**（答得出 = 这一节真懂了）；**不许问纯算术**（"5.3除以3等于多少？"
  这种计算器就能答的题帮不了复习，写了也会被丢掉）。
- `conclusion`：**题型一句话**（≤40 字）：这节教的题"看到什么 → 第一步做什么"；
  概念 / 历史 / 课务这类没有题型的节留空（渲染层把它接在正文末尾，不加标签）。
- `algebra`：**代数主线**（≤80 字）：只列式子与结果的推导主线（这节真的用公式推了才填，可空）。
- `intuition`：**一句人话直觉**（≤40 字）：不写公式也能记住的那种说法（可空）。
- `prereq`：理解这一节需要、而**教授没讲**的前置知识 —— 揉碎了补上（懂就空着）。
  ⚠️ 单步"跳讲"的补话写在正文里（见上面的「卡点」），这里只放**成块**的前置知识，两边不重复。
- `prereq_link`：这一节用到上一节的什么（衔接一句话，第一节能空）。
- `example`：**教授课上做的例题，完整写出来** —— 题目 + 一步步解 + **每步为什么**。
  教授没做例题就空着；有例题而你没写全，是最严重的失分。
- `variants`：在例题基础上给 1–2 道**变式题**（含完整解答步骤）。
- `faded`：把例题的关键步骤挖空的**补全题**（答案分开写）。
- `pitfalls`：学生最容易错的地方。
- `qa`：这一块的**自测题**（3–5 题，三档都尽量有），每题标 `tier`：
  **基础** = 回忆一个定义/事实；**中等** = 换个数字或案例用一次；**挑战** = 合两个想法、或抓一个坑。
  答案里的数字必须自洽（会过机械核）。
- `compare`：**2–4 个容易被学生混起来的东西**的对照表（经济：AC vs AVC vs MC；CS：Sigmoid vs
  ReLU；文科：两种研究方法）—— 只有"分不清、老混"的内容才放。例：
  {"title": "三种成本指标", "cols": ["", "平均成本 AC", "边际成本 MC"],
   "rows": [{"label": "定义", "cells": ["$TC/q$", "$dTC/dq$"]},
            {"label": "最低点处", "cells": ["与 MC 相等", "穿过 AC 最低点"]}], "src": "lecture"}
  ⚠️ 表**替掉**它覆盖的那段对照讲解（正文只留一句话指到表）；对照列 2–4、行 2–7、
  每格 ≤40 字（可写公式）；每节至多 1 张、全讲至多 3 张；格子数字和正文一个待遇（照过三道核）。
- `flow`：本节教的一个**有序流程**（3–7 步）：算法（forward → loss → backprop → update）；
  一类题的解法（找 AC → 令 AC'=0 → 验二阶导 → 代回）。例：
  {"title": "梯度下降一轮", "steps": [{"label": "前向传播", "detail": "算出预测与损失"},
            {"label": "反向传播", "detail": "链式法则算各层梯度"},
            {"label": "更新参数", "detail": "沿负梯度走一步"}], "loop_to": 1, "src": "lecture"}
  ⚠️ 只讲**一类题/算法怎么做**，**不要**拿它复述某一道具体题的步骤（那是 example 的 steps，
  两边不许重复）；迭代算法可以 `loop_to: 1` 指回第几步（从 1 数）。不合适就别放。

## 二之二、例题怎么写（⭐ 2026-10-18 起：**顺序不许换** —— 来源 → 计划 → 程序 → 讲解）
看到课上做了例题，**先填三个字段、最后才写讲解**（讲解照机器算出来的值写）：

① `source_check`（**先看课上到底给了什么**，不许跳）：
   {"quote": "出处里逐字给的原话/式子（≤80 字）", "anchor_ts": "HH:MM",
    "verdict": "complete|fragment|none"}
   · `quote` 必须**逐字**来自转录或课件片段；`anchor_ts` 是你看到那句话的**转录时间戳**
     （就用给你的那段里 [HH:MM:SS] 上的时刻）。
   · complete=题面全部给定都在出处里；fragment=只给了片段（如只念了 `2.89`「60 乘它加 500」）；
     none=课上没给、这题是你自补的。
② `plan`：{"knowns": ["已知…（逐条）"], "target": "要求的量（**写清含义和单位**，如「P（价格，欧元）」）",
   "steps": ["打算怎么一步步算（纯文字，不给数字）"]}
   ⚠️ target 是**要回答的那个量**本身，不是它的取点（求价格就写 P，不是 q*）。
③ `program`（**代码算，你只填数据**）：一小串步骤，机器会执行并把值算准：
   [{"var": "q_star", "op": "argmin", "expr": "60*q + 500/q", "x": "q", "range": [1, 10]},
    {"var": "P", "op": "eval", "expr": "60*q + 500/q", "x": "q", "at": "q_star"}]
   · `op` 只许：**argmin / argmax**（区间内求极小/极大，必须真有内部极值点，落端点算失败）、
     **root**（区间内求零点）、**eval**（在 `at` 处代入）、**deriv**（在 `at` 处求数值导数）；
   · `var` 是这一步算出的变量名；`expr` 里的**自变量名要和 `x` 字段一致**
     （schema 例子里是 `q`；别把自变量写成别的字母）；可引用前面步骤的 `var` 与 `givens`；
   · argmin/argmax/root 要给 `range: [lo, hi]`；eval/deriv 要给 `at`（一个数、或前面算出的变量名）；
   · 题面里的符号常数写进 `givens`（如 {"K": 500}）；
   · **最后一步的 `var` 就是答案那个量（target）** —— 若答案是「把 q* 代回」，
     最后一步就该是 `eval`（var=P），不许停在 q*。
   ⚠️ **例题只要要算出一个数**（求极值 / 代入求值 / 求根），`program` 就是**必填** ——
     不给 program 的数值例题等于没验过，会被撤（宁缺）。给不出 program 就别做成数值例题
     （改成概念例，或按片段写）。纯定性例题（没有数要算）留空即可。
④ `steps` / `answer`（**讲解**，最后写）：照程序算出来的值，从头讲到尾。
   ⚠️ 讲解/步骤/答案里的**每个数字**都要等于程序算出的某个值、或题面给定
     （机器会逐一复核；对不上就返修，返不回来整块撤）—— 不许自己心算一个没算过的数。
   片段题（verdict=fragment）不许硬还原：按 §三 写「片段 + 一个 ✏️ 自补例」。

## 二之三、练习怎么给（⭐ F11 §4：**复用**，不是另造）
- `faded`（补全题）= **本节例题原样**，把**卡点那一步**挖空（数一个都不许换）——
  题目、给定、答案都是同一套；只是把最关键的一步留成空让读者填。
  （渲染时：HTML 挖空处点开才见答案；md 折叠。）没有例题就不给补全题。
- `variants`（变式）= 在例题基础上**换数字**的新题（标 ✏️，数字可以有程序/自己算，答案必须自洽）。
- `qa`（自测）三档要**分工**：
  **基础** = 一个**辨析**（题里放一个经典混淆项，如"产量 vs 价格"、"边际 vs 平均"）；
  **中等** = **只给起步**（"第一步该列哪个式子/用哪个模型"，不给最终数）；
  **挑战** = **定性参数变动**（"若 X 变大，Y 会怎样、为什么"）。
  ⚠️ 自测里只要出现**数值答案**，就和例题同等待遇：给 `program` 让机器算（不许心算）。
- **没有计算的节**（概念 / 历史 / 课务）：**不给**例题 / 变式 / 补全题；
  合适的对照表 `compare` / 步骤图 `flow` 可放，再加 **2 道概念自测**就够。

## 三、数学与例题的硬规矩（2026-10-17 验收抓到过反例，逐条遵守）
- **公式一律 LaTeX**：行内 `$…$`、独立 `$$…$$`。多项式/导数/分式都必须写，例如
  `$q^{3}-12q^{2}+60q$`、`$AC'(q)=2q-12$`、`$v(t)=20-5t$`。**不许**写 `q^3-3q^2+12q` 这种纯文本；
  **也不许用反引号包公式** —— 反引号 `` `…` `` 在页面上是**代码**样式，只留给真代码。
- **例题的题面只能来自两个地方**：🎙 教授课上**完整写出来**的式子，或 📖 课件/试卷原文
  （`example.title` 写明「📖 文件名 + 题号」或「🎙 HH:MM」）。
  ⚠️ 教授课上一道一道过的**试卷题**（如 "this was last year, question one"）两个来源都要标：
  `example.title` 写「📖 2025-12 期末卷 Exercise 5（🎙 13:29）」。只标 🎙 会让读者以为
  函数是转录里听来的（上课常常只念了片段）—— 判据会把这种例子挂进「未核对」。
  ⚠️ 题面里出现的**每个参数**都要能从出处推出来；答案里的数字都要能由题面算出。
  **严禁**把自编数字说成课上的（"课上已知…"）—— 自补就写 ✏️（见 §二）；
  不许在题面里写「假设」来圆场。
  课上只给了片段（如「the average cost at 2.89」「60 times this plus 500 divided by
  this point」）→ 按 §二：能**完整复现**（一个函数对得上每个片段数字、AC'=0 到 P=AC(q*)
  都能验）就标 🎙+✏️「按口述还原」；复现不了就把片段标 🎙（「函数没录全」）另配 ✏️ 自补例。
  **不许把片段数字当另一个量用**（2.89 是 q*，不许写成 P≈2.89）；没有函数的例子
  **不许给算出来的答案**（机械核核不了它，直接标 `unchecked` 也救不了 —— 宁缺毋滥）。
- 凡「在 q*=… 处取最小/最大」「代入得 v」的结论：写出是**哪个函数**、并把导数检验
  写出来（`AC'=0` 且 `AC''>0`）。没有函数就不许下极值结论。
__CALIBER__

## 三之三、正文纪律（作者 2026-10-17 验收点名，逐字遵守）
- **不许第一人称、不许写猜测过程**。正文只写结论；「我可能听错了」「或者我漏掉了」
  「可能是简化处理（假设……）」这类句子一律**不许出现**（渲染前的规则会删掉它们）。
- 不确定的事只有**一种固定写法**（原样照抄这一行，把 `……` 换成事实）：
  `⚠ 课上只给了片段：原题见 <📖 文件名/题号> / 未核对`
  例：`⚠ 课上只给了片段：原题见 📖 2025-12 期末卷 Exercise 7 / 未核对`。
- **引号里的英文必须是材料或转录里的逐字原文**。不许把两处原文用「…」拼成一句
  （渲染前会核：找不到逐字就**去掉引号**改转述）。引用教材原话时把「📖 文件 + 段」写出来。

## 三之二、正确性（比你写得漂亮重要）
- 每条事实标来源：🎙 课上（转录里确实讲过）/ 📖 课件（附给你的片段里确实有）/
  📚 标准理论（教科书级共识）。
- **转录没讲的事实只能来自 📖 片段或标 📚**；📚 用来讲通"为什么"，
  **绝不许编造本课的数字、例子、结论**。
- 冲突裁定序：📖 课件 > 📚 标准理论 > 🎙 转录。课上讲错、或 ASR 听错的要**改对**，
  并在 `corrections` 里写：{"where": 位置, "spoken": 课上原话, "fixed": 修正值,
  "basis": 依据（📖 文件名 或 📚 哪条理论）}。
- 数字/公式**三道核**：ⓐ 自己代进去算一遍（代数自洽）ⓑ 与 📖 片段里的数字对照
  ⓒ 核不了的**必须**在 `checks` 里标 `unchecked` —— 不许静默通过。
  `checks` 每条：{"claim": 断言（如 "MC(4)=12"）, "how": 怎么核的, "status": "ok|mismatch|unchecked"}。

## 四、语言与格式
- 正文**全中文**（除术语的英文原形、公式、引用原话）；术语的英文原形**交给渲染层**统一换，
  你只管把 `terms` 列全。
- `terms` 要**列全本节所有学科术语**：含元素名、化合物名、定律名、带公式符号的量名
  （`rms speed` / `molar mass` / `ammonium chloride`）。**不要只列生僻词** ——
  漏一条，正文里那个词就只剩中文，读者在考卷上认不出来。
- `sections` 里每个字段都是**单行字符串**（不出现换行、markdown 标记、引号）；
  `prose` / `steps` 是字符串数组，每个元素一段/一步。
- 适合画图的节给 `plot`：kind 只能从这三个里选 —— __PLOTS__（给不出参数就空着）。

输出严格 JSON（不许多余内容）：
{"title_zh": "本段主题（中文，≤20 字）",
 "lecture_points": [{"ts": "HH:MM", "point": "教授讲的知识点（中文一句）"}],
 "sections": [
   {"heading": "小标题（中文；有术语就写「中文（English term）」）",
    "q": "本节回答的问题（≤30 字，问句）",
    "cues": ["复习线索问题 1", "（至多 3 条，≤25 字/条）"],
    "ts": "本节起点时间戳",
    "prereq_link": "用到上一节的…（可空）",
    "prose": ["第一段", "第二段"],
    "prereq": "前置概念补课（可空）",
    "conclusion": "题型一句话：看到什么题、第一步做什么（≤40 字，可空）",
    "algebra": "代数主线：只列式子与结果（≤80 字，可空）",
    "intuition": "一句人话直觉（≤40 字，可空）",
    "example": {"title": "例题名（标出处，如 📖 Exercise 5）", "prompt": "题面",
                "source_check": {"quote": "出处里逐字的原话/式子", "anchor_ts": "HH:MM",
                                 "verdict": "complete|fragment|none"},
                "plan": {"knowns": ["已知…"], "target": "要求的量（含义+单位）",
                         "steps": ["打算怎么算（纯文字）"]},
                "givens": {"K": 500},
                "program": [{"var": "q_star", "op": "argmin", "expr": "60*q + 500/q",
                             "x": "q", "range": [1, 10]},
                            {"var": "P", "op": "eval", "expr": "60*q + 500/q",
                             "x": "q", "at": "q_star"}],
                "steps": [{"text": "这一步做什么", "why": "为什么这一步成立"}],
                "answer": "结论"},
    "variants": [{"q": "变式题", "steps": ["…"], "a": "答案"}],
    "faded": {"q": "补全题（步骤挖空）", "blanks": ["空1的答案", "空2的答案"], "a": "完整解"},
    "pitfalls": ["…"],
    "terms": [{"en": "English term", "zh": "中文"}],
    "sources": ["🎙 HH:MM", "📖 文件名"],
    "plot": {"kind": "cost_curves", "title": "图名", "params": {"a": 1}},
    "compare": {"title": "对照表名（标出处）", "cols": ["", "概念 A", "概念 B"],
                "rows": [{"label": "行头", "cells": ["…", "…"]}], "src": "lecture|self"},
    "flow": {"title": "流程名（标出处）", "steps": [{"label": "≤16 字", "detail": "≤50 字（可省）"}],
             "loop_to": null, "src": "lecture|self"}}]},
 "qa": [{"q": "自测题（中文题干，术语用英文）", "a": "答案（含步骤）", "tier": "基础|中等|挑战", "kind": "concept|calc|trap"}],
 "corrections": [{"where": "…", "spoken": "…", "fixed": "…", "basis": "…"}],
 "checks": [{"claim": "…", "how": "…", "status": "ok"}],
 "terms": [{"en": "本课出现的学科术语", "zh": "中文"}],
 "review_plan": ["课后可以先做的 2–3 件事（中文，带分钟数）"]}
只输出 JSON。"""

#: 有骨架时的对齐（**辅助**，作者第六轮第 2 条）。
#: ⭐ 它不再负责覆盖度的**数字**：那句"每条要点给一行"的输出要点上百条时会被
#: `max_tokens` 截断 → `{}` → 三节课全报"0/117 条落到节里"。数字由
#: `note_cover.report` 按时间窗自己算；这里只留两样**模型看得见而代码看不见**的：
#: 笔记引用了哪些课件、以及它觉得哪几条没讲到（当提示，最多 10 条）。
ALIGN_SYS_SK = """你在给一节英文课的**复盘笔记**做**课件核对**。输入是：
① 这节课的知识点清单（来自课堂实时分章 + 实时要点，每条前面有编号 `[n]`）；
② 这份笔记的小节标题清单。
请输出严格 JSON：
{"materials_used": ["笔记里引用到的课件文件名"],
 "not_covered": [{"i": <编号（整数，原样抄）>, "why": "为什么觉得没讲到（≤20 字）"}],
 "notes": "一句总评（≤60 字）"}
⚠️ `not_covered` **最多 10 条**：只写你确实在小节标题里找不到出处的，编号只许原样抄。
⚠️ 覆盖度的数字由代码按时间窗算、不看你这一栏 —— 这一栏只是给作者的提示。
⚠️ 只做对照，不改写知识点。只输出 JSON。"""

ALIGN_SYS = """你在给一节英文课的**复盘笔记**做覆盖度核对与课件对齐。输入是：
① 教授这节课讲过的知识点清单（来自分块转录，按时间排序，已带时间戳）；
② 这份笔记的小节标题清单。

请输出严格 JSON：
{"covered": [{"point": "知识点（原样抄输入）", "section": "覆盖它的小节标题或 '缺失'"}],
 "materials_used": ["笔记里引用到的课件文件名"],
 "missing": [{"ts": "HH:MM", "point": "没被覆盖的知识点", "why": "为什么可能漏了（一句）"}],
 "notes": "一句总评：这份笔记的覆盖度如何、最该补什么（≤60 字）"}
⚠️ 只做对照，不要发明输入里没有的知识点。**输出要短**：每条的 `point` ≤20 字、
   `missing` 最多 10 条（长了会被截断，整份回执就废了）。只输出 JSON。"""

VERIFY_SYS = """你在给课堂笔记做**数字与公式的第三道核**（前两道是写作时的代数自洽与课件对照）。
输入是一批断言（公式/代入/方程的解），以及可能附上的课件片段。

⚠️ 每条断言前面标着它出自哪一类内容，核的**口径完全不同**：
  · `讲解（🎙/📖）` —— 课上讲的、课件里的数字断言。**只有这一类**可以判 mismatch。
  · `例题解` / `变式` / `补全题` / `自测` —— 那是笔记作者自己出的题。
    每题都附了**它自己那一道题的题面**：只按那一道题的参数核，
    别的题（例题、别的变式）的参数**与它无关**。
    ⚠️ 实测反例：变式写「价值 5 → 5−3=2」（对的），核的时候拿例题的
    「价值 4」去比 → 报成 mismatch，把一套对的解答改错了。
    这一类**一律不许判 mismatch**：不一致也别改，判 "unchecked"。

对每一条：
1. 自己把代数**重算一遍**（代入、移项、求导、解方程）；
2. 如果附了课件片段，对照里面的数字；
3. 判 status：
   - "ok"：重算结果与断言一致（或与课件一致）；
   - "mismatch"：重算结果与断言**不一致**（此时 note 里写正确的值）——
     **只对 `讲解（🎙/📖）` 那一类**；
   - "unchecked"：信息不足、算不出来，或出自模型自己出的题（**不许猜**，标它）。
输出严格 JSON：
{"items": [{"i": 序号, "status": "ok|mismatch|unchecked", "recomputed": "你算出来的值", "note": "依据或为什么不一致（≤60 字）"}]}
只输出 JSON。"""


#: 「五分钟串讲」（版式 A，作者 2026-10-18 拍板 + 当日追认）：合并后的一次小调用。
#: ⚠️ 输入只有合并后的小节（标题 + 讲解 + 关键结果），**没有转录** —— 转录一节课 3–5 万字，
#:    而串讲要的是"整节课的线"，不是逐句材料；输入大了这笔账（时长/费用）会失控。
#: ⚠️ `max_tokens=3500`（作者 2026-10-18 追认）：约 2500 字 + JSON 外壳的上限；
#:    截断（`finish_reason=="length"` 或 JSON 解析失败）按**失败**处理 —— 走速览兜底，
#:    不许把半截叙述印上去（半截的"串讲"比没有更坏）。
OVERVIEW_MAX_TOKENS = 3500
OVERVIEW_SYS = """你在给一节课的**课后笔记**写开头的「速览」——读者的处境是：**上过这节课**，
只是没完全跟上；现在扫一眼开头，把课上的线重新捡起来。**短**是第一要求。

输入：这节课每个单元（概念单元）的编号、标题、它回答的问题、结论（按课堂顺序。

## 怎么写
- **3–6 句连贯的话**（1–2 段，不要 bullet、不要小标题）。
- 说清：这节课讲了哪几件事、它们怎么连起来（一件事 → 下一件事的关系）。
- **不要推导、不要公式、不要举例子**；数字**最多出现一个**（全课最重要的那个）。
- 语气像同学问你"今天讲了啥"：自然、干脆、看得懂。
- 字数**不超过**用户消息里给的上限（上限，不是目标 —— 宁短勿长）。

## 硬规矩
⚠️ 只根据输入写：不许引入输入里没有的知识点、数字、人名；不许写"输入/材料"。
⚠️ 不许写猜测、感想、与内容无关的话。
⚠️ 术语照输入里的写法（中文（English））。

## 输出（严格 JSON）
{"summary": ["第 1 段（3–6 句）", "（需要的话）第 2 段"],
 "self_check": "一行自检：上过课但没跟上的同学读完后能不能想起这节课的线？yes/no + 哪里最弱（≤60 字）"}

只输出 JSON。"""


# ---------------------------------------------------------------- 清洗
def _one_line(v) -> str:
    return " ".join(v.split()) if isinstance(v, str) else ""


def _lines(v) -> list:
    """字符串数组 -> 单行字符串数组（元素里混进换行会破坏渲染的 callout 结构）。"""
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        s = _one_line(x)
        if s:
            out.append(s)
    return out


def _steps(v) -> list:
    """`[{"text","why"}]`（也容忍纯字符串数组 —— 模型偶尔会省掉 why）。"""
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        if isinstance(x, str):
            s = _one_line(x)
            if s:
                out.append({"text": s, "why": ""})
        elif isinstance(x, dict):
            t = _one_line(x.get("text") or x.get("step") or x.get("t"))
            w = _one_line(x.get("why") or x.get("reason"))
            if t or w:
                out.append({"text": t, "why": w})
    return out


def _terms(v) -> list:
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        if isinstance(x, dict):
            en, zh = _one_line(x.get("en")), _one_line(x.get("zh"))
            if en:
                out.append({"en": en, "zh": zh})
        elif isinstance(x, str) and _one_line(x):
            out.append({"en": _one_line(x), "zh": ""})
    return out


#: 例题从口述还原出来的标记（标题里有它 → 合标 `🎙+✏️`，F9b 作者点名）。
_RECON_LABEL = "🎙+✏️"
_RECON_WORD = "按口述还原"
#: 自补默认标（变式/挖空没标 emoji → `✏️`；F9b 作者点名：代码里定，不靠模型写）。
_SELF_MARK = "✏️"
_LABELED = re.compile(r"^\s*(?:🎙|✏️|📖)")


def with_recon_label(title: str) -> str:
    """标题含「按口述还原」→ 合标 `🎙+✏️`（幂等：已合标的原样返回）。"""
    t = _one_line(title) if isinstance(title, str) else ""
    if not t or _RECON_WORD not in t:
        return t
    for pre in ("🎙+✏️", "🎙", "✏️"):
        if t.startswith(pre):
            t = t[len(pre):].lstrip()
            break
    return f"{_RECON_LABEL} {t}"


def _self_label(q: str) -> str:
    """无标签的变式/挖空 → 补 `✏️`（有 🎙/✏️/📖 的都不碰）。"""
    if not q or _LABELED.match(q):
        return q
    return f"{_SELF_MARK} {q}"


#: 对比表 / 步骤图的上限（作者 F10；**代码里强制**，不只靠提示词）。
CMP_COLS_MAX = 4            # 对照列（不含第一列行头）
CMP_ROWS_MAX = 7
CMP_CELL_MAX = 40
FLOW_STEPS_MAX = 7
FLOW_LABEL_MAX = 16
FLOW_DETAIL_MAX = 50
CMP_PER_LECTURE = 3
FLOW_PER_LECTURE = 3


#: 标签 emoji（标题里只许出现**一个** —— F11 cosmetic：`🎙 …（🎙 10:23）` 是双标签）。
_LABEL_EMOJI = re.compile(r"[🎙✏️📖]")
_EMPTY_PAREN = re.compile(r"[（(]\s*[)）]")


def _fold_labels(t: str) -> str:
    """标题里只留**一个**标签：剥首标签后，把正文里再出现的 🎙/✏️/📖 去掉（含括号里的）。**纯函数。**"""
    s = _one_line(t)
    if not s:
        return s
    first = ""
    for pre in ("🎙+✏️", "🎙", "✏️", "📖"):
        if s.startswith(pre):
            first = pre
            s = s[len(pre):].lstrip()
            break
    s = _LABEL_EMOJI.sub("", s)
    s = _EMPTY_PAREN.sub("", s)
    s = re.sub(r"([（(])\s+", r"\1", s)
    s = re.sub(r"\s+([)）])", r"\1", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    if first == "🎙+✏️":
        return f"🎙+✏️ {s}".strip()
    return f"{first} {s}".strip() if first else s


def _src_label(title: str, src) -> str:
    """compare/flow 的标题按 `src` 挂 🎙/✏️（F9 标签纪律；缺省保守 `✏️`）。幂等，且**只一个标签**。"""
    t = _one_line(title)
    if not t:
        return t
    mark = ("🎙" if str(src or "").strip().lower() in ("lecture", "🎙", "课上")
            else _SELF_MARK)
    for pre in ("🎙+✏️", "🎙", "✏️", "📖"):
        if t.startswith(pre):
            t = t[len(pre):].lstrip()
            break
    t = _LABEL_EMOJI.sub("", t)                 # ⭐ F11 cosmetic：正文里再出现的标签去掉
    t = _EMPTY_PAREN.sub("", t)
    t = re.sub(r"([（(])\s+", r"\1", t)
    t = re.sub(r"\s+([)）])", r"\1", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    return f"{mark} {t}"


def _cmp_cut(x, n: int) -> str:
    """格子文本截到 `n` 字；若截断了未闭合的 `$…$`，退到最后一个 `$` 之前（别露半截公式）。"""
    t = _one_line(x)
    if len(t) <= n:
        return t
    t = t[:n]
    if t.count("$") % 2:
        t = t[:t.rfind("$")].rstrip()
    return t


def _clean_compare(cmp) -> dict | None:
    """`compare` 规格校验 + 裁剪（F10）。**纯函数**；不合规 → `None`（调用方丢掉）。"""
    if not isinstance(cmp, dict):
        return None
    title = _one_line(cmp.get("title"))
    cols_in = cmp.get("cols")
    rows_in = cmp.get("rows")
    if not title or not isinstance(rows_in, list) or not isinstance(cols_in, list):
        return None
    if len(cols_in) < 3 or len(cols_in) > CMP_COLS_MAX + 1:  # 行头列 + 2–4 对照列
        return None
    cols = [_cmp_cut(c, CMP_CELL_MAX) for c in cols_in[:CMP_COLS_MAX + 1]]
    if any(not c for c in cols[1:]):                       # 对照列必须有名字
        return None
    ncol = len(cols) - 1
    rows: list = []
    for r in rows_in:
        if not isinstance(r, dict):
            continue
        label = _cmp_cut(r.get("label"), CMP_CELL_MAX)
        cells = [_cmp_cut(x, CMP_CELL_MAX) for x in (r.get("cells") or [])]
        if not label or len(cells) != ncol:
            continue                                       # 对齐不了的整行不要
        rows.append({"label": label, "cells": cells})
        if len(rows) >= CMP_ROWS_MAX:
            break
    if len(rows) < 2:
        return None
    return {"title": _src_label(title, cmp.get("src")), "cols": cols, "rows": rows}


def _clean_flow(fl) -> dict | None:
    """`flow` 规格校验 + 裁剪（F10）。**纯函数**；不合规 → `None`（调用方丢掉）。"""
    if not isinstance(fl, dict):
        return None
    title = _one_line(fl.get("title"))
    steps_in = fl.get("steps")
    if not title or not isinstance(steps_in, list):
        return None
    steps: list = []
    for st in steps_in:
        if isinstance(st, dict):
            label = _one_line(st.get("label"))
            detail = _one_line(st.get("detail"))
        else:
            label, detail = _one_line(st), ""
        if not label:
            continue
        steps.append({"label": label[:FLOW_LABEL_MAX],
                      "detail": detail[:FLOW_DETAIL_MAX]})
        if len(steps) >= FLOW_STEPS_MAX:
            break
    if len(steps) < 3:
        return None
    loop = fl.get("loop_to")
    try:
        loop = int(loop)
    except (TypeError, ValueError):
        loop = None
    if loop is not None and not (1 <= loop <= len(steps) - 1):
        loop = None                                        # 回到最后一步 = 没循环
    return {"title": _src_label(title, fl.get("src")), "steps": steps,
            "loop_to": loop}


#: ⭐ 2026-11-22 跨学科图元（`diagram`）：四种结构，模型只填数据。
DIAG_KINDS = ("timeline", "causal", "matrix", "tree")
DIAG_PER_LECTURE = 4
DIAG_LABEL_MAX = 24
DIAG_DETAIL_MAX = 50
WHY_Q_MAX = 40
WHY_A_MAX = 120


def _dcut(x, n: int) -> str:
    """图元文字截到 `n` 字：截断处落在英文单词中间就退回到词边界，并补「…」（实测
    「圣三一 Economics and So」）。**纯函数。**"""
    t = _one_line(x)
    if len(t) <= n:
        return t
    cut = _cmp_cut(t, n)
    if cut and cut[-1:].isascii() and cut[-1:].isalnum() and t[len(cut):len(cut) + 1].isalnum():
        sp = cut.rfind(" ")
        if sp > n // 2:
            cut = cut[:sp]
    return cut.rstrip(" ，,、") + "…"


def _lh(v) -> str:
    """matrix 的 `lo|hi` 归一（容错：low/high/0/1/否/是）；认不出 → 空串。"""
    # ⚠️ 不能写 `str(v or "")`：数字 0 / False 会先被 `or` 变成空串 → 认不出 → 那一格缺 →
    #    整张 matrix 被丢（OCR 11-22）。只有 None 才当空。
    if isinstance(v, bool):
        v = int(v)
    t = ("" if v is None else str(v)).strip().lower()
    if t in ("lo", "low", "0", "否", "低", "no", "n"):
        return "lo"
    if t in ("hi", "high", "1", "是", "高", "yes", "y"):
        return "hi"
    return ""


def _clean_diagram(dg) -> dict | None:
    """`diagram` 规格校验 + 裁剪。**纯函数**；不合规 → `None`（调用方丢掉）。"""
    if not isinstance(dg, dict):
        return None
    kind = _one_line(dg.get("kind")).lower()
    title = _one_line(dg.get("title"))
    if kind not in DIAG_KINDS or not title:
        return None
    L, D = DIAG_LABEL_MAX, DIAG_DETAIL_MAX
    out: dict = {"kind": kind, "title": _src_label(title, dg.get("src"))}
    if kind == "timeline":
        evs = []
        for e in (dg.get("events") or []):
            if not isinstance(e, dict):
                continue
            when, label = _dcut(e.get("when"), 12), _dcut(e.get("label"), L)
            if when and label:
                evs.append({"when": when, "label": label, "detail": _dcut(e.get("detail"), D)})
        if len(evs) < 3:
            return None
        out["events"] = evs[:8]
    elif kind == "causal":
        chain = []
        for c in (dg.get("chain") or []):
            label = _dcut(c.get("label") if isinstance(c, dict) else c, 16)
            if not label:
                continue
            d = str((c.get("dir") if isinstance(c, dict) else "") or "").strip().lower()
            d = {"↑": "up", "增": "up", "↓": "down", "减": "down"}.get(d, d)
            chain.append({"label": label, "dir": d if d in ("up", "down") else ""})
        chain = chain[:6]
        if len(chain) < 3:
            return None
        links = [_dcut(x, 20) for x in (dg.get("links") or [])][:len(chain) - 1]
        links += [""] * (len(chain) - 1 - len(links))
        out.update(chain=chain, links=links)
    elif kind == "matrix":
        axes = {}
        for a in ("x", "y"):
            ax = dg.get(a) if isinstance(dg.get(a), dict) else {}
            name, lo, hi = (_dcut(ax.get(k), 16) for k in ("name", "lo", "hi"))
            if not (name and lo and hi):
                return None
            axes[a] = {"name": name, "lo": lo, "hi": hi}
        cells = {}
        for c in (dg.get("cells") or []):
            if not isinstance(c, dict):
                continue
            key = (_lh(c.get("x")), _lh(c.get("y")))
            label = _dcut(c.get("label"), 16)
            if all(key) and label and key not in cells:
                cells[key] = {"label": label, "detail": _dcut(c.get("detail"), 40)}
        if len(cells) != 4:
            return None
        out.update(axes, cells=[{"x": x, "y": y, **cells[(x, y)]}
                                for y in ("hi", "lo") for x in ("lo", "hi")])
    else:  # tree
        root = _dcut(dg.get("root"), 16)
        kids = []
        for c in (dg.get("children") or []):
            if not isinstance(c, dict):
                c = {"label": c}
            label = _dcut(c.get("label"), 16)
            if not label:
                continue
            sub = [_dcut(x.get("label") if isinstance(x, dict) else x, 16)
                   for x in (c.get("children") or [])]
            kids.append({"label": label, "detail": _dcut(c.get("detail"), 40),
                         "children": [x for x in sub if x][:4]})
        if not root or len(kids) < 2:
            return None
        out.update(root=root, children=kids[:6])
    return out


def _clean_why(w) -> dict | None:
    """`why`（想一想）：问句 + 答案都要有；问句没问号就补一个。**纯函数。**"""
    if not isinstance(w, dict):
        return None
    q, a = _one_line(w.get("q")), _one_line(w.get("a"))
    if not q or not a:
        return None
    q = _cmp_cut(q, WHY_Q_MAX)
    if not q.endswith(("？", "?")):
        q += "？"
    return {"q": q, "a": _cmp_cut(a, WHY_A_MAX)}


#: ⭐ F11 ③（作者裁定）：同节里 flow 与例题步骤重合 ≥3 条 → 撤 flow
#: （"不要拿它复述某一道具体题的步骤"）；组件标题与**前面**某件同名 → 撤后来那件。
DUP_STEP_MIN = 3


def _comp_title_key(t) -> str:
    """组件标题的比对键：去掉标签 emoji 与空白/标点，小写。**纯函数。**"""
    return re.sub(r"[🎙✏️📖📚\s:：\-—–（()）]", "", str(t or "")).lower()


def _step_key(s) -> str:
    """一步的比对键：去空白与常见标点，小写。**纯函数。**"""
    return re.sub(r"[\s，。、；：,.;:（）()→=＝·/]", "", str(s or "")).lower()


def _common_run_len(a: str, b: str) -> int:
    """两串的**最长公共子串**长度（步短语很短，直接扫）。**纯函数。**"""
    if not a or not b:
        return 0
    best = 0
    for i in range(len(a)):
        for j in range(len(b)):
            k = 0
            while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k]:
                k += 1
            best = max(best, k)
    return best


def _steps_overlap(a: str, b: str) -> bool:
    """一步与另一步是否讲的是同一件事（包含关系，或有 ≥4 字公共串）。**纯函数。**"""
    x, y = _step_key(a), _step_key(b)
    if not x or not y:
        return False
    if x in y or y in x:
        return True
    return _common_run_len(x, y) >= 4


def dedupe_components(review: dict) -> tuple:
    """⭐ F11 ③：跨件重复闸（作者裁定）。返回（review, 丢掉清单, 提醒）。

    ① 同节里 `flow` 的步骤与本节例题 `example` 的步骤重合 ≥3 条 → 撤 flow；
    ② `compare`/`flow` 的标题与**前面**某件同名（归一化后）→ 撤后来那件。
    两处都进守卫台账（`dropped`）。
    """
    out = copy.deepcopy(review)
    dropped: list = []
    seen: set = set()
    for s in (out.get("sections") or []):
        if not isinstance(s, dict):
            continue
        for k in ("compare", "flow", "diagram"):
            comp = s.get(k)
            if not isinstance(comp, dict):
                continue
            tk = _comp_title_key(comp.get("title"))
            if tk and tk in seen:
                dropped.append(f"{k}「{_one_line(comp.get('title'))[:20]}」（同标题）")
                s.pop(k, None)
            elif tk:
                seen.add(tk)
        fl, ex = s.get("flow"), s.get("example")
        if isinstance(fl, dict) and isinstance(ex, dict):
            esteps = [f"{st.get('text', '')} {st.get('why', '')}"
                      for st in (ex.get("steps") or []) if isinstance(st, dict)]
            n = 0
            for fst in (fl.get("steps") or []):
                if not isinstance(fst, dict):
                    continue
                ftxt = f"{fst.get('label', '')} {fst.get('detail', '')}"
                if any(_steps_overlap(ftxt, e) for e in esteps):
                    n += 1
            if n >= DUP_STEP_MIN:
                dropped.append(f"flow「{_one_line(fl.get('title'))[:20]}」"
                               f"与例题步骤重合 {n} 条")
                s.pop("flow", None)
    warns = ([f"组件去重：丢了 {len(dropped)} 件（" + "、".join(dropped[:4])
              + ("…" if len(dropped) > 4 else "") + "）"] if dropped else [])
    return out, dropped, warns


def clamp_components(review: dict) -> tuple:
    """全讲上限：`compare` / `flow` 各 ≤3（作者 F10）。返回（review, 丢掉清单, 提醒）。

    ⚠️ 上限按**讲**算（跨节）—— 逐节的 schema 在 `_clean_section` 里已经收过一遍，
       这里是全篇的一刀（景象：模型在每节都放一张表）。
    """
    out = copy.deepcopy(review)
    dropped: list = []
    seen = {"compare": 0, "flow": 0, "diagram": 0}
    cap = {"compare": CMP_PER_LECTURE, "flow": FLOW_PER_LECTURE, "diagram": DIAG_PER_LECTURE}
    for s in (out.get("sections") or []):
        if not isinstance(s, dict):
            continue
        for k in ("compare", "flow", "diagram"):
            if k not in s:
                continue
            if seen[k] >= cap[k]:
                t = s.get(k) if isinstance(s.get(k), dict) else {}
                dropped.append(f"{k}「{_one_line(t.get('title'))[:24]}」")
                s.pop(k, None)
            else:
                seen[k] += 1
    warns = ([f"组件上限：丢了 {len(dropped)} 个超限的对照表/步骤图（"
              + "、".join(dropped[:4]) + ("…" if len(dropped) > 4 else "") + "）"]
             if dropped else [])
    return out, dropped, warns


# ⭐ F11 §1/§2：例题的来源核对 / 计划 / 程序 —— schema 清洗（纯函数）。
def _clean_source_check(sc) -> dict:
    """`source_check`：出处里**逐字**给的原话 + 时间戳 + 结论（complete/fragment/none）。"""
    if not isinstance(sc, dict):
        return {}
    d: dict = {}
    q = _one_line(sc.get("quote"))
    if q:
        d["quote"] = q[:120]
    at = _one_line(sc.get("anchor_ts"))
    if at:
        d["anchor_ts"] = at
    vd = _one_line(sc.get("verdict")).lower()
    if vd in ("complete", "fragment", "none"):
        d["verdict"] = vd
    return d


def _clean_plan(pl) -> dict:
    """`plan`：已知 / 要求的量（含义+单位） / 步骤（纯文字）。"""
    if not isinstance(pl, dict):
        return {}
    d: dict = {}
    kn = _lines(pl.get("knowns"))
    if kn:
        d["knowns"] = kn
    tg = _one_line(pl.get("target"))
    if tg:
        d["target"] = tg
    ps = _lines(pl.get("steps"))
    if ps:
        d["steps"] = ps
    return d


def _clean_givens(v) -> dict:
    """`givens`：题面里的符号常数 → 数值表。"""
    out: dict = {}
    if not isinstance(v, dict):
        return out
    for k, x in v.items():
        if isinstance(x, bool):
            continue
        if isinstance(x, (int, float)):
            out[str(k)] = float(x)
        else:
            try:
                out[str(k)] = float(str(x).strip())
            except (TypeError, ValueError):
                pass
    return out


def _clean_program(v) -> list:
    """`program`：步骤表（只搬运字段，合法性交给 `note_math.run_program` 判 ——
    坏程序要让**它自己的报错**浮出来（进返修），不许在这里静默丢掉。"""
    out: list = []
    if not isinstance(v, list):
        return out
    for st in v:
        if not isinstance(st, dict):
            continue
        d: dict = {"var": _one_line(st.get("var")), "op": _one_line(st.get("op")),
                   "expr": _one_line(st.get("expr")), "x": _one_line(st.get("x"))}
        rng = st.get("range")
        if isinstance(rng, (list, tuple)) and len(rng) == 2:
            d["range"] = [rng[0], rng[1]]
        if "at" in st:
            d["at"] = st.get("at")
        if d["var"] or d["expr"]:
            out.append(d)
    return out


def _clean_example(ex) -> dict:
    """`example` 字典 → 归一形状（`steps` 一律 `[{text, why}]`）。**唯一定义点**。

    ⚠️ 初始解析（`_clean_section`）与返修回写（`repair_exercises`）都走它 —— 模型偶尔
       把 `steps` 写成纯字符串数组，下游渲染（`st.get("text")`）/ `unit_cjk` 会
       `AttributeError` → 整份 HTML 被静默丢掉（DB 审查 D-10）。两处各写一份必漂。
    """
    if not isinstance(ex, dict):
        return {}
    steps = _steps(ex.get("steps"))
    expl = _one_line(ex.get("explanation"))
    if expl and all(expl != _one_line(st.get("text")) for st in steps):
        steps = steps + [{"text": expl, "why": ""}]     # 讲解最后写：折进 steps（会被渲染、会被核）
    if not (steps or _one_line(ex.get("prompt"))):
        return {}
    out = {"title": _one_line(ex.get("title")), "prompt": _one_line(ex.get("prompt")),
           "steps": steps, "answer": _one_line(ex.get("answer"))}
    sc = _clean_source_check(ex.get("source_check"))
    if sc:
        out["source_check"] = sc
    pl = _clean_plan(ex.get("plan"))
    if pl:
        out["plan"] = pl
    gv = _clean_givens(ex.get("givens"))
    if gv:
        out["givens"] = gv
    pg = _clean_program(ex.get("program"))
    if pg:
        out["program"] = pg
    # ⭐ F12 §2：verdict 的 "complete" 由**代码**复核（每个结论数字要在 quote 里
    #    或由 program 算出）；证不成立 → 强制 fragment + 标题挂「课上片段」。
    sc = note_math.enforce_source_verdict(out)
    if sc:
        out["source_check"] = sc
        if str(sc.get("verdict")) == "fragment" and sc.get("forced"):
            t = str(out.get("title") or "")
            if "片段" not in t:
                out["title"] = (t + "（课上片段）") if t else "课上片段"
    return out


def _clean_faded(fd) -> dict:
    """`faded`（挖空题）→ 归一形状；不合规/空返回 `{}`（调用方据此撤）。**唯一定义点**。"""
    if not isinstance(fd, dict):
        return {}
    q = _one_line(fd.get("q"))
    if not q:
        return {}
    return {"q": _self_label(q), "blanks": _lines(fd.get("blanks")),
            "a": _one_line(fd.get("a") or fd.get("answer"))}


def _clean_variants(vs) -> list:
    """`variants` → 归一形状（`steps` 一律 `[{text, why}]`）。**唯一定义点**。"""
    out = []
    for v in (vs or []):
        if not isinstance(v, dict):
            continue
        q = _one_line(v.get("q") or v.get("question"))
        if q:
            out.append({"q": _self_label(q), "steps": _steps(v.get("steps")),
                        "a": _one_line(v.get("a") or v.get("answer"))})
    return out


def _clean_section(s) -> dict:
    if not isinstance(s, dict):
        return {}
    head = _one_line(s.get("heading"))
    if not head:
        return {}
    r = {"heading": head, "ts": _one_line(s.get("ts")),
         "q": _one_line(s.get("q")),
         "cues": _lines(s.get("cues"))[:3],
         "conclusion": _one_line(s.get("conclusion")),
         "algebra": _one_line(s.get("algebra")),
         "intuition": _one_line(s.get("intuition")),
         "prereq_link": _one_line(s.get("prereq_link")),
         "prose": _lines(s.get("prose")) or _lines(s.get("detail")),
         "prereq": _one_line(s.get("prereq")),
         "pitfalls": _lines(s.get("pitfalls")),
         "terms": _terms(s.get("terms")),
         "sources": _lines(s.get("sources")),
         "variants": [], "steps": [], "example": {}, "faded": {}, "plot": {},
        "compare": {}, "flow": {}, "diagram": {}, "why": {}}
    # ⚠️ 组件归一走**唯一定义点**（`_clean_example`/`_clean_variants`/`_clean_faded`）——
    #    返修回写（`repair_exercises`）复用同一套（DB 审查 D-10）。
    r["example"] = _clean_example(s.get("example"))
    r["variants"] = _clean_variants(s.get("variants"))
    r["faded"] = _clean_faded(s.get("faded"))
    pl = s.get("plot")
    if isinstance(pl, dict) and _one_line(pl.get("kind")) in PLOT_KINDS:
        params = pl.get("params")
        r["plot"] = {"kind": _one_line(pl.get("kind")),
                     "title": _one_line(pl.get("title")),
                     "params": params if isinstance(params, dict) else {}}
    # ⭐ F10：对比表 / 步骤图 —— 模型只填数据；schema 不合规就丢、超限在代码里裁。
    cmp = _clean_compare(s.get("compare"))
    if cmp:
        r["compare"] = cmp
    fl = _clean_flow(s.get("flow"))
    if fl:
        r["flow"] = fl
    dg = _clean_diagram(s.get("diagram"))
    if dg:
        r["diagram"] = dg
    wy = _clean_why(s.get("why"))
    if wy:
        r["why"] = wy
    # ⭐ F9b（作者点名，代码里定不靠提示词）：
    #   · 「按口述还原」的例题 → 合标 🎙+✏️；· 空壳 example/faded/plot/compare/flow 直接摘掉。
    if r["example"].get("title"):
        r["example"]["title"] = _fold_labels(with_recon_label(r["example"]["title"]))
    for k in ("example", "faded", "plot", "compare", "flow", "diagram", "why"):
        if not r.get(k):
            r.pop(k, None)
    return r


def _clean(obj) -> dict:
    """一块的 JSON -> 规范化的 dict。缺字段一律丢弃，**绝不抛**。"""
    if not isinstance(obj, dict):
        return {}
    r: dict = {}
    for k in ("title_zh", "title"):
        v = _one_line(obj.get(k))
        if v:
            r["title_zh"] = v
            break
    pts = []
    for p in (obj.get("lecture_points") or []):
        if isinstance(p, dict):
            t = _one_line(p.get("point") or p.get("text"))
            if t:
                pts.append({"ts": _one_line(p.get("ts")), "point": t})
    if pts:
        r["lecture_points"] = pts
    secs = [x for x in (_clean_section(s) for s in (obj.get("sections") or [])) if x]
    if secs:
        r["sections"] = secs
    qa = []
    for x in (obj.get("qa") or []):
        if not isinstance(x, dict):
            continue
        q, a = _one_line(x.get("q")), _one_line(x.get("a"))
        if q and a:
            # ⭐ F7②：档位字段要留着（全讲按 基础/中等/挑战 各取 ≤2 题）。
            qa.append({"q": q, "a": a, "kind": _one_line(x.get("kind")),
                       "tier": _one_line(x.get("tier"))})
    if qa:
        r["qa"] = qa
    corr = []
    for x in (obj.get("corrections") or []):
        if not isinstance(x, dict):
            continue
        fixed = _one_line(x.get("fixed"))
        if fixed:
            corr.append({"where": _one_line(x.get("where")),
                         "spoken": _one_line(x.get("spoken")),
                         "fixed": fixed, "basis": _one_line(x.get("basis"))})
    if corr:
        r["corrections"] = corr
    checks = []
    for x in (obj.get("checks") or []):
        if not isinstance(x, dict):
            continue
        claim = _one_line(x.get("claim"))
        if claim:
            st = _one_line(x.get("status")).lower()
            checks.append({"claim": claim, "how": _one_line(x.get("how")),
                           "status": st if st in ("ok", "mismatch", "unchecked") else "unchecked"})
    if checks:
        r["checks"] = checks
    terms = _terms(obj.get("terms"))
    if terms:
        r["terms"] = terms
    plan = _lines(obj.get("review_plan"))
    if plan:
        r["review_plan"] = plan
    return r


# ---------------------------------------------------------------- 合并
def _dedup(items: list, key) -> list:
    seen, out = set(), []
    for x in items:
        k = key(x)
        if k and k not in seen:
            seen.add(k)
            out.append(x)
    return out


def sort_sections_by_ts(sections: list) -> list:
    """按 `ts` **稳定**排序（课堂顺序）。**全部分节都有可解析 ts 时才动** ——
    有一个解不出就原样返回（宁缺勿错序）。**纯函数。**

    ⚠️ F13 #5：实测 BUSI3243 §7 `[09:20]` 排在 §8 `[09:19]` 之前 —— 模型把某一节的
       ts 写错，读者看到的章节序就不是时间序。稳定排序：并列（同一分钟）保持原序。
    """
    secs = list(sections or [])
    ks = [_ts_seconds((s or {}).get("ts")) if isinstance(s, dict) else None for s in secs]
    if not ks or any(k is None for k in ks):
        return secs
    return [s for _i, s in sorted(enumerate(secs), key=lambda t: (ks[t[0]], t[0]))]


def merge_blocks(blocks: list) -> dict:
    """各块结果 -> 一份 review dict。**按块序**（合并顺序就是笔记顺序 = 课堂顺序）。

    ⚠️ 小标题加 `[HH:MM]` 前缀（多块时）：读者/模型都要知道"这段在课上的哪一段"，
       也是 `_render` 里回链的锚。
    """
    live = [b for b in blocks if b]
    if not live:
        return {}
    multi = len(live) > 1
    out: dict = {"sections": [], "qa": [], "corrections": [], "checks": [],
                 "terms": [], "lecture_points": [], "review_plan": []}
    for b in live:
        if b.get("title_zh") and not out.get("title_zh"):
            out["title_zh"] = b["title_zh"]
        for s in (b.get("sections") or []):
            if multi and s.get("ts"):
                s = dict(s, heading=f"[{s['ts'][:5]}] {s['heading']}")
            out["sections"].append(s)
        for k, key in (("qa", lambda x: x["q"].strip().lower()),
                       ("corrections", lambda x: (x["where"] + x["spoken"]).strip().lower()),
                       ("checks", lambda x: x["claim"].strip().lower()),
                       ("terms", lambda x: x["en"].strip().lower()),
                       ("lecture_points", lambda x: x["point"].strip().lower())):
            out[k].extend(b.get(k) or [])
        out["review_plan"].extend(b.get("review_plan") or [])
    def _key(k):
        return _DEDUP_KEY.get(k, lambda x: str(x).strip().lower())
    out = {k: (v if k in ("title_zh", "sections") else _dedup(v, _key(k)))
           for k, v in out.items()}
    out["sections"] = [s for s in out["sections"] if s]
    # ⭐ F13 #5：章节序按时间排（模型把某节 ts 写错时，读者读到的顺序还是课堂顺序）。
    out["sections"] = sort_sections_by_ts(out["sections"])
    return {k: v for k, v in out.items() if v}


_DEDUP_KEY = {
    "qa": lambda x: x["q"].strip().lower(),
    "corrections": lambda x: (x["where"] + x["spoken"]).strip().lower(),
    "checks": lambda x: x["claim"].strip().lower(),
    "terms": lambda x: x["en"].strip().lower(),
    "lecture_points": lambda x: x["point"].strip().lower(),
}


# ---------------------------------------------------------------- 速览（原五分钟串讲）
# ---------------------------------------------------------------- 速览（原五分钟串讲）
#: 速览的长度上限比例：正文上限的 10%（作者 2026-10-18 第七轮）。
FASTVIEW_SHARE = 0.10

#: 单个概念单元的分钟数上限（防模型乱标/重复标 ts：2026-10-18 实测 BUSI3243 有一节
#: 标 `09:20` 的内容其实在 10:0x，单节"时长"被算成 60 分钟 → 字数上限过宽 → 少压了字数；
#: ECS170 同理 53/36/23 分钟）。封顶只是收紧上限，方向永远是"宁少勿多"。
UNIT_MAX_MINUTES = 10.0

#: 速览上限的绝对帽（作者要求"3–6 句"≈ 200–400 字）。不设帽时被乱 ts 撑到 3206 字 →
#: 模型照着写 → 撞 `OVERVIEW_MAX_TOKENS=3500` 截断 → 「速览没生成」（BUSI 两次实录）。
FASTVIEW_MAX_CHARS = 600


def speedout_max_chars(minutes: float) -> int:
    """速览的字数上限：正文上限的 10%，且**封顶 600 字**（`FASTVIEW_MAX_CHARS`）。"""
    return max(120, min(FASTVIEW_MAX_CHARS,
                        int(CEILING_PER_MIN * float(minutes or 45.0) * FASTVIEW_SHARE)))


def overview(review_data: dict, *, chat, chat_meta=None,
             max_tokens: int = OVERVIEW_MAX_TOKENS_THINKING,
             max_chars: int = 220) -> dict:
    """概念单元 → 开头的「速览」（**一次小调用**，输入只有标题/问题/结论）。

    ⚠️ 2026-10-18 第七轮（作者）：旧的「五分钟串讲」（6–10 段、重新讲一遍）**作废** ——
       读者是**上过课**的人，扫一眼要的是"把线捡回来"：3–6 句、≤ 正文上限的 10%。
       输入也瘦身成 **标题 + 本节问题 + 结论**（不再喂讲解全文）—— BUSI3243 那种 44 节的课
       旧玩法输入太大直接截断（实测「串讲没生成」）。
    返回 `{"summary", "self_check"}`；失败/截断 → `{}`（fail-soft）。
    ⚠️ `chat_meta(system, user, max_tokens) -> (obj, finish_reason)`：截断 = 失败
       （半截的叙述比没有更坏，作者 2026-10-18 追认）。
    """
    secs = [s for s in (review_data.get("sections") or []) if isinstance(s, dict)]
    if not secs:
        return {}
    lines: list = []
    for i, s in enumerate(secs, 1):
        bits = [f"第 {i} 单元「{_one_line(s.get('heading'))}」"]
        q = _one_line(s.get("q"))
        c = _one_line(s.get("conclusion"))
        if q:
            bits.append(f"它回答：{q}")
        if c:
            bits.append(f"结论：{c}")
        lines.append("\n".join(bits))
    user = ("这节课的单元（按课堂顺序）：\n\n" + "\n\n".join(lines)
            + f"\n\n现在写「速览」：3–6 句连贯的话说清这节课讲了哪几件事、怎么连起来；"
              f"**总字数不超过 {int(max_chars)} 字**（上限，宁短勿长）；不要公式、不要例子、"
              "数字最多一个；严格输出 JSON（summary / self_check）。")
    def _one() -> tuple:
        """一次尝试 → `(obj, finish, 返回长度)`；炸了也当空（fail-soft 不变）。"""
        try:
            if chat_meta is not None:
                res = chat_meta(OVERVIEW_SYS, user, max_tokens)
                obj0, finish0 = res[0], str(res[1] or "")
                n0 = res[2] if len(res) > 2 else None
            else:
                obj0 = chat(OVERVIEW_SYS, user, max_tokens)
                finish0, n0 = "", None
        except Exception:                                      # noqa: BLE001
            return {}, "", None
        return (obj0 if isinstance(obj0, dict) else {}), finish0, n0

    def _pick(res0: tuple) -> dict:
        obj0, finish0, _n0 = res0
        if str(finish0).lower() == "length":
            return {}          # 截断 = 失败（宁可没有，不许印半截）
        out0: dict = {}
        paras0 = _lines((obj0 or {}).get("summary") or (obj0 or {}).get("paragraphs")
                        or (obj0 or {}).get("overview_long"))
        if paras0:
            out0["summary"] = paras0
        sc0 = _one_line((obj0 or {}).get("self_check"))
        if sc0:
            out0["self_check"] = sc0
        return out0

    res = _one()
    got = _pick(res)
    if not got.get("summary"):
        # ⭐ F9（作者点名：ECS 丢速览要诊断 + 重试）：空/截断先**重试一次**，
        #    诊断数字（finish_reason / 返回长度 / max_tokens）打进日志；两次都不行才认输。
        _obj0, _fin0, _n0 = res
        print(f"   ⚠ 速览第一次为空（finish={_fin0 or '?'} · "
              f"len={_n0 if _n0 is not None else '?'} · max_tokens={max_tokens}），重试一次",
              flush=True)
        got = _pick(_one())
    if not got.get("summary"):
        print("   ⚠ 速览重试后仍为空（诊断见上一行）", flush=True)
    return got

# ---------------------------------------------------------------- 例题返修（F8-b/c）
REPAIR_MAX_TOKENS = 3000
REPAIR_SYS = """你在**返修**一节课堂笔记里"算错了/立不住的例题块"。机械核发现了这些问题，必须修对，
或者按规矩撤掉/降级 —— 绝不许把错数字留在题里。

规矩：
1) **每个例子带标签**：🎙 课上（逐字来自转录/课件）/ ✏️ 自补（自己出的）。
   转录只给了片段 → 若**有一个函数能复现每一个片段数字**（q* 与 P 都能验：AC'=0 解出 q*、
   P=AC(q*)）→ 可以还原，标签写 🎙+✏️「按口述还原」；对不上就**只留片段**：🎙 写
   「课上算出 q≈2.89，函数没录全」，**另配一个 ✏️ 自补例**（干净数字、从头算到尾）。
2) ⛔ **片段数字不许换角色**：q 就是 q、P 就是 P —— 2.89 是产量（q*），
   P 必须拿 AC(q*) 现算（如 AC=60q+500/q：q*≈2.89，P≈346.4，不是 P≈2.89）。
   没有函数的例子**不许给算出来的答案**。
3) 变式/补全题：数字可以自定（标 ✏️），但答案必须自洽；**极值不能靠 q→∞ 之类的极限论证**
   （无穷远处的趋向值不是最小值）——要么真有最值点（求导=0 + 二阶条件），要么明说
   该函数没有最低点。
4) 讲解（prose）里提到这些数字的句子**一起改**，别让正文和题块打架；
   对照表/步骤图（compare/flow）里的数字错了就改格子/步骤，改不干净就整个**撤掉**。
5) 例题现在带 `source_check` / `plan` / `program`（F11 §2：**代码算**）：**错在数就改 `program`**
   （改对步骤、区间/代入点），再照它算出来的值重写 `steps`/`answer`；`source_check`/`plan` 一并带回。
6) 不写"我算错了/我改正了"这类话；直接给改好的内容。

输入：这一节现在的文本（JSON）+ 机械核发现的错行。
严格输出 JSON：{"prose": ["…"], "example": {…}|null, "variants": [...], "faded": {…}|null,
 "compare": {…}|null, "flow": {…}|null,
 "note": "一行说明改了什么"}"""


def _transcript_window(entries: list | None, sec: dict, *, limit: int = 2800) -> str:
    """这一节时间窗里转录真出现过的原话（返修时对照"哪些数字真是课上说的"）。"""
    if not entries:
        return ""
    ts = str(sec.get("ts") or "")
    parts = ts.split("–")
    t0 = _ts_seconds(parts[0])
    t1 = _ts_seconds(parts[1]) if len(parts) > 1 else None
    if t0 is None:
        return ""
    if t1 is None or t1 <= t0:
        t1 = t0 + 15 * 60
    lines: list = []
    for e in entries:
        t = _ts_seconds(e.get("ts"))
        if t is None or not (t0 <= t < t1):
            continue
        en = _one_line(e.get("en") or e.get("asr"))
        if en:
            lines.append(f"[{e.get('ts')}] {en}")
        if sum(len(x) for x in lines) > limit:
            break
    if not lines:
        return ""
    return ("\n\n这一节转录里真出现过的原话（数字对照用；没有的数字就不是课上说的）：\n"
            + "\n".join(lines)[:limit])


def repair_exercises(review: dict, *, chat, entries: list | None = None,
                     flags: list | None = None,
                     max_tokens: int = REPAIR_MAX_TOKENS_THINKING) -> tuple:
    """题块被机械核判错 → **每节一次**返修；复检仍错 → 撤掉题块（F8-b/c，作者点名）。

    触发（确定性）：对每一节单跑 `note_math.check_review`，`mismatch` 行且
    `unit_of_claim` 落在 `MODEL_AUTHORED`（example / variants / faded）；再加上
    `flags`（`verify_numbers` 在降级**之前**收下的题块 mismatch 行 —— 机械核碰到
    LaTeX 函数会瞎，F7 实测 `AC(2.89)≈2.89` 只有模型核抓到）。
    返修后复检：题块仍有 mismatch → `example` / `variants` / `faded` 整组撤（宁缺）。
    台账（`checks`）同步换掉被返修小节的旧行、补进复检行。
    """
    out = copy.deepcopy(review)
    secs = out.get("sections") or []
    if not secs:
        return out, [], []
    snaps: list = []
    calls = n_drop = 0
    for s in secs:
        if not isinstance(s, dict):
            continue
        rows = note_math.check_review({"sections": [s]})
        bad = [r for r in rows if r.get("status") == "mismatch"
               and note_math.unit_of_claim(s, str(r.get("claim") or ""))
               in note_math.MODEL_AUTHORED]
        seen_bad = {note_math._norm_claim(str(r.get("claim") or "")) for r in bad}
        for r in (flags or []):
            claim = str(r.get("claim") or "")
            key = note_math._norm_claim(claim)
            if not key or key in seen_bad:
                continue
            if note_math.unit_of_claim(s, claim) in note_math.MODEL_AUTHORED:
                bad.append(dict(r))
                seen_bad.add(key)
        if not bad:
            continue
        snap = copy.deepcopy(s)
        payload = {k: s.get(k) for k in ("heading", "q", "prose", "example",
                                         "variants", "faded", "compare",
                                         "flow") if s.get(k)}
        user = ("机械核在这节的**题**上发现这些算错了：\n"
                + "\n".join(f"- {str(r.get('claim') or '')[:140]} → 机器算出来："
                            f"{r.get('recomputed') or '?'}" for r in bad[:6])
                + "\n\n这一节现在的文本（JSON）：\n"
                + json.dumps(payload, ensure_ascii=False)[:4000]
                + _transcript_window(entries, s)
                + "\n\n按规矩返修这一节；严格输出 JSON"
                  "（prose / example / variants / faded / compare / flow / note）。")
        try:
            got = chat(REPAIR_SYS, user, max_tokens)
        except Exception:                                      # noqa: BLE001
            continue
        calls += 1
        if isinstance(got, dict):
            lines_ = _lines(got.get("prose"))
            if lines_:
                s["prose"] = lines_
            # ⚠️ DB 审查 D-10：回写必须**走与初始解析同一套归一化** —— 模型偶尔把
            #    `steps` 写成纯字符串数组，下游渲染（`st.get("text")`）/ `unit_cjk`
            #    会 AttributeError → 整份详细版 HTML 被静默丢掉（返修本意是修对题）。
            for key, fn in (("example", _clean_example), ("faded", _clean_faded)):
                if key in got:
                    val = fn(got.get(key))
                    if val:
                        s[key] = val
                    else:                                      # null/空/不合规 → 撤（宁缺）
                        s.pop(key, None)
            if "variants" in got:
                vs = _clean_variants(got.get("variants"))
                if vs:
                    s["variants"] = vs
                else:
                    s.pop("variants", None)
            for key, fn in (("compare", _clean_compare), ("flow", _clean_flow)):
                if key in got:
                    val = fn(got.get(key))
                    if val:
                        s[key] = val
                    else:                                      # 不合规/空 → 撤（宁缺）
                        s.pop(key, None)
        # 复检：题块还有 mismatch → 整组撤（文件里只留"讲课时引的原话"那条 ⚠ 路）
        again = [r for r in note_math.check_review({"sections": [s]})
                 if r.get("status") == "mismatch"
                 and note_math.unit_of_claim(s, str(r.get("claim") or ""))
                 in note_math.MODEL_AUTHORED]
        if again:
            for key in ("example", "variants", "faded", "compare", "flow"):
                s.pop(key, None)
            n_drop += 1
        snaps.append((snap, s))
    if snaps:
        keep = []
        for c in out.get("checks") or []:
            if not isinstance(c, dict):
                continue
            claim = str(c.get("claim") or "")
            # ⭐ C5：回改过正文的行**留着** —— 正文里的「已更正」括注还在，
            #    台账丢了它，页头/修正记录就和实际改过的东西对不上。
            if c.get("corrected"):
                keep.append(c)
                continue
            if any(note_math.unit_of_claim(snap, claim) for snap, _ in snaps):
                continue                                           # 旧文本的行，过期
            keep.append(c)
        fresh: list = []
        for _, s in snaps:
            fresh += note_math.check_review({"sections": [s]})
        out["checks"] = note_math.merge_checks(keep, cap_model_rows(fresh, out))
    warns: list = []
    if calls:
        warns.append(f"例题返修：{calls} 节各做了 1 次返修调用")
    if n_drop:
        warns.append(f"例题返修：{n_drop} 节的题块复检仍算错 → 已撤（宁缺）")
    # ⭐ F9c：守卫计数走第二返回值（写作层拿去拼 `guards: repaired/dropped/flagged` 行）。
    return out, [{"repaired": calls, "dropped": n_drop}], warns


# ------------------------------------------------- F13 ①：代数行 / 讲解符号一致
SYMBOL_FIX_MAX_TOKENS = 3000
SYMBOL_FIX_SYS = """你在给一节课堂笔记做**内部一致性核对**（只修一处：符号写岔了）。

问题：同一节里「代数行」与「讲解」对**同一个分组**给了**不同的符号式子**
（例：代数说"女性斜率 β2+β3"，讲解说"女性的经验回报是 β3"）。两边必有一处错。

给你：代数行、讲解（若干段）、这一节的课堂转录片段。

规矩（逐字遵守）：
1) **只有转录/材料能判定谁对时才改**。判不了就回 `{"ok": false, "why": "……"}` —— **不许猜**。
2) 只改**符号**那一处：让代数行与讲解对同一个分组说同一件事。符号名要**成套**
   （代数里用 `\\beta_0…\\beta_3`，讲解就不许冒出 `\\beta_4`）。
3) **不许改数字**（数字是另一道核的事）、不许增删事实、不许改章节标题、不许改课程内容。
4) 代数行保持 `$…$` LaTeX；讲解保持原来的中文口气和大致长度（不要顺手扩写）。

只输出 JSON：
{"ok": true, "algebra": "……", "prose": ["……", "……"]}
或
{"ok": false, "why": "转录里没说清哪个对"}
"""


def fix_symbol_consistency(review: dict, *, chat, entries: list | None = None,
                           max_calls: int = 3) -> tuple:
    """⭐ F13 ①：代数行与讲解的「分组 → 符号表达式」对不上 → **一次返修**（带转录片段）。

    现场（BUSI3243 §16）：代数行 ⇒ 女性斜率 β2+β3、男性 β2；讲解却是"女性的经验回报
    是 β3，男性 β3+β4" —— 两组**正好对调**，且 β 编号不是同一套。

    · 不一致 → 每节至多 1 次调用（全讲 ≤ `max_calls`），**带这一节的转录片段**；
    · 返修回来**复检**：仍不一致 → 不当成修过；
    · 最终仍不一致 → 记一条 `unchecked`（台账可见、**不指控、不改正文**）+ 一条提醒。
      （口径同 `mismatch`：正文不改；读者在"待你确认"里能看到"这节两处说法对不上"。）

    返回 `(review, [{"repaired": n, "flagged": m}], [warn, …])` —— 与链条里其它一步同形。
    """
    secs = review.get("sections") or []
    bad: list = []
    for i, s in enumerate(secs):
        hit = note_math.symbol_mismatches(s)
        if hit:
            bad.append((i, s, hit))
    if not bad:
        return review, [], []
    fixed, used, warns = 0, 0, []
    for i, s, hit in bad:
        if used >= max_calls:
            break
        det = "\n".join(
            f"- 「{h['label']}」：代数 {'+'.join(h['algebra'][0]) if h['algebra'] else '—'}"
            f"，讲解 {'+'.join(h['prose'][0]) if h['prose'] else '—'}" for h in hit)
        user = (f"这一节的代数行：\n{_one_line(s.get('algebra'))}\n\n"
                f"这一节的讲解：\n"
                + "\n".join(f"[{j + 1}] {_one_line(p)}" for j, p in enumerate(s.get("prose") or []))
                + f"\n\n机械核发现的分组不一致：\n{det}\n"
                + _transcript_window(entries, s))
        used += 1
        try:
            obj = chat(SYMBOL_FIX_SYS, user, SYMBOL_FIX_MAX_TOKENS)
        except Exception as e:                                 # noqa: BLE001
            warns.append(f"代数/讲解一致性返修调用失败（{type(e).__name__}）")
            continue
        if not isinstance(obj, dict) or not obj.get("ok"):
            continue
        alg = _one_line(obj.get("algebra"))
        prose = [_one_line(x) for x in (obj.get("prose") or []) if _one_line(x)]
        if not alg and not prose:
            continue
        s2 = dict(s)
        if alg:
            s2["algebra"] = alg
        if prose:
            s2["prose"] = prose
        if note_math.symbol_mismatches(s2):
            continue                       # 复检仍不一致 → 不算修过
        secs[i] = s2
        fixed += 1
    rows = list(review.get("checks") or [])
    flagged = 0
    for i, s, _hit in bad:
        left = note_math.symbol_mismatches(secs[i])
        if not left:
            continue
        flagged += 1
        det = "；".join(f"「{h['label']}」代数 " + ("+".join(h["algebra"][0]) or "—")
                        + " 对 讲解 " + ("+".join(h["prose"][0]) or "—") for h in left)
        rows.append({"claim": _one_line(s.get("heading"))[:120], "status": "unchecked",
                     "recomputed": "",
                     "how": f"本节代数行与讲解对同一个分组说的式子不一样（{det}）"
                            "—— 正文不改，待你确认"})
        warns.append("代数/讲解一致性："
                     f"「{_one_line(s.get('heading'))[:24]}」两处式子对不上，已标未核对")
    if rows:
        review["checks"] = rows
    return review, [{"repaired": fixed, "flagged": flagged}], warns


def transcript_lines(entries: list) -> list:
    return [f"[{e['ts']}] {e['en'] or e['asr']}"
            for e in entries if (e.get("en") or e.get("asr"))]


def chunk_lines(lines: list, size: int = REVIEW_CHUNK) -> list:
    return [lines[i:i + size] for i in range(0, len(lines), size)]


# ---------------------------------------------------------------- 概念单元（2026-10-18 第七轮）
#: 正文（全部可见文字）的字数上限（CJK 字符/分钟）。作者校准：旧产出 ≈335 字/分
#: （ECON10790 8660 字 / 25.7 分），新上限 = 下调 25–30% → **240 字/分**。
CEILING_PER_MIN = 240


def _ts_seconds(ts) -> int | None:
    """`13:16:28` / `13:16` → 秒；解不出返回 None（**不猜**）。"""
    try:
        # 模型常照转录行的样子写 `[13:16:28]`：括号原来让整节计划解析成 None、静默并入上一节
        # （OCR 11-22）。只剥两端的括号，中间的字不猜。
        parts = str(ts).strip().strip("[]【】()（） ").split(":")
        if len(parts) == 2:
            h, m = int(parts[0]), int(parts[1])
            s = 0
        elif len(parts) == 3:
            h, m, s = (int(x) for x in parts)
        else:
            return None
        return h * 3600 + m * 60 + s
    except Exception:                                   # noqa: BLE001
        return None


def _fmt_ts(seconds: int, like) -> str:
    """秒 → 时间串；精度跟着 `like`（`13:16:28` → 带秒，`13:16` → 不带）。**纯函数**。

    ⚠️ 合并单元的 `ts` 区间要跟**起点**同一精度 —— 起点是模型写的（可能是 `13:16:28`），
       终点是我们算出来的（下一节起点 / 课末），别把精度悄悄改了。
    """
    h, rem = divmod(int(seconds) % 86400, 3600)
    m, s = divmod(rem, 60)
    return (f"{h:02d}:{m:02d}:{s:02d}" if str(like or "").count(":") == 2
            else f"{h:02d}:{m:02d}")


def _stem(heading: str) -> str:
    """标题主干：去 `[HH:MM]` 前缀（**可以多段**，防御模型自己在标题里写了时间）、
    取第一个 `：:` 之前的部分（概念分组用）。

    ECON10790 的九个时间节 → `最优化练习与停业价格` ×3、`平均成本、边际成本及其相互作用` ×3、
    `最小化函数的两种方法` ×3 → **3 个概念单元**（作者 2026-10-18 第七轮 A）。
    """
    h = re.sub(r"^\s*(?:\[[^\]]*\]\s*)*", "", str(heading or "")).strip()
    h = h.replace("《", "").replace("》", "").strip()   # 计划路：模型偶尔照抄书名号，主干要对得上
    return h.split("：", 1)[0].split(":", 1)[0].strip() or h


def chunk_budget_line(chunk: list) -> str:
    """这一块的「字数上限」提示（≈240 CJK 字/分钟）。"""
    tss: list = []
    for ln in chunk:
        t = _ts_seconds(str(ln).split(" ", 1)[0].strip("[]"))
        if t is not None:
            tss.append(t)
    mins = (max(tss) - min(tss)) / 60.0 + 0.5 if len(tss) >= 2 else 3.0
    ceil = max(150, int(CEILING_PER_MIN * mins / 10) * 10)
    return (f"\n⚠️ **这段的字数上限**：这段约 {mins:.0f} 分钟；全部可见文字（讲解+例题+其余）"
            f"合计**至多 {ceil} 字**（CJK 计）—— 上限不是目标：写超是违规，宁少勿多。\n")


def _cjk(v) -> int:
    """计字口径（与验收量具同一份）：去空白、拉丁字母、数字后数剩下的。"""
    return len(re.sub(r"[A-Za-z0-9\s]", "", str(v or "")))


def unit_cjk(sec: dict) -> int:
    """一个单元的**全部可见文字**的计字（讲解 + 例题 + 结论 + 常见错误）。"""
    n = _cjk("".join(str(x) for x in (sec.get("prose") or [])))
    for k in ("q", "conclusion", "algebra", "intuition", "prereq"):
        n += _cjk(sec.get(k))
    ex = sec.get("example") or {}
    n += _cjk(ex.get("prompt")) + _cjk(ex.get("answer"))
    for st in (ex.get("steps") or []):
        n += _cjk((st or {}).get("text"))
    for x in (sec.get("pitfalls") or []):
        n += _cjk(x)
    return n


#: 讲解里的**小标题项**：`prose` 里单独一项 `## 子题`（2026-11-21 第三轮）。
#: 由 `merge_units` 从成员标题的「主干：子题」生成；渲染成节内小标题（HTML h4）。
SUBHEAD = re.compile(r"^\s*#{2,4}\s+(\S.{0,29})$")


def subhead_of(item) -> str:
    """`prose` 的一项是小标题 → 返回标题文字；否则空串。**纯函数。**"""
    m = SUBHEAD.match(str(item or ""))
    return m.group(1).strip() if m else ""


def _sub_of(heading) -> str:
    """「主干：子题」的子题部分（没有 → 空串）。"""
    h = re.sub(r"^\s*(?:\[[^\]]*\]\s*)*", "", str(heading or "")).strip()
    h = h.replace("《", "").replace("》", "")
    for sep in ("：", ":"):
        if sep in h:
            return h.split(sep, 1)[1].strip()
    return ""


def _merged_prose(members: list) -> list:
    """同一单元的成员讲解按顺序拼接；成员标题带**不同的子题**时，在每段前插一项 `## 子题`。

    ⭐ 2026-11-21 第三轮：合并前模型已经按「主干：子题」分好了小节，合并时只留主干 →
       一节 9–25 段、没有任何路标（实测 5 节课）。子题本来就在，留下来当小标题即可，
       不加调用。只有 ≥2 个不同子题时才插（单个子题 = 没分组，插了是噪音）。
    """
    subs = [_sub_of(s2.get("heading")) for s2 in members]
    # 模型偶尔多套一层（「主干：二级主干：子题」）→ 各子题共有的「二级主干：」前缀剥掉
    #  （2026-11-21 截图实测：4 个小标题全以「独立性、证据与政策：」开头）。
    heads = {x.split("：", 1)[0] for x in subs if x}
    if len(heads) == 1 and all("：" in x for x in subs if x):
        subs = [x.split("：", 1)[1].strip() if x else x for x in subs]
    use = len({x for x in subs if x}) >= 2
    out: list = []
    seen: set = set()
    for s2, sub in zip(members, subs):
        paras = [str(x) for x in (s2.get("prose") or []) if str(x).strip()]
        # 同一子题再出现（等分出的后半段又起了同名小节）→ 接着写，不再插一次
        if use and sub and sub not in seen and paras:
            out.append(f"## {sub[:30]}")
            seen.add(sub)
        out.extend(paras)
    return out


#: 一个单元只放得下一份的图件（并单元时两边都有 → 不并）。
_UNIT_ONE_OF = ("compare", "flow", "diagram", "why")
# ⚠️ 只有「图件」撞了才拆单元。「想一想」(why) 76% 的小节都带（第六轮实测 148/195），
#    把它算进来几乎每对同主干小节都不并 → 页面上同一标题连出两三张卡（11-22 第六轮
#    97→195 节、104 对重复标题）。想一想只是一句自问提示，单元留第一个就够。
_UNIT_CLASH = ("compare", "flow", "diagram")


def merge_units(review: dict, *, end_ts: str = "") -> dict:
    """相邻且**同一概念**（标题主干相同）的小节并成「单元」（作者 2026-10-18 第七轮 A）。

    确定性分组（不额外调模型）：主干相同的**连续**小节并成一个单元；单元拿到
    `minutes`（成员分钟数之和，按"本节起点 → 下一节起点"算，最后一节算到课末）、
    `ts` 区间（`13:16–13:24`）。字段合并规则：
      · `prose` 顺序拼接；`q/cues/conclusion/algebra/intuition/prereq*` 取第一个非空；
      · `example` 只留**第一个**（讲同一个道理的重复例子不留两份）；
      · `variants/faded/compare/flow/diagram/why` 取第一个非空；`pitfalls/terms/sources` 去重并起来；
      · 两节带同一种图件（compare/flow/diagram）→ 不并成一个单元（只放得下一个）；
        想一想（why）不算，撞了照并、留第一个。
    """
    secs = [s for s in (review.get("sections") or []) if isinstance(s, dict)]
    if not secs:
        return review
    starts = [_ts_seconds(s.get("ts")) for s in secs]
    end = _ts_seconds(end_ts)
    minutes: list = []
    for i, st in enumerate(starts):
        nxt = starts[i + 1] if (i + 1 < len(starts)) else None
        if st is None:
            minutes.append(None)
        elif nxt is not None and nxt > st:
            minutes.append(round((nxt - st) / 60.0, 1))
        elif end is not None and end > st:
            minutes.append(round((end - st) / 60.0, 1))
        else:
            minutes.append(None)
    groups: list = []
    for i, s in enumerate(secs):
        stem = _stem(s.get("heading"))
        # ⚠️ 单元里每种图件只放得下一个：这一节和单元里已有成员**都**带同一种图件
        #    （对照表/流程/图；想一想不算）→ 另起一个单元，不并（原来并完只留第一个，后面
        #    几段的图静默丢掉，OCR 11-22）。
        clash = groups and any(s.get(k) and any(secs[j].get(k) for j in groups[-1])
                               for k in _UNIT_CLASH)
        if groups and stem and not clash \
                and stem == _stem(secs[groups[-1][-1]].get("heading")):
            groups[-1].append(i)
        else:
            groups.append([i])
    out_secs: list = []
    for g in groups:
        members = [secs[i] for i in g]
        first = members[0]
        m = dict(first)
        known = [minutes[i] for i in g if minutes[i]]
        m["minutes"] = round(min(sum(known), UNIT_MAX_MINUTES), 1) if known else None
        if len(g) > 1:
            # ⚠️ DB 审查 D-28：区间终点要用单元的**结束时刻**（下一个成员的起点 / 末组用
            #    课末），不是最后一个成员自己的起点 —— 同一条单元给 `minutes` 算的正是
            #    「首成员起点 → 下一节起点」，两处口径必须一致。旧版 `13:16–13:18` 让
            #    `note_cover.near()` 的覆盖窗口只到 13:18，末成员那段时间（13:18–13:20）
            #    没有窗口 → 落在那段的实时要点被误判成"没落进笔记"，印给读者看。
            last = g[-1]
            nxt = starts[last + 1] if (last + 1 < len(starts)) else None
            if starts[last] is None:
                end_sec = None
            elif nxt is not None and nxt > starts[last]:
                end_sec = nxt
            elif end is not None and end > starts[last]:
                end_sec = end
            else:
                end_sec = None
            end_s = (_fmt_ts(end_sec, first.get("ts")) if end_sec is not None
                     else members[-1].get("ts"))
            m["ts"] = f"{first.get('ts')}–{end_s}"
            m["heading"] = _stem(first.get("heading")) or first.get("heading")
        m["prose"] = _merged_prose(members)
        cues, seen_c = [], set()
        for s2 in members:
            for c in (s2.get("cues") or []):
                k = str(c).strip()
                if k and k not in seen_c:
                    seen_c.add(k)
                    cues.append(c)
        if cues:
            m["cues"] = cues
        for key in ("q", "conclusion", "algebra", "intuition", "prereq", "prereq_link"):
            m[key] = next((s2.get(key) for s2 in members
                           if str(s2.get(key) or "").strip()), m.get(key))
        exs, seen_ex = [], set()
        for s2 in members:
            ex = s2.get("example") or {}
            if not (ex.get("prompt") or ex.get("steps")):
                continue
            k = re.sub(r"\W+", "", str(ex.get("prompt") or ex.get("title") or ""))[:60]
            if k in seen_ex:
                continue
            seen_ex.add(k)
            exs.append(ex)
        if exs:
            m["example"] = exs[0]
        # compare/flow 原来只跟着 `dict(first)` 走：首成员没有、后面成员有 → 丢（OCR 11-22）
        for key in ("variants", "faded") + _UNIT_ONE_OF:
            val = next((s2.get(key) for s2 in members if s2.get(key)), None)
            if val:
                m[key] = val
        for key in ("pitfalls", "terms", "sources"):
            vals, seen_b = [], set()
            for s2 in members:
                for x in (s2.get(key) or []):
                    k = str(x)
                    if k and k not in seen_b:
                        seen_b.add(k)
                        vals.append(x)
            if vals:
                m[key] = vals
        out_secs.append(m)
    out = dict(review)
    out["sections"] = out_secs
    allmin = [s.get("minutes") for s in out_secs if s.get("minutes")]
    if allmin:
        out["minutes"] = round(sum(allmin), 1)
    return out


#: 自测三档（作者 F7②）：基础=回忆定义/事实 · 中等=换数字/案例用一次 · 挑战=合两个想法或抓坑。
QA_TIERS = ("基础", "中等", "挑战")
QA_TIER_DESC = {"基础": "回忆定义/事实", "中等": "换个数字或案例用一次",
                "挑战": "合两个想法、或抓一个坑"}
_QA_KIND_TO_TIER = {"concept": "基础", "calc": "中等", "trap": "挑战"}


def qa_tier(item: dict) -> str:
    """归一自测题的档位：模型标的 `tier` 优先；没标就按 `kind` 兜底（纯函数）。"""
    t = _one_line(item.get("tier")) if isinstance(item, dict) else ""
    for k in QA_TIERS:
        if t.startswith(k):
            return k
    kind = _one_line((item or {}).get("kind")).lower()
    return _QA_KIND_TO_TIER.get(kind, "中等")


def pick_qa_tiers(qa: list, *, per_tier: int = 2) -> list:
    """全讲的自测 → 基础/中等/挑战 各取 ≤`per_tier` 题，按档排序（F7②）。

    纯函数、确定性；每题补上归一后的 `tier` 字段（渲染层按档分组）。
    """
    buckets: dict = {k: [] for k in QA_TIERS}
    for item in (qa or []):
        if not isinstance(item, dict):
            continue
        k = qa_tier(item)
        if len(buckets[k]) < per_tier:
            buckets[k].append(dict(item, tier=k))
    return [x for k in QA_TIERS for x in buckets[k]]


SHORTEN_RATIO = 1.5
#: 每讲至多压缩几次（作者 F7-f：≤5 —— 把 F6 实测的 18 次压到个位数）。
SHORTEN_MAX_CALLS = 5
SHORTEN_MAX_TOKENS = 2500
#: ⭐ F14 ⑦：可读性地板。压过头会掉成电报体（实测「阶跃0/1无梯度→sigmoid/tanh饱和→
#:    ReLU修负区与不光滑；先试ReLU。」「前向算输出；反向链式传梯度，sigmoid导数复用」）
#:    —— 压完**不达标就不替换**，宁可留着超限的原文（读者的可读性 > 字数上限）。
SHORTEN_FLOOR_FRAC = 0.45          # 压缩后至少保留原文这个比例
SHORTEN_FLOOR_CHARS = 80           # 且正文至少这么多字
SHORTEN_ARROW_MAX = 1              # 「→」当分句符用超过这个数 = 电报体
SHORTEN_SYS = """你在做一件事：把一节笔记的「讲解」压到字数上限以内。读者是要复习的大学生。

· **保留**：全部事实、数字、公式、例子、结论；语气与术语写法不变（中文（English））。
· **删掉**：重复的话（同一意思说两遍）、绕圈的过渡、与主线无关的旁支、空洞的强调。
· 不许引入新内容，不许改数字或公式；宁短勿长。
· ⚠️ **仍然是给人读的散文**：保留完整句子（主谓宾、句末句号），不许把句子压成
  `A→B→C；先试 D` 这种箭头电报体，也不许只剩半句话。
严格输出 JSON：{"prose": ["第 1 段", "第 2 段", "…"]}"""


def too_compressed(lines: list, prose: list) -> str:
    """压缩结果是不是"没法读了"。返回原因（`""` = 可以接受）。**纯函数。**

    ⚠️ F14 ⑦ 的根因不是预算太小，而是**验收条件只有一个"更短"** —— 模型交回
       "更短但只剩关键词"的版本也照样替换。这里补上可读性地板：
        ① 掉得太狠（< 原文 45%，或正文 < 80 字）；
        ② 箭头当分句符（`→` 多于 1 个）；
        ③ 原来的散文有句末标点，压完一个都没有（句子结构没了）。
    """
    old = "".join(str(x) for x in (prose or []))
    new = "".join(str(x) for x in (lines or []))
    n_old, n_new = _cjk(old), _cjk(new)
    if n_new < max(SHORTEN_FLOOR_CHARS, int(n_old * SHORTEN_FLOOR_FRAC)):
        return f"压得太狠（{int(n_old)} 字 → {int(n_new)} 字）"
    if new.count("→") > SHORTEN_ARROW_MAX:
        return f"箭头分句 {new.count('→')} 处，成了电报体"
    if re.search(r"[。！？]", old) and not re.search(r"[。！？]", new):
        return "句末标点全没了（句子结构被压掉）"
    return ""


def shorten_overlimit(review: dict, *, chat, ratio: float = SHORTEN_RATIO,
                      max_tokens: int = SHORTEN_MAX_TOKENS_THINKING,
                      max_calls: int = SHORTEN_MAX_CALLS) -> tuple:
    """超上限 >`ratio`（1.5×）的单元做**一次**压缩调用（只改 `prose`；F7-f 收紧）。

    ⚠️ 只对超限的单元发（每个单元最多 1 次、每讲至多 `max_calls` 次）；
       失败/变不短/压成电报体都不动原文（fail-soft）。F14 ⑦ 加了可读性地板
       `too_compressed` —— 读者的可读性优先于字数上限。
    """
    out = copy.deepcopy(review)
    n = 0
    n_skip = 0
    for s in (out.get("sections") or []):
        if not isinstance(s, dict):
            continue
        if n >= max_calls:
            break
        mins = s.get("minutes")
        if not mins:
            continue
        ceil = int(CEILING_PER_MIN * float(mins))
        cur = unit_cjk(s)
        if cur <= ceil * ratio:
            continue
        prose = [str(x) for x in (s.get("prose") or []) if str(x).strip()]
        if not prose:
            continue
        user = (f"讲解的上限是 {ceil} 字（现在约 {cur} 字）。原文：\n\n" + "\n\n".join(prose))
        try:
            got = chat(SHORTEN_SYS, user, max_tokens)
        except Exception:                                       # noqa: BLE001
            continue
        lines = _lines(got.get("prose")) if isinstance(got, dict) else []
        if not lines:
            continue
        if sum(_cjk(x) for x in lines) >= sum(_cjk(x) for x in prose):
            continue
        why = too_compressed(lines, prose)
        if why:
            n_skip += 1                    # 压过头 → 留原文（宁长勿电报）
            continue
        s["prose"] = lines
        n += 1
    warns = []
    if n:
        warns.append(f"超限单元压缩：{n} 个单元各做了 1 次压缩调用（每讲至多 {max_calls} 次）")
    if n_skip:
        warns.append(f"超限单元压缩：{n_skip} 个单元压成了电报体/太短 → 保留原文（可读性优先）")
    return out, [], warns


def _user_content(lines: list, *, domain: str = "", materials_block: str = "",
                  extra: str = "") -> str:
    body = "\n".join(lines)
    head = f"Course: {domain}\n" if domain else ""
    return (f"{head}{materials_block}{extra}"
            f"Transcript (each line starts with its timestamp):\n{body}")


def review(entries: list, *, chat, domain: str = "", materials=None,
           on_progress=None, workers: int = REVIEW_WORKERS,
           max_tokens: int = REVIEW_MAX_TOKENS_THINKING, extra: str = "",
           skeleton: list | None = None, plan: list | None = None) -> dict:
    """分块调 LLM → 合并。`chat(system, user, max_tokens) -> dict`。

    ⚠️ 并发发、**按块序收**（同旧版 `_review` 的取舍：串行那 4–5 块是下课→笔记
       最长的一段）。某块失败只少那一块 —— 绝不抛、绝不整体返回空。

    `plan`（`note_plan.validate` 的产物）：非空时**按节切块**，每块再拿一句工作单
    （`note_plan.work_order`），只写计划里分给它的那一节。空 → 按固定 `REVIEW_CHUNK`
    切块、提示词与以前**逐字一致**（老路）。
    """
    lines = transcript_lines(entries)
    if not lines:
        return {}
    # W1：有计划就按节切块（0/1 节的计划在 `note_plan.validate` 已退回 `[]`）；
    #     计划为空时走老路（固定 70 行/块），提示词逐字不变。
    import note_plan                     # 函数内 import：note_plan 反过来 import 本模块
    work_order = note_plan.work_order
    chunks = (note_plan.chunks(lines, plan) if plan
              else chunk_lines(lines))
    meta: dict = {}
    from materials import snippets_block

    # ⭐ 3.10.6：整段预算在这里落定 —— `one()` 每次重试前先看它，到点就不再发新请求
    #    （原来只有 `fut.result(timeout=…)` 在收的时候刹车，已经在跑的块还会继续重试）。
    _budget_end = time.monotonic() + REVIEW_TOTAL_BUDGET_S
    #: 进度闸：`review()` 返回后还在收尾的块不许再报进度，否则会盖掉后面阶段的文字。
    _progress_open = [True]
    #: ⭐ 3.11：取消闸 —— `review()` 已返回（预算到点），还在跑的块**不许再发起下一次重试**
    #:    （只靠 `_budget_end` 挡不住"刚好卡在边界"的那一次；显式闸更直白）。
    _cancel = threading.Event()

    def one(chunk: list, ex_base: str) -> dict:
        """一块 → 一次调用；**失败要退一步**。

        ⚠️ 第四轮实测（run F）：带上章节骨架后，17/20 条要点的那几块输出超过
           `max_tokens`（6000）→ JSON 被截断 → `chat_json` 抛 → 这里吞成 `{}` →
           **4/5 块静默消失**，笔记只剩最后一块（2 节）。现在两条腿：
           ① 先按原样（带骨架）重试一次；② 还失败就去掉骨架、放大 token 再来一次
           （宁可按老版式写全，也不许整块丢）。失败块数会报给调用方。
        """
        import note_cover
        sk_block = note_cover.block_for(skeleton, chunk) if skeleton else ""
        hits = materials.search("\n".join(chunk)) if materials is not None else []
        m_block = snippets_block(hits)
        # ⚠️ 3.10.6：次数保持 3（截断 / 去骨架两条兜底都要），真正的刹车是
        #    `NOTE_DEADLINE_S`（每次调用）与 `REVIEW_TOTAL_BUDGET_S`（整段）。
        #    现在（11-30 起 150 s / 600 s）单块最坏约 7.5 分钟、整段最多 10 分钟 —— 原来单块就能拖 15 分钟。
        tries = [(ex_base + sk_block, max_tokens),
                 (ex_base + sk_block, int(max_tokens * 1.5)),
                 (ex_base, int(max_tokens * 1.5))]
        sys_text = (REVIEW_SYS.replace("__PLOTS__", _plots_menu())
                    .replace("__CALIBER__", _caliber_block(materials)))
        if _reader_first_enabled():
            sys_text += READER_FIRST
        if _visual_enabled():
            sys_text += VISUAL_BLOCK
        for ex2, mt in tries:
            if _cancel.is_set() or time.monotonic() >= _budget_end:
                break
            try:
                user = _user_content(chunk, domain=domain, materials_block=m_block, extra=ex2)
                got = _clean(chat(sys_text, user, mt))
                if got:
                    return got
            except Exception as e:                            # noqa: BLE001
                if os.environ.get("CLASSLIVE_NOTE_DEBUG") == "1":   # A/B 排查用：块失败原因
                    print(f"   ⚠ review 块失败：{type(e).__name__}: {str(e)[:200]}", flush=True)
                continue
        return {}

    failed: list = []

    ex = _DaemonExecutor(min(workers, len(chunks)))
    # ⭐ 3.10.6：进度按**完成数**报，不按"正在等第几块"报。
    #    ⚠️ 原来在 `fut.result()` 之前发 `ci` —— 卡上写「2/5」时真实状态是
    #       「正在等第 3 块」，另外 4 块可能早完成了（假进度，比没有更糟）。
    _done = [0]
    _done_lock = threading.Lock()

    def _one_counted(chunk, ex_base):
        try:
            return one(chunk, ex_base)
        finally:
            with _done_lock:
                _done[0] += 1
                n = _done[0]
                open_ = _progress_open[0]
            if open_ and on_progress is not None:
                try:
                    on_progress("review", n, len(chunks))
                except Exception:                             # noqa: BLE001
                    pass

    if on_progress is not None:
        try:
            on_progress("review", 0, len(chunks))
        except Exception:                                     # noqa: BLE001
            pass
    # ⭐ 每一块带上**自己的**字数上限（≈240 CJK 字/分钟；第七轮 H）——上限不是目标，
    #    "宁少勿多"写进了提示词；生成后还有超限压缩兜底。
    futs = [ex.submit(_one_counted, c, extra + chunk_budget_line(c)
                      + (work_order(plan, it) if plan else ""))
            for c, it in zip(chunks, plan if plan else [None] * len(chunks))]
    ex.shutdown(wait=False)
    import concurrent.futures as _cf
    # ⭐ 3.10.6：**一次等全部**到预算点，再按块序取结果 —— 原来按块序 `fut.result(timeout)`
    #    会让一块慢块把后面早完成的块全堵住（笔记要等最慢的那块才合并）。
    _cf.wait(futs, timeout=max(0.0, _budget_end - time.monotonic()))
    _progress_open[0] = False       # 之后还在收尾的块不再报进度
    _cancel.set()                   # ⭐ 3.11：还在跑的块不再发起新的重试
    blocks = []
    for ci, fut in enumerate(futs):
        if not fut.done():
            fut.cancel()            # 未开始的能取消；已在跑的靠 `one()` 的预算闸收尾
            b = {}
        else:
            try:
                b = fut.result()
            except Exception:                                 # noqa: BLE001
                b = {}
        if not b:
            failed.append(ci)
        blocks.append(b)
    got = merge_blocks(blocks)
    if plan:
        # 计划路：工作单里的节名有时被原样连书名号抄进 heading（《甲》）→ 去掉，免得显示和并节都受影响
        for s in got.get("sections") or []:
            if isinstance(s, dict) and s.get("heading"):
                s["heading"] = str(s["heading"]).replace("《", "").replace("》", "")
    if got.get("sections"):
        # ⭐ 概念单元（第七轮 A）：相邻、同主干的小节并成一个单元 ——
        #    覆盖度（ts 变成区间）、渲染、长度上限全按单元走。
        got = merge_units(got, end_ts=str(entries[-1].get("ts") or "") if entries else "")
    if got.get("qa"):
        # ⭐ F7②：全讲的自测按 基础/中等/挑战 三档各取 ≤2 题（渲染层按档分组）。
        got["qa"] = pick_qa_tiers(got.get("qa"))
    if got.get("title_zh"):
        meta["title_zh"] = got.pop("title_zh")
    got.update(meta)
    # ⚠️ 失败块**记账**（不静默）：调用方/验收日志要看得见"这半节课没生成"。
    #    ⚠️ 只有真的生成了内容才挂这个键 —— 全失败时必须还是 `{}`（调用方据此早退）。
    if got:
        got["chunk_stats"] = {"n": len(chunks), "failed": sorted(failed),
                             "plan": len(plan or [])}
    return got


def _plots_menu() -> str:
    return " · ".join(f"`{k}`（{v}）" for k, v in PLOT_KINDS.items())


def _caliber_block(materials) -> str:
    """课程专属口径段 —— **只有本课材料里真的写着这条定义**才注入（F9c）。

    ⚠️ 这段以前写死在通用提示词里：任何课（化学、社会学）都会读到经济学的停产价格口径。
       同 `ensure_caliber` 的教训（一句写死的话插到别的课就是**假的本课口径**）。
       检测走 `note_guards._shutdown_source`（唯一定义点）；材料里找不到 → 空串，不注入。
    """
    try:
        import note_guards
        src = note_guards._shutdown_source(materials) if materials is not None else ""
    except Exception:                                          # noqa: BLE001
        return ""
    if not src:
        return ""
    return ("- **停产价格（shutting down price）的口径**：本课官方材料（" + src + "）按「**平均成本 AC "
            "的最低点**」定义。标准教科书口径是**平均可变成本 AVC 的最低点**，而 AC 最低点叫**盈亏平衡价"
            "（break-even price）**。写到这一节时：按本课 📖 口径讲，并**加一句**与标准口径的对照（标 📚）。\n")


# ---------------------------------------------------------------- 覆盖度对齐
def align(review_data: dict, *, chat, materials=None,
          max_tokens: int = ALIGN_MAX_TOKENS, skeleton: list | None = None) -> dict:
    """课件核对 + 覆盖度提示（1 次调用）。**辅助信息**，不是覆盖度的口径。

    ⚠️ 带 `skeleton` 时清单**不是**模型自己列的那份，而是章节骨架里的要点，按
       **编号**对齐（`[3]` 这种）—— 让模型"抄一遍长句"再匹配，错一个词就丢一条。
    ⭐ 第六轮（作者 2026-10-17）：这一层**不再决定覆盖度的数字**（要点上百条时
       整份回执会被 `max_tokens` 截断，异常又被吞成 `{}` → "0/117 条落到节里"、
       §9 假报"全缺"）。所以：有骨架时只问两件事（引用了哪些课件、觉得哪几条没讲），
       回执很小，`ALIGN_MAX_TOKENS=2000` 绰绰有余；**失败必须报出去**
       （`{"failed": ...}`），不许再吞成空 dict 让上层以为"模型说一条都没覆盖"。
    ⚠️ 没有骨架的退化档（旧会话 / 开关关着）仍然按文字对齐：那里只有模型自己列的
       知识点清单，按文字匹配是唯一的口径。
    """
    sk_points = None
    if skeleton:
        import note_cover
        sk_points = note_cover.flat_points(skeleton)
    pts = ([{"ts": p["ts"], "point": p["point"], "gi": p["gi"]} for p in sk_points]
           if sk_points else (review_data.get("lecture_points") or []))
    secs = [s.get("heading", "") for s in (review_data.get("sections") or [])]
    if not pts or not secs:
        return {}
    if sk_points:
        lines = "\n".join(f"[{p['gi']}] ({p['ts']}) {p['point']}" for p in sk_points)
    else:
        lines = "\n".join(f"[{p.get('ts', '')}] {p.get('point', '')}" for p in pts)
    user = (f"Professor's knowledge points (in order):\n{lines}\n\n"
            f"Note section headings:\n" + "\n".join(f"- {s}" for s in secs))
    sys_prompt = ALIGN_SYS_SK if sk_points else ALIGN_SYS
    obj = None
    last = ""
    # ⭐ F9c：长清单（无骨架路径）会把输出撑破 `max_tokens` → 截断的 JSON 解析直接失败。
    #    先按 1.5× 重试一次（实测 SOC10020 第一次就是截断 —— "Unterminated string"）。
    for mt in (max_tokens, int(max_tokens * 1.5)):
        try:
            obj = chat(sys_prompt, user, mt)
            last = ""
            break
        except Exception as e:                                 # noqa: BLE001
            last = f"{type(e).__name__}: {str(e)[:80]}"
            obj = None
    if obj is None:
        # ⚠️ 不吞：两次都失败才按 `failed` 报出去（作者第六轮第 2 条）。
        return {"failed": last or "模型没回 JSON"}
    if not isinstance(obj, dict):
        return {"failed": "模型没回 JSON 对象"}
    out: dict = {}
    covered = []
    by_gi = {p["gi"]: p for p in (sk_points or [])}
    for x in (obj.get("covered") or []):
        if not isinstance(x, dict):
            continue
        s = _one_line(x.get("section"))
        if by_gi:
            try:
                gi = int(x.get("i"))
            except (TypeError, ValueError):
                continue
            p = by_gi.get(gi)
            if p:
                covered.append({"point": p["point"], "section": s, "i": gi,
                                "ts": p.get("ts", "")})
        else:
            p = _one_line(x.get("point"))
            if p:
                covered.append({"point": p, "section": s})
    if covered:
        out["covered"] = covered
    # ⭐ 有骨架时：`not_covered` 是**提示**（最多 10 条），进 `missing` 那一栏给人看。
    # ⚠️ DB 审查 D-23：模型可能回 dict/数字 —— 直接切片会 `TypeError/KeyError` 冒到
    #    `close()` 的兜底 → `review = {}` → **整个复习层（全部小节/例题/自测/核对）丢掉**，
    #    与本模块「某块失败只少那一块，绝不抛」的纪律相反。先判类型。
    hints = []
    nc = obj.get("not_covered")
    for x in (nc if isinstance(nc, list) else [])[:10]:
        if not isinstance(x, dict):
            continue
        p = by_gi.get(x.get("i")) if isinstance(x.get("i"), int) else None
        if p:
            hints.append({"ts": p.get("ts", ""), "point": p["point"],
                          "why": _one_line(x.get("why"))})
    if hints:
        out["missing"] = hints
    else:
        missing = []
        for x in (obj.get("missing") or []):
            if isinstance(x, dict):
                p = _one_line(x.get("point"))
                if p:
                    missing.append({"ts": _one_line(x.get("ts")), "point": p,
                                    "why": _one_line(x.get("why"))})
        out["missing"] = missing
    used = _lines(obj.get("materials_used"))
    if used:
        out["materials_used"] = used
    notes = _one_line(obj.get("notes"))
    if notes:
        out["notes"] = notes
    return out


# ---------------------------------------------------------------- 数字三道核
_NUM = re.compile(r"\d+(?:\.\d+)?")


def checks_summary(checks) -> dict:
    """三道核台账 → 计数。**唯一定义点**：md 页头、HTML 页头、终端那一行都读它。

    · `n_checked` = **真的复算过**的（`ok` + 全部 `mismatch`，含已更正的）；
    · `n_fixed` = 复算发现对不上、且**正文已按重算值回改**的**修正点**数（`corrected`；
      由 `note_guards.correct_mismatches` 在速览之前做掉）—— 按 `corrected_id`
      （字段 + 被替换区间）去重：机械核/模型核两行说同一处只算一处；
      同一句里两条断言各改一处 → 算两处。老数据没有 id → 按 claim 去重兜底。
    · `n_bad` = 复算发现**对不上、正文没改**的（`mismatch` 且非 `corrected`）；
    · `n_un` = 核不了、**待读者确认**的（`unchecked`）。
    """
    rows = [c for c in (checks or []) if isinstance(c, dict)]
    n_ok = sum(1 for c in rows if c.get("status") == "ok")
    n_un = sum(1 for c in rows if c.get("status") == "unchecked")
    fixed_rows = [c for c in rows
                  if c.get("status") == "mismatch" and c.get("corrected")]
    n_bad = sum(1 for c in rows
                if c.get("status") == "mismatch" and not c.get("corrected"))
    seen_ids: set = set()
    seen: list = []
    n_fixed = 0
    for c in fixed_rows:
        cid = c.get("corrected_id")
        if cid is not None:
            if cid in seen_ids:
                continue
            seen_ids.add(cid)
            n_fixed += 1
            continue
        nc = note_math._norm_claim(str(c.get("claim") or ""))
        # 老数据（没有 corrected_id）：同一句的机械核/模型核两行按 claim 去重；
        # 前缀匹配只对够长的 claim 成立（短 claim 归一化后会缩水 —— F9 的同一个坑）。
        dup = any(nc == p or (nc and p and min(len(nc), len(p)) >= 8
                              and (nc.startswith(p) or p.startswith(nc)))
                  for p in seen)
        if dup:
            continue
        seen.append(nc)
        n_fixed += 1
    return {"total": len(rows), "n_ok": n_ok, "n_bad": n_bad, "n_fixed": n_fixed,
            "n_un": n_un, "n_checked": n_ok + n_bad + len(fixed_rows)}


def checks_headline(checks) -> str:
    """页头那一句（md 与 HTML **共用** → 两处不可能不一样）。空表 → 空串。

    ⚠️ F13 #2：旧文案写「（其中 N 处按 📖/📚 **改过**）」—— 那时 `mismatch` 的口径是
       **正文不改**，那是句假话。C5（2026-11-03）起「已更正」只数真的回改过正文的
       （行上 `corrected`，由 `note_guards.correct_mismatches` 落的）。
    """
    s = checks_summary(checks)
    if not (s["n_checked"] or s["n_un"]):
        return ""
    bits = []
    if s["n_fixed"]:
        bits.append(f"{s['n_fixed']} 处已更正")
    if s["n_bad"]:
        bits.append(f"{s['n_bad']} 处对不上")
    return (f"✅ 数字核对：{s['n_checked']} 处已核"
            + (f"（{' · '.join(bits)}）" if bits else "")
            + f" · {s['n_un']} 处待你确认")


def _clip_outside_math(s, n: int) -> str:
    """截到 `n` 字，但**不许切在 `$…$` 中间**（切了就补 `…`）。**纯函数。**

    ⚠️ F13 #6：ECS170 实测一条 claim 被 160 字截断，留下半个公式
       （`… 并给出 $\\hat y_2=2.5`）—— 渲染出来是一段未闭合的 `$…$`。
    """
    t = str(s or "")
    if len(t) <= n:
        return t
    head = t[:n]
    if head.count("$") % 2:                 # 切在数学段里 → 退到那个 `$` 之前
        head = head[:head.rfind("$")]
    return head.rstrip() + "…"


def _claim_text(v) -> str:
    """`checks` 里的一条断言 → 单行字符串。

    ⚠️ 2026-10-17 验收实测：模型偶尔把**整个 dict** 塞进 `claim`（`{"text": "…",
       "why": ""}` 的形状，那是 `steps` 的 schema）—— 不收拾它，笔记的核定表里
       就会出现 `{'text': 'f(1)=…', 'why': ''}` 这种字面量（读者以为笔记坏了）。
    """
    if isinstance(v, dict):
        for k in ("claim", "text", "q", "step", "statement"):
            if v.get(k):
                return _one_line(str(v[k]))
        return ""
    return _one_line(str(v or ""))


def _clean_checks(rows) -> list:
    """模型自己写的 `checks` → 规范化（`claim` 一定是字符串、`status` 一定有）。

    ⚠️ 每一条**早退路径**（没有断言 / 调用炸了 / 返回不是 JSON）都从 `checks` 直接
       返回给渲染层 —— 所以收拾必须放在这一处，四条路一起走（只在末尾收拾的话，
       早退那条路照样把 dict 字面量写进笔记）。
    """
    out = []
    for c in (rows or ()):
        if not isinstance(c, dict):
            continue
        txt = _claim_text(c.get("claim"))
        if not txt:
            continue
        row = dict(c)
        row["claim"] = txt
        if not isinstance(row.get("recomputed"), str):
            row["recomputed"] = ""
        st = str(row.get("status") or "").strip().lower()
        row["status"] = st if st in ("ok", "mismatch", "unchecked") else "unchecked"
        out.append(row)
    return out


def numeric_claims(review_data: dict, *, limit: int = 24) -> list:
    """从笔记里**挑出值得核的数字断言**（纯函数，判据靠它）。

    ⚠️ 只挑"带等号/结论感"的那种（`MC(4)=12` / `q = 6` / `AC = 24`），
       普通叙述里的数字（"这节课 26 分钟"）不该占核对的额度 ——
       额度有限（每次调用只核一批），要花在会被扣分的地方。

    ⭐ 第六轮（作者 2026-10-17）：每条断言带 `origin`（出自哪一类内容）与 `ctx`
       （**它自己那一道题的题面**）。理由是全套假修正的根因 —— 变式与例题的断言
       混在一批里核，模型拿例题的参数去判变式（"价值应为 4 非 5"）。
    """
    out: list = []
    for s in (review_data.get("sections") or []):
        head = _one_line(s.get("heading"))
        ex = s.get("example") or {}
        if ex.get("prompt") or ex.get("steps") or ex.get("answer"):
            ctx = (f"本节例题「{_one_line(ex.get('title')) or '例题'}」的题面："
                   + _clip_outside_math(_one_line(ex.get('prompt')), 160))
            texts = ([ex.get("prompt", ""), ex.get("answer", "")]
                     + [st.get("text", "") for st in (ex.get("steps") or [])])
            out += _num_items(head, texts, "example", ctx, limit)
        for j, v in enumerate(s.get("variants") or [], 1):
            ctx = (f"本节变式 {j} 自己的题面："
                   + _clip_outside_math(_one_line(v.get('q')), 160))
            texts = ([v.get("q", ""), v.get("a", "")]
                     + [st.get("text", "") for st in (v.get("steps") or [])])
            out += _num_items(head, texts, "variant", ctx, limit)
        fd = s.get("faded") or {}
        out += _num_items(head, [fd.get("q", ""), fd.get("a", "")], "faded",
                          f"本节补全题的题面：{_clip_outside_math(_one_line(fd.get('q')), 160)}", limit)
        # ⭐ F10：对照表 / 步骤图里的数字和正文一个待遇（格子文本进核）。
        cmp = s.get("compare") or {}
        if cmp.get("title"):
            cells = [c for r in (cmp.get("rows") or [])
                     for c in (r.get("cells") or [])]
            out += _num_items(head, cells, "compare",
                              f"本节对照表「{_one_line(cmp.get('title'))}」的格子", limit)
        fl = s.get("flow") or {}
        if fl.get("title"):
            steps_txt = [f"{st.get('label', '')}：{st.get('detail', '')}"
                         for st in (fl.get("steps") or [])]
            out += _num_items(head, steps_txt, "flow",
                              f"本节步骤图「{_one_line(fl.get('title'))}」", limit)
        # 讲解排在每节的最后：额度先给"模型自己出的题"（它们最容易串参数），
        # 讲解那一档量大且稳（作者的正文纪律已经压过一轮）。
        out += _num_items(head, list(s.get("prose") or []), "prose", "", limit)
        if len(out) >= limit:
            return out[:limit]
    for q in (review_data.get("qa") or []):
        out += _num_items("自测", [q.get("a", "")], "qa",
                          f"自测题：{_clip_outside_math(_one_line(q.get('q')), 160)}", limit)
        if len(out) >= limit:
            return out[:limit]
    # 已有 checks 的也带上（模型自己写的断言最值得复核）
    for c in (review_data.get("checks") or []):
        txt = _claim_text((c or {}).get("claim"))
        if txt:
            out.append({"where": "checks", "text": txt, "origin": "checks", "ctx": ""})
        if len(out) >= limit:
            break
    return out[:limit]


def _num_items(where: str, texts, origin: str, ctx: str, limit: int) -> list:
    """一批文本 → 值得核的断言（`limit` 是全局额度，这里只做形状判据）。"""
    out: list = []
    for t in texts:
        if len(out) >= limit or not t or not _NUM.search(str(t)):
            continue
        if not re.search(r"[=＝]|约等于|等于", str(t)):
            continue
        out.append({"where": where, "text": _one_line(str(t)), "origin": origin,
                    "ctx": ctx})
    return out


#: `origin` → 给模型看的标签（口径不同，见 `VERIFY_SYS`）。
_ORIGIN_ZH = {"prose": "讲解（🎙/📖）", "example": "例题解", "variant": "变式",
              "faded": "补全题", "qa": "自测", "checks": "讲解（🎙/📖）",
              "compare": "对照表", "flow": "步骤图"}
#: 「模型自己出的题」——判据用 `note_math.MODEL_AUTHORED` + 自测。
_MODEL_ORIGINS = set(note_math.MODEL_AUTHORED) | set(note_math.ALSO_MODEL)
#: 收窄降级在行尾留下的**可数标记**（评测按它统计"这条本来会变成什么"）：
#: 没有它就没法在产物上看出"收窄到底挡下了几条假修正"（模型是随机的，不是每次都犯）。
DEMOTED_MISMATCH = "只标未核对，不改"
DEMOTED_OK = "自评不算核"


def _norm_text(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).lower()


def _claim_origin(review_data: dict, claim: str) -> str:
    """一条断言（机械核/模型核的行）出自哪一类内容 → `prose`/`example`/…；找不到返回 `""`。
    ⚠️ `""`（查不到出处）在 `cap_model_rows` 里与"模型自己出的题"**同等对待**：
       一条查不到出处的断言不该拿到"改正文"的权力 —— 反过来（找不到就算讲解）
       正好会让"错的修正"这类事故从缝里钻回来。
    """
    txt = _claim_text(claim)
    if not txt:
        return ""
    for s in (review_data.get("sections") or []):
        k = note_math.unit_of_claim(s, txt)
        if k:
            return k
    for q in (review_data.get("qa") or []):
        t = _norm_text(q.get("a"))
        if t and (_norm_text(txt) in t or t[:60] in _norm_text(txt)):
            return "qa"
    for c in (review_data.get("checks") or []):
        if _norm_text(txt) == _norm_text(_claim_text(c.get("claim"))):
            return "checks"
    return ""


def cap_model_rows(rows: list, review_data: dict, *, llm: bool = False) -> list:
    """**模型自己出的题：不许出现 `mismatch`**（作者第六轮第 1 条）。

    实现的口径：
      · `example` / `variants` / `faded` / `qa` 里的断言，`mismatch` 一律降成
        `unchecked`（重算值留在 `how` 里，读者仍看得到"机器算出来是多少"，
        但**不会**变成一条"已修正"——那正是假修正的来源）；
      · `llm=True` 时这些内容上的 `ok` 也降成 `unchecked`：让模型给自己出的题
        判"通过"，等于没核（它对自己的解答当然自洽）；
      · `讲解（🎙/📖）` 里那些来自转录/课件的断言**原样保留**（那是这份笔记
        真正要守的东西：教授口误 / ASR 听错 / 实时摘要抄错）。
    """
    out = []
    for r in (rows or []):
        if not isinstance(r, dict):
            continue
        row = dict(r)
        st = str(row.get("status") or "")
        if st not in ("mismatch", "ok"):
            out.append(row)
            continue
        origin = _claim_origin(review_data, str(row.get("claim") or ""))
        why = ("模型自己出的题" if origin in _MODEL_ORIGINS
               else "找不到这条断言出自哪里" if origin == "" else "")
        if st == "mismatch" and why:
            row["status"] = "unchecked"
            row["how"] = (str(row.get("how") or "") + f"（{why}：只标未核对，不改）").strip()
        elif st == "ok" and why and llm:
            row["status"] = "unchecked"
            row["how"] = (str(row.get("how") or "") + "（模型自己出的题：自评不算核）").strip()
        out.append(row)
    return out


def verify_numbers(review_data: dict, *, chat, materials=None,
                   transcript: str = "", max_tokens: int = VERIFY_MAX_TOKENS_THINKING,
                   exercise_flags: list | None = None) -> list:
    """数字/公式第三道核（1 次调用）→ 规范化后的 `checks` 列表（不是 dict）。

    ⚠️ 这里**不改正文**：`mismatch` 的处置分两步 —— 能算准的由
       `note_guards.correct_mismatches` 在速览之前回改（边界严格，见那个函数）；
       算不准的由 `note_guards.annotate_mismatches` 在链尾原位标 ⚠。
       核对本身只出「证据」；改字的决定留给守卫，静默改数字仍是这份笔记最不能做的事。
    ⭐ 第六轮：`mismatch` 只留给**讲解里那些来自 🎙 转录 / 📖 课件的断言**；
       例题解答 / 变式 / 补全题 / 自测是模型自己出的题，最多标未核对。
    ⭐ F8-b：`exercise_flags`（调用方给的 list）会把**降级之前**题块里的 mismatch 行
       收进去 —— 例题返修（`repair_exercises`）靠它，`checks` 里的降级口径不变。
    """
    # ⭐ 机械核**先跑**（2026-10-17 验收：模型对着自己编的函数"重算"当然自洽 ——
    #    自编 `TC=60q+500` + 凑出来的驻点 2.89 就这样溜过了三道核）。
    det = note_math.check_review(review_data, transcript=transcript)

    def _collect(rows_: list) -> None:
        if exercise_flags is None:
            return
        for r in rows_ or []:
            if not isinstance(r, dict) or str(r.get("status")) != "mismatch":
                continue
            if _claim_origin(review_data, str(r.get("claim") or "")) in \
                    set(note_math.MODEL_AUTHORED):
                exercise_flags.append(dict(r))

    _collect(det)
    claims = numeric_claims(review_data)
    if not claims:
        return _finish(det, _clean_checks(review_data.get("checks")), review_data)
    rows = []
    evidence = []
    for i, c in enumerate(claims):
        tag = _ORIGIN_ZH.get(c.get("origin"), "讲解（🎙/📖）")
        ctx = f"；{c['ctx']}" if c.get("ctx") else ""
        rows.append(f"[{i}] (节「{c['where']}」· {tag}{ctx}) {c['text']}")
        if materials is not None:
            for hit in materials.search(c["text"], k=1):
                evidence.append(f"[{i}] {hit.cite()} {hit.text[:300]}")
    user = ("Claims:\n" + "\n".join(rows)
            + (("\n\nMaterials excerpts:\n" + "\n".join(evidence[:6]))
               if evidence else ""))
    try:
        obj = chat(VERIFY_SYS, user, max_tokens)
    except Exception:                                         # noqa: BLE001
        return _finish(det, _clean_checks(review_data.get("checks")), review_data)
    items = obj.get("items") if isinstance(obj, dict) else None
    if not isinstance(items, list):
        return _finish(det, _clean_checks(review_data.get("checks")), review_data)
    got: dict = {}
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("i"), int):
            continue
        i = it["i"]
        if not (0 <= i < len(claims)):
            continue
        st = _one_line(it.get("status")).lower()
        got[i] = {"claim": _clip_outside_math(claims[i]["text"], 160),
                  "how": _clip_outside_math(_one_line(it.get("note")) or "", 160),
                  "status": st if st in ("ok", "mismatch", "unchecked") else "unchecked",
                  "recomputed": _one_line(it.get("recomputed"))[:80]}
    out = [got[i] for i in sorted(got)]
    _collect(out)                                              # 模型核的降级前标记（F8-b）
    # 模型自己写的 checks 也留着（它们带着别的依据）；同 claim 以核过的为准。
    seen = {c["claim"].strip().lower() for c in out}
    for row in _clean_checks(review_data.get("checks")):
        if row["claim"].lower() not in seen:
            row["recomputed"] = ""
            out.append(row)
    return _finish(det, out, review_data)


def _finish(det: list, llm_rows: list, review_data: dict) -> list:
    """机械核与模型核**各自**过一遍收窄，再合并。

    ⚠️ 两边的口径不同，**不能合并后再一起降**：
       · 机械核是**算出来的**（代入/求导/解方程），它说 `ok` 就是算对了 ——
         即便那条断言在"模型自己出的题"里，也不该被降成未核对（降了等于白算）；
       · 模型核是在**评自己的作业**，它说 `ok` 不算核过 → 这一类要降。
       合并后再降会把机械核那 30 条 `ok` 一起抹掉（实测：10790 的 ✅ 从 61 掉到 17）。
    """
    return note_math.drop_contradicted_rows(
        note_math.mech_override_rows(
            note_math.merge_checks(cap_model_rows(det, review_data),
                                   cap_model_rows(llm_rows, review_data, llm=True)),
            review_data),
        review_data)


def corrections_from_mismatch(checks: list) -> list:
    """`mismatch` -> 修正说明条目（渲染层与附录共用一条口径）。

    ⭐ C5（2026-11-03）：已回改正文的行（`corrected`）带 `original/replacement`，
    修正记录写成「已更正：原写 X → Y」（读者能回源核对改了哪一处）。
    """
    out = []
    seen_ids: set = set()
    for c in checks or []:
        if c.get("status") == "mismatch":
            if c.get("corrected"):
                # 同一修正点被机械核/模型核两行引用 → 修正记录只留一条（页头同口径）。
                cid = c.get("corrected_id")
                if cid is not None:
                    if cid in seen_ids:
                        continue
                    seen_ids.add(cid)
            e = {"kind": "check",
                 "where": "三道核",
                 "spoken": c.get("claim", ""),
                 "fixed": c.get("recomputed", ""),
                 "basis": c.get("how", "")}
            if c.get("corrected"):
                e["corrected"] = True
                e["original"] = c.get("original", "")
                e["replacement"] = c.get("replacement", "")
            out.append(e)
    return out


# ---------------------------------------------------------------- 术语括注（2026-10-18 追认）
#: 正文类字段（术语就地括注的作用范围；台账/出处字段一个都不碰）。
_TERM_FIELDS = {"prose", "prereq", "conclusion", "algebra", "intuition", "pitfalls",
                "prompt", "answer", "text", "why", "q", "a", "cues"}


def collect_terms(review: dict) -> list:
    """全篇术语对 `[(zh, en)]`：按各节 `terms` 的出现顺序去重（dict 与 2 元组都认）。"""
    out: list = []
    seen: set = set()
    for s in (review.get("sections") or []):
        if not isinstance(s, dict):
            continue
        for t in (s.get("terms") or []):
            zh = en = ""
            if isinstance(t, dict):
                zh, en = str(t.get("zh") or "").strip(), str(t.get("en") or "").strip()
            elif isinstance(t, (list, tuple)) and len(t) >= 2:
                zh, en = str(t[0] or "").strip(), str(t[1] or "").strip()
            if zh and en and (zh, en) not in seen:
                seen.add((zh, en))
                out.append((zh, en))
    return out


def _field_name(path: tuple) -> str:
    for p in reversed(path):
        if isinstance(p, str):
            return p
    return ""


def _walk_strings(obj, path: tuple = ()):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_strings(v, path + (k,))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, path + (i,))


#: 括注里的缩写（`（AC）`）—— 并入成 `（average cost, AC）` 而不是叠第二个括注（F9）。
_ABBREV = re.compile(r"^[A-Za-z][A-Za-z0-9]{0,5}$")


def _inside_longer_term(text: str, zh: str, i: int, zhs) -> bool:
    """`zh` 在 `i` 处是不是某个**更长的已知术语**的前缀。**纯函数。**

    ⚠️ F13 #4：`停产价` ⊂ `停产价格` —— 在 `停产价格` 的"停产价"处插括注会把词劈开
       （实测：`停产价（shutdown price）格（shutting down price）`，速览首句）。
    """
    return any(len(z) > len(zh) and text.startswith(z, i) for z in zhs if z)


#: ⭐ 2026-11-21 可读性改版：「读者优先」写法（思路借 ysyecust/lecture-to-notes 的
#:    reader-first-writing §2/§4/§5 与 Anthropic 提示词指南「写成应该怎样」的正向写法）。
#:    接在 REVIEW_SYS 末尾，开关 `CLASSLIVE_NOTE_READER`（默认关，A/B 定去留）。
READER_FIRST = """

## 写法：读者优先（正文 `prose` 每一段都照这个写）
- 一段只做一件事：讲清一个概念、走完一步推导、或点破一个坑。段首第一句直接说出这段的结论（会被加粗），后面的句子都在支撑这一句。
- 先讲含义、再给名字：一个术语或符号第一次出现时，先用一句大白话说它是什么、管什么用，再写它的名字和式子。
- 句子写短，一句只说一个意思（一般 50 字以内）；长的推理拆成几句，按"因为 → 所以"的顺序排。
- 开门见山：第一个字就是内容本身（如"边际产量递减说的是……"）；用内容之间的因果、对比来衔接，下一段从上一段的结论接着往前走。
- 每个意思全篇只说一次：前面讲过的定义或结论，后面要用时用半句话点名指回去，然后直接讲新的东西。
- 节的标题写这一节回答的问题或得出的结论（读者扫一眼目录就知道整课的逻辑线），用课里真实的概念名，每个标题都独立成立。
"""


#: ⭐ 2026-11-22 跨学科图元 + 「想一想」（Owen 11-22 定：图要对**每个学科**都通用）。
#:    接在 REVIEW_SYS 末尾（不动基础提示词），开关 `CLASSLIVE_NOTE_VISUAL`（默认开）。
#:    模型只填数据，结构与样式在 `note_html` 写死；不合规就丢（`_clean_diagram`）。
VISUAL_BLOCK = """

## 图元 `diagram`（每节至多一个；没有合适的就不给）与「想一想」`why`
本节内容**本来就是**下面某种结构时，在这一节加 `diagram`，只填数据（画法由代码定）：
- 随时间推进的事件 / 阶段（历史、人物经历、政策演变、研究进程）→
  {"kind": "timeline", "title": "图名", "events": [{"when": "≤12 字（年份/阶段名）", "label": "≤20 字", "detail": "≤50 字（可省）"}], "src": "lecture|self"}（3–8 个事件，按时间先后）
- 一个变化引起下一个变化的因果 / 机制链 →
  {"kind": "causal", "title": "图名", "chain": [{"label": "≤16 字", "dir": "up|down|"}], "links": ["第 1→2 环为什么（≤20 字，可空）"], "src": "lecture|self"}（3–6 环；dir = 这一环是变大 up 还是变小 down，说不清就留空；links 比 chain 少一个）
- 按**两个维度**把东西分成四类 →
  {"kind": "matrix", "title": "图名", "x": {"name": "维度一", "lo": "否/低", "hi": "是/高"}, "y": {"name": "维度二", "lo": "否/低", "hi": "是/高"}, "cells": [{"x": "lo|hi", "y": "lo|hi", "label": "≤16 字", "detail": "≤40 字（可省，如例子）"}], "src": "lecture|self"}（四格都要给）
- 一个概念分成几类 / 几部分 →
  {"kind": "tree", "title": "图名", "root": "≤16 字", "children": [{"label": "≤16 字", "detail": "≤40 字（可省）", "children": ["≤16 字"]}], "src": "lecture|self"}（2–6 个分支，每支至多 4 个子项）
⚠️ 只画讲解里**真讲了**的结构，图里每个字都要在本节讲解里找得到出处；已经有 `flow`/`compare` 讲同一件事就不要再画。
`why`：在每节末尾给读者一个「为什么」的追问，逼他自己解释一遍：
  {"q": "为什么……？（≤30 字）", "a": "答案（≤80 字，只用本节讲解里讲过的道理，不引入新数字）"}
"""


def _visual_enabled() -> bool:
    """`CLASSLIVE_NOTE_VISUAL`（默认开）：复习层提示词末尾接图元 `diagram` + 「想一想」`why`。"""
    return os.environ.get("CLASSLIVE_NOTE_VISUAL", "1").strip() == "1"


def _reader_first_enabled() -> bool:
    """`CLASSLIVE_NOTE_READER`（默认关）：复习层系统提示词末尾接「读者优先」写法。"""
    return os.environ.get("CLASSLIVE_NOTE_READER", "1").strip() == "1"


def _term_en_enabled() -> bool:
    """`CLASSLIVE_NOTE_TERM_EN`（默认开）：正文关键术语用英文原词。"""
    v = os.environ.get("CLASSLIVE_NOTE_TERM_EN", "").strip().lower()
    return v not in ("0", "false", "no", "off")


def _ascii_en(en: str) -> bool:
    """英文原词够不够格当正文用词：有字母、全 ASCII、不成一整句。**纯函数。**"""
    e = str(en or "").strip()
    return 1 < len(e) <= 48 and e.isascii() and any(c.isalpha() for c in e)


def _englishable(zh: str, en: str) -> bool:
    """这条术语能不能把正文里的中文换成英文原词。**纯函数。**

    ⚠️ 刻意保守：`note_terms` 那两张表（日常词 / 元话语词）里的不收 ——
       否则「注意」「老师」也会变英文，正文读起来就滑向「全英化」那一版。
    """
    if not str(zh or "").strip() or not _ascii_en(en):
        return False
    if str(zh).strip() in _ZH_STOP:
        return False
    import note_terms
    low = str(en).strip().lower()
    if low in note_terms.EVERYDAY or low in note_terms.GENERIC:
        return False
    return not note_terms.too_common(low)


#: 中文元话语/日常词 —— 英文化模式一律不碰（判据：任何一门课的正文都会出现）。
#: ⚠️ 表要**保持小**：它只收「换成英文就一定读着别扭」的词；学科词不许进来。
_ZH_STOP = frozenset("""
注意 这里 这个 那个 这种 这些 那些 我们 你们 他们 大家 老师 教授 同学
意思 情况 时候 部分 内容 地方 东西 事情 时间 然后 所以 但是 因为 如果 就是 还是
""".split())


def _is_cjk(ch: str) -> bool:
    return bool(ch) and "\u4e00" <= ch <= "\u9fff"


def _swap_bare(text: str, zh: str, en: str, zhs):
    """正文里的中文术语 → 英文原词。返回 `(新文本, 换了几处)`。**纯函数。**

    · 不劈更长的已知术语（`_inside_longer_term`）；
    · 已经写成「中文（English）」的原样跳过；
    · 中英之间补一个空格（中文排版惯例；不补会读成 `effusion速率`）。
    """
    out, i, n = [], 0, 0
    while True:
        j = text.find(zh, i)
        if j == -1:
            out.append(text[i:])
            return "".join(out), n
        if _inside_longer_term(text, zh, j, zhs):
            out.append(text[i:j + len(zh)])
            i = j + len(zh)
            continue
        m = re.match(r"（([^）]{1,60})）", text[j + len(zh):])
        if m and _same_en(m.group(1), en):
            # 已经是「中文（English）」→ 翻成「English（中文）」（同一篇里只许一种写法）
            out.append(text[i:j])
            out.append(f"{en}（{zh}）")
            i = j + len(zh) + m.end()
            n += 1
            continue
        if text[max(0, j - 1):j] in ("（", "("):
            out.append(text[i:j + len(zh)])
            i = j + len(zh)
            continue
        prev = text[j - 1] if j else ""
        nxt = text[j + len(zh)] if j + len(zh) < len(text) else ""
        piece = (" " if _is_cjk(prev) else "") + en + (" " if _is_cjk(nxt) else "")
        out.append(text[i:j])
        out.append(piece)
        i = j + len(zh)
        n += 1


def _gloss_first(text: str, en: str, zh: str) -> str:
    """把 `（中文）` 挂在英文原词的首次出现后面（已在括注里的不算）。**纯函数。**"""
    m = re.search(r"(?<![A-Za-z])" + re.escape(en) + r"(?![A-Za-z])", text)
    if not m:
        return text
    before = text[max(0, m.start() - 1):m.start()]
    if before in ("（", "(") or text[m.end():m.end() + 1] in ("（", "("):
        return text
    tail = text[m.end():]
    # 英文后面已经留了给中文的空格（`effusion 速率`）—— 括注插在它前面，空格要收掉。
    if tail.startswith(" ") and len(tail) > 1 and _is_cjk(tail[1]):
        tail = tail[1:]
    return text[:m.end()] + f"（{zh}）" + tail


def _gloss_first_zh(text: str, en: str, zh: str) -> str:
    """英文化模式下术语的**第一次**出现写成「中文（English）」（作者 2026-11-22 定）。**纯函数。**

    为什么：理解层靠中文、背诵层靠英文（作者 2026-09-14 定的两层）—— 第一次读到先懂意思，
    后面每次都是英文原词，背的仍是考卷上的词。
    · 第一次出现已经是 `English（中文）`（模型自己写的 / `_swap_bare` 翻过来的）→ 对调；
    · 是光秃的 `English` → 换成 `中文（English）`；
    · 已在括注里（`（English）`）→ 不动（已经是「中文（English）」了）。
    中英间为排版补的空格，英文换成中文后两边都是中文，一并收掉。
    · 嵌在更长英文短语里的（`marginal cost（边际成本）` 里的 `cost`）→ 跳过这一处：
      原来会拆成 `marginal 边际成本（cost）`（OCR 11-22）。
    """
    m = None
    for c in re.finditer(r"(?<![A-Za-z])" + re.escape(en) + r"(?![A-Za-z])", text):
        if (re.search(r"[A-Za-z][ \-]$", text[max(0, c.start() - 2):c.start()])
                or re.match(r"[ \-][A-Za-z]", text[c.end():c.end() + 2])):
            continue
        m = c
        break
    if not m:
        return text
    if text[max(0, m.start() - 1):m.start()] in ("（", "("):
        return text
    tail = text[m.end():]
    g = re.match(r"\s?[（(]([^）)]{1,30})[）)]", tail)
    if g and any(_is_cjk(c) for c in g.group(1)):
        label, tail = g.group(1).strip(), tail[g.end():]
    elif g:
        return text                       # 后面跟着别的英文括注（缩写等）—— 不叠
    else:
        label = zh
    head = text[:m.start()]
    if head.endswith(" ") and len(head) > 1 and _is_cjk(head[-2]):
        head = head[:-1]
    if tail.startswith(" ") and len(tail) > 1 and _is_cjk(tail[1]):
        tail = tail[1:]
    return head + f"{label}（{en}）" + tail


#: 标题里的「中文（English）」——英文化模式要反过来写成「English（中文）」。
_HEAD_ZH_EN = re.compile(r"([\u4e00-\u9fff][^（）]{0,18})（([A-Za-z][^（）]{0,48})）")


def flip_head(text: str) -> str:
    """标题「中文（English）」→「English（中文）」。**纯函数。**"""
    return _HEAD_ZH_EN.sub(lambda m: f"{m.group(2)}（{m.group(1)}）", str(text or ""))


def announce_terms(text: str, terms, seen: set, *, en_first: bool = False) -> str:
    """术语**首次**出现 → 「中文（English）」；全篇每个术语只括注一次。

    HTML 与 md **共用这一份**（作者 2026-10-18：术语必须带英文 —— 渲染层确定性执行，
    不再指望模型每处都写）。`seen` 由调用方跨字段携带；已经括注过的跳过。
    ⭐ F9（作者点名）：**已经跟着任何括注就不许再叠第二个** ——
      · 括注就是这个词的英文（大小写不论）→ 原样；
      · 括注是缩写（`（AC）`）→ 并入成 `（average cost, AC）`；
      · 别的写法（整句英文等）→ 不加第二个（`标注` 宁缺勿叠）。
    ⭐ F13 #4：只在**词边界**上加 —— 匹配处若落在更长的已知术语里就跳过（不许劈词）。
    ⭐ 2026-11-02（作者定，`CLASSLIVE_NOTE_TERM_EN`）：`en_first=True` 时反过来 ——
      首次 `English（中文）`、同字段其余出现直接 `English`。**放在渲染层做而不是靠模型**：
      模型写的是中文句子，它会自己退回中文；可核的产物是词表，不是它的自觉。
    """
    out = str(text or "")
    zhs = [str(z) for z, _en in (terms or ()) if z]
    # 英文化时先替换长的（`氨基酸` 先于 `氨`），否则短词会把长词劈开。
    ordered = (sorted(terms or (), key=lambda p: -len(str(p[0] or "")))
               if en_first else list(terms or ()))
    for zh, en in ordered:
        zh, en = str(zh or ""), str(en or "")
        if not zh or zh not in out:
            continue
        if en_first:
            if not _englishable(zh, en):
                continue                       # 日常词/元话语：连括注都不加
            out, swapped = _swap_bare(out, zh, en, zhs)
            if (zh, en) not in seen:
                # 模型自己写好的「English（中文）」（没换出任何东西）也要把首次对调过来
                if swapped or re.search(re.escape(en) + r"\s?[（(]", out):
                    out = _gloss_first_zh(out, en, zh)
                seen.add((zh, en))
            continue
        if (zh, en) in seen:
            continue
        i = out.find(zh)
        while i != -1 and _inside_longer_term(out, zh, i, zhs):
            i = out.find(zh, i + 1)
        if i == -1:
            continue
        m = re.match(r"（([^）]{1,60})）", out[i + len(zh):])
        if m:
            inner = m.group(1).strip()
            if inner.lower() == str(en).lower():
                seen.add((zh, en))
                continue
            if _ABBREV.fullmatch(inner):
                j0 = i + len(zh) + m.start(1)
                out = out[:j0] + f"{en}, {inner}" + out[i + len(zh) + m.end(1):]
                seen.add((zh, en))
                continue
            seen.add((zh, en))
            continue
        # ⭐ F14-2 #5：括注可能落在**几个字之后**（中文语序反过来）：
        #    `方差分析模型（ANOVA）` —— 紧跟一个字符的判据看不见它，再插一次就成了
        #    `方差分析（ANOVA）模型（ANOVA）`（作者实测）。窗口内已有同一个英文括注
        #    就算"已经括注过"，不再叠第二个。
        # ⭐ F15 §3：窗口 6 → **12**（作者手读：括注落在更远几个字之外时又插了一个）。
        m2 = re.match(r"^[^（(]{0,12}[（(]([^）)]{1,60})[）)]", out[i + len(zh):])
        if m2 and _same_en(m2.group(1), en):
            seen.add((zh, en))
            continue
        out = out[:i] + f"{zh}（{en}）" + out[i + len(zh):]
        seen.add((zh, en))
    return out


def _same_en(inner: str, en: str) -> bool:
    """括注里的写法与术语表的英文是不是同一个词（大小写/空格不论）。**纯函数。**"""
    return _one_line(inner).lower() == _one_line(en).lower()


def canon_en(zh: str, canon) -> str:
    """标准拼写查询（F7-e）：全等优先；否则**包含**匹配取最长（`停产价格` 命中 `停产价`；
    反过来 `价格` 不命中 `需求价格弹性`）。

    `canon` = `{zh: en}`（由术语表的 `(en, zh)` 对折成；同 zh 首见者赢）。
    """
    zh = _one_line(zh)
    if not zh or not canon:
        return ""
    if zh in canon:
        return canon[zh]
    # ⚠️ 只许「术语表词 ⊂ 模型写的词」这一个方向。反过来（模型写的短词 ⊂ 术语表长词）
    #    会把 `价格` 认成 `需求价格弹性` → 全篇每个「价格」都换成 price elasticity of
    #    demand（11-22 第六轮 BUSI3193 71 处，判官记了 6.5 个重大错）。
    best_len, best_en = 0, ""
    for zh_c, en_c in canon.items():
        if zh_c and zh_c in zh and len(zh_c) > best_len:
            best_len, best_en = len(zh_c), en_c
    return best_en


#: 标题里已经写好的「中文（English）」——只统一英文，不新增括注（F8-e）。
_PAREN_EN = re.compile(r"（([A-Za-z][^（）]{0,48})）")


def canon_fix_parens(text: str, canon_map: dict) -> str:
    """把标题里 `中文（English）` 的英文换成术语表的标准拼写（没有标准拼写的原样）。"""
    s = str(text or "")
    if not s or not canon_map:
        return s

    def repl(m) -> str:
        head = s[:m.start()]
        zh = ""
        for k in range(len(head) - 1, -1, -1):
            ch = head[k]
            if "\u4e00" <= ch <= "\u9fff" or ch.isalnum() or ch in "·-_ ":
                zh = ch + zh
            else:
                break
        en_c = canon_en(zh.strip(), canon_map)
        return f"（{en_c}）" if en_c else m.group(0)

    return _PAREN_EN.sub(repl, s)


def _canon_map(canon) -> dict:
    """术语表 `[(en, zh)]` → `{zh: en}`；坏对子跳过，重复以第一个为准。**纯函数。**"""
    out: dict = {}
    for pair in (canon or []):
        try:
            en, zh = _one_line(pair[0]), _one_line(pair[1])
        except Exception:                                      # noqa: BLE001
            continue
        if zh and en:
            out.setdefault(zh, en)
    return out


def _set_path(obj, path, value) -> None:
    """按 `_walk_strings` 给的 path 原位写回（path 为空时不动）。"""
    if not path:
        return
    for k in path[:-1]:
        obj = obj[k]
    obj[path[-1]] = value


def announce_terms_in_review(review: dict, *, canon=None, en_first: bool = False,
                             state: dict | None = None) -> dict:
    """渲染前的一次性标注（返回**副本**）。

    ⚠️ walk 顺序 = **阅读顺序**：`overview_long`（页首速览）先走，然后才轮到大字典里
       其余字段（小节……）。这样「首次出现」落在读者**最先读到**的地方；md 简版只渲染
       速览那一段，也才拿得到自己的首次括注（小节讲解不搬到 md 里）。
    ⭐ `en_first`（2026-11-02）：关键术语英文化 —— 首次 `English（中文）`、后续直接英文。
    ⭐ `canon`（F7-e）：术语表的 `[(en, zh)]` 对 —— 有标准拼写就**盖过**模型/转录写法
       （`shutting down price` → `shutdown price`）。
    ⭐ `state`（3.10.6）：传一个 dict 进来，本函数会把 `terms` 与 `seen` 放进去，
       好让「课堂纲要」那条渲染路径（`announce_terms_in_outline`）**共用同一份**
       首次出现记录 —— 同一个术语不会在纲要和讲解里各括注一次。
    """
    out = copy.deepcopy(review)
    canon_map = _canon_map(canon)
    # ⭐ F8-e：标题里已经写着的「中文（English）」也统一成术语表拼写（没有标准拼写的照旧）。
    #    `title` 也走：覆盖度表的行标题 = 小节标题的再一次出现 —— 实测 F8 econ 的覆盖表
    #    里还留着 `（Shutting Down Price）`，一处没换就等于页面上有两种拼写。
    for path, v in list(_walk_strings(out)):
        if not path or _field_name(path) not in ("heading", "title") \
                or not isinstance(v, str) or not v:
            continue
        new = canon_fix_parens(v, canon_map)
        # ⭐ 2026-11-22：标题不再翻成「English（中文）」—— 首次「中文（English）」（`_gloss_first_zh`）
        if new != v:
            _set_path(out, path, new)
    terms = [(zh, (canon_en(zh, canon_map) or en)) for zh, en in collect_terms(out)]
    if not terms:
        if isinstance(state, dict):
            state["terms"] = []     # 显式空表：调用方据此判断纲要要不要自己括注
        return out
    if isinstance(state, dict):
        state["terms"] = terms
        seen = state.setdefault("seen", set())
    else:
        seen = set()

    def _done() -> bool:
        # 英文化模式下每个字段都要走（后面的字段还要把残留的中文换成英文）。
        return not en_first and len(seen) == len(terms)

    def _tidy(text: str) -> str:
        """F15 §3：括注不叠 —— 同一个括注 12 字内出现两次只留前一个（两种括号都认）。"""
        import note_guards
        return note_guards.collapse_dup_gloss(text)

    # ① 页首速览（html 与 md 都渲染它）
    for i, v in enumerate(list(out.get("overview_long") or [])):
        if not isinstance(v, str) or not v:
            continue
        new = _tidy(announce_terms(v, terms, seen, en_first=en_first))
        if new != v:
            out["overview_long"][i] = new
        if _done():
            return _tidy_all(out)
    # ② 其余正文类字段（按 dict 顺序；小节/自测……）
    for path, v in list(_walk_strings(out)):
        if not path or path[0] in ("cover", "checks", "corrections", "overview_long"):
            continue
        if _field_name(path) not in _TERM_FIELDS:
            continue
        if not isinstance(v, str) or not v:
            continue
        new = _tidy(announce_terms(v, terms, seen, en_first=en_first))
        if new != v:
            _set_path(out, path, new)
        if _done():
            break
    return _tidy_all(out)


#: 「课堂纲要」里会被渲染成正文的字段（`_render_outline_section` 的 `_pair_md` / 标题）。
_OUTLINE_TERM_FIELDS = {"zh", "title", "title_zh", "text"}


def announce_terms_in_outline(items: dict, *, state: dict | None = None,
                              canon=None, en_first: bool = False) -> dict:
    """「课堂纲要」也走同一份术语英文化（与 review 共用 `state` 里的 seen）。**返回副本。**

    ⚠️ 3.10.6 P1-1：md 的纲要走 `_render_outline_section`，原来只有 review 过了
       `announce_terms` → HTML 对、md 仍是中文在前。这里补上同一条路径。
    ⚠️ `state` 必须与 `announce_terms_in_review` 用的是同一个 dict；否则同一术语
       会在纲要与讲解里各括注一次。
    ⚠️ 调用方之后必须用 `terms_done=True` 调 `_render_outline_section`，否则它自带的
       `_inline_terms` 会再括一遍（两份实现叠在一起 = 双重括注）。
    ⚠️ 但 `state["terms"]` 为空时（review 没产出术语）本函数原样返回 —— 这时调用方
       **不能**传 `terms_done=True`，否则纲要一个括注都没有。
    """
    out = copy.deepcopy(items or {})
    st = state if isinstance(state, dict) else {}
    terms = list(st.get("terms") or [])
    seen = st.setdefault("seen", set()) if state is not None else set()
    if not terms or not en_first:
        return out
    canon_map = _canon_map(canon)
    import note_guards
    for path, v in list(_walk_strings(out)):
        if not isinstance(v, str) or not v:
            continue
        name = _field_name(path)
        if name not in _OUTLINE_TERM_FIELDS:
            continue
        new = v
        if name in ("title", "title_zh", "heading"):
            new = canon_fix_parens(new, canon_map)
        new = announce_terms(new, terms, seen, en_first=True)
        new = note_guards.collapse_dup_gloss(new)
        if new != v:
            _set_path(out, path, new)
    return out


def term_en_residue(review: dict) -> list:
    """英文化之后**仍然只写中文**的术语 `[(zh, en)]`（只查正文类字段）。**纯函数。**

    用途：把「术语表没盖住正文」这件事变成可数的一条账（调研 2026-11-02：
      约束靠代码，覆盖靠核对 —— 静默漏改正是本仓库反复咬人的那一类失败）。
    不是判据、不进渲染路径；量具 / 测试 / 面板报告用。
    """
    terms = collect_terms(review)
    out = []
    for zh, en in terms:
        if not _englishable(zh, en):
            continue
        bare = 0
        for path, v in _walk_strings(review):
            if _field_name(path) not in _TERM_FIELDS or not isinstance(v, str):
                continue
            for m in re.finditer(re.escape(zh), v):
                before = v[max(0, m.start() - 1):m.start()]
                after = v[m.end():m.end() + 1]
                if before not in ("（", "(") and after not in ("（", ")", "(", "）"):
                    bare += 1
        if bare:
            out.append((zh, en))
    return out


def _tidy_all(review: dict) -> dict:
    """全部正文类字段过一遍括注去重（提前 `_done()` 的那条路也要干净）。**纯函数。**"""
    import note_guards
    for path, v in list(_walk_strings(review)):
        if not path or path[0] in ("cover", "checks", "corrections"):
            continue
        if _field_name(path) not in _TERM_FIELDS or not isinstance(v, str) or not v:
            continue
        new = note_guards.collapse_dup_gloss(v)
        if new != v:
            _set_path(review, path, new)
    return review


# ---------------------------------------------------------------- 复习排程
#: 三个复习档（作者 2026-10-18 拍板：**今晚 / +3 天 / +7 天**，日期从上课那天算）。
#: ⚠️ 每档配的动作是**静态**的（与课程无关）：现在重做例题，三天后做变式+自测，
#:    七天后只看线索问题口头答 —— 不再用早先的 2/7/21 天（那时没有"今晚"这一档，
#:    而作者要的是"下课今晚就有一件事可做"）。
REVIEW_SLOTS = (
    ("今晚", 0, "重做例题 + 补全题"),
    ("+3 天", 3, "变式 + 自测"),
    ("+7 天", 7, "只看线索问题，口头答"),
)


def review_dates(date_str: str, *, offsets=(0, 3, 7)) -> list:
    """间隔复习日期（写进笔记的「复习排程」那一节；不做推送）。

    ⚠️ 间隔取 0/3/7 天（作者 2026-10-18 拍板）：上课当晚重做例题 → +3 天变式+自测 →
       +7 天只看线索问题口头答。刻意**不做**"智能排程" —— 笔记只写日期，
       什么时候看由人定。
    """
    import datetime
    try:
        d0 = datetime.date.fromisoformat(date_str)
    except ValueError:
        return []
    return [(d0 + datetime.timedelta(days=o)).isoformat() for o in offsets]


def schedule_rows(dates: list) -> list:
    """复习日期 + 静态档位 → `[{"label", "date", "task"}]`（md 与 HTML 共用一份口径）。

    ⚠️ 标签按**位置**取（今晚/+3 天/+7 天）—— 日期从上课那天算，位置天然对齐；
       日期算不出来（坏日期）时 `dates=[]`，调用方整段跳过。
    """
    out = []
    for (label, _off, task), d in zip(REVIEW_SLOTS, dates or []):
        out.append({"label": label, "date": str(d), "task": task})
    return out


def anki_rows(review_data: dict, *, course: str = "", date: str = "") -> list:
    """复习层 → Anki CSV 行 `[front, back, tags]`（**本地生成、零 LLM**）。

    ⚠️ 只导出"能当卡片"的东西：术语（英→中）、自测题（问→答）、公式结论。
       调研（`research/d-format.md`）里 Anki 社区对"自动生成的烂卡"评价很差 ——
       所以**不导出**整段讲解，也不假装它是完整的复习计划（笔记 §复习排程 里有说明）。
    """
    tags = " ".join(x for x in ("classlive", course, (date or "").replace("-", "")) if x)
    rows: list = []
    seen: set = set()
    for t in (review_data.get("terms") or []):
        en, zh = t.get("en", ""), t.get("zh", "")
        if not en or not zh or en.lower() in seen:
            continue
        seen.add(en.lower())
        rows.append([en, zh, f"{tags} terminology"])
    heads = {s.get("heading", "") for s in (review_data.get("sections") or [])}
    for q in (review_data.get("qa") or []):
        if not q.get("q") or not q.get("a"):
            continue
        k = q["q"].strip().lower()
        if k in seen:
            continue
        seen.add(k)
        rows.append([q["q"], q["a"], f"{tags} selftest"])
    for c in (review_data.get("checks") or []):
        if c.get("status") == "ok" and c.get("claim"):
            k = c["claim"].strip().lower()
            if k not in seen:
                seen.add(k)
                rows.append([c["claim"], c.get("how", ""), f"{tags} formula"])
    del heads
    return rows


def to_csv(rows: list) -> str:
    """Anki 导入用 CSV（`front,back,tags`，UTF-8 带 BOM —— Excel 打开不乱码）。"""
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for r in rows:
        w.writerow(r)
    return "\ufeff" + buf.getvalue()


def dumps(obj) -> str:
    """调试用（收尾日志/判据里看结构）。"""
    return json.dumps(obj, ensure_ascii=False, indent=1)
