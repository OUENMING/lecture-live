# 架构治理（进度 · 决策 · 任务池）

分支 `web-split-20261211`（worktree `~/lecture-live-split`），基于 origin/main b067e50。未推。
目标：同一语义只留一份实现、业务键只有一个出口、规矩能被测试钉住。每批一个提交，提交说明写判据。

## 判据（每批都跑）
- `npm run check`（svelte-check 0 错 0 警告）；改过的 `.svelte` 过 svelte-autofixer（0 issue）
- `npm test`：跑全部 `test:*` 并检查 tests/ 下没有没人跑的目录
- 动上课页 / 课后页时：`scripts/class-snapshot/`，27 个状态的结构 + 计算样式 + 焦点对照，必须 0 差异（有意的差异逐条写进提交说明）
- `npm run build`

## 已完成（按提交顺序）
| 提交 | 内容 | 防回归 |
|---|---|---|
| cf06cde | 上课页 2372 → 1096 行，拆进 `lib/class/` | 快照 20 状态 0 差异；`tests/class/status.test.ts` |
| da57e4b | localStorage 只经 `lib/store/local`（原来 15 个文件各写一份 try/catch）；`cl.srv` / `cl.sessterms` / `cl.mic` 各只剩一个出口；19 份假存储合成 `tests/helpers/storage.ts` | `tests/store/local-contract.test.ts`：别处一出现 localStorage 就红 |
| ca8790b | Pyodide 装载（3 处各抄一份）→ `stageCorePy` + `browserCoreDeps` | 浏览器里三条入口都跑通过 |
| b6940dd | `npm test` 统一入口；补上没人跑的 tests/course、tests/recap（54 条）；漂移判据改认同一份 checkout 的桌面源 | test-all 检查没人跑的目录 |
| 8585c3e | core-py 同步桌面 416e09a（main 上一直是红的） | drift 测试转绿 |
| 976c641 | MM:SS 3 份、今天 2 份 → `lib/time`；日期加一天 3 份、日历时间段 2 份 → `addDays` + `ics.eventSpan` | `tests/misc/time.test.ts` |
| c011e8c | 服务端会话号形状 5 份 → `api/http.isServerSessionId / sessionPath`；课名判等 → `env.courseKey`；术语比较键 → `personal.fold` | — |
| ab05e7f | 删掉零调用方的 `lib/duties/gcal.ts` | — |
| 93aa701 | **桌面**删 ICS 课表导入（D4）：`timetable.py` + 测试 873 行、`entry_panel` 拖入 `.ics` / 确认卡 / 顶部「现在该上」块 / `likely_course` 三档、`home_model` 的 Suggest / next_slot、`paths.timetable`。「最可能那门」只剩一个口径 `last_course_of` | `check.py`：除 3 个本 worktree 缺文件的测试外全过；`test_panel` 补 glossary 副本后 127/127 |
| （本批） | 分段控件 3 份 → `lib/ui/Segmented.svelte`（上课页字幕模式 radiogroup、侧栏两页 tablist、课后页笔记/字幕 tablist）：角色、只有选中那段可 Tab、左右键循环 + 焦点跟随、滑块都在一处；皮肤是调用方 `:global(.seg)` 上的一组 `--seg-*` 变量。快照补了课后页 5 个状态 + 两个键盘用例 | 快照：除改名（类名 / `data-value`）和上课页三段按钮 block→flex 外 0 差异；27 张截图逐像素一样（只有计时数字不同）。上课页三段多了悬停变亮，同另外两处 |

## 决策记录
- **D1 不换框架**（12-11）：Svelte 5 + SvelteKit 已是最新一档，要做的是结构治理。见 `RESEARCH-desktop-shell-20261211.md` §14。
- **D2 本机存储唯一出口**（12-12）：`import * as storage from '#lib/store/local'`。读不到 / 写不进一律退回默认值，不抛。按业务分的键（课名、术语、标记、会话号）放在 `env.ts` 的具名函数里，页面不拼键名。
- **D3 能用全局假存储就不注入 Storage**（12-12）：测试统一用 `useFakeStorage()`。`live/resume` 和 `region-probe` 原来的 Storage 参数已删。
- **D4 ICS 课表不再要**（Owen 12-12）：后面改成研究「用学校邮箱登录拿课表」。网页端本来就没有课表导入；`.ics` 只用在「一些事儿 → 加进日历」，与课表无关，保留。

## 任务池（价值高的在前）
1. **课后页（1126 行）/ 笔记库（1021）/ 首页（855）** 按上课页的做法拆，每页先补快照用例。
2. 上课页还剩约 560 行脚本：「标记 + 接回」「离开回来」两块可以再拆。
3. `env.ts` 现在什么都管（浏览器判定 + 课名 + 术语 + 标记 + 会话链接）：等第 1 条拆完、调用方稳定后，再决定拆不拆成 `lib/local-records/`（不为搬目录而搬）。

## 待 Owen 确认
- 桌面首页看一眼：课表删掉后顶部「现在该上」块不会再出现，上次那门只在原格亮一档；全新用户引导第二句改成「上过一节之后，下次打开会先选中上次那门。」。用户的 `~/.classlive/timetable.json` 没动（不再被读）。
- 笔记库的「按课 / 按时间」也是单选，可以换成 `Segmented`，但样子会变（等宽 + 滑块，现在是底色切换）—— 要不要统一？
- 以后研究：用学校邮箱登录拿课表（D4），先查 UCD 有没有可用的接口再定。
- 合并前要真开一节课：上课页拆分后，横幅、「更多」里麦克风 / 说话人 / 课件三行、拖课件、小窗、接回这几处快照都覆盖不到。
