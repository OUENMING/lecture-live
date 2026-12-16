# 课后 AI 中心 v0 · 第一刀切片（2026-12-16，总筹已批；实现与偏离见 §8）

上位文档：`PLAN-ai-hub-20261213.md`（R1–R9、§4 引擎接口、§5 Owen 已定）。本文只写**第一刀**做什么、接口长什么样、怎么判。
判据集与跑量器由 owen-6a 会话出（`scripts/ai_hub_eval.py`、`docs/experiments/ai_hub_eval_20261216/`），以它为准；本文 §3 的接口就是给它接的。

## 1. 第一刀做到什么程度

**范围 = 一节课（scope `session`）、课后页、只认服务器上有逐句的课。** 跨课（笔记库「搜 / 问」，scope `course|all`）是第二刀。

用户在课后页看到的：
- 「笔记 / 字幕」旁边多一格 **「问」**。打开后上面是本节课的对话线程，底下是输入框（「问这节课…」）。
- 回答是中文段落，句末挂引文小标 `03:37`。点一下切到「字幕」页，滚到那句并标出来（复用 R1 的 `#l<句号>` 跳转）。
- 这节没讲到的，直说「这节课里没找到」，可以附上最接近的 1–2 句，但不编答案。
- 只在本机的课（没传到服务器）：「问」那格灰掉，提示「这节没传到服务器，暂时不能问」。
- 线程只存本机（IndexedDB，Owen 定 ①），同一节再打开还在；可以「清空这节的对话」。

不在第一刀里：生成笔记 / 复习卡（P2）、交互组件（P3）、写操作提议（R4）、课上入口（P5）、流式出字。

## 2. 怎么做（一句话版）

客户端**只发问题，不发 prompt**：Worker 按 `session_id` 自己从 R2 读整节逐句（`fetchLinesPage`，按码隔离）→ 常量 system + 「带句号的整节 EN」+ 最近两轮问答 + 问题 → 一次模型调用，要求结构化输出 → **Worker 逐条核引文** → 以 parts 事件流回给浏览器。

- **上下文 = 整节课**（Owen 定 ④）。格式是每行 `[句号] EN`；稳定的部分（system + 整节）放前面吃前缀缓存，变化的部分（历史 + 问题）放后面。只给 EN（原话，省一半 token）。
  上限：整节超过约 30k token（约 3 小时的课）时，退到 bigram 检索出的前若干窗口，v0 先只记一条遥测。
- **调用类 `ask`**：走 cc，`CMD_REASONING` 配档；off 还是 low 由 golden 跑完再定（效果优先）。**cc 失败只退 OpenRouter**（`deepseek/deepseek-v4.1-flash`，关推理），不退 DeepSeek 直连（Owen 12-16）。这条链在 `/v1/ai/ask` 里单独写，不改 `/v1/chat/completions` 的老退回顺序。
- **不需要提示词闸**：prompt 全在 Worker 里拼，客户端只传问题文本（≤ 500 字）和历史（≤ 2 轮、每轮 ≤ 1200 字），按长度截断，当数据用。
- **钱包**：调用前过 Passes `/ai/ask-gate`（码能用 + 每码每分钟 6 问 + 钱包余额，一次 DO 往返；与 BLDdoc 共用上限，Owen 定 ②），用完 `aiUsage` 记到 `by.ask`。钱包按市场价扣、不按 cc 实际成本（总筹 12-16 ③）：env `AI_ASK_FEN_PER_MTOK_IN / _OUT / _CACHED`，代码里是保守占位，**上线前现查**。钱包空了回 `402 wallet_empty`，超频回 `429 rate_limited`。
- **检索只有一个入口（R2）**：把 `library.searchLibrary` 的匹配抽成 `web/src/lib/ai/search.ts` 的 `find(q, scope) → Hit{ref, text, score}`，加中文 bigram，笔记库改调它。第一刀里它管「问」格输入框上方的即时命中（打字就出本节的原句命中，点了同样跳句），也是第二刀跨课检索的底子。

### 引文校验（Worker 里，代码做，不靠模型自觉）

