import sys, json, pathlib
sys.path.insert(0, str(pathlib.Path.home()/"lecture-live-notes/tools"))
sys.argv=["x"]
import clweb
cur={"name":"boluo","session_id":"s_d66d3abbfb79","lines_since":1,"tel_after":"9999","audio_after":"9999"}
allr={}
for i in range(200):
    j=clweb.post(cur)
    for r in j.get("lines",[]): allr[r["seq"]]=r
    nx=j.get("lines_next")
    if not nx or nx==cur["lines_since"]: break
    cur["lines_since"]=nx
print(len(allr), file=sys.stderr)
json.dump([allr[k] for k in sorted(allr)], open(sys.argv[0] if False else "/private/tmp/claude-501/s/144132704187/scratchpad/lines.json","w"), ensure_ascii=False)
