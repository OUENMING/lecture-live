"""圣诞开场动画：开课面板上的小卡都关掉之后，全屏毛玻璃 + 一棵圣诞树（约 11.6 s，点任意处 / Esc 跳过）。

⭐ Owen 2026-11-29 定：
  · 只在 2026-11-30 ～ 2026-12-10 播，每天第一次打开面板时播一次（`should_play`）
  · ⭐ Owen 2026-12-02 改：**每个用户最多自动播 2 次**（两个不同的日子），之后只有点 🎄 才播
  · **单独一个进程**播（`player.py`，同一个 Python）：动画出错、卡住、被杀都碰不到面板和录课；
    主进程只负责「该不该播」+ 起进程 + 等它退出
  · 节日过了要下线：删掉这个文件夹、`entry_panel` 里 `_queue_xmas` 和标题行 🎄（`_xmas_replay`）那几行、`paths.xmas_played`

画面本体是 `page/index.html`（原型和设计记录在 `docs/experiments/xmas_intro_20261129/`）。
"""
from __future__ import annotations

import datetime as _dt
import pathlib
import subprocess
import sys

FIRST_DAY = _dt.date(2026, 11, 30)
LAST_DAY = _dt.date(2026, 12, 10)
#: 面板标题行那颗 🎄（点了重播）留到圣诞节过完 —— 自动播只到 12-10，想再看的人自己点。
REPLAY_LAST_DAY = _dt.date(2026, 12, 26)
HERE = pathlib.Path(__file__).resolve().parent
#: 每个用户最多自动播几次（Owen 2026-12-02：「播放一次或者两次之后，除非用户自己再点就不自动播放了」）
AUTO_MAX = 2


def _played_days(flag_text: str | None) -> list[str]:
    """标记文件 = 自动播过的日子，一行一个 ISO 日期（旧版只存一个日期 = 一行，照样读）。"""
    return [x.strip() for x in (flag_text or "").splitlines() if x.strip()]


def should_play(today: _dt.date, last_played: str | None) -> bool:
    """播放窗口内（含首尾两天）、今天还没播过、且总共自动播过不到 `AUTO_MAX` 次。
    `last_played` 是标记文件的全文（没有 = None）。"""
    if not (FIRST_DAY <= today <= LAST_DAY):
        return False
    days = _played_days(last_played)
    return today.isoformat() not in days and len(days) < AUTO_MAX


def replay_ok(today: _dt.date | None = None) -> bool:
    """标题行的 🎄 出不出（Owen 2026-11-30：「点一下就可以再看到这个动画」）。"""
    today = today or _dt.date.today()
    return FIRST_DAY <= today <= REPLAY_LAST_DAY


def _spawn():
    logs = pathlib.Path.home() / "Library" / "Logs" / "ClassLive"
    logs.mkdir(parents=True, exist_ok=True)
    with open(logs / "xmas.log", "a", encoding="utf-8") as err:   # 播放进程的报错落这里，排查用
        return subprocess.Popen([sys.executable, str(HERE / "player.py")],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=err, close_fds=True)


def replay(*, today: _dt.date | None = None):
    """点 🎄：不看「今天播过没有」、也不写标记，直接起播放进程。季节外 / 起不来返回 None。"""
    if not replay_ok(today):
        return None
    try:
        return _spawn()
    except OSError:
        return None


def launch(*, today: _dt.date | None = None, flag: pathlib.Path | None = None):
    """该播就起播放进程并返回 `Popen`，不该播 / 起不来返回 None。

    ⚠️ 标记在**起进程之前**写：播放进程哪怕崩了，今天也不会再弹第二次（宁可少播，不可反复弹）。
    """
    import paths
    today = today or _dt.date.today()
    flag = flag or paths.xmas_played()
    try:
        last = flag.read_text(encoding="utf-8") if flag.exists() else None
    except OSError:
        last = None
    if not should_play(today, last):
        return None
    try:
        flag.parent.mkdir(parents=True, exist_ok=True)
        flag.write_text("\n".join([*_played_days(last), today.isoformat()]), encoding="utf-8")
        return _spawn()
    except OSError:
        return None
