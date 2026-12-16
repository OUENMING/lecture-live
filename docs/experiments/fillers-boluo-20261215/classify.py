import json,re,sys,collections
L=json.load(open(sys.argv[1]))
ZH={'yeah','yes','yep','yup','okay','ok','right','all right','alright','uh','um','uhm','hmm','mm','mm-hmm','mm-hm','mm hmm','mhm','hm','uh-huh'}
def key(en):
    k=en.strip().lower(); k=re.sub(r'^[\s"\'“”‘’.,!?…]+|[\s"\'“”‘’.,!?…]+$','',k); return re.sub(r'\s+',' ',k)
def isf(en): return '?' not in en and key(en) in ZH
F=[r for r in L if isf(r['en'])]
print('total',len(L),'filler',len(F))
print(collections.Counter(r['en'] for r in F).most_common(20))
# per 5 min
b=collections.Counter(int(r['t']//300) for r in F); a=collections.Counter(int(r['t']//300) for r in L)
print('per5min filler/all', [(k*5,b[k],a[k]) for k in sorted(a)])
# runs of consecutive fillers
runs=[];cur=0
for r in L:
    if isf(r['en']): cur+=1
    else:
        if cur: runs.append(cur); cur=0
print('runs',collections.Counter(runs).most_common())
# gap to prev/next line
idx={r['seq']:i for i,r in enumerate(L)}
gaps=[]
for r in F:
    i=idx[r['seq']]
    p=L[i-1]['t'] if i>0 else None; n=L[i+1]['t'] if i+1<len(L) else None
    gaps.append((round(r['t']-p,1) if p is not None else None, round(n-r['t'],1) if n is not None else None))
print('gap prev p50', sorted(g[0] for g in gaps if g[0] is not None)[len(gaps)//2], 'next p50', sorted(g[1] for g in gaps if g[1] is not None)[len(gaps)//2])
print(collections.Counter(r['src'] for r in L))
