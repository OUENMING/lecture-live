"""把填槽结果（含课堂原话，只在本机）拼成一页原型：~/.classlive/eval/genui_router_20261215/proto.html。
用法：python3 build.py <items-both.json> <both-v3-sd.json> <both-v2.json> <gate.py 所在目录>"""
import json, os, sys, shutil
items_f, sd_f, other_f, gate_dir = sys.argv[1:5]
sys.path.insert(0, gate_dir); from gate import check
it = {x["id"]: x for x in json.load(open(items_f))}
res = [x for x in json.load(open(sd_f))] + [x for x in json.load(open(other_f)) if x["route"] != "supply_demand"]
import re
def norm(s): return re.sub(r"\s+", " ", s.lower()).strip(" .,'\"")
def attach_src(obj, excerpt):
    """给每个带 quote 的数补上它所在的整句（正式版由 Ref 的 seq 取句子，这里按引文找）。"""
    if isinstance(obj, dict):
        if "quote" in obj and "v" in obj:
            q = norm(obj["quote"]); hit = [s for s in excerpt if q and q in norm(s)]
            if hit: obj["src"] = hit[0]
            elif q:                                                   # 引文跨了两句（ASR 断句）
                for a, c in zip(excerpt, excerpt[1:]):
                    if q in norm(a + " " + c): obj["src"] = a + " " + c; break
        for v in obj.values(): attach_src(v, excerpt)
    elif isinstance(obj, list):
        for v in obj: attach_src(v, excerpt)
cards = []
for x in sorted(res, key=lambda x: (x["id"][0] != "n", x["id"])):
    i = it[x["id"]]; st, comp, errs = check(x["route"], i["excerpt"], x["out"])
    tag = f'{x["id"]} · {i["course"]}'
    if comp and comp.get("kind") == "schematic" and x.get("jev_diagram") != comp.get("diagram"):
        comp, st, errs = None, "text", [f"Jev 选的是 {x.get('jev_diagram')}，不一致"]
    dropped = ("有 " + str(len(errs)) + " 个数没过核对，那部分没画") if st == "partial" else ""
    if comp: attach_src(comp, i["excerpt"])
    cards.append({"q": i["q_zh"], "tag": tag + ("" if st != "text" else " · " + "；".join(errs)[:60]), "comp": comp, "note": (x["out"] or {}).get("note", ""), "dropped": dropped})
here = os.path.dirname(os.path.abspath(__file__)); out = os.path.expanduser("~/.classlive/eval/genui_router_20261215/proto")
os.makedirs(out, exist_ok=True)
for f in ("render.js", "render.css"): shutil.copy(os.path.join(here, f), out)
html = f'''<!doctype html><meta charset="utf-8"><title>填槽组件原型</title><link rel="stylesheet" href="render.css">
<h1>填槽组件原型 · 真课 37 题</h1><div class="sub">带虚线的数 = 原话里有，悬停高亮它的原话；「算出」= 代码算的；示意图不带数。没过核对的退成文字。</div>
<div class="grid" id="g"></div>
<script type="module">import {{ card }} from "./render.js"; const data = {json.dumps(cards, ensure_ascii=False)};
const g = document.getElementById("g"); for (const d of data) g.append(card(d));</script>'''
open(os.path.join(out, "index.html"), "w").write(html); print(os.path.join(out, "index.html"), len(cards))
