#!/usr/bin/env python3
"""开发快筛：一条命令跑完「不联网、不加载模型、不碰真数据」的全部判据。

用法（仓库根，用 App 自带的 python）：
    ClassLive.app/Contents/MacOS/python scripts/check.py            # 快档：~15 s
    ClassLive.app/Contents/MacOS/python scripts/check.py --all      # 加上 4 个慢的：~45 s
    ClassLive.app/Contents/MacOS/python scripts/check.py --changed [REV]
        # 快档 + 按 `git diff REV`（默认 HEAD，含未跟踪）碰到的文件补跑慢测试，
        # 并列出**要人去跑**的探针 / 离线量具（它们花钱、要真跑或要人手，这里不自动跑）

它做四件事：
1. `tests/test_*.py` 每个文件一个子进程并行跑，看退出码（两种测试风格都兼容）。
   退出码 77 = 「跳过：缺本机样本」，单独列出，**不算通过也不算失败**。
2. 写端隔离：子进程的 `HOME` 指到临时目录、`CLASSLIVE_UPLOAD=0`、`CLASSLIVE_NO_AUTO_UPDATE=1`、`CLASSLIVE_NOTE_MERGE=0`（收尾不联网）。
3. 写端核对：跑前跑后给 `sessions/`、真 `~/.classlive/`、`~/Library/Logs/ClassLive/`（只盯测试会碰的
   那几个文件）、Obsidian 的 `Lectures/`、`git status` 拍快照，有任何变化判红 ——
   「测试必须隔离写端」从叮嘱变成判据。
   ⚠️ 正在上课（`cl` 在写 `sessions/`）时跑会误报，看清是哪个文件再说。
4. 静态检查：`ruff`（规则见 `ruff.toml`）+ `pyright` 只看两条抓过真 bug 的规则
   （`reportUndefinedVariable` / `reportCallIssue`，见 HANDBOOK §4.2），已知误报在
   `scripts/pyright_baseline.json`，**新冒出来的才判红**。没有 `uvx` 时这一步跳过并说明。

「碰了什么要跑什么」的唯一定义点是下面的 `SLOW_FOR` / `MANUAL_FOR`。
"""
from __future__ import annotations

import argparse
import collections
import fnmatch
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
PY = ROOT / "ClassLive.app/Contents/MacOS/python"
PY = PY if PY.exists() else pathlib.Path(sys.executable)
SKIP_RC = 77
#: 单个测试文件的超时。CI 的 macOS 虚拟机只有 3 核、比作者的 M1 Pro 慢得多（test_entry_panel 12-12 在 CI 上
#: 300 s 超时，同一提交上一轮在 CI 是过的），CI 里放宽一倍。
PER_TEST_TIMEOUT_S = 600 if os.environ.get("CI") == "true" else 300
#: 并行跑几个测试文件。CI 只开 2 个：3 核虚拟机上并行一满，十几条量「醒得够不够快」的毫秒级判据
#: 每轮随机抖红一条（12-12 三轮红在三个不同文件：test_testmode / test_entry_panel / test_pump_idle）。
WORKERS = 2 if os.environ.get("CI") == "true" else min(8, os.cpu_count() or 4)
RUFF = "ruff@0.17.0"   # 钉版本：新版加规则会让同一份代码突然变红
PYRIGHT = "pyright@1.1.414"
PYRIGHT_RULES = {"reportUndefinedVariable", "reportCallIssue"}
BASELINE = ROOT / "scripts/pyright_baseline.json"

# 慢测试：默认不跑；`--all` 全跑；`--changed` 按改动的文件挑。
SLOW_FOR = {
    "test_update.py": ["update.py", "whatsnew.py", "cl", "make-app.sh", "install.sh", "VERSION"],
    "test_live_summary.py": ["live_summary.py", "chapter.py", "main.py"],
    "test_wrapup.py": ["wrapup.py", "polish.py", "obsidian_writer.py", "note_render.py", "keypoints.py", "main.py"],
    "test_fetch_model.py": ["fetch_model.py", "models.py"],
}

