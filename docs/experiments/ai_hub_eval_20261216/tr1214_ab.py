#!/usr/bin/env python3
"""实时翻译换 1214 的速度 / 质量对照（2026-12-16，总筹派，次数由 Owen 在本窗口批）。本机直连 OpenRouter，不改线上。

    OR_KEY=... python3 docs/experiments/ai_hub_eval_20261216/tr1214_ab.py build      # 组 60 句请求（不联网）
    OR_KEY=... python3 docs/experiments/ai_hub_eval_20261216/tr1214_ab.py run [--only 0-5]
    python3 docs/experiments/ai_hub_eval_20261216/tr1214_ab.py report

- 请求体照网页端定稿句（web/src/lib/translate/stream.ts + static/core-py/rt.py build_request）：
  system = SYSTEM_PROMPT_CLOUD，user = prompt_core.user_content（ctx_chunk 10，前文 = 之前的定稿英文），
  cfg = {terms}（网页 = 个人 + 共享，上限 300；这里用本机 glossary/<课号>.txt 那门课的词）。
  stream、temperature 0.2、max_tokens = finalMaxTokens(en)，关思考 —— Worker fastLlmBody 再加 reasoning {enabled:false} + provider。
- 三组同时段轮换（每句 A/B/C 顺序轮转）：A 现行 v4.1-flash + FAST_LLM_ORDER（不含线上 800 ms 对冲到 DeepSeek 官方 —— 测试期不打官方）；
  B 1214 钉 together/spot；C 1214 钉 together。
- 量：首个中文字到达（从发请求起）、整句完成、usage / provider / cost（流里最后一块带 usage）。
- 课堂原文只进 ~/.classlive/eval/ai_hub_20261216/tr1214/，不进仓库。key 只读环境变量 OR_KEY，不打印。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import statistics as st
import sys
import time

HOME = pathlib.Path.home()
DATA = HOME / ".classlive/eval/ai_hub_20261216"
OUT = DATA / "tr1214"
CORE = HOME / "lecture-live-hub/web/static/core-py"
GLOSS = HOME / "lecture-live/glossary"
URL = "https://openrouter.ai/api/v1/chat/completions"
PICK = [("2026-11-27_120943_ECON10770", 300), ("2026-10-12_130857_SOC10020", 200), ("2026-11-05_130534_ECON10790", 250)]
N_PER = 20
ORDER_NOW = ["inference-net/fp8", "crusoe/fp8", "together"]
ARMS = {"A": {"model": "deepseek/deepseek-v4.1-flash", "provider": {"order": ORDER_NOW, "allow_fallbacks": True}},
        "B": {"model": "deepseek/deepseek-v4.1-flash-1214", "provider": {"order": ["together/spot"], "allow_fallbacks": False}},
        "C": {"model": "deepseek/deepseek-v4.1-flash-1214", "provider": {"order": ["together"], "allow_fallbacks": False}}}
CJK = re.compile(r"[一-鿿]")


def final_max_tokens(en: str) -> int:
    return max(220, min(400, round(len(en) * 0.75)))


def build() -> int:
    sys.path.insert(0, str(CORE))
    import rt
    reqs = []
    for stem, start in PICK:
        lines = json.loads((DATA / "sessions" / f"{stem}.json").read_text(encoding="utf-8"))
        course = stem.split("_")[-1]
        terms = [t.strip() for t in (GLOSS / f"{course}.txt").read_text(encoding="utf-8").splitlines()
                 if t.strip() and not t.startswith("#")][:300]
        for i in range(start, start + N_PER):
            en = lines[i]["en"]
            ctx = [ln["en"] for ln in lines[:i]]
            p = json.loads(rt.build_request(en, json.dumps(ctx), json.dumps({"terms": terms})))
            reqs.append({"k": f"{course}:{lines[i]['seq']}", "en": en, "zh_live": lines[i].get("zh", ""),
                         "system": p["system"], "user": p["user"], "max_tokens": final_max_tokens(en)})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "reqs.json").write_text(json.dumps(reqs, ensure_ascii=False), encoding="utf-8")
    print(len(reqs), "句；system", len(reqs[0]["system"]), "字，user 中位",
          st.median(len(r["user"]) for r in reqs), "字")
    return 0


def one(key: str, req: dict, arm: dict) -> dict:
    import httpx
    body = {"messages": [{"role": "system", "content": req["system"]}, {"role": "user", "content": req["user"]}],
            "stream": True, "max_tokens": req["max_tokens"], "temperature": 0.2,
            "reasoning": {"enabled": False}, "usage": {"include": True}, **arm}
    out = {"text": "", "first_tok_ms": None, "first_zh_ms": None, "total_ms": None, "error": "", "provider": "",
           "usage": {}, "finish": None}
    t0 = time.monotonic()
    try:
        with httpx.stream("POST", URL, json=body, timeout=30,
                          headers={"Authorization": f"Bearer {key}", "content-type": "application/json"}) as r:
            if r.status_code != 200:
                out["error"] = f"http:{r.status_code}:{r.read()[:160]!r}"
                return out
            for line in r.iter_lines():
                if not line.startswith("data: ") or line == "data: [DONE]":
                    continue
                try:
                    d = json.loads(line[6:])
                except ValueError:
                    continue
                if d.get("error"):
                    out["error"] = f"or:{str(d['error'])[:160]}"
                out["provider"] = d.get("provider") or out["provider"]
                if d.get("usage"):
                    out["usage"] = d["usage"]
                for ch in d.get("choices") or []:
                    piece = (ch.get("delta") or {}).get("content") or ""
                    if piece:
                        ms = int((time.monotonic() - t0) * 1000)
                        if out["first_tok_ms"] is None:
                            out["first_tok_ms"] = ms
                        out["text"] += piece
                        if out["first_zh_ms"] is None and CJK.search(out["text"]):
                            out["first_zh_ms"] = ms
                    if ch.get("finish_reason"):
                        out["finish"] = ch["finish_reason"]
    except Exception as e:                                           # noqa: BLE001
        out["error"] = f"net:{type(e).__name__}"
    out["total_ms"] = int((time.monotonic() - t0) * 1000)
    return out


def run(only: str) -> int:
    key = os.environ.get("OR_KEY", "").strip()
    if not key:
        sys.exit("缺 OR_KEY")
    reqs = json.loads((OUT / "reqs.json").read_text(encoding="utf-8"))
    lo, hi = (map(int, only.split("-")) if only else (0, len(reqs) - 1))
    path = OUT / "results.jsonl"
    done = set()
    if path.exists():
        done = {(json.loads(x)["k"], json.loads(x)["arm"]) for x in path.read_text(encoding="utf-8").splitlines()
                if x.strip() and not json.loads(x)["error"]}
    arms = list(ARMS)
    for n in range(lo, hi + 1):
        req = reqs[n]
        order = arms[n % 3:] + arms[:n % 3]                          # 三组轮转先后，排除「谁先发谁占便宜」
        for a in order:
            if (req["k"], a) in done:
                continue
            res = one(key, req, ARMS[a])
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"k": req["k"], "arm": a, **res}, ensure_ascii=False) + "\n")
            print(f"{a} {req['k']:16} zh1={res['first_zh_ms']} tot={res['total_ms']} up={res['provider']:10} "
                  f"cost={res['usage'].get('cost')} {res['finish']} {res['error']}", flush=True)
            time.sleep(0.5)
    return 0


def pct(xs: list, p: float):
    xs = sorted(x for x in xs if x is not None)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else None


def report() -> int:
    rows = [json.loads(x) for x in (OUT / "results.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    rows = list({(r["k"], r["arm"]): r for r in rows}.values())
    for a in ARMS:
        rs = [r for r in rows if r["arm"] == a]
        ok = [r for r in rs if not r["error"]]
        zh = [r["first_zh_ms"] for r in ok]
        empty = sum(1 for r in ok if not re.search(r"ZH:\s*\S", r["text"]))
        trunc = sum(1 for r in ok if r["finish"] == "length" or "EN:" not in r["text"])
        cost = [r["usage"].get("cost") for r in ok if r["usage"].get("cost") is not None]
        provs = {}
        for r in ok:
            provs[r["provider"]] = provs.get(r["provider"], 0) + 1
        print(f"{a} n={len(rs)} err={len(rs) - len(ok)} 首中文字 p50/p90/p99 {pct(zh, .5)}/{pct(zh, .9)}/{pct(zh, .99)} "
              f"整句 p50/p90 {pct([r['total_ms'] for r in ok], .5)}/{pct([r['total_ms'] for r in ok], .9)} "
              f"空回 {empty} 截断/缺EN {trunc} 每句 ${st.mean(cost) if cost else 0:.6f} {provs}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "run", "report"])
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    sys.exit({"build": build, "run": lambda: run(a.only), "report": report}[a.cmd]())
