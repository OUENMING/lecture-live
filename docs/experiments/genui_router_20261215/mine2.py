import re, glob, json, os
used = json.load(open("/private/tmp/claude-501/s/989277198049/scratchpad/aitest/real/items-real.json"))
usedtxt = {l for it in used for l in it["excerpt"]}
NUMW = r"\b(\d+(\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|forty|fifty|hundred)\b"
TOPIC = r"demand|supply|marginal|cost|price|revenue|elastic|surplus|tax|profit|GDP|growth|rate|percent|quantity|wage|output|equilibrium|probab|mean|interest"
seen, out = set(), []
for f in sorted(glob.glob(os.path.expanduser("~/lecture-live/sessions/*.md"))):
    m = re.search(r"_((ECON|SOC)[0-9x]+)", f)
    if not m or "TEST" in f: continue
    en = [x.strip() for x in re.findall(r"^> \*\*EN\*\*: (.*)$", open(f, encoding="utf-8").read(), re.M)]
    for i in range(0, max(0, len(en) - 10), 5):
        win = en[i:i + 10]
        if any(l in usedtxt for l in win): continue
        key = " ".join(win)[:200]
        if key in seen: continue
        txt = " ".join(win)
        n = len(re.findall(NUMW, txt, re.I)); t = len(re.findall(TOPIC, txt, re.I))
        if n >= 5 and t >= 4:
            seen.add(key); out.append({"f": os.path.basename(f), "course": m.group(1), "i": i, "score": n + t, "lines": win})
# 去掉同文件里相邻重叠窗
out.sort(key=lambda o: -o["score"]); keep = []
for o in out:
    if any(k["f"] == o["f"] and abs(k["i"] - o["i"]) < 10 for k in keep): continue
    if any(len(set(k["lines"]) & set(o["lines"])) >= 3 for k in keep): continue
    keep.append(o)
json.dump(keep, open("/private/tmp/claude-501/s/989277198049/scratchpad/aitest/real/cands2.json", "w"), ensure_ascii=False)
import collections; print(len(keep), collections.Counter(k["course"] for k in keep))
for j, o in enumerate(keep[:70]):
    print(j, o["course"], o["f"][:10], o["score"], " | ".join(l[:70] for l in o["lines"]))
