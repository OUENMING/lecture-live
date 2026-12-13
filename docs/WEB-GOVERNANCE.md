# 架构治理（进度 · 决策 · 任务池）

第一阶段（分支 `web-split-20261211`）12-12 真课验收后已进本机 main，电平条 / 暂停 / 字幕焦点三分支随后接上（Owen 试暂停 OK）；main 未推。
目标：同一语义只留一份实现、业务键只有一个出口、规矩能被测试钉住。每批一个提交，提交说明写判据。

## 判据（每批都跑）
- `npm run check`（svelte-check 0 错 0 警告）；改过的 `.svelte` 过 svelte-autofixer（0 issue）
- `npm test`：跑全部 `test:*` 并检查 tests/ 下没有没人跑的目录
- 动上课页 / 课后页时：`scripts/class-snapshot/`，27 个状态的结构 + 计算样式 + 焦点对照，必须 0 差异（有意的差异逐条写进提交说明）
- `npm run build`

## 写代码 / 审查的规矩（借 ponytail 的做法，MIT，github.com/DietrichGebert/ponytail，12-13 读过原文）
- **动手前列全影响面**：改一个函数 / 组件前，先 grep 全部调用方、测试、快照用例、配置；修 bug 改共用的那份，不在某个调用方打补丁。
- **最小完整改动，按顺序取第一个够用的**：① 不做（说一句没做什么）② 仓库里已有的组件 / 函数（照周围用法用）③ 平台 / 标准库 ④ 已装的依赖（不为几行加依赖）⑤ 才自己写最少的代码。不加没人要的选项、包装层、「以后用」的代码；能删就删。
- **有意的捷径写明上限**：注释格式 `shortcut: <上限>，<什么时候升级>`，`git grep -n "shortcut:"` 就是待还的账；不写上限的捷径算 bug。
- **审查每条发现都要有具体情形**（「这个输入 / 这个时机 → 这个错结果」），没有就不报；边界值试紧挨着的上下两个。
- **拆按职责，不按行数**（同 D5）；只为让函数变短而造的小函数不要。

## 已完成（按提交顺序）
| 提交 | 内容 | 防回归 |
|---|---|---|
| cf06cde | 上课页 2372 → 1096 行，拆进 `lib/class/` | 快照 20 状态 0 差异；`tests/class/status.test.ts` |
| da57e4b | localStorage 只经 `lib/store/local`（原来 15 个文件各写一份 try/catch）；`cl.srv` / `cl.sessterms` / `cl.mic` 各只剩一个出口；19 份假存储合成 `tests/helpers/storage.ts` | `tests/misc/canon-contract.test.ts`（原 `store/local-contract`）：别处一出现 localStorage 就红 |
| ca8790b | Pyodide 装载（3 处各抄一份）→ `stageCorePy` + `browserCoreDeps` | 浏览器里三条入口都跑通过 |
| b6940dd | `npm test` 统一入口；补上没人跑的 tests/course、tests/recap（54 条）；漂移判据改认同一份 checkout 的桌面源 | test-all 检查没人跑的目录 |
| 8585c3e | core-py 同步桌面 416e09a（main 上一直是红的） | drift 测试转绿 |
| 976c641 | MM:SS 3 份、今天 2 份 → `lib/time`；日期加一天 3 份、日历时间段 2 份 → `addDays` + `ics.eventSpan` | `tests/misc/time.test.ts` |
| c011e8c | 服务端会话号形状 5 份 → `api/http.isServerSessionId / sessionPath`；课名判等 → `env.courseKey`；术语比较键 → `personal.fold` | — |
| ab05e7f | 删掉零调用方的 `lib/duties/gcal.ts` | — |
| 93aa701 | **桌面**删 ICS 课表导入（D4）：`timetable.py` + 测试 873 行、`entry_panel` 拖入 `.ics` / 确认卡 / 顶部「现在该上」块 / `likely_course` 三档、`home_model` 的 Suggest / next_slot、`paths.timetable`。「最可能那门」只剩一个口径 `last_course_of` | `check.py`：除 3 个本 worktree 缺文件的测试外全过；`test_panel` 补 glossary 副本后 127/127 |
| 7bf9d53 | 分段控件 3 份 → `lib/ui/Segmented.svelte`（上课页字幕模式 radiogroup、侧栏两页 tablist、课后页笔记/字幕 tablist）：角色、只有选中那段可 Tab、左右键循环 + 焦点跟随、滑块都在一处；皮肤是调用方 `:global(.seg)` 上的一组 `--seg-*` 变量。快照补了课后页 5 个状态 + 两个键盘用例 | 快照：除改名（类名 / `data-value`）和上课页三段按钮 block→flex 外 0 差异；27 张截图逐像素一样（只有计时数字不同）。上课页三段多了悬停变亮，同另外两处 |
| e4240ee | 日期：`addDays` 3 份 → `time.addDays`；「哪一天」4 种写法 → `time.todayIso(Date \| ms)`（修了字幕下载文件名用 UTC 日期、北京早 8 点前的课落到前一天）。课后页 1038 → 976：笔记状态机 → `after/note-watch`、补译接线 → `after/backfill-session`、下载笔记 → `export.downloadNoteHtml / noteTitle`（删掉和 `saveFile` 重复的 `saveBlob`） | `tests/after/note-watch.test.ts`（9 种状态）、`export.test.ts`；快照 27 状态 0 差异 |
| 13d5895 | 笔记库「归到某门课」两份 → `after/rename.fileSession`（只在服务器那支补上课名规整）；术语本课名键 → 一个 `termsKey` | `rename.test.ts` +1 |
| （本批） | 笔记库「按课 / 按时间」→ `Segmented`（Owen 定） | 宽 / 窄截图对照 |
| fcc918d | 上课页标记序号换算 → `class/marks`（priorMarks / mergeMarks）、同步提示 → `status.syncTrouble` | `tests/class/marks.test.ts`、`status.test.ts`；快照 0 差异 |
| f112797 | 「唯一出口」规则表：`tests/misc/canon-contract.test.ts` 一行一条（localStorage / UTC 取日期 / sv-SE 取日期 / 未命名 / 本机会话号正则），并查出口没过期 | 本身就是判据 |
| 05c4758 | 占位课名「未命名」4 份 → `course/naming.UNNAMED_COURSE / realCourse`；本机会话号造（connect）和认（resume 的正则）→ `store/session-id` | `naming.test.ts`、`session-id.test.ts` |

