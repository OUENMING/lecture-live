"""把一臂的终版章节摊开成「总结句 ↔ 它引用的原句」，供人工逐条核对（与原文不符 / 张冠李戴 / 编造）。

用法：python3 dump_review.py <会话.md> <chapters.json> [--start-min 15 --minutes 15]
"""
import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
from summary_replay import load_items  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("md")
    ap.add_argument("chapters")
    ap.add_argument("--start-min", type=float, default=15)
    ap.add_argument("--minutes", type=float, default=15)
    a = ap.parse_args()
    items = {gid: en for gid, _h, en, _zh, _r in load_items(pathlib.Path(a.md), a.minutes, a.start_min)}
    chs = json.loads(pathlib.Path(a.chapters).read_text(encoding="utf-8"))
    n = chars = 0
    for c in chs:
        print(f"\n## 章 {c['id']} {c.get('status')} {c.get('title_zh')} [{c.get('lo')}–{c.get('hi')}]")
        for i, s in enumerate(c.get("sentences") or []):
            n += 1
            chars += len(s.get("zh") or "")
            print(f"  S{c['id']}.{i} ZH: {s.get('zh')}")
            print(f"        EN: {s.get('en')}")
            for g in s.get("src") or []:
                print(f"        [{g}] {items.get(g, '?')}")
    print(f"\n总结句 {n} · 中文 {chars} 字")


if __name__ == "__main__":
    main()
