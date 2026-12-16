"""课前回顾要点的出处（R1 收尾，2026-12-16）：给 recap 的每条 `points{name, explain}` 找本节 0–3 句原话。

recap.build 喂给模型的只有章节摘要和 Jev 重点句，没有句号，所以分三步、在 recap 生成之后补：
  1. `candidates`：代码在本节逐句里检索候选句（要点名 + 解释的词，按本节 IDF 加权，比 en 与 zh），每条最多 8 句；
  2. `attach`：**一次**模型调用，给要点 + 带句号的候选，让它挑真正在讲这条的 0–3 句，没把握就空；
  3. 代码只认候选集里的句号，造 Ref（`record_ref`，带原话引文）。挑不出 = `seqs: []`，不编。
任何一步失败都只是「这条没有出处」，recap 本身照交（同 recap.build「回顾是加分项」的立场）。

对外：`candidates(point, lines)`、`attach(recap, lines, *, sid, chat)`。
`lines` = 本节逐句 `[{seq, en, zh, t?}]`（服务端句号，升序）；`chat(system, user, max_tokens) -> dict`。
调用类由调用方定（runner 用 `recap-ref`，Worker 按它选路，见 note_job）。
"""
from __future__ import annotations

import math
import re
from typing import Callable, Optional

import record_ref as _rr

CAND_MAX = 8          # 每条要点给模型看的候选句上限
PICK_MAX = 3          # 每条最多挑几句
LINE_CHARS = 220      # 候选句进提示词时截多少字（只给 en）

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-z][a-z'\-]+")
_STOP = frozenset("""a an the of and or in on to for by with is are be as at from that this it its into
than then so such which what when where how why not no if per vs there their they them have has
was were will would could should about just like really going know think right okay yeah""".split())
NAME_W = 2.0          # 要点名里的词比解释里的词重一倍（解释是模型的话，名字才是这条讲的东西）
REL_MIN = 0.35        # 候选分数至少是本条最高分的这么多（防「只沾一个常见词」的句子凑数）
ABS_MIN = 3.0         # 绝对下限（约等于命中一个本节少见的名字二字组）


SYSTEM = """你在核对一份课前回顾：每个知识点后面附了本节课的若干候选原句（方括号里是句号，英文是老师原话）。
任务：为每个知识点挑出老师**真正在讲这个知识点**的句子 —— 在定义它、解释它、举例说明它、推导它。
规矩：
1. 只能从这个知识点自己的候选里挑，最多 3 句；挑最直接的那几句，不求凑满。
2. 只是顺口提到这个词、在讲别的东西、或你拿不准的，**不要挑**；一句都对不上就给空数组。宁缺毋滥。
3. 不要解释理由。
只输出 JSON：{"picks": [{"point": 1, "seqs": [句号, …]}]}"""

def _tokens(text: str) -> set[str]:
    """中文二字组 + 英文实词（小写、> 3 字母、去停用词）。"""
    t = str(text or "")
    out = {seg[i:i + 2] for seg in _CJK.findall(t) for i in range(len(seg) - 1)}
    out |= {w for w in _WORD.findall(t.lower()) if len(w) > 3 and w not in _STOP}
    return out


def candidates(point: dict, lines: list[dict], k: int = CAND_MAX) -> list[dict]:
    """这条要点的候选句（分数高到低、同分按句号），最多 k 句。

    打分 = 要点（名 ×2 + 解释）与这句（en + zh）共有的词，按本节 IDF 加权 —— 本节到处都是的词（「我们」「市场」）
    几乎不算分，这节少见、又正好出现在要点名里的词才算。低于 ABS_MIN 或不到本条最高分 REL_MIN 的不要。
    """
    rows = [ln for ln in lines if isinstance(ln, dict) and isinstance(ln.get("seq"), int)]
    if not rows:
        return []
    toks = [_tokens(f"{ln.get('en') or ''} {ln.get('zh') or ''}") for ln in rows]
    q: dict[str, float] = {}
    for t in _tokens(point.get("explain")):
        q[t] = 1.0
    for t in _tokens(point.get("name")):
        q[t] = NAME_W
    if not q:
        return []
    n = len(rows)
    df: dict[str, int] = {}
    for ts in toks:
        for t in ts & q.keys():
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log((n + 1) / (c + 0.5)) for t, c in df.items()}
    scored = [(sum(q[t] * idf[t] for t in ts & idf.keys()), int(ln["seq"]), ln) for ln, ts in zip(rows, toks)]
    top = max((x[0] for x in scored), default=0.0)
    floor = max(ABS_MIN, REL_MIN * top)
    scored = [x for x in scored if x[0] >= floor]
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [ln for _s, _q, ln in scored[:k]]


