# 课后 AI 中心 P2 · 切片规格（2026-12-16，总筹审过；Owen 12-17 定 D1–D3）

上位文档：`PLAN-ai-hub-20261213.md` §2 P2 + 顶上那条「笔记改用户点了才生成」。格式照 `PLAN-ai-hub-v0-slice-20261216.md`。
两刀：**P2a 笔记点了才生成**（在做）、**P2b 复习卡 + office-hours 英文提问卡**（**暂缓**，Owen 12-17）。

## 1. 现状（全部现查，12-16/17）

**怎么触发**：下课弹窗二选一（`web/src/lib/ui/EndDialog.svelte:8-10`，≥600 s 默认「生成笔记」）→ `sync.ts:320` 发 `level: 'std'|'none'`
→ Worker `web-session-core.js:135 endDecision` / `web-session.js:147 #end` 建 `job:<sid>` → RunnerHub 入队 → VPS runner `server/runner/note_job.py:413 run_note`
调桌面那套 `main.rebuild_note_for`（`note_job.py:165`）。离开上课页也按时长自动排（`class/+page.svelte:488`）；
关页没下课的由 cron 收（`runner-hub.js:80 #endIdle`，不带 level → 按 std 建任务）。课后页「只要字幕」状态已有「生成笔记」按钮（`after/+page.svelte:334 wantNote`、`:491`）。
失败：runner 自动重试 3 次（`runner-hub-core.js:11`），之后 `failed`，课后页只说「笔记没写成」，**没有重试按钮**（`after/+page.svelte:501`），
`job:<sid>` 还在，再点会走 dedupe（`web-session.js:166`）。

**模型 / 路由**（`admin routes/get` 现查）：note / merge / polish / recap / recap-ref → **cc**（CommandCode deepseek-v4.1-flash）；
没带调用类的 `legacy` 走 `*` = **DeepSeek 直连**（runner 90 天 7 次）。cc 失败的兜底 12-16 起改为 OpenRouter 同款（`handler.js:506`、`:1078`），
此前 AE 里 12-15 一天 runner 有 27 次 `note` 是 `cmd:timeout>deepseek`；改后还没有真课笔记，待观察。

**花多少、多久**（AE runner 调用按 `bill_to` 聚成 28 份真用户笔记，排除 test1；数据 `scratchpad/notejobs.json`）：

| 每份笔记 | p10 | p50 | p90 |
|---|---|---|---|
| 调用次数 | 9 | 18 | 39 |
| 输入 / 输出 token | 38k / 22k | 103k / 61k | 180k / 114k |
| 按市场价折钱包（210/6/810 分每百万） | 21 分 | 62 分 | 109 分 |
| 按 1214 价档（170/4/650） | — | 50 分 | 88 分 |
| 从第一次调用到最后一次 | 71 s | 6.5 min | 14 min |

cc 是订阅额度，实际现金≈0；钱包照 v0 的规矩按市场价算（v0 §2）。runner 调用今天**只记账不扣钱包**（`handler.js:796`），`AI_FIELDS` 没有 `note`（`passes-core.js:86`）。

**用户在哪看**：课后页「笔记」格（iframe 渲染 HTML）+ 下载 md/html（`after/+page.svelte:254` 记 `download`）。

**生成了多少、打开了多少**（真用户 = boluo / 6789 / xioazhu）：
- 90 天 runner 共 28 份笔记（boluo 21 / 6789 4 / xioazhu 3）。
- 下课弹窗（12-02 起带 `note` 字段）：boluo 16 次下课选了 14 次笔记；6789 8 次选了 1 次。
- 遥测从 12-10 起有 `after_view`：这期间真用户生成 6 份（全是 boluo），**之后被打开 / 下载过的 2 份**（s_b3c5 下载 html、s_48de 次日打开+下载），
  另 4 份「写好之后」没有任何事件。分母有缺口：`after_view` 只在进页时记一次（`after/+page.svelte:260`），人在页上等到笔记出来不会再记 → 2/6 是下限。

## 2. P2a 笔记点了才生成