# 只在作者本机算数的：量的是**真机渲染**（字体度量、CoreAnimation 动画、能耗计数）。GitHub 的 macOS
# 虚拟机字体 / 动画 / 能耗计数都和真机不同（12-12 第一次 CI 跑红在这里，本机全绿），所以 CI（环境变量
# `CI=true`）里跳过、列出来；本机照跑。test_audit_regressions 里量字宽的那一条同理，在文件里自己跳。
CI_LOCAL_ONLY = {
    "test_duty_card_ui.py": "量输入框文字与胶囊左缘（字体度量）",
    "test_ear_dot.py": "量呼吸点亮灭时长（动画时钟）",
    "test_energy.py": "读进程能耗计数（虚拟机恒 0）",
    "test_motion_cds.py": "按下 / 进行态动画挂层（CoreAnimation）",
    "test_text_stability.py": "淡换动画的起跑时刻（CoreAnimation）",
}

# 要人去跑的：花钱 / 要真跑一节 / 要人手 / 本身会翻转。只列出来，不自动跑。
MANUAL_FOR = [
    (["main.py", "testmode.py"],
     "scripts/probe_testmode_report.py —— 收尾路径；真跑约 1 分钟，往 sessions/ 写一节测试记录"),
    (["vad.py", "capture.py", "draft_engine.py", "main.py"],
     "scripts/test_pipeline.py <音频> —— 端到端能跑完"),
    (["draft_engine.py", "main.py", "final_asr.py"],
     "docs/PLAN-streaming-asr.md §6.3 —— 两遍 e2e（nemotron / 模型目录不存在），草稿与段尾转录接线只有真跑抓得到"),
    (["draft_engine.py"],
     "scripts/nemotron_final_eval.py —— 三列并排（parakeet / 整段重解码 / 段尾转录）的 WER / 空段率 / 段尾毫秒（D1b 单子）"),
    (["vad.py", "asr.py", "draft_policy.py", "draft_stable.py", "local_postprocess.py"],
     "scripts/stream_eval.py —— 回改率 / 延迟 / WER，对照 docs/RESEARCH-stream-eval.md 的基线"),
    (["draft_policy.py", "draft_translate.py", "main.py"],
     "scripts/draft_gap_replay.py <会话>.live.jsonl —— 翻译空窗（基线 10-09 真课：3 次 / 23 s）"),
    (["vad.py", "asr.py", "draft_engine.py"],
     "OCW 定稿真值 —— docs/experiments/cloud_asr_20261010/README.md（基线：本地 12.0% / 漏 2.5%）；"
     "本地兜底的三列并排见 scripts/nemotron_final_eval.py（14.3 / 14.7 / 14.7%）"),
    (["cloud_translator.py", "translator.py"],
     "docs/experiments/context_ab.py / scripts/draft_ctx_ab.py —— 改 prompt 后的译文并排（花钱，人看）"),
    (["overlay.py", "transcript_view.py"],
     "scripts/probe_scroll.py —— 滚动；它自己会翻转，❌ 先连跑两三次再下结论"),
    (["overlay.py", "draft_translate.py"],
     "scripts/probe_stream_draft.py —— 定稿流式时草稿栏 / 英文占位，改前改后各拍一张（给作者看）"),
    (["overlay.py"],
     "scripts/probe_hint.py —— ❓ 点拨在术语格里的样子（拍两张图，给作者看）"),
    (["entry_panel.py", "entry_launch.py", "final_asr.py"],
     "scripts/probe_cloud_asr_consent.py —— 「语音模型」那一格 + 首次告知弹窗拍图（云端转写菜单项见 test_entry_panel ⑳b）（给作者看）"),
    (["panel.py", "entry_panel.py"],
     "scripts/probe_drag.py / scripts/probe_entry_panel.py —— 真实拖拽落点，作者手拖一次"),
    (["server/asr-worker/*"],
     "cd server/asr-worker && node test-passes.mjs && node test.mjs —— Worker 的账（记账 / admin 接口 / DO 路由）。"
     "⚠️ check.py 不跑 node，这里是**唯一**会被提醒的地方；动 Worker 却忘了跑 = 线上改动零判据"),
    (["scripts/cl_admin_ui.html", "scripts/cl_admin_ui.py"],
     "面板的**界面**没有自动判据（tests/test_cl_admin_ui.py 只钉转发层与 cluiCost 算式）。"
     "要人看的：起 scripts/cl_admin_ui.py，深浅两主题各拍一张给作者。"
     "⚠️ 算式那条判据要 `node`；没装会**跳过**（不静默，但也不会红）"),
]


