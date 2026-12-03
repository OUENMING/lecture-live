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
import _rootstate  # noqa: E402,F401  仓库根个人状态文件改落临时目录（必须在项目模块之前）
import entry_launch as EL  # noqa: E402
import ui_prefs as U  # noqa: E402

RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool, info: str = "") -> None:
    RESULTS.append((name, bool(ok)))
    print(("✅ " if ok else "❌ ") + name + (f"  {info}" if info and not ok else ""))


def main() -> int:
    root = pathlib.Path(tempfile.mkdtemp(prefix="cl-uiprefs-"))
    check("没有文件 → 默认（在最前 / 双语）", U.read(root=root) == {"on_top": True, "translate": "both", "diarize": False})
    check("写 on_top=False → 存下来、读得回", U.write("on_top", False, root=root)
          and U.read(root=root)["on_top"] is False)
    check("写 translate=en → 读得回，另一项不被冲掉", U.write("translate", "en", root=root)
          and U.read(root=root) == {"on_top": False, "translate": "en", "diarize": False})
    check("不认识的值 / 键 → 拒绝（返回 False、盘上不变）",
          U.write("translate", "raw", root=root) is False and U.write("through", True, root=root) is False
          and U.write("on_top", "no", root=root) is False
          and U.read(root=root) == {"on_top": False, "translate": "en", "diarize": False})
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

    # ⭐ 2026-12-02 说话人分离：默认关、存得下、类型不对不收；main 开课读它
    r3 = pathlib.Path(tempfile.mkdtemp(prefix="cl-diar-"))
    check("说话人分离默认关", U.read(root=r3)["diarize"] is False and M._diarize_default(root=r3) is False)
    check("写 diarize=True → 读得回，main 开课按它开", U.write("diarize", True, root=r3)
          and U.read(root=r3)["diarize"] is True and M._diarize_default(root=r3) is True)
    check("diarize 只收 bool", U.write("diarize", 1, root=r3) is False and U.read(root=r3)["diarize"] is True)

    # 菜单「区分说话人」：绑定前点不动（没 action）；绑定后点一下 = 调 set_diarize(相反值) + 勾跟着变
    class _MI:
        def __init__(self):
            self.st, self.act = 0, None
        def state(self):
            return self.st
        def setState_(self, v):
            self.st = v
        def setAction_(self, a):
            self.act = a
    mi, sent = _MI(), []
    fo = types.SimpleNamespace(_mi_diar=mi, _note=lambda n: None)
    O.Overlay._toggle_diarize(fo)
    check("菜单「区分说话人」绑定前点了不调任何东西", sent == [] and mi.act is None)
    O.Overlay.bind_diarize(fo, lambda on: sent.append(on), False)
    O.Overlay._toggle_diarize(fo)
    O.Overlay._toggle_diarize(fo)
    check("绑定后点两下 = 开 → 关，勾跟着走", mi.act == "clicked:" and sent == [True, False] and mi.st == 0)

    bad = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} 通过")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
