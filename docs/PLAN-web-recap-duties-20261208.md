# 网页版：课前回顾 + 一些事儿（2026-12-08）

分支 `web-recap-duties-20261208`（基于 `web-notes-materials-20261208`，复用它的 `GET /v1/runner/context`）。
后端 / 纯逻辑由 pi（GLM 5.3）写；页面（`.svelte`、`routes/`）与文案由 Claude 写。

## 调研结论（Claude，读代码得出）

| 问题 | 结论 | 依据 |
|---|---|---|
| 桌面回顾怎么来的 | 上节收尾时 `recap.build`（≤1 次模型调用）→ 按课存 `recap.json`；开课直接读，**不现场调模型** | `recap.py` 文件头、`obsidian_writer.py` close() 那段 |
| runner 现在出不出回顾 | **不出**：`main.rebuild_note_for` 没传 `recap_fn`，只有真上课那条路传了 | `main.py` `_recap_for` 只在 `ObsidianWriter(... recap_fn=_recap_for)` 一处 |
| 一些事儿的识别网页要不要重写 | **不用**：VPS 的 `summary_job` 已经跑 `live_summary`，它会发 `kind="deadline"` 的 payload，只是 `_emit` 丢掉了；`duty.candidate(payload, day)` 是纯函数（过时间指向 + `duty_when` 换算日期） | `server/runner/summary_job.py` `_emit`、`duty.py` `candidate` |
| 浏览器进不了「提醒事项」 | 用 **.ics 文件**（RFC 5545，iOS / macOS / Outlook / 国内日历都能导入，不依赖 Google），另给一条「加到 Google 日历」链接作次选 | — |
| 课名开课前常空 | 回顾**按课名找上一节**：有课名 → 同码、同课名（去空白不分大小写）最近一节有回顾的；没课名 → 不弹。按内容串课（另一条线）做完后再接 | 首页课名「可选，下课再填也行」 |

## 数据流

1. **课上**：`summary_job` 收 `deadline` payload → `duty.candidate(p, day=开课当天(tz))` → 过了的条目加稳定 `id`（`sha1(quote)` 前 12 位）进 `summary.json` 新字段 `duties`。浏览器本来就在轮询 summary，延迟 ≤ 一个总结周期。
2. **用户决定**：网页卡片「记下 / 忽略」→ `PUT /v1/web/session/:id/duties {id, action:"keep"|"ignore"}` → R2 `web/<hash>/sessions/<sid>/duties.json`（按 id 合并，后写覆盖）。「记下」同时在本机下载 .ics。
3. **下课出笔记**：`GET /v1/runner/context` 多回 `duties`（summary 里的条目 + 决定）和 `prev_recap`（同课上一节的回顾，用于合并未过期的事儿）。runner 把 duties 按 `duty.append` 的事件格式写进 `<work>/sessions/<同名>.duty.jsonl`（笔记里的「一些事儿」一节照桌面出），并给 `rebuild_note_for` 传 `recap_fn` → 拿到回顾数据 → `PUT /v1/runner/recap?hash=&session_id=` → R2 `web/<hash>/sessions/<sid>/recap.json`。
4. **下节开课**：网页 `GET /v1/web/recap?course=<课名>` → Worker 列这枚码的会话，挑同课名、最近一节、有 `recap.json` 的 → 回 `{session_id, date, recap}`；没有 → `404 not_ready`。界面用 `card()` 同口径过滤后显示，第一条字幕出来后淡出（桌面同款）。

## 接口（新增 / 改动）

| 方法 + 路径 | 请求 | 回 |
|---|---|---|
| `PUT /v1/runner/recap?hash=&session_id=` | JSON ≤ 64 KiB | `204`；会话不在 `404`、已删 `410` |
| `GET /v1/runner/context`（已有） | — | 多 `duties: [条目…带 decision]`、`prev_recap: {…} | null` |
| `PUT /v1/web/session/:id/duties` | `{id, action}` | `204`；`id` 不在本节 summary 的 duties 里 `404` |
| `GET /v1/web/recap?course=` | — | `200 {session_id, date, recap}` / `404 not_ready` |

