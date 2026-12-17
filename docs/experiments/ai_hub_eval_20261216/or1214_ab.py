#!/usr/bin/env python3
"""OpenRouter 上 V4.1 Flash 现行 vs 1214 对照（2026-12-16，总筹派、Owen 在本窗口批次数）。不经 Worker，本机直连 OpenRouter。

    OR_KEY=... python3 docs/experiments/ai_hub_eval_20261216/or1214_ab.py --run 1 [--only a1] [--arms AB]
    python3 scripts/ai_hub_eval.py score ~/.classlive/eval/ai_hub_20261216/runs/oA-1.jsonl

- messages：`temp_ab/msgs_head94181f5.json`，由 94181f5（线上现行）ai-ask.js 的 buildMessages / ASK_SYSTEM 生成（node import，不联网）。
- body：temperature 0、reasoning {enabled:false}、max_tokens 2000、json_object、usage {include:true}（回包带 cost）。
  A = deepseek/deepseek-v4.1-flash，provider order 照线上 FAST_LLM_ORDER_DEFAULT（inference-net/fp8, crusoe/fp8, together），allow_fallbacks；
  B = deepseek/deepseek-v4.1-flash-1214，provider.ignore ["DeepSeek"]，其余 OR 默认路由。
- 每题 A、B 各一次，下一题先后反过来。记回包 provider、usage（含 reasoning_tokens）、cost；引文逐字核对同 temp_ab。
- key 只从环境变量 OR_KEY 读，从不打印。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
import time
import unicodedata
from dataclasses import asdict

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
import ai_hub_eval as m  # noqa: E402

ARMS = {"A": {"model": "deepseek/deepseek-v4.1-flash",
              "provider": {"order": ["inference-net/fp8", "crusoe/fp8", "together"], "allow_fallbacks": True}},
        "B": {"model": "deepseek/deepseek-v4.1-flash-1214", "provider": {"ignore": ["DeepSeek"]}},
        # 12-16 第二轮：1214 钉死单家（按热问 10.8k 入 / 8.6k 命中 / 410 出估算最便宜的两家）
        "C": {"model": "deepseek/deepseek-v4.1-flash-1214", "provider": {"order": ["modelrun/fp4"], "allow_fallbacks": False}},
        "D": {"model": "deepseek/deepseek-v4.1-flash-1214", "provider": {"order": ["together/spot"], "allow_fallbacks": False}},
        # 12-16 第三轮：DeepInfra 直连（Owen 自己的 key / 预充余额，不经 OpenRouter）
        "E": {"model": "deepseek-ai/DeepSeek-V4.1-Flash-1214", "_url": "https://api.deepinfra.com/v1/openai/chat/completions",
              "_key_env": "DI_KEY", "reasoning_effort": "none"}}
URL = "https://openrouter.ai/api/v1/chat/completions"


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    s = "".join(ch if unicodedata.category(ch)[0] in "LN" else " " for ch in s)
    return " " + " ".join(s.split()) + " "


def ask(key: str, url: str, msgs: list, arm: dict, sid: str, lines: list) -> m.Answer:
    import httpx
    import os
    if arm.get("_url"):                                   # 直连非 OR 的上游：自己的地址 / key，不带 OR 专有字段
        url, key = arm["_url"], os.environ.get(arm["_key_env"], "")
        extra = {}
    else:
        extra = {"reasoning": {"enabled": False}, "usage": {"include": True}}
    headers = {"Authorization": f"Bearer {key}", "content-type": "application/json"}
    body = {"temperature": 0, "max_tokens": 2000, "response_format": {"type": "json_object"}, "messages": msgs,
            **extra, **{k: v for k, v in arm.items() if not k.startswith("_")}}
    a = m.Answer()
    t0 = time.monotonic()
    try:
        r = httpx.post(url, headers=headers, json=body, timeout=120)
    except Exception as e:                                           # noqa: BLE001
        a.error = f"net:{type(e).__name__}"; a.total_ms = int((time.monotonic() - t0) * 1000)
        return a
    a.total_ms = int((time.monotonic() - t0) * 1000)
    if r.status_code != 200:
        a.error = f"http:{r.status_code}:{r.text[:160]}"
        return a
    d = r.json()
    if d.get("error"):
        a.error = f"or:{str(d['error'])[:160]}"
        return a
    a.upstream = str(d.get("provider") or ("DeepInfra" if arm.get("_url") else "?"))
    u = d.get("usage") or {}
    a.usage = {"prompt": u.get("prompt_tokens", 0), "completion": u.get("completion_tokens", 0),
               "cached": u.get("prompt_cache_hit_tokens") or (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0,
               "reasoning": (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0}
    cost = u.get("cost") if u.get("cost") is not None else u.get("estimated_cost")
    content = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    finish = (d.get("choices") or [{}])[0].get("finish_reason")
    try:
        j = json.loads(content)
    except Exception:                                                # noqa: BLE001
        a.error = f"json:{finish}:{content[:80]!r}"
        return a
    en = {ln["seq"]: fold(ln["en"]) for ln in lines}
    bad = total = 0
    for seg in j.get("segments") or []:
        cites = []
        for c in seg.get("cites") or []:
            try:
                s = int(c.get("seq"))
            except Exception:                                        # noqa: BLE001
                continue
            total += 1
            q = fold(c.get("quote", ""))
            if q.strip() == "" or q not in en.get(s, ""):
                bad += 1
            cites.append([sid, s, s])
        a.segments.append({"text": str(seg.get("text", "")), "cites": cites})
        a.cites += cites
    a.text = "".join(sg["text"] for sg in a.segments)
    a.not_covered = j.get("found") is False
    a.meta = {"quote_total": total, "quote_bad": bad, "finish": finish, "model": arm["model"], "provider": a.upstream,
              "cost": cost, "native_finish": (d.get("choices") or [{}])[0].get("native_finish_reason")}
    return a


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--arms", default="AB")
    ap.add_argument("--gap", type=float, default=1.5)
    a = ap.parse_args()
    import os
    key = os.environ.get("OR_KEY", "").strip()
    if not key:
        sys.exit("缺 OR_KEY")
    url = URL
    msgs = json.loads((m.DATA / "temp_ab" / "msgs_head94181f5.json").read_text(encoding="utf-8"))
    gold = {g["id"]: g for g in m.load_golden(m.DATA)}
    ids = [i for i in gold if i in msgs and (not a.only or i in a.only.split(","))]
    outs = {arm: m.DATA / "runs" / f"o{arm}-{a.run}.jsonl" for arm in a.arms}
    done = {arm: {json.loads(x)["id"] for x in p.read_text(encoding="utf-8").splitlines()
                  if x.strip() and not json.loads(x).get("error")}
            if p.exists() else set() for arm, p in outs.items()}   # 出错的那题续跑时重问（score 以最后一条为准）
    for n, i in enumerate(ids):
        sid = gold[i]["scope"][0]
        lines = m.load_lines(m.DATA, sid)
        order = list(a.arms) if n % 2 == 0 else list(reversed(a.arms))
        for arm in order:
            if i in done[arm]:
                continue
            for wait in (0, 30, 60, 120):                  # 429 退避（只等，不换上游）
                time.sleep(wait)
                ans = ask(key, url, msgs[i], ARMS[arm], sid, lines)
                if not str(ans.error).startswith("http:429"):
                    break
            with outs[arm].open("a", encoding="utf-8") as f:
                f.write(json.dumps({"id": i, **asdict(ans)}, ensure_ascii=False) + "\n")
            print(f"{arm} {i:4} {ans.total_ms:6d}ms up={ans.upstream:14} cost={ans.meta.get('cost')} quote_bad={ans.meta.get('quote_bad')} {ans.error}",
                  flush=True)
            time.sleep(a.gap)
    return 0


if __name__ == "__main__":
    sys.exit(main())