# ---------- 写端快照 ----------

def _tree(p: pathlib.Path, depth: int = 3) -> dict:
    out = {}
    if not p.is_dir():
        return out
    base = len(p.parts)
    for d, dirs, files in os.walk(p):
        if len(pathlib.Path(d).parts) - base >= depth:
            dirs[:] = []
        for f in files:
            q = pathlib.Path(d) / f
            try:
                st = q.stat()
            except OSError:
                continue
            out[str(q)] = (st.st_size, st.st_mtime_ns)
    return out


def _vault_lectures() -> pathlib.Path | None:
    sys.path.insert(0, str(ROOT))
    try:
        from obsidian_writer import resolve_vault
        v = resolve_vault(None)
    except Exception:                                        # noqa: BLE001
        return None
    return pathlib.Path(v) / "Lectures" if v else None


def snapshot() -> dict:
    snap = {"sessions": _tree(ROOT / "sessions", 1),
            "~/.classlive": _tree(pathlib.Path.home() / ".classlive", 2)}
    lec = _vault_lectures()
    if lec:
        snap["Lectures"] = _tree(lec, 1)
    git = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"],
                         capture_output=True, text=True)
    snap["git"] = {ln: 0 for ln in git.stdout.splitlines()}
    # ⚠️ 仓库根这几份是**个人数据且被 `.gitignore` 挡着** —— `git status` 看不见它们，
    #    于是"测试把真 `term_notes.json` 覆盖了"这类事故（2026-09-24 那次 41KB → 4.8KB）
    #    在这条写端判据里**完全静默**。收进来（只记字节数，几十字节的成本）。
    for _rel in ("term_notes.json", "term_notes.json.bak", "auto.json", "glossary.txt"):
        _f = ROOT / _rel
        if _f.exists():
            snap[f"根目录/{_rel}"] = {_rel: _f.stat().st_size}
    if (ROOT / "glossary").is_dir():
        snap["glossary/"] = _tree(ROOT / "glossary", 1)
    # ⚠️ `.update-seen` / `.update-skip` 也被 `.gitignore` 挡着，而它们决定「已更新到 X」卡弹不弹。
    #    2026-11-20 发 3.13.0 时 test_entry_panel 把真 `.update-seen` 写成新版本 → 作者本机那张卡被测试吃掉。
    #    记**内容**（不是字节数：3.12.2 → 3.13.0 长度一样）。
    # ⚠️ 2026-12-03：`.window`（作者拖好的字幕窗尺寸）/ `.course` / `.test-mode` / `.draft-engine`
    #    也是被 `.gitignore` 挡着的个人状态，测试曾真写过 `.window` 与 `.course` 而这里看不见。
    #    记**内容 + mtime**（写回同样的值也算写过：那一刻 App 读到的就是测试值）。
    #    ⚠️ 真 App 同时开着时它自己也会写 `.window`（关窗）/ `.course`（开课）—— 那种红要人看一眼。
    for _rel in (".window", ".course", ".test-mode", ".draft-engine"):
        _f = ROOT / _rel
        if _f.exists():
            try:
                snap[f"根目录/{_rel}"] = {(_f.read_text(encoding="utf-8").strip(), _f.stat().st_mtime_ns): 0}
            except OSError:
                pass
    for _rel in (".update-seen", ".update-skip"):
        _f = ROOT / _rel
        if _f.exists():
            try:
                snap[f"根目录/{_rel}"] = {_f.read_text(encoding="utf-8").strip(): 0}
            except OSError:
                pass
    # ⚠️⚠️ **`~/Library/Logs/ClassLive`** 也是写端：`update.STATE_DIR` 与 `instance_lock.STATE_DIR`
    #    都是 **import 那一刻**从 `Path.home()` 算死的常量 —— 子进程的 `HOME` 隔离**护不住它们**。
    #    2026-11-30 实测：跑一遍 `tests/test_entry_panel.py`，真目录里的 `install-on-exit`（内容
    #    9.9.9）、`start-click`、`last_check`、`update.log` 四个文件 mtime 全变了（㉕ 的
    #    `update.defer_to_exit` + `update.check`，⑨ 的 `entry_launch.on_start`）。
    #    ⚠️ 只盯「测试会碰」的这几个：真 App 可能同时在跑，`app.log` / `xmas.log` 自己会长，
    #    算进来就是每次都误报。
    _logs = pathlib.Path.home() / "Library" / "Logs" / "ClassLive"
    _logs_snap = {}
    for _n in ("install-on-exit", "start-click", "last_check", "update.log", "instance.lock"):
        _f = _logs / _n
        if _f.exists():
            try:
                _st = _f.stat()
            except OSError:
                continue
            _logs_snap[_n] = (_st.st_size, _st.st_mtime_ns)
    if _logs_snap:
        snap["~/Library/Logs/ClassLive"] = _logs_snap
    return snap


