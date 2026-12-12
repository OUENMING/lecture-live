import json,re,sys
def norm(line):
    if line.startswith('FOCUS '): return line
    if line.lstrip().startswith('<script') or not line.lstrip().startswith(('<','::')): return line.split('>')[0] if line.lstrip().startswith('<script') else ''
    line=re.sub(r'svelte-[a-z0-9]+-','svelte-H-',line)
    line=re.sub(r'\b\d\d:\d\d\b','MM:SS',line)
    m=re.match(r'(\s*)<(\S+) (\S*) (.*?)> (.*?) \{',line)
    if m:
        ind,tag,cls,attrs,text=m.groups()
        attrs=' '.join(sorted(attrs.split(' ')))
        text='|'.join(t for t in text.split('|') if t)
        line=f"{ind}<{tag} {cls} {attrs}> {text} {{"+line.split(' {',1)[1]
    return line
a=json.load(open(sys.argv[1]));b=json.load(open(sys.argv[2]))
tot=0
for k in a:
    la=[norm(x) for x in a[k].splitlines()];lb=[norm(x) for x in b[k].splitlines()]
    d=[(x,y) for x,y in zip(la,lb) if x!=y]
    n=len(d)+abs(len(la)-len(lb)); tot+=n
    print(k,'diff',n)
    for x,y in d[:3]: print('  A',x[:200]); print('  B',y[:200])
print('TOTAL',tot)
