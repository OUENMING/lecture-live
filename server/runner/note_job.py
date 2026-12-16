# note_job —— 一条笔记任务的全流程：拉逐句 → 会话底稿 → 桌面现成管道 → 交回。
# 管什么：`run_note(client, job, *, home, log)`（永不抛；`job["_cancel"]` 置位 = 租约丢了，
#   各阶段边界停手、**不交回**）；其余异常 → `complete_fail(类名: 前 200 字)`。
# 对外接口：run_note 之外只有 `install_bill_to`（把 `X-ClassLive-Bill-To` 塞进模型请求头）。
# 2026-12-08：每任务自带本课术语表与课件（GET /v1/runner/context 拉来，写进 <work> 与
#   RUNNER_HOME 的 courses/，跑完全删）—— 全程 fail-soft，拿不到就按老路径出笔记；
#   仓库根 glossary/ 不再被读写（跨用户串数据的修法，docs/PLAN-web-notes-materials-20261208.md）。
# ⭐ 计费 seam 的选择：桌面所有模型调用都经 `llm_client.headers` —— `chat_json` 在
#   llm_client.py 里以**模块全局**调 `headers(key, call_class)`，Jev/CommandCode（keypoints.py
#   的 urllib 那条）也是 `{**llm_client.headers(token), ...}`。改这一个模块属性 = 两条路全覆盖、
#   且都是**调用时**查名字（懒 import），不依赖 httpx 内部结构；比包 httpx.request 脆度低
#   （后者会误伤 final_asr / 翻译流量，还要区分 stream/Client/urllib 三种形态）。
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

_COURSE_DATE = re.compile(r"^#\s*(.+?)\s*·\s*(\d{4}-\d{2}-\d{2})\s*·")

#: 每任务课程术语表的条数上限：personal 在前、shared 补位 —— 与网页上课时的 300 条同口径
#: （`web/src/lib/terms/cloud.ts` 的 CONTEXT_TERMS_MAX）。
_GLOSSARY_COURSE_MAX = 300
#: 一节最多交回多少条术语（与 Worker 的 checkAutoTerms 同值；笔记术语行超了截断，桌面上本就 ≤60）。
_SESTTERMS_MAX = 60
#: 笔记里术语行的形状（note_terms.render_table）：`- **en** — zh · src　`ts``；
#: zh 到 ` · ` / 全角空格制表位 / 行尾为止。占位释义（「（本课术语）」开头）不算译名。
_TERM_ROW = re.compile(r"^- \*\*(?P<en>.+?)\*\* — (?P<zh>.+?)(?: · |　`|$)", re.M)
#: 课名里带这些就不当文件名用：路径分隔 / 上一级 / 点开头（隐藏文件区）。
_UNSAFE_COURSE = re.compile(r"[/\\]|\.\.|^\.")


def _safe_course(course: str) -> bool:
    c = str(course or "")
    return bool(c) and not _UNSAFE_COURSE.search(c)


class _Cancelled(Exception):
    """`job["_cancel"]` 置位（主循环心跳发现租约丢了）：停手、不交回。"""


def _say(log, s: str) -> None:
    try:
        if log is not None:
            log(s)
    except Exception:                                       # noqa: BLE001
        pass


def _check_cancel(job: dict) -> None:
    ev = (job or {}).get("_cancel")
    if ev is not None and ev.is_set():
        raise _Cancelled()


def install_bill_to(bill_to: str, log=None) -> None:
    """把 `X-ClassLive-Bill-To: <hash16>` 设成本进程默认计费头（实现在 billing.py，与 summary_job 共用一层包装）。"""
    from server.runner import billing
    if not billing.set_default(bill_to):
        _say(log, f"bill_to 不是 16 hex（{bill_to!r}），不加计费头")


#: 课前回顾那几类调用（回顾正文 / 挂原句）：记进 recap 的 meta.ups，其余记进笔记的
_RECAP_CALLS = frozenset({"recap", "recap-ref"})


def _ups(entries: list, *, recap: bool) -> list:
    from server.runner import billing
    return billing.ups_of(entries, keep=lambda c: (c in _RECAP_CALLS) == recap)


