# 架构治理（进度 · 决策 · 任务池）

现查进度：`git log --oneline origin/main..main`；各会话分支：`git worktree list` + `git cherry main <分支>`。

## 时间线（总筹维护，每次合并 / 上线后改这里）
| 阶段 | 状态 | 在哪 |
|---|---|---|
| 第一阶段结构治理 + 电平条 / 暂停 / 字幕焦点 | ✅ 12-12 进 main，已上线（焦点默认不开 `?cap=focus`） | main |
| 课后 AI 中心 v0 问答 | ✅ 12-16 上线：网页「问」、ask 走 1214·Together spot | `PLAN-ai-hub-v0-slice-20261216.md` |
| **P2 生成**（笔记点了才生成 → 复习卡 / 提问卡） | 🔄 写规格（约 2–3 天） | `~/lecture-live-hub` · `ai-hub-p2-spec-20261216` |
| P3 组件 sd + plot + no_fit | ⏸ 规格草案已有，等 P2 后（约 3–5 天） | `~/lecture-live-comp` · `ai-hub-components-20261216` |
| 第二刀：跨课问答 + 首页 AI 界面 + 上课陪伴小球（实时总结从球出） | ⏸ P3 之后（Owen 12-16 定按原顺序） | `PLAN-ai-hub-20261213.md` 终局入口 |
| 桌面换 Tauri 薄壳 | ⏸ spike 已定论，排在 AI 中心之后 | D8 |
评测只在 `~/lecture-live-aieval`（`ai-hub-eval-20261216`），不进 main 的产品代码。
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
| 65b81e4 · 1a8c8ab · 106c033 · 8dcb02c…099421c | 三条功能分支接进 main：电平条（中线条）/ 暂停 · 继续（整条链路停）/ 字幕焦点（`?cap=focus`，默认不开） | `scripts/pause-e2e/`、字幕逐帧判据脚本；交接 `HANDOFF-20261211-*` |
| 4cf050d | CI：GitHub Actions 四组（网页 / Worker / Mac 桌面 / 密钥扫描）+ Worker workerd 本地测试 | CI 四组全绿 |
| b542b08 | 课件抽词请求带 `thinking:{type:'disabled'}`（DeepSeek 兜底把 4000 token 全花在思考上 →「不是 JSON」） | `tests/prep/prepare.test.ts` 断言请求体（删掉那行即红） |
| 2030a9a · 2e5c075 | `Btn` 加 `switch`（自带 `role=switch`）；「更多」开关 → 胶囊开关、按钮 → 图标；上课控制条小窗 / 更多 / 暂停 → 图标 | 快照：只有控制条与一些事儿胶囊位置有意变化，课后页 0 差异 |
| 6cbc477 | asr-worker 追踪采样 1 → 0.1（免费档 0.5 GB/天，原来约 400 MB/天）；已部署 c12a3484 | 部署前后 bindings / secrets 对比一致；AE 照常记 |
| b5e731c | 删零引用的 `state/viewstate.svelte.ts`；上课页课名 → `env.courseLabel` | canon-contract 加「未命名的课」→ 只许 `lib/env.ts` |

