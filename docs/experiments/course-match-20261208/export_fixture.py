"""导出 TS 对拍 fixture：挑 3 节小课（Owen SOC / Owen ECON / 别人 CHE）+ 它们命中的池词表
（idf 用 P0 原值），连同 Python 口径算出的签名 / 相似度 / 三档判定，写
web/tests/course/fixture.json。TS 测试（tests/course/signature.test.ts）拿同一份文件逐数对。
池取子集不影响口径：命中集只由「在文里出现的池术语」决定，idf 是随词带的，不重算。
"""
import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import data, eval_sigs as E

# 与 decide.ts 同值的门槛（TS 侧由 lib 导出，这里照抄以便对拍）
T_ACT, M_GAP, T_ASK = 0.14, 0.03, 0.14
PICK = ['2026-09-28_111510_SOC10020', '2026-11-09_111326_SOC10020', '2026-09-17_131851_ECON10790']  # 两节同课（对拍 act 档）+ 一节别课（none 档）
OUT = pathlib.Path(__file__).resolve().parents[3] / 'web/tests/course/fixture.json'


def py_decide(sig, others, negatives=()):
    """decide.ts 的 Python 镜像：同口径才算得出「两边同一组数」。"""
    neg = {n.strip().lower() for n in negatives if n.strip()}
    per = {}
    for course, osig in others:
        c = course.strip()
        if not c or c.lower() in neg:
            continue
        s = E.wjac(sig, osig)
        if c not in per or s > per[c][0]:
            per[c] = (s, osig)
    if not per:
        return {'tier': 'none', 'course': None, 'candidates': [], 'reason': []}
    rank = sorted(per.items(), key=lambda kv: (-kv[1][0], kv[0]))
    top = rank[0][1][0]
    second = rank[1][1][0] if len(rank) > 1 else 0

    def shared(a, b, n=3):
        sh = [w for w in a if w in b]
        sh.sort(key=lambda w: (-a[w], w))
        return sh[:n]

    if top >= T_ACT and top - second >= M_GAP:
        return {'tier': 'act', 'course': rank[0][0], 'candidates': [], 'reason': shared(sig, rank[0][1][1])}
    if top >= T_ASK:
        return {'tier': 'ask', 'course': None,
                'candidates': [{'course': c, 'score': v[0]} for c, v in rank[:3]], 'reason': []}
    return {'tier': 'none', 'course': None, 'candidates': [], 'reason': []}


T = {t['id']: t for t in data.tests()}
rows = [T[k] for k in PICK]
lines = {t['id']: [en for _, en in t['lines']] for t in rows}
texts = {k: ' '.join(lines[k]).lower() for k in PICK}
sigs = {k: E.sig_pool(T[k]) for k in PICK}
terms = sorted(set().union(*[E.hits(texts[k]) for k in PICK]))
pool = {w: E.IDF[w] for w in terms}

pairs = []
for i, a in enumerate(PICK):
    for b in PICK[i + 1:]:
        pairs.append({'a': a, 'b': b, 'sim': E.wjac(sigs[a], sigs[b])})

decisions = []
for k in PICK:
    others = [(T[b]['course'], sigs[b]) for b in PICK if b != k]
    decisions.append({'id': k, 'negatives': [], 'expected': py_decide(sigs[k], others)})
# 否定表对拍：把 act 档判定的那门课拉黑 → 应降档（这条路在产品里是「用户点了不是」）
k = PICK[0]
others = [(T[b]['course'], sigs[b]) for b in PICK if b != k]
first = py_decide(sigs[k], others)['course']
if first:
    decisions.append({'id': k, 'negatives': [first], 'expected': py_decide(sigs[k], others, [first])})

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps({
    'note': 'P0 口径对拍 fixture；生成：python3 docs/experiments/course-match-20261208/export_fixture.py',
    'thresholds': {'t_act': T_ACT, 'm_gap': M_GAP, 't_ask': T_ASK},
    'pool': pool,
    'sessions': [{'id': k, 'course': T[k]['course'], 'lines': lines[k], 'sig': sigs[k]} for k in PICK],
    'pairs': pairs,
    'decisions': decisions,
}, ensure_ascii=False), encoding='utf-8')
print(f'{OUT}: 池 {len(pool)} 词，3 节 / {sum(len(v) for v in lines.values())} 句，{OUT.stat().st_size} 字节')
