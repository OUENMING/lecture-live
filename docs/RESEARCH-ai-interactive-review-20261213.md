# 审读：AI 交互组件 + 学习记忆调研，对照我们的代码要改什么（2026-12-13）

被审的两份材料（都不在仓库里）：
- `~/Downloads/ClassLive-AI交互组件与学习记忆-调研打包-20261213.md`：五路调研打包，结论是「受控组件目录」；
- `~/Downloads/某课堂转录app-AI能力分析报告.md`：LecSync 逆向分析，看 §10 Sync AI、§11 live-assist、§14–15。

本文只记三类内容：对照仓库核出的事实、要改哪些架构、要 Owen 定的事。调研本身的结论（目录 > 自由生成、no_fit、quote 校验、四态学生模型）不在这里重复。

## 1. 回源抽查（research-sop 闸门，12-13 抓）

| 说法 | 结果 | 来源 |
|---|---|---|
| Learning Interactives：一次生成通过率 3.5%，迭代 10 轮后 69.3% | ✅ 原文逐字一致（前提是「已验证的模拟想法 + 分级目标」） | arxiv.org/html/2609.20738v1 §2.2 |
| DeepSeek 有 strict 模式（服务端校验 JSON Schema） | ✅ 走 `/beta` 端点，tools 设 `strict:true`，所有属性都要 required、`additionalProperties:false`；思考和非思考模式都支持。在 Flash 上的实际表现未测 | api-docs.deepseek.com/guides/tool_calls |
| json-render「React 渲染器、要 React 19」 | ⚠️ 说得不全：官方另有 **`@json-render/svelte`（Svelte 5 runes）** 和 `@json-render/shadcn-svelte`，Apache-2.0 | github.com/vercel-labs/json-render README |

## 2. 报告里和我们仓库对不上的地方

1. **网页不是 React，是 Svelte 5（runes）**。报告 §1/§9.4 写的「网页端 React 路线现成」是错的。因此：Mafs（绑 React）出局；json-render 反而能用，因为它有 Svelte 5 渲染器。MVP 仍按报告的意见用自有规格加 3 个手写 SVG 组件，目录涨到 20 个以上再评估 json-render。
2. **桌面渲染面已经有方向**：12-11 的选型调研是 Tauri 加同一份 Svelte（`RESEARCH-desktop-shell-20261211.md`，D6），所以报告里「PyObjC 660px 面板 / `webbrowser.open` 单文件 HTML」那条路线不用走。组件写成 Svelte，桌面换壳后直接复用。
3. **桌面已经有讲解和追问线程**（`cloud_translator.answer` / `hint`），并且 Owen 09-18 锁定过需求（`docs/PLAN-ai-explain-qa.md`）：只按需触发；中文为主，另起一行 `EN：` 保留原话；讲解和输入框追问是同一条线程；上下文是整节课到当前为止的转录；落盘只记「问过什么」。报告不知道这些，有两处和它冲突（见 §4 的 1、3）。
4. **锚点已经有了**：本机每一句是 `Line {session_id, seq, t_s}`，章节也已经按 `seq` 跳转（`ChapterList`）。所有 AI 产出统一挂 `(session_id, seq)`，这和 LecSync「每个要点挂 segmentId」是同一条经验，不用另造一套 id。

## 3. 要改的架构（按依赖顺序）

1. **Worker 提示词闸（`prompt-guard.js`）**。现在只放行 `system,user` 这一种形状，并且 system 必须命中白名单哈希。桌面的 `_answer_system()` 把课程术语拼在 system 里，哈希不固定。要改的：
   - 问答的 system 改成常量，放进 `core-py`（两端共用），术语和领域挪到 user 段。这样既能进白名单，又能命中前缀缓存。
   - 放行多轮形状 `system,(user,assistant)*,user`，限制总长度和轮数。
   - 加一个调用类 `ask`。
2. **上游路由**。strict 只有 DeepSeek 官方 `/beta` 支持，cc / opencode 这两条上游大概率不支持 tools。所以 `ask` 类要固定走 deepseek，Worker 要能转发 `/beta` 和 `tools`。闸门同时要校验 tools schema 的哈希，否则通行码就等于一个可以随便定义工具的模型接口。
3. **规格和校验放在哪**。组件规格（Zod）和 L0–L2 校验写在 TS 里（`web/src/lib/ask/`），不放 core-py：理由是两端最终都是 Svelte，渲染也在 TS。core-py 只负责拼提示词。这条偏离了 12-10「两端都要的链路进 core-py」的规矩，需要 Owen 点头（§4 的 4）。
4. **额度**。passes DO 里已经有 `daily_tokens`。问答要计次数（报告建议每天 30 次交互 / 100 次文字）。BLDdoc 今天刚定了「按码每月多少分」的钱包，问答可以并进同一个钱包（§4 的 2）。
5. **遥测**。问答事件（`ask_open` / `ask_send` / `visual_render` / `no_fit` / `check_answer` / `back_to_class_30s`）走同一条遥测管线。学习记忆的事件（报告 §11 的 8 个）是**用户数据，不是遥测**：要么跟着术语走「本机 + 同步」那条路，要么只存本机（§4 的 3）。
6. **界面**。`DESIGN.md` 规定全站只有一个主角，就是正在出来的那句字幕。所以问答放在侧栏，作为第三页「问」，或者从「更多」里打开，只在用户需要时出现，不自动弹出。组件用 `tokens.css` 的深色和「图标」规范。动手之前先在 `DESIGN.md` 写一节「问答与图」。
7. **BLDdoc 联动（以后再做）**。码是同一个，问答可以读用户自己在 BLDdoc 里的文档页作为上下文，对应 LecSync 的 `read_document_pages`。接口走 Worker，等 BLDdoc 上线以后再说。

## 4. 要 Owen 定

1. **上下文范围**：09-18 定的是「整节课到当前为止」，报告主张锚点前后 ±3 分钟。建议两个都用：讲解的上下文给整节课（前缀稳定、缓存便宜），±3 分钟窗口只用来校验 quote 和出图。
2. **AI 钱包**：问答和 BLDdoc 共用每个码每月多少分的钱包，还是各算各的？建议共用一个，转写另算。
3. **学习记忆存哪**：只存本机，还是同步到服务器（换设备不丢，但多一份个人学习数据在服务器上）？
4. **规格和校验写在 TS**（偏离「进 core-py」的规矩）：同意吗？
5. **什么时候开工**：建议现在只做第 0 步（真课语料统计约半天；40 条 golden；用 test key 测一次 DeepSeek strict，几十次调用、几分钱）。正式开工排在「字幕层次 → 实时总结重构 → core-py 治理」之后，因为第 3 节第 1 条要动 core-py 和提示词闸。