def _prepare_env(home: Path, log) -> None:
    """HOME 指到隔离家（必须在 import 任何桌面模块**之前**）+ 拔掉真 Obsidian 库。

    ⚠️ `paths.STATE_ROOT` 是 import 时算的 —— 主进程（loop）启动时就设好 HOME；
       这里只兜「直调」：paths 还没 import 就设；已 import 且对不上 → reload + 告警。
    """
    os.environ["HOME"] = str(home)
    os.environ.pop("OBSIDIAN_VAULT", None)     # runner 永远不用真库；防本机 zshrc 泄漏
    import paths
    if str(paths.STATE_ROOT) != str(home / ".classlive"):
        import importlib
        importlib.reload(paths)
        _say(log, f"⚠ paths.STATE_ROOT 与 HOME 不符，已 reload（进程内 HOME 应当固定）")


def _runner_key(home: Path) -> str | None:
    """runner 通行码：`<home>/.classlive/credentials`（与桌面读码同一条路，root 显式）。"""
    try:
        return (home / ".classlive" / "credentials").read_text(
            encoding="utf-8").strip() or None
    except OSError:
        return None


def _try_import_main(log):
    """桌面优先走 `main.rebuild_note_for`（in-process 补笔记，永不抛）。Linux 上 import
    main 会因 AppKit / Foundation 失败 —— 捕获后走底层模块（见 `_fallback_pipeline`）。
    `CLASSLIVE_RUNNER_NO_MAIN=1` 只给测试强制走 fallback。"""
    if os.environ.get("CLASSLIVE_RUNNER_NO_MAIN"):
        return None
    try:
        import main                                   # noqa: PLC0415
        return main
    except Exception as e:                            # noqa: BLE001
        _say(log, f"import main 失败（{type(e).__name__}: {str(e)[:120]}）→ 走底层模块")
        return None


def _fallback_pipeline(session_path: Path, *, home: Path, key, raw: bool, log,
                        glossary_path: str | None = None, recap_fn=None):
    """`scripts/rebuild_note.py` 的 in-process 版（main 不可用时）。

    只抄它的**必要骨架**（构造 mode="no" 的 writer → 接管成已跑完的一节 → close()），
    细节（errors="replace"、`keypoints_fn` 不能省）在两处原文件各有血泪注释，不复制。
    """
    import keypoints
    import obsidian_writer as ow
    text = session_path.read_text(encoding="utf-8", errors="replace")
    n = len(ow.ObsidianWriter._parse(text))
    if n == 0:
        raise ValueError("会话文件里没有能读懂的句段")
    m = _COURSE_DATE.match(text)
    if not m:
        raise ValueError("认不出课号 / 日期")
    course, date = m.group(1).strip(), m.group(2)
    _say(log, f"fallback 管道：{course} · {date} · {n} 句")
    w = ow.ObsidianWriter(vault=None, course=course, mode="no",
                          api_key=(None if raw else key), model="deepseek-flash",
                          glossary_path=str(glossary_path or _REPO_ROOT / "glossary.txt"),
                          polish=False,
                          keypoints_fn=(None if raw else keypoints.pick),
                          recap_fn=recap_fn,
                          desk=True, desk_home=home)
    w.enabled = True
    w.mode = "yes"
    w.session_path = session_path
    w._course = course
    w._date = date
    w._n = n
    msg = w.close()
    md = Path(str(w.vault_path or ""))
    if not md.is_file():
        raise RuntimeError(f"close() 没写出笔记：{msg}")
    html = Path(str(w.desk_html or ""))
    if not html.is_file():
        html = md.with_suffix(".html")     # 同 stem 的详细版 HTML（_write_sidecars 的落点）
    try:
        stats = w.note_stats()
    except Exception:                               # noqa: BLE001
        stats = {}
    return {"md": md, "html": html, "stats": stats, "msg": str(msg or "")}


def _run_pipeline(session_path: Path, *, home: Path, key, raw: bool, log,
                  glossary_path: str | None = None, recap_fn=None) -> dict:
    main = _try_import_main(log)
    if main is not None:
        out = main.rebuild_note_for(session_path, vault=None, polish=False,
                                    log=log, desk_home=home, raw=raw,
                                    glossary_path=glossary_path, recap_fn=recap_fn)
        if not out.get("ok"):
            raise RuntimeError(str(out.get("error") or "close() 没写出笔记"))
        md = Path(out["note"])
        html = md.with_suffix(".html")     # vault=None 时 md 与 html 同 stem（desk 落点）
        if not html.is_file():
            raise RuntimeError(f"桌面管道没出 HTML：{html}")
        stats = {k: out.get(k) for k in ("review_total", "review_ok", "degraded")}
        return {"md": md, "html": html, "stats": stats,
                "msg": str(out.get("msg") or "")}
    return _fallback_pipeline(session_path, home=home, key=key, raw=raw, log=log,
                               glossary_path=glossary_path, recap_fn=recap_fn)


