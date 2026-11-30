"""桌面 `semantic_seal.py` 的纯函数切片，**由 `web/scripts/sync-core.py` 按名字生成，勿手改**。

只取阈值常量与两个挑切点的纯函数（`choose_cut` / `cap_cut`）；`SemanticSealer`（守护线程）与
`llm_decide`（httpx 调模型）没带进来 —— 网页版的那一步在 `rt.py` 的 `RealtimeCore._seal_cap()`，
2026-11-30 起先只走「到 `CAP_WORDS` 词硬切」那条（不调模型、不用改服务端提示词白名单）。
为什么网页也要：网页核心只在句末标点 / 换人时封口，Soniox 标点崩塌时草稿会无限长
（11-24 网页实测一句 1494 字）；`max_endpoint_delay_ms` 只让 token 更快变 final，**不封口**。
"""
from __future__ import annotations

import re
from typing import Callable, Protocol, Sequence

#: 未封口词数达到它、且其中没有任何标点才介入。健康课里只有 ≤1.2% 的句子会撞上它（ECS170 498 句、
#: 10-26 89 句，25 词内无标点的句子占比）。
GATE_WORDS = 25
#: 刚语意封过口（`LATCH_S` 内）→ 说明正处在崩塌里，门槛降到它：不然每段都要再等 25 词。
LATCH_GATE_WORDS = 10
LATCH_S = 30.0
#: 封口位置之后至少还留这么多词：句子末尾的几个词在 non-final 里最容易被改。
LOOKAHEAD = 3
#: 一句至少这么多词（再短的碎句翻译没意义）。
MIN_WORDS = 5
#: 最后手段：未封口词数到这儿还没等到模型给出合适的位置，就硬切。≈ 健康课句长 p99（30–39 词）。
CAP_WORDS = 40
#: 有标点也介入的词数（逗号一路写下去、句号迟迟不来）。
HARD_WORDS = 60
#: 两次决策最小间隔（秒）。模型一次约 1 s。
STEP_S = 2.0
#: 喂给模型的最近词数。
WINDOW_WORDS = 50

_PUNCT = re.compile(r"[,.;:?!]")
#: 不该是一句话最后一个词的词（句子停在这儿几乎一定是切错了）。`so` / `okay` / `right` 不在里面：
#: `so` 另有规则（归下一句），`okay` / `right` 常是句尾口头语。
NOT_END = frozenset("""the a an of to in on at for with and or but that which is are was were be by from as than
this these those its their our your my his her if when because while what how who where between into about
we you it i they not can will would could should have has do does""".split())

def choose_cut(words: Sequence[str], ends: Sequence[int], *,
               lookahead: int = LOOKAHEAD, min_words: int = MIN_WORDS) -> int | None:
    """从模型给的「句末词下标」里挑一个封口位置（`words` 里的下标），挑不出返回 `None`。

    纯函数。规则：只看 `[min_words-1, len-1-lookahead]` 内的；取最靠后的；`so` 归下一句（往前挪一个词）；
    停在 `NOT_END` 词上的这个候选作废，换更靠前的一个。
    """
    hi = len(words) - 1 - lookahead
    cands = sorted({int(i) for i in ends if isinstance(i, int) and min_words - 1 <= i <= hi}, reverse=True)
    for i in cands:
        if words[i].lower() == "so" and i - 1 >= min_words - 1:
            i -= 1
        if words[i].lower() in NOT_END:
            continue
        return i
    return None


def cap_cut(words: Sequence[str], *, lookahead: int = LOOKAHEAD, min_words: int = MIN_WORDS) -> int | None:
    """最后手段的切点：从 `len-1-lookahead` 往前找第一个不是 `NOT_END` 的词（最多退 8 个词）。"""
    i = len(words) - 1 - lookahead
    for j in range(i, max(min_words - 2, i - 9), -1):
        if words[j].lower() not in NOT_END:
            return j
    return i if i >= min_words - 1 else None
