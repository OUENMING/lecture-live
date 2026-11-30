"""合盖策略：上课中合盖再打开 → 问一句「还在上课吗？」，不答就下课。**纯逻辑，不碰 AppKit**。

⭐ 2026-11-30 Owen 定（数据：11-23~29 桌面 8 节测试课 8 节都是**合盖结束**的，没人点「下课」）：
   · 睡了 < 90 s（课上误碰、屏幕自己黑了一下）→ 什么都不做，接着上课
   · 睡了 ≥ 90 s → 醒来弹卡「还在上课吗？ 刚才合盖了 X 分钟。」[继续上课] [下课]
   · 卡上 60 s 没人点 → 按「下课」走（正常收尾：存笔记那张卡照旧问、默认存）
   与网页版同一套数（`web/src/routes/class/+page.svelte` 的 backAsk：离开 ≥90 s 问、60 s 自动下课）。
   · 合盖那一刻就**暂停 Soniox**（`StreamASR.pause`：不连、不领 key = 不花钱），睡不到 90 s 醒来直接恢复；
     睡够 90 s 就一直停着等卡上的答案 —— 点「继续上课」才恢复，点「下课」/ 超时一秒都不再连。

为什么不是「合盖就直接下课」：
   · 合盖那一刻程序只剩几秒，生成笔记要几十秒联网 —— 睡前根本做不完，笔记无论如何都要等醒来；
   · 课间合盖去别的教室、实验课合一会儿再打开，这些人要的是「继续」，直接下课就把一节课拆成两份；
   · 醒来时问一句，两种人都对：要继续的点一下，走开的人不用管，60 s 后自己收尾。

为什么不按 dark wake 判：系统半夜短暂醒来（Power Nap）**不发** `NSWorkspaceDidWakeNotification`
（报告里 4 小时只看到一对 sleep / wake，而 Soniox 在中间重连了 6 次 —— 那些是 dark wake）。
所以只认 `system_sleep` → `system_wake` 这一对通知，墙钟相减就是这一觉多长。
"""
from __future__ import annotations

import time

ASK_AFTER_S = 90.0      # 睡这么久以上才问
ANSWER_S = 60.0         # 卡上等这么久没人点 = 下课


class LidWatch:
    """吃 overlay 转来的 `system_sleep` / `system_wake`，睡够久就留一个「待问」。

    `take()` 取走待问的那一觉秒数（取一次就清掉）；连着睡几觉只算最后醒来那一次、从第一次睡下算起。
    """

    def __init__(self, clock=time.time, ask_after_s: float = ASK_AFTER_S):
        self._clock = clock
        self._ask_after = float(ask_after_s)
        self._slept_at: float | None = None
        self._pending: float | None = None

    def note(self, name: str) -> None:
        if name == "system_sleep":
            if self._slept_at is None:          # 连着两次 sleep（中间没 wake）从第一次算
                self._slept_at = self._clock()
        elif name == "system_wake" and self._slept_at is not None:
            away = max(0.0, self._clock() - self._slept_at)
            self._slept_at = None
            if away >= self._ask_after:
                self._pending = away

    def pending(self) -> bool:
        """有没有一觉睡够久、还没问（不取走）。"""
        return self._pending is not None

    def take(self) -> float | None:
        p, self._pending = self._pending, None
        return p


def away_text(s: float) -> str:
    """睡了多久 → 人话。"""
    s = max(0.0, float(s))
    if s < 60:
        return f"{int(s)} 秒"
    m = int(round(s / 60.0))
    if m < 60:
        return f"{m} 分钟"
    h, m = divmod(m, 60)
    return f"{h} 小时" + (f" {m} 分钟" if m else "")


def ask_text(away_s: float) -> str:
    return f"刚才合盖了 {away_text(away_s)}。"  # 卡标题已经是「还在上课吗？」，这里不重复


def hint_text(left_s: float) -> str:
    return f"{max(0, int(round(left_s)))} 秒后自动下课，笔记照常生成"
