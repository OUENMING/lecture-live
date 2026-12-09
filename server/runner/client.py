# RunnerClient —— 跑者 ↔ Worker 的唯一 HTTP 出口（契约 §7，签名一字不差，W24 并行在用）。
# 管什么：claim / heartbeat / complete / lines / live / put_summary / context 七条 runner 路由（契约 §3）。
# 异常映射：heartbeat 404/409/410 → LeaseLost；lines 404/410 → SessionGone；
#   其余 4xx → WorkerError（不重试）；5xx 与网络错误重试 2 次（退避 1 s、3 s）。
#   context 例外：它只是笔记的加分项，**任何失败都回 None 不抛**（调用方 fail-soft）。
# 为什么默认 httpx.request：一次性请求、无连接池常驻 —— runner 每 5 s 才醒一次，
#   池子的 keepalive 反而是负担；`http=` 参数留给测试注入假 request。
from __future__ import annotations

import json
import os
import socket
import time

import httpx


class LeaseLost(Exception):
    """租约丢了（heartbeat 404/409/410）：立刻停手、不许交回。"""


class SessionGone(Exception):
    """课不存在 / 已删（lines 404/410）：拉不到逐句，只能 fail。"""


class WorkerError(Exception):
    """Worker 回的 4xx（不重试）；`args[0]` 是 (status, code)。"""


#: 重试退避（秒）：5xx / 网络错 → 睡 1 s、3 s 再各试一次，共 3 次尝试。
_BACKOFF = (1.0, 3.0)

#: `lines()` 翻页安全上限：Worker 免费档一次调用最多 1000 子请求，一页 500 批 → 一节 25 万批才到顶。
#: 超过就是游标没前进 / 服务端行为错，报错而不是死循环。
_LINES_MAX_PAGES = 200
#: 分页上限报错的错码前缀（`WorkerError.args[0]` 的 code 位置）：调用方只记日志，不靠它分支。
_LINES_LIMIT_CODE = "lines_pagination_limit"


def _sleep(s: float) -> None:
    time.sleep(s)          # 测试 monkeypatch 这里，别真等


