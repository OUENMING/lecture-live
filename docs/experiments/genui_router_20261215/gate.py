"""填槽输出的机械闸（第二版）。逐个数核：引文在原文里、数在引文里；直线参数只认「带 P/Q 的式子」或「marginal cost / MC」措辞；
不过的直线 / 表格行整条丢掉，剩下的还能画就画（标 partial），一条不剩才退文字。"""
import re
ONES = {"zero":0,"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"eleven":11,"twelve":12,
        "thirteen":13,"fourteen":14,"fifteen":15,"sixteen":16,"seventeen":17,"eighteen":18,"nineteen":19}
TENS = {"twenty":20,"thirty":30,"forty":40,"fifty":50,"sixty":60,"seventy":70,"eighty":80,"ninety":90}
ORD = {"first":1,"second":2,"third":3,"fourth":4,"fifth":5,"sixth":6,"seventh":7,"eighth":8,"ninth":9,"tenth":10}
def words_to_nums(low):
    out, toks = set(), re.findall(r"[a-z]+", low.replace("-", " "))
    cur, seen = 0, False
    for t in toks + ["_end"]:
        if t in ONES: cur += ONES[t]; seen = True
        elif t in TENS: cur += TENS[t]; seen = True
        elif t == "hundred" and seen: cur *= 100
        elif t == "hundred": cur = 100; seen = True
        elif t == "thousand": cur = (cur or 1) * 1000; seen = True
        elif t in ORD: out.add(ORD[t])
        else:
            if seen: out.add(cur)
            cur, seen = 0, False
        if seen: out.add(cur)
    return {float(x) for x in out}
def nums(s):
    s2 = re.sub(r"(\d)\.\s+(\d)", r"\1.\2", s.replace(",", ""))           # ASR 把 58.6 断成「58.」「6」
    out = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", s2)}
    out |= {float(x) for x in re.findall(r"\d+(?:\.\d+)?", s.replace(",", ""))}
    return out | words_to_nums(s.lower())
norm = lambda s: re.sub(r"\s+", " ", s.lower()).strip(" .,'\"")
EQ = re.compile(r"\b\d*\s*(p|q[ds]?)\b|marginal cost|\bmc\b|\bmr\b|marginal revenue", re.I)

def num_ok(x, text, line=False, sents=()):
    if not isinstance(x, dict) or not isinstance(x.get("v"), (int, float)) or not isinstance(x.get("quote"), str): return "形状"
    q = norm(x["quote"])
    if not q or q not in text: return "引文不在原文"
    if line and not any(EQ.search(s) for s in sents if q in norm(s)):     # 引文所在那句里要有式子（P、Q、QD、MC…）
        return "直线参数所在句里没有式子"
    v = abs(float(x["v"]))
    if v in nums(x["quote"]): return None
    if line and v in (0.0, 1.0): return None                              # 「4P」截距 0、「90 minus Q」斜率 −1
    return f"{x['v']}不在引文"

def check(route, excerpt, obj):
    """返回 (状态 'full'|'partial'|'text', 保留下来的组件, 问题列表)。"""
    text = norm(" ".join(excerpt)); errs = []
    if obj.get("insufficient"): return "text", None, ["模型自报不足"]
    kind = obj.get("kind")
    if kind == "schematic":                                                # 定性示意图：没有数，枚举值由代码校
        ok = obj.get("diagram") in SCHEMATICS
        return ("full" if ok else "text"), (obj if ok else None), ([] if ok else ["示意图类型不认识"])
    if route == "supply_demand" or kind == "market":
        keep = []
        for i, l in enumerate(obj.get("lines") or []):
            e = [f"L{i}截距:{m}" for m in [num_ok(l.get("intercept"), text, line=True, sents=excerpt)] if m] + \
                [f"L{i}斜率:{m}" for m in [num_ok(l.get("slope"), text, line=True, sents=excerpt)] if m]
            (errs.extend(e) if e else keep.append(l))
        if not keep: return "text", None, errs or ["无线"]
        return ("partial" if errs else "full"), dict(obj, lines=keep), errs
    if route == "table":
        allnums = nums(" ".join(excerpt)); keep = []
        for ri, row in enumerate(obj.get("rows") or []):
            e = []
            for ci, c in enumerate(row):
                if isinstance(c, dict):
                    m = num_ok(c, text); m and e.append(f"行{ri}格{ci}:{m}")
                elif isinstance(c, str) and ci > 0:                          # 第一列是行名（「第1年」），不核
                    bad = [n for n in re.findall(r"\d+(?:\.\d+)?", c.replace(",", "")) if float(n) not in allnums]
                    bad and e.append(f"行{ri}格{ci}:文字里的数{bad}不在原文")
            (errs.extend(e) if e else keep.append(row))
            if not any(isinstance(c, dict) for c in row) and not e and row in keep: pass
        if not any(isinstance(c, dict) or (isinstance(c, str) and re.search(r"\d", c)) for r in keep for c in r[1:]):
            return "text", None, errs or ["表里没有数"]
        return ("partial" if errs else "full"), dict(obj, rows=keep), errs
    if route == "elasticity_calc" or kind == "elasticity_line":
        if kind == "elasticity_line":                                      # 需求直线 + 让学生拖价格
            l = obj.get("line") or {}
            e = [m for m in (num_ok(l.get("intercept"), text, line=True, sents=excerpt), num_ok(l.get("slope"), text, line=True, sents=excerpt)) if m]
            if obj.get("p0") is not None:
                m = num_ok(obj["p0"], text); m and e.append("p0:" + m)
            return ("text", None, e) if e else ("full", obj, [])
        PW = re.compile(r"price|\bp\b|euro|€|cost", re.I); QW = re.compile(r"quantit|\bq[ds]?\b|demand|units?\b|sold|sell|buy", re.I)
        for k in ("p1", "p2", "q1", "q2"):
            m = num_ok(obj.get(k), text); m and errs.append(f"{k}:{m}")
            if not m:                                                       # 价格要出自讲价格的句子，数量要出自讲数量的句子
                q = norm(obj[k]["quote"]); w = PW if k[0] == "p" else QW
                if not any(w.search(s) for s in excerpt if q in norm(s)): errs.append(f"{k}:所在句不是讲{'价格' if k[0]=='p' else '数量'}的")
        try:
            if obj["p1"]["v"] == obj["p2"]["v"] or min(obj["q1"]["v"], obj["q2"]["v"]) <= 0: errs.append("计算器退化")
        except Exception: pass
        return ("text", None, errs) if errs else ("full", obj, [])
    return "text", None, ["路由不认识"]

SCHEMATICS = {"monopoly_mr_mc", "supply_shift_right", "supply_shift_left", "demand_shift_right", "demand_shift_left",
              "horizontal_sum", "vertical_sum", "tax_wedge", "externality_gap", "surplus_areas"}