## 决策记录
- **D1 不换框架**（12-11）：Svelte 5 + SvelteKit 已是最新一档，要做的是结构治理。见 `RESEARCH-desktop-shell-20261211.md` §14。
- **D2 本机存储唯一出口**（12-12）：`import * as storage from '#lib/store/local'`。读不到 / 写不进一律退回默认值，不抛。按业务分的键（课名、术语、标记、会话号）放在 `env.ts` 的具名函数里，页面不拼键名。
- **D3 能用全局假存储就不注入 Storage**（12-12）：测试统一用 `useFakeStorage()`。`live/resume` 和 `region-probe` 原来的 Storage 参数已删。
- **D5 页面不按行数拆**（12-12）：四个大页的脚本现在是 227 / 248 / 344 / 519 行，其余是样式（290–564 行）。只把**有自己规则的那块**（状态机、接线、文件格式）搬进 `lib/`，配判据；剩下的模板 + 样式留在页里，不为了行数造组件。
- **D6 桌面 PyObjC 只删不重构**（12-12，Owen 同意：前提是不影响网页端 —— 成立，网页端接 Tauri 只需在 `env.ts` 旁加一层平台判定，不跟着旧桌面改）：桌面壳要换 Tauri + 同一份 Svelte（`RESEARCH-desktop-shell-20261211.md`），`entry_panel.py` 这类 AppKit 界面代码不做结构重构（没有可复用的去处，也没法快照对照）；只做删功能（如 D4）和修 bug。链路逻辑（翻译 / 断句 / 笔记）走 `core-py` 共用，那部分按网页的同一套规矩治理。
- **D7 重构代码由 Claude 会话写**（Owen 12-13；12-15 补）：这一阶段不派 pi。总筹只排顺序、写任务单、验收合并、上线（每次先问 Owen）；实现由 Owen 安排的会话按「多会话接活」做。
- **D8 客户端终局：Svelte + TS 一份 + 薄 Rust**（Owen 12-15 认可）：界面、链路、AI 引擎所有端共用一份 TS；Tauri 的 Rust 只做原生能力（系统声、悬浮窗盖全屏、权限、快捷键、截屏，以后本机模型）。服务端（Worker JS、runner Python）不在这次重构里。共用核心 `core-py` 在 Python 桌面退役后改 TS（不改 Rust），改时拿 Python 输出逐字对照。分水岭：Tauri spike 实测 webview 里链路被遮挡会不会降速掉字；会 → 只把那段挪进 Rust。
  - **分水岭结果（12-16，spike 报告 `~/classlive-tauri-spike/REPORT.md`，原始数字 `logs/r3/stats.txt`）：薄壳够用，链路不挪 Rust。**
    48 kHz/16 bit「音源 → AudioWorklet → WS」10 分钟：默认 webview 在被挡 / 最小化 / 切桌面实收 / 期望 = 1.000，最长间隔 ≤ 0.19 s，0 断线。
    三条硬约束写进以后的桌面壳：① 分块与发送**由 AudioWorklet 驱动**，不靠定时器（无音频时隐藏页定时器对齐 1 s、默认策略约 8 分钟后整页停摆约 120 s）；
    ② 悬浮条用 **NSPanel**（tauri-nspanel，约 13 行 Rust；Safari / Edge 全屏盖得住、不抢焦点、点击穿透）；
    ③ 对方**先全屏、悬浮条后建**时默认盖不住 → 12-16 补测：收到 activeSpaceDidChange 后把面板改成 MoveToActiveSpace + FullScreenAuxiliary、先 hide 再 orderFrontRegardless → 盖得住、点击穿透（悬浮条合计约 34 行 Rust）；⚠️ 改了桌面行为后「先有悬浮条、对方后进全屏」没重测，接入时补一眼。
    `backgroundThrottling: disabled` **暂不开**：有音频时它反而丢帧（被挡 0.960 / 最小化 0.884 / 切桌面 0.922，原因未明、单次数据，待复测）；但没音频时（暂停中）默认策略会停摆，做「暂停」时要重新评估。WebKit 私有接口不需要。Zoom 未测。
- **D4 ICS 课表不再要**（Owen 12-12）：后面改成研究「用学校邮箱登录拿课表」。网页端本来就没有课表导入；`.ics` 只用在「一些事儿 → 加进日历」，与课表无关，保留。

