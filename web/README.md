# ClassLive 网页版（web/）

免安装入门版：打开网址 → 允许麦克风 → 输通行码 → 双语字幕 → 下课出笔记。Zoom 全屏网课用桌面版（Document PiP 上不了 macOS 全屏 Space）。
方向与闸门：`docs/PLAN-web-cloud-20261114.md`；任务单：`docs/TASKS-web-cloud-20261114.md` P5。
改任何看得见的东西（颜色、字、形状、文案、动效）之前读 `DESIGN.md`（放映厅，2026-12-08 定）；数值只在 `src/lib/ui/tokens.css`。

```sh
npm install
npm run dev        # 开发（/api 经 vite 代理到线上 Worker，见 .env.development；线上 Worker 部署 CORS 之前只能这样跑）
DEV_PROXY_ORIGIN=https://class.bldcam.page npm run dev   # 本机要测同步 / 术语 / 笔记库（/v1/web/*）时用：见下
npm run vendor     # 自托管 Pyodide / pdf.js → static/vendor/（prebuild 自动跑，已存在跳过）
node scripts/e2e-live.mjs --wav <16k wav> --secs 120   # 真链路端到端（Chrome 假麦，test key，会花钱）
npm run check      # svelte-check，须零错误
npm run build      # 纯静态产物 → build/
npx wrangler dev   # 本地按静态 Worker 跑 build/
```

