#!/usr/bin/env python3
"""课后上传 —— **队列 / 退避 / 幂等 / 脱敏**。给测试模式用。

    from upload import UploadQueue
    q = UploadQueue(send=my_send)                 # 生产：HTTPS PUT 到 Cloudflare Worker
    q.enqueue([pathlib.Path("a.opus"), ...], stem="2026-09-30_154742_ECON10770")
    q.pump()                                      # 试一轮；失败就留着

## 形状（照成熟做法：Glean / Firefox 那套）

```
收尾 → enqueue（**落盘**）→ pump（课后立刻试一次，失败留到下次启动）
                                ↓ 失败
                          退避 1 → 2 → … → **封顶 120 min**；**14 天过期**丢弃
```

## 四条纪律

1. ⚠️ **队列落盘、不在内存** —— 关机 / 崩溃 / 换个进程启动之后还得在。
2. ⚠️ **写队列用 `tmp → rename`** —— 半截文件**不进队列**（Glean 那条）。
3. ⚠️ **幂等靠 `key`**（会话名哈希前缀 + 原文件名）—— 同一节课重传**覆盖**同一批
   对象，不会变成两份。⚠️ **不能用内容哈希**：`report.json` 里有 `generated`
   时间戳，每次跑都不一样 → 内容哈希会把同一节课**变成两个对象**。
4. ⚠️ **传输无关**：`send(local, key) -> bool` 是唯一的洞。
   生产传 **HTTPS PUT** 到 Cloudflare Worker（**用户零配置** —— 见
   `docs/PLAN-zero-config-upload.md`）；判据传一个**本地目录**或**本机 HTTP 服务器**
   （不碰真服务器、不需要凭据）。

## 退出后把队列传完（⭐ App 退出时）

    python upload.py --drain      # `spawn_exit_uploader` 起的那个独立进程

⚠️ 上传线程是 daemon，进程一退就死；剩下的由这个子进程接着传（`setsid`，父进程不等它）。
⚠️ **同一时刻只许一个进程写队列文件**（`UploadQueue` 的锁只在进程内）：
   drainer 整个生命周期持 `~/.classlive/upload-drain.lock`；App 启动时先
   `stop_drainer()`（只杀锁文件里那个 pid，且**先确认锁被持着**）再构造共享队列。
   ⚠️ 判断"有没有 drainer"靠 **flock 抢不抢得到**，不是文件在不在 —— 进程怎么死
   内核都会放锁；只按 pid 文件杀会误杀复用了那个 pid 的无辜进程。

## ⚠️ 为什么 key 是「会话名的哈希」

原文件名 `2026-09-24_203440_ECON10770` 含**课号 + 精确时间戳** = 一份课表。
哈希前缀一次解决三件事：**不泄漏元数据** · 重传幂等 · **整节删得掉**（一个前缀
= 一节课）。
"""
from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import pathlib
import re
import signal
import subprocess
import sys
import threading
import time

import paths

HERE = pathlib.Path(__file__).resolve().parent

#: `fcntl.flock` 非阻塞抢锁失败时，"**真竞争**"的 errno 名单（其余是锁机制坏了）。
#: ⚠️ 与 `instance_lock.probe` 同一条纪律：把 ENOLCK 也当成"有 drainer"，
#:    下一步就会照着锁文件里的 pid 发信号 —— 那是**误杀**。
#: ⚠️ 用 `errno.*` 符号，别写数字（`OSError.__new__` 会按 errno 重映射子类）。
_BUSY_ERRNOS = {errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES}

#: 重试退避的两端（秒）。⚠️ 上界照 Firefox Telemetry 那套（1 min → 120 min）。
BACKOFF_MIN_S = 60.0
BACKOFF_MAX_S = 7200.0

#: 睡醒后**最多**把同一条目提前几次（`retry_now`）。⚠️ 有界是纪律：
#: 睡一觉就无限重推 = 拿服务端当靶子打；超过它退回正常退避（1 → 120 min）。
WAKE_RETRY_MAX = 3

#: 超过这么久还没传成的条目**丢弃**（同 Firefox 的 ping 最大年龄 14 天）。
#: ⚠️ 它同时挡在服务端保留期前面：手动清掉的对象，本机队列**不该还想重传**。
EXPIRE_S = 14 * 86400

# ---- ⭐ 上课中限速上传（desk-upload-live-20261210）----
#: 上课中上传的限速（**比特/秒**，64 kbps = 8 KB/s）。数字来源：
#: · 测试模式每 `AUDIO_SEG_S=600` s 切一段 wav，转出的 opus 实测约 2.7 MB ——
#:   64 kbps 发一段 ≈ 5.6 min < 一段 10 min：**转好一段、下一段还没转完就发完了**，
#:   队列不会越积越长（这是「边上课边传」能追平产速的最低速率）。
#: · 上课时 Soniox 实时流是 pcm_s16le 16 kHz = **256 kbps 持续上行**；64 kbps 只有
#:   它的 1/4 —— 而**整份 PUT 一口吞 2.7 MB** 会瞬间占满上行、拖慢实时字幕与翻译，
#:   这正是要限速的原因（见 `LiveUploader` 的 docstring）。
LIVE_UPLOAD_RATE_BPS = 64_000

#: 限速发送的块大小（字节）。4 KB 一块：块间 sleep 控节奏；块足够小，
#: 单块写卡住也只影响一拍（见 `make_http_send(rate_bps=...)`）。
LIVE_UPLOAD_CHUNK_B = 4096

#: **堵塞止损**：累计落后超过它（秒）就放弃这次发送、返回 False（留给下课再传）。
#: 「落后」= 实际时刻 − 按速率该到的时刻，含义见 `make_http_send` 的 docstring。
#: 20 s：一段 2.7 MB @ 64 kbps 正常 5.6 min，落后 20 s ≈ 对面持续比我们慢一拍以上
#: —— 再等下去这节都传不完，不如留给下课那条全速路。
LIVE_STALL_MAX_LAG_S = 20.0


def live_upload_enabled() -> bool:
    """上课中限速上传的开关（`CLASSLIVE_UPLOAD_LIVE=0` 完全回到老行为）。⚠️ 唯一定义点。

    ⚠️ 它只管「上课中那条线程」；下课收尾的全速上传不受它管（那本来就该传完）。
    ⚠️ `upload_enabled()`（`CLASSLIVE_UPLOAD`）是**总闸** —— 它关着时本开关开了
       也没人发（`testmode.attach_live_upload` 两道都判）。
    """
    return os.environ.get("CLASSLIVE_UPLOAD_LIVE", "1") == "1"


def upload_enabled() -> bool:
    """上传总开关（`CLASSLIVE_UPLOAD=0` 关）。⚠️ **唯一定义点**。

    三个读端：`main.start_upload`（关着就不排队）、`TestSession.finish`
    （关着时没人来排上传 → journal 自己撤，见 `journal_upload_done`）、
    `recover_pending`（关着时**不排也不改名** —— 留着残局，等开着的那次启动再补）。
    """
    return os.environ.get("CLASSLIVE_UPLOAD", "1") == "1"


#: 值里含**绝对路径**、上传前要去掉的键。⚠️ 不做这一步就会把**用户名和目录结构**
#: 一起传上去 —— 见 `docs/PLAN-test-mode.md` §6.6。
_SCRUB_KEYS = ("session_file", "note_file", "audio_files")


def _scrub_one(v: str) -> str:
    """一个路径 → `<path>/<文件名>`。**跟前缀无关**。

    ⚠️⚠️ 第一版只换 `Path.home()` 开头的那种（`/Users/owen/...`）。
       那在**生产**上够用（`sessions/` 与 vault 都在 home 下），但
       **换个位置就漏** —— 2026-09-30 端到端实测：隔离跑的路径在 `/tmp/...`，
       于是**一个字节都没换**，真传上去的还是完整目录结构。
       → 改成「只要是绝对路径就换成 `<path>/<名字>`」：不依赖 home 在哪，
         而且**连目录结构都不泄漏**（比只换用户名更彻底）。
    ⚠️ 不是绝对路径的（空串 / 相对路径 / 别的形状）**原样返回**，不硬套。
    """
    p = pathlib.PurePath(v)
    if not v or not p.is_absolute():
        return v
    return f"<path>/{p.name}" if p.name else "<path>"


def session_key(stem: str) -> str:
    """会话名 → 对象前缀（16 位十六进制）。⚠️ **同名永远同前缀** —— 幂等的根据。"""
    return hashlib.sha256(str(stem).encode("utf-8")).hexdigest()[:16]


def scrub(obj):
    """递归把已知键里的绝对路径换成 `<path>/<文件名>`。⚠️ **只改值，不改结构**。"""
    if isinstance(obj, dict):
        # ⚠️⚠️ **名单里的键可能是字符串、也可能是字符串列表**（`audio_files` 就是列表）。
        #    第一版只判 `isinstance(v, str)`，列表就落到下面那个递归分支去了 ——
        #    而递归对**裸字符串原样返回**，于是那一格**一个字节没换**。
        #    （2026-09-30 端到端实测：`session_file` 换了、`audio_files` 没换。）
        out = {}
        for k, v in obj.items():
            if k in _SCRUB_KEYS:
                if isinstance(v, str):
                    out[k] = _scrub_one(v)
                elif isinstance(v, list):
                    out[k] = [_scrub_one(x) if isinstance(x, str) else scrub(x)
                              for x in v]
                else:
                    out[k] = scrub(v)
            else:
                out[k] = scrub(v)
        return out
    if isinstance(obj, list):
        return [scrub(x) for x in obj]
    return obj