def _write_context_glossary(work: Path, ctx: dict, course: str, log) -> None:
    """每任务术语表：`<work>/glossary.txt`（公共表 = 仓库根那份的**拷贝**，没有就空文件）
    + `<work>/glossary/<课名>.txt`（personal 在前、shared 补位、去重、≤300 条；一行一条）。
    管道只认 `glossary_path` 这一个入口 —— 仓库根 `glossary/` 不再被 runner 读写。"""
    gdir = work / "glossary"
    gdir.mkdir(parents=True, exist_ok=True)
    gl = work / "glossary.txt"
    base = _REPO_ROOT / "glossary.txt"
    if base.is_file():
        shutil.copy2(base, gl)
    else:
        gl.write_text("", encoding="utf-8")
    terms = ctx.get("terms") if isinstance(ctx.get("terms"), dict) else {}
    rows: list = []
    seen: set = set()
    for tier in ("personal", "shared"):
        for t in (terms.get(tier) or []):
            s = str(t).strip()
            if not s or s.lower() in seen:
                continue
            seen.add(s.lower())
            rows.append(s)
            if len(rows) >= _GLOSSARY_COURSE_MAX:
                break
        if len(rows) >= _GLOSSARY_COURSE_MAX:
            break
    if not rows:
        return
    if not _safe_course(course):
        _say(log, f"课名不能当文件名（{course!r}），课程术语 {len(rows)} 条不落盘")
        return
    (gdir / f"{course}.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")


def _zh_glosses(md: str) -> dict:
    """笔记术语行 en（小写）→ zh；占位 / 空 gloss 不算有译名。"""
    out: dict = {}
    for m in _TERM_ROW.finditer(md or ""):
        zh = (m.group("zh") or "").strip()
        if not zh or zh.startswith("（"):
            continue
        out.setdefault(m.group("en").strip().lower(), zh)
    return out


def _session_terms(md: str) -> list:
    """本节笔记术语行里的**全部词**（≤ _SESTTERMS_MAX），zh 照笔记行取（占位 / 空不算译名）。
    交回形状 [{en, zh?}]（Worker 的 checkAutoTerms 会再清洗一遍，这里只管拼）。
    ⭐ 不取 <work>/glossary 的前后差集：词进 auto 层后下节 context 就预写进表里，差集永远为空、
    n 涨不动；全量上报让 Worker 的 mergeAuto 对已在 auto 层的词自己 n+1（按节数排序才护得住），
    同一节重报 / 重试由那头的 auto_sids 幂等挡住。"""
    gl = _zh_glosses(md)
    rows: list = []
    seen: set = set()
    for m in _TERM_ROW.finditer(md or ""):
        en = m.group("en").strip()
        if not en:
            continue
        k = en.lower()
        if k in seen:
            continue
        seen.add(k)
        zh = gl.get(k, "")
        rows.append({"en": en, **({"zh": zh} if zh else {})})
        if len(rows) >= _SESTTERMS_MAX:
            break
    return rows


