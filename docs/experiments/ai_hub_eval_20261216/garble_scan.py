#!/usr/bin/env python3
"""乱字机器初筛（2026-12-16，总筹派）：给一段中文产出 + 同节转录，列出可疑片段，交人工逐条确认。只读、不调模型。

    python3 docs/experiments/ai_hub_eval_20261216/garble_scan.py selftest      # 拿温度对照的人工标注量召回
    python3 docs/experiments/ai_hub_eval_20261216/garble_scan.py desktop --out <本机 json>   # 桌面 vault 笔记 + sessions 侧文件

规则（任一命中就列出，带前后 12 字）：
  en      3 个字母以上、同节转录里没有的英文词（比 ai-ask.js garbleWords 多查 ≤4 字母的全大写词，如 POS）
  script  阿拉伯 / 韩文 / 西里尔 / 日文假名 / 泰文 等非中英文字
  token   `<｜`、`｜>`、U+FFFD、`____`、`{}`、字母后紧跟多位数字（P259）、汉字中间夹 1–2 个小写字母（zc）
  digit   中文里夹着的 1–2 位孤立数字（前后都是汉字，且后面不是量词 / 单位）
产出里的真课原文只写到 --out（本机），不打印整段。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

EN = re.compile(r"[A-Za-z]{3,}")
SCRIPT = re.compile(r"[؀-ۿݐ-ݿ가-힯ᄀ-ᇿ㄰-㆏Ѐ-ӿ぀-ヿ฀-๿ऀ-ॿ]")
TOKEN = re.compile(r"<｜|｜>|\uFFFD|_{4,}|\{\}|[A-Za-z]\d{2,}\b|(?<=[\u4e00-\u9fff])[a-z]{1,2}(?=[\u4e00-\u9fff])")
UNIT = "年月日号次个岁分秒点元欧美镑亿万千百十章节页题条组人家门%％度倍成届期周天小时"
DIGIT = re.compile(rf"(?<=[一-鿿])\d{{1,2}}(?=[一-鿿])(?![{UNIT}])")
CTX = 12


def vocab(texts) -> set[str]:
    out: set[str] = set()
    for t in texts:
        out.update(w.lower() for w in re.findall(r"[A-Za-z]+", t or ""))
    return out


def zh_prose(text: str) -> str:
    """只留中文正文：按行（JSON 则按字符串值）切，汉字占「汉字 + 拉丁字母」≥ 40% 的才留；去掉 Markdown 链接 / 标签 / HTML。"""
    pieces: list[str] = []
    try:
        def walk(v):
            if isinstance(v, str):
                pieces.append(v)
            elif isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
        for ln in text.splitlines():
            walk(json.loads(ln)) if ln.lstrip().startswith(("{", "[")) else pieces.append(ln)
    except ValueError:
        pieces = text.splitlines()
    keep = []
    for ln in pieces:
        ln = re.sub(r"<[^>]{1,200}>|\[\[[^\]]*\]\]|\[[^\]]*\]\([^)]*\)|`[^`]*`|#\S+|\{[^}]*\}", " ", ln)
        cjk = len(re.findall(r"[\u4e00-\u9fff]", ln))
        lat = len(re.findall(r"[A-Za-z]", ln))
        if cjk and cjk >= 0.4 * (cjk + lat):
            keep.append(ln)
    return "\n".join(keep)


def scan(text: str, words: set[str]) -> list[dict]:
    raw, text = text, zh_prose(text)
    hits = []

    def add(kind, m):
        a, b = m.start(), m.end()
        hits.append({"kind": kind, "at": a, "hit": m.group(0), "ctx": text[max(0, a - CTX):b + CTX]})

    for m in EN.finditer(text):
        w = m.group(0)
        if w.lower() not in words and (w != w.upper() or len(w) <= 4):   # 全大写缩写也查，转录里没有就列出
            add("en", m)
    for m in DIGIT.finditer(text):
        add("digit", m)
    for kind, rx in (("script", SCRIPT), ("token", TOKEN)):    # 特殊 token / 外文字母查原文（zh_prose 会把 <｜box｜> 当标签删掉）
        for m in rx.finditer(raw):
            a, b = m.start(), m.end()
            hits.append({"kind": kind, "at": a, "hit": m.group(0), "ctx": raw[max(0, a - CTX):b + CTX]})
    return hits


def selftest() -> int:
    """温度对照 6 轮：人工标的乱字题 vs 初筛命中的题 → 召回 / 题级误报。"""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts"))
    import ai_hub_eval as m
    gold = {g["id"]: g for g in m.load_golden(m.DATA)}
    tp = fn = fp = 0
    miss = []
    for run in ("tA-1", "tA-2", "tA-3", "tB-1", "tB-2", "tB-3"):
        lab = json.loads((m.DATA / "runs" / f"{run}.garble.json").read_text(encoding="utf-8"))
        rows = {json.loads(x)["id"]: json.loads(x) for x in (m.DATA / "runs" / f"{run}.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()}
        for i, r in rows.items():
            if r.get("error") or not r.get("text"):
                continue
            words = vocab(ln["en"] for ln in m.load_lines(m.DATA, gold[i]["scope"][0]))
            flagged = bool(scan(r["text"], words))
            truth = i in lab
            tp += flagged and truth
            fn += truth and not flagged
            fp += flagged and not truth
            if truth and not flagged:
                miss.append(f"{run}:{i}")
    print(f"乱字题 {tp + fn}：初筛命中 {tp}（召回 {tp / max(1, tp + fn):.0%}），漏 {fn} {miss}；误报题 {fp}")
    return 0


def desktop(out: str) -> int:
    """桌面：vault Lectures/*.md（课后笔记，note 类）+ sessions/*.chapters.jsonl（实时总结 chapter/merge）。按日期分 cc 期（≥12-05）/ 直连期。"""
    vault = pathlib.Path.home() / "Obsidian/SecondBrain/Lectures"
    sess = pathlib.Path.home() / "lecture-live/sessions"
    tr = {}
    for md in sess.glob("*.md"):
        if "." in md.stem:
            continue
        tr[md.stem] = md.read_text(encoding="utf-8", errors="replace")
    rows = []
    for p in sorted(vault.glob("*.md")):
        if p.stem.startswith("_"):
            continue
        day, course = p.stem[:10], p.stem.split("_")[-1]
        src = [t for k, t in tr.items() if k.startswith(day) and k.endswith(course)]
        rows.append({"kind": "note", "file": p.name, "day": day, "course": course, "has_tr": bool(src),
                     "chars": len(re.findall(r"[一-鿿]", p.read_text(encoding="utf-8"))),
                     "hits": scan(p.read_text(encoding="utf-8"), vocab(src))})
    for p in sorted(sess.glob("*.chapters.jsonl")):
        stem = p.name[:-len(".chapters.jsonl")]
        text = "\n".join(json.dumps(json.loads(x), ensure_ascii=False) for x in p.read_text(encoding="utf-8").splitlines() if x.strip())
        rows.append({"kind": "chapter", "file": p.name, "day": stem[:10], "course": stem.split("_")[-1], "has_tr": stem in tr,
                     "chars": len(re.findall(r"[一-鿿]", text)), "hits": scan(text, vocab([tr.get(stem, "")]))})
    pathlib.Path(out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(rows)} 份 → {out}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("desktop"); p.add_argument("--out", required=True)
    a = ap.parse_args()
    sys.exit(selftest() if a.cmd == "selftest" else desktop(a.out))