模型对每个论断给 `cites: [{seq, quote}]`。`quote` 必须是那句 EN 里逐字抄来的一小段（4–20 词）。核对：
1. `seq` 在本节里，且 `quote`（NFKC、不分大小写、标点当空格）**逐字**出现在那句里（或真跨到相邻一句）→ `verified`。不做近似匹配（调研打包 L1；v0-a 试过「词 ≥80%」一档，总筹 12-16 定去掉）。
2. 那句里没有，但出现在 `seq` **±3 分钟窗口**（Owen 定 ④）里的另一句 → 改指到那句 → `moved`。
3. 窗口里也没有 → **丢掉这条引文**。论断如果一条引文都不剩，就整段标「未核实」（界面灰字）或删掉（golden 看哪种更好）。
4. 最后用 `record_ref.quote_for`（TS 同款）造成标准 Ref，前端 `resolveRef` 再核一次。

这样「引文指到一句根本没说这话的地方」在机制上不会发生；剩下的风险是「原话确实在那句，但不支持这个论断」，交给 golden 人工判。

## 3. 接口（owen-6a 跑量器直接接这个）

`POST /v1/ai/ask`，头同其他网页接口：`Authorization: Bearer <码>`、`X-ClassLive-Client: web`；跑量器用 test1 码。

```json
{ "v": 1,
  "scope": { "kind": "session", "session_id": "s_3f9a1c2e7b40" },
  "q": "量化宽松为什么能压低长期利率？",
  "history": [ { "role": "user", "text": "…" }, { "role": "assistant", "text": "…" } ],
  "surface": "after" }
```
- `scope.kind` 第一刀只收 `session`，其他回 `400 bad_scope`。`history` 可选，最多取最后 4 条（2 轮）。

回包：`200`，`content-type: text/event-stream`。每个事件一行 `data: <JSON>`，`type` 照 AI SDK UI message parts 起名。第一刀是整段算完再一次性吐出（cc 不支持流式），格式先定死，以后换流式不改前端：

```text
data: {"type":"start","id":"m_…"}
data: {"type":"text","text":"量化宽松是央行在短期利率已经到零时大规模买长期资产…"}
data: {"type":"cite","refs":[{"kind":"session","sid":"s_…","seq":[849,849],"quote":{"exact":"They can do something that's been called quantitative easing."},"status":"verified"}]}
data: {"type":"text","text":"买入推高这些资产的价格、压低收益率…"}
data: {"type":"cite","refs":[ … ]}
data: {"type":"data-meta","found":true,"cites_total":4,"cites_dropped":0,"cites_moved":1,"upstream":"cmd:200","tokens_in":9800,"tokens_out":420,"ms":3100}
data: {"type":"done"}
```
- `cite` 紧跟在它所支持的那段 `text` 后面。`found:false` = 这节没讲到（此时 `text` 说明没找到，`cite` 可以给最接近的句子，`status` 照常）。
- 出错（实现定稿）：问模型**之前**就知道的失败回普通 JSON + HTTP 状态 —— `400 bad_body`（含 scope 不对、问题超 500 字）· `402 wallet_empty` · `404 session_not_found`（含别人码下的课，不回 403，不暴露存在）· `410 session_deleted` · `413 too_long`（整节批对象超 900 个）· `429 rate_limited`；只有上游失败走流里的 `error{code:"upstream"}` → `data-meta` → `done`（不扣钱）。
- 前端存线程用的也是这个形状：`Message{role, parts[]}`（R3），未知 `type` 只显示文字。

## 4. 成本（每问，按真课实测字数估）

| 课 | 句数 | EN 字符 | 整节输入 ≈ |
|---|---|---|---|
| ECON10770 11-27（约 2 小时） | 1052 | 36.5k | ~9k + 句号前缀 ~3k ≈ **12k tok** |
| ECON10740 11-17 | 410 | 26.1k | ≈ **7.5k tok** |
| SOC10020 11-09 | 258 | 22.4k | ≈ **6k tok** |

加上 system 约 0.6k、历史 ≤ 0.8k，**每问输入 7–14k tok，输出 0.3–0.8k tok**。同一节连着问，整节前缀不变，前缀缓存若生效会便宜一截：上线前用 AE 的 `cache_hit` 实测，不先假设。
cc 走订阅额度；退到 OpenRouter 时按它的现价算，上线前现查。

## 5. 判据（以 owen-6a 的判据集为准，这里只列我交付前自己会跑的）

