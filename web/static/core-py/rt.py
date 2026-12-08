"""实时核心的浏览器胶水层：Soniox 原始消息 / 音频帧节拍进，一版快照（JSON 字符串）出。

`stream_core.py` 等 8 个文件是从 S1 穿刺目录**原样拷贝**的（一个字节都不改，P2 提纯后才换成
仓库里的正式模块）；本文件是网页版自己的一层，只做三件事：

1. 一条消息里按**桌面版主循环的同一顺序**推一拍：`tick()`（把到期的 P_stable 封口切出来）→
   `feed_msg()`。顺序不能反 —— 反了封口会晚一条消息，`tests/core/tape.test.ts` 拿 CPython 基线钉着。
2. 时钟注入：回放磁带里每条消息带 `_wall`（到达秒数），整堂课没有真时钟也能逐字复现；
   真链路里没有 `_wall`，退回 `time.monotonic()`。**不读别的环境**。
3. 输出一版快照（投影交给 TS 的 `project.ts`，这里只给数据）。

下课时走 `flush()`：直接调 `StreamCore.flush()` —— 桌面版收尾（`stream_asr._finish_stream`）
就是这一句，规则不在这里另发明。它只**封一次**（`_final` / `_nonfinal` 清空），所以重复调
不会让同一句进两次笔记。

不给回调、不写文件、不联网、不带计时（耗时在主线程量）。

⭐ **翻译相关的入口（W10）**也在这里，同样只做搬运：`build_request` / `build_draft_request`
调 `prompt_core` 拼请求体，`draft_begin` / `draft_accept` / `draft_final` 是
`draft_translate.DraftView` 的那三个判据。为什么不让 TS 重写一遍：过期判据与提示词都是桌面
的**同一份代码**，两边各写一份就等于放弃「逐字相同」这条判据。
⚠️ 本文件里有两段提示词文本：`TRANSLATE_TAIL`（桌面上属于
`cloud_translator.fix_and_translate_stream`）与 `DRAFT_BIAS_HEAD`（偏置重译，属于
`cloud_translator.translate_draft`；那个模块带着 httpx，搬不进浏览器）。两段都与桌面逐字相同。
`tests/translate/` 的 fixture 用桌面 CPython 真调一次生成，这里差一个字就会红。
"""
from __future__ import annotations

import json
import time
from typing import Any

from speaker_label import SpeakerLabeler
from stream_core import Sealed, StreamCore, _is_end
from semantic_seal import _PUNCT, CAP_WORDS, GATE_WORDS, HARD_WORDS, WINDOW_WORDS, cap_cut

import prompt_core
from draft_translate import DraftView
from prompt_core import DRAFT_SYSTEM_CLOUD, SYSTEM_PROMPT_CLOUD


def _sealed(s: Sealed, spk: str = "") -> dict[str, Any]:
    """`speaker` = Soniox 原始编号（没开分离 → `""`）；`spk` = 界面显示的字母（主讲 / 没标 → `""`）。"""
    return {"text": s.text, "lang": s.lang, "start": s.start_s, "end": s.end_s,
            "speaker": s.speaker, "spk": spk}


#: 碎句合并（只在开了 Soniox 翻译时）：少于这么多词算碎句；和下一句的停顿短于这个才并；合起来最多这么多词；
#: 扣着等下一句开头最多等这么久（秒，墙钟）。12-09 两盘真流离线量：70 句 → 55 句，≤4 词 18 → 6。
MERGE_WORDS = 6
MERGE_GAP_S = 1.0
MERGE_MAX_WORDS = 45
MERGE_HOLD_S = 1.0


