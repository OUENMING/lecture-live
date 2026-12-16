#!/usr/bin/env python3
"""网页版 runner 的实时总结支 —— 每课一个桌面 `LiveSummarizer`，只换接线（W16 §4.2）。

管什么：`tick(client, state, now)`（契约 §7，loop 每 20 s 调）：看正在上的课 → 拉游标后的新句子喂
桌面状态机（每课一个实例 + 自己的 worker 线程，模型调用不占 tick）→ 章节有变化才 `put_summary`
（契约 §5）→ 课消失（下课 / 3 h 没动静）时收尾后写回 `final=true`。永不抛。
对外接口：只有 `tick`。为什么：桌面 0 行改动、依赖全注入（`main.py:4335` 是接线样板）；
计费头与 W23 同一 seam —— 包一层 `llm_client.headers`（全仓唯一头出口），contextvar 带
`X-ClassLive-Bill-To: <hash16>`。
2026-12-15 F1（docs/PLAN-record-foundation-20261214.md §4）：
· 逐段刷新打开，和桌面同一套闸（≥60 s 且新增 ≥3 句；原来 `REFRESH_GAP_S=inf`，每章只有开章和封章两版）。
· 段落改成**只追加**的要点 `bullets`：每版只收「讲新内容」的那几条，已出的不改写（`_grow_bullets`）；
  每条带一个 Ref（句号区间 + 原话引文，`record_ref`），网页点了能跳回原句、能核对原话还在不在。
"""
from __future__ import annotations

import hashlib
import os
import sys
import threading
import time
from datetime import date, datetime, timezone

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)          # 契约 §7：桌面 .py 一律在仓库根 import
try:
    from .client import SessionGone   # W23 的 client.py（包式：loop.py 的 import 路径）
except ImportError:                  # 脚本式 import（server/runner 在 sys.path）时
    try:
        from client import SessionGone
    except ImportError:
        class SessionGone(Exception):  # 隔离环境下兜底；真判别在 _gone() 的名字检查
            pass

import live_summary as _live
import record_ref as _ref
# 2026-12-08 一些事儿：复用桌面的纯函数（识别 / 日期换算），一条不另写
import duty as _duty
#: summary.json 里一条「一些事儿」的字段（契约 §5）：就这几个 —— zh / src 那些留在桌面那条路
_DUTY_KEYS = ("type", "title", "quote", "quote_kind", "date", "alt_date", "time",
              "inferred", "phrase", "undecided")
# 逐段刷新用桌面默认（`_live.REFRESH_GAP_S` / `REFRESH_MIN_NEW`）：每章调用从 ≈2 次变 ≈6–8 次（Owen 12-15 同意）。

MAX_SESSIONS = 20                      # 契约：同时进行的课最多 20 节
FINISH_TIMEOUT_S = 110.0               # 收尾 ≤120 s（契约），跑在它自己的线程里
from server.runner import billing  # noqa: E402  计费头唯一出口（与 note_job 共用一层包装）
_BILL = billing.CTX                    # 记账头（契约 §6）：每次模型调用前后 set/reset


try:
    billing.install()                  # 记账头装不上也不许拦住总结
except Exception:                      # noqa: BLE001
    pass


def _load_key():
    """runner 码：走桌面读码那套路径（`$DEEPSEEK_API_KEY` → 隔离 HOME 的 credentials）。"""
    try:
        from cloud_translator import load_api_key
        return load_api_key()
    except Exception:                  # noqa: BLE001
        return None


def _chat_for(hash16: str, sid: str = "", ups: list | None = None):
    """每课一个 chat callable —— 同 `main._summ_chat`：按预算分调用类、20 s 短超时
    （攥 `_step_lock` 的路不许卡 180 s）。真出口 `build_notes._chat_json`。
    2026-12-16：每次调用前后同时 set/reset 会话号头和「谁写的」记录器（`ups` → summary.json 的 meta.ups）。"""
    import llm_client
    import atom
    import build_notes
    import chapter as ch

    def chat(sys_p, block, max_tokens, temperature):
        key = _load_key()
        if not key:
            return None
        cls = "chapter" if max_tokens >= ch.MAX_TOKENS else "atom"
        tok = _BILL.set(hash16)
        tok_s = billing.SESSION.set(sid if billing.SESSION_RE.fullmatch(sid or "") else "")
        tok_u = llm_client.UP_LOG.set(ups) if ups is not None else None
        try:
            return build_notes._chat_json(key, atom.MODEL, sys_p, block,
                                          max_tokens, temperature,
                                          timeout=20.0, call_class=cls)
        finally:
            if tok_u is not None:
                llm_client.UP_LOG.reset(tok_u)
            billing.SESSION.reset(tok_s)
            _BILL.reset(tok)

    return chat


