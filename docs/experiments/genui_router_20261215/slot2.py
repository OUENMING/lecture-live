"""静态组件 + 填槽：路由已定组件类型 → 小提示词只让模型填这一个组件的参数，每个数带原文引文 → 代码核引文、核数字 → 过了才画，不过就退回文字。"""
import json, os, re, sys, time, urllib.request, concurrent.futures as cf
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
D = os.path.dirname(os.path.abspath(__file__)) + "/"
TOK = open(os.path.expanduser("~/.classlive/jev-token")).read().split()[0]
UA = "ClassLive/0.0 (+https://github.com/OUENMING/lecture-live)"
EFFORT = os.environ.get("EFFORT", "off")
items = [x for x in json.load(open(os.environ["ITEMS"])) if x["route"] != "text" and (not os.environ.get("ROUTES") or x["route"] in os.environ["ROUTES"].split(","))]

NUM = '{"v": <number>, "quote": "<the exact words from the excerpt that state this number>"}'
SPEC = {
 "supply_demand": f'''EITHER market lines, when the excerpt states line equations:
{{"kind": "market", "lines": [{{"name": "demand"|"supply"|"MR"|"MC", "form": "P_of_Q"|"Q_of_P", "intercept": {NUM}, "slope": {NUM}}}], "note": "<≤2 short sentences in Simplified Chinese explaining what the chart shows>"}}
P_of_Q means P = intercept + slope*Q; Q_of_P means Q = intercept + slope*P. A constant marginal cost is MC with slope 0.
OR, when the excerpt explains a mechanism without stating line equations, a schematic diagram with no numbers:
{{"kind": "schematic", "diagram": "monopoly_mr_mc"|"supply_shift_right"|"supply_shift_left"|"demand_shift_right"|"demand_shift_left"|"horizontal_sum"|"vertical_sum"|"tax_wedge"|"externality_gap"|"surplus_areas", "note": "<≤2 short sentences in Simplified Chinese>"}}
horizontal_sum: adding individual demand curves sideways (private goods); vertical_sum: adding marginal benefits up (public goods); surplus_areas: consumer and producer surplus triangles. If none of these diagrams is what the lecture is explaining, reply insufficient instead.''',
 "table": f'''{{"columns": ["<header>", ...], "rows": [[<cell>, ...], ...], "note": "<≤2 short sentences in Simplified Chinese>"}}
A cell is either a short text label or a number written as {NUM}.''',
 "elasticity_calc": f'''EITHER two stated price points:
{{"kind": "two_points", "p1": {NUM}, "p2": {NUM}, "q1": {NUM}, "q2": {NUM}, "note": "<≤2 short sentences in Simplified Chinese>"}}
OR, when the excerpt states a linear demand equation, the line (the student drags the price; code computes the point elasticity):
{{"kind": "elasticity_line", "line": {{"form": "P_of_Q"|"Q_of_P", "intercept": {NUM}, "slope": {NUM}}}, "p0": {NUM} or null, "note": "<≤2 short sentences in Simplified Chinese>"}}
p0 is a starting price only if the excerpt states one.''',
}
SYS = '''You fill ONE chart component for a student, using only a lecture transcript excerpt (speech recognition, may contain errors).
Reply with JSON only, in this shape:
{spec}
Rules:
- Every number must be stated in the excerpt; copy the words that state it into "quote", exactly as written.
- Do not compute, estimate or assume numbers. A slope of 0 or -1 counts only if the wording clearly implies it.
- Fill in what the excerpt does state: include only the lines / rows whose numbers are stated and leave the rest out. Ordinal words count (\"the fourth unit\" states 4).
- Only if nothing at all can be filled (and, for a chart, no schematic fits), or the wording is too garbled to trust, reply {{"insufficient": true, "note": "<≤2 sentences in Simplified Chinese: what is missing>"}}.'''

