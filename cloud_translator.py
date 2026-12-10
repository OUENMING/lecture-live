"""云端翻译(DeepSeek OpenAI 兼容接口, 流式)。

与本地 Translator 同接口: warmup / fix_and_translate_stream / translate_draft / Result,
方便 run() 里用 --engine 切换与自动降级。

注意: 本模块只有 **文本** 出本机(翻译不碰音频); 音频的去向见 `final_asr.py`(3.9.0 起定稿转写默认走云端, 可关);key 优先取 --api-key, 其次环境变量
再次 `~/.classlive/credentials`(见 `paths.credentials`)。

⚠️ **3.9.3 起不再读旧位置 `<仓库>/.deepseek_key`**（文件本身一个字节都没动）——
   通行码上线后要让大家换到作者的码，而这一路会**顶上来**，让搬家看起来像没发生。
"""
from __future__ import annotations
import json, os, pathlib

import direct_route
import llm_client
from translator import (Result, _StreamParser, _clean_fix, domain_block,
                        select_term_parts, term_zh_block)

# 云端用**英文** system prompt: 实测比中文指令首字快约 15%(0.51s vs 0.60s),
# 译文也更自然; 符合 DeepSeek 官方"提示词保持单一语言"的建议。
SYSTEM_PROMPT_CLOUD = """You are a simultaneous interpreter for university lectures.
The user gives one utterance of English lecture speech (already transcribed by ASR),
the course title, the course terminology, and recent context.

Output exactly two lines and nothing else:
ZH: <fluent, accurate Chinese translation OF THE CORRECTED SENTENCE>
EN: <the same sentence with ASR mishearings fixed>

Rules:
1) Silently fix mishearings FIRST, then translate the fixed reading. If you change a word
   on the EN line, the ZH line must reflect the fix — never translate an uncorrected
   garble literally.
2) Fix only clear ASR mishearings (homophones, missing words, proper nouns, technical
   terms). When a word is close in sound to a course term, it is almost certainly a
   mishearing — use the term. Examples:
   "we're max chocolate properties" -> "we're macroscopic properties";
   "how we measure the stalcy" -> "how we measure the statistics";
   "average on the lacker level" -> "average on the lattice level".
3) Keep wording that is already correct and not close to any term exactly as-is.
   Do NOT rewrite, polish, reorder or summarise it (guard against over-correction).
4) Render technical terms the way Chinese textbooks do.
5) If the input is just a list of terms or syllabus keywords, translate them word by word;
   never output a summary heading like "课程术语" or "翻译". """

DRAFT_SYSTEM_CLOUD = ("You are a real-time subtitle translator. "
                      "Translate the user's English speech into Chinese. "
                      "Output ONLY the Chinese translation, no labels, no explanation.")

#: 草稿 user 消息里本句那段的抬头（`_draft_user` 与 ctx 关掉时的偏置兜底共用；冻结布局测试钉着）。
DRAFT_CURRENT_HEAD = "Current speech (may stop mid-sentence; translate only what is there):\n"
#: ⭐ 偏置重译（2026-12-10 Owen 定上线，A/B 4）：同一句的草稿重译时，user 消息里带上上一版
#: 草稿译文，让云端沿用措辞、只改新英文要求改的。措辞与 A/B 实验脚本
#: `lecture-live 仓库 docs/design/redesign-20261208/ab/biased_class_ab.py` 的 `BIAS` 一字不改 ——
#: 实验测的就是这段话，改一个字结论就作废。插在 `DRAFT_CURRENT_HEAD` 那段之前。
DRAFT_BIAS_HEAD = ("Previous draft translation of this same sentence (reuse its wording where it is still correct; "
                   "change only what the new English requires, and append the rest):\n")

# 只矫正、不翻译。同样用英文 prompt(与 SYSTEM_PROMPT_CLOUD 同理由: 首字更快)。
FIX_SYSTEM_CLOUD = """You are an ASR transcript corrector for university lectures.
The user gives one utterance of English lecture speech transcribed by ASR, the course title,
the course terminology, and recent context.

Fix ONLY clear ASR mishearings (homophones, missing words, proper nouns, technical terms).
When a word is close in sound to a course term, it is almost certainly a mishearing — use
the term. Examples:
"we're max chocolate properties" -> "we're macroscopic properties";
"how we measure the stalcy" -> "how we measure the statistics";
"average on the lacker level" -> "average on the lattice level".
Keep wording that is already correct and not close to any term exactly as-is. Do NOT
rewrite, polish, shorten, reorder or summarise it (guard against over-correction).

Output ONLY the corrected English sentence on one line. No label, no quotes, no explanation,
and never any Chinese."""