**用户看到的**：
- 下课不再问「要不要笔记」：弹窗只剩「下课」确认（课名照旧下课再起）。所有新课下课 = `level: 'none'`，cron 收的 idle 课也是 none。
- 课后页「笔记」格默认是生成卡：标题「这节还没有笔记」+ 说明一行（速览 / 知识点 / 例题 / 自测）+ 实心按钮「生成笔记（约 5–15 分钟）」+ 次按钮「看字幕」。
  下面照旧显示课上的实时总结（已有 `interim` 段），点之前就有东西可读。
- 点了：沿用现有 `waiting / writing` 两态（排上队了 / 正在写）+ 已用时长「已等 3 分钟，一般 5–15 分钟」（区间来自上表 p50–p90），可以关页，回来自动出现（现有 `note-watch` 轮询）。
- 钱包不够：按钮下一行「AI 额度不够生成这节笔记：明天再来；还不行就问给你码的人」，不排队。
- 失败：「笔记没写成」下加「再试一次」，每节最多用户重试 2 次（第 3 次起只给「看字幕」）。
- 已经生成过的老课：直接读，不变；老课里 `note_skipped` 的照样是这张生成卡；进行中的任务不动。

**服务端**（只在现有出口上改，不新开路由）：
1. `endDecision`：`job.status==='failed'` 且 `level:'std'` 且用户重试次数 < 2 → 重建任务（新 job_id，`retries+1` 记在 meta）；其余不变。
2. `#end` 收到 `level:'std'` 时先过 Passes `/ai/ask-gate`（复用，加 `product:'note'`）；门槛跟 D1 走：
   D1 选 ② → 和 ask 一样只看码有效且 `fen_left > 0`，防刷靠「每节一个任务 + 用户重试 ≤ 2」；D1 选 ① / ③ → 比**月剩**（不比 `min(月, 日)`：日闸 `aiDayCap`（`passes-core.js:102`）月初新码也只有 floor(2000/31) = 64 分，比一份笔记 p90 小，会让月初前半个月谁都点不出）。
   不够回 `402 wallet_empty`，不建任务。不设门槛变量。
3. `#endIdle` 显式传 `level:'none'`。
4. 计费：runner 调用带 `bill_to`（已有）→ 每次调用后 `aiUsage({product:'note'})` 记到 `by.note`（`AI_FIELDS.note = fen, calls, tokens_in, tokens_out, cache_hit`），价用现成 `priceFen`。
5. 路由补漏：runner 码名的 `legacy` 调用按 `note` 选路（Worker 里判，不改桌面 Python 的请求头），消掉 DeepSeek 直连那 7 次。

**动哪些文件**：Worker `web-session-core.js`、`web-session.js`、`runner-hub.js`、`passes-core.js`、`handler.js`（计费 + legacy 选路，各几行）；
网页 `lib/ui/EndDialog.svelte`、`routes/class/+page.svelte`（两处 note 参数）、`routes/after/+page.svelte`（生成卡 / 重试 / 额度文案）、`lib/after/note-watch.ts`（重试次数）、`lib/api` 的 402 映射。
runner 和桌面 Python **一行不改**。

**判据**（交付前自己跑）：
- Worker 套件全绿 + 新增：endDecision 真值表（failed 重试 / 上限 / none 默认）、钱包门槛（必含：月初、新码、零用量 → 能生成）、idle=none、`by.note` 记账。
  **红检**：分别删掉门槛判断、`aiUsage` 那行、idle 的 `level:'none'`，对应测试各变红一次。
- 网页 `npm run check`（只剩已知 `+layout './$types'`）、vitest 全绿、autofixer 0；headless 走一遍：下课 → 生成卡 → 点 → writing → done（固定 smoke-profile）。
- 桌面不变：`git diff --stat origin/main -- '*.py'` 为空；`ClassLive.app/Contents/MacOS/python scripts/check.py` 全绿。
- 老数据不动：只读 `meta/job`，不写迁移；测试只用 test1 的课。