本机 `npm run dev` 下侧栏「服务器暂时连不上」、/v1/web/* 全是 403 是正常的：Worker 只放行 Origin 正好是 `https://class.bldcam.page` 的网页接口，而 vite 代理默认冒充的是 `https://asr.bldcam.page`。翻译（chat/completions）走老路由、不查 Origin，所以照常出。要测同步就加 `DEV_PROXY_ORIGIN=https://class.bldcam.page`，这时数据真写进线上存储：只用 test1 码，课名用 `ZZTEST` 开头。headless 跑真课用固定浏览器目录（Playwright `launchPersistentContext`），不然每轮占一个设备名额。

技术：SvelteKit 3（`adapter-static`，`ssr = false`，开课页 / 说明页预渲染）+ Svelte 5 runes + Tailwind v4 + shadcn-svelte（vega / neutral）。部署是只有 `assets` 的 Worker（`wrangler.jsonc`），与桌面版接口 Worker 分开。

## 模块边界（界面只认 `state`）

| 目录 | 管什么 | 对外接口 |
|---|---|---|
| `lib/audio/` | 麦克风、worklet 重采样、电平；设备清单 / 插拔通知，上课中途换设备只换流不重连 | `AudioSource.start(onFrame)`、`level`、可选 `levels`（一帧切 5 段，给电平条）、可选 `switchDevice(deviceId)` / `onDeviceLost(cb)`；`listMics()`、`onDevicesChanged(cb)` |
| `lib/live/` | 上课页唯一的真链路装配：先领一把 Soniox key（同时查码/额度、拿 ws_url）→ 麦克风 + Soniox + Pyodide 核心 + 翻译 + IndexedDB 落盘（一句译完才写，下课补写）；术语表进 Soniox context 与翻译 user 段；防睡 / 后台标签页记录（`wake.ts`）；忘关网页的自动下课判据（`autoend.ts`，纯状态机，靠已有的音频帧喂） | `connectLive(course)` → `{ session, store, session_id, end() }`；`holdWakeLock()` → `{ active, release() }`、`watchHidden(cb)`；`createAutoEnd({ now, quietWarnS, hiddenQuietWarnS, noSpeechWarnS, countdownS, quotaWarnS })` → `{ tick({ text, hidden, quotaLeftS }), cancel(), state }` |
| `lib/asr/` | Soniox 连接、重连、临时 key | `send(pcm)`、`onMessage(raw)`、`state` |
| `lib/core/` | 实时核心（Pyodide Worker）；Pyodide 本体同源优先（`static/vendor/`，`npm run vendor` 下）、jsDelivr 兜底 | `feed(raw)`、`tick(seq)` → `onView(ViewState)`；装载面 `PYODIDE_VERSION` / `PYODIDE_CDN` / `PYODIDE_VENDOR` / `originBase()` / `importPyodide()` |
| `lib/translate/` | 翻译接线：提示词由 Pyodide 里的 `prompt_core.py` 拼（`build_request`），流式 POST `/v1/chat/completions` 增量解析 SSE，定稿句串行、草稿句只译最新（旧的 abort），失败重试一次后标「没译出」 | `Translator`（`final` / `draft` / `noteFinal` / `close`）、`createPrompt` / `pyPromptFromPyodide`、`streamChat`、`latencyOf` |
| `lib/session/` | 把采音 / 识别 / 核心接成一次真会话，投影成界面形状（与 `demo` 同形）；磁带源可脱网回放 | `LiveSession.start/end`，只读 `rows/draftEn/draftZh/playing/status/level/message`；`tapeReplay` |
| `lib/live/` | 上课页唯一的真链路装配：先领一把 Soniox key（同时查码/额度、拿 ws_url）→ 麦克风 + Soniox + Pyodide 核心 + 翻译 + IndexedDB 落盘（一句译完才写，下课补写）→ 顺带把句子同步到 Worker；术语表进 Soniox context 与翻译 user 段 | `connectLive(course)` → `{ session, store, session_id, sync, end() }`；`attachSync({ store, local_session_id, course, api, clock })` → `state()` / `push` / `flush` / `end` / `stop` |
| `lib/state/` | 唯一的界面状态 | `view.current`（只读） |
| `lib/store/` | IndexedDB 逐句落盘（打不开退回内存，`persistent` 告知）、同步队列、本机 30 天清理；课名可课后改（`renameSession`，空课名开课合法） | `openStore()` → `append` / `pending` / `ack` / `listSessions` / `linesOf` / `renameSession` / `deleteAll` / `purgeOlderThan`；`createSyncer({ store, putLines, session_id, clock })` → `push` / `flush` / `state` |
| `lib/api/` | 到 Worker 的接口层：安装号 / 通行码 / 请求头（`identity`）、唯一网络出口与错误归一（`http`）、领 Soniox 临时 key 与查码（`soniox-key`）、网页会话账本七个接口（`web-session`：开课 / 追加逐句 / 下课 / 查 / 列表 / 改课名 / 删光）、术语三个（`web-terms`：拉个人术语 / 写一门课 / 共享池） | `installId()`、`passcode.get/set`、`isPasscodeShape()`、`headers(call?)`、`request(path, body, {deadlineMs, method, call, headers})`、`getSonioxKey(region?)`、`createKeySource()`、`checkPasscode(code)`、`startSession/putLines/endSession/getSession/listSessions/renameSession/deleteAll/getTerms/putTerms/sharedTerms`（`api.*` 同形）、`ApiError{kind,reason,message,status}` |
| `lib/after/` | 下课后的收尾逻辑（不碰界面）：给这节课起名——本机改名优先、术语快照并入那门课并推上云、服务端改名失败就排队 | `renameCourse({ store, api, local_session_id, course })` → `{ ok, addedTerms, serverQueued }`；`retryPendingRenames(api)` → 本轮补发成功数；`normalizeCourseName(raw)` |
| `lib/prep/` | 开课前的准备（浏览器版）：课件 → 候选术语。PPTX/DOCX 抽块与全部判断跑 Pyodide 里的`static/core-py/extract.py` / `prep.py`（桌面同源切片，`sync-core.py --check` 钉着），PDF 走 pdf.js（固定版本、不进主包、同源优先 jsDelivr 兜底；扫描件不支持，明说）。⚠️ 不写术语表、不碰 localStorage —— 由界面接 `lib/env` | `prepareTerms(files, course, { py, fetch?, pdf?, onProgress?, limit? })` → `{ terms: string[], stats: { files, blocks, chars, chunks }, failed: [{ name, reason }] }`；`stagePrep({load, read, manifest})` → `PrepPython`（`pptxFile` / `docxFile` / `prompt` / `chunks` / `user` / `score`）；`pdfBlocks(data)`；`PDFJS_VERSION` / `PDFJS_CDN` / `PDFJS_VENDOR`、`pdfModuleUrl()` / `pdfWorkerUrl()` |
| `lib/terms/` | 术语上云与同课共享（客户端唯一有网络的一处）：拉个人术语并进本机（每门课比 `updated_at`，本机有没推上去的改动时本机赢再补推）、推送失败排队 `cl.terms.pending.<课名>`、共享开关 `cl.shareTerms`、开课要用的个人 + 共享术语（共享池拉不到 / 超时就当没有；个人在前，共享按服务端顺序补位，≤300） | `pullTerms(api)` → `{ updated }`；`pushTerms(api, course, text)`、`saveTermsSynced(api, course, text)`、`retryPendingTerms(api)` → 补发成功数；`shareEnabled()` / `setShareEnabled(v)`；`termsForClass(api, course, { timeoutMs })` → `{ personal, shared }`；`mergeForContext(personal, shared)` |
| `lib/telemetry/` | 测试数据管线（只做模块，不接线）：遥测事件缓冲（热路径只 push、空闲 / 隐藏时才发、失败退避、服务端 `x-cl-telemetry: off` 即停）、被动采集器（环境一次 + 报错 / 可见性 / 网络 / 设备 / longtask / 每分钟 perf）、课堂录音分段（MediaRecorder 切片 → `cl-audio` 先落库 → 再上传 → 成功才删；页面重开 `resumePending` 补传） | `createTelemetry({send?, now?, mono?, setTimer?, idle?, listen?, ...})` → `track` / `setSession` / `flush` / `stop` / `size`；`installCollectors(tel, {setTimer?, version?, perfMs?})` → `dispose()`；`createClassRecorder({stream, sessionId, upload?, chunkMs?})` → `start` / `stop` / `setSessionId`；`resumePending({session?, upload?, store?, limit?})`、`createAudioStore()`、`putChunk` |
| `lib/components/ui/` | shadcn-svelte 源码 + 自家 token | — |
| `lib/ui/` | 跨页共用的界面件（字幕流、小窗字幕、下课框、更新条……）；`tokens.css` 是数值唯一出处 | `Segmented`（分段单选：`role` = radiogroup / tablist，`items` / `value` / `onchange`，左右键 + 焦点跟随 + 滑块；皮肤由调用方 `:global(.seg)` 上的 `--seg-*` 变量给） |
| `lib/class/` | 上课页（`routes/class`）拆出来的各块：状态类（`*.svelte.ts`，依赖由构造参数注入）+ 只管长相的组件。页面只剩接线（开课 / 离开回来 / 自动下课 / 下课）和布局 | 状态：`CaptionPrefs`（底色 / 字号 / 模式 / 侧栏 + 本机记忆）、`DutyDesk`（一些事儿）、`Recap` / `findRecap`（课前回顾）、`PipWindow`（置顶小窗生命周期）、`SlideDrop`（课上传课件 / 拖放）、`TimedNote`（几秒后自收的提示）、`classStatus()`（纯函数）；组件：`Btn`（pill / tool / soft / end 四种按钮，样式唯一出处）、`DockPanel`、`DutyTray`、`MorePanel`、`Rail`、`RecapCard`、`ClassBanner` |
## 规矩
- 每个 `.svelte` 文件过 `svelte-autofixer` 到零问题；只用 runes；`svelte-check` 零错误。
- 逻辑不靠 `setInterval` 推时钟：挂在音频帧节拍或 WebSocket 消息上。
- 课堂数据不进仓库；要花钱的调用只用 test key。

## 单端判据（待重构时进共用核心）
认课这套只有网页有，桌面没有，所以先写在 TS 里，当技术债记着（owen-60 与 Owen 12-10 定）。桌面重构时一起放进共用核心，改之前先看这几行。以后只有两端都要用的链路逻辑才进 `static/core-py`；只有网页有的写 TS，标「单端」。

| 文件 | 管什么 | 门槛从哪来 |
|---|---|---|
| `lib/course/schedule.ts` | 开课时按「同星期、开课时刻相差 ≤30 分钟、70 天内上过 ≥2 节」猜是哪门课 | 文件头常数，按课表习惯定的，没做过实测 |
| `lib/course/decide.ts` | 下课认课分三档：只猜一门 / 给候选问 / 先不动（T_ASK 0.14、T_GUESS 0.22、M_GUESS 0.02） | 留一实测：`docs/PLAN-web-course-match-20261208.md`「P0 结果」 |
| `lib/course/signature.ts` | 节签名（命中共享池的术语，按 idf 取前 80）与 idf 加权 Jaccard 相似度 | 留一实测：`docs/experiments/course-match-20261208/eval_sigs.py` |
| `lib/library/library.ts`、`lib/course/schedule.ts`、`lib/course/end-match.ts` | 服务器占位课名「未命名」当没起名（不成组、不当候选） | `lib/course/naming` 的 `UNNAMED_COURSE` / `realCourse`（开课发、读回来认同一处） |

## 架构规矩（有测试钉着）
- 本机存储只经 `lib/store/local`（`import * as storage from '#lib/store/local'`）；按业务的键（课名 / 术语 / 标记 / 服务器会话号）用 `env.ts` 的具名函数。
- 服务端会话号形状与路径：`api/http` 的 `isServerSessionId` / `sessionPath`；本机会话号：`store/session-id`；课名判等：`env.courseKey`；占位课名：`course/naming.realCourse`；时间格式与日期（本地哪一天 `todayIso`、日历加法 `addDays`）：`lib/time`。
- `tests/misc/canon-contract.test.ts`：每条「写法 → 唯一出口」一行规则，别处出现就红（localStorage、UTC 取日期、`sv-SE` 取日期、「未命名」字面量、本机会话号正则）；出口里没这个写法了也红（规则过期）。
- Pyodide 装载：`core/pyodide-runtime` 的 `stageCorePy` + `browserCoreDeps`。
- `npm test` 跑全部 `test:*`，新加测试目录要有对应的 `test:*`，否则红。进度与任务池：`docs/WEB-GOVERNANCE.md`。
