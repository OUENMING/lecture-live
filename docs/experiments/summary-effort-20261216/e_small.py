"""任务 E：小类（seal / term / classify / keyentry）经 Worker 点名 cc、档位 off，各 20 次；
另每类 5 次 deepseek 直连作参照（生产现状）。test key，只读真课 sessions/ 与 glossary/，结果写 --out。

用法：ClassLive.app/Contents/MacOS/python docs/experiments/summary-effort-20261216/e_small.py --out <目录> [--n 20 --ref 5]
"""
import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
import httpx  # noqa: E402

import build_notes  # noqa: E402
import classify  # noqa: E402
import cloud_translator  # noqa: E402
import llm_client  # noqa: E402
import semantic_seal  # noqa: E402

LIVE = Path.home() / "lecture-live"
SESS = ["2026-11-27_120943_ECON10770", "2026-11-17_145925_ECON10740",
        "2026-11-09_111326_SOC10020", "2026-11-05_130534_ECON10790"]
COURSES = {c: (LIVE / "glossary" / f"{c}.txt").read_text(encoding="utf-8").splitlines()[0].lstrip("# ").strip()
           for c in ["ECON10770", "ECON10740", "SOC10020", "ECON10790", "ECON10730"]}   # 真课名（glossary 头行）


def en_lines(sid):
    t = (LIVE / "sessions" / f"{sid}.md").read_text(encoding="utf-8")
    return [m.group(1).strip() for m in re.finditer(r"\*\*EN\*\*: (.+)", t)]


def cases(rng, n):
    out = {"seal": [], "term": [], "classify": [], "keyentry": []}
    for i in range(n):
        lines = en_lines(SESS[i % len(SESS)])
        j = rng.randrange(0, max(1, len(lines) - 6))
        words = re.sub(r"[^\w\s'-]", " ", " ".join(lines[j:j + 4]).lower()).split()[:40]
        out["seal"].append(("seal", semantic_seal._SYSTEM, " ".join(f"{k}:{w}" for k, w in enumerate(words)), 100,
                            {"words": len(words)}))
    terms = []
    for c in ["ECON10770", "ECON10740", "ECON10790", "SOC10020"]:
        g = [x.strip() for x in (LIVE / "glossary" / f"{c}.txt").read_text(encoding="utf-8").splitlines()
             if x.strip() and not x.startswith("#")]
        terms += rng.sample(g, min(len(g), n // 4 + 1))
    for t in terms[:n]:
        out["term"].append(("term", build_notes.SYS_LOOKUP, t, 400, {"term": t}))
    for i in range(n):
        if i % 5 == 4:   # 无关正文：期望答空（4 节课各 4 次 + 无关 4 次）
            head, want = (ROOT / "README.md").read_text(encoding="utf-8")[i * 50:i * 50 + 1500], ""
        else:
            sid = SESS[(i - i // 5) % len(SESS)]
            lines = en_lines(sid)
            j = rng.randrange(0, max(1, len(lines) - 30))
            head, want = "\n".join(lines[j:j + 30])[:1500], sid.rsplit("_", 1)[1]
        out["classify"].append(("classify", classify.SYS, classify.build_prompt(head, COURSES), classify.MAX_TOKENS,
                                {"want": want}))
    for _ in range(n):
        out["keyentry"].append(("keyentry", 'Reply with JSON: {"ok": true}', "ping", 16, {}))
    return out


def judge(cls, obj, meta):
    if not isinstance(obj, dict):
        return False, "notdict"
    if cls == "seal":
        e = obj.get("ends")
        ok = isinstance(e, list) and all(isinstance(i, int) and 0 <= i < meta["words"] for i in e)
        return ok, f"ends={e}"
    if cls == "term":
        return "known" in obj, f"known={obj.get('known')} type={obj.get('type')}"
    if cls == "classify":
        got = str(obj.get("course") or "").strip()
        return got == meta["want"], f"got={got!r} want={meta['want']!r}"
    return obj.get("ok") is True, json.dumps(obj, ensure_ascii=False)[:40]


def one(key, case, route, effort):
    cls, system, user, mt, meta = case
    h = llm_client.headers(key, cls)
    h["X-ClassLive-Route"] = route
    if effort:
        h["X-ClassLive-Effort"] = effort
    payload = {"model": "deepseek-flash", "stream": False, "max_tokens": mt, "temperature": 0.0,
               "thinking": {"type": "disabled"}, "response_format": {"type": "json_object"},
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    t0 = time.time()
    try:
        r = httpx.post(f"{llm_client.base_for(key)}/chat/completions", headers=h, json=payload, timeout=40)
        ms = int((time.time() - t0) * 1000)
        up = r.headers.get("x-classlive-up", "")
        if r.status_code != 200:
            return {"cls": cls, "route": route, "ms": ms, "status": r.status_code, "up": up, "ok": False, "why": r.text[:80]}
        j = r.json()
        ch = (j.get("choices") or [{}])[0]
        u = j.get("usage") or {}
        rt = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
        try:
            obj = json.loads(ch["message"]["content"])
        except Exception:  # noqa: BLE001
            obj = None
        ok, why = judge(cls, obj, meta)
        return {"cls": cls, "route": route, "ms": ms, "status": 200, "up": up, "ok": ok, "why": why,
                "finish": ch.get("finish_reason"), "rtok": rt, "ctok": u.get("completion_tokens")}
    except Exception as e:  # noqa: BLE001
        return {"cls": cls, "route": route, "ms": int((time.time() - t0) * 1000), "status": 0, "up": "",
                "ok": False, "why": f"{type(e).__name__}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--ref", type=int, default=5)
    ap.add_argument("--gap", type=float, default=1.5)
    ap.add_argument("--effort", default="off", help="cc 臂的档位（off / low / …）")
    ap.add_argument("--only", default="", help="只跑这些类，逗号分隔")
    a = ap.parse_args()
    key = cloud_translator.load_test_key()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cs = cases(random.Random(20261216), a.n)
    rows, fails = [], 0
    with (out / "calls.jsonl").open("a", encoding="utf-8") as f:
        for cls, lst in cs.items():
            if a.only and cls not in a.only.split(","):
                continue
            plan = [(c, "cc", a.effort) for c in lst] + [(c, "deepseek", "") for c in lst[:a.ref]]
            for c, route, eff in plan:
                r = one(key, c, route, eff)
                r["effort"] = a.effort
                rows.append(r)
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                f.flush()
                fails = 0 if r["status"] == 200 else fails + 1
                if fails >= 4:
                    print("连续 4 次非 200，停", r)
                    return 2
                time.sleep(a.gap)
            print(cls, "done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