class RunnerClient:
    def __init__(self, base: str, token: str, *, timeout: float = 30.0, http=None):
        self._base = (base or "").rstrip("/")
        self._token = token
        self._timeout = timeout
        self._req = http or httpx.request
        # claim body 里要报「谁在领」（契约 §3）；名字不进构造签名 —— 测试/别的调用方
        # 可以直接改这个属性。
        self.name = os.environ.get("RUNNER_NAME") or socket.gethostname()

    # ---- 基础件 ----
    def _request(self, method: str, path: str, *, params=None, body=None, with_headers=False):
        """一个请求 → (status, bytes)；`with_headers=True` 时 → (status, bytes, headers)。
        5xx/网络错重试；4xx 原样回不重试。"""
        last: Exception | None = None
        for i in range(len(_BACKOFF) + 1):
            try:
                r = self._req(method, self._base + path, params=params, json=body,
                              headers={"Authorization": f"Bearer {self._token}"},
                              timeout=self._timeout)
                if r.status_code >= 500 and i < len(_BACKOFF):
                    last = WorkerError((r.status_code, r.text[:200]))
                    _sleep(_BACKOFF[i])
                    continue
                if with_headers:
                    return r.status_code, r.content, r.headers
                return r.status_code, r.content
            except httpx.HTTPError as e:        # 网络 / 超时（含 ConnectError）
                last = e
                if i < len(_BACKOFF):
                    _sleep(_BACKOFF[i])
                    continue
                raise
        raise last if last else RuntimeError("unreachable")

    def _json(self, method: str, path: str, *, params=None, body=None) -> dict:
        status, raw = self._request(method, path, params=params, body=body)
        if status >= 400:
            try:
                code = str(json.loads(raw).get("error") or "")
            except Exception:                    # noqa: BLE001
                code = ""
            raise WorkerError((status, code or f"http_{status}"))
        return json.loads(raw) if raw else {}

    # ---- 契约 §3 六条路由 ----
    def claim(self, kinds=("note",)) -> dict | None:
        status, raw = self._request(
            "POST", "/v1/runner/claim",
            body={"runner": self.name, "kinds": list(kinds)})
        if status == 204:
            return None
        if status >= 400:
            try:
                code = str(json.loads(raw).get("error") or "")
            except Exception:                    # noqa: BLE001
                code = ""
            raise WorkerError((status, code or f"http_{status}"))
        return json.loads(raw)

    def heartbeat(self, job: dict) -> str:
        status, raw = self._request(
            "POST", "/v1/runner/heartbeat",
            body={"job_id": job["job_id"], "attempt": job["attempt"],
                  "lease": job["lease"]})
        if status in (404, 409, 410):
            try:
                code = str(json.loads(raw).get("error") or "")
            except Exception:                    # noqa: BLE001
                code = ""
            raise LeaseLost(f"{status} {code or f'http_{status}'}: "
                            f"{job.get('job_id')}")
        if status >= 400:
            raise WorkerError((status, f"http_{status}"))
        return str(json.loads(raw).get("lease_until") or "")

    def complete_ok(self, job: dict, md: str, html: str, meta: dict) -> dict:
        return self._json("POST", "/v1/runner/complete",
                          body={"job_id": job["job_id"], "attempt": job["attempt"],
                                "lease": job["lease"], "ok": True,
                                "note": {"md": md, "html": html},
                                "meta": dict(meta or {})})

    def complete_fail(self, job: dict, reason: str) -> dict:
        return self._json("POST", "/v1/runner/complete",
                          body={"job_id": job["job_id"], "attempt": job["attempt"],
                                "lease": job["lease"], "ok": False,
                                "reason": str(reason)[:1000]})

    def lines(self, hash: str, session_id: str, after: int = 0) -> list:
        """拉逐句，**跟着 `X-Lines-Cursor` 翻页到底**，返回按 seq 升序的去重 list。

        2026-12-02 为什么翻页：Worker 免费档一次调用对 R2/DO 有 1000 子请求上限，一节课上千批对象
        一次拉完会炸（2026-12-01 那节就没笔记）。服务端每页 ≤500 个 get，还有下一页就回
        `X-Lines-Cursor`；不带这个头就是最后一页。跨页同一 seq 后到的页覆盖先到的
        （与原来「list 顺序后面的赢」一致）。调用方 note_job / summary_job 只看返回值，不用改。
        """
        rows: dict = {}
        cursor = None
        for page in range(_LINES_MAX_PAGES):
            params = {"hash": hash, "session_id": session_id, "after": int(after)}
            if cursor:
                params["cursor"] = cursor
            status, raw, headers = self._request(
                "GET", "/v1/runner/lines", params=params, with_headers=True)
            if status in (404, 410):
                raise SessionGone(f"{status} {hash}/{session_id}")
            if status >= 400:
                raise WorkerError((status, f"http_{status}"))
            text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
            for line in text.splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                rows[row["seq"]] = row      # 后页覆盖：与 list 顺序语义一致
            cursor = (headers.get("x-lines-cursor") or "").strip() if headers else ""
            if not cursor:
                break
        else:
            raise WorkerError((0, f"{_LINES_LIMIT_CODE}:{_LINES_MAX_PAGES}"))
        return [rows[k] for k in sorted(rows)]

    def live(self) -> list:
        return list(self._json("GET", "/v1/runner/live").get("sessions") or [])

    def context(self, hash: str, session_id: str) -> dict | None:
        """拉本课上下文（课名 / 个人+共享术语 / 课件文字，2026-12-08）。

        **失败返回 None、不抛**（网络 / 4xx / 5xx 重试完都算失败）：术语和课件只是
        笔记的加分项，拿不到就按老路径继续出笔记，不该为它拦任务。
        """
        try:
            status, raw = self._request("GET", "/v1/runner/context",
                                       params={"hash": hash, "session_id": session_id})
            if status >= 400:
                return None
            data = json.loads(raw) if raw else {}
            return data if isinstance(data, dict) else None
        except Exception:                             # noqa: BLE001
            return None

    def put_summary(self, hash: str, session_id: str, doc: dict) -> None:
        status, _ = self._request(
            "PUT", "/v1/runner/summary",
            params={"hash": hash, "session_id": session_id}, body=doc)
        if status >= 400:
            raise WorkerError((status, f"http_{status}"))
        return None

    def put_recap(self, hash: str, session_id: str, doc: dict) -> None:
        """交回本节回顾（契约 §3，2026-12-08）：≤ 64 KiB；404 / 410 / 超限抛 WorkerError
        （调用方只记日志不拦任务）。"""
        status, _ = self._request(
            "PUT", "/v1/runner/recap",
            params={"hash": hash, "session_id": session_id}, body=doc)
        if status >= 400:
            raise WorkerError((status, f"http_{status}"))
        return None

    def put_session_terms(self, hash: str, session_id: str, course: str,
                          terms: list) -> None:
        """交回本节笔记术语行里的全部词（契约 §3，2026-12-09）：course 允许空 / 未命名
        （并不并不由 Worker 决定），terms = [{en, zh?}] ≤ 60 条 / body ≤ 16 KiB。
        重试同 put_summary（5xx / 网络错退避重试）；最终失败抛 WorkerError ——
        调用方只记日志、绝不拦笔记完成（同 put_recap 的立场）。"""
        status, _ = self._request(
            "PUT", "/v1/runner/session-terms",
            params={"hash": hash, "session_id": session_id},
            body={"course": course, "terms": terms})
        if status >= 400:
            raise WorkerError((status, f"http_{status}"))
        return None
