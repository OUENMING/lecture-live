#!/usr/bin/env python3
"""问答出图 V0 跑量器（2026-12-18）：golden → Jev / Flash / 单文件 HTML 三档 → 原始回包 jsonl。判分在 web/scripts/visual-eval.ts。

    python3 scripts/ai_visual_eval.py bundle                       # 调 TS 打包系统提示 + strict schema（不联网）
    python3 scripts/ai_visual_eval.py plan                         # 精确调用次数 + token / 花费估算（不联网）
    python3 scripts/ai_visual_eval.py selftest                     # 造满分 / 全不出两份假回包，验判分器（不联网）
    python3 scripts/ai_visual_eval.py run --arm jev|flash|html --name <跑次> [--limit N] [--only id,…] --yes
    python3 scripts/ai_visual_eval.py render runs/<跑次>.jsonl     # C 档：无头 Edge 离线渲染，记报错 + 截图

数据（课堂原文、golden、回包、截图）**只放本机** `~/.classlive/eval/ai_visual_20261217/`（`--data` 可改），不进仓库。
说明见 docs/experiments/ai_visual_20261217/README.md。

花钱的只有 `run`，而且必须带 `--yes`：
- **只用 test key**（`cloud_translator.load_test_key()`，test1 通行码，不回落作者自己的码），经 Worker：
  Flash / HTML 打 `/v1/chat/completions`，头 `X-ClassLive-Route: openrouter` + `X-ClassLive-Effort: off`（测试码才认）；
  Jev 打 `/v1/jev`。不走 DeepSeek 官方：回包头 `x-classlive-up` 里出现 deepseek 立刻停跑。
- 预算闸：本机 runs/ 下所有回包的 `usage.cost` 加上 Jev 估价，超过 `--budget`（默认 1 美元）就停。
- 断点续跑：同一 `--name` 已有的题跳过。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import statistics
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = pathlib.Path(os.path.expanduser("~/.classlive/eval/ai_visual_20261217"))
WEB = ROOT / "web"
MODEL = "deepseek-flash"              # Worker 白名单里的名字；OpenRouter 那头 Worker 钉成 deepseek/deepseek-v4.1-flash
JEV_COST = 0.0002                     # 每次调用约价（docs/experiments/genui_router_20261215 与 keypoints 实测口径）
#: OpenRouter deepseek/deepseek-v4.1-flash，Worker 的供应商顺序（FAST_LLM_ORDER_DEFAULT）三家，美元 / 百万 token（入, 出）。
#: 2026-12-18 查 https://openrouter.ai/api/v1/models/deepseek/deepseek-v4.1-flash/endpoints；三家都标了 structured_outputs。
PRICES = {"inference-net/fp8": (0.103, 0.60), "crusoe/fp8": (0.2117, 0.876), "together": (0.30, 1.20)}
FLASH_MAX_TOKENS = 2000
HTML_MAX_TOKENS = 6000
FLASH_OUT_GUESS = 900                 # 估价用：一张 spec 的输出 token（关思考）；genui 填槽实测 114–458，这里取宽
HTML_OUT_GUESS = 4000
#: C 档 20 题：每科 2–3 道该出图的题，kind 各种都有
HTML_IDS = ["e01", "e03", "e06", "p01", "p02", "p06", "p07", "m02", "m03", "m07",
            "s01", "s04", "c03", "c07", "b01", "b02", "h01", "h06", "l02", "l04"]

JEV_FIT = ("Would showing the student a figure (a plot, a formula with sliders, a flow chart, a comparison table, "
           "worked steps, or a quiz) built only from what the lecturer says in the excerpt answer the student's "
           "question better than a short text reply? Answer no if the question is administrative, only asks for a "
           "definition or opinion, rests on a false premise, or the excerpt lacks the content needed.")
JEV_KIND = {
    "plot": "a function plot (curves on axes, optionally with sliders)",
    "formula": "a formula with sliders that computes a result",
    "flow": "a flow chart of stages or causes connected by arrows",
    "compare": "a side-by-side comparison table",
    "steps": "numbered worked derivation or calculation steps",
    "quiz": "a multiple-choice quiz question that tests understanding",
}
HTML_SYSTEM = ("你给大学课堂问答做一张单文件 HTML 交互图。要求：只用内联 CSS 和 JS，不许任何外链、字体、CDN、图片地址，不许联网；"
               "数字、函数、例子只用上下文里老师说的，不编；宽度不超过 720px，深色背景；文字用中文；"
               "只输出 HTML 本身，从 <!DOCTYPE html> 开始，不要 Markdown 代码块。")


# ---------------------------------------------------------------- 本机数据
def load_golden(data: pathlib.Path) -> list[dict]:
    return json.loads((data / "golden-v1.json").read_text(encoding="utf-8"))


def load_bundle(data: pathlib.Path) -> dict:
    p = data / "bundle.json"
    if not p.exists():
        raise SystemExit(f"缺 {p}：先跑 `python3 scripts/ai_visual_eval.py bundle`")
    return json.loads(p.read_text(encoding="utf-8"))


def user_for(ctx: list[dict], q: str) -> str:
    """与 registry.ts 的 userFor 逐字相同（tests/ai/visual-registry.test.ts 钉着那边；这里由 selftest 对一下）。"""
    lines = "\n".join("[#%d] %s" % (c["seq"], re.sub(r"\s+", " ", c["text"]).strip()) for c in ctx)
    return f"上下文（老师原话，每句开头是句号）：\n{lines}\n\n学生问题：{q.strip()}"


def jev_state(it: dict) -> str:
    lines = "\n".join(f"[{c['seq']}] {c['text']}" for c in it["ctx"])
    return f"Lecture excerpt (numbered lines, from a university lecture):\n{lines}\n\nStudent question: {it['q']}"


def jev_questions() -> tuple[dict, list[str]]:
    keys = ["FIT", *JEV_KIND]
    qs = {"S1": {"type": "noul", "instructions": JEV_FIT}}
    for i, k in enumerate(JEV_KIND, start=2):
        qs[f"S{i}"] = {"type": "noul", "instructions":
                       f"Would {JEV_KIND[k]} be the best figure to answer the student's question from this excerpt?"}
    return qs, keys


def est_tokens(s: str) -> int:
    """粗估：CJK 约 0.7 token / 字，其余约 0.3 token / 字符（DeepSeek 分词，偏宽）。"""
    cjk = sum(1 for ch in s if "\u3000" <= ch <= "\u9fff" or "\uff00" <= ch <= "\uffef")
    return int(cjk * 0.7 + (len(s) - cjk) * 0.3) + 8


# ---------------------------------------------------------------- 不联网的几步
def cmd_bundle(args) -> int:
    out = args.data / "bundle.json"
    r = subprocess.run(["node", "--import", "tsx", "scripts/visual-eval.ts", "bundle", str(out)], cwd=WEB)
    return r.returncode


def cmd_plan(args) -> int:
    golden = load_golden(args.data)
    b = load_bundle(args.data)
    sys_t = est_tokens(b["system"])
    schema_t = est_tokens(json.dumps(b["schema"], ensure_ascii=False))
    users = [est_tokens(user_for(it["ctx"], it["q"])) for it in golden]
    html_users = [est_tokens(user_for(it["ctx"], it["q"])) for it in golden if it["id"] in HTML_IDS]
    n_f, n_h, n_j = len(golden), len(html_users), len(golden)
    in_f = n_f * (sys_t + schema_t) + sum(users)            # 偏宽：假设供应商把 schema 也塞进提示词
    out_f = n_f * FLASH_OUT_GUESS
    in_h = n_h * est_tokens(HTML_SYSTEM) + sum(html_users)
    out_h = n_h * HTML_OUT_GUESS
    print(f"golden {len(golden)} 条；系统提示约 {sys_t} token（{b['system_chars']} 字符），schema 约 {schema_t} token；"
          f"用户消息中位约 {int(statistics.median(users))} token")
    print("\n| 档 | 调用次数 | 输入 token（估） | 输出 token（估，上限） |\n|---|---|---|---|")
    print(f"| ① Jev（/v1/jev，每题 1 次 × 7 问：要不要图 + 6 种图） | {n_j} | — | — |")
    print(f"| ② Flash 一次调用（json_schema strict，关思考） | {n_f} | {in_f:,} | {out_f:,}（max_tokens {FLASH_MAX_TOKENS}） |")
    print(f"| C 档 单文件 HTML（Flash，关思考） | {n_h} | {in_h:,} | {out_h:,}（max_tokens {HTML_MAX_TOKENS}） |")
    print(f"| 合计 | {n_j + n_f + n_h} | | |")
    print("\n估价（美元；Worker 让 OpenRouter 在下面三家里排单，按最贵一家算上限）：")
    for prov, (pi, po) in PRICES.items():
        cost = (in_f + in_h) / 1e6 * pi + (out_f + out_h) / 1e6 * po + n_j * JEV_COST
        print(f"- 全走 {prov}：${cost:.3f}")
    worst = max((in_f + in_h) / 1e6 * pi + (out_f + out_h) / 1e6 * po for pi, po in PRICES.values()) + n_j * JEV_COST
    worst_cap = max((in_f + in_h) / 1e6 * pi + (n_f * FLASH_MAX_TOKENS + n_h * HTML_MAX_TOKENS) / 1e6 * po
                    for pi, po in PRICES.values()) + n_j * JEV_COST
    print(f"\n上限：按估的输出 ${worst:.2f}；输出全打满 max_tokens ${worst_cap:.2f}（预算闸 ${args.budget:.2f}）")
    return 0


def cmd_selftest(args) -> int:
    """满分回包（fit 题出 best kind 的例子、refs 清空；不该出的题 fit=false）应得 100%；全不出应漏出 100%。"""
    golden = load_golden(args.data)
    out = subprocess.run(["node", "--import", "tsx", "-e",
                          "import {KINDS} from './src/lib/visual/registry.ts';"
                          "console.log(JSON.stringify(Object.fromEntries(Object.entries(KINDS).map(([k,v])=>[k,v.example]))))"],
                         cwd=WEB, capture_output=True, text=True, check=True).stdout
    ex = json.loads(out)
    oracle, never = [], []
    for it in golden:
        lab = it["label"]
        if lab["fit"]:
            v = dict(ex[lab["best"]])
            v["refs"] = []
            body = {"fit": True, "reason": "", "visual": v}
        else:
            body = {"fit": False, "reason": lab.get("premise", "用图讲不清"), "visual": None}
        oracle.append({"id": it["id"], "arm": "flash", "status": 200, "ms": 1, "content": json.dumps(body, ensure_ascii=False)})
        never.append({"id": it["id"], "arm": "flash", "status": 200, "ms": 1,
                      "content": json.dumps({"fit": False, "reason": "x", "visual": None})})
    d = args.data / "runs"
    d.mkdir(parents=True, exist_ok=True)
    for name, rows in (("_selftest-oracle", oracle), ("_selftest-never", never)):
        (d / f"{name}.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        print(f"\n======== {name}")
        subprocess.run(["node", "--import", "tsx", "scripts/visual-eval.ts", "score",
                        str(args.data / "golden-v1.json"), str(d / f"{name}.jsonl")], cwd=WEB, check=True)
    return 0


# ---------------------------------------------------------------- 联网（花钱）
def spent(data: pathlib.Path) -> float:
    tot = 0.0
    for p in (data / "runs").glob("*.jsonl"):
        if p.name.startswith("_selftest"):
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            tot += (r.get("usage") or {}).get("cost") or 0.0
            if r.get("arm") == "jev" and r.get("status") == 200:
                tot += JEV_COST
    return tot


def cmd_run(args) -> int:
    if not args.yes:
        raise SystemExit("这一步花钱：总筹回「跑」之后再加 --yes")
    import httpx
    sys.path.insert(0, str(ROOT))
    import llm_client
    from cloud_translator import load_test_key
    key = load_test_key()
    base = llm_client.base_for(key)
    golden = load_golden(args.data)
    if args.arm == "html":
        golden = [it for it in golden if it["id"] in HTML_IDS]
    if args.only:
        keep = set(args.only.split(","))
        golden = [it for it in golden if it["id"] in keep]
    out = args.data / "runs" / f"{args.name}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {json.loads(x)["id"] for x in out.read_text(encoding="utf-8").splitlines()} if out.exists() else set()
    todo = [it for it in golden if it["id"] not in done][: args.limit or None]
    bundle = load_bundle(args.data) if args.arm == "flash" else None
    qs, keys = jev_questions()
    print(f"{args.arm}：{len(todo)} 题（已有 {len(done)}），已花 ${spent(args.data):.4f}，预算 ${args.budget:.2f}")
    for i, it in enumerate(todo, 1):
        if spent(args.data) > args.budget:
            print("超预算，停")
            return 2
        rec = {"id": it["id"], "arm": args.arm}
        t0 = time.monotonic()
        try:
            if args.arm == "jev":
                h = llm_client.headers(key)
                r = httpx.post(base + "/jev", headers=h, timeout=90,
                               json={"state": jev_state(it), "questions": qs})
                rec.update(status=r.status_code, up=r.headers.get("x-classlive-up", ""))
                if r.status_code == 200:
                    ans = (r.json() or {}).get("answers") or {}
                    rec["answers"] = {k: (ans.get(f"S{j}") or {}).get("noul") for j, k in enumerate(keys, start=1)}
                else:
                    rec["error"] = r.text[:300]
            else:
                h = llm_client.headers(key, call_class="visual")
                h["X-ClassLive-Route"] = "openrouter"
                h["X-ClassLive-Effort"] = "off"
                if args.arm == "flash":
                    body = {"model": MODEL, "max_tokens": FLASH_MAX_TOKENS, "temperature": 0,
                            "messages": [{"role": "system", "content": bundle["system"]},
                                         {"role": "user", "content": user_for(it["ctx"], it["q"])}],
                            "response_format": {"type": "json_schema",
                                                "json_schema": {"name": "visual_answer", "strict": True, "schema": bundle["schema"]}},
                            # 测试码才认：Worker 合并进它拼的 provider（顺序 / allow_fallbacks 照旧），只让支持 json_schema 的供应商接单
                            "provider": {"require_parameters": True},
                            "usage": {"include": True}}
                else:
                    body = {"model": MODEL, "max_tokens": HTML_MAX_TOKENS, "temperature": 0,
                            "messages": [{"role": "system", "content": HTML_SYSTEM},
                                         {"role": "user", "content": user_for(it["ctx"], it["q"])}],
                            "usage": {"include": True}}
                r = httpx.post(base + "/chat/completions", headers=h, json=body, timeout=180)
                rec.update(status=r.status_code, up=r.headers.get("x-classlive-up", ""))
                if r.status_code == 200:
                    j = r.json()
                    rec["provider"] = j.get("provider", "")
                    rec["usage"] = j.get("usage") or {}
                    rec["content"] = ((j.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                    rec["finish"] = (j.get("choices") or [{}])[0].get("finish_reason")
                else:
                    rec["error"] = r.text[:300]
        except Exception as e:                                        # noqa: BLE001
            rec.update(status=0, error=f"{type(e).__name__}: {e}"[:300])
        rec["ms"] = int((time.monotonic() - t0) * 1000)
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"[{i}/{len(todo)}] {it['id']} {rec['status']} {rec.get('up', '')} {rec.get('provider', '')} {rec['ms']} ms")
        if "deepseek" in (rec.get("up") or "").lower() or "deepseek" in (rec.get("provider") or "").lower():
            print("上游 / 接单供应商出现 DeepSeek 官方，按规矩停跑")
            return 3
    print(f"完成；本机累计花费约 ${spent(args.data):.4f}")
    return 0


def cmd_render(args) -> int:
    """C 档：每条 HTML 写成文件，无头 Edge 打开（拦掉一切网络请求，验「单文件」），记页面报错、控制台错误、有没有画出东西，截图。"""
    from playwright.sync_api import sync_playwright
    run = pathlib.Path(args.run)
    rows = [json.loads(x) for x in run.read_text(encoding="utf-8").splitlines()]
    hd = args.data / "html" / run.stem
    hd.mkdir(parents=True, exist_ok=True)
    res = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", headless=True)
        for r in rows:
            html = (r.get("content") or "").strip()
            html = re.sub(r"^```(?:html)?\s*|\s*```$", "", html)
            f = hd / f"{r['id']}.html"
            f.write_text(html, encoding="utf-8")
            pg = b.new_page(viewport={"width": 760, "height": 900})
            errs, cons, blocked = [], [], []
            pg.on("pageerror", lambda e, errs=errs: errs.append(str(e)[:200]))
            pg.on("console", lambda m, cons=cons: m.type == "error" and cons.append(m.text[:200]))
            pg.route("**/*", lambda route, blocked=blocked: route.continue_() if route.request.url.startswith("file:")
                     else (blocked.append(route.request.url[:120]), route.abort()))
            try:
                pg.goto(f.as_uri(), timeout=15000)
                pg.wait_for_timeout(1500)
                drawn = pg.evaluate("() => { const b = document.body; if (!b) return 0;"
                                    " const r = b.getBoundingClientRect(); return document.querySelectorAll('svg,canvas,table,input').length"
                                    " + (r.height > 50 ? 1 : 0); }")
                pg.screenshot(path=str(hd / f"{r['id']}.png"), full_page=True)
            except Exception as e:                                    # noqa: BLE001
                errs.append(f"load: {e}"[:200])
                drawn = 0
            pg.close()
            ok = bool(html.lower().startswith("<!doctype")) and not errs and drawn > 0
            res.append({"id": r["id"], "ok": ok, "pageerrors": errs, "console": cons, "blocked": blocked,
                        "drawn": drawn, "finish": r.get("finish"), "chars": len(html)})
        b.close()
    (hd / "render.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    n = len(res)
    print(f"能渲染（以 <!DOCTYPE 开头、无页面报错、画出了东西）{sum(x['ok'] for x in res)}/{n}；"
          f"页面报错 {sum(bool(x['pageerrors']) for x in res)}；控制台错误 {sum(bool(x['console']) for x in res)}；"
          f"想联网被拦 {sum(bool(x['blocked']) for x in res)}；被截断 {sum(x['finish'] == 'length' for x in res)}")
    print(f"截图：{hd}/<id>.png（人评）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["bundle", "plan", "selftest", "run", "render"])
    ap.add_argument("run", nargs="?")
    ap.add_argument("--data", type=pathlib.Path, default=DATA)
    ap.add_argument("--arm", choices=["jev", "flash", "html"])
    ap.add_argument("--name")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="")
    ap.add_argument("--budget", type=float, default=1.0)
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args()
    if args.cmd == "run" and not (args.arm and args.name):
        ap.error("run 要 --arm 和 --name")
    return {"bundle": cmd_bundle, "plan": cmd_plan, "selftest": cmd_selftest, "run": cmd_run, "render": cmd_render}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
