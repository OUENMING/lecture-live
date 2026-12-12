#!/usr/bin/env python3
"""首页数据层（`home_model`）：**纯函数那半**的判据。

    ClassLive.app/Contents/MacOS/python tests/test_home_model.py

## 钉住的是什么

1. ⭐ **顺序永不重排** —— 猜中的那门在第 6 位就还在第 6 位。数字键 1–9 与格子的
   对应关系是**空间记忆**，一旦按猜测重排，`1` 一会儿是这门一会儿是那门。
2. ⭐ **「上次那门」只标那一格**（`mark="last"`）；没上过就谁都不标。
3. **`0 份课件 · 0 条术语` 不许出现**（`meta` 为 None）；而「未知」（`None`）要画 `—`
   —— 两者混了就是跟用户谎称「这门课一个词都没有」。
4. `last_text` 的**边界**（0 / 1 / 6 / 7 / 13 / 14 / 55 / 56 天）逐个钉住。

⚠️ 本文件**不读盘、不写盘**（`home_model` 是纯函数，`rows` / 日期全在内存里造）。
⚠️ 第一节先钉住「只 import `home_model` 不会加载 AppKit」。
"""
from __future__ import annotations

import datetime
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import courses                                                     # noqa: E402
import home_model as H                                             # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'✅' if ok else '❌'} {name}" + (f"  {detail}" if detail else ""))


def R(course="ECON10740", title="Exploring Economics", terms=36, materials=3,
      auto=0, last="2026-09-22"):
    return courses.Readiness(course, title, terms, materials, auto, last)


#: 全部判据的「今天」。
TODAY = datetime.date(2026, 10, 20)


def _tile(m, code):
    for t in m.tiles:
        if t.code == code:
            return t
    return None