# ---- 按需讲解 / 追问(Phase 2) ----
# 讲解**不是翻译**: 上面两个 prompt 的产物是 ZH:/EN: 两行, 讲解是一段散文。
# 所以 answer_stream 自己发请求、自己收流, 不复用 _StreamParser / _retry_plain。
ANSWER_SYSTEM = """You explain a university lecture to a student who is listening to it live.

The user gives you lecture speech (the lecturer's own words, transcribed by ASR, in
chronological order) and one question asked by the student. Answer the question.

LANGUAGE — this is a hard requirement:
- Write the answer in CHINESE (简体). The student is a non-native English speaker sitting in
  an English lecture. The whole point of this answer is to make the lecture understandable,
  so it must be in the language they read fastest. Plain wording, short sentences.
- Keep the ENGLISH where it matters: after the Chinese explanation put ONE short line
  starting with "EN：" carrying the lecturer's exact wording or the technical term in
  English. That line is what the student matches against the slides and the exam paper —
  the exam is in English, so the term must be visible in English. A few words, not a
  sentence, and never an English version of the whole answer.
- Do NOT produce an English version of the answer. Do NOT label anything "ZH:".

STRUCTURE:
1. First answer the question about what the lecturer just said: what the thing is and
   why they are saying it. Quote the lecturer's exact words when the wording matters.
2. Then ONE line placing it in the lecture — where this sits in what has been said so far.
3. Only if it genuinely helps: outside background, on its own line starting with the
   exact label "背景：" (those two characters and the full-width colon — do not write
   "Background:", do not translate the label). Everything under "背景：" is NOT from the
   lecture. Never blur the two, and never present outside knowledge as if the lecturer
   had said it.

RULES:
- Ground every claim about the lecture in the transcript you were given. If the
  transcript does not contain the answer, say so plainly rather than inventing what
  the lecturer said.
- Length is not the problem — understanding in the moment is. You may be much longer
  than a subtitle, but every sentence must help that. No filler, no restating the
  question, no summary of the whole lecture.
- PLAIN TEXT ONLY. The answer is rendered in a small caption panel with no markdown
  renderer: `**bold**`, `#` headings, bullet markers, backticks, tables and LaTeX all
  show up literally as punctuation and turn the answer into noise. Emphasis comes from
  word order and the "EN：" lines, never from markup.
- Use the course terms exactly as they are written in the course-terms list."""

# ❓ 轻点拨（计划 §G1）: 课中按下「没听懂」后给的**一句话**。不是讲解 —— 讲解有「讲一下」,
# 这里只求让二语听者立刻接上; 一行显示在术语格里, 所以硬限字数。
HINT_SYSTEM = (
    "你在帮一个母语是中文、正在听英文课的学生。下面是老师刚讲的几句（英文，可能有语音识别错误）。"
    "用一句不超过 35 个汉字的中文说出这段的核心意思，让他马上跟上。"
    "只依据这几句，不补充外部知识；拿不准就说得保守。"
    "只输出这一句，不要前缀、引号、换行。")
HINT_MAX_CHARS = 60

# 讲解的 max_tokens。220(翻译路径各处用的)是**单句**预算, 讲解必须长得多。
# 1400 的依据(实测, 非估计): 用 sessions/ 里一节真课(326 句真实转录)连问 3 轮,
# DeepSeek 官方 usage.completion_tokens = 499 / 375 / 786 —— 即一次"讲清楚"的自然
# 长度 400–800 token。先按 900 试过, 最长那次(786)离上限只剩 15%, 会被截在半句上,
# 故取 ~1.8x 最长实测 = 1400。这是**上限不是目标**: 实测三次都在自然处收尾,
# 没有一次顶到上限。
# (DeepSeek 官方: 非思考模式 max_tokens 默认 8K、允许 1–384K —— 显式给一个小值
#  是刻意的反啰嗦选择, 不是接口要求。)
ANSWER_MAX_TOKENS = 1400


