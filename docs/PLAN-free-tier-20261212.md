# 免费功能接入计划（核过的版本，2026-12-12）

来源：`~/Downloads/ClassLive-重构未用免费功能交接-20261212.md`（外部 AI 写的交接）。本文只留**核过**的结论和要 Owen 拍板的事；
额度数字以官方页为准，接入当天再复核一次。阶段：合并 `web-split-20261211` 之后的下一阶段（Owen 12-12 定先合并再继续）。

## 1. 交接里的「硬截止」—— 代码已经满足，不用改

| 说法 | 官方原文 | 代码现状 |
|---|---|---|
| Soniox 起始消息里的 `api_key` 2027-01-15 起被拒 | 属实（docs.soniox.com/authentication/migrate-websocket-authentication，12-12 抓） | 桌面：`stream_asr.py` / `region_route.py` 用 `Authorization: Bearer` 请求头；网页：`asr/soniox.ts`、`live/region-probe.ts` 用子协议 `['soniox-api-key', key]`。config 里都不带 key ✅ |
| v5 下线、要 pin v6 | 交接写「已于 12-15 下线」，今天是 12-12，时态不对 | 两端都已 pin `stt-rt-v6`；桌面 `MODEL_FALLBACK = "stt-rt-v5"` 只在 v6 回 `model_not_available` 时用。**12-15 之后可以删这条兜底**（小改，列进下一阶段） |

## 2. 交接说「两桶生命周期注释与文档不一致」—— 已核，已改注释

`wrangler r2 bucket lifecycle list` 两个桶（`classlive-web`、`classlive-ingest`）都只有 R2 默认的「7 天清未完成分片」，
**没有任何过期删除规则**，与 Owen 12-09「测试期结束前全留着」一致。两个 `wrangler.toml` 里写着 30 天 / 180 天的旧注释已改成现状。

## 3. 交接里要动手、且我认为值得做的（按顺序）

1. **CI**（GitHub Actions，Linux）：跑 `web` 的 `npm test` + `svelte-check` + build、桌面 `scripts/check.py` 能在 Linux 跑的部分、gitleaks。现在零 CI。
   ⚠️ 仓库是公开的，Actions 分钟不限；但 workflow 文件**推上去才生效** → 推之前问 Owen。
2. **Worker 本地测试**（`@cloudflare/vitest-plugin`）：DO（额度 / 通行码 / RunnerHub）逻辑在本地 workerd 里测，不碰生产单实例。纯本地，不花钱。
3. **日志采样**：三个 Worker 的 `head_sampling_rate = 1`。Cloudflare 2026-12-01 起免费档按 GB 计，**到当天上限就停止摄入**
   （developers.cloudflare.com/observability/pricing「On Free, Cloudflare stops ingesting new data when you reach the daily limit」；
   0.5 GB/天这个数只有第三方 signalcost.com 写，官方页未核到具体数字）。先在 Dashboard 看现在每天多少 GB，再定要不要降采样。
4. **Worker Previews**：重构分支部署到隔离的 preview，不打生产 Quota / Passes / RunnerHub。要部署 → 先问 Owen。
5. **Spend 告警**：Dashboard 里开 80% / 100% 邮件告警（只告警，不阻断）。Owen 自己点。

## 4. 不在这一阶段做

交接 §2 的大部分（Queues / Workflows 替 RunnerHub、R2 预签名直传、Turnstile、Tunnel + Access、Sentry、Langfuse、各家 ASR 免费额度、Workers AI …）
都是**功能改动或要开新服务 / 领额度**，不是治理；每一项要单独过「替代哪个现有问题、撞线怎么降级」再提给 Owen。
领额度、开计费、绑卡的一律先问（记忆卡 no-auto-claim-quota-without-asking）。§4「跳过」清单照单接受。

## 5. 待 Owen 拍板

- 第 3 节 1–5 要不要做、做到哪步（1、4 涉及推送 / 部署，5 是你本人在 Dashboard 点）。