def _foreign_md(files, stem: str) -> list:
    """挑出**不是这一节逐字转录**的 `.md`（笔记 md 是唯一已知来源）。

    ⚠️⚠️ 2026-11-11 实锤：`_remote_name` 把**任意** `.md` 映射成 `transcript.md`，
       而笔记 md 与逐字转录**同名** → 笔记覆盖掉真转录（全桶 85 份里 9 份）。
       会话文件的本地名固定是 `<stem>.md`（`testmode.upload_files` 的
       `session_path`），笔记是 `<日期>_<课号>.md`，两者不可能同名 —— 所以这条
       判据既不误伤转录，也能挡住笔记。
    ⚠️ 用**同一套** `endswith(".md")`（大小写敏感）与 `_remote_name` 对齐：
       `.MD` 不会被映射成 `transcript.md`，这里也就不该动它。
    ⚠️ `stem` 为空（条目坏了）→ **不筛**，宁可留着也不误删一节真转录。
    """
    if not stem:
        return []
    # ⚠️ 只比 **basename**：万一某个调用方把整条路径当 stem 传进来（`…/<stem>`），
    #    拿它拼 `.md` 去和 `Path(f).name` 比会**永远不相等** → 真转录被误删。
    want = pathlib.Path(str(stem)).name + ".md"
    return [f for f in files
            if str(f).endswith(".md") and pathlib.Path(str(f)).name != want]


