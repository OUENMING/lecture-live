"""示意图第二意见：Jev 在同一张图表单里（加「都不是」）独立选一次，和 DeepSeek 一致才画。"""
import json, os, time, urllib.request
TOK = open(os.path.expanduser("~/.classlive/jev-token")).read().split()[0]
UA = "ClassLive/0.0 (+https://github.com/OUENMING/lecture-live)"
CRIT = {"monopoly_mr_mc": "A monopolist sets output where marginal revenue equals marginal cost, then prices off the demand curve",
        "supply_shift_right": "Supply curve shifts right: price falls, quantity rises", "supply_shift_left": "Supply curve shifts left",
        "demand_shift_right": "Demand curve shifts right", "demand_shift_left": "Demand curve shifts left",
        "horizontal_sum": "Market demand for a private good = individual demand curves added sideways",
        "vertical_sum": "Public good: individual marginal benefits added up vertically", "tax_wedge": "A tax drives a wedge between buyer and seller prices",
        "externality_gap": "Private vs social marginal cost or benefit differ (externality)", "surplus_areas": "Consumer and producer surplus areas",
        "none": "None of these diagrams shows what this part of the lecture is explaining"}
def jev(excerpt, q):
    body = {"model": "typesafe/jev", "state": {"lecture_excerpt": [f"[s{i+1}] {s}" for i, s in enumerate(excerpt)], "student_question": q},
            "questions": {"d": {"type": "choice", "instructions": "Which diagram shows what this part of the lecture is explaining?", "criteria": CRIT}}}
    req = urllib.request.Request("https://api.commandcode.ai/provider/v1/systemone", json.dumps(body).encode(),
                                 {"content-type": "application/json", "authorization": "Bearer " + TOK, "user-agent": UA})
    t = time.time()
    with urllib.request.urlopen(req, timeout=60) as r: return json.load(r)["answers"]["d"]["choice"], int((time.time() - t) * 1000)
it = {x["id"]: x for x in json.load(open("../real/items-both.json"))}
res = json.load(open("both-v3-sd.json"))
for x in res:
    if (x.get("out") or {}).get("kind") == "schematic":
        c, ms = jev(it[x["id"]]["excerpt"], it[x["id"]]["q_zh"])
        x["jev_diagram"] = c
        print(x["id"], "DeepSeek:", x["out"]["diagram"], " Jev:", c, "一致" if c == x["out"]["diagram"] else "不一致→退文字", ms, "ms")
json.dump(res, open("both-v3-sd.json", "w"), ensure_ascii=False, indent=1)
