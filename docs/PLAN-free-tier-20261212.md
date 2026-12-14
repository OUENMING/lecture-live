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

## 3. 进度（Owen 12-12 勾了 CI、Worker 本地测试、日志量核对；12-13 已合进 main 并推，main 上 CI 四组全绿）

1. **CI 已写好**（`.github/workflows/ci.yml`）：网页（npm test / svelte-check / build）、两个 Worker（含下面的 workerd 冒烟）、ruff、gitleaks。
   历史上 gitleaks 的 11 条命中逐条看过，全是测试假值 / sha256 / 公开令牌 / 误报，收进 `.gitleaksignore`。
   **推荐方案：用 GitHub 自带的 Linux 机器，不接 InstaBox runner。** 理由：仓库公开 → GitHub 托管机器分钟不限、免费；
   公开仓库接自建 runner 有风险（别人的 PR 能在那台机器上跑代码，GitHub 官方文档明说不建议），InstaBox 省不了钱也省不了时间。
   Owen 12-12 定：GitHub Linux + Mac。Mac 那组跑桌面 `check.py`（约 6.5 分钟）。CI 里跳过的（只在真机算数）：
   `check.py` 的 `CI_LOCAL_ONLY` 5 个文件（字体度量 / CoreAnimation / 能耗计数）+ test_audit_regressions 量字宽那一条；
   CI 只并行 2 个文件、单文件超时 600 s（3 核虚拟机满载时毫秒级判据会随机抖红）。
   ⚠️ `prompt_core.py` 的真源只在作者本机 `~/lecture-live-prompt`（未提交的文件）：CI 用网页打包的拷贝；该文件进仓库后删 `sync-core.py` 的 TEMPORARY_FROM。
   以后要「CI 不绿不许合并」再开分支保护（另问）。
2. **Worker 本地真运行时测试已接上**（`server/asr-worker/test-workerd/`，`npm run test:workerd`，4 条）。
3. **日志量（12-12 核）**：GraphQL（只读）拿到近 7 天请求数，峰值 12-08：asr 20,480 次 + 子请求 36,248 + upload 3,579。
   官方：免费档 0.5 GB/天（developers.cloudflare.com/observability/pricing，12-12 抓），到线当天停收、00:00 UTC 恢复。
   每条事件多大量不到（Dashboard 的 Billable Usage 要登录，wrangler 的 token 没有 observability 权限，查询接口回 403），
   按每次请求日志 + 追踪约 5–10 KB 估：峰值约 0.1–0.25 GB/天，**在线内，但离上限只差 2–5 倍**，用户再多就会在高峰日下午停收日志。
   12-13 用 `cf o11y telemetry query` 实测：12-07/12-08 约 22.6 万 span/天、每条约 1.77 KB ≈ 0.4 GB/天，离线只剩两成。
   Owen 12-13 同意：追踪采样 1 → 0.1、日志保持 1（6cbc477，已部署 asr-worker c12a3484；部署后 span 约 11/分 → 3/分，AE 照常）。
## 4. 不在这一阶段做

交接 §2 的大部分（Queues / Workflows 替 RunnerHub、R2 预签名直传、Turnstile、Tunnel + Access、Sentry、Langfuse、各家 ASR 免费额度、Workers AI …）
都是**功能改动或要开新服务 / 领额度**，不是治理；每一项要单独过「替代哪个现有问题、撞线怎么降级」再提给 Owen。
领额度、开计费、绑卡的一律先问（记忆卡 no-auto-claim-quota-without-asking）。§4「跳过」清单照单接受。

## 6. 还没用上的免费功能：什么时候启用（总筹 12-14）

原则：**有具体的活要它才开，不为了「用满」去开**。每多开一样，就多一处配置、多一个要盯的额度。

| 功能 | 什么时候开 | 落在哪件活上 |
|---|---|---|
| Turnstile（人机验证） | **现在**（Owen 已同意） | BLDdoc 对外上线前必须有；总筹在 `turnstile-20261213` 分支做，先用官方测试 key |
| R2 预签名直传 | **现在** | BLDdoc 大文件上传第 2 步（Uppy 分片直传 R2） |
| Dependabot（GitHub，不是 CF） | **现在**，顺带把 CI 里 Node 20 的 action 升级 | 任务池「CI 升级」 |
| DO alarms、WebSocket hibernation | 改 DO / 实时链路时 | core-py 治理那一步（减少 DO 计费时长） |
| Workers AI（bge-m3 语义检索） | AI 中心 golden 量出「想不起关键词就搜不到」之后 | `PLAN-ai-hub-20261213.md` §3 |
| Queues / Workflows | 笔记 runner 返工、需要可靠重试队列时 | 现在 runner 自己轮询够用 |
| 不打算开 | Tunnel（BLDdoc 改走 VPS nginx 反代）、KV / D1（DO + R2 已覆盖，再加一处存储就是第二份真相）、Web Analytics（自己的遥测已经更细，重复）、Previews（网页部署在 VPS nginx，不在 Workers） | — |

## 5. 待 Owen 拍板

- 想看精确日志量：在浏览器登录 Cloudflare 后台，我去 Billable Usage 读（可选）。
- 以后要「CI 不绿不许合并」再开分支保护。