class UploadQueue:
    """待上传的东西 + 退避状态。**线程不安全**（调用方自己串行化）。"""

    def __init__(self, send, *, root=None, clock=time.monotonic, now=time.time):
        self._send = send
        self._clock = clock
        self._now = now
        self._path = paths.upload_queue(root=root)
        self._ledger = paths.upload_ledger(root=root)
        self._items = self._load()
        #: ⚠️ 列表的读改写互斥（2026-10-01 审查 F25）：实例被收成进程级唯一一份之后，
        #:    「启动补传」与「收尾入队」两条线程会同时碰 `_items`。**锁里绝不做 I/O**
        #:    —— `enqueue` 在**主线程**被调，锁里带网络会让主线程等一个 rsync 超时。
        self._lock = threading.Lock()
        #: ⭐ 「判重 + 发送」的**原子占位**（2026-10-18 审查 D7）：共享实例上
        #:    `start_upload` 与 `retry_pending_uploads` 会各起一条 `pump` 线程，两者
        #:    可能同时读到 `sent_files` 里还没有该对象 → 各发一遍同一个对象（白传 9 MB）。
        #:    发送前先把 `(key, remote)` 占住、发完/失败再放掉；**只在内存里**（不落盘）
        #:    —— 进程死了占位自然消失，队列文件里不会留下永远清不掉的枷锁。
        self._inflight: set = set()

    # ------------------------------------------------------------ 读写
    def _load(self) -> list:
        try:
            got = json.loads(self._path.read_text(encoding="utf-8"))
            items = list(got.get("items") or [])
        except Exception:                                     # noqa: BLE001
            return []                                         # 没有/坏了 -> 空队列
        # ⚠️⚠️ **队列入场时清掉「不是这一节逐字转录的 .md」**（2026-11-11 实锤 9 节被覆盖）。
        #    旧版 drain 已经把笔记 md 写进这份文件，光修票读不回来；而 `_remote_name`
        #    把任意 `.md` 映射成 `transcript.md` → pump 一跑就覆盖真转录。
        #    这里只改内存，磁盘上的旧条目等下一次 `_save` 自然落地 —— 不在这里写盘
        #    （`_load` 跑在 `__init__` 里，那时 `_lock` 还没建）。
        out = []
        for it in items:
            if not isinstance(it, dict):
                continue
            stem = str(it.get("stem") or "")
            files = list(it.get("files") or [])
            bad = _foreign_md(files, stem)
            if bad:
                files = [f for f in files if f not in bad]
                print(f"⚠ 上传队列里剔掉 {len(bad)} 个笔记 md（会覆盖 transcript.md）："
                      f"{stem or '?'}", flush=True)
                if not files:
                    continue                                  # 整条都是笔记 md -> 这条没东西可传
                it = {**it, "files": files}
                # ⚠️ `sent_files` 里可能还留着那个 `transcript.md`（笔记 md 刚传成功、
                #    html 失败的那条）。不一起剔的话，`status()` 会算出「left=0」
                #    —— 面板/收尾以为这节传完了，而 note.html 永远不重试。
                keep_remote = {_remote_name(pathlib.Path(f)) for f in files}
                it["sent_files"] = [r for r in (it.get("sent_files") or [])
                                    if r in keep_remote]
            out.append(it)
        return out

    def _save(self) -> None:
        """⚠️ **tmp → rename** —— 半截文件不进队列。"""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"_v": 1, "items": self._items},
                                      ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._path)
        except Exception as e:                                # noqa: BLE001
            # ⚠️ **不许静默**（2026-10-12 全仓审查）：调用方拿到的是「排进去几个」这个
            #    **成功计数**，而写盘失败一声不响 → 重启后条目凭空消失、谁都不知道。
            #    仍然不抛（落盘失败不该带崩收尾），但必须留下一行。
            print(f"⚠ 上传队列没写进盘（{type(e).__name__}: {str(e)[:60]}）"
                  f" —— 这次入队的条目重启后会丢")

    def _save_ledger(self, stem: str, key: str) -> None:
        """台账：`会话名 -> 前缀`。⚠️ **没有它就删不掉远端那一节课**（哈希不可逆）。"""
        try:
            cur = {}
            if self._ledger.exists():
                cur = json.loads(self._ledger.read_text(encoding="utf-8"))
            cur[str(stem)] = {"key": key, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            tmp = self._ledger.with_suffix(".tmp")
            tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            tmp.replace(self._ledger)
        except Exception as e:                                # noqa: BLE001
            # ⚠️ 台账比队列更要紧：**没有它就删不掉远端那一节课**。静默 = 以后没人能补救。
            print(f"⚠ 上传台账没写进盘（{type(e).__name__}: {str(e)[:60]}）"
                  f" —— 这节上传后**删不掉**远端那份")

    # ------------------------------------------------------------ 入队
    def enqueue(self, files, stem: str) -> int:
        """把一节课的文件排进队列。返回**排进去几个**（已不存在的跳过）。

        ⚠️ 同一节课**重复入队会合并**（按 `key`）—— 不然崩溃后重跑会排两遍。
        """
        key = session_key(stem)
        paths_ok = [str(p) for p in files if pathlib.Path(p).is_file()]
        # ⚠️ 笔记 md 不许进队列（见 `_foreign_md`）—— 入口就挡，别等 pump 再发现。
        _bad = _foreign_md(paths_ok, str(stem))
        if _bad:
            paths_ok = [p for p in paths_ok if p not in _bad]
            print(f"⚠ 入队时剔掉 {len(_bad)} 个笔记 md（会覆盖 transcript.md）：{stem}",
                  flush=True)
        if not paths_ok:
            return 0
        with self._lock:                                      # ⚠️ F25：见 `_lock` 的说明
            if key in {i.get("key") for i in self._items}:
                return 0                                      # 已经排过 -> 合并，不重复
            self._items.append({"stem": str(stem), "key": key, "files": paths_ok,
                                "tries": 0, "next_at": 0.0, "created": self._now()})
            self._save()
            # ⚠️ **台账也必须在锁里**（2026-10-12 全仓审查）：`_save_ledger` 是
            #    「读当前 → 合并 → 写回」的复合更新，两个并发 `enqueue` 在锁外跑就会互相覆盖。
            #    而台账丢一条 = 远端那一节课**删不掉**（`key` 是哈希、不可逆）。
            #    （锁里只做本地小文件 I/O —— 上面那条「锁里绝不做 I/O」针对的是**网络**。）
            self._save_ledger(stem, key)
        return len(paths_ok)

    def add_files(self, files, stem: str) -> int:
        """把**新的文件**并进已有条目（没有条目就新开一条）。返回真的加进去几个。

        ⭐ 3.10：崩溃补传先把残段 wav 排上、后台又把同一段转成了 opus ——
        这时要给**同一条**条目补上 opus 路径。⚠️ 不能用 `enqueue`：它按 key 去重，
        已有条目时**直接返回 0**（那份新文件就永远排不进去）。
        """
        key = session_key(stem)
        add = [str(p) for p in files if pathlib.Path(p).is_file()]
        # ⚠️ 同 `enqueue`：笔记 md 在入口就挡掉（见 `_foreign_md`）。
        _bad = _foreign_md(add, str(stem))
        if _bad:
            add = [p for p in add if p not in _bad]
            print(f"⚠ add_files 剔掉 {len(_bad)} 个笔记 md（会覆盖 transcript.md）：{stem}",
                  flush=True)
        if not add:
            return 0
        with self._lock:
            for it in self._items:
                if it.get("key") != key:
                    continue
                have = list(it.get("files") or [])
                new = [f for f in add if f not in have]
                if new:
                    # ⭐ 2026-12-10 审查 #11：新并进来的**非音频**（report / 逐字稿 /
                    #    诊断包）排在已有音频段**前面** —— pump 碰到第一个失败就整条
                    #    break，音频在前时一段发不出去，报告与逐字稿这一轮全被跳过。
                    it["files"] = ([f for f in new if not _is_audio_seg(f)] + have
                                   + [f for f in new if _is_audio_seg(f)])
                    self._save()
                return len(new)
            self._items.append({"stem": str(stem), "key": key,
                                "files": ([f for f in add if not _is_audio_seg(f)]
                                          + [f for f in add if _is_audio_seg(f)]),
                                "tries": 0, "next_at": 0.0, "created": self._now()})
            self._save()
            self._save_ledger(stem, key)
        return len(add)

    def make_due(self, stem: str) -> bool:
        """把**这一节**的条目提前到"现在"（下课收尾调）。返回动没动。

        ⭐ 2026-12-10：上课上传止损时会把本节条目推进退避（1 min 起）；下课那条全速
           pump 又尊重 `next_at` → 刚止损的本节被跳过，录音等到下次开 App 才传。
           下课是一次性事件（一节课只来一次），所以这里不设 `WAKE_RETRY_MAX` 那种上限；
           只动 `next_at`，不动 `tries`。
        """
        now = self._now()
        with self._lock:
            for it in self._items:
                if str(it.get("stem") or "") == str(stem):
                    if float(it.get("next_at") or 0) > now:
                        it["next_at"] = now
                        self._save()
                        return True
                    return False
        return False

    def retry_now(self) -> int:
        """把**还没到点**的条目提前到"现在"（睡醒 / 网络刚恢复时调）。返回动了几条。

        ⚠️ **有界**（`WAKE_RETRY_MAX`）：超过上限的条目**不动** —— 睡一觉就无限
           重推是把服务端当靶子打；那几条退回正常退避（1 → 120 min）。
        ⚠️ 只动 `next_at`，不动 `tries` —— 它表达的是"这一次提前了"，
           不是"又失败了一次"（退避的账不许被睡醒搅乱）。
        """
        now = self._now()
        n = 0
        with self._lock:
            for it in self._items:
                if float(it.get("next_at") or 0) <= now:
                    continue                                  # 本来就到点了
                if int(it.get("wake_retries") or 0) >= WAKE_RETRY_MAX:
                    continue                                  # 提前过太多次 -> 认退避
                it["wake_retries"] = int(it.get("wake_retries") or 0) + 1
                it["next_at"] = now
                n += 1
            if n:
                self._save()
        return n

    # ------------------------------------------------------------ 出队
    def _prepare(self, local: pathlib.Path) -> pathlib.Path | None:
        """发之前要加工的场合（脱敏）。⚠️ 加工出来的是**临时文件**，调用方负责删。

        ⚠️ 只对 `.json` 动手 —— 音频里没有路径，没必要多拷一份（9 MB 呢）。
        """
        if local.suffix.lower() != ".json":
            return local
        try:
            data = json.loads(local.read_text(encoding="utf-8"))
        except Exception:                                     # noqa: BLE001
            return local                                      # 解不开就原样发，别卡住
        tmp = local.with_name(local.name + ".scrubbed")
        try:
            tmp.write_text(json.dumps(scrub(data), ensure_ascii=False),
                           encoding="utf-8")
            return tmp
        except Exception:                                     # noqa: BLE001
            return local

    def status(self, stem: str) -> tuple[int, int]:
        """某节课的 `(文件总数, 还没传成的数)`；队列里没有它 → `(0, 0)`。"""
        with self._lock:
            for it in self._items:
                if str(it.get("stem") or "") == str(stem):
                    total = len(it.get("files") or [])
                    return total, total - len(set(it.get("sent_files") or []))
        return 0, 0

    def pump(self, max_items: int = 1, *, key: str | None = None, send=None,
             stop=None) -> dict:
        """试一轮。返回 `{sent, failed, expired, pending}`。

        ⭐ `key`：**只挑这个 key 的条目**（上课上传线程先 pump 本节、再顺带补旧条目）。
        ⭐ `send`：这一轮用的发送器（默认 `self._send`）—— 上课线程传**限速**的那一个；
           收尾 / drainer 不传 = 全速。两者缺省时与原来**一模一样**。
        ⭐ `stop`：每个文件之前问一声（上课线程收摊用）—— 叫停就**当前文件发完即停**，
           条目既不算成也不算败、退避不动：剩下的留给下课那条全速路立刻接着传，
           不会被慢速线程继续占着、也不会被误记一次失败把 `next_at` 推出去。

        ⚠️ **逐文件失败分开**（Sentry 那条）：一节课里某个文件挂了，**别的条目不受影响**；
           同一条目下次重试**只补没传成的那些**（逐文件进度在 `sent_files` 里，
           ⭐ 3.10 —— 对象名确定，重发只是覆盖，但 9 MB 白传一遍没必要）。
        ⚠️ 一次只试 `max_items` 条（默认 1）—— 回连后一次性倒空会被服务端风控。
        ⚠️⚠️ **列表的读改写都过 `_lock`；网络调用不过**（2026-10-01 审查 F25）：
           实例收成进程级唯一一份之后，两条线程（启动补传 / 收尾入队）会同时碰
           `_items` —— 串行化全交给这把锁，而锁里绝不做 I/O（见 `_lock` 的说明）。
        """
        out = {"sent": 0, "failed": 0, "expired": 0, "pending": 0}
        now = self._now()
        with self._lock:
            keep = []
            for it in self._items:
                if now - float(it.get("created") or 0) > EXPIRE_S:
                    out["expired"] += 1                       # 太久没传成 -> 丢
                    continue
                keep.append(it)
            self._items = keep
            #: 挑本轮要试的（取快照；网络段不持锁）
            todo = []
            for it in list(self._items):
                if len(todo) >= max_items:
                    break
                if now < float(it.get("next_at") or 0):
                    continue                                  # 还没到重试时刻
                if key is not None and it.get("key") != key:
                    continue                                  # 只挑指定的 key
                todo.append(it)

        for it in todo:
            ok = True
            stopped = False
            for f in list(it.get("files") or []):
                if stop is not None and stop():
                    stopped = True                 # 当前文件发完即停；这条不记成败
                    break
                local = pathlib.Path(f)
                if not local.is_file():
                    continue                                  # 文件没了 -> 跳过（不是失败）
                remote = _remote_name(local)
                # ⭐⭐ 3.10：**已经传成的文件不再重发**（逐文件进度落在队列里）——
                #    上次传到一半被杀 / 睡过去，这次只补缺的那几个。原来整条重来：
                #    对象名确定所以不重复，但 9 MB 的音频白传一遍。
                # ⚠️⚠️ 判重与发送必须在**同一个临界区**里（2026-10-18 审查 D7）：两条
                #    `pump` 线程（收尾 / 睡醒）会同时读到 `sent_files` 里尚无该对象 ——
                #    不占位就各发一遍。先原子占位，发完/失败再放掉。
                claim = (it.get("key"), remote)
                with self._lock:
                    if it not in self._items:
                        break                                 # 另一线程已把这条传完 -> 别再发
                    if remote in (it.get("sent_files") or []):
                        continue
                    if claim in self._inflight:
                        continue                              # 另一线程正在发同一个对象
                    self._inflight.add(claim)
                staged = self._prepare(local)
                try:
                    good = bool((self._send if send is None else send)(
                        staged, f"{it['key']}/{remote}"))
                except Exception:                             # noqa: BLE001
                    good = False                              # send 不许抛，但兜一层
                finally:
                    with self._lock:
                        self._inflight.discard(claim)
                    if staged is not None and staged != local:
                        try:
                            staged.unlink(missing_ok=True)
                        except Exception:                     # noqa: BLE001
                            pass
                if not good:
                    ok = False
                    # ⭐ 2026-12-10 审查 #10：**收摊中**（stop 已置位）失败的这一次不记退避 ——
                    #    `make_due` 在这轮 pump 之前刚跑过，若在这里把 next_at 推 60 s，
                    #    下课那条全速 pump 会因退避跳过本节（连 report / 逐字稿一起跳过）。
                    if stop is not None and stop():
                        stopped = True               # 收摊中失败：不算败、不动 next_at
                    break                                     # 这条先放下，下次从缺的那个接着
                with self._lock:                              # ⚠️ 立刻落盘 —— 传到一半被杀才接得上
                    if it in self._items:
                        it.setdefault("sent_files", []).append(remote)
                        self._save()
            with self._lock:
                if stopped:
                    pass                             # 既不算成也不算败（见 docstring）
                elif ok:
                    # ⚠️ 3.10.1：本轮开始后 `add_files` 可能又并进了新文件（诊断包在收尾
                    #    最后才排）—— 只发了快照里那几个就整条移走，新文件就永远不发了。
                    #    还有没发的 → 留着（到点即发），不算失败。
                    sent = set(it.get("sent_files") or [])
                    rest = [f for f in (it.get("files") or [])
                            if pathlib.Path(f).is_file()
                            and _remote_name(pathlib.Path(f)) not in sent]
                    if it in self._items and not rest:        # ⚠️ 另一线程可能已经动过
                        self._items.remove(it)
                    out["sent"] += 1
                else:
                    it["tries"] = int(it.get("tries") or 0) + 1
                    # ⚠️ 指数退避、**封顶 120 min**（照 Firefox 那套）。
                    it["next_at"] = now + min(BACKOFF_MIN_S * (2 ** (it["tries"] - 1)),
                                              BACKOFF_MAX_S)
                    out["failed"] += 1
                self._save()
        with self._lock:
            out["pending"] = len(self._items)
        return out

    # ------------------------------------------------------------ 只读
    @property
    def pending(self) -> int:
        return len(self._items)

    def items(self) -> list:
        """只读快照（判据用）。⚠️ 别再往里写。"""
        return [dict(i) for i in self._items]


def _is_audio_seg(name: str) -> bool:
    """是不是一段课堂录音（`<stem>.NNN.opus` / `.NNN.wav`，与 `_remote_name` 同口径）。

    收尾 `add_files` 合并时靠它把**非音频**（report / 逐字稿 / 诊断包）排到音频段
    **前面** —— 弱网下一段音频发不出去，报告这一轮也还能先上去（审查 #11）。
    """
    return bool(re.search(r"\.\d{3}\.(opus|wav)$", pathlib.Path(name).name))


def _remote_name(local: pathlib.Path) -> str:
    """远端对象名 —— **不带课号 / 时间戳**（2026-10-01 审查 F26）。

    ⚠️ 文件头声称「哈希目录是为了不泄漏元数据（课号 + 精确时间戳 = 课表）」，而原来
       文件名**原样保留** → 远端目录是哈希、里面还是 `2026-09-24_140000_ECON10740.md`
       —— 声明与实现对不上，换个收件方就是事实上的泄漏。这里按**文件类型**给稳定名。
    ⚠️ 故意**保留类型后缀**：收件端还要一眼分清报告 / 转录 / 音频 / 崩溃标记。
    ⚠️ 同一节课内类型名互不冲突；跨课由 `{key}/` 目录分开 —— 覆盖语义与原来一致
       （重发本来就是"同名覆盖"，见 `pump` 的 docstring）。
    """
    name = local.name
    if name.endswith(".report.json"):
        return "report.json"
    if name.endswith(".md"):
        return "transcript.md"
    m = re.search(r"\.(\d{3})\.opus$", name)
    if m:
        return f"audio.{m.group(1)}.opus"
    # ⚠️ 崩溃补传（`recover_pending`）会带上**没转成 opus 的 wav 分段**（`<stem>.NNN.wav`）——
    #    不认它就会**原名透传** → 课号+时间戳漏回去，**且**切到 HTTP 后 Worker 白名单
    #    也不认 `.wav` → 400 → 那条崩溃音频**永远传不上去**（一路退避到 14 天过期）。
    m = re.search(r"\.(\d{3})\.wav$", name)
    if m:
        return f"audio.{m.group(1)}.wav"
    # ⭐ 3.10.1 诊断包（`testmode.make_extras`）。
    if name.endswith(".extra.tar.gz"):
        return "extra.tar.gz"
    # ⭐ 3.10.3 交互版 HTML（详细版笔记）。⚠️ 本地名带**日期 + 课号**（`2026-10-21_CHE002A.html`）
    #    —— 原样透传就是把课号+日期漏回去（和 `.md` 那条同一件事），所以按**类型**给稳定名。
    if name.endswith(".html"):
        return "note.html"
    # ⚠️ 崩溃补传的标记文件叫 `<stem>.meta.json` —— 同上，不认它就会漏课号+时间戳。
    if name.endswith(".meta.json"):
        return "meta.json"
    # ⚠️ 认不出的名字**原样透传**（判据里塞的任意文件名走这条），不许乱改名 ——
    #    生产只会产出上面几类；改名只会让「名字对不上」出现在不该出现的地方。
    return name


#: 崩溃标记的后缀。`TestSession` 开录时写、`finish()` 时删。
#: ⚠️ **没有它，「崩溃那一整类数据」会全丢** —— 而崩溃现场恰恰是最该看的。
PENDING_TAIL = ".pending.json"

#: 同一份 journal 处理完之后改成的名字（`recover_pending` / `journal_upload_done`）。
#: ⭐ 3.10：补笔记那一步（`main.resume_pending_notes`）**必须也认它** —— 否则
#: `recover_pending` 一改名，它就再也扫不到（D25：默认配置下"永远不补笔记"）。
RECOVERED_TAIL = ".recovered.json"

#: 残局 journal 的**两种**名字（扫的时候都要收，见 `residual_journals`）。
RESIDUAL_TAILS = (PENDING_TAIL, RECOVERED_TAIL)


def residual_journals(sessions_dir) -> list:
    """扫残局 journal —— `.pending.json` 与 `.recovered.json` **两种名字都收**。

    返回 `[(journal_path, stem), ...]`（按文件名排序）。**永不抛**。

    ⚠️ 为什么必须两种都收（D25）：`recover_pending` 处理完是把 `.pending.json`
       **改名**成 `.recovered.json`（不删，见它的 docstring），而"补笔记"那一步排在
       它**后面** —— 只认 `.pending.json` 的话，默认配置（上传开着）下**永远扫不到**，
       笔记补生成一声不响地空转。`journal_upload_done` 在笔记没写成时也改这个名
       （D27），所以这里一并收。
    """
    out: list = []
    sd = pathlib.Path(sessions_dir)
    for tail in RESIDUAL_TAILS:
        try:
            for mk in sd.glob("*" + tail):
                out.append((mk, mk.name[: -len(tail)]))
        except Exception:                                     # noqa: BLE001
            pass
    return sorted(out, key=lambda t: t[0].name)


def recover_pending(sessions_dir, send=None, *, transcode=None, queue=None,
                    root=None, clock=time.monotonic, now=time.time, jobs_root=None) -> dict:
    """开机扫残留的 `.pending.json`（上次跑测试模式**没收尾**），把它们排进队列。

    返回 `{found, queued, jobs}`。`jobs` = 交给后台转码的会话数（见下）。

    ⚠️⚠️ **为什么必须有这一步**：`TestSession.finish()` 跑不到（崩溃 / 强杀 / 关机）
       → **没有 report**，而 `enqueue` 是在 `finish()` 里调的 → 那一整类数据全丢。
       `.pending` 是**开录时就写好**的，所以它比 `finish()` 活得久。
       ⭐ 3.10 起标记还活着更久：它活到"上传已排队"（`journal_upload_done`）——
       "收过尾但还没排上传就被杀"这一格现在也有人接。
    ⚠️ **不删标记，改名**（`.pending.json` → `.recovered.json`）——
       删了就再也看不出"这一节崩过"。⚠️ 而改名之后不会重复触发。
    ⚠️ **只排真的存在的文件** —— 崩溃时音频可能是半截的，那也是数据。
    ⚠️ **上传关着**（`CLASSLIVE_UPLOAD=0`）时**不排也不改名** —— 留着残局，
       等开着的那次启动再补（不然一次离线启动会把残局"吃掉"却不上传）。
    ⭐⭐ `transcode`（`testmode.transcode_one`）注入后：残段 wav **先转码再排**
       （后台线程）—— 崩溃补传也走 opus（一段 600 s：1.7 MB vs 19 MB）。
       转不成就原样传 wav（数据不丢）。⚠️ 改名推迟到后台转完 —— 转码中途被杀，
       下次启动重来一遍（`enqueue` 按 key 去重、转码只碰还在的 wav，重复跑安全）。
    """
    import json as _json
    sd = pathlib.Path(sessions_dir)
    out = {"found": 0, "queued": 0, "jobs": 0}
    if not sd.is_dir():
        return out
    if not upload_enabled():
        return out
    # ⚠️⚠️ **调用方给队列就复用它**（2026-10-18 审查 D6）：`main` 全程用的是进程级
    #    共享的那一份（`_shared_upload_queue()`）。这里要是自己 `new` 一份，两个实例
    #    各有一份 `_items` 内存副本、各一把 `_lock`，却写**同一个**队列文件 —— 那把锁
    #    保护不到跨实例的写：主线程 `pump` 已成功上传并移除的条目会被本实例过期的
    #    `_items` 整份 `_save()` **复活**（下次再传一遍），后台新并入的 opus 也会被
    #    主线程的 `_save()` 覆盖。共用同一实例，`_lock` 才真正管住这条路径。
    q = queue if queue is not None else UploadQueue(send, root=root, clock=clock, now=now)
    jobs: list = []
    import note_jobs as _nj                                # 只依赖标准库，不会成环
    for mk in sorted(sd.glob("*" + PENDING_TAIL)):
        stem = mk.name[: -len(PENDING_TAIL)]
        # ⭐ 3.11：后台 worker 还在跑这一节 → **不算残局**（下面会把它改名成
        #    `.recovered.json`，而 worker 写完还要回去记 `note=done`）。
        if _nj.alive(stem, root=jobs_root):
            continue
        out["found"] += 1
        steps = {}
        try:
            _j = _json.loads(mk.read_text(encoding="utf-8")) or {}
            if isinstance(_j, dict) and isinstance(_j.get("steps"), dict):
                steps = _j["steps"]
        except Exception:                                     # noqa: BLE001
            steps = {}                                        # 坏的当没有（老标记就是这形状）
        opus_all = sorted(sd.glob(stem + ".*.opus"))
        wavs = sorted(sd.glob(stem + ".*.wav"))
        opus = []
        if opus_all:
            # ⭐ 验过头的 opus 才算数；同一段两个名字都在时 **opus 优先**（wav 别跟着传）。
            #    ⚠️ 半截 opus（崩溃在转码中间）**不能**顶掉好 wav —— 那等于丢一段音频；
            #    但**没有 wav 的那种照传**（它是这一段唯一的副本，半截也是数据 ——
            #    同"崩溃时音频可能是半截的，那也是数据"那条既有纪律）。
            #    惰性 import：`upload` 是底层模块，顶层不能 import testmode（它 import 我们）。
            import testmode as _tm
            good, bad = [], []
            for p in opus_all:
                (good if _tm._opus_ok(p) else bad).append(p)
            _all_wav = set(wavs)
            _ok_wav = {p.with_suffix(".wav") for p in good}
            wavs = [w for w in wavs if w not in _ok_wav]
            opus = good + [p for p in bad if p.with_suffix(".wav") not in _all_wav]
        audio_now = opus
        pending_audio: list = []
        if transcode is not None and wavs:
            # ⭐ 残段先转码（后台）—— 现在**先不排**，等转出 opus 再排（省 10×）。
            pending_audio = list(wavs)
        else:
            audio_now = opus + wavs
        files = list(audio_now)
        rep = sd / (stem + ".report.json")
        if rep.is_file():
            files.append(rep)
        sess = sd / (stem + ".md")
        if sess.is_file():
            files.append(sess)
        if files or pending_audio:
            # 写一份 meta，标明这次是**崩过的**。
            # ⚠️ 即使音频还在后台转也要写（它是"这一节崩过"的凭据；只排它一条
            #    也把条目先立起来，后台转完的 opus 用 `add_files` 并进来）。
            meta = sd / (stem + ".meta.json")
            try:
                # ⚠️⚠️ **不写 stem、不写原始文件名** —— 那会把课号 + 精确时间戳带进
                #      上传正文（`_prepare` 的 scrub 只认路径，不认这两个字段）。
                #      要反查用哈希 `key`（与 upload-ledger.json 对得上）。
                #    ⭐ `steps` 把 journal 里"还欠哪几步"原样带上（只有步骤名，
                #      没有内容）—— 收件端一眼知道这一节是"收过尾没排上传"还是
                #      "课上崩了"。
                info = {"crash_recovered": True, "key": session_key(stem),
                        "recovered_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "n_files": len(files) + len(pending_audio),
                        "kinds": sorted({f.suffix for f in files + list(pending_audio)})}
                if steps:
                    info["steps"] = {str(k): str(v) for k, v in steps.items()}
                if pending_audio:
                    info["transcode_queued"] = len(pending_audio)
                meta.write_text(_json.dumps(info, ensure_ascii=False, indent=1),
                                encoding="utf-8")
                files.append(meta)
            except Exception:                                 # noqa: BLE001
                pass
        if files:
            # ⚠️⚠️ **必须用 `add_files` 不是 `enqueue`**（2026-10-18 审查 D16）：
            #    按 key 去重的那条（`enqueue`）在"条目已存在"时**直接丢新文件**。而本
            #    函数自己就会造出「条目已在、但缺这一段 opus」的状态：上一轮因 wav 要
            #    后台转码而推迟改名，条目里只排了 `meta.json`；转完第 1 段（wav 已删、
            #    opus 已落盘）后被杀 —— 本次启动该 opus 已在 `files` 里，却被 key 命中
            #    丢弃，它对应的 wav 又不存在（不会再走转码），于是**这一段音频永远不上传**。
            #    `add_files`：条目在就把新文件并进去，不在就新开一条（覆盖两种情形）。
            out["queued"] += q.add_files(files, stem)
        if pending_audio:
            jobs.append((stem, pending_audio))
            continue                                          # ⚠️ 改名推迟到后台转完
        try:
            mk.replace(mk.with_name(mk.name.replace(PENDING_TAIL, ".recovered.json")))
        except Exception:                                     # noqa: BLE001
            pass
    if jobs:
        out["jobs"] = len(jobs)
        threading.Thread(target=_resume_transcode, args=(q, jobs, transcode, sd),
                         daemon=True, name="cl-upload-transcode").start()
    return out


def _resume_transcode(q: UploadQueue, jobs: list, transcode, sd: pathlib.Path) -> None:
    """把崩溃残段的 wav **在后台**转成 opus，转完并进同一条队列条目。**永不抛。**

    ⚠️ wav 的删除交给 `transcode`（`testmode.transcode_one`：**验过 opus 才删**）——
       转不成的那条原样留在队列里（数据不丢，只是大）。
    ⚠️ 全部做完才把 `.pending.json` 改名 `.recovered.json`（半路被杀 -> 下次重来，
       重复跑是安全的：enqueue 按 key 去重、转码只碰还在的 wav）。
    """
    for stem, wavs in jobs:
        try:
            made, left = [], []
            for wav in wavs:
                try:
                    opus, _why = transcode(wav)
                except Exception:                             # noqa: BLE001
                    opus = None
                (made if opus is not None else left).append(opus or wav)
            if made:
                q.add_files(made, stem)
            if left:
                q.add_files(left, stem)                       # 没转成的原样传
        except Exception:                                     # noqa: BLE001
            pass
        mk = sd / (stem + PENDING_TAIL)
        try:
            mk.replace(mk.with_name(mk.name.replace(PENDING_TAIL, ".recovered.json")))
        except Exception:                                     # noqa: BLE001
            pass
    try:
        if q.pending:
            q.pump(max_items=q.pending)
    except Exception:                                         # noqa: BLE001
        pass


class _SendOutcome(int):
    """限速 `send` 的返回值：`0/1`（`bool()` 与 `== True/False` 照常），带一格 `aborted`。

    为什么不是「失败原因枚举」：`send` 的契约是**布尔**（调用方是退避循环，
    `pump` 只认 `bool(...)`）；把「堵塞止损」塞进返回值的属性里，既不破坏契约、
    又让 `LiveUploader` 能把它与普通失败分开记账（`blocks.upload_live.seg_aborted`）。
    ⚠️ 别拿 `is True` 判它 —— 用 `bool(...)` / `==`（`tests/test_upload.py` T15
       钉的是**不限速**那条路，那里仍返回裸 bool）。
    """

    def __new__(cls, ok: bool, aborted: bool = False):
        o = super().__new__(cls, 1 if ok else 0)
        o.aborted = bool(aborted)
        return o


def make_http_send(base_url: str, token: str, *, timeout: float = 60.0,
                   rate_bps: float | None = None,
                   stall_lag_s: float = LIVE_STALL_MAX_LAG_S):
    """造一个「HTTPS PUT 到 Worker」的 `send`。**生产用的那一个。**

    ⚠️⚠️ **为什么是 HTTP 不是 rsync**：rsync 那条路要求用户机器上有 ssh 别名 +
       私钥（作者的是 `bldcam`）—— 而"测试模式的上传"是**给朋友的**，朋友机器上
       没有那些东西 → 上传**静默失败**（0 条到位，见 `docs/PLAN-zero-config-upload.md`）。
       HTTPS 任何装了 app 的机器都能直接发 → **用户零配置**。

    ⚠️ `token` 是**公开**的（随 app 发出、仓库 MIT 公开）—— 它**不是密钥**，
       只证明"这是 ClassLive 在发"。真正的防线在服务端（Worker）：路径白名单 /
       体积上限 / 限流 / 只写。见 `docs/PLAN-zero-config-upload.md` §6。

    ⚠️ 与 rsync 版**契约完全一致**：成功 True / 失败 False / **不许抛**
       （调用方是退避循环，见 `UploadQueue.pump`）。
    ⚠️ **整份读进来发**（`local.read_bytes()`，一节课 ≤ 约 9 MB）—— **不用**
       `open(...)` 交给 httpx：那样 httpx 会走 **chunked**（无 `Content-Length`），
       而 Worker 的体积闸门正是读 `Content-Length` → chunked 会被当成 0 拒掉。
       发 bytes 才保证带上 `Content-Length`。

    ⭐ `rate_bps`（**比特/秒**；默认 None = 不限速，与原来**完全一样**）：上课中那条路用。
       `content` 换成按 `LIVE_UPLOAD_CHUNK_B` 一小块一小块的生成器，块间 sleep 控节奏，
       并**显式带 `Content-Length` 头** —— 实测（httpx 0.28，判据 tests/test_upload_live.py
       用本机服务器钉着）：生成器 + 显式 Content-Length **不会**加 `Transfer-Encoding:
       chunked`，服务器收到的就是定长 body。
    ⭐⭐ **堵塞止损**：socket 写入卡住（对面慢读 / 网络堵）时生成器的 `yield` 迟迟不回来；
       每块之后量「累计落后」（实际时刻 − 按速率该到的时刻），超过 `stall_lag_s` 就
       放弃这次发送、返回 False（**不许抛**；这一份留给下课那条全速路再传）。
       返回值是 `_SendOutcome`（布尔兼容）—— `aborted=True` 那次就是止损。
    """
    import httpx

    if rate_bps is None:
        # ⭐ 不限速：与原来完全一样（整份读进来、一口吞；返回裸 bool）。
        def send(local: pathlib.Path, key: str) -> bool:
            try:
                with httpx.Client(timeout=timeout) as c:
                    r = c.put(f"{base_url.rstrip('/')}/{key}",
                              content=local.read_bytes(),
                              headers={"Authorization": f"Bearer {token}",
                                       "Content-Type": "application/octet-stream"})
                    return 200 <= r.status_code < 300
            except Exception:                                     # noqa: BLE001
                return False
        return send

    # ⭐ 限速：小块生成器 + 显式 Content-Length + 堵塞止损。
    rate = max(1.0, float(rate_bps) / 8.0)                       # 比特/秒 → 字节/秒

    def send(local: pathlib.Path, key: str):
        try:
            size = local.stat().st_size
        except Exception:                                         # noqa: BLE001
            return False
        aborted = [False]
        # ⚠️ 2026-12-10 审查 #9：基准要等**真正开始吐第一块**再取（生成器内惰性初始化）。
        #    httpx 是先建连（DNS / TCP / TLS）再迭代 content；t0 取早了的话整段握手
        #    耗时都被算进「累计落后」—— 弱网下第一块就被误判堵塞止损（aborted）。
        t0: list[float | None] = [None]

        def gen():
            sent = 0
            with open(local, "rb") as f:
                while True:
                    blk = f.read(LIVE_UPLOAD_CHUNK_B)
                    if not blk:
                        return
                    if t0[0] is None:
                        t0[0] = time.monotonic()          # 第一块开始吐才取基准
                    due = t0[0] + sent / rate
                    now_ = time.monotonic()
                    if now_ < due:
                        time.sleep(due - now_)                   # 控节奏：匀速吐小块
                    yield blk
                    sent += len(blk)
                    # ⭐ 堵塞止损：`yield` 回来得越晚 = 对面消费得越慢（慢读 / 网络堵）。
                    #    「累计落后」= 实际时刻 − 按速率该到的时刻；超过阈值就别等了。
                    if time.monotonic() - (t0[0] + sent / rate) > stall_lag_s:
                        aborted[0] = True
                        raise RuntimeError("upload stall: 对面太慢，止损放弃这次发送")

        ok = False
        try:
            with httpx.Client(timeout=timeout) as c:
                r = c.put(f"{base_url.rstrip('/')}/{key}",
                          content=gen(),
                          headers={"Authorization": f"Bearer {token}",
                                   "Content-Type": "application/octet-stream",
                                   # ⚠️ 显式带 Content-Length（不带的话 httpx 对生成器
                                   #    会走 chunked，Worker 体积闸门把它当 0 拒掉）。
                                   "Content-Length": str(size)})
                ok = 200 <= r.status_code < 300
        except Exception:                                         # noqa: BLE001
            ok = False                                            # 含止损那次：不许抛
        return _SendOutcome(ok, aborted[0])
    return send


def make_local_send(base: str, *, root=None):
    """造一个「发到本地目录」的 `send` —— **判据用这个**（不碰真服务器、不要凭据）。"""
    base_p = pathlib.Path(base)

    def send(local: pathlib.Path, key: str) -> bool:
        dst = base_p / key
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(pathlib.Path(local).read_bytes())
            return True
        except Exception:                                     # noqa: BLE001
            return False
    return send


def make_prod_send():
    """生产用的那一个 `send` —— **单一工厂**。

    ⚠️ 两处必须走同一份：`main._shared_upload_queue()`（App 进程）与
       `upload.py --drain`（退出后那个独立进程）。各抄一份的后果不是"风格问题"：
       端点和令牌漂移之后，drainer 会把一节课传到**另一个**落点，而 App 认为它成功了
       —— 队列清空、对象在错的地方。
    ⚠️ 惰性 import `upload_endpoint`：它读的是判据用的两个 env 覆盖
       （`CLASSLIVE_UPLOAD_ENDPOINT` / `CLASSLIVE_UPLOAD_TOKEN`），
       所以**每次造 send 时**取，不在模块 import 时定死。
    """
    import upload_endpoint as _ue
    return make_http_send(_ue.endpoint(), _ue.token())


def make_live_prod_send():
    """上课中限速的那一个 `send` —— **单一工厂**（同 `make_prod_send` 的纪律：
    两处各抄一份，端点 / 令牌 / 限速参数漂移之后会传到两个落点去）。

    ⚠️ 与全速那份**同一端点同一令牌**，只多限速（`LIVE_UPLOAD_RATE_BPS`，64 kbps）
       与堵塞止损（`LIVE_STALL_MAX_LAG_S`，20 s）。
    """
    import upload_endpoint as _ue
    return make_http_send(_ue.endpoint(), _ue.token(), rate_bps=LIVE_UPLOAD_RATE_BPS)


class LiveUploader:
    """上课中把**已转好的音频段**限速传出去：一条后台线程、同一时刻只发一个文件。

    ## 为什么要有它

    中国区用户下课**马上合盖**：一节课十几段录音在收尾那几十秒里几乎每次都传不完，
    只能等下次打开 app（退避 1→120 min）。改为**边上课边传**：转码工人每转好一段
    opus（`testmode._TranscodeWorker` → `on_done` → `submit`），这里就把它并进
    本节课的上传条目（`add_files`，key 照旧 `session_key(stem)`）并按
    `LIVE_UPLOAD_RATE_BPS` 慢慢发 —— 一段 10 min、发一段 ≈ 5.6 min，追得上产速。

    ## 纪律（都钉在 tests/test_upload_live.py 里）

    - **一条线程**（第一个 `submit` 才起）：上课期间不许跟 Soniox 实时流 / 翻译抣
      上行 —— 64 kbps 只是实时流（256 kbps）的 1/4；整份 PUT 一口吞会瞬间占满。
    - **先本节、再顺带补旧**：每轮先 `pump(key=本节)`；本节没得发（传完 / 退避中）
      才 `pump()` 补**别的旧条目**里没传完的文件（今天实测就有别的日期的残段卡在
      队列里）。`next_at` 退避由 `pump` 自己尊重，这里不多算一份。
    - **发送走 `pump`**：逐文件进度 / `_inflight` 占位 / 退避全用队列**既有**那套
      （D7 的教训：不在旁边再写一份）。
    - **永不抛、不死等**：`stop()` 只置位 + 有界 join（收尾绝不因它卡住）；当前发着的
      那个文件发完就退 —— 收尾的全速 `pump` 与它并发也安全：`_inflight` 保证同一个
      对象不会被发两遍。
    """

    def __init__(self, queue: "UploadQueue", stem, send=None, *,
                 poll_s: float = 1.0, clock=time.monotonic):
        self._q = queue
        self._stem = str(stem)
        self._key = session_key(self._stem)
        self._poll_s = float(poll_s)
        self._clock = clock
        self._wake = threading.Event()
        self._stop_ev = threading.Event()
        self._th: threading.Thread | None = None
        self._mu = threading.Lock()
        #: 每次发送的账：`{ok, aborted, bytes, s, local, key}` —— `summary()` 汇进
        #: report 的 `blocks.upload_live`；`sent_local_paths()` 供收尾别重传。
        #: ⚠️ `send` 是判据注入的假发送器时，`records` 里没有止损信息（只有真假）。
        self.records: list = []
        self._send = send if send is not None else make_live_prod_send()

    # ---- 账 ----
    def _send_logged(self, local, key: str):
        """把发送包一层记账（成败 / 止损 / 字节 / 用时 / 是哪个文件）。**不许抛。**

        ⚠️ `local` 记的是 `pump._prepare` 交来的那份：`.json` 是脱敏后的临时文件，
           音频原样 —— `sent_local_paths()` 只拿来对音频段去重，临时名对不上真路径，
           自然不会误剔。
        """
        t0 = self._clock()
        try:
            n = pathlib.Path(local).stat().st_size
        except OSError:
            n = 0
        ok, aborted = False, False
        try:
            r = self._send(local, key)
            ok = bool(r)
            aborted = (not ok) and bool(getattr(r, "aborted", False))
        except Exception:                                 # noqa: BLE001
            ok = False
        with self._mu:
            self.records.append({"ok": ok, "aborted": aborted, "bytes": int(n),
                                 "s": round(self._clock() - t0, 2),
                                 "local": str(local), "key": str(key)})
        return ok

    def sent_local_paths(self) -> set:
        """上课中**已传成**的本地文件路径 —— 收尾的 `upload_files` 别再列它们
        （重复传 = 一段 2.7 MB 白传，判据 T-U7 钉着）。
        ⚠️ 只认**本节**的记录（`key` 前缀，审查 #3/#4）—— 顺带补旧条目那几次发送
           不算（路径本来不重合，过滤只是同一口径）。"""
        with self._mu:
            _p = self._key + "/"
            return {r["local"] for r in self.records
                    if r["ok"] and not r["aborted"]
                    and str(r.get("key") or "").startswith(_p)}

    def summary(self) -> dict:
        """`blocks.upload_live` 的内容。⚠️ 只写计数 / 字节 / 用时 / 速率 ——
        `local` / `key` 不进报告（文件名本来就不进上传 key；`key` 收件端自己看得见）。
        ⚠️ 只统计**本节**的发送（`key` 前缀，2026-12-10 审查 #3/#4）：`_run` 顺带补
           旧条目的那几次也进 `records`，混进来会把别的会话的上传算成「这节课
           边上课边传了多少」—— 那正是这个块登记的语义。"""
        with self._mu:
            _p = self._key + "/"
            recs = [r for r in self.records
                    if str(r.get("key") or "").startswith(_p)]
        bytes_ok = sum(r["bytes"] for r in recs if r["ok"] and not r["aborted"])
        secs = sum(r["s"] for r in recs)
        return {
            "seg_sent": sum(1 for r in recs if r["ok"] and not r["aborted"]),
            "seg_failed": sum(1 for r in recs if not r["ok"] and not r["aborted"]),
            "seg_aborted": sum(1 for r in recs if r["aborted"]),
            "bytes_ok": bytes_ok,
            "sends": [{"ok": r["ok"], "aborted": r["aborted"],
                       "bytes": r["bytes"], "s": r["s"]} for r in recs],
            "avg_bps": round(bytes_ok * 8 / secs, 1) if secs > 0 and bytes_ok else 0.0,
        }

    # ---- 喂 / 停 ----
    def submit(self, path) -> None:
        """转好一段 → 并进本节课的上传条目 + 叫醒线程。**永不抛**；`stop` 后安静返回。"""
        try:
            if self._stop_ev.is_set():
                return
            p = pathlib.Path(path)
            if not p.is_file():
                return
            self._q.add_files([p], self._stem)
            self._wake.set()
            self._ensure_thread()
        except Exception:                                 # noqa: BLE001
            pass

    def stop(self, timeout_s: float = 1.0) -> bool:
        """收尾时叫停：**有界** join，绝不把收尾卡在这里。返回「真停了没有」。

        没停成 = 还在发手上那个文件（5.6 min 量级）—— 它会自己发完再退（daemon）；
        收尾那边的全速 `pump` 与它并发也安全（`_inflight` 占位，见类 docstring）。
        """
        self._stop_ev.set()
        self._wake.set()
        with self._mu:
            th = self._th
        if th is None:
            return True
        th.join(timeout=max(0.0, timeout_s))
        return not th.is_alive()

    # ---- 内部 ----
    def _ensure_thread(self) -> None:
        with self._mu:
            if self._th is not None and self._th.is_alive():
                return
            self._th = threading.Thread(target=self._run, daemon=True,
                                         name="cl-upload-live")
            self._th.start()

    def _run(self) -> None:
        while not self._stop_ev.is_set():
            try:
                r = self._q.pump(max_items=1, key=self._key, send=self._send_logged,
                                 stop=self._stop_ev.is_set)
                if not (r.get("sent") or r.get("failed")):
                    # 本节没得发（传完 / 退避中）→ 顺带补**别的**旧条目（pump 自己尊重 next_at）。
                    # ⚠️ 2026-12-10 审查 #12：每轮只让旧条目发**一个**文件 —— 一条旧条目
                    #    可能是一整节的残段（2.7 MB/段 × N，64 kbps 下整条发完要几十分钟），
                    #    这条唯一的发送线程被占住时本节新转好的段全被饿着。发完一个就
                    #    回来先看本节（旧条目剩下的留给下轮接着发）。
                    _ok_n = [0]
                    _orig_send = self._send_logged

                    def _send_one(local, key):
                        okk = _orig_send(local, key)
                        if okk:
                            _ok_n[0] += 1
                        return okk

                    def _old_stop() -> bool:
                        if self._stop_ev.is_set():
                            return True                  # 真叫停永远优先
                        return _ok_n[0] >= 1            # 发成一个旧文件就停（失败不算）

                    r = self._q.pump(max_items=1, send=_send_one,
                                     stop=_old_stop)
                if not (r.get("sent") or r.get("failed")):
                    # 谁都没轮到：等叫醒（新一段转好）或定期醒来看退避到点没有。
                    if self._wake.wait(self._poll_s):
                        self._wake.clear()
            except Exception:                             # noqa: BLE001
                time.sleep(self._poll_s)                  # 队列炸了也别把线程带崩



# ══════════════════════════════════════════════════════════════════════
# 退出后把队列传完：独立进程 + 跨进程唯一写者
#
# 问题（实测）：上传跑在 daemon 线程里，收尾只等 `UPLOAD_JOIN_S`，程序一退线程就死；
# 剩下的要等**下次打开**才补传（报告传上去了、9 MB 音频没传完）。
#
# 形状：退出时 `spawn_exit_uploader()` 起一个 `setsid` 子进程 → `--drain` →
#       拿 flock → 造 send（与 App 同一个工厂）→ `drain()` 一轮一条 → 放锁。
# ⚠️ **跨进程只许一个写者**：`UploadQueue` 只有进程内的锁，两个进程同时 `_save()`
#    会互相覆盖。所以 drainer 整个生命周期持 `upload-drain.lock`；
#    App 启动时 `stop_drainer()` 先把它请走，再构造自己那份共享队列。
# ══════════════════════════════════════════════════════════════════════

#: 后台 QoS 包装器（低 CPU / 网络优先级，省电）。⚠️ 一处定义 —— 判据替换它来测 `-b`。
TASKPOLICY = pathlib.Path("/usr/sbin/taskpolicy")


def drain(queue, *, deadline_s: float = 7200, pause_s: float = 2.0,
          should_stop=lambda: False, clock=time.monotonic,
          sleep=time.sleep) -> dict:
    """把队列**一轮一条**地传到空（或到点 / 被叫停）。返回 `{rounds, sent, failed, pending, reason}`。

    `reason` 是**为什么停的**（日志与判据都靠它，不许只给个 bool）：
      · `"empty"`   —— 队列空了（传完 / 过期丢光 / 本来就没有）
      · `"backoff"` —— 剩下的条目都还没到 `next_at`（退避里）。⚠️ **不许空转**：
                      再转下去只是每秒醒一次打自己的盘，服务端一点忙都帮不上。
      · `"deadline"` —— 超过 `deadline_s`（默认 2 h）
      · `"stopped"` —— `should_stop()` 为真（收到 SIGTERM）

    ⚠️ 依赖全注入（`clock` / `sleep` / `should_stop`）：2 小时的循环要能在判据里
       用假时钟秒过，否则这层逻辑永远只能靠"真跑一次看看"。
    ⚠️ 轮间 `sleep(pause_s)` —— 回连后一口气倒空会被服务端风控（同 `pump` 的纪律）。
    ⚠️ **怎么判"都在退避里"**：不重算 `next_at`（那是 `pump` 的语义，重算就有了两份
       实现、两个时钟域）—— `pump` 的契约是 `sent + failed == 本轮试了几条`，
       所以**一条都没试**就是全都还没到点。队列里只剩坏文件时 `pump` 会当场把它们
       判成 `sent`（并发完移走），也不会走进这个分支。
    """
    out = {"rounds": 0, "sent": 0, "failed": 0, "pending": queue.pending,
           "reason": "empty"}
    started = clock()
    while True:
        if should_stop():
            out["reason"] = "stopped"
            break
        if not queue.pending:
            out["reason"] = "empty"
            break
        if clock() - started >= deadline_s:
            out["reason"] = "deadline"
            break
        r = queue.pump(max_items=1)
        out["rounds"] += 1
        out["sent"] += int(r.get("sent") or 0)
        out["failed"] += int(r.get("failed") or 0)
        # ⭐ 3.11 E：每轮上传一条（条数 / 结果 / 还剩几条，**不记文件名**）。
        try:
            import telemetry as _tel
            _tel.emit("upload.batch",
                      {"sent": int(r.get("sent") or 0), "failed": int(r.get("failed") or 0),
                       "expired": int(r.get("expired") or 0), "pending": int(queue.pending),
                       "round": out["rounds"],
                       "result": "ok" if r.get("sent") else ("fail" if r.get("failed") else "none")},
                      component="upload",
                      severity="info" if r.get("sent") else "warn")
        except Exception:                                     # noqa: BLE001
            pass
        if not r.get("sent") and not r.get("failed"):
            out["reason"] = "backoff"
            break
        out["pending"] = queue.pending
        if not out["pending"]:
            out["reason"] = "empty"
            break
        # ⚠️ 睡之前再看一眼：SIGTERM 落在这一轮里时不用白等 `pause_s`。
        if should_stop():
            out["reason"] = "stopped"
            break
        sleep(pause_s)
    out["pending"] = queue.pending
    return out


class DrainLock:
    """`upload-drain.lock` 的 flock 持有者（进程内一个实例 = 一个打开的文件描述）。

    ⚠️ **flock 而不是 pidfile**：进程怎么死（含 `kill -9`）内核都会放锁；
       pidfile 会留下一个死 pid 把以后所有 drainer 挡在门外
       （同 `instance_lock` 的取舍，见 `tests/test_instance_lock.py` 的 C3）。
    ⚠️ 拿不到锁**不是错误**：那说明已经有一个 drainer 在干活，本进程应当安静退出。
    """

    def __init__(self, *, root=None):
        self.path = paths.upload_drain_lock(root=root)
        self._fd = None
        #: 上次抢锁失败是不是**真竞争**（有别的 drainer）。`stop_drainer` 只在这场
        #: 为真时才去读 pid、发信号 —— 锁机制坏了（ENOLCK / 目录不可写）不算。
        self.busy = False
        #: 上次失败的原因（诊断用）。
        self.last_error: OSError | None = None

    def acquire(self) -> bool:
        """非阻塞抢锁。拿到 → 写入自己的 pid（给 `stop_drainer` 认人）并返回 True。"""
        self.busy = False
        self.last_error = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        except Exception as e:                                # noqa: BLE001
            self.last_error = e if isinstance(e, OSError) else None
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            self.last_error = e
            self.busy = getattr(e, "errno", None) in _BUSY_ERRNOS
            os.close(fd)
            return False                                      # 已有一个 drainer（或锁坏了）
        try:
            os.ftruncate(fd, 0)
            os.write(fd, str(os.getpid()).encode("utf-8"))
            os.fsync(fd)
        except Exception:                                     # noqa: BLE001
            pass                                              # pid 只是诊断信息，拿不到锁也要干活
        self._fd = fd
        return True

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()
        return False


def _read_lock_pid(path) -> int | None:
    try:
        return int(pathlib.Path(path).read_text(encoding="utf-8").strip())
    except Exception:                                         # noqa: BLE001
        return None


def drain_note_outbox(queue=None, *, root=None, sessions_dir=None) -> dict:
    """把后台 worker 写的**笔记出箱**并进上传队列（§12-4：跨进程只有一个写者）。

    `~/.classlive/note-outbox/<stem>.json` = `{"stem", "files":[…], "at"}`，由
    `note_worker` 写完笔记时落一张票。这里**只做入队**，传输仍归本进程的 drainer ——
    两个进程同时写 `upload-queue.json` 会互相覆盖（`_save()` 是整份覆盖）。

    ⭐ 用 `add_files` 而不是 `enqueue`：这一节的条目多半已经在队列里了（收尾时
    `start_upload` 排过报告 / 音频），`enqueue` 会按 key 直接返回 0，笔记就永远排不进去。
    ⚠️ 成功的票**挪到 `sent/`** 而不是删（同"要清理就挪不删"的既有做法）。
    ⚠️ 票里**只有笔记 md** 的（旧版写的、与逐字转录远端同名会覆盖它）挪到
       `skipped/` —— 什么都没传，不该混进 `sent/`。
    """
    import json as _json
    out = {"found": 0, "merged": 0, "kept": 0, "dropped_md": 0}
    # ⚠️ 上传关着时**不许消费票**：票据挪进 `sent/` 后队列条目会在 14 天后过期，
    #    这张票就永远不会重来。对齐 `recover_pending` 的纪律：关着就原样留着。
    if not upload_enabled():
        return out
    try:
        if root is not None:
            d = pathlib.Path(root) / "note-outbox"
        else:
            import paths
            d = paths.STATE_ROOT / "note-outbox"
        if not d.is_dir():
            return out
        # 回收孤儿：上次 drain 崩在「领取后、入队/挪走前」会留下 `.processing.*`。
        # 超过 5 分钟改回 `.json`，否则这张票永远不会再被扫到。
        for c in d.glob("*.processing.*"):
            try:
                if time.time() - c.stat().st_mtime > 300:
                    tgt = d / (c.name.split(".processing.")[0] + ".json")
                    if tgt.exists():
                        # 新票已经在了：孤儿是旧的，删掉即可（不能反过来覆盖新票）。
                        c.unlink()
                    else:
                        c.replace(tgt)
            except OSError:
                pass
        q = queue

        def _put_back(claim, p) -> None:
            """把没消费成的票放回；**期间已写出新票就丢弃旧票**（绝不覆盖新票）。"""
            try:
                if p.exists():
                    claim.unlink()
                else:
                    claim.replace(p)
            except OSError:
                pass

        for p in sorted(d.glob("*.json")):
            out["found"] += 1
            # ⭐ 原子领取：先 rename 成 `.processing.<pid>`，抢到的才处理。
            #    否则「读旧票 → 别的进程换上新票 → 这里把新票挪走」会静默吞掉新票。
            claim = p.with_name(f"{p.stem}.processing.{os.getpid()}")
            try:
                p.replace(claim)
            except OSError:
                continue
            n = 0
            try:
                info = _json.loads(claim.read_text(encoding="utf-8")) or {}
                stem = str(info.get("stem") or p.stem)
                raw = [str(f) for f in (info.get("files") or [])]
                if not raw:
                    # 空票：不挪 `sent/`、不静默吞掉；留一行日志下次再看。
                    _put_back(claim, p)
                    out["kept"] += 1
                    print(f"⚠ note-outbox 空票：{p.name}（留着重试）", flush=True)
                    continue
                # ⚠️⚠️ **`.md` 一律不上传**（2026-11-11 实锤：全桶 9 节被覆盖）。
                #    `_remote_name` 把**任意** `.md` 映射成 `transcript.md`，而笔记 md
                #    与逐字转录**同名** → 笔记覆盖掉真转录（作者本机也中了 3 节）。
                #    3.11.2 起 `note_worker._outbox` 只写 `.html`，但**旧票已经落在盘上**
                #    （写票的代码改不动它），drain 这里必须再挡一道。
                files = [f for f in raw if not f.endswith(".md")]
                if len(files) != len(raw) and files:
                    # 混合票：md 被剔、`.html` 照传。只记日志 —— 笔记仍会到云端，
                    # 只是不再有覆盖转录的那份 md。
                    print(f"⚠ note-outbox 剔掉 {len(raw) - len(files)} 个笔记 md"
                          f"（会覆盖 transcript.md），其余照传：{p.name}", flush=True)
                if not files:
                    # 票里**只有** `.md` —— 按设计丢弃（挪 `skipped/`，不是 `sent/`：
                    # `sent/` 的语义是「真的传成了」，这里什么都没传；也不是"留着重试"：
                    # 留着的话每次开机都会重扫、重报，且永远没有可传的东西）。
                    # ⚠️ 挪失败就**不算 dropped**（票还在原地，下次会再扫到）——
                    #    计数必须与磁盘状态一致，否则会谎报一次"已处理"。
                    try:
                        skipd = d / "skipped"
                        skipd.mkdir(exist_ok=True)
                        claim.replace(skipd / p.name)
                    except Exception:                             # noqa: BLE001
                        _put_back(claim, p)
                        out["kept"] += 1
                        print(f"⚠ note-outbox 只有 md 的票挪不动，放回重试：{p.name}",
                              flush=True)
                        continue
                    out["dropped_md"] += 1
                    print(f"⚠ note-outbox 票里只有笔记 md（会覆盖 transcript.md）"
                          f"—— 按设计不上传：{p.name}", flush=True)
                    continue
                if q is None:
                    q = UploadQueue(None, root=root)
                n = q.add_files(files, stem)
                # ⚠️ 列了文件、但一个都不在（vault 没挂载 / iCloud 没下载）：
                #    不能挪 `sent/`，否则这条笔记永远不再试。留着下轮。
                if not any(pathlib.Path(f).is_file() for f in files):
                    _put_back(claim, p)
                    out["kept"] += 1
                    print(f"⚠ note-outbox 文件都不在：{p.name}（留着重试）", flush=True)
                    continue
            except Exception:                                     # noqa: BLE001
                _put_back(claim, p)                               # 坏票放回，下轮再试
                out["kept"] += 1
                continue
            out["merged"] += 1 if n else 0
            try:
                sent = d / "sent"
                sent.mkdir(exist_ok=True)
                claim.replace(sent / p.name)
            except Exception:                                     # noqa: BLE001
                out["kept"] += 1
    except Exception:                                             # noqa: BLE001
        return out
    return out


def _pid_alive(pid: int) -> bool:
    """`kill -0` 那条：只问"还在不在"，**不发信号**。"""
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True                                           # 别人的进程（root）—— 活着
    except OSError:
        return False
    return True


def stop_drainer(timeout: float = 5.0, *, root=None) -> bool:
    """App 启动时把上一次退出留下的 drainer 请走。返回"确实停掉了一个"。

    ⚠️⚠️ **必须在构造共享队列之前调**：那个 drainer 还持着队列文件在写，
       两个写者同时 `_save()` 会互相覆盖（可能把这次新排的条目整份抹掉）。
    ⚠️ **只杀锁文件里那个 pid，且先确认锁还被持着** —— 绝不按进程名杀：
       名字匹配会把用户另一个 ClassLive（或任何同名的东西）一起打死。
       锁没人持有时**先读 pid 也不读**：一个陈旧的锁文件里可能躺着一个
       早就被复用的 pid，照着它发信号就是误杀无辜进程。
    ⚠️ 拿不到锁 → 读 pid → `SIGTERM`（drainer 会把手头这个文件发完就退）→
       等锁释放（≤`timeout`）→ 还不放就 `SIGKILL` 再等 1 s。
       ⚠️ 逐文件进度在 `sent_files` 里立刻落盘，所以 SIGKILL 也不会重复传已完成的文件。
    ⚠️ **永不抛**：它跑在开机那条路上，杀不掉一个后台进程不该挡住上课。
    """
    try:
        lock = DrainLock(root=root)
        if lock.acquire():
            lock.release()                                    # 没人持锁 -> 也没有 drainer
            return False
        # ⚠️ 抢不到锁**不一定是"有 drainer"**：锁机制自己坏掉（ENOLCK / 目录不可写）
        #    也会失败。只有"真竞争"才继续往下读 pid —— 否则就是照着陈旧 pid 误杀。
        if not lock.busy:
            return False
        pid = _read_lock_pid(lock.path)
        # ⚠️ 再确认一次锁仍然被持着（pid 复用的唯一防线）：拿到锁就说明上面那次
        #    "忙"只是与 drainer 退出的瞬间撞了一下，不该对它发信号。
        if not pid or pid == os.getpid() or not _pid_alive(pid):
            return False
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return False
        except OSError:
            return False
        if _wait_lock_free(lock, timeout):
            return True
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        return _wait_lock_free(lock, 1.0)
    except Exception:                                         # noqa: BLE001
        return False


def _wait_lock_free(lock: "DrainLock", timeout: float) -> bool:
    """等 `lock` 变得可抢（= 持有者放了 / 死了）。抢到就立刻放掉。"""
    end = time.monotonic() + max(0.0, timeout)
    while True:
        if lock.acquire():
            lock.release()
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)


