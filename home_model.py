"""首页（开课面板）的数据层 —— **纯函数**：上次上过 / 今天全从入参来。

出 `HomeModel`：一组**顺序固定**的课程格子 + `first_run`。本模块不 import AppKit / objc、
不读盘、不写任何状态 —— 判据可以单测。

⚠️「最可能那门」= 最近一次真上过课的那门（`entry_panel.last_course_of`，由调用方传进来）。
   2026-12-12 起没有课表（ICS 导入已删，Owen 定），所以只剩这一条**弱证据**：
   只在那一格标 `mark="last"`，**不许**重排格子。
"""

from __future__ import annotations

import dataclasses
import datetime


@dataclasses.dataclass(frozen=True)
class Tile:
    """一个课程格子。**顺序 = 入参 `rows` 的顺序** —— 永不因为猜测而重排。"""
    code: str
    title: str
    key: int | None        # 数字键：前 9 个是 1..9，之后 None（面板只画到 9）
    meta: str | None       # `"14 份课件 · 92 术语"`；两者都 0 → None
    last_text: str | None  # `"今天"` / `"昨天"` / `"6 天前"` / `"上周"` / `"3 周前"` / `"9月25日"`
    mark: str | None       # "last" / None —— 只有上次那门那一格亮


@dataclasses.dataclass(frozen=True)
class HomeModel:
    tiles: list
    first_run: bool


# ------------------------------------------------------------------ 主入口

def build(rows, today: datetime.date, *, last_used=None) -> HomeModel:
    """首页要显示的一切。**纯函数** —— 一次入参一个结果，不读盘、不写状态。

    `rows`     —— `courses.Readiness` 列表，**顺序原样保留**（`tiles` 同序，key 按位置）。
    `today`    —— 今天（本地），算「N 天前」用。
    `last_used`—— 最近一次真上过课的那门（`entry_panel.last_course_of`）。
    """
    rows = list(rows or ())
    tiles = []
    for i, r in enumerate(rows):
        code = str(getattr(r, "course", "") or "")
        tiles.append(Tile(
            code=code,
            title=getattr(r, "title", None) or code,
            key=i + 1 if i < 9 else None,
            meta=_meta(r),
            last_text=_last_text(getattr(r, "last_session", None), today),
            mark="last" if (last_used and code == str(last_used)) else None,
        ))
    return HomeModel(tiles=tiles, first_run=_first_run(rows))


# ------------------------------------------------------------------ 内部

def _num(v, unit: str) -> str:
    """计数 + 单位；`None`（读不出）画 `—`，**不是 0** —— `courses.py` 模块头第 3 条。

    ⚠️ **与 `entry_panel._num` 逐字同口径**（本模块不 import 它，是因为那个 import
       会拖进 AppKit）。`tests/test_home_model.py` 拿两边比对钉着，改一处必须改两处。
    """
    return f"{v} {unit}" if v is not None else f"— {unit}"


def _meta(r) -> str | None:
    """格子第二行。**两个数都是 0 → 不显示**（别跟用户说「0 份课件 · 0 条术语」）。

    ⚠️ 「未知」（`None`）与「零」的区别照旧：未知画 `—`，零照实画 `0`。
    """
    m = getattr(r, "materials", None)
    t = getattr(r, "terms", None)
    if m == 0 and t == 0:
        return None
    return f"{_num(m, '份课件')} · {_num(t, '条术语')}"


def _last_text(d, today) -> str | None:
    """上次上课 → 人话。`0/1/2–6/7–13/14–55/56+` 天分别是
    `今天` / `昨天` / `N 天前` / `上周` / `N 周前` / `M月D日`。

    ⚠️ 形状不对原样返回（同 `entry_panel._short_date` 的容错法），不抛。
    ⚠️ 未来的日期（时钟歪了）也按 `M月D日`，**不**报「-3 天前」。
    """
    if not d:
        return None
    try:
        y, m, dd = str(d).split("-")
        last = datetime.date(int(y), int(m), int(dd))
    except (ValueError, AttributeError):
        return str(d)
    n = (today - last).days
    if n < 0:
        return f"{last.month}月{last.day}日"
    if n == 0:
        return "今天"
    if n == 1:
        return "昨天"
    if n < 7:
        return f"{n} 天前"
    if n < 14:
        return "上周"
    if n < 56:
        return f"{n // 7} 周前"
    return f"{last.month}月{last.day}日"


def _first_run(rows) -> bool:
    """全新用户：**一门课的课件、术语、上课记录都没有**（`None` = 读不出，不算「有」）。

    ⚠️ `rows` 为空也算（面板上什么都没有 = 得给引导，不是给一片空白）。
    """
    for r in rows:
        if getattr(r, "materials", 0) or getattr(r, "terms", 0):
            return False
        if getattr(r, "last_session", None):
            return False
    return True
