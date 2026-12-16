# 课后 AI 中心 v0 验收：golden + 跑量器（2026-12-16）

跑量器：`scripts/ai_hub_eval.py`（用法看文件头）。**golden、课堂原文、跑出来的回答只放本机** `~/.classlive/eval/ai_hub_20261216/`，仓库是公开的，这些不进仓库。

## golden（40 条）

来源是本机 6 节真课的逐句（`sessions/*.md`，5 门课）：ECON10770 两节（货币政策、GDP），ECON10790（垄断与弹性），ECON10740（学生展示），SOC10020（研究过程），ECON10730（回归）。

| 类型 | 条数 | 说明 |
|---|---|---|
| definition 定义 | 8 | |
| example 例子 | 6 | |
| derivation 推导 / 计算 | 5 | 数都在原话里（如 Q=180−2P、MC=10 → Q=80、P=50） |
| compare 跨章对比 | 8 | 其中 1 条跨两节课 |
| admin 课务 | 7 | 考试题型、要不要背公式、看哪几章、作业在哪、周三有没有课 |
| not_covered 没讲过 | 6 | 其中 3 条是「顺口提到但没讲」，比如只说过以后讲 CPI、R² 只出现一次 |

每条的字段：问题（学生口吻的中文）；golden 句号 0–3 个（`sid` + `seq`）；`ok` 可接受区间（同一内容在相邻段落反复讲时用）；要点（每个要点是几种同义写法的正则，中英都有）；类型。
- `seq` = 会话 .md 里第几个 `> [!…]` 句块（从 1 起），和服务器逐句 seq 升序写回 .md 的顺序一致。对 v0 测试时，课按这份 seq 原样灌成 test1 的网页会话（课名用 ZZTEST 开头），对照表在 `~/.classlive/eval/ai_hub_seed.json`。
- 生成脚本在本机 `build_golden.py`。每条 golden 句号的原句都人工核对过。

## 判据（不用 LLM 当裁判）

| 判据 | 怎么算 |
|---|---|
| **引文错指 = 0（硬判据）** | 引文句号不存在，或离所有 golden 句号都超过 ±2 句且不在 `ok` 区间，就算错指。该答没讲过的题，如果给了论断并带引文，引文全算错指。回答「没讲过」时附带的最接近的句子不算论断，不计入错指 |
| 引文召回 | golden 句号中被某条引文 ±2 句命中的比例 |
| 「没讲过」答对 / found 准确率 | 该说没讲过的说了；该找到的没说没找到 |
| 答非所问 | 能答的题出现以下任一情况：空回答、答成没讲过、要点一个都没中。另报三档：答到（要点全中）/ 部分 / 没答到 |
| 成本与速度 | 每问输入 token（含缓存命中）、输出 token、总耗时；首字延迟只有流式后端才有 |

判分器自检：`--backend oracle` 按 golden 造回答，错指 0、召回 100%、found 100%。全引第 1 句的反例得到错指 39/40、答非所问 34/34。

## 后端

- `baseline`：把整节课（范围内所有节）当上下文，单轮。经 Worker 强制走 cc（`X-ClassLive-Route: cc`、`X-ClassLive-Effort: off`，body 带 `reasoning_effort: off`），只用 test key。
  - ⚠️ Worker 的强制路由在 cc 失败时**仍会退回 DeepSeek 直连**（handler.js：`forced` 只关掉备用通道，不关最后那道 DeepSeek）。客户端拦不住这次退回，只能看回包头 `x-classlive-up`：不是 `cmd:200` 的题记为「上游不对」，不计分，并在报告里列出来。
  - ⚠️ Worker 的流式请求一律走 DeepSeek，所以 baseline 用非流式，首字延迟等于总耗时。
- `hub`：`POST /v1/ai/ask`，接口见 `docs/PLAN-ai-hub-v0-slice-20261216.md` §3（分支 ai-hub-v0-20261216）。解析 SSE：text / cite / data-meta / error。只问单节课；跨两节的那 1 条会跳过。`AI_HUB_EFFORT=off|low` 用来点名思考档位。
- `oracle`：判分器自检用。
