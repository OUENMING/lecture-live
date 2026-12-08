"""P0 评估：比两种签名 —— ① 命中共享池词表，按 idf 降序截前 80（存储口径），idf 加权 Jaccard；
② 不靠词表：本节 1–3 词内容短语按「本节频率 × 在其他节里少见」打分取前 80（tf≥2、去停用词，
权重 = 归一得分，加权 Jaccard）。对每节算「最像的节 / 最像的课」，扫 (T_act, M) 找高档零错且覆盖
最大（平手取 M 大再 T_act 大），T_ask = T_act（中档 = 够强但缺口不足；候选漏的节如实报）。只读语料。"""
import math, re
from collections import Counter
import data

STOP = set(('a an and are as at be been being by for from had has have he her hers his i in is it its '
            'of on one or our ours she so that the their theirs them they this those these to was we '
            'what when where which who will with you your about into over than then there').split())
W = re.compile(r"[a-z0-9']+")
POOL = data.pool_docs()
T = data.tests()
TEXTS = {t['id']: ' '.join(x for _, x in t['lines']).lower() for t in T}
N_P = len(POOL)
_dfp = Counter()
for d in POOL:
    _dfp.update(d['terms'])
IDF = {w: math.log(1 + N_P / c) for w, c in _dfp.items()}
VOCAB = sorted(_dfp)
_rx = {}


def hits(text):
    """text 里命中的池词表术语（词元预筛 + 边界正则，复数 / ing 容忍）。"""
    words = set(W.findall(text))
    out = set()
    for t in VOCAB:
        toks = W.findall(t)
        if not all(x in words or x + 's' in words or x + 'es' in words or x + 'ing' in words for x in toks):
            continue
        r = _rx.setdefault(t, re.compile(r'(?<![a-z0-9])' + re.escape(t) + r'(?:s|es|ing)?(?![a-z0-9])'))
        if r.search(text):
            out.add(t)
    return out


def ngrams(words):
    """内容词游程的 1/2/3-gram：跳停用词 / 纯数字 / <2 字符；1-gram 另要求 ≥3 字符。"""
    out, run = [], []
    for w in words:
        if w in STOP or len(w) < 2 or w.isdigit():
            run = []
            continue
        run.append(w)
        if len(run) >= 3:
            out.append(' '.join(run[-3:]))
        if len(run) >= 2:
            out.append(' '.join(run[-2:]))
        if len(w) >= 3:
            out.append(w)
    return out


_ngl = {t['id']: ngrams(W.findall(TEXTS[t['id']])) for t in T}
NG = {k: set(v) for k, v in _ngl.items()}
N_O = len(T) - 1


def sig_pool(t):
    """命中术语按 idf 降序截前 80（平手按字典序）——对齐「签名 ≤ 80 条」的存储口径。"""
    hit = hits(TEXTS[t['id']])
    top = sorted(hit, key=lambda w: (-IDF[w], w))[:80]
    return {w: IDF[w] for w in top}


def sig_phrases(t):
    cnt = Counter(_ngl[t['id']])
    cands = [(p, tf) for p, tf in cnt.items() if tf >= 2]
    df = {p: sum(1 for o in T if o['id'] != t['id'] and p in NG[o['id']]) for p, _ in cands}
    scored = sorted(((tf * math.log(1 + N_O / (1 + df[p])), p) for p, tf in cands), key=lambda x: (-x[0], x[1]))
    top = scored[:80]
    mx = top[0][0] if top else 1
    return {p: s / mx for s, p in top}


def wjac(a, b):
    inter = set(a) & set(b)
    den = sum(max(a.get(w, 0), b.get(w, 0)) for w in set(a) | set(b))
    return sum(min(a[w], b[w]) for w in inter) / den if den else 0


def run(name, sigs, sim):
    rows = []
    top1_ok = top1_n = 0
    for t in T:
        per, best = {}, (-1, None)
        for u in T:
            if u['id'] == t['id']:
                continue
            s = sim(sigs[t['id']], sigs[u['id']])
            if s > best[0]:
                best = (s, u['course'])
            per[u['course']] = max(per.get(u['course'], 0), s)
        rank = sorted(per.items(), key=lambda x: -x[1])
        has_others = t['course'] in per
        ok = best[1] == t['course']
        top1_n += has_others
        top1_ok += ok and has_others
        rows.append({'id': t['id'][:18], 'who': t['who'], 'course': t['course'], 'has': has_others,
                     'ok': ok, 's1': rank[0][1], 's2': rank[1][1] if len(rank) > 1 else 0, 'top3': [c for c, _ in rank[:3]]})
    print(f"\n== {name}：最像的节同课 {top1_ok}/{top1_n} 可比（共 {len(T)} 节）")
    # 扫 (T_act, M)：高档零错、覆盖最大；平手取 M 大（先稳缺口）再 T_act 大。
    grid = {}
    for ta in range(1, 81):
        for m in range(0, 81):
            TA, M = ta / 100, m / 100
            hi = [r for r in rows if r['s1'] >= TA and r['s1'] - r['s2'] >= M]
            grid[(TA, M)] = (len(hi), sum(1 for r in hi if not r['ok']))
    n_hi, M, TA = max((n, M, TA) for (TA, M), (n, e) in grid.items() if e == 0)
    ms = [m for (ta, m), (n, e) in grid.items() if ta == TA and e == 0]
    tas = [t for (t, m), (n, e) in grid.items() if m == M and e == 0]
    print(f"零错邻域：T_act={TA:.2f} 时 M 可取 [{min(ms):.2f},{max(ms):.2f}]；M={M:.2f} 时 T_act 可取 [{min(tas):.2f},{max(tas):.2f}]")
    # T_ask = T_act：中档 = 够强但缺口不足（不设死区、覆盖最大）；候选前 3 含真课的比例如实报，不硬压零。
    T_ASK = TA
    mid = [r for r in rows if r['s1'] >= T_ASK and not (r['s1'] >= TA and r['s1'] - r['s2'] >= M)]
    n_mid = len(mid)
    miss = [r for r in mid if r['has'] and r['course'] not in r['top3']]
    lo = len(T) - n_hi - n_mid
    print(f"T_act={TA:.2f} M={M:.2f} → 高档 {n_hi} 节（零错）；T_ask={T_ASK:.2f} → 中档 {n_mid} 节"
          f"（候选含真课 {n_mid - len(miss)}，漏 {len(miss)}）；低档 {lo} 节")
    for r in miss:
        print(f"  漏 {r['who'][:1]} {r['id']:18s} {r['course']} top3={','.join(r['top3'])}")
    for r in sorted(rows, key=lambda r: -r['s1']):
        tag = '高' if r['s1'] >= TA and r['s1'] - r['s2'] >= M else '中' if r['s1'] >= T_ASK else '低'
        print(f"  {tag} {r['who'][:1]} {r['id']:18s} {r['course']:9s} s1={r['s1']:.3f} s2={r['s2']:.3f} {'OK' if r['ok'] else 'X '}"
              f" top3={','.join(r['top3'])}")
    return rows, (TA, M, T_ASK)


if __name__ == '__main__':
    rows1, th1 = run('签名① 池词表命中', {t['id']: sig_pool(t) for t in T}, wjac)
    rows2, th2 = run('签名② tf×罕见度短语', {t['id']: sig_phrases(t) for t in T}, wjac)
