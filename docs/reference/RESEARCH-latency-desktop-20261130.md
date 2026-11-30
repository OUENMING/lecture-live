# 桌面端字幕延迟拆分（2026-11-30）

数据：11-23~27 桌面 8 份测试报告（`report.json` 的 `translation_latency` / `blocks.stream.seal_latency_s`）+ Worker AE（`/v1/chat/completions`，`double9` = Worker 侧首 token）。只读，没花 key。

## 结论

用户等的时间 ≈ **封口**（Soniox 讲完→出句）+ **翻译首字**（发请求→第一个中文），两段加起来就是 `seg_to_zh`，中间几乎没有排队（差值 0–0.3 s）。

| 报告 | 封口 p50 | 翻译首字 p50 | 讲完→中文 p50 |
|---|---|---|---|
| CN bd239058 | 1.3 s | 719 ms | 2.04 s |
| CN 63b52bb7 | 0.8 s | 978 ms | 2.15 s |
| CN 63dfaf37 | 0.9 s | 857 ms | 1.99 s |
| IE d70e974e | 1.1 s | 430 ms | 1.59 s |
| IE 4971730c | 0.6 s | 391 ms | 1.34 s |
| IE 7e848471 | 0.5 s | 368 ms | 1.02 s |
| US 19d7292b | 1.0 s | 649 ms | 1.95 s |
| US 333be3f3 | 0.7 s | 460 ms | 1.31 s |

翻译首字再拆（Worker AE，按人按天的 p50）：

| 谁 | Worker 节点 | Worker 侧首 token | 客户端看到的首字 | 差 = 客户端↔Worker |
|---|---|---|---|---|
| owen | DUB | 248–287 ms | 368–430 ms | ~120–140 ms |
| bldus | SJC/LAX | 293–381 ms | 460–649 ms | ~170–270 ms |
| bldcn 11-23/24 | HKG（直连）/ NRT（走代理） | 464–484 / 436–451 ms | 719–978 ms | **~250–500 ms** |
| bldcn 11-30（今天在上课） | HKG | 341 ms | 待报告 | — |

所以中国区慢在两处：① Worker→上游比都柏林多 ~200 ms（OpenRouter 供应商钉在 `inference-net/fp8,crusoe/fp8,together`，都在美国）；② 客户端到 HKG 那一跳多 ~250–500 ms（像是常常重新握手或走了代理，**未拆实**）。

## 11-30 追加：找到了「重新握手」的原因（已修）

`cloud_translator._stream_chat` 见到 `data: [DONE]` 就 `break`，响应体没读到底 → httpx 关响应时把连接**扔掉**、不放回池子。
**每一句翻译都新建 TCP + TLS 连接**，`KEEPALIVE_S=60` 从来没起作用。

| 真 Worker 实测（test key，都柏林，4 句、间隔 2 s） | 新建连接 | 首字 p50 |
|---|---|---|
| 旧（break） | 4/4 | 236 ms（全是新连接） |
| 新（读到 EOF） | 1/4 | 173 ms（复用的 3 句） |

都柏林离 DUB 近，握手只占 ~40–60 ms；中国用户每次握手要 2–3 个往返，预计省 150–400 ms —— 下一份中国区报告的 `blocks.net_tr` 会给实数（新建占比、TCP/TLS 耗时、新建 vs 复用的首字）。

## 能做的（按值不值排）

| # | 做什么 | 预计省 | 花钱？ | 状态 |
|---|---|---|---|---|
| 1 | 客户端记一笔「这次请求是新连接还是复用」+ 连接耗时 → 报告 `blocks.net_tr`（`net_timing.py`） | 0（量具） | 不花 | ✅ 11-30 已做 |
| 2 | 连接复用：`[DONE]` 后读到 EOF（✅ 11-30 已修）；若 `net_tr` 显示空闲 >N s 后仍常新建，再考虑定时保活 | CN ~150–400 ms | 不花 | 等下一份 CN 报告 |
| 3 | 中国区换离亚洲近的 OpenRouter 供应商（或 `provider.sort=latency`） | CN ~100–200 ms | 要用 test key 跑 A/B | 未测 |
| 4 | 封口前用草稿先发翻译（句号候选出现就发，封口时文本没变就直接用） | 所有人 ~0.3 s（P_stable） | 多 ~10–20% 请求 | 未测；和「不浪费额度」冲突，放最后 |

不做：Soniox 端点参数（11-19 实测无改善）；`FAST_LLM_SKIP` 已是空（Worker 514c96e8）。

## 未核

- 11-23/24 中国区每句实际走 openrouter 还是 deepseek 直连（AE 有 `up` 字段，但没按人拆）。
- 客户端↔HKG 那 250–500 ms 里新连接占多少（没有客户端侧计时，见 #1）。
- 今天 11-30 bldcn 这节课的报告还没传上来；Worker 侧首 token 已降到 341 ms。
