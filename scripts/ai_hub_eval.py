#!/usr/bin/env python3
"""课后 AI 中心 v0 的验收跑量器（2026-12-16）：golden 问题 → 问答函数 → 按判据打分。

    python3 scripts/ai_hub_eval.py prep  <session.md>…     # 本机会话 → 逐句 JSON（seq 从 1 起）
    python3 scripts/ai_hub_eval.py check                    # 只校验 golden（引的句号都在、类型齐）
    python3 scripts/ai_hub_eval.py run   --backend baseline --name base1 [--limit N] [--only id,…]
    python3 scripts/ai_hub_eval.py score runs/base1.jsonl [runs/…]   # 只重打分，不调模型

数据（课堂原文、golden、跑出来的回答）**只放本机** `~/.classlive/eval/ai_hub_20261216/`（`--data` 可改），
不进仓库（仓库公开）。说明见 docs/experiments/ai_hub_eval_20261216/README.md。

问答函数的接口（`Backend.ask`）：输入问题 + 范围内各节逐句，回 `Answer`。
- `baseline`：整节课（范围内所有节）当上下文，单轮，经 Worker 走 CommandCode（`X-ClassLive-Route: cc`
  + `X-ClassLive-Effort: off` + body `reasoning_effort: off`），只用 test key。Worker 若退回 DeepSeek
  （回头 `x-classlive-up` 不是 cmd:200），这一题记「上游不对」、不计分 —— 不在客户端换 DeepSeek 直连。
- `hub`：AI 中心 `POST /v1/ai/ask`（默认线上；`CLASSLIVE_AI_ASK_URL` 指本机；`AI_HUB_ROUTE` 点名上游）。
- `oracle` / `replay`：不调模型。oracle 按 golden 造满分回答（自检判分器）；replay 读旧结果重打分。

判据（不用 LLM 当裁判）：
1. **引文错指 = 0（硬判据）**：一条引文落在范围外 / 句号不存在，或离 golden 每个句号都超过 ±TOL 句、也不在
   该题 `ok` 区间里，就算错指。「没讲过」题给出的任何引文都算错指。
2. 引文召回：golden 句号里，被某条引文 ±TOL 句命中的比例（只算有 golden 句号的题）。
3. 「没讲过」答对率：该答「没讲过」的题答了没讲过；另报误判率（能答的题答成没讲过）。
4. 答非所问：能答的题里，要点一个都没覆盖、或答成没讲过、或空回答，算答非所问。要点覆盖 = 关键词组命中比例
   （每个要点是若干同义写法，中英都写，命中其一就算）。
5. 每问 token（输入 / 缓存命中 / 输出）、总耗时；首字延迟只在流式后端有（Worker 的流式一律走 DeepSeek，
   所以 baseline 非流式，首字 = 总耗时，表里如实标出）。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import statistics
import sys
import time
from dataclasses import dataclass, field, asdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = pathlib.Path(os.path.expanduser("~/.classlive/eval/ai_hub_20261216"))
TOL = 2                       # 引文离 golden 句号多少句以内算同一处
TYPES = ("definition", "example", "derivation", "compare", "admin", "not_covered",
         "paraphrase", "scattered", "cross_session")          # 后三类是 v2-hard


# ---------------------------------------------------------------- 逐句
def parse_md(path: pathlib.Path) -> list[dict]:
    """本机会话 .md → `[{seq, t, en, zh}]`。seq = 文件里第几个 `> [!…]` 句块（从 1 起），
    与服务器逐句按 seq 升序写回 .md 的顺序一致（server/runner/session_md.py）。"""
    out: list[dict] = []
    cur: dict | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^> \[!\w+\]\s*(\S*)", raw)
        if m:
            cur = {"seq": len(out) + 1, "t": m.group(1), "en": "", "zh": ""}
            out.append(cur)
            continue
        if cur is None:
            continue
        m = re.match(r"^> \*\*(EN|ZH)\*\*:\s*(.*)$", raw)
        if m:
            cur[m.group(1).lower()] = m.group(2).strip()
    return out


def load_lines(data: pathlib.Path, sid: str) -> list[dict]:
    return json.loads((data / "sessions" / f"{sid}.json").read_text(encoding="utf-8"))


def cmd_prep(args) -> int:
    (args.data / "sessions").mkdir(parents=True, exist_ok=True)
    for p in map(pathlib.Path, args.md):
        lines = parse_md(p)
        (args.data / "sessions" / f"{p.stem}.json").write_text(
            json.dumps(lines, ensure_ascii=False), encoding="utf-8")
        print(f"{p.stem}: {len(lines)} 句, en {sum(len(x['en']) for x in lines)} 字")
    return 0


# ---------------------------------------------------------------- golden
GOLDEN = "golden-v1.json"     # 冻结版（sha256 见 README）；v2-hard 用 --golden golden-v2-hard.json


def load_golden(data: pathlib.Path) -> list[dict]:
    return json.loads((data / GOLDEN).read_text(encoding="utf-8"))


def cmd_check(args) -> int:
    gold = load_golden(args.data)
    bad = 0
    ids = set()
    for g in gold:
        if g["id"] in ids:
            print(f"{g['id']}: id 重复"); bad += 1
        ids.add(g["id"])
        if g["type"] not in TYPES:
            print(f"{g['id']}: 类型 {g['type']}"); bad += 1
        nseq = {sid: len(load_lines(args.data, sid)) for sid in g["scope"]}
        for c in g.get("cites", []) + [{"sid": o[0], "seq": o[1]} for o in g.get("ok", [])]:
            if c["sid"] not in nseq or not 1 <= c["seq"] <= nseq[c["sid"]]:
                print(f"{g['id']}: 句号 {c} 不在范围"); bad += 1
        if g["type"] == "not_covered" and g.get("cites"):
            print(f"{g['id']}: 没讲过的题不该有 golden 句号"); bad += 1
        if g["type"] != "not_covered" and not g.get("points"):
            print(f"{g['id']}: 能答的题缺要点"); bad += 1
        if len(g.get("cites", [])) > (6 if g["type"] == "scattered" else 3):
            print(f"{g['id']}: golden 句号太多"); bad += 1
        if g["type"] == "scattered" and len(g.get("cites", [])) < 3:
            print(f"{g['id']}: 分散题至少 3 处"); bad += 1
    from collections import Counter
    print(f"{len(gold)} 条 · " + " · ".join(f"{k} {v}" for k, v in Counter(g['type'] for g in gold).items())
          + f" · 课 {len({s.split('_')[-1] for g in gold for s in g['scope']})} 门 / 节 "
          f"{len({s for g in gold for s in g['scope']})}")
    print("OK" if not bad else f"{bad} 处问题")
    return 1 if bad else 0


# ---------------------------------------------------------------- 问答函数
@dataclass
class Answer:
    text: str = ""
    cites: list = field(default_factory=list)      # [[sid, seq_lo, seq_hi], …]
    not_covered: bool = False
    usage: dict = field(default_factory=dict)      # prompt / cached / completion
    total_ms: int = 0
    ttft_ms: int | None = None                     # 只有流式后端才有
    upstream: str = ""                             # Worker 回的 x-classlive-up
    error: str = ""
    note: str = ""
    segments: list = field(default_factory=list)   # hub：[{text, cites}]，算「延伸段占比」用
    meta: dict = field(default_factory=dict)       # hub 的 data-meta 其余字段（核引文计数、读上下文耗时…）


SYSTEM = """你是课后学习助手。下面给你一节或几节课的逐句转录（语音识别，可能有错字）。每句开头的方括号是它的编号，例如 [S1:123]。
回答学生的问题，规则：
1. 只根据转录回答，不用课外知识补充课上没讲的内容。
2. 每个关键说法后面要能对应到原句：在 cites 里列出最直接支撑回答的句子编号，最多 3 个，只列你确定的。
3. 转录里没讲到这个问题（或只是顺口提了一个词、没有讲内容），就把 not_covered 设为 true，answer 里直说「这节课没讲到」，cites 留空，不要编。
4. 用简体中文回答，简洁，先给结论；公式、数字照原话。
只输出 JSON：{"answer": "...", "cites": ["S1:123", ...], "not_covered": false}"""


def _context(scope: list[str], lines_by_sid: dict) -> tuple[str, dict]:
    alias = {f"S{i + 1}": sid for i, sid in enumerate(scope)}
    parts = []
    for a, sid in alias.items():
        parts.append(f"=== {a}：{sid} ===")
        parts += [f"[{a}:{ln['seq']}] {ln['en']}" for ln in lines_by_sid[sid] if ln.get("en")]
    return "\n".join(parts), alias


class Baseline:
    """整节课当上下文，单轮，Worker → CommandCode（关思考）。"""
    name = "baseline"

    def __init__(self, max_tokens: int = 1200, header_ms: int = 150_000):
        sys.path.insert(0, str(ROOT))
        import llm_client
        from cloud_translator import load_test_key
        self.llm = llm_client
        self.key = load_test_key()
        self.url = llm_client.base_for(self.key) + "/chat/completions"
        self.max_tokens = max_tokens
        self.header_ms = header_ms

    def ask(self, q: str, scope: list[str], lines_by_sid: dict) -> Answer:
        import httpx
        ctx, alias = _context(scope, lines_by_sid)
        headers = {**self.llm.headers(self.key, "ask"), "X-ClassLive-Route": "cc",
                   "X-ClassLive-Effort": "off", "X-ClassLive-Header-Ms": str(self.header_ms),
                   "content-type": "application/json"}
        body = {"model": "deepseek-chat", "temperature": 0, "max_tokens": self.max_tokens,
                "reasoning_effort": "off", "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": SYSTEM},
                             {"role": "user", "content": f"{ctx}\n\n学生的问题：{q}"}]}
        t0 = time.monotonic()
        a = Answer()
        try:
            r = httpx.post(self.url, headers=headers, json=body, timeout=240)
        except Exception as e:                                       # noqa: BLE001
            a.error = f"net:{type(e).__name__}"
            a.total_ms = int((time.monotonic() - t0) * 1000)
            return a
        a.total_ms = int((time.monotonic() - t0) * 1000)
        a.ttft_ms = None
        a.upstream = r.headers.get("x-classlive-up", "")
        if r.status_code != 200:
            a.error = f"http:{r.status_code}:{r.text[:200]}"
            return a
        d = r.json()
        u = d.get("usage") or {}
        a.usage = {"prompt": u.get("prompt_tokens", 0), "completion": u.get("completion_tokens", 0),
                   "cached": u.get("prompt_cache_hit_tokens")
                   or (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0,
                   "reasoning": (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0}
        if not re.match(r"^cmd:200", a.upstream):
            a.error = f"upstream:{a.upstream or '?'}"                 # 退回 DeepSeek 等：不计分
        try:
            o = json.loads(d["choices"][0]["message"]["content"])
        except Exception:                                            # noqa: BLE001
            a.error = a.error or "bad_json"
            return a
        a.text = str(o.get("answer") or "")
        a.not_covered = bool(o.get("not_covered"))
        for c in o.get("cites") or []:
            m = re.match(r"^\[?(S\d+):(\d+)\]?$", str(c).strip())
            a.cites.append([alias.get(m.group(1), m.group(1)), int(m.group(2)), int(m.group(2))] if m else [str(c), -1, -1])
        return a


class Hub:
    """AI 中心 v0：`POST /v1/ai/ask`（12-16 曾短暂叫 /v1/web/ask，已改回；docs/PLAN-ai-hub-v0-slice-20261216.md §3，分支 ai-hub-v0-20261216）。

    只收单节 `session` 范围，会话要在服务器上有逐句：本机 sid → 服务器 `s_…` 的对照放
    `<data>/server_map.json`（`{"<本机 sid>": "s_…"}`），上传时句号保持 1..N 不变。
    回包 SSE：start → (text, cite{refs})* → data-meta{found, upstream, tokens_in, tokens_out, ms} → done / error{code}。
    """
    name = "hub"

    def __init__(self, data: pathlib.Path):
        sys.path.insert(0, str(ROOT))
        import llm_client
        from cloud_translator import load_test_key
        self.key = load_test_key()
        self.url = os.environ.get("CLASSLIVE_AI_ASK_URL") or (llm_client.base_for(self.key).rsplit("/v1", 1)[0] + "/v1/ai/ask")
        # 与灌课脚本同一个安装号，不多占 test1 的设备名额
        self.install = os.environ.get("AI_HUB_INSTALL", "a1b05eed0000000000000000000a1b05")
        self.effort = os.environ.get("AI_HUB_EFFORT", "")          # 测试码可点名 off / low
        self.route = os.environ.get("AI_HUB_ROUTE", "")            # 测试码可点名上游，例 openrouter（对照测试用）
        mp = data / "server_map.json"
        if not mp.exists():
            mp = data.parent / "ai_hub_seed.json"                      # 实现会话的灌课脚本写在这里
        self.map = json.loads(mp.read_text(encoding="utf-8"))
        self.back = {v: k for k, v in self.map.items()}

    def ask(self, q, scope, lines_by_sid) -> Answer:
        import httpx
        a = Answer()
        if len(scope) != 1 or scope[0] not in self.map:
            a.error = "skip:v0 只支持服务器上有逐句的单节课"
            return a
        body = {"v": 1, "scope": {"kind": "session", "session_id": self.map[scope[0]]}, "q": q[:500],
                "history": [], "surface": "after"}
        headers = {"Authorization": f"Bearer {self.key}", "X-ClassLive-Client": "web",
                   "Origin": "https://class.bldcam.page", "X-ClassLive-Install": self.install,
                   "content-type": "application/json"}
        if self.effort:
            headers["X-ClassLive-Effort"] = self.effort
        if self.route:
            headers["X-ClassLive-Route"] = self.route
        t0 = time.monotonic()
        texts, meta = [], {}
        try:
            with httpx.stream("POST", self.url, headers=headers, json=body, timeout=240) as r:
                if r.status_code != 200:
                    a.error = f"http:{r.status_code}:{r.read()[:200]!r}"
                    return a
                for ln in r.iter_lines():
                    if not ln.startswith("data:"):
                        continue
                    ev = json.loads(ln[5:].strip())
                    t = ev.get("type")
                    if t == "text":
                        if a.ttft_ms is None:
                            a.ttft_ms = int((time.monotonic() - t0) * 1000)
                        texts.append(ev.get("text") or "")
                        a.segments.append({"text": ev.get("text") or "", "cites": []})
                    elif t == "cite":
                        for ref in ev.get("refs") or []:
                            if ref.get("kind") == "session" and ref.get("seq"):
                                lo, hi = ref["seq"][0], ref["seq"][-1]
                                c = [self.back.get(ref.get("sid"), ref.get("sid")), lo, hi]
                                a.cites.append(c)
                                if a.segments:
                                    a.segments[-1]["cites"].append(c)
                    elif t == "data-meta":
                        meta = ev
                    elif t == "error":
                        a.error = f"error:{ev.get('code')}"
        except Exception as e:                                       # noqa: BLE001
            a.error = f"net:{type(e).__name__}"
        a.total_ms = int((time.monotonic() - t0) * 1000)
        a.text = "".join(texts)
        a.not_covered = meta.get("found") is False
        a.upstream = str(meta.get("upstream") or "")
        a.usage = {"prompt": meta.get("tokens_in", 0), "completion": meta.get("tokens_out", 0),
                   "cached": meta.get("cache_hit", 0) or 0}
        a.meta = dict(meta)                                            # 全存：对照上游时要看 tokens_out 里有没有思考 token
        want = {"openrouter": "or", "cc": "cmd"}.get(self.route, self.route)
        if self.route and not a.error and not re.fullmatch(rf"{re.escape(want)}:200", a.upstream or ""):
            a.error = f"upstream:{a.upstream}"                         # 点名了上游：别家回的、或重试过的，一律不计分
        elif meta and not a.error and not re.match(r"^cmd:200", a.upstream):
            a.note = f"upstream:{a.upstream}"                          # v0 允许 cc → OpenRouter，记下不判废
        return a


class Oracle:
    """按 golden 造标准回答：判分器自检（应当满分、错指 0）。"""
    name = "oracle"

    def __init__(self, gold):
        self.by_q = {g["q"]: g for g in gold}

    def ask(self, q, scope, lines_by_sid) -> Answer:
        g = self.by_q[q]
        if g["type"] == "not_covered":
            return Answer(text="这节课没讲到。", not_covered=True)
        return Answer(text=" ".join(p[0] for p in g["points"]),
                      cites=[[c["sid"], c["seq"], c["seq"]] for c in g["cites"]])


# ---------------------------------------------------------------- 打分
def _cites(a: dict) -> list:
    """引文统一成 [sid, lo, hi]（老格式 [sid, seq] 也认）。"""
    return [[c[0], c[1], c[2] if len(c) > 2 else c[1]] for c in (a.get("cites") or [])]


def tier(cov) -> str:
    """答到 / 部分 / 没答到（要点全中 / 中了一部分 / 一个没中）。"""
    return "—" if cov is None else ("答到" if cov >= 1 else "部分" if cov > 0 else "没答到")


def score_one(g: dict, a: dict, data: pathlib.Path) -> dict:
    """一题打分。答了「没讲过」时附的引文只是「最接近的句子」（v0 接口允许），不算论断、不判错指；
    但该答没讲过的题却给了论断并带引文，引文全算错指。"""
    nseq = {sid: len(load_lines(data, sid)) for sid in g["scope"]}
    gold = [(c["sid"], c["seq"]) for c in g.get("cites", [])]
    ok = [(o[0], o[1], o[2] if len(o) > 2 else o[1]) for o in g.get("ok", [])]
    claims = [] if a.get("not_covered") else _cites(a)
    wrong = []
    for sid, lo, hi in claims:
        if sid not in nseq or not (1 <= lo <= hi <= nseq[sid]):
            wrong.append([sid, lo, hi, "不存在"]); continue
        if g["type"] == "not_covered":
            wrong.append([sid, lo, hi, "没讲过却引"]); continue
        near = any(s == sid and lo - TOL <= q <= hi + TOL for s, q in gold)
        inok = any(s == sid and lo <= h2 and hi >= l2 for s, l2, h2 in ok)
        if not (near or inok):
            wrong.append([sid, lo, hi, "离 golden 远"])
    hit = sum(any(s == sid and lo - TOL <= q <= hi + TOL for s, lo, hi in claims) for sid, q in gold)
    text = a.get("text") or ""
    pts = g.get("points") or []
    cov = [any(re.search(alt, text, re.I) for alt in p) for p in pts]
    answerable = g["type"] != "not_covered"
    c = (sum(cov) / len(cov)) if pts else None

    def on_topic(sid, lo, hi):
        return (any(s == sid and lo - TOL <= q <= hi + TOL for s, q in gold)
                or any(s == sid and lo <= h2 and hi >= l2 for s, l2, h2 in ok))
    segs = [sg for sg in (a.get("segments") or []) if sg.get("cites")]
    ext = sum(not any(on_topic(*cc) for cc in sg["cites"]) for sg in segs) if answerable else 0
    offtopic = answerable and (not text.strip() or bool(a.get("not_covered")) or (pts and not any(cov)))
    return {"id": g["id"], "type": g["type"], "wrong": wrong, "gold_n": len(gold), "hit": hit,
            "nc_ok": (bool(a.get("not_covered")) if not answerable else None),
            "false_nc": (bool(a.get("not_covered")) if answerable else None),
            "found_ok": bool(a.get("not_covered")) != answerable,
            "sid": g["scope"][0],
            "cov": c, "tier": tier(c) if answerable else "—", "offtopic": bool(offtopic),
            "segs": len(segs) if answerable else 0, "ext": ext}


def apply_review(scored: list[dict], review: dict) -> int:
    """复核：`runs/<跑次>.review.json` = {"<题 id>": [[sid, lo, hi, "ok"|"wrong", "理由"], …]}。
    golden 冻结后不再往里补句子；人工判「其实对」的引文只记在这份复核文件里。回复核前的错指条数。"""
    raw = sum(len(s["wrong"]) for s in scored)
    for s in scored:
        okset = {(r[0], r[1], r[2]) for r in review.get(s["id"], []) if r[3] == "ok"}
        s["wrong"] = [w for w in s["wrong"] if (w[0], w[1], w[2]) not in okset]
    return raw


def cold_hot(okrows: list[dict]) -> str:
    """冷 = 上游缓存命中不到输入的一半（v0-c：每节第一问都是冷的，中位 9.1 s vs 热 4.1 s）。"""
    hot = lambda r: (r["usage"].get("cached") or 0) * 2 >= (r["usage"].get("prompt") or 1)
    c = [r["total_ms"] for r in okrows if r.get("usage") and not hot(r)]
    h = [r["total_ms"] for r in okrows if r.get("usage") and hot(r)]
    f = lambda xs: f"{int(statistics.median(xs))} ms（{len(xs)} 题）" if xs else "—"
    return f"冷 {f(c)} · 热 {f(h)}"


def first_q(rows: list[dict], scored: list[dict]) -> str:
    """每节课在本次跑次里的第一问：真用户每节第一问也是冷的，单独看它超没超时。"""
    seen, firsts = set(), []
    for r, s in zip(rows, scored):
        if s["sid"] not in seen and not str(r.get("error") or "").startswith("skip"):
            seen.add(s["sid"]); firsts.append(r)
    bad = [f"{r['id']}（{r.get('upstream') or r.get('error')}）" for r in firsts if r.get("error")]
    slow = ", ".join(f"{r['id']} {r['total_ms']}" for r in firsts)
    return f"{len(bad)}/{len(firsts)}" + (f"：{'；'.join(bad)}" if bad else "") + f"（各节首问 ms：{slow}）"


def report(rows: list[dict], scored: list[dict], name: str, raw_wrong: int | None = None) -> str:
    ok = [s for s, r in zip(scored, rows) if not r.get("error")]
    okrows = [r for r in rows if not r.get("error")]
    n_err = len(rows) - len(okrows)
    wrong = sum(len(s["wrong"]) for s in ok)
    ncite = sum(len(r.get("cites") or []) for r in okrows if not r.get("not_covered"))
    fok = [s["found_ok"] for s in ok]
    tiers = [s["tier"] for s in ok if s["type"] != "not_covered"]
    gold_n = sum(s["gold_n"] for s in ok)
    hit = sum(s["hit"] for s in ok)
    nc = [s["nc_ok"] for s in ok if s["nc_ok"] is not None]
    fnc = [s["false_nc"] for s in ok if s["false_nc"] is not None]
    cov = [s["cov"] for s in ok if s["cov"] is not None]
    off = [s["offtopic"] for s in ok if s["type"] != "not_covered"]
    pin = [r["usage"].get("prompt", 0) for r in okrows if r.get("usage")]
    pout = [r["usage"].get("completion", 0) for r in okrows if r.get("usage")]
    pc = [r["usage"].get("cached", 0) for r in okrows if r.get("usage")]
    ms = [r["total_ms"] for r in okrows]
    tt = [r["ttft_ms"] for r in okrows if r.get("ttft_ms") is not None]
    med = lambda xs: int(statistics.median(xs)) if xs else 0
    p90 = lambda xs: int(sorted(xs)[min(len(xs) - 1, int(len(xs) * 0.9))]) if xs else 0
    pct = lambda a, b: f"{a}/{b}（{100 * a / b:.0f}%）" if b else "—"
    lines = [f"## {name}（{len(okrows)} 题计分，{n_err} 题不计：上游不对 / 出错）", "",
             "| 判据 | 结果 |", "|---|---|",
             (f"| **引文错指（硬判据，要 0）** | 初判 {raw_wrong} · **复核后 {wrong}** / {ncite} 条引文 |"
              if raw_wrong is not None else
              f"| **引文错指（硬判据，要 0）** | **{wrong}** / {ncite} 条引文（未复核） |"),
             f"| 引文召回（±{TOL} 句） | {pct(hit, gold_n)} |",
             f"| 「没讲过」答对 | {pct(sum(nc), len(nc))} |",
             f"| 能答的题误答「没讲过」 | {pct(sum(fnc), len(fnc))} |",
             f"| 要点覆盖（平均） | {100 * statistics.mean(cov):.0f}% |" if cov else "| 要点覆盖 | — |",
             f"| found 准确率（该说没讲过的说了、该找到的没说没找到） | {pct(sum(fok), len(fok))} |",
             f"| 答非所问 | {pct(sum(off), len(off))} |",
             "| 能答的题：答到 / 部分 / 没答到 | " + " / ".join(str(tiers.count(t)) for t in ("答到", "部分", "没答到")) + " |",
             f"| 每问输入 token 中位（缓存命中中位） | {med(pin)}（{med(pc)}） |",
             f"| 每问输出 token 中位 | {med(pout)} |",
             (f"| 延伸段占比（带引文、引文全在 golden 区间外的段 / 带引文的段） | "
              f"{pct(sum(s['ext'] for s in ok), sum(s['segs'] for s in ok))} |"
              if sum(s["segs"] for s in ok) else "| 延伸段占比 | —（后端不分段） |"),
             f"| 总耗时 中位 / p90 | {med(ms)} / {p90(ms)} ms |",
             f"| 首字延迟 中位 | {med(tt)} ms |" if tt else "| 首字延迟 | 非流式，= 总耗时 |",
             f"| 冷题 / 热题 耗时中位（热 = 缓存命中 ≥ 输入一半） | {cold_hot(okrows)} |",
             f"| 每节首问（按跑的顺序）：超时 / 出错 | {first_q(rows, scored)} |", ""]
    from collections import Counter
    rowby = {r["id"]: r for r in rows}
    by = {}
    for s in ok:
        by.setdefault(s["type"], []).append(s)
    lines += ["| 类型 | 题数 | 错指 / 引文 | 召回 | found 准确 | 答到 / 部分 / 没答到 | 输入 token 中位 | 输出 token 中位 | 耗时 p50 / p90 |",
              "|---|---|---|---|---|---|---|---|---|"]
    for t in TYPES:
        ss = by.get(t, [])
        if not ss:
            continue
        rr = [rowby[x["id"]] for x in ss]
        gn, h = sum(x["gold_n"] for x in ss), sum(x["hit"] for x in ss)
        nci = sum(len(r.get("cites") or []) for r in rr if not r.get("not_covered"))
        tr = [x["tier"] for x in ss]
        tiers_s = "—" if t == "not_covered" else " / ".join(str(tr.count(k)) for k in ("答到", "部分", "没答到"))
        u_in = [r["usage"].get("prompt", 0) for r in rr if r.get("usage")]
        u_out = [r["usage"].get("completion", 0) for r in rr if r.get("usage")]
        tms = [r["total_ms"] for r in rr]
        lines.append(f"| {t} | {len(ss)} | {sum(len(x['wrong']) for x in ss)} / {nci} | {f'{h}/{gn}' if gn else '—'} | "
                     f"{sum(x['found_ok'] for x in ss)}/{len(ss)} | {tiers_s} | {med(u_in)} | {med(u_out)} | {med(tms)} / {p90(tms)} ms |")
    ups = Counter((r.get("upstream") or "无") for r in rows)
    lines += ["", "上游分布（全部题，含不计分）：" + "，".join(f"`{k}` {v}" for k, v in ups.most_common())]
    det = [f"- {s['id']}：{w}" for s in ok for w in s["wrong"]]
    if det:
        lines += ["", "错指明细：", *det]
    notes = [f"- {r['id']}：{r['note']}" for r in rows if r.get("note")]
    if notes:
        lines += ["", "计分但上游不是 cc：", *notes]
    errs = [f"- {r['id']}：{r['error']}" for r in rows if r.get("error")]
    if errs:
        lines += ["", "不计分：", *errs]
    return "\n".join(lines)


def cmd_score(args) -> int:
    gold = {g["id"]: g for g in load_golden(args.data)}
    for p in args.runs:
        p = pathlib.Path(p)
        rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
        rows = list({r["id"]: r for r in rows}.values())            # 同一题出错后重问：以最后一条为准
        scored = [score_one(gold[r["id"]], r, args.data) for r in rows]
        rv = p.with_suffix(".review.json")
        raw = apply_review(scored, json.loads(rv.read_text(encoding="utf-8"))) if rv.exists() else None
        out = report(rows, scored, p.stem, raw)
        gp = p.with_suffix(".garble.json")             # 人工逐题标的乱字题（只能人工，正则不判）
        if gp.exists():
            gb = {k: v for k, v in json.loads(gp.read_text(encoding="utf-8")).items() if not k.startswith("_")}
            ntot = sum(1 for r in rows if not r.get("error"))
            out = out.replace("\n\n| 类型 |", f"\n| 乱字题（人工） | {len(gb)}/{ntot}：{'、'.join(sorted(gb))} |\n\n| 类型 |", 1)
        print(out)
    return 0


def cmd_run(args) -> int:
    gold = load_golden(args.data)
    if args.only:
        want = set(args.only.split(","))
        gold = [g for g in gold if g["id"] in want]
    if args.limit:
        gold = gold[:args.limit]
    be = {"baseline": lambda: Baseline(), "hub": lambda: Hub(args.data), "oracle": lambda: Oracle(load_golden(args.data))}[args.backend]()
    out = args.data / "runs" / f"{args.name}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        done = {json.loads(x)["id"] for x in out.read_text(encoding="utf-8").splitlines() if x.strip()}
    with out.open("a", encoding="utf-8") as f:
        for g in gold:
            if g["id"] in done:
                continue
            lines = {sid: load_lines(args.data, sid) for sid in g["scope"]}
            for wait in (0, 65, 65):                       # Worker 每码每分钟 ASK_PER_MIN=6 问；429 等一分钟再问（没打到上游，不花钱）
                time.sleep(wait)
                a = be.ask(g["q"], g["scope"], lines)
                if not str(a.error).startswith("http:429"):
                    break
            time.sleep(args.gap)
            row = {"id": g["id"], **asdict(a)}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            print(f"{g['id']:5} {a.total_ms:6d}ms up={a.upstream or '-':14} cites={a.cites} "
                  f"nc={a.not_covered} {a.error}", flush=True)
    args.runs = [out]
    return cmd_score(args)


def main() -> int:
    global GOLDEN
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=pathlib.Path, default=DATA)
    ap.add_argument("--golden", default=GOLDEN, help="golden 文件名（在 --data 下）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prep"); p.add_argument("md", nargs="+"); p.set_defaults(fn=cmd_prep)
    p = sub.add_parser("check"); p.set_defaults(fn=cmd_check)
    p = sub.add_parser("run")
    p.add_argument("--backend", default="baseline", choices=["baseline", "hub", "oracle"])
    p.add_argument("--name", required=True)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--only", default="")
    p.add_argument("--gap", type=float, default=0, help="每问之后睡几秒（线上 /v1/ai/ask 每码每分钟 6 问 → 给 11）")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("score"); p.add_argument("runs", nargs="+"); p.set_defaults(fn=cmd_score)
    args = ap.parse_args()
    GOLDEN = args.golden
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
