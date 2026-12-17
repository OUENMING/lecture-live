# 课程页 AI 伴学（小球 + 侧栏）：形态与接线 —— 第二刀的规格底稿

> 2026-12-17 总筹。Owen 定的：小球会主动冒一行（灵动岛式三档），点开是侧栏（仿 Edge Copilot，能问）；小球长相 / 细节以后再定。
> 调研与示意图：Obsidian `Projects/ClassLive-AI小球展开形态-调研-20261217.md`。本文件只管「怎么接、谁负责、能不能用」。

## 1. 一个模块，三处用

| 页 | 小球 | 展开成什么 | 内容 |
|---|---|---|---|
| 上课页 `routes/class` | 右下（字幕不挡） | 桌面：推开式侧栏（就是现在的 `Rail`）；<860 px：底部抽屉（现在手机上没有总结，这次补上） | 时间线：课前回顾 → 章节卡 → 你的问答；筛选「全部 / 我的标记」 |
| 课后页 `routes/after` | 同上 | 同一个侧栏 | 时间线：全部章节（已结束）+ 问答；**「问」标签页删掉**（只留一个出口） |
| 首页 `routes/+page` | 无 | ChatGPT 式整页（后做） | 侧栏右上「⤢」带着同一条线程过去 |

模块落在 `web/src/lib/companion/`（D8：AI 只在 TS 端，引擎不动）：

- `orb.ts` —— 纯函数 `orbState(signals) → 'listen'|'caught'|'think'|'talk'|'doze'|'off'`、`peekPolicy(events, now, prefs) → peek | null`。全部单测。
- `Orb.svelte` —— 只管长相，吃 `state`；长相用哪个库见 §5，换库只换这一个文件。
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

| 候选 | 许可 / 维护 | 框架 | 体积 | CPU（无头、56+120 px 两颗、20 s） | 可爱度 |
|---|---|---|---|---|---|
| ⭐ **ai-orb**（webkubor，4.0.0） | MIT · 单人维护 · ★2 · 12-11 还在更 | 无框架（一个 class，官方 Vue 封装才 3 KB，Svelte 同理） | 核心 ~7 KB gz，生灵 +3.8 KB | 10–16%，和我们自己的 CSS 球（16%）同档 | 高：8 个物种 / 8 种表情 / 眼睛跟光标 / 戳一下回弹；状态 idle·thinking·working·asking·done·error 正好对上 |
| bot-avatars（libraries.dev） | MIT · ★5.5k · 12-15 还在更 | **只有 React**（引擎是 TS，要自己包） | 解包 380 KB | 27–31%，约前者 2 倍（每帧 JS 画 canvas） | 高：3D 毛绒 / 可传 SVG 轮廓（能画菠萝）；只有 3 个状态 |
| 自己写 CSS | — | — | 0 | 16% | 低，表情全得自己画 |
| WebGL 语音球（ElevenLabs / orbloom / OrbKit 等） | MIT 为主 | React + three / WebGL | 大 | 常驻 GPU | 抽象，不可爱；不选 |
| Vercel AI Elements Persona（Rive） | Apache-2.0 | React + Rive 运行时 | 大 | — | 有 asleep 态但要 Rive；不选 |

推荐 **ai-orb**：零依赖、和我们的状态表对得上、CPU 不比自写 CSS 高。风险是单人维护 → **钉版本、把用到的源码连 LICENSE 拷进 `lib/companion/vendor/`**，不跟 npm 自动升。它自带的 `widget`（球 → 提示胶囊 → 对话面板）**不用**，面板是我们自己的 Rail。
无头 CPU 是软件渲染，偏高、只能横比；接进上课页前用真 Edge 再量一次，预算 = 不高于现在电平条的开销。

## 6. 分几刀做（第二刀内部顺序）

1. `orb.ts` 纯函数 + 单测；`Orb.svelte` 接 ai-orb；上课页小球 + 冒泡（只接「章节讲完」）。
2. `Rail` 改时间线 + 手机抽屉；`AskPanel` 拆成 Timeline / Composer；课后页删「问」标签。
3. 课上能问（§4 三条）+ 离开回来冒泡 + 下课冒泡。
4. 首页 ChatGPT 页（跨课问要 Worker 新 scope，另起规格）。

验收：`peekPolicy` 每条规则红检；375 / 1280 截图无遮字幕；减少动态效果下不动；真 Edge 量 CPU；遥测 `companion_peek_shown/opened/ignored`、`ask.surface=class`（先进白名单）。