def _day_for(started_at, tz) -> date:
    """开课当天（按这节课的 tz；认不出就 UTC 今天）—— `duty.candidate` 换算日期的锚。"""
    try:
        ts = datetime.fromisoformat(str(started_at or "").replace("Z", "+00:00"))
        try:
            from zoneinfo import ZoneInfo
            tzinfo = ZoneInfo(str(tz) or "UTC")
        except Exception:                                  # noqa: BLE001
            tzinfo = timezone.utc
        return ts.astimezone(tzinfo).date()
    except Exception:                                      # noqa: BLE001
        return datetime.now(timezone.utc).date()


def _hms(sec: float) -> str:
    """课内秒 → "HH:MM:SS"（桌面 feed 第 2 元素同形；`_span_s` 只取差，锚点无关）。"""
    n = int(max(0.0, sec))
    return f"{n // 3600:02d}:{n % 3600 // 60:02d}:{n % 60:02d}"


class _Session:
    """一节课：游标 + 桌面状态机 + 它自己的 worker 线程（时钟 = 内容秒锚 + 墙钟漂移）。"""

    def __init__(self, hash16: str, session_id: str, x: dict):
        self.hash, self.sid = hash16, session_id
        self.day = _day_for(x.get("started_at"), x.get("tz"))   # 开课当天（按 tz）：日期锚
        self.after = 0                 # 游标：已喂到的最大 seq
        self.vbase = 0.0               # 时钟锚：最新一句的课内秒
        self.vwall = time.monotonic()  # 锚定那一刻的墙钟
        self.dirty = False             # 有新章节待写回
        self.finishing = False         # 收尾已启动（不许再喂）
        self.done = False              # 可从 state 移除
        self.lock = threading.Lock()
        self.chapters = {}             # 章 id → 最新 emit 记录（worker 线程写）
        self.lines = []                # 已喂的句子 {seq, en, t}（seq 升序）：造 Ref 的引文用
        self.bullets = {}              # 章 id → 只追加的要点（`_grow_bullets`）
        self.seen_hi = {}              # 章 id → 上一版要点覆盖到的最大句号
        self.duties = {}               # id → 一些事儿条目（先到先占，同 id 只留第一份）
        self.ups = []                  # 「谁写的」：(调用类, 上游 tag)，worker 线程追加 → meta.ups
        self.running = threading.Event()
        self.running.set()
        self.summ = _live.LiveSummarizer(chat=_chat_for(hash16, session_id, self.ups),
                                         append_atoms=None,   # runner 不落盘，全在内存
                                         chapter_path=None,
                                         emit=self._emit, clock=self._clock)
        threading.Thread(target=self.summ.run, args=(self.running,), daemon=True,
                         name=f"summary-{session_id}").start()

    def _clock(self) -> float:
        return self.vbase + (time.monotonic() - self.vwall)

    def _emit(self, p: dict) -> None:
        """收章节 + 一些事儿（summary.json 只装这两样）；atoms / gap 忽略。"""
        if not isinstance(p, dict):
            return
        kind = p.get("kind")
        if kind == "chapter":
            c = p.get("chapter") or {}
            with self.lock:
                cid = c.get("id")
                self.chapters[cid] = c
                got = _grow_bullets(self.bullets.get(cid, []), c, self.seen_hi.get(cid),
                                    self.sid, self.lines)
                self.bullets[cid] = got
                if c.get("para"):
                    self.seen_hi[cid] = max(self.seen_hi.get(cid) or 0, int(c.get("hi") or 0))
                self.dirty = True
        elif kind == "deadline":
            self._offer_duty(p)

    def _offer_duty(self, p: dict) -> None:
        """deadline payload → 条目（纯函数 `duty.candidate`）；过了的加稳定 id 存内存。

        id = sha1(quote) 前 12 位：同一条话重复报只留一份（网页「记下 / 忽略」按 id 对账）。
        新条目置 dirty —— 章节不会再变时也要写回（下个 tick 就走）。
        ⚠️ 跑在 LiveSummarizer 的 worker 线程 —— candidate 纯函数、失败整条丢弃，绝不抛。
        """
        try:
            cand = _duty.candidate(p, day=self.day)
            if not cand:
                return
            rid = hashlib.sha1(str(cand.get("quote") or "").encode("utf-8")).hexdigest()[:12]
            # cand.get：旧形状的 candidate（没 alt_date 那代）兑底 ""，不许 KeyError
            item = {"id": rid, **{k: cand.get(k, "") for k in _DUTY_KEYS}}
            with self.lock:
                if rid not in self.duties:
                    self.duties[rid] = item
                    self.dirty = True
        except Exception:                                  # noqa: BLE001
            pass