def _write_context_materials(home: Path, ctx: dict, course: str, log) -> None:
    """课件：先整个清掉 RUNNER_HOME 的 `courses/`，再把每份写成
    `paths.materials_dir(课名) / <安全文件名>.md`（Materials.for_course 只收 .md/.txt）。
    ⚠️ 每任务清空的前提：runner 并发是 1（loop.py 一次只有一条 note 线程在跑）。
    课名不安全（/、\\、..、点开头）或写出的路径跑出 `courses/` → 跳过课件、记日志。"""
    import paths                                       # noqa: PLC0415
    root = home / ".classlive" / "courses"
    shutil.rmtree(root, ignore_errors=True)
    mats = ctx.get("materials")
    if not isinstance(mats, list) or not mats:
        return
    if not _safe_course(course):
        _say(log, f"课名不能当目录名（{course!r}），{len(mats)} 份课件不落盘")
        return
    root_res = root.resolve()
    n = 0
    for m in mats:
        if not isinstance(m, dict):
            continue
        name = str(m.get("name") or "").strip()
        text = m.get("text")
        if not name or not isinstance(text, str) or not text.strip():
            continue
        fname = re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]", "_", name)[:120].strip("._ ") or "material"
        target = paths.materials_dir(course) / (fname + ".md")
        try:
            if not target.resolve().is_relative_to(root_res):
                _say(log, f"课件路径跑出 courses/：{target}，跳过")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            n += 1
        except Exception as e:                            # noqa: BLE001
            _say(log, f"课件 {name[:40]!r} 写不进（{type(e).__name__}），跳过")
    if n:
        _say(log, f"课件 {n}/{len(mats)} 份 → courses/{course}/materials/")


# ---- 课前回顾 + 一些事儿（2026-12-08，docs/PLAN-web-recap-duties-20261208.md）------------

def _session_day(started_at: str, tz: str):
    """开课当天（按 job 的 tz）—— 与 summary_job 同一个定义点（一些事儿的日期锚）。"""
    try:
        from server.runner import summary_job            # noqa: PLC0415
        return summary_job._day_for(started_at, tz)
    except Exception:                                    # noqa: BLE001
        return None


def _write_duty_jsonl(ctx: dict | None, md_session, log):
    """context 的 duties → `<work>/sessions/<同名>.duty.jsonl`（桌面旁路文件的事件格式）。

    先 item 再 decision（`duty.load` 的回放顺序）；action 翻成桌面那套
    （keep→saved / ignore→ignored）、`decision_source` 标 `web`。没条目 / 拿不到 context
    → 不写文件（笔记照旧没有「一些事儿」那一节的新条目，`obsidian_writer` 走老路）。
    """
    import duty as _duty                                # noqa: PLC0415
    items = ctx.get("duties") if isinstance(ctx, dict) else None
    if not isinstance(items, list) or not items:
        return None
    p = _duty.sidecar_path(md_session)
    if p is None:
        return None
    keys = ("id", "t", "quote", "zh", "src", "source", "changed", "type", "title",
            "date", "time", "inferred", "phrase", "undecided", "quote_kind")
    n = 0
    for d in items:
        if not isinstance(d, dict) or not d.get("id"):
            continue
        rec = {"kind": "item"}
        rec.update({k: d[k] for k in keys if k in d})
        _duty.append(p, rec)
        n += 1
        dec = str(d.get("decision") or "")
        if dec in ("keep", "ignore"):
            _duty.append(p, {"kind": "decision", "id": str(d.get("id")),
                             "action": "saved" if dec == "keep" else "ignored",
                             "at": "", "title": str(d.get("title") or ""),
                             "date": str(d.get("date") or ""),
                             "time": str(d.get("time") or ""),
                             "type": str(d.get("type") or ""),
                             "inferred": bool(d.get("inferred")),
                             "decision_source": "web"})
    if n:
        _say(log, f"一些事儿 {n} 条 → 旁路文件")
    return p if n else None


RECAP_REF_CALL = "recap-ref"   # 调用类：Worker 按它选路（routes.js 默认 cc）、按它关思考（CMD_REASONING）


def _attach_recap_refs(recap: dict, lines: list, *, session_id: str, key, raw: bool, log) -> None:
    """recap 每条要点加 `seqs` / `refs`（`recap_ref.attach`）。raw 档 / 没 key 不调模型，照样写空数组。

    ⚠️ model 填的是 Worker 收的别名（`LLM_MODELS`）；真正打哪家、哪个模型由 Worker 路由表按调用类定。
    """
    import recap_ref                                    # noqa: PLC0415
    chat = None
    if not raw and key:
        def chat(system, user, max_tokens):
            import llm_client                           # noqa: PLC0415
            return llm_client.chat_json(key, "deepseek-flash", system, user, max_tokens=max_tokens,
                                        temperature=0.0, timeout=60.0, call_class=RECAP_REF_CALL)
    try:
        recap_ref.attach(recap, lines, sid=session_id, chat=chat)
        pts = recap.get("points") or []
        _say(log, f"回顾要点出处：{sum(1 for p in pts if p.get('seqs'))}/{len(pts)} 条挑到原句")
    except Exception as e:                              # noqa: BLE001
        _say(log, f"⚠ 回顾要点出处没挑成（回顾照交）：{type(e).__name__}: {str(e)[:80]}")


