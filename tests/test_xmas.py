#!/usr/bin/env python3
"""圣诞开场动画的判据：播放窗口、每天一次、标记先写再起进程、页面和图片跟着代码走。

    ClassLive.app/Contents/MacOS/python tests/test_xmas.py

⚠️ 不起真进程（`subprocess.Popen` 换成桩）；标记文件写在 TemporaryDirectory 里。
"""
from __future__ import annotations

import datetime as dt
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import xmas  # noqa: E402

RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    RESULTS.append((name, bool(ok)))
    print(("✅ " if ok else "❌ ") + name)


def main() -> int:
    D = dt.date
    check("窗口首日 11-30 播", xmas.should_play(D(2026, 11, 30), None))
    check("窗口末日 12-10 播", xmas.should_play(D(2026, 12, 10), None))
    check("11-29 不播", not xmas.should_play(D(2026, 11, 29), None))
    check("12-11 不播", not xmas.should_play(D(2026, 12, 11), None))
    check("今天播过（带换行）不再播", not xmas.should_play(D(2026, 12, 3), "2026-12-03\n"))
    check("昨天播过今天照播", xmas.should_play(D(2026, 12, 3), "2026-12-02"))
    check("已自动播过 2 次 → 不再自动播", not xmas.should_play(D(2026, 12, 5), "2026-11-30\n2026-12-02"))
    check("🎄 重播按钮：11-30 ~ 12-26 出现", xmas.replay_ok(D(2026, 11, 30)) and xmas.replay_ok(D(2026, 12, 26)))
    check("🎄 重播按钮：11-29 / 12-27 不出现", not xmas.replay_ok(D(2026, 11, 29)) and not xmas.replay_ok(D(2026, 12, 27)))
    check("🎄 季节外点了也不起进程", xmas.replay(today=D(2027, 1, 5)) is None)

    calls: list = []
    real = subprocess.Popen
    subprocess.Popen = lambda *a, **k: calls.append(a) or "proc"   # type: ignore[assignment]
    try:
        with tempfile.TemporaryDirectory() as td:
            tmp = pathlib.Path(td)
            flag = tmp / "xmas-played"
            check("该播 → 起进程", xmas.launch(today=D(2026, 12, 1), flag=flag) == "proc")
            check("标记写成当天", flag.read_text() == "2026-12-01")
            check("同一天第二次不起",
                  xmas.launch(today=D(2026, 12, 1), flag=flag) is None and len(calls) == 1)
            check("第二天再播一次，标记记两天",
                  xmas.launch(today=D(2026, 12, 2), flag=flag) == "proc" and flag.read_text() == "2026-12-01\n2026-12-02")
            check("满 2 次后第三天不起",
                  xmas.launch(today=D(2026, 12, 3), flag=flag) is None and len(calls) == 2)
            check("窗口外不起",
                  xmas.launch(today=D(2026, 12, 20), flag=tmp / "x") is None and len(calls) == 2)
    finally:
        subprocess.Popen = real                                    # type: ignore[assignment]

    page = xmas.HERE / "page"
    check("player.py 在", (xmas.HERE / "player.py").is_file())
    check("page/index.html 在", (page / "index.html").is_file())
    # 猫图不进 git（作者本机 .git/info/exclude 排除了 assets/）：干净检出里没有这个目录就跳过，有目录就要五张齐
    if (page / "assets").is_dir():
        check("五张猫图都在", all((page / "assets" / f"cat_{k}.png").is_file()
                                for k in ("body", "tail", "ear", "lidL", "lidR")))
    else:
        print("  ⚪ 跳过：page/assets/ 不在（猫图不进仓库）")
    html = (page / "index.html").read_text(encoding="utf-8")
    check("页面会通知软件 start / fadeout / end",
          all(f'notify("{m}")' in html for m in ("start", "fadeout", "end")))
    check("页面给原生留了跳过入口 clSkip", "window.clSkip" in html)

    bad = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} 通过")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
