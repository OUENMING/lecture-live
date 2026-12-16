# 课后 AI 中心 v0 · 第一刀切片（2026-12-16，待总筹批）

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
- **钱包**：调用前 `aiCheck`（与 BLDdoc 共用上限，Owen 定 ②），用完 `aiUsage` 记到 `by.ask`。cc 是订阅额度，fen 按 env 单价折算（`AI_ASK_FEN_PER_MTOK`，默认值上线前按 OpenRouter 现价定）。钱包空了回 `402 wallet_empty`。
- **检索只有一个入口（R2）**：把 `library.searchLibrary` 的匹配抽成 `web/src/lib/ai/search.ts` 的 `find(q, scope) → Hit{ref, text, score}`，加中文 bigram，笔记库改调它。第一刀里它管「问」格输入框上方的即时命中（打字就出本节的原句命中，点了同样跳句），也是第二刀跨课检索的底子。

### 引文校验（Worker 里，代码做，不靠模型自觉）

模型对每个论断给 `cites: [{seq, quote}]`。`quote` 必须是那句 EN 里逐字抄来的一小段（4–20 词）。核对：
1. `seq` 在本节里，且 `quote`（规整空白、不分大小写）确实出现在那句里 → `verified`，原样保留。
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
- 出错：`data: {"type":"error","code":"wallet_empty|upstream|bad_scope|session_not_found|too_long"}`，然后 `done`；HTTP 层的 4xx（没码、坏 body）照老规矩回 JSON。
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
