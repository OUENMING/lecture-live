# 课后 AI 中心：预留与待办（2026-12-13，Owen 定方向）

**定位（Owen 12-13 原话归纳）**：主战场在**下课以后**。用户来搜笔记、搜知识点，或者直接向 AI 提问，都在一个入口里完成，用它**取代现在的搜索**：既能搜资料，也能问问题，还能生成笔记、复习卡之类。课上怎么用以后再说。
**这一份管什么**：①现在的基础架构要为它预留哪些东西（只留**事后改起来贵**的）；②分阶段待办。
**不重复的东西**：调研结论读 `RESEARCH-ai-interactive-review-20261213.md`（仓库对照与回源抽查）；检索选型读 `PLAN-roadmap.md` §2.3–§2.5（09-28：子串 / grep 优先，中文用 bigram 修 FTS5，这个规模不上向量库）。
**调研方向是基线**（Owen 2026-12-16）：做法照调研结论来；要偏离，先写清理由和实测对比、经总筹同意，只有效果更好才改。AI 中心的模型调用不走 DeepSeek 官方 API（走 CommandCode；兜底 OpenRouter）；实时翻译等其他链路不受此限。
**顺序**（Owen 2026-12-16 批）：v0 搜+问 → P2 生成（笔记改用户点了才生成）→ P3 只做 sd + plot + no_fit（真课 40 节可画窗口仅 3–11%，集中在 ECON10790/10770；dist 待统计课语料）。
**终局入口**（Owen 2026-12-16 提、12-16 晚定两处、待第二刀细化）：**首页做一个专门的 AI 界面**（全屏问答）；**上课页放同一个动态小球当「上课陪伴助手」，实时总结也从这个球里出来**（取代现在的总结入口；课上能问什么、何时开口，第二刀细化）。笔记库 / 课后页角落同样一个**动态小头像**（参照 Grok 语音模式那种会动的球；建议做成会动的菠萝，呼应对外名 Pineapple），待机 / 思考 / 回答三态动画；点开展开成网页版 ChatGPT 式全屏问答（左对话列表，中间问答，范围可切：这节 / 这门课 / 全部笔记）。借鉴：OrbKit 着色器球（MIT，WebGL 与框架无关，可移植）、ElevenLabs UI Orb（MIT，React，只借样式）、assistant-ui AssistantModal（交互）。头像参考（Owen 12-16 给，GitHub API 12-16 查）：jeremy-prt/bloub（MIT 2.1k★，**仿 x.ai 头像**的单形状 SVG 14 态变形——只借「一个形状多态变形」技法，不用其造型，免得像别家品牌）；meowsora/bloub（MIT 0★，React，同名扁平/毛绒两版）；DominikScholz/open-bot-avatar（MIT 1.1k★，JSON 规格+渲染器，与我们「规格驱动」一致）；sam70361/aora-bot（MIT 724★，代码绘制角色引擎，有 Web Component，Svelte 可直接挂）；Jaciezyt/bot-avatar（MIT 472★，2.5D WebGL，头和眼跟随光标）。约束：`prefers-reduced-motion` 退静态；手机避开小窗按钮。随第二刀（跨课问答）一起做，v0 不动。
**原始调研**（不进公开仓库）：Obsidian `Projects/ClassLive-AI交互组件与学习记忆-调研打包-20261213.md`、`Projects/ClassLive-LecSync-AI能力逆向分析-20261212.md`。

## 1. 现在就预留的（事后改起来贵；每条都落到一件正在做或排着队的活上）