def _recap_fn_for(*, key, raw: bool, day, ctx: dict | None, log, capture: list):
    """`rebuild_note_for` 的 recap_fn —— 照 `main._recap_for` 的做法，只换两样：

    · prev 从 context 的 `prev_recap` 来（VPS 不落 `~/.classlive/courses/`，隔离家那份
      交完就删）；这节课的条目就是 writer 回放旁路文件给的 `payload["duties"]`。
    · chat 走 `llm_client.chat_json`（计费头由 `install_bill_to` 设的进程默认值覆盖）；
      raw 档不调模型（`build` 的兜底档：Jev 重点句里挑没数字的）。
    生成的数据由 `capture` 接住 → `run_note` 拿去 `client.put_recap`。
    """
    import recap as _recap                              # noqa: PLC0415
    prev = ((ctx or {}).get("prev_recap") or {})
    prev_data = prev.get("recap") if isinstance(prev, dict) else None
    prev_data = prev_data if isinstance(prev_data, dict) else {}

    def recap_fn(payload: dict) -> dict:
        try:
            data = payload if isinstance(payload, dict) else {}
            chs = ((data.get("chapters") or {}).get("chapters") or [])
            duties = _recap.merge_duties(
                (prev_data or {}).get("duties"),
                _recap.duties_from_items(data.get("duties"), day=day),
                day=day)               # ⭐ 按开课当天过滤：过去的条目不再传给下一节
            chat = None
            if not raw and key:
                def _chat(system, user, max_tokens):
                    import llm_client                   # noqa: PLC0415
                    # call_class="recap"（2026-12-16 Owen 定）：桌面 note_worker 一直带；runner 漏了 →
                    # Worker 当 legacy（1200 预算 < 4000）落 DeepSeek 直连。带上才按表走 cc、按 CMD_REASONING 定档。
                    return llm_client.chat_json(key, "deepseek-flash", system, user,
                                                 max_tokens=max_tokens,
                                                 temperature=0.3, timeout=120.0, call_class="recap")
                chat = _chat
            out = _recap.build(
                course=data.get("course") or "", date=data.get("date") or "",
                session=data.get("session") or "",
                chapters=chs,
                keypoints=data.get("keypoints") or [],
                lost=[x for x in (data.get("lost") or [])],
                duties=duties, tail=data.get("tail") or "", chat=chat)
            if out:
                # 2026-12-09 开课台要「上一节标题」：第一章中文标题（title_zh 优先 → title → ""）。
                # 桌面 recap.py 不改，在 runner 侧补字段；老 recap.json 没 title，Worker / 前端各自兜底。
                first = chs[0] if isinstance(chs, list) and chs and isinstance(chs[0], dict) else {}
                out.setdefault("title", str((first.get("title_zh") or first.get("title")) or ""))
                capture.append(out)
            return out
        except Exception as e:                          # noqa: BLE001
            _say(log, f"⚠ 回顾没生成（笔记照写）：{type(e).__name__}: {str(e)[:80]}")
            return {}
    return recap_fn