**实现与上面不同的地方**（12-17 实现时现查后改的）：
- 第 2 条：门槛放在 Worker 路由 `/v1/web/session/:id/end`（`handler.js`），调 Passes `/ai/check` 读 `fen_left`，不走 `/ai/ask-gate`：ask-gate = `aiCheck` + ask 的每分钟限流计数（`passes-core.js:385`），借它会占掉 ask 的名额。Passes 出错时**放行**——这里和 ask 不同（ask 出错回 503，`ai-ask.js:475`）：这一下同时是下课，钱包查不到不能让下课或补点笔记失败；放行的代价最多是一份不扣钱的笔记（D1 本来就不扣）。
- 第 5 条不做：runner 的 `legacy` 调用是课后**补译**（`cloud_translator.py:294`，流式、没带调用类），属翻译路径，按协调规则保留官方兜底，不改到 note 路由。计费照样记进 `by.note`（补译是笔记任务的一部分）。
- 下课确认卡保留（不是直接下课）：防误点「下课」；只剩「继续上课 / 下课」，说明里告诉去课后页点「生成笔记」。生成卡按钮文字是「生成笔记」，5–15 分钟写在说明行里。
- 顺手修了一个老毛病：笔记从「正在写」变成「好了」那一下，iframe 在 Chrome 里一直是空白（框刚插进页面、同一轮里再改 `srcdoc` 会被忽略；刷新一下才出来）。`NoteFrame.svelte` 改成 `srcdoc` 准备好了才挂 iframe。origin/main 上同样复现，不是 P2a 引入的；P2a 之后每份笔记都走这条路，所以一起修。

**花钱的测试**：test1 的 2 节课真跑 runner（1 节 ZZTEST 1052 句 + 1 节短课），走 cc；按市场价折 ≤ 2×109 分，实际是订阅额度。另 0 次模型调用测钱包门槛。

**预期效果**：按 12-10 起的数据，6 份里 4 份没人看；改成点了才生成，这部分 cc 额度和 runner 时间省下来（按 boluo 的下课选择率 14/16，省多少要上线一周后用 `by.note` 和新的 `note_shown` 事件量）。
顺手补量具：笔记出现在屏幕上（含轮询到达）记一次 `note_shown`，补上 §1 的分母缺口。工作量约 1 天。

## 3. P2b 复习卡 + office-hours 英文提问卡（暂缓，不实现）

**Owen 12-17**：这次不做。以后复习卡做成 NotebookLM 那种翻卡页面——点一下翻面，正面是问题、背面是要记的内容，然后下一张；照成熟的翻卡产品做。
下面是 12-16 的接口草案，留作重启时的起点，开工前按上面这句方向重审。


**用户看到的**：「问」格输入框上方两个按钮「出复习卡」「想问老师」。
- 复习卡：5–10 张，一张一个知识点，正面问题、背面答案，每张挂 `03:37` 引文（点了跳句，复用 R1）。每张「收下」才存（R4：提议 → 确认），「全收」一键；收下的存本机 `cl-hub`。
  收下的可「导出 Anki（TSV）」——Anki 自己用 FSRS 排期。
- office-hours 卡：从这节的 ❓ 标记（`meta.marks`）和「问」格里问过的问题出 1–3 条英文提问（一句背景 + 一句问题，附中文意思），挂引文；只有「复制」，不写任何数据，不过 R4。

**接口**：`POST /v1/ai/produce {session_id, kind:'cards'|'oh'}`，和 `/v1/ai/ask` **同一个处理函数** `askRoute`：同一套鉴权 / `ask-gate` / `loadAskContext` 整节上下文 / `askUpstream`（OR 1214 为主 + cc 对冲）/ `verifyCites` / `priceFen` / SSE。
每个 kind 只多三样：system 提示词、JSON 形状、形状校验。回包是 parts：`data-card {q, a, refs}` / `data-oh {en, zh, refs}`，引文核不上的整张丢。记到 `by.ask`（同属问答产品，不另开）。
客户端：`lib/ai/ask.ts` 的 `askSession` 加 `kind` 参数、`segmentsOf` 认两种新 part；收下的卡存 `lib/ai/thread.ts` 同库新表。

**判据**：Worker 校验函数单测（坏 JSON / 多知识点 / 是非题 / 引文越界 → 丢）；golden 10 节 × 2 kind，人工抽查「一卡一点」「答案唯一」「引文对」≥ 90%；红检删掉 `verifyCites` 调用，引文越界用例变红。

**花钱的测试**：10 节 × 2 kind × 2 格式（json_object / json_schema，见 §4 ②）= 40 次，test1 码；每次约 15k 入 / 1.5k 出，按 170/4/650 ≈ 3.5 分 → 合计 ≤ 1.5 元。上线后每次生成也是这个量级。工作量约 1.5 天。