| # | 预留什么 | 为什么现在 | 落在哪件活上 | 现状 |
|---|---|---|---|---|
| R1 | **所有内容都能用引用找回原处**：`Ref = {kind, session_id?, seq?, doc_id?, page?, block?}`。AI 回答、检索命中、生成的笔记，每一条都挂 Ref，点了能跳回那一句或那一页 | 老数据没有锚点就补不上 | 实时总结重构：章节要点要带 `seqs`（现在章节只有 `start_seq/end_seq`，`points` 是纯字符串）；课前回顾 `points{name, explain}` 加 `seqs`；BLDdoc 的块用 `(doc_id, page, block)` | 逐句 ✅ `(session_id, seq, t_s)`；章节范围 ✅；要点 ❌ |
| R2 | **检索只有一个入口**：现在是 `library.searchLibrary`（本机子串匹配）。在 AI 中心开工之前，所有新的搜索需求都扩展它，不准另写第二套 | 两套口径以后合不回来 | 治理规矩（`WEB-GOVERNANCE` 接活清单） | 规矩已写；接口（`find(query, scope) → Hit{ref, text, score}`）等 P1 再抽，现在只有一个实现，提前抽 seam 是假的 |
| R3 | **消息格式定成 parts**：`Message{role, parts[]}`，part 类型是 `text \| cite(Ref[]) \| visual(spec) \| action(提议)`；每个 visual spec 都带 `v`（版本）和 `kind`；遇到不认识的 kind 或版本，就退回只显示文字 | 存下来的对话和笔记要多年可读；以后加组件不用迁移老数据 | P1 定型，这里先写死格式 | 文档已定 |
| R4 | **AI 写操作只能「提议 → 用户确认」**：记下一件事、改课名、加术语，都要用户点确认才生效，AI 不能直接写 | 安全边界，事后再加等于重写 | 复用现有的确认界面（一些事儿的「记下」、课后起名） | 规矩 |
| R5 | **Worker 的 AI 入口**：提示词闸要支持多轮形状、按调用类分别设白名单、校验 tools schema 哈希；问答固定走 deepseek（strict 只有 `/beta` 有）；system 一律是常量，课程术语放进 user 段 | 现在的闸只认 `system,user` 加静态哈希 | core-py 治理（排在实时总结之后）时一起改 | ❌ |
| R6 | **AI 钱包按通用名字建**：`monthly_ai_fen` + `aim:<YYYY-MM>:<码>`，里面按产品分账 `{doc:{…}, ask:{…}}` | BLDdoc 已经在建额度，现在起名叫 doc 专用，以后问答就得再建一套 | `doc-quota-20261213` 分支（BLDdoc 会话）；共不共用一个上限由 Owen 定，数据结构两种都撑得住 | 已通知 |
| R7 | **遥测事件名预留** `hub_*`（打开、搜索、提问、引用点击、生成、组件交互），和网页、BLDdoc 走同一条管线 | 和 BLDdoc 遥测同一批设计 | BLDdoc 遥测那批顺带把 Worker 的写入口做成通用的 | 管线在建 |
| R8 | **课后能读到所有课**：服务器逐句（`GET /v1/web/session/:id/lines` 分页）✅、R2 的总结和回顾 ✅、本机 IndexedDB ✅。BLDdoc 的页文本要能按 Ref 加通行码读到 | 跨产品检索要数据通路 | BLDdoc：按 `(doc_id, page)` 读文本的接口要保留，并按码隔离 | 部分 ✅ |
| R9 | **交互组件就是 Svelte 组件**：输入一份 JSON spec 就能渲染；状态在组件本地；不执行任何模型生成的代码；按 `kind → {组件, schema, 版本}` 注册 | 桌面将来换 Tauri + Svelte，同一份组件两端都能用 | P3；动手前先在 `web/DESIGN.md` 写一节「问答与图」 | 方向已定 |

## 2. 待办（按阶段；`[ ]` 未做，`[x]` 已做）

**P0 现在（小件，不挡重构主线）**
- [x] 原始调研归档进 Obsidian；仓库对照写进 `RESEARCH-ai-interactive-review-20261213.md`
- [x] 预留约束 R1–R9 写进本文，`WEB-GOVERNANCE` 接活清单里加指针
- [x] R6 通用钱包命名告诉 BLDdoc 会话
- [ ] 实时总结重构时落实 R1：要点带 `seqs`，课前回顾的要点也带
- [ ] 真课语料统计：课后提问里能画图答的有多少，经济学和数学各多少（约半天，不花钱）
- [ ] 40 条 golden 起步（照 `notes_bench` 的冻结判据集做法）
- [ ] 用 test key 测 DeepSeek strict（`/beta` + tools strict，几十次调用）

