"""测试隔离：仓库根的个人状态文件（`.window` / `.course` / `.test-mode` / `.draft-engine`）改落临时目录。

用法：测试文件里**在 import 任何项目模块之前** `import _rootstate  # noqa: F401`
（`python tests/test_x.py` 直接跑时 `tests/` 就在 `sys.path` 上）。

为什么要有它（2026-12-03 实测）：24 个测试文件真的构造 `Overlay()`，收尾 `_save_window_state`
写**真** `.window`（作者拖好的字幕窗尺寸被覆盖）；`test_entry_panel` 写**真** `.course` 再还原。
这几份文件被 `.gitignore` 挡着，`git status` 看不见，`check.py` 的写端判据原来也不盯。

⚠️ 那几个路径是**import 时求值**的模块常量（`overlay.WINDOW_STATE_FILE`、`entry_launch.CFG`…），
   所以只能靠「import 之前设环境变量」，事后改常量来不及（别的模块可能已经拿走了引用）。
⚠️ `scripts/check.py` 也给每个测试子进程设同一个变量；本模块管的是**直接跑单个测试**那条路。
   已经设了（check.py 设的）就不覆盖。
⚠️ 新测试只要 import 了 overlay / entry_launch / entry_panel 而没 import 本模块，
   `tests/test_rootstate_isolation.py` 会红。
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile

ENV = "CLASSLIVE_INSTALL_STATE_DIR"       # 与 `paths.INSTALL_STATE_ENV` 同名（不 import paths：要在它之前生效）

if not os.environ.get(ENV, "").strip():
    DIR = tempfile.mkdtemp(prefix="cl-rootstate-")
    os.environ[ENV] = DIR
    atexit.register(shutil.rmtree, DIR, True)
else:
    DIR = os.environ[ENV]