def _prompt(points: list[dict], cands: list[list[dict]]) -> str:
    out = []
    for i, (p, cs) in enumerate(zip(points, cands), 1):
        out.append(f"知识点 {i}：{p.get('name') or ''} —— {p.get('explain') or ''}")
        for ln in sorted(cs, key=lambda x: int(x["seq"])):
            # 省 token：只给老师原话（en）；没 en 才给 zh
            text = " ".join(str(ln.get("en") or ln.get("zh") or "").split())[:LINE_CHARS]
            out.append(f"[{ln['seq']}] {text}")
        out.append("")
    return "\n".join(out).strip()


def _picks(obj, cands: list[list[dict]]) -> list[list[int]]:
    """模型回包 → 每条要点的句号；只认这条自己候选里的，去重升序，≤ PICK_MAX。回包坏 = 全空。"""
    got: list[list[int]] = [[] for _ in cands]
    if not isinstance(obj, dict) or not isinstance(obj.get("picks"), list):
        return got
    for it in obj["picks"]:
        if not isinstance(it, dict):
            continue
        i = it.get("point")
        if not isinstance(i, int) or isinstance(i, bool) or not 1 <= i <= len(cands):
            continue
        ok = {int(ln["seq"]) for ln in cands[i - 1]}
        seqs = it.get("seqs") if isinstance(it.get("seqs"), list) else []
        keep = sorted({s for s in seqs if isinstance(s, int) and not isinstance(s, bool) and s in ok})
        got[i - 1] = keep[:PICK_MAX]
    return got


def _one_ref(sid: str, lines: list[dict], seq: int) -> Optional[dict]:
    r: dict = {"kind": "session", "sid": sid, "seq": [seq, seq]}
    t = [ln.get("t") for ln in lines if int(ln["seq"]) == seq and isinstance(ln.get("t"), (int, float))]
    if t:
        r["t"] = [float(t[0]), float(t[0])]
    q = _rr.quote_for(lines, seq, seq)
    if q:
        r["quote"] = q
    try:
        _rr.format_ref(r)               # 形状闸：坏 sid / 坏句号 → 这句不带
    except ValueError:
        return None
    return r


def attach(recap: dict, lines: list[dict], *, sid: str,
           chat: Optional[Callable[[str, str, int], object]]) -> dict:
    """就地给 `recap["points"]` 每条加 `seqs`（0–3 个本节句号）与 `refs`（同序的 Ref）；返回同一个 dict。

    额外调用 ≤ 1 次。没 chat / 没要点 / 没候选 / 调用失败 / 回包坏 → 全部 `seqs: []`、`refs: []`，不抛。
    """
    pts = [p for p in (recap.get("points") or []) if isinstance(p, dict)]
    for p in pts:
        p["seqs"], p["refs"] = [], []
    if not pts or chat is None or not lines:
        return recap
    lines = sorted((ln for ln in lines if isinstance(ln, dict) and isinstance(ln.get("seq"), int)),
                   key=lambda ln: ln["seq"])
    cands = [candidates(p, lines) for p in pts]
    if not any(cands):
        return recap
    try:
        obj = chat(SYSTEM, _prompt(pts, cands), 400 + 40 * len(pts))
    except Exception as e:                                # noqa: BLE001
        print(f"⚠ 回顾要点出处没挑成（{type(e).__name__}: {str(e)[:60]}）；要点照出、不带出处")
        return recap
    for p, seqs in zip(pts, _picks(obj, cands)):
        refs = [r for r in (_one_ref(sid, lines, s) for s in seqs) if r]
        p["seqs"] = [r["seq"][0] for r in refs]
        p["refs"] = refs
    return recap
