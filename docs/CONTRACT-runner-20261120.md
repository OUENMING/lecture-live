# 网页版笔记 + 实时总结：runner 契约（2026-11-20，Claude 定稿，W22 / W23 / W24 共用）

三张任务单都按这份写。**这份文件只有 Claude 能改**；发现写错 / 不够用，写进交回的「计划外问题」，不要自己改契约、不要绕开它。

## 0. 一句话架构

```
浏览器 ──/v1/web/*（通行码）──> Worker ──> 每码一个 DO `WebSessions`（账本）+ R2 `WEB_DATA`（逐句、产物）
                                   │  开课 / 下课 / 删数据时顺手通知
                                   ▼
                         全局单实例 DO `RunnerHub`（任务队列 + 正在上的课）
                                   ▲
VPS 上的 Python runner ──/v1/runner/*（RUNNER_TOKEN）──┘
   ├─ 笔记：领任务 → 拉逐句 → 写成桌面版 sessions/*.md → 调桌面现成管道出笔记 → 交回 md/html
   └─ 实时总结：每 20 s 看一眼正在上的课 → 拉新句子 → 喂桌面 live_summary（关掉逐段刷新）→ 写回 summary.json
runner 调模型：走 Worker 的 /v1/chat/completions、/v1/jev，用专用通行码 `runner`（Owen 付钱），
              每个请求带 `X-ClassLive-Bill-To: <hash16>`（今天只记账，日后可改成扣用户自己的额度）。
```

## 1. 鉴权与通用

- runner 路由：`Authorization: Bearer <RUNNER_TOKEN>`（Worker secret，形如 `rn_<32 hex>`）。secret 没配 → 一律 401（fail-closed，同 `server/upload-worker/src/index.js` 那段）。
- runner 路由不吃通行码、不进 `passGate`、不过 CORS（浏览器永远不会调）。
- 错误体一律 `{"error": "<code>", "detail"?: "..."}`；成功无内容回 204。
- `hash` = 通行码的 `codeHashHex(code, 16)`（就是 `WebSessions` 的 idFromName 那个值，R2 键里的 `web/<hash>/…`）。
- 时间一律 ISO 字符串（UTC）。

## 2. 全局 DO `RunnerHub`（W22 实现）

单实例：`env.RUNNER_HUB.get(env.RUNNER_HUB.idFromName("hub"))`。新 DO 类要在 `wrangler.toml` 加 binding + 新 migration tag（`new_sqlite_classes`，照现有写法）。

存储：
- `job:<job_id>` → `{job_id, kind:"note", hash, session_id, course, tz, started_at, ended_at, lines_total, level, state, attempts, lease, lease_until, runner, reason, objects, created, updated}`；`state ∈ queued|running|done|failed`。
- `live:<hash>:<session_id>` → `{hash, session_id, course, tz, started_at, last_line_at, high_water}`。

谁写它（都在 `handler.js` 的 webRoute 里，**DO 调用成功之后**才通知 hub）：
| 时机 | 调 hub | 阻塞吗 |
|---|---|---|
| `POST /v1/web/session` 开课成功（新建，不是 dedupe） | `register` 加 `live:` | 不阻塞：`ctx.waitUntil` |
| `PUT …/lines` 成功 | `touch`（更新 `last_line_at`、`high_water`） | 不阻塞：`ctx.waitUntil` |
| `POST …/end` 成功且**新建**了任务（202） | `enqueue` 建 `job:`，并删 `live:` | **await**，最多 2 s；失败只打日志，照常回 202（下面的 cron 会补） |
| `DELETE /v1/web/data` | `purge(hash)`：删该 hash 的 `live:` 和**未完成**的 `job:` | await，失败只打日志 |

补漏：Worker 现有的 cron（`schedule 17 * * * *`）里加一步「`live:` 超过 3 h 没有 `last_line_at` 的删掉」。（`/end` 入队丢了的补救不做，记进计划外。）

状态机（与 `docs/API-web-v0-20261117.md` §5 一致）：租约 90 s、心跳 30 s、`attempts` 上限 3；`claim` 时把租约过期的 `running` 先按 §5 规则回收（`attempts<3` → `queued`，否则 `failed`）。

**任务状态同步回每码的 DO**：`complete` / 变 `failed` 时，hub 调对应 `WebSessions` 实例的新内部路由 `POST /job_update {session_id, job_id, status, attempt, objects?, reason?}`，让 `GET /v1/web/session/:id` 里的 `note.state` 跟着变（现有字段 `status`，取值同上）。

## 3. runner 路由（W22 实现，W23 / W24 调）

