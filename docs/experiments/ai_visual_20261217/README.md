# 问答出图 V0：取舍表 + 评测底座（2026-12-17）

> 规格 `docs/PLAN-ai-visual-20261217.md`，任务单 `docs/TASK-ai-visual-v0-v1-20261217.md`。
> 本页先交**取舍表**（总筹审完再进 V1 设计）；V0 结果表跑完后补在 §3。
> 读过：Obsidian 调研打包 12-13 全文、`RESEARCH-ai-interactive-review-20261213.md`、LecSync 逆向 §9–§11、12-14 实时总结调研 §0/§5/§8/§10/§11、`ai-hub-components-20261216` 分支的 `spec.ts`（D1–D8）与语料统计。
> 已加载 skill：research-sop（本页）；V0/V1 动手前再加载 codebase-design、verification-before-completion、impeccable。

## 0. 先算账：一问到底花多少（12-17 现查价）

OpenRouter `deepseek/deepseek-v4.1-flash`：入 $0.05 / 缓存命中 $0.018 / 出 $0.48（每百万 token，最便宜的服务商；`/api/v1/models` 与 `/endpoints` 12-17 现查，31 个服务端点里 29 个标了 `structured_outputs`）。Jev 一次调用约 $0.0002，**一次最多 20 问、共用一份 state**（`keypoints.py` 文件头、`note_guards.py:2330`）。

| 路线 | 每问输入 / 输出（估） | 每问花费（估） |
|---|---|---|
| ① Jev 一次调用（「要不要图」+ 每个 kind 一问，≤20 问）→ 只有「要」才调 Flash 填 spec | Jev 1 次；Flash 约 2K 缓存 + 1.5K 窗口 / 350 出，只在约 15–30% 的问上跑 | ≈ $0.0003 |
| ② Flash 每问直接选 kind + 填 spec | 约 3K 目录（缓存）+ 1.5K 窗口 / 60（null）–350 出 | ≈ $0.0002–0.0003 |
| ③ spec 塞进现有问答那一次调用（整节课上下文） | 多出目录约 3K（缓存）+ spec 350 出 | ≈ $0.0002 增量 |
| C 档沙盒 HTML（用户点了才出） | 约 2K 入 / 3–6K 出 | ≈ $0.0015–0.003 |

**结论：A/B 档每问都在 $0.0003 上下，三条路线的钱差不到一个数量级。省 token 在这里不是主要矛盾，选路线看准确率和延迟；真正贵的只有两样：整节课上下文（7–18K token）和 C 档长输出。** 所以杠杆按「效果」排序，token 只用来否掉明显浪费的做法。

## 1. 取舍表

省 token：＋＋ 明显 / ＋ 有但小 / 0 无关 / － 更费。效果：对选对率、正确性、延迟、体验的影响。

### 1.1 路由：出不出、出哪个

| # | 做法 | 省 token | 效果 | 采不采 | 理由 |
|---|---|---|---|---|---|
| 1 | **Jev 先判「要不要图」，不要就不调 Flash 出 spec** | ＋（多数问不该出图：真课片段可画率只有 3–11%，comp 分支统计） | 误出率是头号指标（目标 <5%）；Jev 排序稳、绝对阈值不稳（概率压缩在 0.05–0.77） | **采，V0 定阈值** | 阈值用 golden 标，不写死 0.5；Jev 的 state 只放问题 + 窗口（官方：无关内容越多越不准） |
| 2 | Jev 每个 kind 一问、取最高 vs Flash 一次直选 | 0（Jev 一次调用就能问完 15 个 kind） | 未知，就是 V0 要量的 | **V0 A/B** | 任务单原定。Jev 的 kind 准确率从没量过（AUC 0.976 是重点句任务） |
| 3 | 一次调用出答案 + 可空 spec（调研 §9.1） | ＋（少一次往返） | 答案被迫进 JSON：小模型「格式税」最多掉约 60 个百分点（调研 §5）；也断了现在问答的纯文本流式 | **不采，改两步** | 答案照现在的问答流式出；spec 单独一次小调用，只在 Jev 说「要」时跑，和答案并行。偏离调研 §13，理由在此 |
| 4 | 系统提示只带路由选中的 1–3 个 kind 片段 | ＋（省约 2K，缓存后只值 $0.00004） | 候选越少越准（调研 §5「只给 1–2 个候选」）；还能让 strict schema 只用单个 kind，不用 anyOf 联合（中文模型对 oneOf/anyOf 支持差，调研 §8） | **采** | 主要为准确率，不为省钱。提示词顺序：固定规则 → 选中 kind 的片段 → 窗口 → 问题 |
| 5 | `no_fit` 一等公民 + `premise_ok`（前提错先纠正不出图） | 0 | 没出口就硬凑；A2UI 12-11 修的正是「没必要出界面时回纯文字」 | **采** | 拒答率当健康指标：>40% 目录太窄，<5% 在硬凑 |

