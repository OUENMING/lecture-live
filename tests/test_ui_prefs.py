#!/usr/bin/env python3
"""设置窗第二批的判据：`ui_prefs`（字幕窗默认值）+ `entry_launch` 的草稿开关文件 + `main._apply_ui_prefs`。

    ClassLive.app/Contents/MacOS/python tests/test_ui_prefs.py
"""
from __future__ import annotations

import pathlib
import sys
import tempfile
import types

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import entry_launch as EL  # noqa: E402
import ui_prefs as U  # noqa: E402

RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print(("✅ " if ok else "❌ ") + name + (f"  {info}" if info and not ok else ""))


def main() -> int:
    root = pathlib.Path(tempfile.mkdtemp(prefix="cl-uiprefs-"))
    check("没有文件 → 默认（在最前 / 双语）", U.read(root=root) == {"on_top": True, "translate": "both"})
    check("写 on_top=False → 存下来、读得回", U.write("on_top", False, root=root)
          and U.read(root=root)["on_top"] is False)
    check("写 translate=en → 读得回，另一项不被冲掉", U.write("translate", "en", root=root)
          and U.read(root=root) == {"on_top": False, "translate": "en"})
    check("不认识的值 / 键 → 拒绝（返回 False、盘上不变）",
          U.write("translate", "raw", root=root) is False and U.write("through", True, root=root) is False
          and U.write("on_top", "no", root=root) is False
          and U.read(root=root) == {"on_top": False, "translate": "en"})
    (root / "ui-prefs.json").write_text("{坏的", encoding="utf-8")
    check("文件坏了 → 当默认（宽容方向 = 看得见、在最前、双语）", U.read(root=root) == U.DEFAULTS)
    (root / "ui-prefs.json").write_text('{"on_top": 0, "translate": "zh"}', encoding="utf-8")
    check("值类型不对（0 不是 bool、zh 不是可选档）→ 各自回默认", U.read(root=root) == U.DEFAULTS)

    # ── 草稿开关文件（`cl` 只认 auto / off）────────────
    f = root / ".draft-engine"
    check("没有 .draft-engine → 开", EL.read_draft_on(f) is True)
    check("写关 → 文件内容就是 off（cl 的 case 认得）", EL.write_draft_on(False, f) and f.read_text() == "off"
          and EL.read_draft_on(f) is False)
    check("写开 → auto", EL.write_draft_on(True, f) and f.read_text() == "auto" and EL.read_draft_on(f))
    f.write_text("nemotron", encoding="utf-8")
    check("非法值 → 当开（同 cl：不认识 = 不设 = 默认 auto）", EL.read_draft_on(f) is True)
    check("写不进去（目录不存在）→ 返回 False", EL.write_draft_on(False, root / "nope" / "x") is False)
    cl = (pathlib.Path(__file__).resolve().parent.parent / "cl").read_text(encoding="utf-8")
    check("cl 读的就是 .draft-engine、只认 auto|off", ".draft-engine" in cl and "auto|off)" in cl)

    # ── 开课时落位（假 UI）─────────────────────────────
    import main as M
    calls: list = []
    ui = types.SimpleNamespace(set_on_top=lambda on: calls.append(("top", on)),
                               set_trans_mode=lambda m: calls.append(("mode", m)))
    r2 = pathlib.Path(tempfile.mkdtemp(prefix="cl-uiprefs2-"))
    M._apply_ui_prefs(ui, lambda m: calls.append(("cb", m)), root=r2)
    check("默认值 → 一个调用都没有（不动悬浮窗）", calls == [], str(calls))
    U.write("on_top", False, root=r2)
    U.write("translate", "en", root=r2)
    M._apply_ui_prefs(ui, lambda m: calls.append(("cb", m)), root=r2)
    check("不在最前 + 只英 → set_on_top(False) + set_trans_mode('en')（同点了胶囊）",
          calls == [("top", False), ("mode", "en")], str(calls))
    calls.clear()
    M._apply_ui_prefs(types.SimpleNamespace(), lambda m: calls.append(("cb", m)), root=r2)
    check("终端 UI（没胶囊）→ 直接走档位回调", calls == [("cb", "en")], str(calls))

    import overlay as O
    flips: list = []
    fake = types.SimpleNamespace(_on_top=True)
    fake._toggle_on_top = lambda: (flips.append(1), setattr(fake, "_on_top", not fake._on_top))
    O.Overlay.set_on_top(fake, True)
    O.Overlay.set_on_top(fake, False)
    O.Overlay.set_on_top(fake, False)
    check("Overlay.set_on_top 只在值不同时翻一次（走菜单同一条路）", flips == [1] and fake._on_top is False)

    bad = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} 通过")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