## 任务池（价值高的在前）
**12-15 总筹排的顺序**（D8 之后）：① 预热识别核心（182267e 已在 main，待上线）→ ② 合 `seq-reuse-fix` 与 `record-foundation`（rebase 后总筹验收）→ ③ F2：`meta.client_sid` + `PUT /v1/web/session/:id/marks`（Worker）→ ④ Tauri 悬浮窗 spike（独立目录，不进仓库；装 Rust 先问 Owen）→ ⑤ 课后 AI 中心 v0（P1 搜 + 问 + Ref；开工前 Owen 定 PLAN-ai-hub 的 4 件事）→ P3 生成式组件（「固定组件 + 填数」，见 `docs/experiments/genui_router_20261215/`）。
顺序（Owen 定）：字幕层次设计（A 字体 + B 定稿版 + C 精简已合；12-14 Owen 真课录音验过，定稿版已是默认，`?cap=classic` 对照）✅→ 实时总结重构 → core-py（网页与桌面共用的翻译 / 断句 / 笔记）。
1. ~~图标描边收口到两档~~ 12-14 已收（7 处 1.5 / 1.6 → 1.4），canon-contract 钉着。
2. ~~shadcn / Tailwind 去留~~ 12-14 已删（Owen 授权零碎自行处理）：8 个依赖、`components.json`、`lib/utils.ts`；preflight 原样留在 `layout.css` 的 `@layer base`；CSS 129 → 115 KB；计算样式对照只差看不见的边框色（宽 0）和 body 底色（html 同色）；`--radius` 照线上定 10。
3. 上课页「离开回来」那块（可见性 → 小窗 / 提示 / 回来问还在不在）：规则已在 `back-ask.ts`，剩下是接线，暂不搬。
4. 课后页「起名 / 认课」那块（约 65 行，和读数据的 `load` 交织）：等认课规则稳定再搬。
5. `env.ts`（浏览器判定 + 课名 + 术语 + 标记 + 会话链接）：现在不拆（D5），按业务键再长就拆成 `lib/local-records/`。
6. 管理面板重写（`scripts/cl_admin_ui.html` + `cl_admin.py`；Owen 12-13：想重新写一套，排期再说）。在那之前面板只修坏的、不加功能；重写时要带上通用 AI 钱包（`monthly_ai_fen`，按产品分账，见 `PLAN-ai-hub-20261213.md` R6）。
7. 字幕打磨（Owen 12-14 批；12-14 全部收尾并上线 a4c3bf2）✅：① ~~≤320 px 错一帧~~ 12-14 复现不了（按真实绘制帧录 30 s 无跳），关掉，真机再遇到再开；只改视口高度不归位已修② ~~说明页门面换定稿版~~ 已合（12-14）③ ~~小窗紧凑版~~ 已合（12-14，`layout="compact"`；小窗 3 分钟真跳 22→0，`web/scripts/caption-judge/pip-jumps.py`） ④ Windows 真机清单已写好（交 Owen）；中文首载换字已按 Owen 12-14 定改成 Windows 用系统微软雅黑（tokens.css）。中文关键词粗体、走神回来提示是新功能，另立项。
8. 引号统一成 DESIGN.md 的中文弯引号“”（总筹 12-16 定，不在 AI 中心 v0 这一刀改）。界面文字里还用「」的地方（12-16 扫描，注释不算；共 18 处 / 9 个文件）：
   - `routes/about/+page.svelte` 6 处（功能名，如「置顶小窗」）
   - `lib/whatsnew.ts` 3 处（更新卡，如「一些事儿」）
   - `routes/duties/+page.svelte` 2 处（原话引用 `「${ask.phrase}」`）
   - `routes/library/+page.svelte` 2 处（术语删除报错 `「${en}」没删掉`）
   - `lib/live/auto-pip.ts`、`lib/class/RecapCard.svelte`、`lib/after/NameAsk.svelte`、`lib/session/live.svelte.ts`、`routes/class/+page.svelte` 各 1 处（按钮名 / 课名引用）
   改前先定：按钮名、功能名用不用引号（不用最省事），课名 / 原话这类引用一律“”。

## 多会话接活（总筹 = main 所在的 `~/lecture-live-integrate`）
别的会话做网页的活，按这一节来；做完按「交回格式」汇报，总筹验收后才进 main。

**开工**
1. 从本机 main 开自己的 worktree + 分支（`git worktree add ~/lecture-live-<名> -b <名>-YYYYMMDD main`）。`~/lecture-live-integrate` 只给总筹，别在里面写文件。
2. 先读：`web/README.md`（模块与对外接口）、本文件（判据 / 规矩 / 决策）、改看得见的东西再读 `web/DESIGN.md`。