def _ref_for(sid: str, lines: list, src: list):
    """一条要点的 Ref（JSON 形，带引文）：区间 = src 的首尾句号；句子还没喂到 → 不带引文。"""
    a, b = min(src), max(src)
    ref = {"kind": "session", "sid": sid, "seq": [a, b]}
    ts = [float(ln["t"]) for ln in lines if a <= ln["seq"] <= b]
    if ts:
        ref["t"] = [min(ts), max(ts)]
    q = _ref.quote_for(lines, a, b)
    if q:
        ref["quote"] = q
    try:
        _ref.format_ref(ref)               # 形状闸：坏 sid / 坏句号 → 不带 Ref，要点照出
    except ValueError:
        return None
    return ref


def _grow_bullets(old: list, c: dict, seen_hi, sid: str, lines: list) -> list:
    """S11 只追加：这一版段落里「讲新内容」的句子接到旧要点后面，旧的一条不动。

    新内容 = 引用的最大句号 > 上一版覆盖到的句号（`seen_hi`；第一版 = 整段都算新）。
    `lead`（结论句）每版都会重写，只在第一版收；之后只收 `body` 里的新句。
    段落合成失败时上层原样再发上一版 —— 句号没涨，这里自然什么都不加。
    """
    para = c.get("para")
    if not isinstance(para, dict):
        return old
    first = seen_hi is None and not old
    items = ([para.get("lead")] if first else []) + list(para.get("body") or ())
    floor = 0 if first else int(seen_hi or 0)
    out = list(old)
    for it in items:
        if not isinstance(it, dict):
            continue
        src = [x for x in (it.get("src") or ()) if isinstance(x, int)]
        text = str(it.get("zh") or it.get("en") or "").strip()
        if not src or not text or max(src) <= floor:
            continue
        b = {"id": f"c{c.get('id')}-{len(out) + 1}", "text": text, "refs": []}
        ref = _ref_for(sid, lines, src)
        if ref:
            b["refs"].append(ref)
        out.append(b)
    return out


def _para_zh(para) -> str:
    if not isinstance(para, dict):
        return ""
    out = []
    lead = para.get("lead")
    if isinstance(lead, dict) and str(lead.get("zh") or "").strip():
        out.append(str(lead["zh"]).strip())
    for b in para.get("body") or ():
        if isinstance(b, dict) and str(b.get("zh") or "").strip():
            out.append(str(b["zh"]).strip())
    return "\n".join(out)


def _doc(s: _Session, final: bool) -> dict:
    """契约 §5 的形状（v2：顶层 `v`、每章 `bullets`；12-16 加顶层 `meta.ups`「谁写的」）—— 字段一个不多一个不少。"""
    with s.lock:
        chs = sorted(s.chapters.values(), key=lambda c: c.get("id") or 0)
        bullets = {k: list(v) for k, v in s.bullets.items()}
    chapters = []
    for i, c in enumerate(chs):
        lo, hi = int(c.get("lo") or 0), int(c.get("hi") or 0)
        # 拆章后旧章的范围缩了：落到新章那边的要点不再算这一章的（新章自己会重新收）
        bl = [b for b in bullets.get(c.get("id"), ())
              if not b["refs"] or lo <= b["refs"][0]["seq"][0] <= hi]
        chapters.append({
            "idx": i + 1,
            "title": str(c.get("title_zh") or c.get("title") or ""),
            "start_seq": lo,
            "end_seq": hi,
            "closed": c.get("status") == "final",
            # 老版网页只读 summary：给它同一份只追加的要点，一条一行（没要点时退回整段）
            "summary": "\n".join(b["text"] for b in bl) or _para_zh(c.get("para")),
            "points": [z for z in (str(x.get("zh") or x.get("en") or "")
                                   for x in (c.get("sentences") or ())) if z.strip()],
            "bullets": bl,
        })
    with s.lock:
        duties = list(s.duties.values())
    return {"v": 2, "session_id": s.sid,
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "final": bool(final), "chapters": chapters, "duties": duties,
            # 2026-12-16：这份总结是哪家写的（只有调用类 / 上游 tag / 次数）
            "meta": {"ups": billing.ups_of(getattr(s, "ups", ()))}}


def _gone(e) -> bool:
    return isinstance(e, SessionGone) or type(e).__name__ == "SessionGone"


def _drop(s: _Session) -> None:
    """SessionGone：直接丢掉 —— 不收尾、不写回（课已被删，final 无处可去）。"""
    s.finishing = True
    s.running.clear()
    try:
        s.summ.close()
    except Exception:                  # noqa: BLE001
        pass
    s.done = True


