"""路由判据：同一批 15 题 × 中英两种问法，四个 Clef（Workers AI 免费池，经本机 wrangler dev）+ DeepSeek V4.1（CommandCode）。"""
import json, sys, time, concurrent.futures as cf, urllib.request
D = "/private/tmp/claude-501/s/989277198049/scratchpad/aitest/"
import os
items = json.load(open(os.environ.get("ITEMS", D + "items.json")))
LANGS = os.environ.get("LANGS", "en,zh").split(",")
ROUTES = {
    "text": "A short written answer is enough; no visual or interactive component is needed",
    "supply_demand": "Needs a market chart: demand / supply / marginal revenue / marginal cost curves, equilibrium, surplus areas, shifts or tax wedges",
    "elasticity_calc": "Needs an interactive elasticity calculator where the student changes prices and quantities",
    "distribution": "Needs a probability distribution chart (normal, binomial, ...)",
    "table": "Needs a table that lays out numbers side by side",
}
GROUND = {"type": "noul", "instructions": "Can the student's question be answered using only the lecture excerpt (no outside facts)?",
          "criteria": {"true": "The excerpt contains what is needed to answer", "false": "The answer needs information that is not in the excerpt"}}

def state(it, lang):
    return {"lecture_excerpt": [f"[s{i+1}] {s}" for i, s in enumerate(it["excerpt"])],
            "student_question": it["q_" + lang]}

def post(url, body, timeout=60):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"content-type": "application/json", "user-agent": "curl/8.7.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)

def clef(model, it, lang):
    body = {"model": model, "state": state(it, lang), "questions": {
        "route": {"type": "choice", "instructions": "How should the assistant answer this student's question?", "criteria": ROUTES},
        "grounded": GROUND}}
    t = time.time()
    r = post("http://localhost:8799", {"model": "@cf/cloudflare/" + model, "body": body})
    if not r.get("ok"):
        return {"err": r.get("err"), "ms": r.get("ms")}
    a = r["out"]["answers"]
    return {"route": a["route"]["choice"], "grounded": a["grounded"]["noul"] >= 0.5, "p_ground": a["grounded"]["noul"],
            "ms": r["ms"], "tok": r["out"].get("usage", {}).get("input_tokens")}

JEV_TOK = open(os.path.expanduser("~/.classlive/jev-token")).read().split()[0]
def jev(it, lang):
    body = {"model": "typesafe/jev", "state": state(it, lang), "questions": {
        "route": {"type": "choice", "instructions": "How should the assistant answer this student's question?", "criteria": ROUTES},
        "grounded": GROUND}}
    t = time.time()
    req = urllib.request.Request("https://api.commandcode.ai/provider/v1/systemone", json.dumps(body).encode(),
        {"content-type": "application/json", "authorization": "Bearer " + JEV_TOK, "user-agent": "ClassLive/0.0 (+https://github.com/OUENMING/lecture-live)"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            a = json.load(r)["answers"]
    except urllib.error.HTTPError as e:
        return {"err": f"{e.code} {e.read()[:200]!r}"}
    return {"route": a["route"]["choice"], "grounded": a["grounded"]["noul"] >= 0.5, "p_ground": a["grounded"]["noul"],
            "ms": int((time.time() - t) * 1000), "tok": None}

def deepseek(it, lang):
    sys_p = ("You route a student's question about a lecture. Answer with JSON only: "
             '{"route": one of ' + json.dumps(list(ROUTES)) + ', "grounded": true|false}.\n'
             + "\n".join(f"- {k}: {v}" for k, v in ROUTES.items())
             + "\ngrounded = " + GROUND["instructions"])
    t = time.time()
    r = post("http://127.0.0.1:3425/v1/chat/completions", {
        "model": "commandcode/deepseek/deepseek-v4.1-flash", "max_tokens": 2000, "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": sys_p}, {"role": "user", "content": json.dumps(state(it, lang), ensure_ascii=False)}]}, 120)
    ms = int((time.time() - t) * 1000)
    try:
        o = json.loads(r["choices"][0]["message"]["content"])
        return {"route": o.get("route"), "grounded": bool(o.get("grounded")), "ms": ms, "tok": r.get("usage", {}).get("prompt_tokens")}
    except Exception as e:
        return {"err": repr(e)[:200], "ms": ms}

MODELS = os.environ.get("MODELS", "clef-flash,clef,clef-2,clef-omni,deepseek-v4.1").split(",")
jobs = [(m, it, lang) for m in MODELS for it in items for lang in LANGS]
def run(j):
    m, it, lang = j
    try:
        out = deepseek(it, lang) if m == "deepseek-v4.1" else jev(it, lang) if m == "jev" else clef(m, it, lang)
    except Exception as e:
        out = {"err": repr(e)[:200]}
    return {"model": m, "id": it["id"], "lang": lang, "want_route": it["route"], "want_ground": it["grounded"], **out}
with cf.ThreadPoolExecutor(4) as ex:
    res = list(ex.map(run, jobs))
json.dump(res, open(D + os.environ.get("OUT", "router-results.json"), "w"), ensure_ascii=False, indent=1)
print("done", len(res), "errors", sum("err" in r for r in res))