def run_note(client, job: dict, *, home: Path, log=None) -> None:
    """跑完一条笔记任务并交回。永不抛；`_cancel` 置位时停手不交。"""
    home = Path(home)
    inp = (job or {}).get("input") or {}
    hash16 = str(inp.get("hash") or "")
    session_id = str(inp.get("session_id") or "")
    course = str(inp.get("course") or "LECTURE")
    # 上报给 Worker 的课名：不用上面的 "LECTURE" 兜底 —— 那是管道抬头用的兜底，不足为凭；
    # 空 / 未命名照原样报，并不并不由 Worker 决（docs/PLAN-web-terms-auto-20261209.md）。
    upload_course = str(inp.get("course") or "")
    tz = str(inp.get("tz") or "UTC")
    started_at = str(inp.get("started_at") or "")
    raw = str(inp.get("level") or "") == "raw"
    jid = str((job or {}).get("job_id") or "?")
    work: Path | None = None
    job_ups: list = []
    try:
        _check_cancel(job)
        key = _runner_key(home)
        _prepare_env(home, log)
        if raw:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        elif key:
            # env 优先级高于 credentials 路径 → rebuild_note_for 一定用 runner 码
            os.environ["DEEPSEEK_API_KEY"] = key
        else:
            raise RuntimeError(
                f"缺 runner 通行码：{home / '.classlive' / 'credentials'}"
                "（不放 key 就只能出纯转录，见 README）")
        if not raw and key:
            install_bill_to(hash16, log)
            # 「谁写的」（2026-12-16 总筹）：这条任务的每次模型调用记 (调用类, 上游 tag) → 笔记 / 回顾的 meta.ups；
            # 会话号头进 Worker AE。进程级默认，同 bill-to（runner 笔记并发 = 1）；finally 清掉。
            from server.runner import billing
            import llm_client                         # noqa: PLC0415  _prepare_env 之后才许 import 桌面模块
            llm_client.set_up_log_default(job_ups)
            billing.set_session_default(session_id)

        lines = client.lines(hash16, session_id)
        _say(log, f"[{jid}] 拉到 {len(lines)} 句（{course} · {tz}）")
        if not lines:
            raise ValueError("这节课一句都没有，拒绝生成空笔记")
        _check_cancel(job)

        # 2026-12-08：拉本课上下文（术语 + 课件文字）。拿不到就照老路径出笔记（fail-soft）——
        # 老客户端没这个方法也不炸，正好兼容滚动升级的那几天。
        ctx_fn = getattr(client, "context", None)
        ctx = None
        if ctx_fn is not None:
            try:
                ctx = ctx_fn(hash16, session_id)
            except Exception as e:                       # noqa: BLE001
                _say(log, f"[{jid}] 拉上下文抛了（{type(e).__name__}: {str(e)[:80]}），按无处理")
        if not isinstance(ctx, dict):
            ctx = None
        if ctx is None:
            _say(log, f"[{jid}] 没拿到本课上下文，笔记照常（无术语 / 无课件）")
        else:
            if ctx.get("course"):
                # 课名以账本为准（课后改名用新名）：术语表 / 课件 / 会话抬头都跟上，三处不打架
                course = str(ctx["course"])
                upload_course = course
            terms = ctx.get("terms")
            n_terms = len(terms.get("personal") or []) + len(terms.get("shared") or []) \
                if isinstance(terms, dict) else 0
            _say(log, f"[{jid}] 上下文：{n_terms} 条术语 · "
                      f"{len(ctx.get('materials') or [])} 份课件（{course}）")
        _check_cancel(job)

        from server.runner import session_md
        # 每条任务一个独立目录（Claude 11-20）：runner 替**所有**用户出笔记，同日同课名的两位用户
        # 在共用的桌面笔记库里会撞文件名 / 互相当「上一份」；做完就删，用户数据不在 VPS 上留存。
        work = home / "jobs" / re.sub(r"[^A-Za-z0-9_-]", "_", jid)
        shutil.rmtree(work, ignore_errors=True)
        # 每任务术语表 / 课件都落在自己的地方，跑完随 finally 删（仓库根 glossary/ 一概不动）
        _write_context_glossary(work, ctx or {}, course, log)
        if ctx:
            _write_context_materials(home, ctx, course, log)
        md_session = session_md.write_session(
            lines, course=course, started_at=started_at, tz=tz,
            out_dir=work / "sessions")
        _say(log, f"[{jid}] 会话底稿 → {md_session.name}")
        # 一些事儿（2026-12-08）：context 的条目写旁路文件，笔记的「一些事儿」那节照桌面出。
        _write_duty_jsonl(ctx, md_session, log)
        # 课前回顾（同日）：数据在内存里接住，出完笔记交回 Worker（下节开课网页就能弹）。
        recap_capture: list = []
        recap_fn = _recap_fn_for(key=key, raw=raw, day=_session_day(started_at, tz),
                                 ctx=ctx, log=log, capture=recap_capture)
        marks = inp.get("marks") if isinstance(inp.get("marks"), list) else []
        if marks:
            got = session_md.write_marks(md_session, lines, marks, started_at=started_at, tz=tz)
            _say(log, f"[{jid}] 课上标记 {got}/{len(marks)} 条 → ❓ 旁路文件")
        _check_cancel(job)

        # 笔记术语行全部交回（≤ 60 条，zh 照行取）：已在 auto 层的词由 Worker n+1 ——
        # 差集会让 n 永远停在 1（词进 auto 后下节 context 预写进 <work>/glossary，差集为空）。
        out = _run_pipeline(md_session, home=work, key=key, raw=raw, log=log,
                            glossary_path=str(work / "glossary.txt"),
                            recap_fn=recap_fn)
        _check_cancel(job)
        md = out["md"].read_text(encoding="utf-8", errors="replace")
        html = out["html"].read_text(encoding="utf-8", errors="replace")
        new_terms = _session_terms(md)
        stats = out.get("stats") or {}
        meta = {"course": course, "date": out["md"].stem.split("_")[0],
                "lines": len(lines),
                "review_total": int(stats.get("review_total") or 0),
                "review_ok": int(stats.get("review_ok") or 0),
                "degraded": bool(stats.get("degraded")),
                "msg": str(out.get("msg") or "")[:200],
                "ups": _ups(job_ups, recap=False)}
        client.complete_ok(job, md, html, meta)
        _say(log, f"[{jid}] 完成：md {len(md)} 字 · html {len(html)} 字"
                  f"（复习层 {meta['review_ok']}/{meta['review_total']}）")
        if recap_capture:
            # R1 收尾（12-16）：要点挂本节原句（0–3 句，挑不出就空）。额外 ≤ 1 次调用，失败只是「没出处」。
            _attach_recap_refs(recap_capture[0], lines, session_id=session_id, key=key, raw=raw, log=log)
            if isinstance(recap_capture[0], dict):
                m = recap_capture[0].get("meta")
                recap_capture[0]["meta"] = {**(m if isinstance(m, dict) else {}), "ups": _ups(job_ups, recap=True)}
            # 交回顾失败只记日志：笔记已经交了，回顾是下一节的加分项，不许倒过来挡任务。
            try:
                client.put_recap(hash16, session_id, recap_capture[0])
                _say(log, f"[{jid}] 回顾已交回")
            except Exception as e:                      # noqa: BLE001
                _say(log, f"[{jid}] 回顾交回失败（不挡笔记）："
                          f"{type(e).__name__}: {str(e)[:80]}")
        if new_terms:
            # 本节术语交回（2026-12-09）：同回顾的立场 —— 失败只记日志，笔记已交不受影响。
            # getattr 兼容滚动升级那几天还没新方法的 client（同上面 context 那条）。
            put_terms_fn = getattr(client, "put_session_terms", None)
            if put_terms_fn is not None:
                try:
                    put_terms_fn(hash16, session_id, upload_course, new_terms)
                    _say(log, f"[{jid}] 术语 {len(new_terms)} 条已交回（{upload_course or '未命名'}）")
                except Exception as e:                        # noqa: BLE001
                    _say(log, f"[{jid}] 术语交回失败（不挡笔记）："
                              f"{type(e).__name__}: {str(e)[:80]}")
    except _Cancelled:
        _say(log, f"[{jid}] 租约丢了 / 被叫停：停手不交")
        return
    except Exception as e:                                # noqa: BLE001
        reason = f"{type(e).__name__}: {str(e)[:200]}"
        _say(log, f"[{jid}] 失败：{reason}")
        try:
            client.complete_fail(job, reason)
        except Exception as e2:                           # noqa: BLE001
            _say(log, f"[{jid}] complete_fail 也失败（不重试）:"
                      f" {type(e2).__name__}: {str(e2)[:120]}")
    finally:
        try:
            from server.runner import billing
            billing.clear_default()   # 任务结束就清：下一条 hash 非法时不许沿用这条的计费头、记到这位用户名下（OCR 11-22）
            billing.set_session_default("")
            if "llm_client" in sys.modules:
                sys.modules["llm_client"].set_up_log_default(None)
        except Exception:                                 # noqa: BLE001
            pass
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        # ⚠️ 每任务清空 courses/ 的前提：runner 并发是 1（loop.py 一次只有一条 note 线程）；
        #    并发改成 >1 的那天要先给课件换地方（每任务子目录），否则两条任务至删互喙。
        shutil.rmtree(home / ".classlive" / "courses", ignore_errors=True)