**P1 课后 AI 中心 v0：搜 + 问**
- [ ] 入口：笔记库页的搜索框升级成「搜 / 问」（不新开页面；设计先写进 DESIGN.md）
- [ ] 检索：本机 + 服务器逐句 + 总结 / 回顾，子串匹配加中文 bigram（roadmap §2.5），统一返回 `Hit{ref, text, score}`
- [ ] 问答：先检索、再把命中的原文喂给模型，回答必须带引用、点了能跳回原句；没找到就直说「没找到」，不编（「搜不到 ≠ 没讲过」照 minutes 的做法明说）
- [ ] 对话线程存储（parts 格式）：本机 IndexedDB；要不要同步到服务器等 Owen 定
- [ ] Worker：R5 的 `ask` 类、多轮形状、每个码的次数 / 钱包
- [ ] 遥测 `hub_*` 事件；学习记录器（0.5 天）只记 8 个事件，不推断

**P2 生成**
- [ ] 按问题或选中的范围生成笔记段、复习卡、office-hours 英文提问卡（都带 Ref）
- [ ] 写操作走 R4（提议 → 确认）

**P3 交互组件**
- [ ] 供需 `sd` → 函数加切线 `plot` → 分布 `dist`，外加 `no_fit` 拒答；三层校验，修复最多 1 次，修不好就退回文字（调研 §9–§10）
- [ ] 「这图不对」一键收进 golden

**P4 学习记录总览**：四态加计数，不出百分比（调研 §11）；过了阶段门才做

**P5 课上入口**（Owen：再说）；**P6 BLDdoc 文档进检索**（BLDdoc 公开以后）

## 3. AI 系统的边界与模型分工（Owen 12-13 追加）

**并进来的**：实时总结、搜索框以后都算 AI 系统的一部分。所以排在下一步的「实时总结重构」，产出直接按 R1（要点挂 Ref）+ R3（parts 格式）来做，以后并进来不用再改一遍。
**重点**：交互组件要多、要实用、要贴合用户的问题。组件目录按 R9 注册，一个 `kind` 对应一个组件，加组件只加一行注册，不改主流程。

| 环节 | 用什么 | 依据 / 注意 |
|---|---|---|
| 要不要出组件、出哪种 | **Jev**（TypeSafe 的 `noul`：每问一个是 / 否判断，回一个概率） | 本仓库实测（`keypoints.py` 文件头）：概率分布是压缩的，同一句换个 prompt 能从 0.77 掉到 0.61，**绝对阈值跨 prompt 不可比、排序稳**。所以用「每种 kind 各问一次，取最高」，或者用 golden 集校准阈值，不要写死 0.5。一次 20 问约 1550 个输入 token |
| 填组件参数、写讲解 | DeepSeek Flash（strict，`/beta`） | 只填空，数值一律由代码算 |
| 难题升级 | DeepSeek Pro | 只在置信低、要证明、连问两次、修复失败时用 |
| 检索 | 先子串 + 中文 bigram（roadmap §2.5）；golden 量出「想不起关键词」的漏检，再补语义向量（候选：Workers AI 的 bge-m3，免费额度每天 10k neurons，用前复核） | 这个规模检索不是瓶颈（roadmap §2.5 引的 12k 篇实测） |
| 省 token | ① Jev 先判断，不需要组件就不调大模型 ② 只把检索命中的原文喂给模型，不塞整门课 ③ 稳定内容放在 prompt 前面吃前缀缓存（缓存命中价约为正常的 1/50，二手报价，用前复核） ④ 数值由代码算 ⑤ 组件规格存下来复用 | 跨学生共享缓存先不开（调研 §9.5） |

**用户多了幻觉会不会变多**：每一次回答出错的概率和用户数无关；用户多了，错的**总条数**变多、被看到的机会也变多。真正的风险是**错的东西被缓存、被共享**以后扩散开。对策：
- 回答必须带引用，引用要能点回原句；引文逐字核对。
- 搜不到就直说没找到；组件出不来就走 `no_fit`，不硬凑。
- 数值全部由代码算，不用模型算的。
- 跨用户共享缓存先不开。
- 盯 `false_render_rate`（不该出图却出了）和「这图不对」的反馈率；golden 集每次改 prompt 都跑。

## 4. 入口与接口：一个引擎，多个入口（Owen 12-13：只做规划，眼光放长）