def answer_user_content(question: str, transcript: list[str], follow_up: bool,
                        context: str = "") -> str:
    """本轮 user turn 的正文 —— **公开**给调用方: 追问线程要把**逐字相同**的字符串
    写回 history(否则下一轮的前缀就变了, 转录底座会在历史里凭空消失)。

    转录块只出现在这**一个** user turn 里: 不新开一个 user turn 专门塞转录 ——
    user/assistant 严格交替是各 OpenAI 兼容实现都吃的最安全形状(DeepSeek 在
    部分模型上明确要求交替), 连续同角色消息的容忍度不统一。

    `context`: **全库检索**捞回来的历史材料（`find.as_context()` 的输出）。
    ⚠️ 它插在**最前面**，而 `Question: <原话>` 仍然**在最后** —— 那是刻意的：
       `obsidian_writer._asked_question()` 用 `partition("\\n\\nQuestion: ")` **反解**
       用户原话（`partition` 取的是**第一个**匹配），所以
       ① `Question: ` 那行必须是最后一段，② 前面任何一段都**不能**含这个串。
    ⚠️ 空串 = **整段不加**。别在这里写"没搜到"——prompt 里多一句这种话只会让模型围着它绕。

    ⚠️ 末尾那行 `Question: <原话>` 会被 `obsidian_writer._asked_question()` 反解
    回来 —— 落盘"我问过什么"要的是用户原话, 不去猜。改这里的形状 = 同时改那边。"""
    block = "\n".join(t for t in transcript if t)
    parts: list[str] = []
    if context:
        parts.append("Related material retrieved from **earlier lectures** by keyword "
                     "search. It may be irrelevant — judge for yourself, and say so "
                     "if it doesn't help:\n" + context)
    if block:
        head = ("New lecture speech since your last answer (chronological):"
                if follow_up else "Lecture transcript so far (chronological):")
        parts.append(f"{head}\n{block}")
    parts.append(f"Question: {question}")
    return "\n\n".join(parts)


KEY_FILE = pathlib.Path(__file__).with_name(".deepseek_key")
DEFAULT_BASE = llm_client.BASE

# 模型偶尔把"术语表/标签"回显成译文(小模型 + 长术语块时的已知幻觉)
_ECHO_MARKERS = ("课程术语", "术语表", "术语解析", "以下翻译", "翻译如下", "校正及翻译")


#: 定稿（ZH + EN 两段）的输出预算：短句 220（原值），长句按原文长度加，封顶 400 ——
#: Worker 只把 ≤400 的请求走快路由，网页请求也被封顶在 400。
#: ⭐ 2026-11-20：488 字符的句子 220 不够，EN 段被截断（见 translator.en_fix_truncated）。
FINAL_MAX_TOKENS_MIN = 220
FINAL_MAX_TOKENS_MAX = 400


def final_max_tokens(en: str) -> int:
    """中文约 0.45 字/英文字符、DeepSeek 约 0.6 token/汉字，英文约 4 字符/token → 合计约 0.53 token/字符；
    取 0.75 留余量。网页 `web/src/lib/translate/stream.ts` 的 `finalMaxTokens` 同口径。"""
    return max(FINAL_MAX_TOKENS_MIN, min(FINAL_MAX_TOKENS_MAX, round(len(en or "") * 0.75)))


def _looks_like_echo(zh: str, en: str) -> bool:
    z = (zh or "").strip()
    if not z:
        return True
    if any(m in z for m in _ECHO_MARKERS):
        return True
    # 输入很长却只吐出几个字 -> 大概率被截断/回显
    return len(en.split()) >= 10 and len(z) < 6


def load_test_key() -> str:
    """实验 / 探针 / A/B 用的 key：`~/.classlive/test-key`（test1 通行码）。

    ⚠️ **不回落**到 `load_api_key()` —— 回落就又记到作者自己的码上了（2026-10-14 那次）。
       没有这个文件就直接退出，让人去建。真用户路径（上课 / `rebuild_note`）别用它。
    """
    from paths import test_key
    p = test_key()
    try:
        k = p.read_text(encoding="utf-8").strip()
    except OSError:
        k = ""
    if not k:
        raise SystemExit(f"缺测试 key：{p}（放 test1 通行码，chmod 600）—— 实验不许用作者自己的码")
    return k


