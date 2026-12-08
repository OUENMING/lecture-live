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

## 要 Owen 定（不挡后端）

1. 没课名时不弹回顾（推荐）还是弹「最近一节」？
2. 「记下」只给 .ics（推荐，国内能用）还是同时给 Google 日历链接？
