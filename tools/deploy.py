#!/usr/bin/env python3
"""deploy —— 一条命令上线：查有没有人在上课 → 跑测试 → 记回滚点 → 部署 → 冒烟 → 冒烟不过自动退回上一版。

用法（仓库根目录）：
  python3 tools/deploy.py status                  # 三处线上现在各是哪一版
  python3 tools/deploy.py worker|web|doc|all      # all = worker → web → doc（接口先上、前端后上）
选项：--dry-run 只列步骤不动线上 · --during-class 有人在上课也上（默认拒绝）·
      --allow-unpushed 本机比 origin/main 新也上（默认拒绝：线上跑的必须是公开仓库里的那份）· -m 备注

⚠️ 每次上线照旧先问 Owen；这个脚本管的是「步骤不漏、错了能退」，不替人拍板。
doc（BLDdoc）的步骤在它自己的私有仓库 `$BLDDOC_DIR/deploy/ship.py`（默认 ~/blddoc），这里只调它：
机器号、令牌、VPS 路径都不进这个公开仓库。
每次上线（成功 / 退回）追加一行到 ~/.classlive/deploy.log（JSON）。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKER = ROOT / "server" / "asr-worker"
WEB = ROOT / "web"
BLDDOC = pathlib.Path(os.environ.get("BLDDOC_DIR", "~/blddoc")).expanduser()
SITE = "https://class.bldcam.page"
LOG = pathlib.Path.home() / ".classlive" / "deploy.log"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))


class Fail(Exception):
    """某一步没过：在部署之前 = 什么都没动；在部署之后 = 调用方负责退回。"""


def say(msg: str) -> None:
    print(msg, flush=True)


def sh(cmd: list[str], cwd: pathlib.Path = ROOT, capture: bool = False) -> str:
    say(f"  + {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=cwd, text=True, capture_output=capture)
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "")[-1500:] if capture else ""
        raise Fail(f"命令失败（{r.returncode}）：{' '.join(cmd)}\n{tail}")
    return r.stdout if capture else ""


def http(url: str, method: str = "GET", body: bytes | None = None) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": "classlive-deploy/1"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(4096).decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""


def api_base() -> str:
    import asr_endpoint
    return asr_endpoint.endpoint().rsplit("/", 1)[0]          # …/v1


# ---------- 上线前 ----------

def check_class(during_class: bool) -> None:
    try:
        import clweb
        live = clweb.post({}).get("live", [])
    except (SystemExit, Exception) as e:                       # 令牌没有 / 网络不通 = 不知道有没有人在上课
        if during_class:
            say(f"  ⚠ 查不到有没有人在上课（{e}）；--during-class，照上")
            return
        raise Fail(f"查不到有没有人在上课（{e}）：确认没人上课后加 --during-class 再跑") from None
    if not live:
        say("  ✓ 现在没有网页课在上")
        return
    who = "、".join(f"{v.get('name')}（{v.get('high_water')} 句）" for v in live)
    if not during_class:
        raise Fail(f"有人在上课：{who}。下课再上，或确认无影响后加 --during-class")
    say(f"  ⚠ 有人在上课：{who}；--during-class，照上")


def check_git(paths: list[str], allow_unpushed: bool) -> str:
    sh(["git", "fetch", "-q", "origin", "main"])
    dirty = sh(["git", "status", "--porcelain", "--", *paths], capture=True).strip()
    if dirty:
        raise Fail(f"有没提交的改动（会混进线上）：\n{dirty}")
    behind = sh(["git", "rev-list", "--count", "HEAD..origin/main"], capture=True).strip()
    if behind != "0":
        raise Fail(f"本机落后 origin/main {behind} 个提交：先 pull，不然会把别人已上线的改动退回去")
    ahead = sh(["git", "rev-list", "--count", "origin/main..HEAD"], capture=True).strip()
    if ahead != "0" and not allow_unpushed:
        raise Fail(f"本机比 origin/main 新 {ahead} 个提交：先 push（问过 Owen），或加 --allow-unpushed")
    return sh(["git", "rev-parse", "--short", "HEAD"], capture=True).strip()


# ---------- 三个目标：每个是 (测试, 记回滚点, 部署, 冒烟, 退回) ----------

def worker_version() -> tuple[str, str]:
    j = json.loads(sh(["npx", "wrangler", "deployments", "status", "--json"], WORKER, capture=True))
    vs = j.get("versions") or []
    if len(vs) != 1:
        raise Fail(f"Worker 现在是分流部署（{len(vs)} 个版本），这个脚本不处理，手动来")
    return vs[0]["version_id"], (j.get("annotations") or {}).get("workers/message", "")


def worker_smoke() -> None:
    code, _ = http(f"{api_base()}/doc/check", "POST", b"{}")
    if code != 401:
        raise Fail(f"冒烟：POST /v1/doc/check 不带码应回 401，实际 {code}")
    say("  ✓ 冒烟：/v1/doc/check 不带码 401")


def deploy_worker(a, sha: str) -> dict:
    prev, msg = worker_version()
    live_sha = (msg.split() or [""])[0]                        # 部署备注第一个词是当时的提交号（本脚本这么写）
    same = subprocess.run(["git", "diff", "--quiet", live_sha, "HEAD", "--", "server/asr-worker"], cwd=ROOT).returncode == 0
    if live_sha and same and not a.force:
        say(f"  线上 Worker 就是 {live_sha} 的代码，Worker 目录之后没改过：跳过（要硬上加 --force）")
        return {"skipped": live_sha}
    sh(["npm", "test", "--silent"], WORKER)
    say(f"  回滚点：Worker {prev[:8]}")
    if a.dry_run:
        return {"prev": prev}
    sh(["npx", "wrangler", "deploy", "--message", f"{sha} {a.m}".strip()], WORKER)
    new, _ = worker_version()
    try:
        if new == prev:
            raise Fail("部署后版本号没变")
        worker_smoke()
    except Fail:
        say(f"  ✗ 退回 Worker {prev[:8]}")
        sh(["npx", "wrangler", "rollback", prev, "-y", "-m", f"deploy.py 冒烟没过（{sha}）"], WORKER)
        raise
    return {"prev": prev, "new": new}


def web_live_version() -> str:
    code, body = http(f"{SITE}/_app/version.json?t={time.time_ns()}")
    return json.loads(body).get("version", "") if code == 200 else f"HTTP {code}"


def web_smoke(want: str) -> None:
    for _ in range(10):                                        # 切软链是原子的，这里只防 CDN / 连接复用的一两秒
        if web_live_version() == want:
            break
        time.sleep(3)
    else:
        raise Fail(f"冒烟：线上 version.json 不是刚发的 {want}")
    for path, need in (("/", "<html"), ("/about", "<html")):
        code, body = http(SITE + path)
        if code != 200 or need not in body.lower():
            raise Fail(f"冒烟：{path} 回 {code}")
    code, _ = http(f"{SITE}/demo/replay.json", "HEAD")
    if code != 200:
        raise Fail(f"冒烟：首页回放 /demo/replay.json 回 {code}")
    say(f"  ✓ 冒烟：version {want}、首页 / 说明页 / 回放都 200")


def deploy_web(a, sha: str) -> dict:
    sh(["npm", "run", "check", "--silent"], WEB)
    sh(["npm", "test", "--silent"], WEB)
    prev = web_live_version()
    say(f"  回滚点：网页 {prev}（publish.sh 留最近 5 版）")
    if a.dry_run:
        sh(["bash", "deploy/publish.sh", "--dry-run"], WEB)
        return {"prev": prev}
    sh(["bash", "deploy/publish.sh"], WEB)
    want = json.loads((WEB / "build" / "_app" / "version.json").read_text())["version"]
    try:
        web_smoke(want)
    except Fail:
        say(f"  ✗ 退回网页上一版（{prev}）")
        sh(["bash", "deploy/publish.sh", "--rollback"], WEB)
        raise
    return {"prev": prev, "new": want}


def deploy_doc(a, sha: str) -> dict:
    ship = BLDDOC / "deploy" / "ship.py"
    if not ship.exists():
        raise Fail(f"找不到 {ship}（BLDdoc 私有仓库；路径用 BLDDOC_DIR 指）")
    sh([sys.executable, str(ship), "deploy", *(["--dry-run"] if a.dry_run else [])], BLDDOC)
    return {"ship": str(ship)}


TARGETS = {"worker": (deploy_worker, ["server/asr-worker"]),
           "web": (deploy_web, ["web"]),
           "doc": (deploy_doc, [])}


def status() -> None:
    v, msg = worker_version()
    say(f"Worker  {v[:8]}  {msg}")
    say(f"网页    version {web_live_version()}")
    ship = BLDDOC / "deploy" / "ship.py"
    if ship.exists():
        subprocess.run([sys.executable, str(ship), "status"], cwd=BLDDOC)


def log(entry: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **entry}, ensure_ascii=False) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description="一条命令上线（Worker / 网页 / BLDdoc）")
    ap.add_argument("target", choices=["status", "worker", "web", "doc", "all"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--during-class", action="store_true")
    ap.add_argument("--allow-unpushed", action="store_true")
    ap.add_argument("--force", action="store_true", help="Worker 代码没变也重新部署")
    ap.add_argument("-m", default="", help="备注（进 Worker 部署记录和日志）")
    a = ap.parse_args()
    if a.target == "status":
        status()
        return 0
    names = ["worker", "web", "doc"] if a.target == "all" else [a.target]
    done: list[str] = []
    try:
        say("1. 有没有人在上课")
        check_class(a.during_class)
        say("2. 代码和 origin/main 对得上")
        paths = [p for n in names for p in TARGETS[n][1]]
        sha = check_git(paths, a.allow_unpushed) if paths else "-"
        for i, n in enumerate(names, 3):
            say(f"{i}. {n}：测试 → 回滚点 → 部署 → 冒烟{'（dry-run，不动线上）' if a.dry_run else ''}")
            res = TARGETS[n][0](a, sha)
            done.append(n)
            if not a.dry_run:
                log({"target": n, "sha": sha, "ok": True, **res, "note": a.m})
    except Fail as e:
        say(f"\n✗ {e}")
        if not a.dry_run:
            log({"target": a.target, "ok": False, "done": done, "error": str(e)[:500], "note": a.m})
        if done:
            say(f"已上线且没退的：{'、'.join(done)}（它们自己的冒烟过了）")
        return 1
    say(f"\n✓ {'、'.join(done)} {'演练完' if a.dry_run else '已上线'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
