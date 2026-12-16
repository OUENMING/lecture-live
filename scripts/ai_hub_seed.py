#!/usr/bin/env python3
"""把 golden 用的真课以 **test1 码** 灌成网页会话（AI 中心 v0 判据集，2026-12-16）。

    ClassLive.app/Contents/MacOS/python scripts/ai_hub_seed.py [--dry-run] [--only <stem>]

为什么：`POST /v1/ai/ask` 只能问请求码名下的课；golden 问的是作者的真课，得先在 test1 名下建一份。
读：~/.classlive/eval/ai_hub_20261216/sessions/<stem>.json（`[{seq, t, en, zh}]`，判据集会话解析好的，
    seq = .md 里第几个句块，从 1 起；**原样照用，不重切句**）。
写：服务器上 test1 的网页会话（开课 → 按 seq PUT 逐句，state=final → 下课 level:"none" = 不建笔记任务、
    不调模型）；本机 ~/.classlive/eval/ai_hub_seed.json（`{stem: session_id}`，已灌过的跳过 = 可重跑）。
花费：0 次模型调用；每节 1 + ⌈句数 / 批⌉ + 1 次请求。课堂原文不进仓库（这份脚本里没有）。
跑之前先 `python3 tools/clweb.py` 确认没人在上课（总筹 12-16）。
批大小：最长那节用 3 句一批（模拟真课的碎批，量 Worker 冷读整节的耗时），其余 10 句（网页客户端默认）。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

EVAL = pathlib.Path.home() / ".classlive/eval"
SRC = EVAL / "ai_hub_20261216/sessions"
MAP = EVAL / "ai_hub_seed.json"
ORIGIN = "https://class.bldcam.page"
INSTALL = "a1b05eed0000000000000000000a1b05"      # 固定一枚，免得占满 test1 的网页设备名额
SMALL_BATCH_STEM = "2026-11-27_120943_ECON10770"   # 量冷读用：3 句一批
BATCH_SMALL, BATCH = 3, 10


def _course(stem: str) -> str:
    """「ZZTEST ECON10770 11-27」：**不用真课号**（总筹 12-16）—— 真课号会进同课回顾、认课词池、共享术语池，
    污染真用户的推荐与统计。golden 与会话的对照靠 ai_hub_seed.json，不靠课名。"""
    d = stem.split("_")[0]
    return f"ZZTEST {stem.rsplit('_', 1)[-1]} {d[5:]}"


def _started_at(stem: str) -> str:
    d, hms = stem.split("_")[:2]                     # 2026-11-27 / 120943（都柏林本地时间，冬令时 = UTC）
    return f"{d}T{hms[:2]}:{hms[2:4]}:{hms[4:6]}Z"


def _class_s(stem: str, t) -> float:
    """判据集的 t 是句块抬头的墙钟 `HH:MM:SS` → 课内秒（减去开课时刻；过了午夜加一天）。数字原样当课内秒。"""
    if isinstance(t, (int, float)):
        return float(t)
    h, m, s = (int(x) for x in str(t).split(":"))
    hms = stem.split("_")[1]
    d = (h * 3600 + m * 60 + s) - (int(hms[:2]) * 3600 + int(hms[2:4]) * 60 + int(hms[4:6]))
    return float(d if d >= 0 else d + 86400)


def _client(key: str):
    import httpx
    import llm_client
    base = llm_client.base_for(key).rsplit("/v1", 1)[0]
    h = {"Authorization": f"Bearer {key}", "X-ClassLive-Client": "web", "Origin": ORIGIN,
         "X-ClassLive-Install": INSTALL, "X-ClassLive-TZ": "Europe/Dublin", "Content-Type": "application/json"}
    c = httpx.Client(base_url=base, headers=h, timeout=30)

    def call(method: str, path: str, body=None, tries: int = 4):
        for i in range(tries):
            r = c.request(method, path, json=body)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(float(r.headers.get("retry-after") or 2 ** i))
                continue
            return r
        return r
    return call


def seed_one(call, stem: str, rows: list[dict], batch: int) -> str:
    r = call("POST", "/v1/web/session", {"course": _course(stem), "started_at": _started_at(stem),
                                         "tz": "Europe/Dublin"})
    r.raise_for_status()
    sid = r.json()["session_id"]
    for i in range(0, len(rows), batch):
        chunk = [{"seq": x["seq"], "t": _class_s(stem, x["t"]), "en": x["en"], "zh": x.get("zh") or "",
                  "state": "final", "src": "asr"} for x in rows[i:i + batch]]
        r = call("PUT", f"/v1/web/session/{sid}/lines", {"lines": chunk})
        if r.status_code != 200:
            raise RuntimeError(f"{stem} PUT seq {chunk[0]['seq']}: {r.status_code} {r.text[:120]}")
    last = rows[-1]["seq"]
    if r.json().get("confirmed_seq") != last:
        raise RuntimeError(f"{stem}: confirmed_seq {r.json().get('confirmed_seq')} != {last}")
    r = call("POST", f"/v1/web/session/{sid}/end",
             {"ended_at": int(time.time() * 1000), "lines_total": len(rows), "level": "none"})
    if r.status_code not in (200, 202):
        raise RuntimeError(f"{stem} end: {r.status_code} {r.text[:120]}")
    return sid


def spot_check(call, sid: str, rows: list[dict], picks: list[int]) -> list[str]:
    """服务器上 seq=N 的 en 与本地逐字比对；回不一致的描述（空 = 全对）。"""
    want = {x["seq"]: x["en"] for x in rows}
    got: dict[int, str] = {}
    after = 0
    while True:
        r = call("GET", f"/v1/web/session/{sid}/lines?after={after}&limit=1000")
        r.raise_for_status()
        d = r.json()
        for ln in d.get("lines", []):
            got[ln["seq"]] = ln["en"]
        if "next_after" not in d:
            break
        after = d["next_after"]
    bad = [f"seq {n}: 服务器 {got.get(n)!r} ≠ 本地 {want[n]!r}" for n in picks if got.get(n) != want[n]]
    if len(got) != len(want):
        bad.append(f"句数：服务器 {len(got)} ≠ 本地 {len(want)}")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only")
    a = ap.parse_args(argv)
    import cloud_translator
    key = cloud_translator.load_test_key()
    if not key:
        print("没有 test key（~/.classlive/test-key）")
        return 2
    done = json.loads(MAP.read_text()) if MAP.exists() else {}
    files = sorted(SRC.glob("*.json"))
    if a.only:
        files = [f for f in files if f.stem == a.only]
    call = None if a.dry_run else _client(key)
    for f in files:
        stem = f.stem
        rows = json.loads(f.read_text())
        assert [x["seq"] for x in rows] == list(range(1, len(rows) + 1)), f"{stem}: seq 不连续"
        batch = BATCH_SMALL if stem == SMALL_BATCH_STEM else BATCH
        n_req = 2 + -(-len(rows) // batch)
        if stem in done:
            print(f"跳过 {stem}（已灌：{done[stem]}）")
            continue
        print(f"{stem}: {len(rows)} 句，{batch} 句一批，约 {n_req} 次请求", flush=True)
        if a.dry_run:
            continue
        sid = seed_one(call, stem, rows, batch)
        picks = sorted({1, len(rows) // 2, len(rows)})
        bad = spot_check(call, sid, rows, picks)
        print(f"  → {sid}；抽查 seq {picks}：{'逐字相同' if not bad else '; '.join(bad)}", flush=True)
        if bad:
            return 1
        done[stem] = sid
        MAP.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        time.sleep(5)                                 # 每节之间停一下，别跟真课抢 DO
    return 0


if __name__ == "__main__":
    sys.exit(main())
