"""仓库根个人状态文件的测试隔离判据（2026-12-03）。

1. 静态：import 了 overlay / entry_launch / entry_panel 的测试文件，必须在项目模块之前
   `import _rootstate` —— 否则直接跑它就会写真的 `.window` / `.course`。
2. 行为：设了 `CLASSLIVE_INSTALL_STATE_DIR` 后，那几个 import 时求值的常量都落进该目录。
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"
NEEDS = re.compile(r"^\s*(?:import|from)\s+(overlay|entry_launch|entry_panel)\b", re.M)
PROJ = {p.stem for p in ROOT.glob("*.py")}
fails: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("  ✅ " if ok else "  ❌ ") + name + ("" if ok else f"  —— {detail}"))
    if not ok:
        fails.append(name)


# ---- 1. 静态 ----
missing, late = [], []
for f in sorted(TESTS.glob("test_*.py")):
    src = f.read_text(encoding="utf-8")
    if f.name == pathlib.Path(__file__).name or not (NEEDS.search(src) or "Overlay(" in src):
        continue
    lines = src.split("\n")
    k = next((i for i, ln in enumerate(lines) if re.match(r"\s*import _rootstate\b", ln)), None)
    if k is None:
        missing.append(f.name)
        continue
    for ln in lines[:k]:
        m = re.match(r"\s*(?:import|from)\s+(\w+)", ln)
        if m and m.group(1) in PROJ:
            late.append(f"{f.name}: {ln.strip()}")
check("碰悬浮窗 / 开课面板的测试都 import 了 _rootstate", not missing, f"缺：{missing}")
check("_rootstate 在任何项目模块之前 import", not late, f"{late}")

# ---- 2. 行为（子进程：常量是 import 时求值的，必须新进程才看得到）----
with tempfile.TemporaryDirectory() as d:
    code = ("import overlay, entry_launch, entry_panel;"
            "print(overlay.WINDOW_STATE_FILE); print(entry_launch.CFG);"
            "print(entry_launch.TESTMODE_CFG); print(entry_launch.DRAFT_CFG); print(entry_panel.DRAFT_CFG)")
    env = dict(os.environ, CLASSLIVE_INSTALL_STATE_DIR=d)
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    got = [ln for ln in r.stdout.splitlines() if ln.strip()]
    check("设了变量 → 五个常量都落进那个目录",
          r.returncode == 0 and len(got) == 5 and all(pathlib.Path(x).parent == pathlib.Path(d) for x in got),
          f"rc={r.returncode} got={got} err={r.stderr[-300:]}")
    env2 = {k: v for k, v in os.environ.items() if k != "CLASSLIVE_INSTALL_STATE_DIR"}
    r2 = subprocess.run([sys.executable, "-c", "import overlay, entry_launch;print(overlay.WINDOW_STATE_FILE);print(entry_launch.CFG)"],
                        cwd=ROOT, env=env2, capture_output=True, text=True, timeout=120)
    got2 = [ln for ln in r2.stdout.splitlines() if ln.strip()]
    check("没设变量 → 仍是安装目录（生产行为不变）",
          r2.returncode == 0 and got2 == [str(ROOT / ".window"), str(ROOT / ".course")],
          f"rc={r2.returncode} got={got2} err={r2.stderr[-300:]}")

print("=" * 60)
if fails:
    print(f"❌ {len(fails)} 条不通过")
    sys.exit(1)
print("✅ 全部通过")