def snapshot_diff(a: dict, b: dict) -> list[str]:
    out = []
    for k in a.keys() | b.keys():
        x, y = a.get(k, {}), b.get(k, {})
        for f in sorted(x.keys() | y.keys()):
            if x.get(f) != y.get(f):
                tag = "新增" if f not in x else "消失" if f not in y else "改动"
                out.append(f"{k}: {tag} {f}")
    return out


# ---------- 测试 ----------

def run_test(path: pathlib.Path, home: pathlib.Path) -> tuple:
    # `CLASSLIVE_NOTE_MERGE=0`：收尾的碎句合并会联网（每句一请求），带假 key 的收尾用例不该真发出去；
    #  测它的 `tests/test_note_merge.py` 自己注入 chat 替身、不看这个开关。
    # `CLASSLIVE_INSTALL_STATE_DIR`：仓库根的 `.window` / `.course` / `.test-mode` / `.draft-engine`
    #  改落隔离 HOME 里（`paths.install_state`，2026-12-03：24 个测试真写过作者的 `.window`）。
    env = dict(os.environ, HOME=str(home), CLASSLIVE_UPLOAD="0",
               CLASSLIVE_NO_AUTO_UPDATE="1", CLASSLIVE_NOTE_MERGE="0",
               CLASSLIVE_INSTALL_STATE_DIR=str(home / "install-state"),
               PYTHONDONTWRITEBYTECODE="1")
    (home / "install-state").mkdir(exist_ok=True)
    t = time.monotonic()
    p = subprocess.Popen([str(PY), str(path)], cwd=ROOT, env=env, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    rc, out = None, ""
    while rc is None:
        try:
            out, _ = p.communicate(timeout=0.5)
            rc = p.returncode
        except subprocess.TimeoutExpired:
            gb = _footprint_gb(p.pid)
            if gb > TEST_MAX_GB:
                p.kill()
                out, _ = p.communicate()
                rc = f"内存超限（{gb:.1f} GB > {TEST_MAX_GB} GB，已杀）"
            elif time.monotonic() - t > PER_TEST_TIMEOUT_S:
                p.kill()
                out, _ = p.communicate()
                rc = "超时"
    return path.name, rc, time.monotonic() - t, out


#: ⭐ 单个测试文件的内存上限（phys footprint，含被压缩的那部分）。
#: ⚠️ 2026-10-18 事故：一条并发判据无限新增 dict 键，`test_testmode.py` 涨到 72 GB，
#:    这台 16 GB 的 Mac 连续 jetsam → WindowServer 看门狗超时 → 整个图形会话重启。
#:    超限就杀掉、记红，不让一条测试拖死整台机器。
TEST_MAX_GB = 3.0


def _footprint_gb(pid: int) -> float:
    """macOS 的 phys footprint（GB）；读不到给 0。不用 ps 的 RSS —— 压缩内存不算进去。"""
    import ctypes

    class _RU(ctypes.Structure):                       # struct rusage_info_v0
        _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [
            (n, ctypes.c_uint64) for n in ("user", "system", "pkg_idle_wkups",
                                           "interrupt_wkups", "pageins", "wired",
                                           "resident", "phys_footprint", "start", "exit")]
    try:
        lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    except OSError:
        return 0.0
    r = _RU()
    if lib.proc_pid_rusage(int(pid), 0, ctypes.byref(r)) != 0:
        return 0.0
    return r.phys_footprint / 1e9


# ---------- 静态检查 ----------

def _uvx(*args) -> subprocess.CompletedProcess | None:
    uvx = shutil.which("uvx") or str(pathlib.Path.home() / ".local/bin/uvx")
    if not pathlib.Path(uvx).exists():
        return None
    return subprocess.run([uvx, *args], cwd=ROOT, capture_output=True, text=True, timeout=300)


def run_ruff() -> tuple[str, str]:
    p = _uvx(RUFF, "check", "--no-cache", ".")
    if p is None:
        return "skip", "没有 uvx"
    if p.returncode == 0:
        return "ok", "没有问题"
    return "fail", "\n".join("    " + ln for ln in p.stdout.strip().splitlines()[:40])


def pyright_findings() -> list[dict] | None:
    files = sorted(str(p.relative_to(ROOT)) for p in ROOT.glob("*.py"))
    p = _uvx(PYRIGHT, "--pythonpath", str(PY), "--outputjson", *files)
    if p is None or not p.stdout.strip().startswith("{"):
        return None
    out = []
    for d in json.loads(p.stdout)["generalDiagnostics"]:
        if d.get("rule") in PYRIGHT_RULES:
            out.append({"file": pathlib.Path(d["file"]).name, "rule": d["rule"],
                        "message": d["message"].splitlines()[0]})
    return out


def run_pyright(update_baseline: bool) -> tuple[str, str]:
    got = pyright_findings()
    if got is None:
        return "skip", "没有 uvx 或 pyright 拉不下来（要联网一次）"
    key = lambda d: (d["file"], d["rule"], d["message"])          # noqa: E731 不用行号：行号会漂
    if update_baseline:
        BASELINE.write_text(json.dumps(sorted(got, key=key), ensure_ascii=False, indent=1) + "\n",
                            encoding="utf-8")
        return "ok", f"已重写基线（{len(got)} 条）"
    known = collections.Counter(key(d) for d in json.loads(BASELINE.read_text(encoding="utf-8")))
    new = collections.Counter(key(d) for d in got) - known
    if new:
        return "fail", "\n".join(f"    {f} [{r}] {m}" for (f, r, m) in new.elements())
    return "ok", f"{len(got)} 条全在基线里"


# ---------- 主流程 ----------

def changed_files(rev: str) -> set[str]:
    def git(*a):
        return subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True,
                              text=True).stdout.split()
    return set(git("diff", "--name-only", rev)) | set(git("ls-files", "--others", "--exclude-standard"))