def call(it):
    body = {"model": "deepseek/deepseek-v4.1-flash", "temperature": 0, "max_tokens": 1500, "reasoning_effort": EFFORT,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": SYS.format(spec=SPEC[it["route"]])},
                         {"role": "user", "content": "Excerpt:\n" + "\n".join(it["excerpt"]) + "\n\nStudent question: " + it["q_zh"]}]}
    t = time.time()
    req = urllib.request.Request("https://api.commandcode.ai/provider/v1/chat/completions", json.dumps(body).encode(),
                                 {"content-type": "application/json", "authorization": "Bearer " + TOK, "user-agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        d = json.load(r)
    return d["choices"][0]["message"]["content"], d["usage"], int((time.time() - t) * 1000)

WORDS = {"first":1,"second":2,"third":3,"fourth":4,"fifth":5,"zero":0,"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"eleven":11,"twelve":12,"fifteen":15,"twenty":20,"thirty":30,"forty":40,"fifty":50,"sixty":60,"seventy":70,"eighty":80,"ninety":90,"hundred":100,"thousand":1000}
def nums(s):
    out = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", s.replace(",", ""))}
    low = s.lower()
    out |= {float(n) for w, n in WORDS.items() if re.search(r"\b" + w + r"\b", low)}
    out |= {float(a) * 10 + 0 for a in []}
    for a, b in re.findall(r"\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)[- ](one|two|three|four|five|six|seven|eight|nine)\b", low):
        out.add(float(WORDS[a] + WORDS[b]))
    return out
norm = lambda s: re.sub(r"\s+", " ", s.lower()).strip(" .,'\"")

def check(it, obj):
    """返回 (能画吗, 问题列表)。机械闸：引文在原文里；数在引文里（含英文数字词）；斜率 0/±1 需引文含变量名；计算器 p1≠p2、q>0。"""
    text = norm(" ".join(it["excerpt"]))
    errs = []
    def num(x, what, slope=False):
        if not isinstance(x, dict) or not isinstance(x.get("v"), (int, float)) or not isinstance(x.get("quote"), str):
            errs.append(f"{what}:形状"); return
        q = norm(x["quote"])
        if not q or q not in text: errs.append(f"{what}:引文不在原文"); return
        v = abs(float(x["v"]))
        if v in nums(x["quote"]): return
        if slope and v in (0.0, 1.0) and re.search(r"\b[pq]\b|marginal cost", q): return
        errs.append(f"{what}:{x['v']}不在引文")
    if obj.get("insufficient"): return False, ["模型自报不足"]
    r = it["route"]
    if r == "supply_demand":
        ls = obj.get("lines") or []
        if not ls: errs.append("无线")
        for i, l in enumerate(ls):
            num(l.get("intercept"), f"L{i}截距"); num(l.get("slope"), f"L{i}斜率", slope=True)
    elif r == "table":
        allnums = nums(" ".join(it["excerpt"]))
        rows = obj.get("rows") or []
        if not rows: errs.append("空表")
        for i, c in enumerate(c for row in rows for c in row):
            if isinstance(c, dict): num(c, f"格{i}")
            elif isinstance(c, str):
                bad = [n for n in re.findall(r"\d+(?:\.\d+)?", c.replace(",", "")) if float(n) not in allnums]
                if bad: errs.append(f"格{i}:文字里的数{bad}不在原文")
    elif r == "elasticity_calc":
        for k in ("p1", "p2", "q1", "q2"): num(obj.get(k), k)
        try:
            if obj["p1"]["v"] == obj["p2"]["v"] or min(obj["q1"]["v"], obj["q2"]["v"]) <= 0: errs.append("计算器退化")
        except Exception: pass
    return not errs, errs

def run(it):
    try:
        raw, usage, ms = call(it)
        obj = json.loads(raw)
    except Exception as e:
        return {"id": it["id"], "route": it["route"], "err": repr(e)[:200]}
    from gate import check as check2
    st, comp, errs = check2(it["route"], it["excerpt"], obj)
    return {"id": it["id"], "route": it["route"], "ms": ms, "usage": usage, "status": st, "errs": errs, "comp": comp, "out": obj}

if os.environ.get("RESCORE"):
    res = json.load(open(os.environ["OUT"])); by = {i["id"]: i for i in items}
    for x in res:
        if "out" in x: x["render"], x["errs"] = check(by[x["id"]], x["out"])
else:
    with cf.ThreadPoolExecutor(6) as ex:
        res = list(ex.map(run, items))
json.dump(res, open(os.environ["OUT"], "w"), ensure_ascii=False, indent=1)
for x in sorted(res, key=lambda x: x["id"]):
    print(x["id"], x["route"][:6], x.get("err") or x["status"], (x.get("out") or {}).get("kind"), (x.get("out") or {}).get("diagram", ""), x.get("errs"), x.get("ms"),
          (x.get("usage") or {}).get("completion_tokens"))