def load_api_key(explicit: str | None = None) -> str | None:
    """key 来源顺序: `--api-key` → `$DEEPSEEK_API_KEY` → `~/.classlive/credentials`。

    ⚠️ 为什么 `credentials` 不在安装目录里: 那个目录会被 `cl update` 的 `git pull` 更新 ——
    用户数据不该住在会被更新覆盖的地方（`paths.py` 文件头那两套约定就是这个理由）。
    `.gitignore` 挡的是"被推上 GitHub"，挡不住"被更新洗掉"。
    ⚠️ **不自动搬**用户的密钥 —— 3.9.3 之前是只提示、命令由他自己跑
    （`secrets-via-interactive-login`）；3.9.3 起那条提示连同那条读取路径一起退休了
    （见函数体末那几条注释）。
    """
    if explicit:
        return explicit.strip()
    env = os.environ.get("DEEPSEEK_API_KEY")
    if env:
        return env.strip()
    try:
        from paths import credentials as _credentials
        c = _credentials()
    except Exception:                                     # noqa: BLE001
        c = None
    if c is not None and c.exists():
        try:
            mode = c.stat().st_mode & 0o777
            if mode & 0o077:
                print(f"⚠ {c} 权限是 {mode:o} —— 别的用户也读得到, 建议 chmod 600")
        except OSError:
            pass
        return c.read_text(encoding="utf-8").strip()
    # ⭐ 3.9.3：**不再读**旧位置（原来的 `if KEY_FILE.exists(): … return …`）。
    #    理由：通行码上线后要让所有人换到作者的码，而这一路排在 `credentials` 后面、
    #    会**顶上来** —— 只挪 `~/.classlive/credentials` 的话，从没搬过家的老用户
    #    看起来像"什么都没发生"（`keyentry.clear_legacy_key` 的 docstring 有完整论证）。
    #    ⚠️ **那个文件一个字节都没动** —— 想在终端里接着用它，
    #       `cp .deepseek_key ~/.classlive/credentials` 就回到原来的行为。
    #    ⚠️ `KEY_FILE` 常量留着：它是**那个旧位置的唯一定义点**，注释和迁移说明要引用它。
    return None


def _lines_or_none(lines: list[str]) -> str:
    return "\n".join(lines) if lines else "(none)"


#: 云端前文块大小的默认值（CLI `--cloud-context`、构造器、`load_translator` 都用它）。0 = 老的滑动窗口。
DEFAULT_CTX_CHUNK = 10


#: 分阶段超时（2026-10-11）：只给一个 30 s 时，教室 Wi-Fi 黑洞路由下 `final_worker` 会在**一句**上
#: 死等到 30 s 才降级本地；连接建不起来 / 流中途 10 s 一个字都不来，就该当场交给 EngineRouter。
#: ⚠️ `read` 是**两块数据之间**的空闲上限，不是整次请求的总时长 —— 长回答照样能流完。
CONNECT_TIMEOUT_S = 5.0
READ_TIMEOUT_S = 10.0
#: 空闲连接保活（2026-10-16 B3）：httpx 默认 `keepalive_expiry=5 s`，而作者两节课里 74% 的
#: 相邻段间隔 >5 s（中位 8.9 s）—— 几乎每句都重新 TCP+TLS 握手（2 个往返；中国用户首包
#: 395 ms 的大头）。都柏林实测：间隔 7 s 时默认 38 ms → 60 s 保活 14 ms（中位，各 5 次）。
#: 睡眠后的半开连接另有 `reset_connections` 管。
KEEPALIVE_S = 60.0


def _pool_limits():
    import httpx
    return httpx.Limits(keepalive_expiry=KEEPALIVE_S)


