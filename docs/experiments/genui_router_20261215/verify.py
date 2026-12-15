"""第二道闸：Jev 逐个数核「这个数在原文里是不是这个意思」。一个组件一次调用（≤20 问）。"""
import json, os, sys, time, urllib.request, concurrent.futures as cf
TOK = open(os.path.expanduser("~/.classlive/jev-token")).read().split()[0]
UA = "ClassLive/0.0 (+https://github.com/OUENMING/lecture-live)"
Q = {"type": "noul", "instructions": "Does the lecture excerpt itself state this claim, with this meaning (right item, right label, right quantity)? Judge meaning, not just whether the number appears.",
     "criteria": {"true": "The excerpt states exactly this", "false": "The number belongs to something else, the label is wrong, or the excerpt does not say it"}}
def claims(comp, route):
    out = []
    if comp.get("lines"):
        for l in comp["lines"]:
            a, b = l["intercept"]["v"], l["slope"]["v"]
            eq = f"P = {a} + ({b})·Q" if l["form"] == "P_of_Q" else f"Q = {a} + ({b})·P"
            out.append(f"The lecture gives the {l['name']} line as {eq}.")
    elif comp.get("rows"):
        cols = comp.get("columns") or []
        for row in comp["rows"]:
            label = next((c for c in row if isinstance(c, str) and c.strip()), "")
            for ci, c in enumerate(row):
                if isinstance(c, dict):
                    col = cols[ci] if ci < len(cols) else ""
                    out.append(f"{label} / {col} = {c['v']}")
    return out[:20]
def ask(excerpt, cl):
    body = {"model": "typesafe/jev", "state": {"lecture_excerpt": [f"[s{i+1}] {s}" for i, s in enumerate(excerpt)], "claims": {f"c{i}": c for i, c in enumerate(cl)}},
            "questions": {f"c{i}": dict(Q, instructions=Q["instructions"] + f" Claim: {c}") for i, c in enumerate(cl)}}
    t = time.time()
    req = urllib.request.Request("https://api.commandcode.ai/provider/v1/systemone", json.dumps(body).encode(),
                                 {"content-type": "application/json", "authorization": "Bearer " + TOK, "user-agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r: a = json.load(r)["answers"]
    return [a[f"c{i}"]["noul"] for i in range(len(cl))], int((time.time() - t) * 1000)
if __name__ == "__main__":
    for itf, rf in [("../real/items-real.json", "off2.json"), ("../real/items-new.json", "new-off.json")]:
        it = {x["id"]: x for x in json.load(open(itf))}; res = json.load(open(rf))
        todo = [x for x in res if x.get("gate2", {}).get("status") in ("full", "partial")]
        def one(x):
            cl = claims(x["gate2"]["comp"], it[x["id"]]["route"])
            if not cl: return x, [], [], 0
            p, ms = ask(it[x["id"]]["excerpt"], cl); return x, cl, p, ms
        with cf.ThreadPoolExecutor(6) as ex:
            for x, cl, p, ms in ex.map(one, todo):
                x["verify"] = {"claims": cl, "p": p, "ms": ms}
                print(x["id"], ms, "ms"); [print(f"   {pp:.2f}  {c}") for c, pp in zip(cl, p)]
        json.dump(res, open(rf, "w"), ensure_ascii=False, indent=1)