def _hit(files: set[str], patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(f, p) for f in files for p in patterns)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--all", action="store_true", help="慢测试也跑")
    ap.add_argument("--changed", nargs="?", const="HEAD", metavar="REV",
                    help="按 git diff REV 补跑相关慢测试并列出要人跑的量具")
    ap.add_argument("--no-static", action="store_true", help="跳过 ruff / pyright")
    ap.add_argument("--update-pyright-baseline", action="store_true",
                    help="确认新的 pyright 条目是误报后，重写基线")
    a = ap.parse_args()

    tests = sorted((ROOT / "tests").glob("test_*.py"))
    changed = changed_files(a.changed) if a.changed else set()
    slow = {n for n, pats in SLOW_FOR.items() if a.all or _hit(changed, pats)}
    tests = [t for t in tests if t.name not in SLOW_FOR or t.name in slow]
    ci_skipped = []
    if os.environ.get("CI") == "true":
        ci_skipped = [t.name for t in tests if t.name in CI_LOCAL_ONLY]
        tests = [t for t in tests if t.name not in CI_LOCAL_ONLY]

    # ⚠️⚠️ **`--update-pyright-baseline` 会故意重写一个 tracked 文件**
    #    （`scripts/pyright_baseline.json`），而下面的写端快照含 `git status --porcelain`
    #    → 放在快照之后就是"对自己报写端泄漏"，**永远 exit 1**（2026-10-12 全仓审查核实）。
    #    → 先把基线写掉（它是这一轮的**输入**，不是这一轮漏出来的写端），再快照。
    if a.update_pyright_baseline:
        _st, _msg = run_pyright(True)
        print(f"（--update-pyright-baseline：{_msg}）")
    before = snapshot()
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="cl_check_home_") as home, \
            ThreadPoolExecutor(max_workers=WORKERS) as ex:
        # 只读样本：`test_extract` 读真课件 `~/UCD`（写全在 tempfile）。隔离 HOME 里给它一个软链，
        # 不然它在这里永远「缺样本跳过」，等于没跑。
        if (ucd := pathlib.Path.home() / "UCD").is_dir():
            (pathlib.Path(home) / "UCD").symlink_to(ucd)
        futs =[ex.submit(run_test, t, pathlib.Path(home)) for t in tests]
        static = None if a.no_static else ex.submit(
            lambda: (run_ruff(), run_pyright(False)))
        results = [f.result() for f in futs]
        ruff, pyright = static.result() if static else (("skip", "--no-static"),) * 2
    leaked = snapshot_diff(before, snapshot())

    bad = []
    print(f"\n测试（{len(results)} 个文件，HOME 已隔离）")
    for name, rc, dt, out in sorted(results, key=lambda r: (r[1] == 0, r[0])):
        mark = "✅" if rc == 0 else "⚪" if rc == SKIP_RC else "❌"
        if mark == "❌":
            bad.append(name)
        if mark != "✅":
            tail = "\n".join(out.strip().splitlines()[-8:])
            print(f"  {mark} {name}  rc={rc}  {dt:.1f}s\n" + "\n".join("      " + ln for ln in tail.splitlines()))
    print(f"  ✅ 其余 {sum(r[1] == 0 for r in results)} 个通过")
    for n in ci_skipped:
        print(f"  ⚪ {n}  CI 里不跑（{CI_LOCAL_ONLY[n]}，只在真机算数）")

    for label, (st, msg) in (("ruff", ruff), ("pyright（两条规则）", pyright)):
        mark = {"ok": "✅", "skip": "⚪", "fail": "❌"}[st]
        print(f"{mark} {label}：{msg}" if st != "fail" else f"{mark} {label}：\n{msg}")
        if st == "fail":
            bad.append(label)

    if leaked:
        bad.append("写端泄漏")
        print("❌ 写端泄漏 —— 跑测试期间这些真文件变了（正在上课的话是误报）：")
        for ln in leaked[:20]:
            print("    " + ln)
    else:
        print("✅ 写端：sessions/、~/.classlive/、~/Library/Logs/ClassLive/、Lectures/、git status 都没变")

    if a.changed is not None:
        todo = [msg for pats, msg in MANUAL_FOR if _hit(changed, pats)]
        print(f"\n改动 {len(changed)} 个文件（相对 {a.changed}）；补跑的慢测试：{sorted(slow) or '无'}")
        if todo:
            print("还要人去跑（花钱 / 真跑 / 手验，这里不自动跑）：")
            for m in todo:
                print("  · " + m)

    print(f"\n{'❌ 不通过：' + '、'.join(bad) if bad else '✅ 全部通过'}（{time.monotonic() - t0:.1f}s）")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