class CloudTranslator:
    """DeepSeek 流式翻译。失败由调用方捕获后降级本地。"""

    def __init__(self, api_key: str, model: str, base_url: str = DEFAULT_BASE,
                 glossary_terms: list[str] | None = None, max_context: int = 2,
                 timeout: float = 30.0, core: list[str] | None = None,
                 course_terms: list[str] | None = None, domain: str = "",
                 collect_usage: bool = False, ctx_chunk: int = DEFAULT_CTX_CHUNK,
                 term_zh: dict | None = None):
        import httpx
        self._key = api_key
        self._model = model
        # 一人一码：通行码 `cl-…` 走 Owen 的 Worker（只在调用方没指定地址时改道）。
        self._base = (llm_client.base_for(api_key) if base_url == DEFAULT_BASE else base_url).rstrip("/")
        self._auth = llm_client.headers(api_key)
        self._terms = glossary_terms or []
        self._core = core or []
        self._course_terms = course_terms or []
        #: ⭐ #4 B2：本课「英文 → 中文」译名表（`translator.term_zh_map` 建好后由工厂传进来）。
        #:    命中的条目按 `translator.select_term_zh` 注入每句 prompt 的**变化段**（不注入全表）。
        self._term_zh = dict(term_zh or {})
        #: ⭐ 术语注入的**只读计数**（`select_terms` 填，**不改它的返回值契约**）。
        #: 用途：判断「术语系统值不值」—— 见 `CLAUDE.md` 提到的注入成本模型。
        #: ⚠️ 名字与 `translator.Translator.term_stats` **必须一致** ——
        #:    `main.py` 收尾时两个引擎各读一次再合并（它俩本来就各有一份）。
        self.term_stats: dict = {}
        self._domain = domain
        self._max_ctx = max_context
        #: ⭐ 块对齐窗口（2026-10-04）。>0 = 以这么多句为一块；0 = 老的「最近 max_context 句」滑动窗口。
        #: 为什么：滑动窗口每句都整体右移 → 消息前缀每句都变 → DeepSeek 前缀缓存只能命中
        #: system + 术语那一小截（实测约 46%）。块对齐窗口在同一块内起点不动，前缀逐字相同，
        #: 实测命中 70–75%、首字 p50 0.78s → 0.65s、输入成本约 −39%，而且带的前文更多（10–19 句）。
        #: 数据与取舍见 docs/experiments/context_ab.md。⚠️ `ctx_chunk>0` 时 `max_context` **不起作用**。
        self._ctx_chunk = max(0, int(ctx_chunk))
        self._timeout = httpx.Timeout(timeout, connect=min(timeout, CONNECT_TIMEOUT_S),
                                      read=min(timeout, READ_TIMEOUT_S))
        # 汇总最近一次请求的 usage(含 prompt_cache_hit_tokens / miss)。
        # 开着才给请求加 stream_options, 否则线上请求体一字不变。
        self._collect_usage = collect_usage
        self.last_usage: dict = {}
        # 共享连接池: 一节课上千次请求, 每次重建 TLS 握手白白多 ~100ms 首字延迟。
        # Client 对并发请求线程安全(官方文档保证); 断网时池中陈旧连接会抛错,
        # 由 EngineRouter 降级 -> 探针恢复, 语义与每次新建连接一致。
        self._client = httpx.Client(timeout=self._timeout, limits=_pool_limits())
        #: ⭐ 2026-11-19：系统代理开着时翻译先直连（`direct_route` 文件头）。没代理 / 开关关 → None，行为不变。
        self._route = direct_route.DirectFirst()
        #: ⭐ 2026-11-30：连接计时（新建 / 复用、握手、响应头）→ 报告 `blocks.net_tr`（`net_timing`）。
        import net_timing
        self.net = net_timing.NetStats()
        self._direct = self._make_direct()

    def _make_direct(self):
        import httpx
        if not direct_route.enabled() or not direct_route.system_proxy_for(self._base):
            return None
        return httpx.Client(timeout=self._timeout, limits=_pool_limits(), trust_env=False)

    def warmup(self) -> None:
        pass                                   # 云端无需预热

    def reset_connections(self) -> None:
        """换一个新连接池(系统休眠唤醒后调): 睡前的连接可能半开, 醒来第一句会挂到读超时。
        旧池不关 —— 可能有请求正在用它; 没人引用后由 GC 收。"""
        import httpx
        self._client = httpx.Client(timeout=self._timeout, limits=_pool_limits())
        self._direct = self._make_direct()        # 醒来可能换了网络 / 代理开关

    # ---- 工具 ----
    def _headers(self):
        return {**self._auth, "Content-Type": "application/json"}

    def _stream_chat(self, messages: list[dict], max_tokens: int):
        """生成增量文本。必须显式关掉思考模式:
        DeepSeek V4 默认输出 reasoning_content, 真正译文才在 content 里,
        不关会让首字延迟翻好几倍且拿不到内容。"""
        # 每次请求重新计: usage 只在流末尾那块返回, 这一轮要是没拿到(空流/中断),
        # 留着上一轮的会让读 last_usage 的人把同一次用量算两遍。
        self.last_usage = {}
        payload = {"model": self._model, "messages": messages,
                   "stream": True, "max_tokens": max_tokens, "temperature": 0.2,
                   "thinking": {"type": "disabled"}}
        if self._collect_usage:
            # usage 只在流末尾那个 choices 为空的块里返回, 由下面的循环接住。
            payload["stream_options"] = {"include_usage": True}
        rec = self.net.start()
        try:
            yield from self._stream_lines(payload, rec)
        finally:
            self.net.finish(rec)

    def _stream_lines(self, payload: dict, rec):
        with self._route.stream(self._direct, self._client, "POST", f"{self._base}/chat/completions",
                                headers=self._headers(), json=payload,
                                timeout=self._timeout, extensions={"trace": rec.trace}) as r:
            r.raise_for_status()
            done = False
            for line in r.iter_lines():
                # ⚠️⚠️ 见到 `[DONE]` 不能 `break`：响应体没读到 EOF 就关，httpx 会把这条连接**扔掉**
                #    而不是放回池子 —— 每句翻译都重新 TCP + TLS 握手，`KEEPALIVE_S` 白设
                #    （2026-11-30 `net_timing` 实测：break → 3/3 新建；读到底 → 1/3）。
                #    服务端在 `[DONE]` 之后马上收尾，读到底只多等最后那个空块。
                if done or not line or not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    done = True
                    continue
                try:
                    obj = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if obj.get("usage"):
                    self.last_usage = obj["usage"]
                try:
                    delta = obj["choices"][0].get("delta", {}).get("content")
                except (KeyError, IndexError):
                    continue
                if delta:
                    rec.first()
                    yield delta

    def probe(self) -> bool:
        """云端可用性探针(降级后的自动恢复用): 1 token, 尽量便宜、尽量短。
        探针失败只当"还没恢复", 不产生副作用; 成功由 EngineRouter 切回云端。"""
        try:
            for _ in self._stream_chat(
                    [{"role": "user", "content": "ping"}], max_tokens=1):
                return True
            return False
        except Exception:                        # noqa: BLE001
            return False

    def add_terms(self, words) -> list:
        """同 `translator.Translator.add_terms` —— 两个引擎**接口必须一致**。

        ⚠️ `EngineRouter` 会在两个引擎上都调一次（云端/本地各一份池子）：
           降级发生时后面那些句子读的是本地那份，只喂云端 = 降级后就退回旧池子。
        """
        from translator import merge_terms
        new = [w for w in merge_terms(words)
               if w.lower() not in {t.lower() for t in self._terms}]
        if new:
            self._terms = merge_terms(self._terms, new)
        return new

    def _terms_block(self, en: str) -> str:
        from translator import select_terms
        return select_terms(en, self._terms, core=self._core,
                            always=self._course_terms, stats=self.term_stats)

    def _ctx_window(self, context: list[str]) -> list[str]:
        """送给模型的前文。`ctx_chunk>0`：块对齐窗口，起点 = 「上一块」的起点，
        所以窗口长度在 [chunk, 2*chunk) 内、同一块内连续请求的起点相同（前缀可缓存）；
        `ctx_chunk==0`：老行为，最近 `max_context` 句。"""
        n = len(context)
        if self._ctx_chunk > 0:
            c = self._ctx_chunk
            return context[max(0, (n // c) * c - c):]
        return context[-self._max_ctx:] if self._max_ctx > 0 else []

    def _user_content(self, en: str, context: list[str], tail: str,
                      zh: bool = True) -> str:
        """一句的 user 消息。`tail` = 末尾的任务指令（翻译 / 只矫正，措辞与老版逐字相同）。

        ⚠️ 老布局（`ctx_chunk==0`）**逐字不变**。块对齐布局把**稳定的**东西放前面
        （课程 + 核心/课程术语），**随句变的**放后面（前文窗口之后才是本句召回的术语与本句）——
        前缀缓存只认「从头开始逐字相同的那一段」，顺序错了就白搭。
        ⭐ #4 B2：译名段（命中的「英文 — 中文」）也是**随句变**的 → 放在两种布局的
        变化段里（本句的前一节之后、`ASR utterance` 之前）。无命中 → 一个字符不加。
        `zh=False`（只矫正英文）：不注入译名（EN-only 没有译文，白占 token）。
        """
        ctx = self._ctx_window(context)
        ctx_block = _lines_or_none([f"- {c}" for c in ctx])
        zblock = term_zh_block(en, self._term_zh) if zh else ""
        if self._ctx_chunk <= 0:
            return (f"{domain_block(self._domain)}"
                    f"Course terms:\n{self._terms_block(en)}\n\n"
                    f"Recent context (already corrected):\n{ctx_block}\n\n"
                    f"{zblock}"
                    f"ASR utterance:\n{en}\n\n" + tail)
        stable, dyn = select_term_parts(en, self._terms, core=self._core,
                                        always=self._course_terms, stats=self.term_stats)
        return (f"{domain_block(self._domain)}"
                f"Course terms:\n{_lines_or_none(stable)}\n\n"
                f"Recent context (already corrected):\n{ctx_block}\n\n"
                f"Extra terms possibly relevant to this utterance:\n{_lines_or_none(dyn)}\n\n"
                f"{zblock}"
                f"ASR utterance:\n{en}\n\n" + tail)

    # ---- 与本地 Translator 同接口 ----
    def fix_and_translate_stream(self, en: str, context: list[str],
                                 on_zh=None, on_en=None) -> Result:
        user = self._user_content(
            en, context,
            f"Now translate the ASR utterance above into Chinese and output exactly:\n"
            f"ZH: <Chinese translation of the CORRECTED sentence>\n"
            f"EN: <same utterance with ASR mishearings fixed>\n"
            f"Do not repeat the course-terms list. No headings.")
        msgs = [{"role": "system", "content": SYSTEM_PROMPT_CLOUD},
                {"role": "user", "content": user}]
        parser = _StreamParser(on_zh or (lambda s: None), on_en or (lambda s: None))
        for delta in self._stream_chat(msgs, max_tokens=final_max_tokens(en)):
            parser.feed(delta)
        res = parser.result(en)
        if _looks_like_echo(res.zh, en):
            # 模型把术语表/标签回显了 -> 用极简 prompt 重试一次(该场景下最稳)
            res = self._retry_plain(en)
        return res

    def _noop(self, *_a) -> None:
        pass

    # ---- 只矫正英文(关闭中文翻译时用) ----
    def fix_stream(self, en: str, context: list[str], on_en=None) -> str:
        user = self._user_content(
            en, context,
            f"Now output that same utterance with ASR mishearings fixed. "
            f"English only — no Chinese, no label.",
            zh=False)                    # ⭐ #4：EN-only 模式不注入译名
        msgs = [{"role": "system", "content": FIX_SYSTEM_CLOUD},
                {"role": "user", "content": user}]
        buf: list[str] = []
        for delta in self._stream_chat(msgs, max_tokens=180):
            buf.append(delta)
            if on_en:
                on_en(delta)
        return _clean_fix("".join(buf), en)

    # ---- 按需讲解 / 追问(Phase 2) ----
    def answer_stream(self, question: str, transcript: list[str],
                      history: list[dict] | None = None,
                      on_delta=None, context: str = "") -> str:
        """讲清"教授刚说的这段", 并接续同一条线程里的追问。

        - `transcript`: 要附在这次提问上的**课堂转录**。首次提问 = 线程开头冻结的
          整段快照; 之后的追问 = 自上次提问以来新增的句子(由调用方切好)。
        - `history`: 线程既有 turns([{"role","content"}], 只追加, 不回填/不重排)。
        - **不套 `context[-self._max_ctx:] if self._max_ctx > 0 else []` 滑动窗口**: 那是逐句翻译(一节课上千次
          独立调用)的策略; 问答是真多轮且轮数少, 只追加才让前缀稳定、缓存命中,
          成本模型完全不同(见 PLAN-ai-explain-qa.md 0.4 的实测两栏)。
        - 返回**完整回答文本**; 不是生成器 —— 请求必须在这一行就发出去, 否则
          EngineRouter 的"云端优先/异常降级" try/except 会抓不到任何失败。
        """
        msgs: list[dict] = [{"role": "system", "content": self._answer_system()}]
        for turn in history or []:
            msgs.append({"role": turn["role"], "content": turn["content"]})
        msgs.append({"role": "user",
                     "content": answer_user_content(question, transcript,
                                                    bool(history), context=context)})
        buf: list[str] = []
        for delta in self._stream_chat(msgs, max_tokens=ANSWER_MAX_TOKENS):
            buf.append(delta)
            if on_delta:
                on_delta(delta)                  # 边到边推, 不等整段
        return "".join(buf).strip()

    def hint(self, lines: list[str]) -> str:
        """❓ 一行点拨: 把最近几句英文提炼成一句中文要点。失败由调用方捕获。

        system 的拼法同 `_answer_system`(领域 + 课程术语), 术语只取前 40 个 ——
        点拨只有一句话, 用不着全量; user 就是各行原文。"""
        system = HINT_SYSTEM
        if self._domain:
            system += f"\n\n{domain_block(self._domain).strip()}"
        if self._course_terms:
            system += ("\n\nCourse terms (use exactly these renderings):\n"
                       + "\n".join(self._course_terms[:40]))
        msgs = [{"role": "system", "content": system},
                {"role": "user", "content": "\n".join(lines)}]
        text = "".join(self._stream_chat(msgs, max_tokens=80)).strip()
        first = text.splitlines()[0] if text else ""
        first = first.strip().strip("\"'“”‘’「」").strip()
        if len(first) > HINT_MAX_CHARS:
            first = first[:HINT_MAX_CHARS] + "…"
        return first

    def _answer_system(self) -> str:
        """讲解 system prompt = 常量 + 本课领域/术语。
        术语走**全量注入**(course_term_list, 与逐句翻译路径的 always 同源),
        保证讲解里的术语与字幕上的写法一致。"""
        out = ANSWER_SYSTEM
        if self._domain:
            out += f"\n\n{domain_block(self._domain).strip()}"
        if self._course_terms:
            out += ("\n\nCourse terms (use exactly these renderings):\n"
                    + "\n".join(self._course_terms))
        return out

    def _retry_plain(self, en: str) -> Result:
        """回显后的极简重试。

        ⚠️ **刻意不回调 UI**: 第一遍的垃圾(术语表/标签回显)已经推给 UI 并累加在
        屏上了 —— 重试文本若再追加, 屏上就是"垃圾+正文"粘连(实测收到并显示
        ' 课程术语 这个模块的阅读材料在 Brightspace 上。')。重试只用来产出干净的
        Result, 由 finalize 一次性换屏。"""
        msgs = [{"role": "system", "content":
                 "Translate the user's English lecture speech into Chinese, and correct "
                 "obvious ASR mishearings. Output exactly two lines:\n"
                 "ZH: <Chinese>\nEN: <corrected English>"},
                {"role": "user", "content": en}]
        parser = _StreamParser(self._noop, self._noop)
        # ⚠️ 这里**不吞**异常。吞掉的后果不只是"少一次重试": parser.result() 在没有
        # 中文时用 `zh or en_raw` 兜底, 会安静地把**英文原文当译文**上屏; 而且异常
        # 不外抛 -> EngineRouter 的 `except -> _fallback` 永不触发 -> 本地降级也不发生。
        # 让异常上抛, 走既有的降级路径(与 fix_and_translate_stream 的主路径一致)。
        for delta in self._stream_chat(msgs, max_tokens=final_max_tokens(en)):
            parser.feed(delta)
        return parser.result(en)

    def translate_draft(self, en: str, on_zh=None, context: list[str] | None = None,
                        prev_zh: str | None = None) -> str:
        # 默认开（2026-10-11 Owen 看过 40 条对比后定：例 "perfect competition" 不再译成「完美的比赛」）。
        # `CLASSLIVE_DRAFT_CONTEXT=0` 关掉的只是上下文那几段：无 prev_zh 时消息与老版逐字相同；
        # prev_zh（偏置重译）独立于这条开关 —— 它不是上下文，是本句自己的上一版。
        use_ctx = os.environ.get("CLASSLIVE_DRAFT_CONTEXT", "1") != "0"
        if use_ctx:
            user = self._draft_user(en, context or [], prev_zh or "")
        elif prev_zh:
            user = DRAFT_BIAS_HEAD + prev_zh + "\n\n" + DRAFT_CURRENT_HEAD + en
        else:
            user = en
        msgs = [{"role": "system", "content": DRAFT_SYSTEM_CLOUD},
                {"role": "user", "content": user}]
        buf = []
        for delta in self._stream_chat(msgs, max_tokens=120):
            buf.append(delta)
        text = "".join(buf).strip()
        if on_zh and text:
            on_zh(text)
        return text

    def _draft_user(self, en: str, context: list[str], prev_zh: str = "") -> str:
        """草稿的 user 消息: 稳定内容在前(领域 → 课程术语), 随句变的在后(上一句 → 上一版译文 → 本句) ——
        前缀缓存只认从头逐字相同的那段。三样都没有时返回 `en` 原文(与旧行为逐字相同)。
        ⭐ #4 B2：译名段随句变 → 放在上一句之后、本句之前；无命中 → 不加。
        ⭐ 偏置重译（2026-12-10）：`prev_zh` 非空 = 同一句上一版草稿译文（屏上正显示的那版），
           插在 Current speech 之前（`DRAFT_BIAS_HEAD` 措辞见该常量的注释，一字不改）。"""
        parts = []
        dom = domain_block(self._domain).strip()
        if dom:
            parts.append(dom)
        if self._course_terms:
            parts.append("Course terms: " + ", ".join(self._course_terms[:40]))
        prev = context[-1] if context else ""
        if prev:
            parts.append(f"Previous sentence (context only, do not translate):\n{prev}")
        zh = term_zh_block(en, self._term_zh).strip()
        if zh:
            parts.append(zh)
        if prev_zh:
            parts.append(DRAFT_BIAS_HEAD + prev_zh)
        if not parts:
            return en
        parts.append(DRAFT_CURRENT_HEAD + en)
        return "\n\n".join(parts)


def load_translator(api_key: str, model: str, glossary_path: str | None,
                    max_context: int = 2, course: str | None = None,
                    extra_terms: list | None = None, ctx_chunk: int = DEFAULT_CTX_CHUNK,
                    collect_usage: bool = False, term_zh: dict | None = None):
    from translator import (load_terms, merge_terms, core_terms, course_term_list,
                            course_title)
    return CloudTranslator(api_key, model,
                           glossary_terms=merge_terms(
                               load_terms(glossary_path, course), extra_terms),
                           max_context=max_context, core=core_terms(course),
                           course_terms=course_term_list(glossary_path, course),
                           domain=course_title(glossary_path, course),
                           ctx_chunk=ctx_chunk, collect_usage=collect_usage,
                           term_zh=term_zh)