- **引文错指 = 0**：机制上靠 §2 的逐字核对；golden 上人工判「引的那句支持这个论断吗」，0 条不支持。
- **答非所问**：沿用 golden 的人工三档（答到 / 部分 / 没答到）；「这节没讲」的题必须回 `found:false`，不许编。
- 单测：引文核对（verified / moved / 丢弃 / 改指不出窗口）、parts 编解码、scope / 长度闸、钱包 402、cc → OpenRouter 退回且**绝不**打 DeepSeek 直连。
- 网页：autofixer 0、`npm run check` 0 错、截图自查（问格、引文小标、跳句、灰掉态、窄屏）。

## 6. 花钱的测试（开跑前报次数）

只在 owen-6a 的 golden 出来以后跑：40 题 × 2 档（off / low）= 80 次，加至多一轮 20 次重跑，**≤ 100 次**，test1 码，强制 cc，body 里先带好 `reasoning_effort`（不把 cc 打进冷却）。我自己开发冒烟 ≤ 10 次。

## 7. 动哪些文件（实现分工）

- Worker：新 `src/ai-routes.js`（`/v1/ai/ask`：读逐句、拼 prompt、调 cc → OpenRouter、核引文、出事件流、钱包、AE），`handler.js` 只加路由一行；`routes.js` 默认表加 `ask`；`wrangler.toml` `CMD_REASONING` 加 `ask:<档>`；`test-ai-ask.mjs`。
- 网页：`web/src/lib/ai/`（`search.ts` 唯一检索、`ask.ts` 读事件流、`thread.ts` 存线程）；`store/idb.ts` 加 `threads` 表（DB_VERSION 1 → 2，升级只建新表、不动老表）；课后页加「问」格（新组件 `lib/after/AskPanel.svelte`）；跳句复用 `lib/record/jump.ts`。
- 遥测：`hub_open`、`hub_search`、`hub_ask`（带 meta 里的数字）、`hub_cite_click`、`hub_error`，走现有网页遥测管线。
- 文档：`API-web` 新增 §3.15 `/v1/ai/ask`；`web/DESIGN.md` 加「问答」一节。

预计：Worker 一天，网页一天，联调和截图半天。

## 8. 实现与批准的偏离（总筹 12-16 批）

实现在分支 `ai-hub-v0-20261216`：Worker `src/ai-ask.js`（问答本体，纯函数 + `askRoute` + 上游链 `askUpstream`）、`handler.js`（路由 + cc / OpenRouter 传输 `askTransport`）、`passes-core.js`（`/ai/ask-gate`、钱包 `ask` 一格）；判据 `test-ai-ask.mjs`；本机验收服务 `scripts/ask-local.mjs`。

**和本文前几节不一样的地方**