| 方法 + 路径 | 请求 | 回 |
|---|---|---|
| `POST /v1/runner/claim` | `{runner: string, kinds: ["note"]}` | `200 {job_id, kind, attempt, lease, lease_until, input:{hash, session_id, course, tz, started_at, ended_at, lines_total, level}}`；没活 `204` |
| `POST /v1/runner/heartbeat` | `{job_id, attempt, lease}` | `200 {lease_until}`；`404 not_found` / `409 lease_mismatch` / `409 stale_attempt` / `410 session_deleted` |
| `POST /v1/runner/complete` | 成功：`{job_id, attempt, lease, ok:true, note:{md, html}, meta?:{...}}`；失败：`{job_id, attempt, lease, ok:false, reason}` | 成功 `200 {job_id, state:"done", attempt, objects:[...]}`；失败 `200 {job_id, state:"queued"|"failed", attempt}`；body > 8 MiB → `413`；拒收规则同 API 文档 §4.3 |
| `GET /v1/runner/lines?hash=&session_id=&after=<seq>` | — | `200` NDJSON：该课所有 final 行里 `seq > after` 的，按 seq 升序，每行 `{seq, t, en, zh, src}`（就是 `lines-<seq>.json` 批里的行原样）；课不存在 `404`；已删 `410` |
| `GET /v1/runner/live` | — | `200 {sessions:[{hash, session_id, course, tz, started_at, last_line_at, high_water}]}`（只回 `last_line_at` 在 3 h 内的） |
| `PUT /v1/runner/summary?hash=&session_id=` | JSON（§5 形状），≤ 1 MiB | `204`；写 R2 `web/<hash>/sessions/<session_id>/summary.json` |
| `GET /v1/runner/context?hash=&session_id=` | — | `200 {course, terms:{personal, shared}, materials:[{name, text}], duties:[§5 条目+decision], prev_recap:{session_id, date, recap}\|null}`。课名以会话账本为准；术语 / 课件 / duties / prev_recap 全 fail-soft（拿不到 = 空 / null，不拦任务）；404 / 410 同 `lines`。`duties.decision: "keep"\|"ignore"\|""`（"" = 还没定，来自 `duties.json`）；`prev_recap` = 同码同课名（去空白不分大小写）、不是本节、最近一节有 `recap.json` 的（2026-12-08） |
| `PUT /v1/runner/recap?hash=&session_id=` | JSON（`recap.build` 的产物 + `title`），≤ 64 KiB | `204`；写 R2 `web/<hash>/sessions/<session_id>/recap.json`（下一节开课 `GET /v1/web/recap` 读的就是它）；课不存在 `404`、已删 `410`（2026-12-08）。`title` = 第一章中文标题（`chapters[0].title_zh` → `title` → `""`），**runner 侧补字段**（桌面 `recap.py` 不改；2026-12-09，开课台「上一节标题」）；老 recap.json 没 `title`，Worker / 前端各自兑底。**2026-12-16 要点带出处**：`points[i]` 加 `seqs: [int]`（本节——就是生成这份回顾的那一节——讲这个要点的 0–3 个服务端句号，升序）与 `refs: [Ref]`（同序，每句一个 `{kind:"session", sid, seq:[n,n], t?, quote}`，形状见 `record_ref.py`）；挑不出 / raw 档 / 调用失败 = 两个空数组，不编。runner 侧补（`recap_ref.py`：代码检索候选 ≤8 句 → 一次调用类 `recap-ref` 挑 → 只认候选里的句号）；老 recap 没这两个字段，前端当没有 |
| `PUT /v1/runner/session-terms?hash=&session_id=` | `{course, terms:[{en, zh?}]}`，≤ 60 条 / body ≤ 16 KiB；`terms` = 本节笔记术语行里的**全部词**（已在 auto 层 / 术语表里的照报 —— 取 glossary 差集会让 n 永远停在 1） | `204`；写 R2 `web/<hash>/sessterms/<session_id>.json`（存根：无课名时等改课名补并用）；有课名（非空、非「未命名」）→ 同时并进 `WebTerms` 该课 auto 层（同词 n+1，同一节重报靠 `auto_sids` 幂等）+ 共享池贡献（增量，不碰手写层；仅当该码最近一次 PUT 的 `share` 为真、或从未 PUT）。课不存在 `404`、已删 `410`；形状不对 `400 bad_body`、超 60 条 `413 too_large`、body > 16 KiB `413`。`course` 允许空 / 「未命名」—— runner 照原样报，并不并不 Worker 决（2026-12-09） |

`complete` 成功写的 R2 对象：`web/<hash>/sessions/<session_id>/note.md`、`note.html`、`note.meta.json`（meta 原样 + `attempt`、`finished_at`）。

## 4. 浏览器读产物（W22 实现；界面 Claude 接）

