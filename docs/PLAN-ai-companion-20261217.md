# 课程页 AI 伴学（小球 + 侧栏）：形态与接线 —— 第二刀的规格底稿

> 2026-12-17 总筹。Owen 定的：小球会主动冒一行（灵动岛式三档），点开是侧栏（仿 Edge Copilot，能问）；小球长相 / 细节以后再定。
> 调研与示意图：Obsidian `Projects/ClassLive-AI小球展开形态-调研-20261217.md`。本文件只管「怎么接、谁负责、能不能用」。

## 1. 一个模块，三处用

| 页 | 小球 | 展开成什么 | 内容 |
|---|---|---|---|
| 上课页 `routes/class` | 右下（字幕不挡） | 桌面：推开式侧栏（就是现在的 `Rail`）；<860 px：底部抽屉（现在手机上没有总结，这次补上） | 时间线：课前回顾 → 章节卡 → 你的问答；筛选「全部 / 我的标记」 |
| 课后页 `routes/after` | 同上 | 同一个侧栏 | 时间线：全部章节（已结束）+ 问答；**「问」标签页删掉**（只留一个出口） |
| 首页 `routes/+page` | **吉祥物团子**放在问候语旁（Owen 12-17），会动、可点、跟着问候语换表情（`why`：now / due / first / back…） | ChatGPT 式整页（后做） | 侧栏右上「⤢」带着同一条线程过去 |

模块落在 `web/src/lib/companion/`（D8：AI 只在 TS 端，引擎不动）：

- `orb.ts` —— 纯函数 `orbState(signals) → 'listen'|'caught'|'think'|'talk'|'doze'|'off'`、`peekPolicy(events, now, prefs) → peek | null`。全部单测。
- `Mascot.svelte` —— 团子本体（§5：Aora 引擎 + 颜色偏好 + 懒加载 + 减弱动效 / 自动暂停），首页、小球、加载 / 被拒 / 空状态都用它；`Orb.svelte` 只是「Mascot + 冒泡位置」。
- `Peek.svelte` —— 一行胶囊，贴小球（anchor positioning 渐进增强，旧浏览器固定在小球左边）。
- `Timeline.svelte` + `Composer.svelte` —— 从 `AskPanel.svelte`（568 行）拆出来；章节卡复用 `lib/ui/ChapterList` 的条目渲染。
- 引擎照用：`lib/ai/ask.ts`、`thread.ts`（线程按 session_id 存本机 `cl-hub` 库）。

## 2. 信号从哪来（全是现成的，不新开轮询）

| 小球要知道 | 现成来源 | 怎么接 |
|---|---|---|
| 新的一章讲完 | 上课页每 20 s `api.getSummary` → `chapters`；`SummaryChapter.closed` false→true | 比较前后两次的 `closed` 章 idx |
| 老师在不在讲 | `sess.level`（电平条同一个数） | 降到 ≤10 Hz 写 CSS 变量，别每帧重绘 |
| 暂停 / 没声 / 断线 | `sess.paused`、`status.ts` 的阶段 | 打盹 / 灰掉 |
| 你按了标记 | `marks` | 点一下头，不冒泡 |
| 老师说的截止 / 作业 | `DutyDesk`（summary.duties） | **只亮数字，不冒泡**（RESEARCH-reminders-20261209：课上不打断） |
| 离开回来 | `onVisibility` 的 hiddenAt | 离开期间有新章 → 冒「你离开 4 分钟，错过第 3 章」；`backAsk`（≥90 s 问还在不在上课）优先，答完再冒 |
| 回答中 | `askSession` 进行中 | 想 → 说 |

**分工边界**：学习内容走小球；系统 / 设备状态（断网、麦克风、额度、小窗）继续走 `ClassBanner`，小球只跟着变灰，不抢横幅的活。

## 3. 冒泡规则（`peekPolicy`）

- 只在三个点开口：章节讲完、离开回来、下课（接 P2a 的「生成笔记」）。
- 侧栏开着 / 你正在打字 / 弹窗在 → 不冒，记成未读点。
- 两次冒泡至少隔 N 分钟（N 上线前用真课 summary 量章节间隔再定）；连续 3 次没理 → 只亮点，并说一次。
- 设置三档（放「更多」）：主动 / 只亮点 / 安静。`aria-live="polite"` 读出那一行。
- 小窗（PiP）里不放小球。

