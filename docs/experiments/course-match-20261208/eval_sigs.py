"""P0 评估（留一口径）：测第 t 节时，池里去掉 t 自己那份术语——池含被测节自己的术语等于看了答案。
两种池都报：含 / 不含五门课术语表（后者 = 网页用户现状，门槛按它定数）。
签名 = 命中池词表的术语按留一 idf 降序截前 80；相似度 = idf 加权 Jaccard；
每门课得分 = 与该课各节相似度的最大值。输出：最像同课 / 前 3 候选含真课 /
T_ASK 权衡表（存候选的覆盖 vs 前 3 含真课）/ 只猜一门的 (T_GUESS, M_GUESS) 猜中率扫描。
只读语料，确定性无随机。复跑：python3 docs/experiments/course-match-20261208/eval_sigs.py"""
import math, re
from collections import Counter
import data

W = re.compile(r"[a-z0-9']+")
POOL = data.pool_docs()
T = data.tests()
TEXTS = {t['id']: ' '.join(x for _, x in t['lines']).lower() for t in T}
VOCAB = sorted(set().union(*[d['terms'] for d in POOL]))
_rx = {}

# 门槛（按「不含术语表」池定数；两种池的表现都报，选定理由见 PLAN「P0 结果」）：
#   T_ASK=0.14 存候选；T_GUESS=0.22 + M_GUESS=0.02 只猜一门（猜中率 ≥ 0.90 里覆盖最大）。
T_ASK, T_ASK_OPTS = 0.14, (0.14, 0.18, 0.20)
T_GUESS, M_GUESS = 0.22, 0.02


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


HIT = {t['id']: hits(TEXTS[t['id']]) for t in T}


def wjac(a, b):
    inter = set(a) & set(b)
    den = sum(max(a.get(w, 0), b.get(w, 0)) for w in set(a) | set(b))
    return sum(min(a[w], b[w]) for w in inter) / den if den else 0


def loo(noglo):
    """留一：每节一档——它的池（term→idf，去掉自己那份；noglo 再去掉五门课术语表）
    与全部节在这一池下的签名。产品里 decide 正是这么用：比这节时池里不该有它自己的术语。"""
    rows = []
    for t in T:
        P = [d for d in POOL if d['id'] != t['id'] and not (noglo and d['id'].startswith('gloss:'))]
        df = Counter()
        for d in P:
            df.update(d['terms'])
        idf = {w: math.log(1 + len(P) / c) for w, c in df.items()}
        sigs = {}
        for u in T:
            sigs[u['id']] = {w: idf[w] for w in sorted((x for x in HIT[u['id']] if x in idf),
                                                      key=lambda w: (-idf[w], w))[:80]}
        per = {}
        for u in T:
            if u['id'] == t['id']:
                continue
            s = wjac(sigs[t['id']], sigs[u['id']])
            per[u['course']] = max(per.get(u['course'], 0), s)
        rk = sorted(per.items(), key=lambda kv: (-kv[1], kv[0]))
        rows.append({'id': t['id'], 'course': t['course'], 'pool': idf, 'sig': sigs[t['id']],
                     'has': t['course'] in per, 'ok': bool(rk and rk[0][0] == t['course']),
                     's1': rk[0][1] if rk else 0.0, 's2': rk[1][1] if len(rk) > 1 else 0.0,
                     'top3': [c for c, _ in rk[:3]]})
    return rows


def tier_of(r):
    return 'guess' if r['s1'] >= T_GUESS and r['s1'] - r['s2'] >= M_GUESS else 'ask' if r['s1'] >= T_ASK else 'none'


def report(name, rows):
    comp = [r for r in rows if r['has']]
    n = len(comp)
    print(f"\n== 留一 · {name}（可比 {n} / 共 {len(rows)} 节）==")
    print(f"最像同课 {sum(r['ok'] for r in comp)}/{n}；前 3 候选含真课 {sum(r['course'] in r['top3'] for r in comp)}/{n}")
    for r in rows:
        if not r['has']:
            print(f"  不可比（新课单节）{r['id'][:22]}：最像 {r['top3'][0] if r['top3'] else '—'} s1={r['s1']:.3f}"
                  "——分数分不出「新课但像老课」")
    print("T_ASK 权衡（存了候选的节里前 3 含真课 vs 覆盖）：")
    for ta in T_ASK_OPTS:
        cov = [r for r in comp if r['s1'] >= ta]
        hit = sum(r['course'] in r['top3'] for r in cov)
        print(f"  T_ASK={ta:.2f} → 存候选 {len(cov)}/{n}，前 3 含真课 {hit}/{len(cov)}"
              + (f" = {hit / len(cov):.3f}" if cov else ""))
    grid = []
    for tg in range(10, 31):
        for mg in range(0, 11):
            g = [r for r in comp if r['s1'] >= tg / 100 and r['s1'] - r['s2'] >= mg / 100]
            if g:
                grid.append((len(g), sum(r['ok'] for r in g), tg / 100, mg / 100))
    ok90 = sorted((x for x in grid if x[1] / x[0] >= 0.9), key=lambda x: (-x[0], x[3]))
    print("只猜一门扫描（猜中率 ≥ 0.90，覆盖最大的前 3 组 (T_GUESS, M_GUESS)）：")
    for cov, hit, tg, mg in ok90[:3]:
        print(f"  ({tg:.2f}, {mg:.2f}) → 猜 {cov}/{n}，猜中 {hit}/{cov} = {hit / cov:.3f}")
    g = [r for r in comp if r['s1'] >= T_GUESS and r['s1'] - r['s2'] >= M_GUESS]
    miss = [r for r in g if not r['ok']]
    print(f"选定 ({T_GUESS:.2f}, {M_GUESS:.2f}) → 猜 {len(g)}/{n}，猜中 {len(g) - len(miss)}/{len(g)}"
          + (f" = {(len(g) - len(miss)) / len(g):.3f}" if g else ""))
    for r in miss:
        print(f"  猜错 {r['id'][:22]} {r['course']} → {r['top3'][0]} s1={r['s1']:.3f} s2={r['s2']:.3f}")
    for r in comp:
        if r['s1'] >= T_ASK and r['course'] not in r['top3']:
            print(f"  ask 漏（前 3 没真课）{r['id'][:22]} {r['course']} s1={r['s1']:.3f} top3={','.join(r['top3'])}")
    for r in sorted(rows, key=lambda r: -r['s1']):
        print(f"  {tier_of(r):5s} {r['id'][:22]:22s} {r['course']:9s} s1={r['s1']:.3f} s2={r['s2']:.3f} "
              f"{'OK' if r['ok'] else 'X '} top3={','.join(r['top3'])}")


if __name__ == '__main__':
    report('池含五门课术语表', loo(False))
    report('池不含术语表（网页用户现状，门槛按此定数）', loo(True))