走现有 webRoute（通行码 + Origin + install + 查码，同 `GET /v1/web/session/:id`）：
- `GET /v1/web/session/:id/note?fmt=html|md`（默认 html）→ `200` 原文（content-type `text/html; charset=utf-8` / `text/markdown; charset=utf-8`）；还没出 → `404 {"error":"not_ready"}`。
- `GET /v1/web/session/:id/summary` → `200` summary.json 原文；还没有 → `404 {"error":"not_ready"}`。
- `PUT /v1/web/session/:id/duties` body `{id, action:"keep"|"ignore", date?}` → `204`；`id` 不在本节 summary 的 duties 里 → `404`（别人猜不到 id，也不许给别的课写决定）。按 id 合并写 R2 `web/<hash>/sessions/<id>/duties.json`（后写覆盖；`GET /v1/runner/context` 拿它的决定合成 `decision`）（2026-12-08）。**2026-12-10 可选 `date`**：只有 `action:"keep"` 能带（「改成 <备选日期>」按钮），必须真实日历上的 `YYYY-MM-DD`（`2026-02-30` → `400 bad_body detail "date"`）；`ignore` 带 `date` → `400`；存进 duties.json 的 `{action, at, date}`（没带不写 date 键，保持旧形状）。
- `GET /v1/web/recap?course=<课名>` → `200 {session_id, date, recap}` / `404 {"error":"not_ready"}`。找法同 context 的 `prev_recap`（同码同课名、去空白不分大小写），但**不排除任何一节**、只挑有 `recap.json` 的最近一节；没课名 / 没有都 → `404`（2026-12-08）。`recap` 里多一个 `title`（第一章中文标题，2026-12-09 runner 侧补；老 recap 没有 → 前端兑底）。`recap.points[i]` 可带 `seqs` / `refs`（2026-12-16，见上面 `PUT /v1/runner/recap`）：网页回顾卡点开要点后给「上节原话」链接 → `/after?session=<sid>#l<句号>`。
- `GET /v1/web/duties?decision=keep|ignore|undecided`（2026-12-09，缺省 keep、非法 400）→ `{duties:[{id, type, title, quote, date, alt_date, phrase, undecided, course, session_id, session_date}]}`：扫本码最近 50 节（summary 的 duties 合成 duties.json 的决定，同 context 口径）；`course` = 账本当前课名（改过名用新名）、`session_date` = 开课日（会话 tz）；`alt_date` / `phrase` 照 summary 透传（老 summary 没有就 `""`，2026-12-10）；决定里改过 `date` 的用它覆盖并重排；`date` 升序、没日期垫底、同日按 `session_date`；单节读失败跳过；上限 200 条。
- `GET /v1/web/session/:id/lines?after=<seq>&limit=<n>`（2026-12-09，下载字幕用）→ `{lines:[{seq, en, zh, t_ms?, speaker?}], next_after?: number}`：只回已确认的句、按 `seq` 升序；`limit` 缺省 500 / 上限 1000，还有下一页才给 `next_after`。只能读本码的节（别的码 `404`）；已删 `410`；空节 `{"lines":[]}`。实现复用 `/v1/runner/lines` 的分页读法（`fetchLinesPage`），字段映射：R2 行 `t`（课内秒）→ `t_ms`（毫秒）。

`DELETE /v1/web/data` 删的前缀 `web/<hash>/` 覆盖 `summary.json` / `recap.json` / `duties.json` / `sessterms/<sid>.json`（测试钉住）。

## 5. summary.json 形状（W24 写、浏览器读）

```json
{ "v": 2, "session_id": "s_…", "updated_at": "2026-11-20T10:00:00Z", "final": false,
  "chapters": [ { "idx": 1, "title": "需求的价格弹性", "start_seq": 1, "end_seq": 48, "closed": true,
                  "summary": "（要点一条一行；没要点时是整段）", "points": ["…"],
                  "bullets": [ { "id": "c0-1", "text": "（中文要点）",
                                 "refs": [ { "kind": "session", "sid": "s_…", "seq": [12, 14], "t": [301.5, 322.0],
                                             "quote": { "exact": "…", "prefix": "…", "suffix": "…" } } ] } ] } ],
  "duties": [ { "id": "sha1(quote) 前 12 位", "type": "考试", "title": "（中文摘要）", "quote": "（原话或转述）",
                "quote_kind": "verbatim|paraphrase", "date": "2026-12-04", "alt_date": "2026-11-27",
                "time": "", "inferred": true, "phrase": "next Friday", "undecided": false } ] }
```
字段名就这几个；`points` / `duties` / `bullets` / `refs` 可为空数组；
**2026-12-15 v2**（docs/PLAN-record-foundation-20261214.md F1）：`bullets` 只追加 —— 同一章后一版只在后面加新条，已有的 `id` / `text` 不变（拆章后旧章范围缩了，落到新章的那几条从旧章里拿掉）；`refs` 是 Ref 的 JSON 形（`record_ref.py` / `web/src/lib/record/ref.ts`），`quote` 是那几句原话，网页拿它核对原句还在不在。`summary` 改成要点一条一行（老版网页照旧能看）。逐段刷新同时打开（每章约 6–8 次调用）。`closed=false` 的是正在讲的那一章（只有开章首段）。`final=true` = 下课后的最后一版。
`duties`（2026-12-08，docs/PLAN-web-recap-duties-20261208.md）：runner 的 `summary_job` 收 `live_summary` 的 deadline payload、过桌面 `duty.candidate` 那道闸门后的条目；`id` = `sha1(quote)` 前 12 位（同一条话只留一份）；`date` 按开课当天（job 的 tz）推算；`undecided=true` = 说到时间但没算出日期。浏览器「记下 / 忽略」按 `id` 写 `duties.json`，不回写 `summary.json`。**2026-12-10 加 `alt_date`**：原话另一种合理读法对应的日期（`duty_when.alternate`，只有 `next <星期几>` 与「裸星期几 = 上课当天」两种真歧义；没歧义 / 老条目 → `""`），网页「改成 <备选日期>」按钮用它，由 runner 算、网页不自己猜。

