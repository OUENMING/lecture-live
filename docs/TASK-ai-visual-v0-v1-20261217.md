# 任务单：问答出图 V0 评测底座 + V1 组件库（2026-12-17 总筹）

你是「问答出图」这条线的实现会话。规格：`docs/PLAN-ai-visual-20261217.md`（先通读）；底子调研 Obsidian `Projects/ClassLive-AI交互组件与学习记忆-调研打包-20261213.md` §5、§9、§10。总筹排计划 / 验收 / 上线；你写代码和评测。

## 开工前
1. 新建 worktree（`git worktree add ~/lecture-live-visual -b ai-visual-20261217 main`），只在那里干活。
2. 加载 skill：codebase-design、verification-before-completion、research-sop（查组件库 / 体积时）、impeccable（V1 画组件时）。交回报已加载哪些。
3. 读 `CLAUDE.md`、`docs/WEB-GOVERNANCE.md`、`web/README.md`、`web/DESIGN.md`。
4. **重点读旧调研（Owen 12-17 强调）**，设计前写一页「取舍表」给总筹：每条做法 × 省 token / 效果 / 采不采、理由。
   - Obsidian `Projects/ClassLive-AI交互组件与学习记忆-调研打包-20261213.md` 全文，重点 §2 候选仓库名单、§4 框架与协议版图、§5 难度与模型、§6 教学法、§7 创新清单、§9.1–9.6 流水线 / 规格 / 校验 / 成本、§10 目录。
   - `docs/RESEARCH-ai-interactive-review-20261213.md`（对照我们仓库的审读）；Obsidian `Projects/ClassLive-LecSync-AI能力逆向分析-20261212.md` §10、§11；`Projects/ClassLive-AI助手-实时总结与主动性-调研-20261214.md`。
   - 补查 2026 新进展（research-sop，结论带链接 + 日期）：A2UI 1.0、json-render、OpenUI Lang（紧凑格式省多少 token）、ChatGPT Intelligent UI、Claude 自定义图，规格 §1 已列链接。
   - **同类产品 7 家（Owen 12-17 强调）**：LecSync、Clearly、Capsu 胶囊笔记、Verli、Transync AI、JotMe、BBNotes。已有结论先读 `~/.claude/projects/-Users-owen/memory/classlive-competitor-lecsync.md` 和 LecSync 逆向分析；再逐家现查（官网 / 帮助中心 / App Store / 更新日志 / 截图 / 演示视频）：① AI 怎么做（问答、出图、闪卡 / 测验 / 脑图是按需还是自动、带不带出处、用什么模型或能看出的架构）② 有没有交互图或可视化，长什么样、覆盖哪些科目 ③ **有没有吉祥物 / 角色形象**，用在哪（首页、加载、空状态、状态提示）④ 值得抄的和该避开的。每家一行进「取舍表」附录，带链接 + 日期，查不到写「未核」。吉祥物那列交回时单独列出，总筹转给小球线。
   - 省 token 的已知杠杆，逐条判断用不用：Jev 先判不需要图就不调大模型；系统提示只带路由选中的 1–3 个 kind 的片段；稳定内容在前吃前缀缓存；紧凑 spec 格式 vs JSON；数值代码算；spec 存本机复用。

## V0 评测底座（先做，1.5–2 天）
1. 跨 8 学科 golden 80 条（经济 / 数学 / 统计 / 物理或工程 / 生物 / 法律 / 历史或社科 / 计算机，各 10）：问题 + 上下文片段 + 标注「该出哪个 kind / 不该出」。经济类从真课语料挑；其余用公开讲座转写，记来源与许可。**语料与 golden 放 `~/.classlive/eval/ai_visual_20261217/`，不进公开仓库**；仓库只放脚本和 README。
2. 跑量器：同一份 golden 跑 ① Jev 每 kind 一问取最高 ② Flash 一次调用直接选 kind + 填 spec（OpenRouter `json_schema` strict + `require_parameters`）。指标：选对率、误出率（不该出却出）、漏出率、spec 校验通过率、首字 / 总延迟、每问花费。
3. C 档试 20 条：强模型现写单文件 HTML，无头浏览器渲染，记能渲染率、报错、人评截图。
4. **Owen 12-17 已批 V0 花费**，模型一律 `deepseek/deepseek-v4.1-flash`（OpenRouter，C 档也用它，不用 Pro）+ Jev。开跑前把调用次数和估价报给总筹（超过 1 美元先停）。只用 test1 码（`cloud_translator.load_test_key()`）；不走 DeepSeek 官方 API。

## V1 组件库 + 图廊（V0 跑钱的同时就能做，3–4 天）
1. `web/src/lib/visual/`：注册表（`kind → {组件, zod schema, v, 提示词片段}`，系统提示从注册表生成）、`Visual.svelte` 分发、不认识的 kind / 版本退文字。
2. 先 6 个：A 档 `plot`（安全表达式解析，不用 `eval` / `Function`；查一个小的现成解析器，报体积）、`formula`；B 档 `flow`、`compare`、`steps`、`quiz`。手写 SVG，深浅色走 `tokens.css`，无障碍按规格 §4。
3. 图廊页（不接模型，只读样例 spec）：每个 kind 2–3 个跨学科样例；375 / 1280 × 深 / 浅截图。
4. `lib/ai/thread.ts` 的 `ThreadPart` 加 `visual` 类型（只加类型和退文字逻辑，不改 AskPanel —— 接问答是 V2）。

## 硬边界
- 只写：你的 worktree 里的 `web/src/lib/visual/`、`web/src/routes/` 下新建的图廊页、`lib/ai/thread.ts` 的类型、`scripts/` 或 `eval/` 下新建的评测脚本、`docs/experiments/ai_visual_20261217/README.md`。不碰 `lib/companion/`、`Desk.svelte`、AskPanel、Worker（V2 再说）。
- 不推送、不部署、不合 main（总筹验收后合）。
- `.svelte`：Svelte MCP autofixer 0、只用 runes、`npm run check` 0；新逻辑带单测。
- 公开仓库：不放 key、不放课堂原文。

## 交回格式
提交哈希 + 改了哪些文件 · V0 结果表（每法 × 选对率 / 误出率 / 漏出率 / 通过率 / 延迟 / 花费，带分母）· C 档 20 条结论 · 图廊截图路径 · 新增依赖与 gz 体积 · 未决问题（≤5 条）。
