# 亚洲供应商测速（上课时同时测，不发用户原文）+ 翻译首字对冲

2026-12-08 起，Worker `classlive-asr`。代码：`server/asr-worker/src/probe.js`、`src/fast-race.js`；判据 `test-probe.mjs`、`test-fastllm.mjs` h1–h6。

## 要回答的问题
中国区（经香港机房）实时翻译，换成离中国近的 OpenRouter 供应商（Alibaba、Baidu），或者对冲改发 OpenRouter 另一家（Wafer），首字会不会比现役 InferenceNet / 兜底 DeepSeek 快？

## 怎么测
- 中国区（CN/HK/MO）的实时翻译请求按 `PROBE_RATE`（0.25）抽样。真请求流完以后，同一次 Worker 调用里同时发五臂：`or:inference-net/fp8`（对照）、`or:alibaba`、`or:baidu/fp8`、`or:wafer/us`、`deepseek`（官方直连）。
- 发的是**合成句**：真 messages 过一遍 `shapeText`（英文词换成同长度的固定词，汉字换成固定汉字，数字换成 5，标点 / 换行原样）。用户原文一个字不出去。
- 每臂一条 AE 事件：`blob1=/probe`，`blob4=probe:<臂>:<状态>`，`blob12=实际供应商`，`blob14=配对号`，double2 头 / double9 首字 / double10 读完 / double4 输入 / double6 缓存命中，double14–16 = 配对真请求的首字 / 输入 / 命中。真请求事件也带同一配对号，blob12 是 OpenRouter 实际派给谁，blob13 是对冲结果。
- 到 `PROBE_UNTIL`（2026-12-22）自动停。马上关：`PROBE_ARMS` 置空再部署。

## 为什么结果可信（逐条对着可能的污染）
| 污染 | 处理 | 依据 |
|---|---|---|
| 合成句和真句子长度不一样 → 预填时间不同 | 按词长、汉字数逐位替换。实测 token 数是真的 0.93 倍（338→315、456→422），差约 7%，预填只差几毫秒 | 本机 2026-12-08 用 InferenceNet 实测 usage |
| 合成句本身的偏差 | **对照臂**：InferenceNet 合成句和同一条真请求（也大多由 InferenceNet 服务）逐条配对比；别家只和对照臂比（同一条合成句、同一时刻），这份偏差两边抵消 | 设计 |
| 缓存冷热不一样 | 同一节课真系统提示不变 → 合成系统提示也不变（`shapeText` 是确定性的），前缀缓存照样能命中；每臂都记 `cached_tokens`，分析时按「命中 / 未命中」分开比。抽样后同一家约 10–30 s 来一条，比真请求稀，这一点对照臂同样承受 | OpenRouter Prompt Caching 文档（usage.prompt_tokens_details.cached_tokens）；本机实测 InferenceNet / Alibaba / Wafer 第二次命中 256，Baidu 没命中 |
| OpenRouter 悄悄改派别家 | 每臂 `order:[那一家]` + `allow_fallbacks:false`；回包的 `provider` 字段记进 blob12，对不上的剔掉 | OpenRouter Provider Routing 文档；本机实测五家回包 provider 都对 |
| 中途掐断拿不到缓存数 / 计费变 | 不掐，整条读完；max_tokens 取真请求实际输出的 token 数 | OpenRouter 文档「Cancelled requests」 |
| 地点 / 时段不同 | 同一次 Worker 调用发出（同一机房出口 → 同一个 OpenRouter 边缘节点），只比真请求晚 1–3 s | OpenRouter 文档：跑在 Cloudflare Workers 边缘 |
| 首字的定义 | 跳过 `: OPENROUTER PROCESSING` 注释行，按**第一块带正文的 delta** 计时，不按响应头（Crusoe 先回头再出字：本机实测头 156 ms、首字 235 ms） | OpenRouter Streaming 文档 + 本机实测 |
| Worker 并发 / 时长限制 | 五臂同时发：只在「等响应头」阶段占连接，上限 6；waitUntil 在响应发完后还有 30 s，每臂 10 s 超时 | Cloudflare Workers Limits（2026-04 放宽连接计数） |
| 样本不够 | 每臂 ≥300 条才看 p50 / p90；p99 要 ≥1000（约 3–5 节中国区课） | — |

## 先定下的判读规则（收数据前写好，不事后改）
1. **对照臂校准**：配对的「InferenceNet 合成句首字 ÷ 真请求首字」中位数在 0.85–1.15 内，才把合成句的绝对数当真；否则只看各家和对照臂的相对差。
2. 只要 `provider` 对得上的、状态 200 的。
3. 某家算「更快」= 和对照臂逐条配对的首字差，中位数 ≤ −100 ms，p90 不比对照差，而且在 ≥2 节课里都成立。
4. 对冲改发 OpenRouter 另一家的前提：那一家香港首字的 p90 低于 DeepSeek 臂的 p90。

## 对冲（同一天上线）
- `FAST_LLM_HEDGE=deepseek`，`FAST_LLM_HEDGE_MS=800`：OpenRouter 800 ms 还没出正文首字，就同时发 DeepSeek，谁先出首字用谁，另一路掐掉。
- 依据：Dean & Barroso《The Tail at Scale》（CACM 2013）：在接近 p95 的时刻再发第二份请求，多花几个百分点的请求换掉长尾。800 ms ≈ 香港这条线的 p97（近 8 天首字 >800 ms 占 3.16%）。
- 记法：主路赢了照旧记 `openrouter:200`，面板口径不变；备路赢了记 `openrouter:hedge>deepseek:200`；blob13 记 `deepseek:primary|backup|none`。
- 换备路：`FAST_LLM_HEDGE=or:<slug>`（OpenRouter 钉死那一家）；关掉：删掉这个变量就回到老行为（等头 1.5 s 再退回）。

## 分析查询（AE SQL 骨架）
```sql
SELECT blob4 AS arm, blob12 AS prov, SUM(_sample_interval) AS n,
  quantileExactWeighted(0.5)(double9,_sample_interval) AS f50,
  quantileExactWeighted(0.9)(double9,_sample_interval) AS f90,
  quantileExactWeighted(0.5)(double14,_sample_interval) AS real_f50,
  AVG(IF(double6>0,1,0)) AS hit_rate
FROM classlive_events WHERE blob1='/probe' AND timestamp > toDateTime('2026-12-08 17:00:00')
GROUP BY arm, prov ORDER BY arm
```
逐条配对：按 `blob14`（配对号）把各臂和对照臂、真请求连起来再做差。