## 6. 计费接口（W22 实现「只记账」，W23 / W24 发头）

- runner 调模型用专用通行码 `runner`（Owen 会用 `cl_admin.py add runner` 发，不限额）。码放在 runner 的隔离 HOME 里，按桌面版读码的那套路径（W23 查清楚写进 README）。
- 每个模型请求加头 `X-ClassLive-Bill-To: <hash16>`。Worker（W22）：只在**码名 = env `RUNNER_PASS_NAME`（默认 "runner"）**时认这个头，形状 16 hex 才收，记进 AE 事件（新 blob，W22 自己选位置并写进交回）。**今天不扣任何人的额度**；日后「转给用户付费」= 在这里改成按 bill_to 查那枚码的额度，接口不用变。

## 7. runner 进程（Python，VPS，目录 `server/runner/`）

- 跑在 Linux（VPS，`ssh bldcam`），Python 3.11+，依赖只许 `httpx`（+ 桌面笔记管道本身要的）。**不许 import AppKit / PyObjC / mlx / 本地 ASR 模型**；桌面 `.py` 文件一律**不改**，在仓库根目录 import 它们（runner 在本仓库里跑，`sys.path` 加仓库根）。
- 配置全走环境变量：`RUNNER_BASE`（默认 `https://asr.bldcam.page`）、`RUNNER_TOKEN`、`RUNNER_NAME`（默认主机名）、`RUNNER_HOME`（隔离的桌面 HOME，里面放 runner 码）。
- 文件归属（**互不重叠**）：
  - W23：`server/runner/client.py`、`loop.py`、`note_job.py`、`session_md.py`、`README.md`、`classlive-runner.service`、`tests/test_client.py`、`tests/test_note_*.py`、`tests/fakes.py`
  - W24：`server/runner/summary_job.py`、`tests/test_summary_*.py`（需要假 client 就在自己测试文件里写，不改 `tests/fakes.py`）
- `client.py`（W23 写，W24 照签名用，**签名就这些**）：
  ```python
  class RunnerClient:
      def __init__(self, base: str, token: str, *, timeout: float = 30.0, http=None): ...
      def claim(self, kinds=("note",)) -> dict | None
      def heartbeat(self, job: dict) -> str            # 回 lease_until；409/410 抛 LeaseLost
      def complete_ok(self, job: dict, md: str, html: str, meta: dict) -> dict
      def complete_fail(self, job: dict, reason: str) -> dict
      def lines(self, hash: str, session_id: str, after: int = 0) -> list[dict]   # 404/410 抛 SessionGone
      def live(self) -> list[dict]
      def put_summary(self, hash: str, session_id: str, doc: dict) -> None
      def put_session_terms(self, hash: str, session_id: str, course: str, terms: list) -> None  # 2026-12-09
  class LeaseLost(Exception): ...
  class SessionGone(Exception): ...
  ```
- `loop.py`（W23）：单进程主循环。每 5 s 试领一条笔记任务（同时最多 1 条，在线程里跑，主线程每 30 s 心跳；`LeaseLost` → 立刻停手不交）；每 20 s 调一次 `summary_job.tick(client, state, now)`（`import summary_job` 失败就跳过这一支）。`tick` 必须在 15 s 内返回（W24 保证：慢活放它自己的线程）。SIGTERM 优雅退出。
- `summary_job.tick(client, state: dict, now: float) -> None`（W24）：`state` 是 loop 给的一个跨 tick 的空 dict，W24 自己往里放东西；永不抛（内部吞掉、打日志）。

## 8. 不做的事

- 课件 → 术语（`kinds:["terms"]`）不做，只留 `kinds` 参数。
- 不部署、不 `wrangler` 远程命令、不 `ssh bldcam`、不调真模型（Claude 验收时自己做）。
