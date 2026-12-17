#!/usr/bin/env python3
"""temperature 对照（2026-12-16，总筹派、Owen 批）：同一份 v0-d messages，A = temperature 0，B = temperature 1 + top_p 1。

社区说法：「DeepSeek V4.1 Flash 在 temperature=0 时易出乱码，调到 1.0 好」。这里验第二条（system 本来就约 12k token，第一条不成立）。

    python3 docs/experiments/ai_hub_eval_20261216/temp_ab.py --run 1 [--only a1,a3] [--arms AB]
    python3 scripts/ai_hub_eval.py score ~/.classlive/eval/ai_hub_20261216/runs/tA-1.jsonl   # 照常打分

- messages：本机 `temp_ab/msgs_v0d.json`，由 cb601d9 的 `ai-ask.js` buildMessages / ASK_SYSTEM 生成（node import，不联网），
  和 v0-d 线上那份逐字一致（转录取本机 sessions/*.json，与种进服务器的同一份）。
- 打旧链路 `/v1/chat/completions`，测试码 + `X-ClassLive-Route: cc` + `X-ClassLive-Effort: off`，body 照 v0-d：
  deepseek-chat、max_tokens 2000、json_object、reasoning_effort off；只换 temperature / top_p。Worker 的 cmdChatBody 是 `{...body}`
  原样转给 CommandCode（handler.js），所以 temperature / top_p 到得了上游。回头不是 `cmd:200` 的不计分（不退 DeepSeek）。
- 每题先 A 后 B（下一题反过来），两臂同一时段交替跑，排除时段差。
- 额外记：引文 quote 逐字核对失败数（规整同 ai-ask.js 的 fold：NFKC、小写、非字母数字当空格）。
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

ARMS = {"A": {"temperature": 0}, "B": {"temperature": 1.0, "top_p": 1.0}}


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    s = "".join(ch if unicodedata.category(ch)[0] in "LN" else " " for ch in s)
    return " " + " ".join(s.split()) + " "


def ask(key: str, url: str, msgs: list, arm: dict, sid: str, lines: list) -> m.Answer:
    import httpx
    import llm_client
    headers = {**llm_client.headers(key, "ask"), "X-ClassLive-Route": "cc", "X-ClassLive-Effort": "off",
               "X-ClassLive-Header-Ms": "60000",               # 默认头超时 10 s，冷题（整节 12k 首次）会被判 cmd:timeout
               "content-type": "application/json"}
    body = {"model": "deepseek-chat", "max_tokens": 2000, "reasoning_effort": "off",
            "response_format": {"type": "json_object"}, "messages": msgs, **arm}
    a = m.Answer()
    t0 = time.monotonic()
    try:
        r = httpx.post(url, headers=headers, json=body, timeout=120)
    except Exception as e:                                           # noqa: BLE001
        a.error = f"net:{type(e).__name__}"; a.total_ms = int((time.monotonic() - t0) * 1000)
        return a
    a.total_ms = int((time.monotonic() - t0) * 1000)
    a.upstream = r.headers.get("x-classlive-up", "")
    if r.status_code != 200:
        a.error = f"http:{r.status_code}:{r.text[:160]}"
        return a
    d = r.json()
    u = d.get("usage") or {}
    a.usage = {"prompt": u.get("prompt_tokens", 0), "completion": u.get("completion_tokens", 0),
               "cached": u.get("prompt_cache_hit_tokens") or (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0,
               "reasoning": (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0}
    if not re.fullmatch(r"cmd:200", a.upstream):
        a.error = f"upstream:{a.upstream or '?'}"
        return a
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
    a.meta = {"quote_total": total, "quote_bad": bad, "finish": finish, **arm}
    return a


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--arms", default="AB")
    ap.add_argument("--gap", type=float, default=1.5)
    a = ap.parse_args()
    import llm_client
    from cloud_translator import load_test_key
    key = load_test_key()
    url = llm_client.base_for(key) + "/chat/completions"
    msgs = json.loads((m.DATA / "temp_ab" / "msgs_v0d.json").read_text(encoding="utf-8"))
    gold = {g["id"]: g for g in m.load_golden(m.DATA)}
    ids = [i for i in gold if i in msgs and (not a.only or i in a.only.split(","))]
    outs = {arm: m.DATA / "runs" / f"t{arm}-{a.run}.jsonl" for arm in a.arms}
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
            print(f"{arm} {i:4} {ans.total_ms:6d}ms up={ans.upstream:10} quote_bad={ans.meta.get('quote_bad')} {ans.error}",
                  flush=True)
            time.sleep(a.gap)
    return 0


if __name__ == "__main__":
    sys.exit(main())