`summary.json`（契约 §5）加一个字段 `duties: [{id, type, title, quote, quote_kind, date, time, inferred, phrase, undecided}]`，没有就是 `[]`。改 `docs/CONTRACT-runner-20261120.md` §3 / §5 同步写上。`DELETE /v1/web/data` 的前缀 `web/<hash>/` 已覆盖新对象（测试钉住）。

## 纯逻辑（网页 `lib/`）

- `lib/duties/ics.ts`：`icsFor(item, {course})` → 字符串。没时间 = 全天（`DTSTART;VALUE=DATE`）；有时间 = 浮动本地时间（不写 TZID，按用户所在时区显示）、默认 1 小时；`UID`=`<id>@class.bldcam.page`、`DTSTAMP`、CRLF、文本转义（`\\ ; , 换行`）、75 字节折行（UTF-8 不切断字符）。没日期的条目不生成。
- `lib/duties/gcal.ts`：`googleCalendarUrl(item, {course})`（`calendar.google.com/calendar/render?action=TEMPLATE&text=&dates=&details=`）。
- `lib/api/`：`putDutyDecision`、`getRecap`。
- `lib/recap/card.ts`：`recap.card()` 的 TS 版（同一套过滤：每块上限、`upcoming` 按今天过滤、没有就空），测试用和 Python 同样的样例。

## 不做

- 课上立刻上屏的正则路径（桌面 `chapter.deadline_hits`）：网页靠总结周期，先不追。
- 回顾里的「今天的课件」（`today_extra`）：等课件按会话存那条线接好页面后再说。
- 按内容找上一节：另一条线。

## Owen 已定（12-08）

1. 课名：没起名的课下课弹窗问名 + 按内容认课（另一条线 `web-course-match-20261208`），回顾按「归好的课」找上一节。
2. 「记下」：进课后笔记 + 前端单独一个「一些事儿」界面；**不接 .ics / Google 日历**（`lib/duties/ics.ts`、`gcal.ts` 留着不接页面）。
3. 页面等 Owen 的新前端，本分支只出后端与纯逻辑。

## 实现记录（pi，2026-12-08，后端与纯逻辑这条线）

每步一个 commit，判据命令全绿（test_xmas 的「五张猫图」失败是**环境性**的：猫图 PNG 被本地
`.git/info/exclude` 排除、这个 worktree 里没有，stash 后在 HEAD 同样失败，与本分支无关）。

