"""导出 TS 对拍 fixture（留一口径，池不含五门课术语表 = 网页用户现状）：挑 4 节真课——
两节同课（对拍 guess 档）+ 一节跨课够 ask + 一节不像（none 档），各带自己的留一池
（term→idf，去掉自己那份术语），连同 Python 口径算出的签名 / 相似度 / 三档判定 / 否定降档，
写 web/tests/course/fixture.json。TS 测试拿同一份文件逐数对。
池按命中集裁剪不损口径：命中集只由「在文里出现的池术语」决定，idf 随词带，不重算。"""
import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import data, eval_sigs as E

T_ASK, T_GUESS, M_GUESS = 0.14, 0.22, 0.02   # 与 decide.ts 同值（TS 侧由 lib 导出，这里照抄以对拍）
PICK = ['2026-09-28_111510_SOC10020', '2026-11-09_111326_SOC10020',   # 同课两节 → 互为 guess
        '2026-10-01_140135_ECON10730', '2026-11-17_123024_ECON10770']     # 跨课够 ask；不像 → none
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
        return {'tier': 'none', 'candidates': [], 'reason': []}
    rank = sorted(per.items(), key=lambda kv: (-kv[1][0], kv[0]))
    top = rank[0][1][0]
    second = rank[1][1][0] if len(rank) > 1 else 0

    def shared(a, b, n=3):
        return sorted((w for w in a if w in b), key=lambda w: (-a[w], w))[:n]

    if top >= T_GUESS and top - second >= M_GUESS:
        return {'tier': 'guess', 'candidates': [{'course': rank[0][0], 'score': top}],
                'reason': shared(sig, rank[0][1][1])}
    if top >= T_ASK:
        return {'tier': 'ask', 'candidates': [{'course': c, 'score': v[0]} for c, v in rank[:3]], 'reason': []}
    return {'tier': 'none', 'candidates': [], 'reason': []}


rows = {r['id']: r for r in E.loo(True)}
T = {t['id']: t for t in data.tests()}
hit_union = set().union(*[E.HIT[k] for k in PICK])   # 四节命中的并集：留一池只需带这些词
sessions = [{'id': k, 'course': T[k]['course'], 'lines': [en for _, en in T[k]['lines']],
             'pool': {w: rows[k]['pool'][w] for w in hit_union if w in rows[k]['pool']},
             'sig': rows[k]['sig']} for k in PICK]
sigs, courses = {k: rows[k]['sig'] for k in PICK}, {k: T[k]['course'] for k in PICK}
pairs = [{'a': PICK[i], 'b': PICK[j], 'sim': E.wjac(sigs[PICK[i]], sigs[PICK[j]])}
         for i in range(len(PICK)) for j in range(i + 1, len(PICK))]

decisions = []
for k in PICK:
    others = [(courses[b], sigs[b]) for b in PICK if b != k]
    decisions.append({'id': k, 'negatives': [], 'expected': py_decide(sigs[k], others)})
# 否定表对拍：guess 档判出的那门课拉黑 → 应降档（产品里 = 用户点了「不是」）
k, others = PICK[0], [(courses[b], sigs[b]) for b in PICK if b != PICK[0]]
guessed = decisions[0]['expected']['candidates'][0]['course']
decisions.append({'id': k, 'negatives': [guessed], 'expected': py_decide(sigs[k], others, [guessed])})

OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps({
    'note': '留一口径对拍 fixture（池不含术语表）；生成：python3 docs/experiments/course-match-20261208/export_fixture.py',
    'thresholds': {'t_ask': T_ASK, 't_guess': T_GUESS, 'm_guess': M_GUESS},
    'sessions': sessions, 'pairs': pairs, 'decisions': decisions,
}, ensure_ascii=False), encoding='utf-8')
tiers = [d['expected']['tier'] for d in decisions]
print(f'{OUT}: 4 节 / {sum(len(s["lines"]) for s in sessions)} 句，档别 {" ".join(tiers[:4])}，'
      f'否定降档 {tiers[4]}，{OUT.stat().st_size} 字节')
