#!/usr/bin/env python3
"""`settings_panel.rows` / `height` 的判据（纯函数那半；窗口长相靠拍图）。

    ClassLive.app/Contents/MacOS/python tests/test_settings_panel.py
"""
from __future__ import annotations

import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import _rootstate  # noqa: E402,F401  仓库根个人状态文件改落临时目录（必须在项目模块之前）
import settings_panel as sp  # noqa: E402

RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    RESULTS.append((name, bool(ok)))
    print(("✅ " if ok else "❌ ") + name)


BASE = dict(vault=None, engine_text="x", engine_ok=True, models_text="已就绪", models_action="",
            cloud_on=True, cloud_locked=False, cloud_tip="tip", test_on=False, has_tour=True)


def row(groups, key):
    return next(r for g in groups for r in g["rows"] if r["key"] == key)


def main() -> int:
    g = sp.rows(**BASE)
    keys = [r["key"] for grp in g for r in grp["rows"]]
    check("五项 + 功能介绍都在、各一次", sorted(keys) == sorted(["vault", "engine", "cloud", "models", "test", "tour"]))
    check("没设笔记库：说明里写会落到哪", "~/.classlive/vault" in row(g, "vault")["note"])
    home = os.path.expanduser("~")
    check("笔记库路径把家目录缩成 ~", row(sp.rows(**{**BASE, "vault": home + "/V"}), "vault")["note"] == "~/V")
    locked = row(sp.rows(**{**BASE, "cloud_locked": True}), "cloud")
    check("环境变量锁住云端：开关显示关、点不动、说明写原因",
          locked["on"] is False and locked["enabled"] is False and "CLASSLIVE_CLOUD_ASR" in locked["note"])
    check("模型齐了：没有按钮", row(g, "models")["control"] == "none")
    m = row(sp.rows(**{**BASE, "models_action": "下载"}), "models")
    check("模型缺：按钮字 = 传进来的动作", m["control"] == "button" and m["label"] == "下载" and m["enabled"])
    check("没配 key：按钮是「填写…」", row(sp.rows(**{**BASE, "engine_ok": False}), "engine")["label"] == "填写…")
    check("测试模式说明写清会录音上传", "录" in row(g, "test")["note"] and "上传" in row(g, "test")["note"])
    check("没有介绍卡时不出那一行", "tour" not in [r["key"] for grp in sp.rows(**{**BASE, "has_tour": False}) for r in grp["rows"]])
    _adv = sp.rows(**{**BASE, "test_on": None, "has_tour": False})
    check("test_on=None 且没有介绍卡：测试模式不出、空的「高级」组也不出",
          "test" not in [r["key"] for grp in _adv for r in grp["rows"]]
          and all(grp["rows"] for grp in _adv) and "高级" not in [grp["title"] for grp in _adv])
    g2 = sp.rows(**{**BASE, "draft_on": False, "on_top": True, "show_zh": False})
    check("第二批：传了值才出那三行，字幕窗自成一组",
          row(g2, "draft")["on"] is False and row(g2, "on_top")["on"] is True
          and row(g2, "show_zh")["on"] is False and "字幕窗" in [x["title"] for x in g2]
          and "字幕窗" not in [x["title"] for x in g])
    check("模型没装：草稿开关照样能拨，说明写清现在不起作用",
          (lambda r: r["enabled"] and "还没装" in r["note"])(row(sp.rows(**{**BASE, "draft_on": True, "draft_ready": False}), "draft")))
    check("鼠标穿透不进设置窗（开课就穿透 = 点不动）",
          all("穿透" not in r["title"] for x in g2 for r in x["rows"]))
    h3 = sp.height(g)
    h2 = sp.height(sp.rows(**{**BASE, "has_tour": False}))
    check("高度跟行数走：少一行矮一行高", abs((h3 - h2) - sp.ROW_H) < 1e-6)

    gd = sp.rows(**{**BASE, "diarize": False})
    dr = [r for x in gd for r in x["rows"] if r["key"] == "diarize"]
    check("区分说话人：给了才出、开关、默认关、带悬停说明（2026-12-02）",
          len(dr) == 1 and dr[0]["control"] == "switch" and dr[0]["on"] is False
          and "随机生成" in dr[0]["tip"] and "diarize" not in [r["key"] for x in sp.rows(**BASE) for r in x["rows"]])

    bad = [n for n, ok in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} 通过")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