## 4. 方向闸（WEB-GOVERNANCE 890b3ca，逐条）

1. **落点**：P2a 服务端只改 Worker 现有的笔记出口（`/v1/web/session/:id/end` → RunnerHub）和计费，**不新开 `/v1/ai/note`**——那会和现有 end 路径成两个入口（第 2 条优先）；
   客户端改的是已有的 `lib/after/` 和下课弹窗，不加 AI 引擎代码。P2b 服务端 `/v1/ai/produce`，客户端只在 `web/src/lib/ai/`。`core-py` 不加，桌面 Python 不动，runner 不动。
2. **复用**：笔记生成 = runner 现有 `note_job.run_note`（不另写）；钱包 = Passes `/ai/ask-gate` + `aiUsage`；问答管线 = `askRoute / askUpstream / verifyCites / priceFen`；
   客户端 = `ask.ts`（`parseSse / segmentsOf`）、`thread.ts`（`cl-hub` 库）、R1 跳句、`note-watch` 轮询、`track()` 遥测。grep 过：没有第二套笔记触发、第二套钱包、第二套 SSE 解析。
3. **社区现行做法**（查阅 2026-12-16/17）：
   - ① 按需生成 + 进度：长任务的通行做法是**后台任务 + 按 id 轮询状态**（queued → in_progress → 终态）—— OpenAI Background mode https://platform.openai.com/docs/guides/background ；
     短任务流式用 data part、同 id 覆盖更新进度 —— Vercel AI SDK https://ai-sdk.dev/docs/ai-sdk-ui/streaming-data 。笔记 6–14 分钟 → 走前者（现有 job + `note-watch` 就是这个形状）；卡片约 10 s → 走后者（现有 SSE parts）。
     **偏离**：笔记不给分阶段进度条——runner 的桌面笔记管线没有阶段钩子，加了就是新层；改给实测时长区间。
   - ② 结构化输出：OpenRouter 推荐 `json_schema` + `strict:true` + `require_parameters:true` https://openrouter.ai/docs/guides/features/structured-outputs ；
     DeepSeek 官方只有 `json_object`，且解析不了时会回空白 content https://api-docs.deepseek.com/guides/json_mode 。我们顺序里 5 个 OR 端点都声明支持 `structured_outputs`（OR models endpoints 接口，12-16 现查）。
     **偏离**：沿用 ask 的 `json_object` + Worker 自己校验形状（`handler.js:380-388`、`ai-ask.js:514`），因为同一请求还要对冲到 cc，cc 对 `response_format` 不可靠（`handler.js:173`，issue #685）。
     §3 那 40 次里一半用 `json_schema` 跑 OR 一路；若解析失败率明显更低，只给 OR 一路换 `json_schema`，cc 一路不变。
   - ③ 复习卡设计：一卡一个知识点（SuperMemo 20 条规则第 4 条「最少信息原则」https://www.supermemo.com/en/blog/twenty-rules-of-formulating-knowledge ，1999，仍是源头）；
     问题要聚焦、精确、答案唯一，避开是非题和列举题（Matuschak https://andymatuschak.org/prompts ，2020）；排期用 FSRS（Anki 23.10 起内置 https://docs.ankiweb.net/faqs/what-spaced-repetition-algorithm ；
     ts-fsrs v6 默认 FSRS-7，2026-11 发版 https://github.com/open-spaced-repetition/ts-fsrs ）。卡片规则写进 system 提示词，「是非题 / 一卡多点 / 答案过长」由 Worker 校验丢弃。
     **偏离**：P2b 不做站内排期（要引 ts-fsrs = 新依赖，且复习入口属于 P4）；先导出 Anki，排期交给 Anki 的 FSRS。见 D3。
4. **不留以后才用的层**：不做进度协议、不做站内排期、不做卡片上服务器同步、produce 只有 2 个 kind；不加门槛变量，没有价目表。

## 5. Owen 已定（12-17，经总筹转达）

- **D1 = ②**：测试期笔记只记 `by.note`、不扣钱包；门槛只看码有效且 `fen_left > 0`。
- **D2 = 去掉**下课弹窗里的笔记选项，一律在课后页点了才生成。
- **D3 与整个 P2b 暂缓**（方向见 §3 开头）。