**接口：用现成的出口，不另写**（canon-contract 钉着的会直接红）
- 本机存储 → `import * as storage from '#lib/store/local'`；按业务的键 → `env.ts` 具名函数。
- 时间 → `lib/time`（`mmss` / `todayIso` / `addDays`）。
- 课名：占位 → `course/naming`（`UNNAMED_COURSE` / `realCourse`）；显示 → `env.courseLabel`；判等 → `env.courseKey`。
- 会话号：服务端 → `api/http`（`isServerSessionId` / `sessionPath`）；本机 → `store/session-id`。
- 网络 → `api/http` 的 `request`（错误统一成 `ApiError`）；Worker 接口加在 `lib/api/` 里，页面不直接 `fetch`。
- Pyodide → `stageCorePy` + `browserCoreDeps`。`static/core-py/` 是桌面源的同步副本：改桌面那份，再 `npm run sync:core`。
- 发给模型的请求体与桌面同形（含 `thinking:{type:'disabled'}`），改了提示词要重生成 Worker 白名单并过校验：`python3 server/asr-worker/scripts/gen-prompt-allow.py --check`（白名单不一致 = 线上 Worker 拒收）。
- 界面件：按钮 → `class/Btn`（pill / tool / soft / end / switch）；分段 → `ui/Segmented`（皮肤用 `--seg-*`）；数值 → `ui/tokens.css`；图标 → `DESIGN.md`「图标」两档。

**为课后 AI 中心预留**（`docs/PLAN-ai-hub-20261213.md` §1，动到下面这几处必须照做）
- 新产出的内容（总结要点、回顾、生成的笔记、检索命中）都要挂 `Ref`，能跳回 `(session_id, seq)` 或 `(doc_id, page, block)`。
- 搜索只扩展 `library.searchLibrary`，不另写第二套；AI 写操作只能「提议 → 用户确认」。
- 额度的数据结构用通用钱包 `monthly_ai_fen` / `aim:<月>:<码>`，不起产品专用的名字。

**写法**
- 只用 runes；逻辑时钟挂音频帧 / WebSocket 消息，不用 `setInterval`。
- 新状态类放 `lib/<域>/*.svelte.ts`，依赖由构造参数注入；纯规则写成纯函数配测试。页面只接线（D5）。
- 同一语义第二次出现就收进一个出口，并在 canon-contract 加一行规则。
- 一批一个提交，提交说明写判据；不 push、不部署、不改 `package.json` 依赖（要改先问总筹 → Owen）。

**交回格式**
```
分支 / 基于 main 的哪个提交 / 提交列表
改了哪些文件；对外接口变化（新增 / 改签名，写出签名）
判据输出：npm test 组数 · check · build · autofixer · 快照（有意差异逐条）
截图自查：375 / 1280 宽，亮色字幕，Tab 焦点
行为变化（用户能看到的）；要 Owen 拍板的问题
```

**方向闸（规格和代码都要过，总筹逐条看）**
1. 落点符合 D8：客户端逻辑写 TS（AI 引擎只在 `web/src/lib/ai/`），服务端只在 Worker `/v1/ai/*` 或 runner；AI 不往 `core-py` 加东西，桌面 Python 只删不加。
2. 不重复：先 grep 现有出口（上面「接口」节 + `lib/ai/`），同一语义只留一份；新出口加 canon-contract 规则。
3. 跟社区现行做法：关键做法（流式 parts、路由 / 回退、缓存、提示词结构）附官方文档或一手来源链接 + 查阅日期；偏离要写理由和实测对比。总筹回源抽查 1–2 条。
4. 新代码不留「以后用」的层；捷径按 `shortcut:` 写上限。

**总筹验收**：rebase 到最新 main 干净 → 对照本节逐条看 diff → 自己重跑全部判据 → grep 有没有新的重复实现 → 风险区（`Stream` 的 reflow / FLIP、`LiveSession` 暂停续上、`live/sync`）逐行读。过了才合；要拍板的先停下问 Owen。

## 待 Owen 确认
- 桌面首页看一眼：课表删掉后顶部「现在该上」块不会再出现，上次那门只在原格亮一档；全新用户引导第二句改成「上过一节之后，下次打开会先选中上次那门。」。用户的 `~/.classlive/timetable.json` 没动（不再被读）。
- 以后研究：用学校邮箱登录拿课表（D4），先查 UCD 有没有可用的接口再定。
