"""「这句话出自哪里」的 Python 那份（课记录地基 F0，docs/PLAN-record-foundation-20261214.md §3）。

与 web/src/lib/record/ref.ts 逐条同义：format_ref / parse_ref / quote_for / resolve_ref。
两边都跑 contracts/record-ref.cases.json（tests/test_record_ref.py、web/tests/misc/record-ref.test.ts），
改格式先改那份判据。Ref 用普通 dict（JSON 形），不另造类：runner 直接把它写进 summary.json。
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Optional

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
_POS_INT = re.compile(r"^[1-9]\d*$")
_NUM = re.compile(r"^\d+(\.\d+)?$")
_CONTEXT = 32
_EXACT_MAX = 300
_SPAN_MAX = 8


def _is_pos(n: Any) -> bool:
    return isinstance(n, int) and not isinstance(n, bool) and n >= 1


def _fmt_num(n: float) -> str:
    """与 JS 的 String(n) 对齐：整数不带 .0。"""
    return str(int(n)) if float(n).is_integer() else repr(float(n))


def _valid(r: dict) -> bool:
    if r.get("kind") == "session":
        seq = r.get("seq") or [None, None]
        a, b = seq[0], seq[1]
        if not (_ID.match(str(r.get("sid", ""))) and _is_pos(a) and _is_pos(b) and a <= b):
            return False
        t = r.get("t")
        return t is None or (t[0] >= 0 and t[1] >= t[0])
    if r.get("kind") == "doc":
        block = r.get("block")
        return bool(_ID.match(str(r.get("doc", "")))) and _is_pos(r.get("page")) and (
            block is None or _is_pos(block))
    return False


def format_ref(r: dict) -> str:
    if not _valid(r):
        raise ValueError(f"坏的 Ref：{r!r}")
    if r["kind"] == "doc":
        block = f"&block={r['block']}" if r.get("block") else ""
        return f"cl:doc/{r['doc']}#page={r['page']}{block}"
    a, b = r["seq"]
    seq = f"{a}" if a == b else f"{a}-{b}"
    t = f"&t={_fmt_num(r['t'][0])},{_fmt_num(r['t'][1])}" if r.get("t") else ""
    return f"cl:session/{r['sid']}#seq={seq}{t}"


def parse_ref(s: str) -> Optional[dict]:
    m = re.match(r"^cl:(session|doc)/([^#\s]+)#(.+)$", s or "")
    if not m:
        return None
    kind, ident, frag = m.groups()
    params: dict[str, str] = {}
    for kv in frag.split("&"):
        i = kv.find("=")
        if i <= 0 or kv[:i] in params:
            return None
        params[kv[:i]] = kv[i + 1:]
    r: dict
    if kind == "session":
        if not set(params) <= {"seq", "t"}:
            return None
        sm = re.match(r"^(\d+)(?:-(\d+))?$", params.get("seq", ""))
        if not sm or not _POS_INT.match(sm.group(1)) or (
                sm.group(2) is not None and not _POS_INT.match(sm.group(2))):
            return None
        a = int(sm.group(1))
        r = {"kind": "session", "sid": ident, "seq": [a, a if sm.group(2) is None else int(sm.group(2))]}
        if "t" in params:
            parts = params["t"].split(",")
            if len(parts) != 2 or not all(_NUM.match(p) for p in parts):
                return None
            r["t"] = [float(p) if "." in p else int(p) for p in parts]
    else:
        if not set(params) <= {"page", "block"}:
            return None
        page, block = params.get("page"), params.get("block")
        if not page or not _POS_INT.match(page) or (block is not None and not _POS_INT.match(block)):
            return None
        r = {"kind": "doc", "doc": ident, "page": int(page)}
        if block is not None:
            r["block"] = int(block)
    return r if _valid(r) else None


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s or "")).strip()


def _fold(s: str) -> str:
    return _squash(s).lower()


def _join_en(lines: list[dict]) -> str:
    return _squash(" ".join(str(ln.get("en") or "") for ln in lines))


def quote_for(lines: list[dict], a: int, b: int) -> Optional[dict]:
    """给 [a, b] 这几句造引文；lines 按 seq 升序。范围里一句都没有就回 None。"""
    idx = [k for k, ln in enumerate(lines) if a <= int(ln["seq"]) <= b]
    if not idx:
        return None
    i, j = idx[0], idx[-1]
    q: dict = {"exact": _join_en(lines[i:j + 1])[:_EXACT_MAX]}
    if i > 0:
        q["prefix"] = _squash(str(lines[i - 1].get("en") or ""))[-_CONTEXT:]
    if j + 1 < len(lines):
        q["suffix"] = _squash(str(lines[j + 1].get("en") or ""))[:_CONTEXT]
    return q


def resolve_ref(ref: dict, lines: list[dict]) -> tuple[str, list[int]]:
    """同 ref.ts 的 resolveRef：verified / unverified / moved / changed / missing + 句号区间。"""
    a, b = ref["seq"]
    here = [ln for ln in lines if a <= int(ln["seq"]) <= b]
    quote = ref.get("quote") or {}
    want = _fold(str(quote.get("exact") or ""))
    if not want:
        return ("unverified" if here else "missing"), [a, b]
    if here and want in _fold(_join_en(here)):
        return "verified", [a, b]
    # shortcut: 只做精确子串（规整后），不做模糊匹配；同 ref.ts 的注释。
    pre = _fold(str(quote.get("prefix") or ""))
    suf = _fold(str(quote.get("suffix") or ""))
    best: Optional[tuple[int, int, int, int]] = None   # (i, j, score, dist)
    n = len(lines)
    for i in range(n):
        for j in range(i, min(n, i + _SPAN_MAX)):
            if want not in _fold(_join_en(lines[i:j + 1])):
                continue
            if j > i and want in _fold(_join_en(lines[i + 1:j + 1])):
                break
            score = 0
            if pre and i > 0 and _fold(str(lines[i - 1].get("en") or "")).endswith(pre):
                score += 1
            if suf and j + 1 < n and _fold(str(lines[j + 1].get("en") or "")).startswith(suf):
                score += 1
            dist = abs(int(lines[i]["seq"]) - a)
            if best is None or score > best[2] or (score == best[2] and dist < best[3]):
                best = (i, j, score, dist)
            break
    if best is not None:
        return "moved", [int(lines[best[0]]["seq"]), int(lines[best[1]]["seq"])]
    return "changed", [a, b]