## 4. 课上能不能问 —— 能，后端基本现成

- Worker `ai-ask.js` 的 `loadAskContext` 已经支持没结束的课：「上课中每问现读、不写缓存」。
- 要补的：
  1. 网页 `askSession` 现在写死 `surface: 'after'` → 加 `'class'`；Worker 目前不读 surface，补进遥测。
  2. `ASK_SYSTEM` 开头是「你是课后学习助手」→ 改成课上 / 课后通用；改一次前缀缓存全失效一次（已知代价）。
  3. 只认已上传的句子（网页 10 句一批上传）→ 最新几十秒可能还没进去；输入框上方显示「参考到 31:05」，不假装全知道。
- 成本：每问照课后价（Together 1214，约 $0.0001/问）；课上每问现读 R2，一小时约百来个对象，离 1000 子请求上限远。
- 课上前缀缓存：转录只在尾部变长，前面那段照样命中（`</transcript>` 在后）。

## 5. 小球用哪个开源库（2026-12-17 实测，Edge 无头）

Owen 12-17 从 9 个候选里按审美选出两个：**Aora Bot**、**Livelings**（ai-orb / bot-avatars / Wobnimo 等落选，比较页与 CPU 数据在 Obsidian 调研笔记）。二选一待定。

| | **Aora Bot**（sam70361/aora-bot） | **Livelings 活宝**（makerjackie/livelings） |
|---|---|---|
| 许可 | 代码**和角色设计**都 MIT，能当我们自己的形象；只有「Aora Bot」名字/标志受商标约束 | 代码 MIT；7 个角色 CC BY 4.0 要署名，且**不许当成自家品牌吉祥物**；自己做的角色归自己 |
| 维护 | ★725，34 次提交，npm 0.1→0.3（11-04 到 11-25），文档站齐全 | ★11，仓库只有 10-23 一天的 4 次提交；**不上 npm**，官方说法是把 `src/engine` + `src/characters` 拷进项目 |
| 菠萝 | **现成**：夏日主题 `sm-pineapple`，状态全套 | 没有；要写一个角色文件（~10 KB TS，官方 skill 能帮着写） |
| 状态 | 44 个：idle / listening / thinking / speaking / sleeping / drowsy / happy / celebrate / confused … | 7 个循环（idle / thinking / working / waiting / blocked / listening / sleep）+ 21 个一次性反应（nod / yawn / done …） |
| 绘制 | SVG，全页一个 rAF 循环；`auto-pause`（隐藏 / 滚出视口停）；`reduced-motion` 只画一帧 | 2D canvas 软体；全页一个循环、滚出视口自动停；`reduced-motion` 只减小动作 |
| 体积 | 按需打包：核心 ~135 KB gz + 夏日主题 ~35 KB（CDN 整包 131 KB gz，**大陆打不开**，打包进来不受影响） | ~45 KB gz |
| 浅色 / 深色 | 跟页面 `color-scheme` 自动换墨色 | 固定调色板，浅色页要自己挑色（未测） |
| CPU（无头，2 颗） | ~19% | ~25% |

**Owen 12-17 定：Aora 引擎 + 原版团子 `mochi`，纯色，不加叶子 / 菠萝格纹 / 毛绒；颜色待定**（配色板截图在 Obsidian `attachments/classlive-orb-20261217/colors.png`）。活泼感靠引擎自带的：`antics`（发呆久了偶尔蹦 / 转）、`followTarget`（眼睛跟鼠标）、`emphasis`（悬停眼睛放大）、点一下 `bounce` + 短暂 `happy`。
- **用户换色**（Owen 12-17）：默认 `butter`（奶黄），6 个预设只用 Aora 自带色（浅色 / 深色自动调墨色）：butter / blush / sky / lilac / meadow / cream；不开自由取色（自定义色不跟浅深模式）。存本机 `cl.orb.color`，走 `#lib/store/local`；入口放小球面板标题栏。
- **团子还用在哪**（Aora「场景」思路，同屏只一只在动）：第二刀 = 上课小球 + 面板打开时小球缩进面板标题当头像、用表情表示「在找 / 在写答案」（替掉问答那行的转圈，不再另放一只）；顺手 = 课后「笔记在写」卡（`writing`，知道进度才画 HUD 环）、额度用完 / 被拒（`refusing`）；以后 = 首页空状态（`drowsy`）、笔记写好撒一次花（`celebrate`）。不放：字幕区、按钮里的「正在存…」、网断 / 没声音横幅（小球只变灰）。示意页截图 Obsidian `attachments/classlive-orb-20261217/picker.png`。
- **用引擎不用元素**：`<aora-bot>` 的 `shape` 只认内置 id（自定义形状会被退回 mochi），所以 `Orb.svelte` 直接调 `@aora-bot/engine` 的 `createCharacter` + `getInkVars`（元素本身也只是这层，~200 行）。
- **状态仲裁用它现成的** `createArbiter`（`@aora-bot/engine/agent`，不碰 DOM）：多个来源（字幕、章节、问答、系统）各报一个 session，按优先级 + 最短显示时长 + 一次性事件 TTL 合成一张脸；静默来源出错时才露脸。§3 的 `peekPolicy` 只管冒不冒泡，表情交给它，不自己写状态机。
- 试过没要的：头顶叶子（`defineShapeWithProps`）、2D 毛绒滤镜（CPU +3 点）、Livelings「菠萝包团子」（原型在 Obsidian 第七轮）。
- 它的「场景 / 卡册」（`@aora-bot/react`、`@aora-bot/surfaces`）只有 React，抄思路（活动行、HUD 进度环、群组头像）不抄代码。