### 1.2 提示词与输出格式

| # | 做法 | 省 token | 效果 | 采不采 | 理由 |
|---|---|---|---|---|---|
| 6 | 稳定内容在前，吃前缀缓存 | ＋＋（命中价是原价的 36%：$0.018 vs $0.05） | 0 | **采** | 零成本。OpenRouter 跨服务商的缓存命中率要看 `usage` 实测（未核），V0 记 `cached_tokens` |
| 7 | 紧凑 spec 格式（OpenUI Lang / A2UI Express）代替 JSON | ＋（独立复测比压缩 JSON 只省 12–20%，一个 spec 约省 50 token ≈ $0.00002） | －：丢掉服务端 strict 校验；要新解析器；模型没在 DSL 上训练过，位置参数易错 | **不采** | 厂商表最高 −67% 只出现在一格，总量 −47%~−53% 的基线是缩进 JSON（openui.com/docs/openui-lang/benchmarks；moonshotnotes 12-13 指出那是换算、不是各自生成） |
| 8 | 目录提示写成 TS 签名，不贴整份 JSON Schema | ＋（输入侧大头，A2UI Express 省的主要就是这个） | 0 | **采** | strict 调用本身已带 schema，提示词里只放签名 + 每 kind 1 个例子 |
| 9 | 数值全由代码算（均衡点、导数、面积、概率、点阵） | ＋＋（模型不输出点阵） | ＋＋：模型算术不可信 | **采，硬规矩** | 模型只给表达式 / 参数 / 标签 |
| 10 | 引用写句号 `seq`，数字由服务端回填，不让模型抄原文 | ＋ | ＋＋：唯一能抓「自洽但错」的外部真值 | **采** | ChatGPT Intelligent UI 的坑是逻辑错不报错（Thesys 逆向）；comp 分支 D2 已改用 `seq` |
| 11 | 关思考、温度 0、max_tokens ~900 | ＋＋（思考 token 不缩水；A2UI 带思考时节省从 63% 掉到 23%） | 填空任务不需要思考；12-16 实测温度 1 不减乱字、引文失败翻倍 | **采** | C 档另说，V0 量 |
| 12 | 修复最多 1 次，把校验错误原样喂回 | －（只在失败时多一次） | 语义错重试大概率还错；形状 / 接地错能修 | **采** | 修复率 >20% 说明提示词有问题 |

### 1.3 上下文、缓存、复用

| # | 做法 | 省 token | 效果 | 采不采 | 理由 |
|---|---|---|---|---|---|
| 13 | spec 调用只给锚点 ±3 分钟窗口，不给整节课 | ＋＋（7–18K → 约 1.5K） | 讲解的上下文仍给整节课（Owen 12-16 定）；出图只需要老师那几句和数字 | **采** | 与 comp 分支 D4 一致 |
| 14 | spec 存本机线程，旧版本 / 不认识的 kind 退文字 | ＋（重开不重算） | 必需：重开课后页要能还原 | **采** | 存法走 `ThreadPart` 的 `visual` |
| 15 | 跨用户共享 spec 缓存 / 预生成 | ＋（理论上） | 命中率低、draft→final 失效、隐私 | **不采** | 调研 §9.5 已裁 |