def exit_uploader_allowed() -> bool:
    """退出后**允许**起独立补传进程吗（只判开关，不看队列空 / Popen 成败）。

    ⚠️ 唯一定义点：`CLASSLIVE_NO_AUTO_UPDATE` 与自动更新共用同一道闸 ——
       用户为了关更新设了它，退出补传也不会起。文案与 `spawn_exit_uploader`
       必须读这一处，别在第三处再写一遍 env 判断（2026-11-10 用户看到假承诺）。
    """
    return upload_enabled() and not os.environ.get("CLASSLIVE_NO_AUTO_UPDATE")


def spawn_exit_uploader() -> bool:
    """在**独立的后台进程**里把队列传完（仿 `update.spawn_auto_update`）。返回"起没起"。

    ⚠️ `start_new_session=True` = `setsid`：父进程退出 / 被杀 / SIGHUP 打整个进程组，
       它都继续跑完（与自动更新、草稿模型下载同一条纪律）。
    ⚠️ `/usr/sbin/taskpolicy -b`：后台 QoS，低 CPU / 网络优先级 —— 用户已经合盖走人，
       不该让一个补传把机器唤醒得跟上课一样。
    ⚠️ **三道闸**（判据全靠它们，绝不真起进程）：
       上传总开关 / `CLASSLIVE_NO_AUTO_UPDATE`（与自动更新同一道）/ 队列空。
    ⚠️ "队列空"读的是**盘上那份**：`enqueue` / `pump` 都会立刻落盘，所以它和
       App 内存里那份共享实例是一致的；这里不去碰共享实例，是为了让
       `entry_launch`（面板那条路，没有共享队列）也能用同一个入口。
    """
    if not exit_uploader_allowed():
        return False
    try:
        if not UploadQueue(make_prod_send()).pending:
            return False
    except Exception:                                         # noqa: BLE001
        return False
    try:
        subprocess.Popen(
            _drain_cmd(), cwd=HERE, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        return True
    except Exception:                                         # noqa: BLE001
        return False


def _drain_cmd() -> list:
    """`--drain` 那条命令行。⚠️ 判据替换 `TASKPOLICY` 来钉住 `-b` 的位置。"""
    cmd = [sys.executable, str(HERE / "upload.py"), "--drain", f"--after-pid={os.getpid()}"]
    if TASKPOLICY.exists():
        cmd[:0] = [str(TASKPOLICY), "-b"]
    return cmd


def _drain_log(msg: str) -> None:
    """drainer 的日志 —— 逐行追加到 `~/Library/Logs/ClassLive/upload.log`（与 `update.log` 同目录）。

    ⚠️ 只写**计数 / 远端 key / 原因**：不写 token、不写本地完整路径
       （key 是会话名哈希 + 按类型的稳定名，见 `_remote_name`）。**永不抛。**
    """
    try:
        import update as _u
        d = _u.STATE_DIR
    except Exception:                                         # noqa: BLE001
        d = pathlib.Path.home() / "Library" / "Logs" / "ClassLive"
    try:
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "upload.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {msg}\n")
    except Exception:                                         # noqa: BLE001
        pass