落地：钉 `@aora-bot/engine` 版本、用动态 import 只拉核心（~135 KB gz，不带节日主题）、懒加载不挡首屏；接上课页前用真 Edge 再量 CPU。配色板源码 `attachments/classlive-orb-20261217/colors.js`（用的就是上面这几个 API）。

## 6. 分几刀做（第二刀内部顺序，Owen 12-17 同意「先做组件」）

1. **团子组件 + 首页落地**：`Mascot.svelte`（引擎懒加载、换色、`createArbiter` 映射表、减弱动效）+ 首页问候语旁的吉祥物；同一刀修首页 `.say` 那行的视觉平衡（见下）。首页不在上课链路上，最安全；顺手在真 Edge 量 CPU、看分包体积。
2. 上课页小球 + 冒泡（只接「章节讲完」）+ `orb.ts`（`peekPolicy` 纯函数 + 单测）。
3. `Rail` 改时间线 + 手机抽屉；`AskPanel` 拆成 Timeline / Composer（「正在找」用小球表情）；课后页删「问」标签；顺手修 P2a 留下的两处（课后页浅色不切、375 宽下课卡 Tab 跑出对话框）。
4. **交互组件 P3（`sd` → `plot`+切线 → `no_fit`）+ 课上能问（§4 三条）一起上**：组件长在时间线里（同 Claude / ChatGPT 的做法：图在对话里、不另开面板），所以排在时间线之后；两件都要改问答提示词，合成一次改、一次 golden、前缀缓存只失效一次。+ 离开回来 / 下课冒泡。
5. 团子进加载 / 被拒 / 空状态（笔记在写卡、钱包空、首页空状态、笔记写好撒花）。
6. 首页 ChatGPT 页（跨课问要 Worker 新 scope，另起规格）；`dist` 等统计课语料。

**P3-0 现在就能并行（只碰评测与 Worker，不碰界面）**：① 从真课 ECON10790 / 10770 可画窗口挑 40 条「该出图 / 不该出图」golden；② 用 test1 走 OpenRouter 测结构化输出（12-17 查：我们问答用的 `together/spot`、`modelrun/fp4` 及兜底 `inference-net/fp8`、`crusoe/fp8` 都标了 `structured_outputs`，原调研「strict 只有官方 /beta」的卡点不再成立，要实测）；③ 量 Jev 选组件准不准。结果决定 P3 做不做、先做哪个 kind。花钱前报模型与次数（估 80–120 次、几分钱）。

**首页待改（Owen 12-17 记，随第 1 步一起改）**：问候语下面那句 `.say`（`lib/desk/greet.ts` 的 `line`，如「今天上哪门课？」「该上 X 了」）视觉上「突出来、不平衡」——字号 `--fs-l`、`max-width: 32em`、上距 12 px，和大标题、下面开课框的对齐 / 字重 / 间距关系要重看；吉祥物放进来后整块一起排。

验收：`peekPolicy` 每条规则红检；375 / 1280 截图无遮字幕；减少动态效果下不动；真 Edge 量 CPU；遥测 `companion_peek_shown/opened/ignored`、`ask.surface=class`（先进白名单）。