### 1.4 渲染与目录

| # | 做法 | 省 token | 效果 | 采不采 | 理由 |
|---|---|---|---|---|---|
| 16 | 通用积木 + 少数精确组件，按注册表增长（R9） | ＋（只发选中 kind） | 覆盖靠组合，不靠每概念一个 | **采**（规格 §1） | A2UI 1.0（12-07 InfoQ）也是「目录内的函数名，不传代码」 |
| 17 | 直接用 json-render（有 Svelte 渲染器）/ A2UI SDK | 0 | 0.x 每版有破坏性变更；json-render `render-ui` 要求每个空字段写 null，多费 token 和重试（Sulat 12-12 实测） | **不采，借模式** | 目录 >20 或要多端时再评估 |
| 18 | `plot` 收表达式（自写安全解析器，白名单函数、限深度） vs 只收闭式 preset | ＋（表达式比点阵短） | 表达式覆盖面广（Owen 要「所有科目」）；闭式更稳 | **plot 收表达式，sd / dist 用 preset** | 调研 §13 这条没裁决，V0 量表达式填对率；不用 `eval` / math.js |
| 19 | C 档：Flash 现写 HTML，沙盒 iframe，用户点了才出 | －－（10 倍输出） | 正确性不可控（单次通过 3.5%）；Claude 自定义图现为 beta、网页和桌面所有用户可用（帮助页 12-17 查） | **采，只按需** | V0 用 20 条量能渲染率；带「AI 现画，可能不准」 |
| 20 | 截图 VLM 判官 | － | 只适合离线抽检，运行时会把对的图改坏（arXiv 2611.38442） | **只离线** | C 档人评可以用 |
| 21 | quiz 错项挂具名误解，答案键代码能验就验 | 0 | 「先猜再看」比光拖滑块深一层（ICAP）；验不过的答案键不出 | **采** | 经济错项来源：学生判对价格方向、判错数量方向（J Econ Educ 2020） |

**和调研不同的地方**：#3（两步，不一次调用）、#18（plot 收表达式）。其余与调研 §13 裁决和 comp 分支 D1–D8 一致。

**总筹 12-17 审定**：#3 两步制批准，另加：spec 自带一行图注 + 引用 `seq`，图挂在答案下面、标「依据：第 N 句」（答案看整节课、spec 只看 ±3 分钟，可能各说各的）；V0 加指标「图与答案矛盾率」（人工抽读）。#18 批准，表达式解析器要有性质测试（白名单函数、限深度和长度、非法输入一律拒不崩），V0 量表达式填对率。其余照表。C 档 V0 只量 20 条能渲染率和人评，不进 V1。

## 2. 附录：同类 7 家（12-17 现查官网 / App Store / 帮助页）