class RealtimeCore:
    """一个会话一个实例。单线程用（Web Worker 里只有一条消息队列）。"""

    def __init__(self, *, stable_s: float | None = None) -> None:
        self._tape_now: float | None = None      # 回放：磁带给的到达秒数；真链路一直 None
        self._t0: float | None = None
        self._n_msgs = 0
        self._seq = 0
        self._notice: str | None = None
        self._caps = 0                           # 本课硬切了几次（快照 `caps`，遥测看崩塌多不多）
        kwargs: dict[str, Any] = {} if stable_s is None else {"stable_s": stable_s}
        self._core = StreamCore(clock=self._clock, **kwargs)
        # 说话人字母：与桌面 `main.py` 同一个状态机，每句封口按顺序喂一次（发出的字母永不回收）。
        self._spk = SpeakerLabeler()
        # Soniox 自带翻译（实验开关开时才有）：译文块按「到这块为止最后一个 final 原文 token 的 end_ms」挂号，
        # 封口时把 end_ms ≤ 句末的块交给那句（12-09 实测 70/70 句末正好是某块的结尾）。
        self._zh: list[list[Any]] = []           # [[end_ms, text], …]，按到达顺序，还没归到哪句的
        self._src_end = 0
        # ⚠️ 一句最后那块译文比句号晚约 50 ms 才到（单独一条消息），这时那句已经封口了：
        # 记住最近封出的几句（第几句, 句末 end_ms），晚到的块按 end_ms 归回去，走快照的 `zh_add`。
        self._n_sealed = 0
        self._recent: list[tuple[int, int]] = []
        self._zh_add: list[list[Any]] = []       # 这一拍要补给已封口句子的 [[第几句（从 1 起）, text], …]
        # 碎句合并（只在开了 Soniox 翻译时，见到第一个译文 token 起生效）：开翻译后 Soniox 按译文块打句号，
        # 同一段 5 分钟课 70 句 / ≤4 词的 26%，不开时 52 句 / 17%（12-09 两盘真流）。短句先扣住，
        # 紧接着还有话就并进下一句一起出；扣着时英文留在草稿行、中文留在草稿槽，界面上不消失。
        self._merge = False
        self._held: Sealed | None = None
        self._held_at = 0.0

    # ---- 时钟

    def _out(self, ss) -> list[dict[str, Any]]:
        out = []
        for s in ss:
            d = _sealed(s, self._spk.observe(s.speaker, s.text))
            self._n_sealed += 1
            self._recent = (self._recent + [(self._n_sealed, int(round(s.end_s * 1000)))])[-5:]
            zh = self._take_zh(s.end_s)
            if zh:
                d["zh_draft"] = zh              # 没开翻译就没有这个键：旧磁带的输出逐字不变
            out.append(d)
        return out

    def _pop_zh_add(self) -> list[list[Any]]:
        out, self._zh_add = self._zh_add, []
        return out

    def _hold(self, ss) -> list[Sealed]:
        """碎句合并：短句（< MERGE_WORDS 词）扣住；下一句紧接着（停顿 < MERGE_GAP_S）就并成一句。

        扣住的句子在三种情况下放出：下一句来了但隔得远 / 不同人说的 / 合起来太长；
        扣了 MERGE_HOLD_S 秒还没听到下一句的开头（老师停下来了）。
        """
        ss = list(ss)
        out: list[Sealed] = []
        if self._merge:
            for x in ss:
                h = self._held
                if h is not None:
                    self._held = None
                    if (x.start_s - h.end_s < MERGE_GAP_S and x.speaker == h.speaker
                            and len(h.text.split()) + len(x.text.split()) <= MERGE_MAX_WORDS):
                        x = Sealed(h.text + x.text, h.start_s, x.end_s, x.lang or h.lang, x.speaker)
                    else:
                        out.append(h)
                if len(x.text.split()) < MERGE_WORDS:
                    self._held, self._held_at = x, self._clock()
                else:
                    out.append(x)
        else:
            out = ss
        h = self._held
        if h is not None and not ss:
            st = self._draft_start()
            going = st is not None and st - h.end_s < MERGE_GAP_S
            if not going and self._clock() - self._held_at >= MERGE_HOLD_S:
                out.append(h)
                self._held = None
        return out

    def _take_zh(self, end_s: float) -> str:
        cut = int(round(end_s * 1000))
        took = [c for c in self._zh if c[0] <= cut]
        if not took:
            return ""
        self._zh = [c for c in self._zh if c[0] > cut]
        return "".join(c[1] for c in took)

    def _note_zh(self, msg: Any) -> None:
        """把一条消息里的译文 token 收起来（原文 token 照常交给 core，`parse_tokens` 会丢掉没时间戳的译文）。"""
        toks = msg.get("tokens") if isinstance(msg, dict) else None
        if not isinstance(toks, list):
            return
        for t in toks:
            if not isinstance(t, dict) or not isinstance(t.get("text"), str):
                continue
            if t.get("translation_status") == "translation":
                self._merge = True
                late = next((n for n, e in self._recent if e >= self._src_end), None)
                # 每块开头 Soniox 带一个空格（「 所以， 只有」）：中文不要词间空格，新块的第一个 token 去掉左空格
                if late is not None:             # 属于已经封口的那句
                    if self._zh_add and self._zh_add[-1][0] == late:
                        self._zh_add[-1][1] += t["text"]
                    else:
                        self._zh_add.append([late, t["text"].lstrip()])
                elif self._zh and self._zh[-1][0] == self._src_end:
                    self._zh[-1][1] += t["text"]
                else:
                    self._zh.append([self._src_end, t["text"].lstrip()])
            elif t.get("is_final") and isinstance(t.get("end_ms"), (int, float)) and not isinstance(t.get("end_ms"), bool):
                self._src_end = max(self._src_end, int(t["end_ms"]))

    def _clock(self) -> float:
        return self._tape_now if self._tape_now is not None else time.monotonic()

    def _elapsed(self) -> float:
        """本课已过的秒数（第一条消息 / 第一拍为 0）。"""
        now = self._clock()
        if self._t0 is None:
            self._t0 = now
        return now - self._t0

    # ---- 输入

    def feed(self, raw: str) -> str:
        """吃一条 Soniox 原始消息（`{"tokens": [...]}`，回放磁带里还带 `_wall`）。永不抛。"""
        sealed: list[dict[str, Any]] = []
        try:
            msg = json.loads(raw)
        except ValueError as e:                  # 库里坏行：给界面一条提示，别炸掉整堂课（U6）
            self._notice = f"消息不是 JSON：{e}"
            return self._snap(sealed)
        self._notice = None
        if isinstance(msg, dict):
            wall = msg.pop("_wall", None)        # 回放时钟，不进 core 的输入
            if isinstance(wall, (int, float)) and not isinstance(wall, bool):
                self._tape_now = float(wall)
        self._n_msgs += 1
        sealed.extend(self._out(self._hold(self._core.tick())))   # 主循环那一拍
        self._note_zh(msg)
        self._core.feed_msg(msg)
        sealed.extend(self._out(self._hold(self._core.take_sentences())))
        sealed.extend(self._seal_cap())
        return self._snap(sealed)

    def tick(self, seq: int) -> str:
        """音频帧节拍：没有新消息时也得推时钟，否则老师说完一句安静下来就永远封不了口。"""
        self._seq = int(seq)
        sealed = self._out(self._hold(self._core.tick()))
        sealed.extend(self._seal_cap())
        return self._snap(sealed)

    def flush(self) -> str:
        """下课收尾：手上还没封口的尾句强制定稿（桌面版 `_finish_stream` 同一条路）。

        `StreamCore.flush()` 自己会把 `_final` / `_nonfinal` 清空，所以调两次不会重复出句；
        这里不再加 `_wm_ms` 之类的新判据 —— 那句「不许自己发明规则」就是为了这个。
        """
        held = [self._held] if self._held else []
        self._held = None
        return self._snap(self._out(held + list(self._core.flush())))

    # ---- 标点崩塌兜底（2026-11-30）

    def _seal_cap(self) -> list[dict[str, Any]]:
        """未封口文字太长就硬切一刀：桌面 `SemanticSealer.step()` 在「模型没给出位置」时的那条路。

        为什么：本核心只在句末标点 / 换人时封口；Soniox 标点崩塌（10-28 CHE002A）时草稿会无限长，
        翻译、笔记、界面全跟着卡（网页 11-24 实测一句 1494 字，定稿译文还会被 max_tokens 截断）。
        判据与桌面同一组常量（`semantic_seal.py` 切片）：≥ `GATE_WORDS` 词且通篇没标点、到 `CAP_WORDS`
        词才切；有逗号也一路没句号的，到 `HARD_WORDS` 词切。切点 = `cap_cut`（留 3 词余量、不停在虚词上）。
        没有模型那一步（要在 Worker 提示词白名单里加一条才能调）—— 先上兜底，按真课数据再决定要不要接。
        健康课不会走到这里：40 词内没有任何标点的句子 ≈ 0（桌面 ECS170 / 10-26 两课实测）。
        """
        words = self._core.unsealed_words()
        n = len(words)
        if n < max(GATE_WORDS, CAP_WORDS):
            return []
        if n < HARD_WORDS and _PUNCT.search(" ".join(words)):
            return []                            # 有标点：句号路径会封，别抢
        # 哪条路切的（2026-12-08，遥测分开数）：gate = 通篇没标点（真·标点崩塌，桌面这时会问模型找切点）；
        # hard = 有逗号、一路没句号到 HARD_WORDS（语速快的老师常见，12-08 两节 864 句里 11 次）。
        # 网页**不接**模型那一步，判据与触发条件见 docs/reference/DECISION-web-semantic-seal-20261208.md。
        path = "hard" if _PUNCT.search(" ".join(words)) else "gate"
        off = max(0, n - WINDOW_WORDS)
        cut = cap_cut(words[off:])
        if cut is None:
            return []
        k = off + cut
        if not self._core.seal_through_word(k, words[:k + 1]):
            return []
        self._caps += 1
        held = self._out([self._held]) if self._held else []
        self._held = None
        return held + [dict(d, cut="cap", cap=path) for d in self._out(self._core.take_sentences())]

    # ---- 输出

    def _draft_start(self) -> float | None:
        """当前未封口那句的起点（音频秒）。

        `StreamCore.draft_text()` 只给文本，没有公开的起点访问口；这里只**读**它手上还没封口的
        token（`_final` + `_nonfinal`），不改状态。取不到就是 `None`，投影那边退回 `now`。
        """
        toks = getattr(self._core, "_final", []) + getattr(self._core, "_nonfinal", [])
        return min(t.start_ms for t in toks) / 1000.0 if toks else None

    def _cand(self) -> str:
        """投机定稿翻译的候选句：未封口 token 里第一个句末标点为止的那句（2026-12-09）。

        P_stable 要等句末标点在 non-final 里稳 0.3 s 才封口；TS 那边拿这句先发定稿翻译，
        封出来的句子逐字相同就直接用那条流（离线重放 3 段录音：81% 的句子早 0.30 s，白发约 1%）。
        拼法与 `StreamCore._seal` 同一句（end_ms ≤ 句末 token 的 end_ms），只**读**，不改状态。
        """
        toks = getattr(self._core, "_final", []) + getattr(self._core, "_nonfinal", [])
        end = next((t for t in toks if _is_end(t.text)), None)
        return "".join(t.text for t in toks if t.end_ms <= end.end_ms) if end is not None else ""

    def _snap(self, sealed: list[dict[str, Any]]) -> str:
        return json.dumps(
            {
                "now": self._elapsed(),
                "draft": (self._held.text if self._held else "") + self._core.draft_text(),
                "draft_start": self._held.start_s if self._held else self._draft_start(),
                "cand": self._cand(),
                "draft_zh": "".join(c[1] for c in self._zh),
                "zh_add": self._pop_zh_add(),
                "sealed": sealed,
                "n_msgs": self._n_msgs,
                "seq": self._seq,
                "notice": self._notice,
                "caps": self._caps,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )


_CORE = RealtimeCore()


# ── 翻译：请求体（桌面 `CloudTranslator.fix_and_translate_stream` 的同一段尾句）

#: 定稿句末尾的任务指令。**逐字**抄桌面 `cloud_translator.fix_and_translate_stream` ——
#: 那个模块 import httpx，进不了浏览器；`tests/translate/fixtures.py` 用桌面 CPython
#: 把完整请求体生成成 fixture，这里改一个字就对不上。
TRANSLATE_TAIL = (
    "Now translate the ASR utterance above into Chinese and output exactly:\n"
    "ZH: <Chinese translation of the CORRECTED sentence>\n"
    "EN: <same utterance with ASR mishearings fixed>\n"
    "Do not repeat the course-terms list. No headings."
)


def _config(cfg: str | None) -> dict[str, Any]:
    """一句的术语/课程配置（TS 那边一次给全，这里不读环境变量、不查表）。

    缺字段一律当空：网页版还没有术语表与课名，空配置出来的 prompt 与桌面空术语表时逐字相同。
    """
    try:
        raw = json.loads(cfg) if cfg else {}
    except ValueError:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    return {
        "domain": str(raw.get("domain") or ""),
        "terms": list(raw.get("terms") or []),
        "core": list(raw.get("core") or []),
        "always": list(raw.get("always") or []),
        "term_zh": dict(raw.get("term_zh") or {}),
        "ctx_chunk": int(raw.get("ctx_chunk") if raw.get("ctx_chunk") is not None else 10),
        "max_context": int(raw.get("max_context") if raw.get("max_context") is not None else 2),
    }


def _context(context_json: str) -> list[str]:
    try:
        ctx = json.loads(context_json) if context_json else []
    except ValueError:
        ctx = []
    return [str(x) for x in ctx] if isinstance(ctx, list) else []


def build_request(en: str, context_json: str, cfg: str, zh_draft: str = "") -> str:
    """定稿句的请求体 → `{"system", "user"}`（JSON 字符串）。

    拼法全在 `prompt_core.user_content`（两种布局 / 译名段位置 / 前缀缓存顺序都是它的判据），
    这里只补尾句 —— 与桌面 `fix_and_translate_stream` 逐字相同。
    `zh_draft` 非空 = 这句屏上已有的 Soniox 中文草稿（只有网页 sxzh 模式会传，2026-12-10）：
    插在「ASR utterance」那段之后、尾句之前（见 `FINAL_DRAFT_HEAD`）。空则一个字符都不加，
    与桌面逐字相同（fixture 钉着）。system 不动 → Worker 白名单不用重生成。
    """
    c = _config(cfg)
    user = prompt_core.user_content(
        c["domain"], c["terms"], c["core"], c["always"], c["term_zh"],
        en, _context(context_json), TRANSLATE_TAIL,
        ctx_chunk=c["ctx_chunk"], max_context=c["max_context"], zh=True)
    if zh_draft.strip():
        user = _final_draft(user, en, zh_draft.strip())
    return json.dumps({"system": SYSTEM_PROMPT_CLOUD, "user": user},
                      ensure_ascii=False, sort_keys=True)


def build_draft_request(en: str, context_json: str, cfg: str, prev_zh: str = "") -> str:
    """草稿句的请求体（`prompt_core.draft_user` + `DRAFT_SYSTEM_CLOUD`）。

    与桌面 `CloudTranslator.translate_draft` 一致：带前文（`CLASSLIVE_DRAFT_CONTEXT` 默认开），
    关掉那条开关在老版桌面上只是「消息 = 原文」，浏览器里没必要留那个口子。
    `prev_zh` 非空 = 同一句上一版显示的中文（偏置重译，2026-12-10）：插在 Current speech
    那段之前，措辞与桌面 `cloud_translator.DRAFT_BIAS_HEAD` 一字不改 —— 桌面那边也是
    拼装层插、纯函数层（prompt_core）不动，这里照同一个位置。空则一个字符都不加，
    与老消息逐字相同（fixture 钉着）。
    """
    c = _config(cfg)
    user = prompt_core.draft_user(c["domain"], c["always"], c["term_zh"], en,
                                  _context(context_json))
    if prev_zh:
        user = _draft_bias(user, en, prev_zh)
    return json.dumps({"system": DRAFT_SYSTEM_CLOUD, "user": user},
                      ensure_ascii=False, sort_keys=True)


#: ⚠️ 单端：网页，待重构时进共用核心（2026-12-10 owen-60：两端都要用时才放进 core-py；桌面没有 Soniox 中文草稿）
#: 定稿带草稿（网页 sxzh 模式独有，桌面没有 Soniox 中文草稿）。措辞与 lecture-live 仓库 12-10 实验
#: `~/.classlive/eval/frontier-exp-20261210/biasfinal/ab3.py` 的 `HEAD` + `V2` 一字不改：
#: 84 句真课重放，整句被换 52→40、盲评通顺/好读/重点都赢不带草稿的、坏草稿漏进定稿 1/84
#: （docs/design/redesign-20261208/RESEARCH-frontier-supplement-20261209.md ①）。
#: ⚠️ 别改成「对的沿用」那种写法：同一实验里它把 Soniox 的直译腔和「呃」带进定稿，好读输给不带草稿。
FINAL_DRAFT_HEAD = (
    "Machine draft of this utterance already shown to the viewer (fast and literal; may contain mistranslations, "
    "wrong terms, ASR errors, filler words or stiff word-for-word phrasing. "
    "Write your translation exactly as you normally would (natural, concise, fillers and false starts dropped); only where your wording "
    "and the draft's are equally good, prefer the draft's so the viewer's text changes less. Never copy an error):\n")


def _final_draft(user: str, en: str, zh_draft: str) -> str:
    """把草稿段插在最后一个「ASR utterance:\n<en>\n\n」之后（user_content 以它 + 尾句收尾）。"""
    mark = "ASR utterance:\n" + en + "\n\n"
    at = user.rfind(mark)
    if at < 0:
        return user
    cut = at + len(mark)
    return user[:cut] + FINAL_DRAFT_HEAD + zh_draft + "\n\n" + user[cut:]


#: 偏置段的抬头。措辞与桌面 `cloud_translator.DRAFT_BIAS_HEAD`（源头：lecture-live 仓库
#: docs/design/redesign-20261208/ab/biased_class_ab.py 的 `BIAS`，A/B 4 实测用的就是这段话）
#: 一字不改。放在 rt.py 而不是 prompt_core：桌面那边也是拼装层（cloud_translator）插、
#: 纯函数层不动；prompt_core 的临时来源在桌面 lecture-live-prompt 分支，不能从这里改。
DRAFT_BIAS_HEAD = ("Previous draft translation of this same sentence (reuse its wording where it is still correct; "
                   "change only what the new English requires, and append the rest):\n")
#: Current speech 那段的完整抬头（拿整段当切点，不会切进正文里出现的同名子串）。
_DRAFT_CURRENT = "Current speech (may stop mid-sentence; translate only what is there):\n"


def _draft_bias(user: str, en: str, prev_zh: str) -> str:
    """把偏置段插在 Current speech 之前；没有那段（三样皆空、消息 = 原文）则补齐两段。"""
    if _DRAFT_CURRENT in user:
        head, cur = user.split(_DRAFT_CURRENT, 1)
        return head + DRAFT_BIAS_HEAD + prev_zh + "\n\n" + _DRAFT_CURRENT + cur
    return DRAFT_BIAS_HEAD + prev_zh + "\n\n" + _DRAFT_CURRENT + en


# ── 翻译：草稿的过期判据（`draft_translate.DraftView`，一个字都不在这里重写）


class _Draft:
    """`DraftView` + 一个自增的送翻序号（桌面 `main` 那边由主循环发号）。

    ⚠️ `DraftView` 用线程锁保护 `_seq_gen`；Pyodide 里只有一条消息队列，加锁也无害。
    """

    def __init__(self) -> None:
        self.view = DraftView()
        self.seq = -1
        self.stats = self.view.stats          # 同一个 dict（桌面收尾打印用它）

    def begin(self, seg: int, text: str) -> dict[str, Any]:
        """新草稿：要不要清掉屏上的中文 + 这句话的代次 + 这次送翻的序号。"""
        self.seq += 1
        clear = self.view.on_draft(int(seg), text)
        gen = self.view.generation()
        self.view.note_submitted(self.seq, gen)
        return {"clear": clear, "gen": gen, "seq": self.seq}

    def accept(self, seq: int, seg: int, gen: int) -> bool:
        return self.view.accept(int(seq), int(seg), int(gen))

    def final(self, seg: int) -> bool:
        return self.view.on_final(int(seg))


_DRAFT = _Draft()


def draft_begin(seg: int, text: str) -> str:
    """一份新英文草稿到了 → `{clear, gen, seq}`。`clear` = 界面该清掉上一句的中文。"""
    return json.dumps(_DRAFT.begin(seg, text), sort_keys=True)


def draft_accept(seq: int, seg: int, gen: int) -> bool:
    """这份译文还能上屏吗（过期 / 更新的已显示 / 该段已定稿 → False）。"""
    return bool(_DRAFT.accept(seq, seg, gen))


def draft_final(seg: int) -> bool:
    """某段定稿了（`DraftView.on_final`；返回值 = 该不该清掉草稿槽）。"""
    return bool(_DRAFT.final(seg))


def feed(raw: str) -> str:
    return _CORE.feed(raw)


def tick(seq: int) -> str:
    return _CORE.tick(seq)


def flush() -> str:
    return _CORE.flush()


def reset() -> None:
    """换一盘磁带 / 开一堂新课：模块级单例清空（`import rt` 不会再执行一遍）。

    浏览器那边不用它 —— 换会话就 `dispose()` 换 Worker；这里给同一份 Pyodide 上连跑多盘磁带的测试用。
    """
    global _CORE, _DRAFT
    _CORE = RealtimeCore()
    _DRAFT = _Draft()
