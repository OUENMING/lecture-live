import json, statistics as st, sys, collections
r = json.load(open(sys.argv[1]))
models = ["clef", "clef-2", "clef-flash", "clef-omni", "jev", "deepseek-v4.1"]
print(f"{'model':14s} {'route':>8s} {'ground':>8s} {'both':>6s} {'G-recall(假)':>12s} {'p50ms':>6s}")
for m in models:
    rr = [x for x in r if x["model"] == m]
    n = len(rr); ra = sum(x["route"] == x["want_route"] for x in rr); ga = sum(x["grounded"] == x["want_ground"] for x in rr)
    both = sum(x["route"] == x["want_route"] and x["grounded"] == x["want_ground"] for x in rr)
    neg = [x for x in rr if not x["want_ground"]]; nr = sum(not x["grounded"] for x in neg)
    print(f"{m:14s} {ra:>4d}/{n:<3d} {ga:>4d}/{n:<3d} {both:>3d}/{n:<3d} {nr:>6d}/{len(neg):<5d} {int(st.median(x['ms'] for x in rr)):>6d}")
if len(sys.argv) > 2:
    for m in models:
        rr = [x for x in r if x["model"] == m]
        print(m, "route miss:", [f"{x['id']}→{x['route']}" for x in rr if x["route"] != x["want_route"]])
        print("   ground miss:", [f"{x['id']}({'应答得出' if x['want_ground'] else '应答不出'})" for x in rr if x["grounded"] != x["want_ground"]])