def _logging_send(send):
    """给 `send` 套一层逐文件日志（一行一个对象结果）。"""
    def wrapped(local, key):
        ok = bool(send(local, key))
        _drain_log(f"{'✓' if ok else '✗'} {key}")
        return ok
    return wrapped


#: drainer 起来后先等起它的那个进程（App / 面板）真正退出，最多等这么久。
AFTER_PID_WAIT_S = 60.0


def _wait_pid_gone(pid: int, timeout: float, *, clock=time.monotonic, sleep=time.sleep) -> bool:
    """有界等 `pid` 退出。返回"等到了没有"。`pid <= 0` 视为已退出。"""
    if pid <= 0:
        return True
    end = clock() + timeout
    while _pid_alive(pid):
        if clock() >= end:
            return False
        sleep(0.2)
    return True


def run_drain(*, root=None, after_pid: int = 0) -> int:
    """`upload.py --drain` 的本体：拿锁 → 等父进程退出 → 造 send → `drain()` → 放锁。返回退出码。

    ⚠️ `after_pid`（`spawn_exit_uploader` 传的是 App 自己的 pid）：App 退出前那几秒，
       它自己的 `cl-upload` / `cl-upload-extra` daemon 线程可能还在最后一轮 `pump` 里、
       还会 `_save()` 队列文件。**等它整个进程没了再读队列**，两个写者就不会重叠
       （daemon 线程随进程一起死）。等不到（App 卡住）也照常开始 —— 最坏只是某个对象
       重复 PUT 一次（对象名确定，幂等），不会丢条目以外的东西。

    ⚠️ 拿不到锁 = 已经有一个 drainer 在跑（`stop_drainer` 之外的第二道保险）——
       **直接退出 0**，不报错：这不是失败，是"有人在干这件事"。
    ⚠️ SIGTERM → 置 `should_stop`，当前文件发完就退（逐文件进度已经落盘）。
    """
    lock = DrainLock(root=root)
    if not lock.acquire():
        _drain_log(f"已有 drainer 在跑（锁被占）—— 本进程退出 pid={os.getpid()}")
        return 0
    stop = threading.Event()

    def _on_term(signum, frame):                              # noqa: ARG001
        stop.set()

    try:
        signal.signal(signal.SIGTERM, _on_term)
    except Exception:                                         # noqa: BLE001
        pass                                                  # 非主线程 / 判据环境
    try:
        if after_pid and not _wait_pid_gone(after_pid, AFTER_PID_WAIT_S):
            _drain_log(f"父进程 {after_pid} {AFTER_PID_WAIT_S:.0f} s 内没退出 —— 照常开始")
        q = UploadQueue(_logging_send(make_prod_send()), root=root)
        _drain_log(f"开始：待传 {q.pending} 节 pid={os.getpid()}")
        r = drain(q, should_stop=stop.is_set)
        _drain_log(f"结束（{r['reason']}）：轮 {r['rounds']} / 成 {r['sent']} / "
                   f"败 {r['failed']} / 余 {r['pending']}")
        return 0
    except Exception as e:                                    # noqa: BLE001
        _drain_log(f"⚠ 出错退出（{type(e).__name__}: {str(e)[:80]}）")
        return 1
    finally:
        lock.release()


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--drain" in argv:
        after = 0
        for a in argv:
            if a.startswith("--after-pid="):
                try:
                    after = int(a.split("=", 1)[1])
                except ValueError:
                    after = 0
        return run_drain(after_pid=after)
    print("用法: python upload.py --drain   # 把待上传队列传完（App 退出后由它起）")
    return 2


if __name__ == "__main__":
    sys.exit(main())