**原则**：AI 系统做成**一个不带界面的引擎**（以后放在 `web/src/lib/ai/`）。每个入口只是一块界面，用不同的 `scope` 调同一个引擎。加入口不改引擎，加能力不改入口。实时总结、课前回顾这类「系统主动产出」，和「用户提问」走同一个引擎、产出同一种 parts，区别只是谁触发。

**入口位置（预留，现在不写代码）**

| 入口 | 在哪 | 默认 scope | 状态 |
|---|---|---|---|
| 课内搜索框 | 上课页侧栏（`Rail` 现在有「总结 / 标记」两页，以后加「搜 / 问」；Owen：课内如果有搜索框，就在这里接 AI） | `live`：本节课到当前这一句 | P5 |
| 课后笔记库 | `/library` 的搜索框升级成「搜 / 问」 | `all` 或某一门课 | P1 |
| 课后页 | 单节课的笔记 / 字幕页 | `session` | P1–P2 |
| 首页开课台 | 待定（Owen：课外入口在网页哪里再说） | `all` | 待定 |
| BLDdoc | 文档阅读器里 | `doc` | P6 |
| 桌面 | 换成 Tauri 以后，用同一份 Svelte 界面 | 同网页 | 随桌面换壳 |

**引擎接口（定型，P1 再实现）**

```ts
type Scope =
  | { kind: 'live'; session_id: string; upto_seq: number }
  | { kind: 'session'; session_id: string }
  | { kind: 'course'; course: string }
  | { kind: 'all' }
  | { kind: 'doc'; doc_id: string; pages?: number[] };
type Surface = 'class' | 'library' | 'after' | 'home' | 'blddoc';

ai.search({ q, scope })              → Hit[]                 // Hit = { ref: Ref, text, score }；先子串 + bigram
ai.ask({ q, scope, surface, thread? }) → 事件流               // text_delta / part(cite|visual|action) / done / error
ai.produce({ kind, scope })          → 事件流                 // 系统主动产出：summary / recap / duties / card…
```

- 事件名照 Vercel AI SDK 的 UI message parts 起（text / tool-* / data-*），以后要换成 SDK，可以一一对应。
- Worker 这边：新增的 AI 调用都放在 `/v1/ai/*` 前缀下，提示词闸、钱包、遥测统一挂在这一层。老接口（`/v1/chat/completions`、`/v1/doc/*`）不动，新能力不再另开前缀。
- 对话线程按 `(surface, scope)` 存；同一个 scope 从不同入口进来，看到的是同一条线程，不会各存一份。
- **v0 落地（总筹 12-16 批）**：第一个 `/v1/ai/*` 是 `POST /v1/ai/ask`（单节）。鉴权复用网页那一套（通行码 + 网页客户端 + 来源白名单 + install），**不过** `checkPassInfo`，改由 Passes `/ai/ask-gate` 一次判码 / 限流（每码每分钟 6 问）/ 钱包；线程存本机单独的 IndexedDB 库 `cl-hub`，不升主库版本。细节与偏离表见 `PLAN-ai-hub-v0-slice-20261216.md` §8。
- 现在就要遵守的（写在 R1–R9 里）：产出挂 Ref、parts 格式、检索只有一个入口、写操作要用户确认、通用钱包。其余等 P1。

## 5. Owen 已定（2026-12-16，「按你推荐」）
1. 对话线程和学习记录 **v0 只存本机**（IndexedDB），跨设备同步以后再加。
2. 问答和 BLDdoc **共用一个 AI 钱包上限**；后台仍按产品分账 `{doc, ask}`（R6）。
3. 组件规格与校验**写在 TS 里**，不进 core-py（与 D8 终局一致）。
4. 讲解上下文**给整节课**；±3 分钟窗口只用来校验引文。
通则（Owen 12-16）：效果优先，在保证效果的前提下尽量省 token、讲性价比；用到 DeepSeek 模型一律走 CommandCode。

## 5a. 原「待 Owen 定」（已定，留档）
1. 对话线程和学习记录只存本机，还是同步到服务器？
2. 问答和 BLDdoc 共用一个 AI 钱包上限，还是各设各的？（数据结构两种都支持）
3. 组件规格和校验写在 TS 里，不放进 core-py（偏离「两端共用的进 core-py」）——同意吗？
4. 讲解的上下文给整节课，±3 分钟窗口只用来校验引文——同意吗？