| 产品 | AI 怎么做 | 交互图 / 可视化 | 值得抄 | 该避开 |
|---|---|---|---|---|
| LecSync | 全局 Sync AI：AI SDK v5 `useChat`，15 个工具，卡片就是工具结果；录完自动出纪要 + 复习包；课上能自动弹讨论题（逆向 §10–§11；官网 [lecsync.com/zh](https://www.lecsync.com/zh) 12-17） | 自绘思维导图 2–3 层，点节点回原句（§9.3）；**没见函数图 / 交互组件** | 每个节点挂原句 id；写操作走「提议 → 确认 → 撤销」 | 自动弹窗 |
| Clearly（Gravity Tech） | 录完自动出摘要 + 「考试要点」；AI Tutor 只用你的转录 / 笔记 / 课件回答，会说「没讲过」，可跳回时间点（[指南 2026-07-08](https://clearlynotes.com/guides/chat-with-your-lecture-notes-ai-tutor.html)）；练习题走 Tutor 对话，没有独立闪卡（[对比页 10-23 核](https://clearlynotes.com/turbolearn-vs-clearly.html)） | 未见 | 「没讲过」作为合法回答；考试要点单列 | — |
| Capsu 胶囊笔记 | 脑图 / 闪卡 / 测验 / 讨论助手 / 学习指南，博客写「按需生成」（[10-09](https://capsu.ai/blog/how-to-turn-lecture-recordings-into-study-notes)），FAQ 却写「课后自动生成所有复习内容」（[faq](https://capsu.ai/faq)），两说并存；回答标原文出处、一键存笔记 | 脑图（结构图，非交互计算）；三栏：资料 / 问答 / 生成物 | 闪卡「先答再翻面」；测验后能对错题继续追问、改条件出变式 | 功能铺太宽（论文、seminar…） |
| Verli（Inkvi LLC） | 停止后出摘要（发 Gemini；自动判摘要类型发 OpenAI，[指南](https://verli.app/learn/translate-online-courses)）；能事后问答；有只读 MCP 连接器 | 无 | 隐私页把每个第三方写清楚 | — |
| Transync AI | 会议纪要、关键词 / 上下文；v2.7 加 iOS 小组件和实时活动（[11-13](https://www.transyncai.com/blog/transync-ai-v2-7-new-translation-models-ios-widgets-and-a-redesigned-account-center)） | 无 | — | — |
| JotMe | 「AI Memory」跨会议记术语；纪要、AI 搜索（[jotme.io](https://www.jotme.io/) 12-17） | 无 | — | — |
| BBNotes | 圈选页面内容就问；「引导模式」只给提示、对手写步骤给反馈，不直接给解（[ai-tutor 页](https://bbnotes.app/ai-tutor-for-notes/)）；云模式也用 Soniox | 无图；交互在「圈选 + 手写」 | 提示而不是答案（与调研 §6「直接给答案有害」一致） | — |

**交互出图：7 家都没有。** 能见到的可视化只有思维导图（LecSync、Capsu）。

### 吉祥物（单列，转小球线）

| 产品 | 有没有吉祥物 / 角色 | 用在哪 | 核法 |
|---|---|---|---|
| LecSync | 官网未见 | — | 首页图片清单只有产品截图（12-17 抓 HTML） |
| Clearly | 未见；图标是带星光的话筒 | — | 首页 + App Store 截图（12-17 看了图标和一张截图） |
| Capsu | 未见；logo 是几何胶囊符号 | — | 首页 HTML + `symbol.svg` |
| Verli | 未见（只有文字标） | — | 首页 HTML |
| Transync AI | 未见 | — | 首页 HTML |
| JotMe | 未见（首页用真人头像做演示会议） | — | 首页 HTML |
| BBNotes | 未见；图标是钢笔 B | — | 首页 HTML + 图标 |

**App 内部（加载、空状态）7 家都没核**：都要装 App 或注册才能看到。只凭官网和商店页：同类里**没有一家用吉祥物**，小球是差异点，没有可以照抄的先例，也没有撞款风险。

### 来源可信度

- 产品行为来自各家官网、帮助页和商店页，属于厂商自述，不是我们实测。Capsu 那条有冲突，两说并存。
- 「吉祥物未见」只覆盖官网和商店页。

## 3. V0 评测底座（12-18 搭好，等总筹回「跑」）

### 3.1 golden v1（80 条，只在本机）

文件：`~/.classlive/eval/ai_visual_20261217/golden-v1.json`，由同目录的 `build_golden.py` 生成（题目和标注都写在这个脚本里，上下文按锚点从语料里切，不手抄原文）。语料放在同目录的 `corpus/`，每个文件开头都记了出处 URL 和许可。

| 学科 | 来源 | 许可 |
|---|---|---|
| 经济 | 本机真课 ECON10790 / 10770 / 10730（`ai_hub_20261216/sessions/` 的逐句，原 seq，带 ASR 错字） | 课堂原文，不外传 |
| 物理 | Open Yale PHYS 200 L2、L17 | CC BY-NC-SA 3.0 |
| 数学 | MIT OCW 18.01（2006）L1、L11、L12 | CC BY-NC-SA 4.0 |
| 统计 | MIT OCW 18.650（2016）L3、L4 | CC BY-NC-SA 4.0 |
| 计算机 | MIT OCW 6.006（2011）L3、L16 | CC BY-NC-SA 4.0 |
| 生物 | Open Yale EEB 122 L4、L26 | CC BY-NC-SA 3.0 |
| 历史 | Open Yale HIST 202 L8、L16 | CC BY-NC-SA 3.0 |
| 法律 | U Iowa Pressbooks《Business Law, Ethics, and Sustainability》第 11 章，**是教材正文，不是讲座转写**：找到的公开法律讲座转写要么没有 CC 许可，要么挡脚本抓取（OpenLearn 返回 403） | CC BY-NC-SA 4.0 |

- 每科 10 条，合计该出图 55、不该出 25，其中 9 条是前提错的问题。按规则 2，前提错的题期望 fit=false，并在 reason 里指出错在哪。
- 该出图的 55 条，最合适的 kind 分布：plot 13、steps 13、compare 14、flow 6、formula 5、quiz 4。每条还标了「可接受的 kind」，选对率按这个集合判。
- sym：6 条标了期望的记号（θ、φ / ω、x₀、μ / σ）。play：标了 yes / no / any，只有标 yes / no 的题计分。
- 有 7 条标注有争议，记为 `soft`（两种做法都说得通，例如原文没给函数、只问 AC 和 MC 的关系）。报表另给一份去掉这 7 条的结果。
- 上下文中位 15 句 / 约 1 160 字符。题目和标注都是我写的，后面要换一批题复核，免得只在自己出的题上分数好看。

### 3.2 跑量器

```
python3 scripts/ai_visual_eval.py bundle     # TS 打包系统提示 + strict schema（与 registry 同源）
python3 scripts/ai_visual_eval.py plan       # 精确调用次数 + 估价（不联网）
python3 scripts/ai_visual_eval.py selftest   # 满分 / 全不出两份假回包，验判分器（不联网）
python3 scripts/ai_visual_eval.py run --arm jev|flash|html --name <跑次> --yes   # 花钱，等总筹回「跑」
python3 scripts/ai_visual_eval.py render runs/<跑次>.jsonl                       # C 档离线渲染 + 截图
node --import tsx web/scripts/visual-eval.ts score <golden> <run.jsonl>… [--tau 0.5]
node --import tsx web/scripts/visual-eval.ts review <golden> <run.jsonl> <out.md>   # 人工抽读单
```

- 提示词、schema、用户消息格式和判分全部取自 `web/src/lib/visual/registry.ts`（`promptFor` / `responseSchema` / `userFor` / `parseResponse`），和 V2 上线用的是同一套。Python 端的 `user_for` 和 TS 的 `userFor` 在 80 条上逐字一致。
- 判分器自检：满分回包得到选对 55/55、误出 0/25、spec 通过 55/55；全不出的回包得到漏出 55/55。
- ① Jev：每题调 1 次 `/v1/jev`，问 7 个问题：要不要出图，加上 6 种图各问一句「这种图最合适吗」。FIT ≥ τ 才出图，出的是得分最高的那种。另报 AUC，以及在本集上挑出的最佳阈值（偏乐观）。
- ② Flash：一次调用同时选 kind、填 spec，用 `json_schema` strict。①+② 的组合在离线算：Jev 判要出图，才采用 Flash 的结果；同时报能省下多少次 Flash 调用。
- C 档：从 20 条该出图的题生成单文件 HTML，放进无头 Edge 渲染，拦掉一切网络请求，用来检验「单文件」是否成立。记录页面报错、控制台错误、外链请求、截断，并截图给人评。
- 指标：选对率、选中最合适 kind 的比例、漏出率、误出率（其中前提错的题单列）、spec 通过率、端到端可用率、sym / play 用对率、next 条数分布、总延迟、token、每问花费、上游分布。「next 是否相关、短、能答」「图和原文矛盾吗」两项用 review 单人工看。

### 3.3 调用次数与估价（`plan` 输出）

| 档 | 调用 | 输入 token（估） | 输出 token（估） |
|---|---|---|---|
| ① Jev | 80 | — | — |
| ② Flash 一次调用 | 80 | 约 44 万（系统提示约 1.9k + schema 约 3.2k + 用户约 0.4k，按每次都把 schema 算进提示词，偏宽） | 约 7.2 万（max_tokens 2000） |
| C 档 HTML | 20 | 约 1 万 | 约 8 万（max_tokens 6000） |
| 合计 | **180** | | |

- 估价：$0.15（全由 inference-net 接单）到 $0.33（全由 together 接单）；输出全部打满 max_tokens 时上限 $0.49。预算闸 $1。价格是 12-18 从 OpenRouter endpoints 接口查的，Jev 按每次约 $0.0002 计。
- 只用 test key，经 Worker 发出，带 `X-ClassLive-Route: openrouter` 和 `X-ClassLive-Effort: off`。回包头 `x-classlive-up` 一旦出现 deepseek，立刻停跑。

### 3.4 已知偏差（跑之前就知道的）

- **`require_parameters` 发不出去**（12-18 已在 Worker 补齐、待部署，见 §4.2）：Worker 的 `orChatBody` 会把整个 `provider` 换成自己的顺序（inference-net → crusoe → together，`allow_fallbacks: true`），客户端带的 `require_parameters` 被丢掉。12-18 查过，这三家都标了 `structured_outputs`；但 OpenRouter 改派时，有可能派到 31 家里没标这一项的 2 家。所以每条回包都记下实际接单的供应商；遇到不支持的，由 spec 校验兜住。要补齐这一项，得改 Worker，不在本线范围。
- **没有首字延迟**：forced openrouter 这条路走非流式，表里的首字延迟就是总耗时。
- 题目是我自己出、自己标的，同 12-15 那轮的教训：要另找一批题复核。

## 4. V0 结果

### 4.1 ① Jev（12-18 跑完：80/80 成功，约 $0.016，中位 186 ms / p90 218 ms）

每题调 1 次 `/v1/jev`，问 7 个问题：要不要出图，加上 6 种图各问一句「这种图最合适吗」。

| 阈值（FIT ≥ τ 才出图） | 选对率 | 选中最合适 | 漏出 | 误出 | 前提错的题出了图 |
|---|---|---|---|---|---|
| 0.5 | 33/55（60%） | 28/55（51%） | 16/55（29%） | 5/25（20%） | 3/9 |
| 0.3 | 46/55（84%） | 40/55（73%） | 1/55（2%） | 14/25（56%） | 8/9 |

- FIT 概率的 AUC 为 **0.849**（该出图 vs 不该出图）。在本集上挑出的最佳阈值是 0.25，出 / 不出判对 66/80；这是在同一批题上挑的，偏乐观。
- 不管 FIT、只看 6 种图里得分最高的那种：47/55（85%）落在可接受集合里。
- **结论：Jev 选 kind 还算可以，但判不出前提错，不能单独拿来决定出不出图。** 阈值放松到漏出很少时，9 条前提错有 8 条出了图；阈值收紧，又漏掉近三成该出图的题。Jev 只能当辅助信号，出不出图要由 Flash 自己判（规则 2）。

### 4.2 Flash 与 C 档：等 Worker 补齐「测试码点名 openrouter」后再跑

12-18 冒烟时发现 `/v1/chat/completions` 的点名只认 deepseek / cc / opencode，`X-ClassLive-Route: openrouter` 被忽略，那 1 次落到了 DeepSeek 官方。停跑闸当场触发，后面没再发。用的是 test key，6392 入 / 1525 出。总筹定方案 B：在 Worker 里给测试码加上点名 openrouter，并把 `require_parameters` 合并进去（真用户路径逐字不变）；部署后照 §3 原方案跑。不改走 CC，因为 CC 不保证支持 json_schema，量出来的不是 V2 要走的路。