| 步 | commit | 改了什么 / 新测试 |
|---|---|---|
| 1 | `summary_job.py` + `tests/test_summary_job.py` | `_emit` 收 `kind=="deadline"` → `duty.candidate(p, day=开课当天(按 live 表的 tz))`；过了的加 `id`（`sha1(quote)` 前 12 位）存内存（先到先占）、`_doc` 加 `duties`（没有 = `[]`）；新条目置 dirty，下个 tick 就写回。测试：`TestDuties`（`_day_for` 按 tz / 跨日 / 坏 tz；没时间指向不认；id 与字段形状；同 quote 去重不重置 dirty；`_doc` 顺序与空列表） |
| 2 | Worker `src/web-recap.js`（新）+ `runner-routes.js` + DO `web-session.js` 加内部路由 `/recap` + `web-session-core.js` 加 `looseCourseKey` | `PUT /v1/runner/recap`（≤64 KiB、查账本 404/410、写 `recap.json`）；`GET /v1/runner/context` 多回 `duties`（summary 条目 + `duties.json` 决定合成 `decision`）与 `prev_recap`（`findRecap`：同码同课名、排除本节、最近一节有 `recap.json` 的；DO 只列元数据、Worker 挨个 get，≤50 节封顶）。测试：`test-runner-recap.mjs` R1–R5（全链路真 DO + 内存 R2） |
| 3 | Worker `src/web-recap.js`（match + 两条路由）+ `handler.js` 接进 webMatch / webRoute | `PUT /v1/web/session/:id/duties {id, action}`（id 必须在本节 summary 的 duties 里，否则 404；按 id 合并写 `duties.json`，后写覆盖）与 `GET /v1/web/recap?course=`（找法同 prev_recap 但不排除任何一节；没有 `404 not_ready`）；鉴权走现有 webRoute 那一族（没码 401 / 桌面 client 403 / 错 Origin 403 都钉了）。测试：`test-web-duties.mjs` W1–W3（W3 = `DELETE /v1/web/data` 后 duties / recap / summary 对象一个不剩、路由 404/410） |
| 4 | `main.py` + `tests/test_wrapup.py` | `rebuild_note_for` 加关键字参数 `recap_fn=None`，透传给 `ObsidianWriter`；不给 = 今天的行为，桌面调用点一个字没动。新用例 `t_rebuild_note_for_recap_fn`（默认 None / 给了原样透传） |
| 5 | runner `note_job.py` + `client.py` + `tests/fakes.py` | context 的 duties 写 `<work>/sessions/<同名>.duty.jsonl`（`duty.append` 事件格式：先 item 再 decision；`keep→saved` / `ignore→ignored`、`decision_source:"web"`）；`_recap_fn_for` 照 `main._recap_for`：`merge_duties(prev_recap.duties, duties_from_items(payload["duties"]), day=开课当天)`、`recap.build(chat=llm_client.chat_json，计费头走 install_bill_to 的进程默认值)`、raw 档不调模型；数据内存接住 → 出完笔记 `client.put_recap`（失败只记日志）。`client.put_recap` 新签名。测试：`test_note_job.py` 三条（旁路文件行序与 action 翻译、回顾合并交回、put 失败不挡笔记）+ `test_client.py` `test_put_recap` |
| 6 | `web/src/lib/duties/ics.ts`、`gcal.ts`、`recap/card.ts`、`api/web-duties.ts` | `icsFor`（没时间全天 / 有时间浮动本地 +1 小时、23:30 跨天进位、转义、75 **字节**折行逐字符迭代不切字、没日期 → null）；`googleCalendarUrl` 同口径；`card()` 与 Python 同一批样例（上限 / stars 无数字 / upcoming 表驱动 / carry 只管没日期的）；`putDutyDecision` / `getRecap` 经 `http.request`，404 not_ready → null。测试：`tests/duties/`、`tests/recap/`、`tests/api/web-duties.test.ts` 共 27 条 |
| 7 | 本文件 + `docs/CONTRACT-runner-20261120.md` | 契约 §3（context / recap 两行补全）、§4（两条网页路由 + DELETE 前缀注）、§5（`duties` 字段形状与来历） |

偏离 / 顺手改的地方：
- `summary_job._day_for` 的注解 `-> "date"` 触了 ruff F821，顺手改成真 import（进了第 4 步的 commit）。
- runner 的 recap_fn 用 writer 回放的 `payload["duties"]`（= `duty.load(旁路文件)`），不再自己读第二遍 —— 与 `main._recap_for` 用 `duty_board.items()` 同源。
- `_fallback_pipeline`（Linux 上 main 不可用的那条）也接了 recap_fn —— 与 `_run_pipeline` 同一条管道，不接会静默少回顾。
- context 拿不到（老 Worker）时 recap_fn 照建（prev/duties 当空）：笔记照出、回顾骨架照交，不因加分项缺了整支关掉。
- test_note_job 有个前置用例的 hold 会吞掉它自己 finally 的清理，jobs/j1 留旧会话 md、session_md 撞名出 `_2` 变体 —— 新用例在装 hold 前先用真 rmtree 清残留（不是本任务的坑，借道记录）。

「要 Owen 定」那两条（没课名弹不弹、Google 链接给不给）后端都兼容：`GET /v1/web/recap` 没课名 / 没找到都回 404，界面侧怎么定都不用再动服务端。
