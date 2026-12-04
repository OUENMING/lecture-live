#!/usr/bin/env python3
"""给 gain_soniox_ab.py 的结果打分：WER（对人工字幕）+ 低置信词能不能指出错词。

    python3 docs/experiments/gain_soniox_20261204/gain_soniox_score.py <结果目录>

WER 口径：小写、去标点、连字符拆开、数字不展开（各条件同一口径，只比相对差）。
置信度：一个词的置信 = 组成它的 token 里最低的那个；对齐后标「对 / 替换 / 插入」，
看 conf < 阈值 时抓到多少错词（召回）、标出来的有多少真是错（精度）。
"""
import glob
import json
import os
import re
import sys
from collections import defaultdict

REF = os.path.expanduser("~/.classlive/eval/classroom_sim/mix/ref")


def norm_words(s: str) -> list[str]:
    s = s.lower().replace("-", " ").replace("’", "'")
    s = re.sub(r"[^a-z0-9' ]+", " ", s)
    return [w.strip("'") for w in s.split() if w.strip("'")]


def hyp_words(tokens: list[dict]) -> list[tuple[str, float]]:
    """token 拼成词（Soniox token 以空格开头表示新词），词置信 = 最小 token 置信。"""
    words: list[list] = []
    for t in tokens:
        tx = t.get("text") or ""
        if tx in ("<end>", "<fin>"):
            continue
        c = t.get("c")
        c = 1.0 if c is None else float(c)
        if not words or tx.startswith(" "):
            words.append([tx, c])
        else:
            words[-1][0] += tx
            words[-1][1] = min(words[-1][1], c)
    out = []
    for w, c in words:
        for n in norm_words(w):
            out.append((n, c))
    return out


def align(ref: list[str], hyp: list[str]):
    """编辑距离 + 回溯。回 (S, D, I, 每个 hyp 词的标签 'ok'/'sub'/'ins')。"""
    n, m = len(ref), len(hyp)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        ri = ref[i - 1]
        row, prev = d[i], d[i - 1]
        for j in range(1, m + 1):
            row[j] = min(prev[j - 1] + (ri != hyp[j - 1]), prev[j] + 1, row[j - 1] + 1)
    i, j = n, m
    lab = ["ok"] * m
    S = D = I = 0
    while i > 0 or j > 0:
        if i > 0 and j > 0 and d[i][j] == d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            if ref[i - 1] != hyp[j - 1]:
                S += 1
                lab[j - 1] = "sub"
            i, j = i - 1, j - 1
        elif i > 0 and d[i][j] == d[i - 1][j] + 1:
            D += 1
            i -= 1
        else:
            I += 1
            lab[j - 1] = "ins"
            j -= 1
    return S, D, I, lab


def main() -> None:
    root = sys.argv[1]
    rows = defaultdict(dict)
    conf_pairs = []
    for f in sorted(glob.glob(os.path.join(root, "*.json"))):
        if f.endswith("smoke.json") or f.endswith("summary.json"):
            continue
        r = json.load(open(f))
        name = r["name"]
        run = os.path.basename(f).split(".")[1]
        ref = norm_words(open(os.path.join(REF, name.split("_")[0] + ".txt")).read())
        hw = hyp_words(r["tokens"])
        S, D, I, lab = align(ref, [w for w, _ in hw])
        rows[name][run] = {"wer": (S + D + I) / len(ref), "S": S, "D": D, "I": I,
                           "sent_db": r["sent_peak_db_med"], "clip": r["clipped_blocks"]}
        conf_pairs += [(c, l != "ok") for (_, c), l in zip(hw, lab)]
    runs = ["norm", "norm2", "raw", "fixed"]
    print("| 语料 | " + " | ".join(runs) + " | 送出电平 norm/raw/fixed (dBFS) |")
    print("|---|" + "---|" * (len(runs) + 1))
    tot = defaultdict(list)
    for name, d in rows.items():
        cells = []
        for k in runs:
            if k in d:
                cells.append(f"{d[k]['wer']*100:.1f}%")
                tot[k].append(d[k]["wer"])
            else:
                cells.append("—")
        lv = "/".join(f"{d[k]['sent_db']:.0f}" for k in ("norm", "raw", "fixed") if k in d)
        print(f"| {name} | " + " | ".join(cells) + f" | {lv} |")
    print("| **平均** | " + " | ".join(f"**{sum(v)/len(v)*100:.2f}%**" if v else "—" for v in (tot[k] for k in runs)) + " | |")
    if conf_pairs:
        nerr = sum(e for _, e in conf_pairs)
        print(f"\n置信度（{len(conf_pairs)} 个识别词，其中错词 {nerr} 个 = {nerr/len(conf_pairs)*100:.1f}%）：")
        print("| 阈值 | 标出词占比 | 精度（标出的里真错） | 召回（错词被标出） |")
        print("|---|---|---|---|")
        for th in (0.5, 0.7, 0.8, 0.9, 0.95):
            flag = [(c < th, e) for c, e in conf_pairs]
            tp = sum(1 for f, e in flag if f and e)
            fl = sum(1 for f, _ in flag if f)
            print(f"| {th} | {fl/len(flag)*100:.1f}% | {tp/max(fl,1)*100:.0f}% | {tp/max(nerr,1)*100:.0f}% |")


if __name__ == "__main__":
    main()