def _feed(client, s: _Session) -> None:
    lines = client.lines(s.hash, s.sid, s.after)
    if not lines:
        return
    newest = s.vbase
    for l in lines:
        seq, t = int(l.get("seq") or 0), float(l.get("t") or 0.0)
        en = str(l.get("en") or "")
        with s.lock:                   # 先记下原文再喂：章节回来时引文一定找得到
            s.lines.append({"seq": seq, "en": en, "t": t})
        s.summ.feed((seq, _hms(t), en, str(l.get("zh") or "")))
        s.after = max(s.after, seq)
        newest = max(newest, t)
    # ⚠️ 先喂完再推时钟：窗口边界只由「批与批之间 ≥75 s 的内容差」决定，批内不裂。
    s.vbase, s.vwall = newest, time.monotonic()


#: final 写回失败的重试间隔（秒）
FINAL_RETRY_S = (2.0, 5.0)


def _start_finish(client, s: _Session) -> None:
    """下课 → 收尾（残余窗 + 最后一章正式合成）→ 写回 final → done。独立线程，不阻塞 tick。"""
    s.finishing = True

    def work():
        try:
            # 先把上一 tick 之后到的句子喂进去（最后 ~20 s，或前几轮 lines() 失败攒下的）：
            # 原来直接收尾，最后一章缺尾巴（OCR 2026-12-02）。课已删 → 不写 final。
            try:
                _feed(client, s)
            except Exception as e:     # noqa: BLE001
                if _gone(e):
                    return
                print(f"[summary] 收尾前补拉失败 {s.sid}: {e}", flush=True)
            try:
                s.summ.finish(timeout_s=FINISH_TIMEOUT_S)
            except Exception as e:     # noqa: BLE001
                print(f"[summary] 收尾失败 {s.sid}: {e}", flush=True)
            # final 只写这一次、之后会话就从 state 里删了：失败重试两次（2 s / 5 s），不然整节课停在 closed=false
            doc = _doc(s, True)
            for wait in (*FINAL_RETRY_S, None):
                try:
                    client.put_summary(s.hash, s.sid, doc)
                    break
                except Exception as e:  # noqa: BLE001
                    if _gone(e):
                        break
                    print(f"[summary] final 写回失败 {s.sid}: {e}", flush=True)
                    if wait is None:
                        break
                    time.sleep(wait)
        finally:
            s.running.clear()
            s.done = True

    threading.Thread(target=work, daemon=True, name=f"summary-final-{s.sid}").start()


def tick(client, state: dict, now: float) -> None:
    """契约 §7：跨 tick 的东西全在 `state` 里；永不抛（内部吞掉、打日志）。"""
    try:
        _tick(client, state)
    except Exception as e:             # noqa: BLE001
        print(f"[summary] tick 失败（不影响笔记支）: {e}", flush=True)


def _tick(client, state: dict) -> None:
    sessions = state.setdefault("sessions", {})
    try:
        live = client.live()
    except Exception as e:             # noqa: BLE001
        print(f"[summary] live() 失败: {e}", flush=True)
        return
    seen = {(str(x.get("hash")), str(x.get("session_id"))) for x in live}
    for x in live:                      # 新课（超 20 节记日志跳过）
        k = (str(x.get("hash")), str(x.get("session_id")))
        if k in sessions:
            continue
        if len([s for s in sessions.values() if not s.done]) >= MAX_SESSIONS:
            print(f"[summary] 同时 {MAX_SESSIONS} 节课，跳过新课 {k[1]}", flush=True)
            continue
        try:
            sessions[k] = _Session(k[0], k[1], x)
        except Exception as e:         # noqa: BLE001
            print(f"[summary] 开课失败 {k[1]}: {e}", flush=True)
    for k, s in list(sessions.items()):
        try:                           # 坏一节不影响别的课
            if s.done:
                del sessions[k]
            elif s.finishing:
                continue
            elif k not in seen:
                _start_finish(client, s)   # 下课 / 3 h 没动静（live 只回 3 h 内的）
            else:
                _feed(client, s)
                if s.dirty:
                    # 先清再拍快照（OCR E2）：put 往返期间 worker 又 emit 的会重新置 dirty，下一 tick 补写；
                    # 原来 put 完才清，会把这段时间的新章节抹掉，要等下一次 emit（分钟级）才写回。
                    with s.lock:
                        s.dirty = False
                    try:
                        client.put_summary(s.hash, s.sid, _doc(s, False))
                    except Exception:
                        with s.lock:
                            s.dirty = True     # 失败留给下一 tick 重试（原语义）
                        raise
        except Exception as e:         # noqa: BLE001
            if _gone(e):
                print(f"[summary] 课没了，丢弃 {k[1]}", flush=True)
                _drop(s)
            else:
                print(f"[summary] 单课失败 {k[1]}: {e}", flush=True)