## 决策记录
- **D1 不换框架**（12-11）：Svelte 5 + SvelteKit 已是最新一档，要做的是结构治理。见 `RESEARCH-desktop-shell-20261211.md` §14。
- **D2 本机存储唯一出口**（12-12）：`import * as storage from '#lib/store/local'`。读不到 / 写不进一律退回默认值，不抛。按业务分的键（课名、术语、标记、会话号）放在 `env.ts` 的具名函数里，页面不拼键名。
- **D3 能用全局假存储就不注入 Storage**（12-12）：测试统一用 `useFakeStorage()`。`live/resume` 和 `region-probe` 原来的 Storage 参数已删。
- **D5 页面不按行数拆**（12-12）：四个大页的脚本现在是 227 / 248 / 344 / 519 行，其余是样式（290–564 行）。只把**有自己规则的那块**（状态机、接线、文件格式）搬进 `lib/`，配判据；剩下的模板 + 样式留在页里，不为了行数造组件。
- **D6 桌面 PyObjC 只删不重构**（12-12，Owen 同意：前提是不影响网页端 —— 成立，网页端接 Tauri 只需在 `env.ts` 旁加一层平台判定，不跟着旧桌面改）：桌面壳要换 Tauri + 同一份 Svelte（`RESEARCH-desktop-shell-20261211.md`），`entry_panel.py` 这类 AppKit 界面代码不做结构重构（没有可复用的去处，也没法快照对照）；只做删功能（如 D4）和修 bug。链路逻辑（翻译 / 断句 / 笔记）走 `core-py` 共用，那部分按网页的同一套规矩治理。
- **D7 重构代码由 Claude 写**（Owen 12-13）：这一阶段不派 pi，Claude 自己写、自己跑判据。
- **D4 ICS 课表不再要**（Owen 12-12）：后面改成研究「用学校邮箱登录拿课表」。网页端本来就没有课表导入；`.ics` 只用在「一些事儿 → 加进日历」，与课表无关，保留。

## 任务池（价值高的在前）
0. ~~先合并再继续~~（12-12 已合）。下一阶段：治理网页与桌面共用的 Python 链路（`core-py`：翻译 / 断句 / 笔记），并按 `docs/PLAN-free-tier-20261212.md` 补 CI / Worker 本地测试。合并前本分支不再加重构提交。
1. 上课页「离开回来」那块（可见性 → 小窗 / 提示 / 回来问还在不在）：规则已在 `back-ask.ts`，剩下是接线，暂不搬。
2. 课后页「起名 / 认课」那块（约 65 行，和读数据的 `load` 交织）：等认课规则稳定再搬。
3. `env.ts` 150 行（浏览器判定 + 课名 + 术语 + 标记 + 会话链接）：现在不拆（D5），按业务键再长就拆成 `lib/local-records/`。

## 待 Owen 确认
- 桌面首页看一眼：课表删掉后顶部「现在该上」块不会再出现，上次那门只在原格亮一档；全新用户引导第二句改成「上过一节之后，下次打开会先选中上次那门。」。用户的 `~/.classlive/timetable.json` 没动（不再被读）。
- 以后研究：用学校邮箱登录拿课表（D4），先查 UCD 有没有可用的接口再定。