| 改了什么 | 原来 | 现在 | 理由 |
|---|---|---|---|
| 鉴权 | `/v1/ai/ask` 过 `checkPassInfo` | 不过；码能用 / 吊销 / 过期 / 每分钟 6 问 / 钱包由 `/ai/ask-gate` 一次判完；不占设备名额，AE blob15 记安装号 sha256 前 12 位，查得到几台设备在问 | 下课后问问题不该被「今天实时转写额度用完」挡住 |
| 线程存哪 | 主库 `classlive` 升到版本 2 | 单开库 `cl-hub`（版本 1），主库一个字节都不动 | 升主库时别的标签页开着旧版在上课 → 新页 open 被 blocked → 退回内存库，课上字幕不落盘 |
| 整节缓存 | 没写 | 结课后把拼好的整节存成 R2 `web/<hash>/sessions/<sid>/askctx.json`（带 `lines_confirmed`，对不上就重建；上课中不缓存）；删数据按前缀一起删 | 实测冷读整节：102 个批对象约 1.0–1.6 s，351 个约 6 s（> 300 ms 门槛）；缓存后 1 个对象 |
| 上游链 | — | cc →（截断时）cc 按 2 倍 `max_tokens` 重试 → OpenRouter；截断不记进冷却；`api.deepseek.com` 0 次（单测钉着） | v0-a 的 d7 截断后经老链退到 DeepSeek（422） |
| 引文条数 | — | 每段「列出直接支撑这条论断的所有原句，最多 3 条」（v0-c） | v0-b「只引 1–2 句」召回 93%→86%；输出 token 门槛撤掉（总筹 12-16：输出只占每问成本一小截） |
| 时间预算 | 总截止 14 s、cc 9 s、网页等 15 s | 总截止 40 s、cc 30 s、OpenRouter 至少 8 s；网页首问等 45 s、之后 25 s，8 s 后文案换「这节课比较长，正在读…」（v0-d） | v0-c 冷题 p50 11.7 s、最长 23 s：15 s 会让每节第一问常失败 |
| 对冲 | — | cc 发出 12 s（env `AI_ASK_HEDGE_MS`，0 = 关）还没回合法答案，并发一份给 OpenRouter，先回合法答案的用、另一路取消（取消不记冷却）；输的一路按同份输入估价记 `by.ask_hedge`；data-meta 记 `hedged` / `winner`（v0-d） | cc 抖动时很慢（b3 已命中缓存仍超时）；仍不打 DeepSeek 直连。OpenRouter 那一跳本机跑不了，等线上冒烟 |
| 答全 / 没讲过带出处 | 先答所问；found:false 不给引文 | 「答全：讲过的解法、步骤、例子都要给出；无关的才放『延伸：』，最多一段」；found:false 可带 0–1 条引文指向顺口提到的那句（v0-d） | v0-c 答得不全（c1、d6、e5）；「只提到了一句」要能点回去自己核 |
| 首问预热 | — | 光标进「问」框 → `{warm:true}`：同一份 system + 占位问题、`max_tokens 1`、只打 cc、后台跑回 202；同码同节 5 分钟一次（网页 + Worker 各去重）；记 `by.ask_warm`（v0-d 后） | 12-16 实测 4 次 test1（SOC10020，随机前缀保证冷）：预热 4.1–4.7 s → 真问 1.8–2.0 s、cached 9216/9460；等 5 s 或立刻问都命中 |
| 乱字检查 | — | 回答段落里出现「3 个字母以上、不是全大写、整节转录里没有」的英文词 → 这段标未核实（灰字 + 标签，不删内容），data-meta `garble_hits` 计数（总筹 12-16 批） | v0-d 36 个回答里 4 个夹英文碎片（zia / hund / Simple / Tower）。离线量 5 轮 191 个回答：命中 11、误伤 1（domiciled 那种转录拼写不同的真术语）、漏 1。**查不出**：中文乱字（「此时收敛时」「抵押抓住机会」）和数字碎片（「386」，像漏出来的句号）—— 留到 OpenRouter 对照跑完再定上游 |
| 正文等待 | 固定 3 s | 每一跳的总预算 = 等头 + 等正文；头到了以后正文能等这一跳剩下的全部时间 | 12-16 线上冒烟第 1 次：点名 openrouter，200 头约 3 s 到、正文 3 s 后被判 bodytimeout（OpenRouter 非流式先回头、写完才给正文；cc 写完才回头，所以 v0 本机一直没暴露） |
| 失败诊断 | — | 问答失败时错误 data-meta 带 `diag`：失败那一跳 hop / budget_ms / head_ms / body_wait_ms / abort_by（header_timer · body_timer · signal · 空）/ fail_ms / err | 12-16 线上冒烟第 2 次（9c3fc3c 已部署，线上脚本核过含修复）仍 `or:200:bodytimeout` 约 6.06 s；本机 Node 和 workerd（wrangler dev）+ 真 OpenRouter（头约 3 s、之后每 3 s 一段空白保活）同一份代码都能等到 10–30 s 成功 —— 线上复现不了，靠这条时间线定因 |
| 主上游可配 | cc 固定为主 | env `AI_ASK_PRIMARY` = or / cc（代码默认 cc；**Owen 12-16 定 or**，写在 wrangler.toml [vars]，回滚改回 cc）：主为 or 时 OpenRouter 先打、截断在 OpenRouter 上加倍、慢 `AI_ASK_HEDGE_MS` 并发 cc；预热只在主为 cc 时做；两种都不打直连 | or-1（12-16）：OpenRouter 召回 93%（cc 94%）、错指 0、乱字 0/39（cc 4/36）、p50 2.1 s（cc 5.9 s）、超时 0（cc 3） |
| 金额单位 | 「数字照原话」 | prompt 第 5 条加：金额和数量保留原文数字和单位，可括号给中文换算（「290 billion（2900 亿）」），拿不准只写原文 | or-1 b1 把 290 billion 写成「290（亿欧元）」；golden b1 的问题本身写的是「250 亿」（原文 250 billion），模型照搬了问题的单位 |
| cc 乱字不许胜出 | — | 主为 or 时，cc（对冲备用）那份乱字检查命中 → 不算赢、继续等 OpenRouter 到截止；OpenRouter 也没出合法答案才退回用它（标未核实，data-meta `kept_garbled`） | 温度对照 236 次 cc：乱字 17–18%、与温度无关，garble_hits 只抓到一半左右 |
| 计价 | 保守占位 200 / 50 / 800 分每百万 | 210 / 6 / 810（输入 / 缓存 / 输出）：FAST_LLM_ORDER 三家里最贵一档 × 6.7，往上取整；只按 inference-net 是 69 / 6 / 402 | 12-16 现查 OpenRouter endpoints；缓存价原占位高了 8 倍 |
| `max_tokens` | 未定 | 2000（回答 ~600 + 引文 JSON ~300，留 2 倍） | v0-a 1500 截断 1 题 |
| prompt | — | 转录包进 `<transcript>` 信封（原文里伪造的标签换全角）；「讲没讲过」= 有解释 / 推导 / 举例才算讲过；先答所问，题外最多 1 段「延伸：」；每条论断引 1–2 句 | 调研打包 §9.5 信封；v0-a：f6 顺口提过判成讲过、回答是基线 3 倍长 |

