"""字幕窗的**默认**设置（设置窗写、开课时 `main` 读一次）。纯文件读写，不碰 AppKit。

⭐ 2026-11-30 设置窗第二批。两项：
   · `on_top`    —— 字幕窗保持在最前（默认开）
   · `translate` —— 开课时的翻译档：`both` 双语（默认）/ `en` 只英·校
⚠️ **课上切的不回写**：菜单「保持在最前」、顶栏档位胶囊只管这一节（作者 10-14 定的规矩：
   忘了自己课上关过什么比每次多点一下更糟）。想改默认值去设置窗。
⚠️ 鼠标穿透**不进来**：开着时字幕窗点不动，开课就穿透 = 用户找不到怎么关（只能菜单栏）。
宽容方向：读不出 / 值不认识 → 一律当默认（看得见、在最前、双语）。
"""
from __future__ import annotations

import json

import paths

#: `diarize` —— 说话人分离（2026-12-02 默认关：嘈杂教室里开着会多出老师没说的附和词）
DEFAULTS = {"on_top": True, "translate": "both", "diarize": False}
TRANSLATE_MODES = ("both", "en")


def read(*, root=None) -> dict:
    out = dict(DEFAULTS)
    try:
        d = json.loads(paths.ui_prefs(root=root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if not isinstance(d, dict):
        return out
    if isinstance(d.get("on_top"), bool):
        out["on_top"] = d["on_top"]
    if d.get("translate") in TRANSLATE_MODES:
        out["translate"] = d["translate"]
    if isinstance(d.get("diarize"), bool):
        out["diarize"] = d["diarize"]
    return out


def write(key: str, value, *, root=None) -> bool:
    """改一项，**返回存没存下来**（设置窗靠它决定开关要不要弹回去）。不认识的键 / 值 → False。"""
    if key in ("on_top", "diarize") and not isinstance(value, bool):
        return False
    if key == "translate" and value not in TRANSLATE_MODES:
        return False
    if key not in DEFAULTS:
        return False
    cur = read(root=root)
    cur[key] = value
    p = paths.ui_prefs(root=root)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
        return True
    except OSError:
        return False