def main() -> int:
    # ───────────────────────────────────────────────────── ① 模块边界
    print("\n--- ① `home_model` 自己不许把 AppKit 拖进来 ---")
    import subprocess
    code = ("import sys; sys.path.insert(0, %r); import home_model; "
            "print('AppKit' in sys.modules)" % str(HERE))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    check("⭐ 只 import `home_model` → **不**加载 AppKit（纯数据层能单独跑）",
          out.stdout.strip() == "False", (out.stdout.strip() or out.stderr.strip()[-120:]))

    # ───────────────────────────────────────────── ② 上次那门 / 无证据
    print("\n--- ② 「上次那门」只标那一格 ---")
    m = H.build([R(course="AA10010", last="2026-10-19")], TODAY, last_used="AA10010")
    check("⭐ 上次上过的那门 → mark=last",
          _tile(m, "AA10010") is not None and _tile(m, "AA10010").mark == "last",
          str(_tile(m, "AA10010")))
    m = H.build([R(course="AA10010", last=None)], TODAY)
    check("无证据（没上过）→ 格子 mark None", _tile(m, "AA10010").mark is None,
          str(_tile(m, "AA10010").mark))

    # ────────────────────────────────── ③ 顺序：猜中的那门**不往前挪**
    print("\n--- ③ 顺序固定（空间记忆 / 数字键）---")
    _rows6 = [R(course=f"CC1000{i}", last=None) for i in range(1, 7)]
    m = H.build(_rows6, TODAY, last_used="CC10006")              # 第 6 位那门是上次那门
    check("⭐⭐ 猜中的课在第 6 位 → **仍在第 6 位**（1..6 原样）",
          [t.code for t in m.tiles]
          == [f"CC1000{i}" for i in range(1, 7)],
          str([t.code for t in m.tiles]))
    check("⭐ 而且被猜中的确实是第 6 位那门（`CC10006`），它的 key 还是 6",
          _tile(m, "CC10006").mark == "last"
          and _tile(m, "CC10006").key == 6, str(_tile(m, "CC10006")))
    check("① 第 1 位那门的 key 仍是 1（没被换走）", m.tiles[0].key == 1)

    _rows11 = [R(course=f"DD{10000 + i}", last=None) for i in range(11)]
    m = H.build(_rows11, TODAY)
    check("⭐ key 只到 9：前 9 个是 1..9，第 10 个起 None",
          [t.key for t in m.tiles]
          == [1, 2, 3, 4, 5, 6, 7, 8, 9, None, None],
          str([t.key for t in m.tiles]))

    # ─────────────────────────────────────────────── ④ meta
    print("\n--- ④ meta：0 不说废话、未知画「—」---")
    m = H.build([R(course="AA10010", materials=14, terms=92)], TODAY)
    check("有课件/术语 → 「14 份课件 · 92 条术语」",
          _tile(m, "AA10010").meta == "14 份课件 · 92 条术语",
          str(_tile(m, "AA10010").meta))
    _m0 = H.build([R(course="AA10010", materials=0, terms=0)], TODAY)
    check("⭐⭐ 两个都是 0 → meta **None**（不许显示「0 份课件 · 0 条术语」）",
          _tile(_m0, "AA10010").meta is None, repr(_tile(_m0, "AA10010").meta))
    check("⚠️ 判据形状：同一条路只换 0 / 14 → 输出不同（不是恒 None 的假测试）",
          _tile(m, "AA10010").meta != _tile(_m0, "AA10010").meta)
    _mu = H.build([R(course="AA10010", materials=None, terms=5)], TODAY)
    check("⭐ 未知（None）→ 「— 份课件 · 5 条术语」，**不是 0**",
          _tile(_mu, "AA10010").meta == "— 份课件 · 5 条术语",
          str(_tile(_mu, "AA10010").meta))
    _mt = H.build([R(course="AA10010", materials=2, terms=None)], TODAY)
    check("另一头未知也一样（术语读不出 → 「— 条术语」）",
          _tile(_mt, "AA10010").meta == "2 份课件 · — 条术语",
          str(_tile(_mt, "AA10010").meta))
    check("⚠️ 未知 ≠ 零：None 那一支带「—」，0 那一支带「0」",
          _tile(_mu, "AA10010").meta != "0 份课件 · 5 条术语")

    # ───────────────────────────────────────────── ⑥ last_text 边界
    print("\n--- ⑥ last_text 的各道边界（今天 = 2026-10-20）---")
    _cases = [
        (0, "今天", "2026-10-20"),
        (1, "昨天", "2026-10-19"),
        (6, "6 天前", "2026-10-14"),
        (7, "上周", "2026-10-13"),
        (13, "上周", "2026-10-07"),
        (14, "2 周前", "2026-10-06"),
        (55, "7 周前", "2026-08-26"),
        (56, "8月25日", "2026-08-25"),
    ]
    for _days, _want, _iso in _cases:
        got = _tile(H.build([R(course="AA10010", last=_iso)], TODAY),
                    "AA10010").last_text
        check(f"上次 {_days} 天前 → 「{_want}」", got == _want, f"给的是 {got!r}")
    check("从没上过 → last_text None",
          _tile(H.build([R(course="AA10010", last=None)], TODAY),
                "AA10010").last_text is None)
    check("日期形状坏掉 → 原样返回、不抛",
          _tile(H.build([R(course="AA10010", last="坏日期")], TODAY),
                "AA10010").last_text == "坏日期",
          str(_tile(H.build([R(course="AA10010", last="坏日期")], TODAY),
                    "AA10010").last_text))

    # ───────────────────────────────────────────── ⑦ first_run
    print("\n--- ⑦ first_run ---")
    _fr = [R(course="AA10010", terms=0, materials=0, last=None),
           R(course="BB20020", terms=0, materials=0, last=None)]
    check("⭐ 全 0 + 一节都没上过 → first_run=True",
          H.build(_fr, TODAY).first_run is True)
    check("空 rows 也算全新用户（不能是一片空白）",
          H.build([], TODAY).first_run is True)
    check("有一份课件 → first_run=False",
          H.build([*_fr, R(course="CC30030", terms=0, materials=1, last=None)],
                  TODAY).first_run is False)
    check("有一条术语 → first_run=False",
          H.build([*_fr, R(course="CC30030", terms=1, materials=0, last=None)],
                  TODAY).first_run is False)
    check("上过一次课 → first_run=False",
          H.build([R(course="AA10010", terms=0, materials=0, last="2026-10-19")],
                  TODAY).first_run is False)

    bad = [n for n, ok, _ in RESULTS if not ok]
    print(f"{len(RESULTS) - len(bad)}/{len(RESULTS)} 通过")
    for n in bad:
        print(f"  ❌ {n}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