**和调研不一样、但不改的地方**（逐条核对见总筹 12-16 的对照表）

| 调研怎么说 | v0 怎么做 | 理由 |
|---|---|---|
| 上下文 = 锚点 ±3 分钟 + 硬预算（打包 §9.1） | 整节；±3 分钟只用来核 quote | Owen 12-16「按你推荐」（审读 §4.1）。代价：每问 ~1.2 万输入、比打包 p95 2.5 s 慢；v0-a 缓存命中 82% |
| strict 模式靠 DeepSeek 官方 `/beta`（审读 §3.2） | `json_object` + 代码校形状 | Owen：AI 中心不走 DeepSeek 官方 API |
| 答案流式（打包 §9.1） | 一次性吐出，事件格式不变 | cc 流式首字太慢；能流式的只有 DeepSeek 直连 |
| 失败修复 1 次（打包 L0/L1） | 不修：形状坏换上游、quote 核不上丢引文 | 课后多一来回 3–5 s；丢引文比造引文安全。看 `cites_dropped` 占比再议 |
| 提示词闸白名单（审读 R5） | 用不上：浏览器只发问题，system 在 Worker 里拼 | 比白名单更紧 |
| 每码每天 ~30 次（打包 §9.5） | 钱包月 / 日上限 + 每分钟 6 问 | Owen 定钱包共用 |
| Jev 预路由、visual、L2 断言、事件记录器 | v0 不做 | v0 只到「问 + 带引用」；组件 P3、学习记忆 P4 |

**实测（golden v1，owen-6a 跑，复核规矩见 `docs/experiments/ai_hub_eval_20261216/`）**

| 跑次 | 错指（复核后） | 召回 | found | 每题引文中位 | 输出 tok 中位 | 耗时 p50 / p90 | cache_hit |
|---|---|---|---|---|---|---|---|
| base1（整节，单答 ≤3 引文） | 0 | 85% | — | 3 | 88 | 2.5 / 3.9 s | — |
| v0-a | 0 / 240 | 93% | 37/38 | 7 | 262 | 4.2 / 9.4 s | 82% |
| v0-b（引 1–2 句、延伸 ≤1 段、found 规则、信封） | 0 | 86% | 39/39 | 4 | 180 | — | — |
| v0-c（引「所有直接支撑句，最多 3 条」） | 0 | 88%（73/83，b3 本机 cc 超时不计） | 38/38 | 6 | 188 | — | — |
| v0-d（答全、没讲过可带 1 条引文、40 s 预算；本机无对冲 / 预热） | 0 | 95%（同题） | 36/36 | — | — | 冷题中位 9.9 s / 热题 4.8 s；首问超时 0/6；b5、b6、d6 cc 单次 30 s 超时 | — |

## 9. 上线清单（v0）

