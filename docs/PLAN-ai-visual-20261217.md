# 问答出图（交互组件）：覆盖所有科目的规格底稿

> 2026-12-17 总筹。**Owen 12-17 定**：能出图要「组件尽可能多、覆盖尽可能广、适配所有科目和课程」，因为用的人不止自己；由模型判断什么时候出、出什么；打磨好再上。
> 本文件取代 `PLAN-ai-hub-20261213.md` 里 P3「只做 sd + plot + no_fit」的范围（那是按 Owen 自己的经济课定的）。旧调研 Obsidian `Projects/ClassLive-AI交互组件与学习记忆-调研打包-20261213.md` §9–§10 仍是底子：数值代码算、校验三层、修复最多 1 次、`no_fit` 一等公民、不预生成、不跨用户共享。
> 改动点只有两条：① 从「几个专用组件」改成「**一套通用积木 + 少数精确组件**」，靠组合覆盖科目；② 自由生成（沙盒 HTML）从「二期」提前成第三档，**用户点了才出**。理由见 §1；要用实测（§5 V0）证明第三档值得。

## 1. 业界怎么做到「什么科目都能画」（12-17 查）

| 做法 | 谁 | 怎么覆盖面广 | 代价 |
|---|---|---|---|
| 固定专用组件 | ChatGPT 学习互动图（2026-03-10，70+ 个数理概念）[openai.com/index/new-ways-to-learn-math-and-science-in-chatgpt](https://openai.com/index/new-ways-to-learn-math-and-science-in-chatgpt/) | 一个概念一个组件 | 覆盖窄，加一个写一个 |
| **通用积木 + 模型组合** | ChatGPT Intelligent UI（2026-10-07：「原生可流式组件库 + 编译器」）[openai.com/index/gpt-6-for-everyone](https://openai.com/index/gpt-6-for-everyone)；Google A2UI 1.0（2026-11-11，基础目录 18 个通用积木，模型每次自己拼）[developers.googleblog.com](http://developers.googleblog.com/en/a2ui-10-build-delightful-fast-reliable-agentic-experiences)；json-render / OpenUI（Zod 写组件，**系统提示由组件表自动生成，加组件 = 加一行注册**）[openui.com 报告 2026-06-10](https://www.openui.com/blog/state-of-generative-ui-report) | 积木与科目无关，组合出各科的图 | 积木要做得通用、好看 |
| 自由生成 HTML 放沙盒 | Claude 自定义图（2026-03-12，用 HTML 现画，模型自己决定何时画）[claude.com/blog/claude-builds-visuals](https://claude.com/blog/claude-builds-visuals)；Gemini dynamic view（强模型 + 后处理） | 什么都能画 | 慢、贵、要强模型；正确性 / 风格不可控；要沙盒 |

结论：大厂都是**三档并存**（CopilotKit 把这三档并列成同一套里的不同原语：[docs.copilotkit.ai](https://docs.copilotkit.ai/concepts/generative-ui-overview)）。我们照做：

- **A 精确组件**（手写，数值全部代码算，可断言对错）：理工经管的量化图。
- **B 通用积木**（声明式 spec，模型只拼和填字）：所有科目的「关系 / 过程 / 比较 / 自测」。
- **C 沙盒自由图**（强模型现写 HTML，`<iframe sandbox="allow-scripts" srcdoc>`，无同源、无网络）：A、B 都画不了的长尾（模拟、动画），**只在用户点「做成互动图」时出**，带「AI 现画，可能不准」。沙盒做法照 MCP Apps / A2UI 的 `srcdoc` + 不给 `allow-same-origin`（[a2ui.org/guides/mcp-apps-in-a2ui](https://a2ui.org/guides/mcp-apps-in-a2ui/)）。

## 2. 组件目录（第一批，按「哪种理解」分，不按科目分）

| 档 | kind | 管什么 | 典型科目 |
|---|---|---|---|
| A | `plot` | 任意函数 + 参数滑块；切线 / 面积 / 交点是图层（表达式用安全解析器，不用 `eval`） | 数学、经济、物理、工程 |
| A | `formula` | 公式计算器：变量滑块 → 代码算结果 + 单位 | 理化、金融、统计 |
| A | `sd` | 供需（shift / along / incidence） | 经济 |
| A | `dist` | 分布 pdf/cdf + 尾部阴影 | 统计、心理、社科方法 |
| A | `chart` | 给数据画柱 / 线 / 饼（数据必须来自课上原文或课件，带引用） | 全科 |
| B | `flow` | 流程 / 因果链（可分支） | 法律程序、生物过程、CS 算法、历史因果 |
| B | `cycle` | 循环过程 | 生物、经济周期、地理 |
| B | `tree` | 层级 / 分类 / 构成要件 | 法学、生物分类、概念拆解 |
| B | `map` | 概念关系图（节点 + 带标签的边） | 全科 |
| B | `timeline` | 时间线 | 历史、文学、科技史 |
| B | `compare` | 对比表 / 2×2 矩阵 / 正反 | 全科 |
| B | `steps` | 逐步推导 / 例题（每步可展开；数值步由代码核） | 理工、会计 |
| B | `quiz` | 选择题（错项挂常见误解）/ 先猜再看 | 全科 |
| B | `cards` | 记忆卡（术语 ↔ 解释，双语） | 全科、语言 |
| — | `no_fit` | 不适合画 → 只给文字 | — |

每个 kind 的 spec 都带 `v`、`kind`、双语标题、`refs`（R1，点回原句），上限见 §4。积木靠组合：一条回答可以是 `[text, flow, quiz]`。**目录只靠注册增长**（R9：`kind → {组件, zod schema, 版本, 提示词片段}`；系统提示由注册表生成），第一批之后按「这图不对 / 没出图但该出」的反馈和语料统计加。

## 3. 怎么判断出不出、出哪个（调教）

1. **路由**：Jev 对每个 kind 问一次「这个问题用 X 讲最清楚吗」，取最高 + 阈值用 golden 校准（不写死 0.5，旧调研 §5 实测压缩分布）。也测「一次调用里让 Flash 直接选」，哪个准用哪个。
2. **填参**：结构化输出（OpenRouter `json_schema` strict + `require_parameters`；12-17 查我们用的 DeepSeek Flash 服务商都标了支持，要实测）。数值一律代码算。
3. **校验三层**（形状 / 引用接地 / 语义断言）→ 修复最多 1 次 → 不行退文字。
4. **C 档**：强模型；生成后在无头浏览器里能渲染、不报错、不超尺寸才给用户（离线评测时跑；线上先只做静态检查）。模型 Owen 12-17 定先用 DeepSeek V4.1 Flash（不用 Pro），V0 实测不够再议。
5. **评测集要跨科目**：至少 8 个学科各 10 条（经济 / 数学 / 统计 / 物理或工程 / 生物 / 法律 / 历史或社科 / 计算机），每条标「该出哪个 kind / 不该出」。我们真课语料偏经济，其余学科用公开讲座转写补（注明来源与许可，不进公开仓库）。指标：选对率、`false_render_rate`（不该出却出了）、漏出率、渲染失败率、人评「看懂没」。

## 4. 硬边界

- 不执行模型写的代码 —— **C 档例外，只在沙盒 iframe 里**：`sandbox="allow-scripts"`、不给 `allow-same-origin`、CSP `default-src 'none'`、不许网络、只 `postMessage` 回尺寸。
- spec ≤ 约 800 token；节点 / 点数 / 行数设上限；数值范围钳制并回报。
- 无障碍：图 `role="img"` + 文字摘要；滑块键盘可调；色盲安全；深浅色走 `tokens.css`；减弱动效不动。
- 规格随问答存本机线程（R3 parts 的 `visual` 类型，旧版本 / 不认识的 kind 退文字）。
- 问答不走 DeepSeek 官方 API（测试期）；实验只用 test1 码；花钱前报模型与次数。

## 5. 顺序（独立一条线，和小球那条并行）

| 步 | 做什么 | 交付 / 判据 | 约 |
|---|---|---|---|
| **V0 评测底座** | 跨 8 学科 golden 80 条 + 跑量器；实测结构化输出、Jev 路由 vs Flash 直选；C 档用 1 个强模型试 20 条看能不能用 | 选对率 / 误出率基线；C 档值不值 | 1.5–2 天，几十美分以内（先报数） |
| **V1 组件库 + 图廊页** | `web/src/lib/visual/`：注册表、`Visual.svelte` 分发、A 档 `plot`/`formula`、B 档 `flow`/`compare`/`steps`/`quiz` 先 6 个；一个不接模型的图廊页（每个 kind 的样例 spec，深浅色 / 375 / 1280 截图） | autofixer 0、`npm run check` 0、每个 kind 有 spec 校验单测 | 3–4 天 |
| **V2 接上问答** | Worker `ask` 返回可空 visual；校验三层 + 修复 1 次；课后页现有问答面板渲染 `visual` part（以后时间线直接复用同一个 `Visual.svelte`） | golden 上选对率 / 误出率达 V0 定的线；冒烟 | 2–3 天 |
| V3 补齐第一批 | 剩下的 A/B kind（`sd`/`dist`/`chart`/`cycle`/`tree`/`map`/`timeline`/`cards`） | 同 V1 | 3–4 天 |
| V4 C 档沙盒 | 「做成互动图」按钮 → 强模型 → 沙盒 iframe | 安全自测（逃逸 / 网络 / 尺寸）+ 20 条人评 | 2–3 天 |
| V5 课上能问时出图 | 跟小球第二刀第 4 步一起 | — | — |
| 持续 | 「这图不对」一键进 golden；每周看误出率，按缺口加 kind | — | — |

**和小球那条线的接缝**：只有 `Visual.svelte`（输入一个 visual part，输出图）。小球线做时间线时把它放进去，不改它。两条线不碰同一个文件，除了 `lib/ai/thread.ts` 的 `ThreadPart` 加一个 `visual` 类型 —— 归这条线改，小球线只读。
