"""P0 数据装载（只读）：池（共享术语词表）与测试节（带逐句英文 + 课号标准答案）。
语料：别人的 9 节（~/.classlive/terms-seed-20261122/raw-20261203/*.md，答案在 out/<sid>.json）
+ Owen 本仓库 sessions/ 里的 ECON / SOC 课（答案按文件名课号，10730 = ECON10730）。
"""
import glob, json, pathlib, re

H = pathlib.Path.home()
SEED = H / '.classlive/terms-seed-20261122'
REPO = pathlib.Path(__file__).resolve().parents[3]   # docs/experiments/course-match-20261208/ → 仓库根
_TS = re.compile(r'^> \[!\w+\] (\d\d):(\d\d):(\d\d)')

# 参与评估的 Owen 课号（文件名尾段 → 标准答案）；测试等杂名文件不进语料。
CODES = {'ECON10730': 'ECON10730', 'ECON10740': 'ECON10740', 'ECON10770': 'ECON10770',
         'ECON10790': 'ECON10790', 'SOC10020': 'SOC10020', '10730': 'ECON10730'}
MIN_LINES = 150   # 少于 150 句的节噪声太大，不算（2026-10-19 那批「测试」多为几十句）


def norm(t):
    return re.sub(r'\s+', ' ', t.strip().lower())


def pool_docs():
    """共享池词表：别人每节的术语（runs + out，去重按 sid）+ Owen 五门课术语表。"""
    docs = []
    for f in sorted(glob.glob(str(SEED / 'runs/*.json')) + glob.glob(str(SEED / 'out/*.json'))):
        d = json.load(open(f))
        if d.get('course') in (None, 'TESTISO'):
            continue
        ts = {norm(t['en']) for t in d['terms'] if t.get('en') and len(t['en']) >= 2}
        docs.append({'id': d['sid'], 'course': d['course'], 'terms': ts})
    for c in ('ECON10730', 'ECON10740', 'ECON10770', 'ECON10790', 'SOC10020'):
        p = REPO / 'glossary' / f'{c}.txt'
        if p.exists():
            ts = {norm(l.split('=')[0].split('|')[0]) for l in p.read_text().splitlines()
                  if l.strip() and not l.startswith('#')}
            docs.append({'id': 'gloss:' + c, 'course': c, 'terms': {t for t in ts if len(t) >= 2}})
    seen, out = set(), []
    for d in docs:
        if d['id'] in seen:
            continue
        seen.add(d['id'])
        out.append(d)
    return out


def md_lines(p):
    """会话 md → [(秒, 英文)]：`> [!abstract] hh:mm:ss` 计时，`> **EN**:` 取句。"""
    out, t0, cur = [], None, None
    for l in pathlib.Path(p).read_text(encoding='utf-8', errors='replace').splitlines():
        m = _TS.match(l)
        if m:
            s = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
            if t0 is None:
                t0 = s
            cur = s - t0
            if cur < 0:
                cur += 86400
        elif l.startswith('> **EN**:') and cur is not None:
            out.append((cur, l.split(':', 1)[1].strip()))
    return out


def tests():
    """测试节：别人的 9 节 + Owen 的课（≥ MIN_LINES 句）。"""
    T = []
    for p in sorted((SEED / 'raw-20261203').glob('*.md')):
        c = json.load(open(SEED / 'out' / f'{p.stem}.json'))['course']
        T.append({'id': p.stem, 'course': c, 'who': 'other', 'lines': md_lines(p)})
    for code in sorted(set(CODES)):
        for f in sorted(glob.glob(str(REPO / f'sessions/2026-*_{code}.md'))):
            if pathlib.Path(f).stem.endswith('_TEST'):
                continue
            ls = md_lines(f)
            if len(ls) >= MIN_LINES:
                T.append({'id': pathlib.Path(f).stem, 'course': CODES[code], 'who': 'owen', 'lines': ls})
    return T


if __name__ == '__main__':
    P, T = pool_docs(), tests()
    print(f'池 {len(P)} 份（术语 {len(set().union(*[d["terms"] for d in P]))} 条）')
    for who in ('other', 'owen'):
        ts = [t for t in T if t['who'] == who]
        print(f"{who}：{len(ts)} 节", {c: sum(1 for t in ts if t['course'] == c) for c in sorted({t['course'] for t in ts})})
