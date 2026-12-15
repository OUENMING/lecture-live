import re,os,sys
def win(f, line_no, before=4, n=10):
    """按 md 行号找到该 EN 句在 EN 列表中的序号，取前 before 句起 n 句。"""
    txt=open(os.path.expanduser('~/lecture-live/sessions/'+f),encoding='utf-8').read().split('\n')
    idx=[i+1 for i,l in enumerate(txt) if l.startswith('> **EN**: ')]
    k=idx.index(int(line_no)); en=[txt[i-1][len('> **EN**: '):].strip() for i in idx]
    return en[max(0,k-before):max(0,k-before)+n]
if __name__=='__main__':
    for a in sys.argv[1:]:
        f,l=a.rsplit(':',1); print('==',a)
        for j,s in enumerate(win(f,l)): print('  s%d'%(j+1), s[:200])