上线要 Owen 亲口批（总筹转述不算）。部署走 `tools/deploy.py`，先看有没有人在上课。
1. Worker：`npm test` 全绿 → 部署 → 记回滚点。
2. 网页：`npm test` / `npm run check` / autofixer → 部署。
3. **线上冒烟（测试码，≤5 次）**：**部署完至少等 60 s 再冒烟**（12-16 第 2 次冒烟在部署后 21 s 打到旧 isolate，误判修复没生效，白用一次）。
   - 一问到底：`/v1/ai/ask` 回 SSE，`data-meta` 有 `hedged` / `winner`、`fen`；钱包 `by.ask` 加 1。
   - 对冲：把 `AI_ASK_HEDGE_MS` 临时调小（如 1000）问 1 次，确认 OpenRouter 那一跳真通、`winner:"or"`、`by.ask_hedge` 记了、上游里没有 `api.deepseek.com`；冒烟完改回 12000。
   - 预热：`{warm:true}` 回 202 → 同节真问 `cache_hit` 接近输入 token、`by.ask_warm` 记了。
   - 40 s 总截止：看 AE 里 ask 的 ms 分布，不出现 14 s 截断。
4. 回答文本乱字（v0-d：a7「386」「收敛时」、a3「zia」）上线前先定性：是 cc 输出本身还是我们拼接 / 解析造成。

## 10. 搁置：乱字重问（Owen 12-16 定先不做）

cc 回答命中乱字检查（`garble_hits > 0`）时，用同一份请求在 OpenRouter 上重问一次。v0-d 乱字 4/36，估约 1 成的问多花一次 OR。
根因是第三方部署 V4.x-Flash 的服务端问题（vllm #63250、#65793；opencode-go 同款，官方 API 正常）；已向 CommandCode 报 issue：https://github.com/CommandCodeAI/command-code/issues/1249 。对方要 response id 时用测试码跑一小轮。

重启时照这份规格做（总筹 12-16 定）：
1. 时间：总截止剩 ≥ 8 s 才重问；不够就直接回 cc 那份（标未核实），不放宽 40 s。
2. 计费：单独一栏 `by.ask_redo`；AE 那条能看出重问没有、or 胜还是保留 cc；data-meta 加 `redo: "or_won" | "kept_cc" | "skipped_time"`。
3. 判定：OR 那份过乱字 + 引文 + 形状三道全干净才整份替换，否则保留 cc；替换后不再在 OR 上重试。
4. 单测：cc 乱字 OR 干净 → or_won；cc 乱字 OR 也乱 → kept_cc；时间不够 → skipped_time；cc 干净 → OR 0 次；api.deepseek.com 0 次。

## 11. 模型与供应商（12-16 定，改动只动 wrangler vars）

| 用途 | 现行 | 依据 |
|---|---|---|
| ask | OpenRouter `deepseek-v4.1-flash-1214`，order together/spot → together → modelrun/fp4，ignore deepseek；全挂回退 v4.1-flash | cc 乱字 11–18%（236 次，与温度无关）；1214·Together spot 0/39 乱字、召回 97%、p50 1.5 s、$0.00011/问 |
| 实时翻译 | 不变：OpenRouter v4.1-flash（inference-net 优先）+ 800 ms 对冲 DeepSeek 官方 | 1214·Together spot 30 句：首字 p50 打平、p90 +240 ms（不显著）、0 乱字、便宜 57%；草稿句更短 prompt 未测。Owen：先不换 |

- 价格（$/百万 token，入/缓存/出，12-16 现查）：Together spot 0.06/0.0012/0.24；DeepInfra 1214 促销 0.098/0.003/0.294（fp8，零留存）；InferenceNet v4.1-flash 0.103/0.008/0.60；DeepSeek 官方 0.30/0.006/1.20，闲时半价。
- DeepInfra 1214 直连（12-16，39 题）：0 乱字、召回 97%，但 p50 4.9 s、$0.00038/问（慢 3 倍、贵 3.5 倍）→ 不进 order。Owen 的 DeepInfra 余额约 $4.87。
- 不用：fp4 当主路（回答偏短、召回 −4 点）；1214 短 prompt + 温度 0 有已知乱码（我们 ask 12k prompt 未触发）。
- 实测数据：aieval 分支 README（runs/oA–oD、tA/tB、tr1214）。
