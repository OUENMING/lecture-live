# 任务 A / C / E 方案（未花钱，等批）

通则（Owen 12-16）：效果优先；保证效果下省 token。三件共用一套「测试码点名」办法（本分支已写好，未部署）。

## 0. 共用办法：测试码专用请求头（Worker，本分支）

`server/asr-worker/src/handler.js` `testProbe()`：只认 `ROUTE_OVERRIDE_PASSES`（默认 test1）里的码，真用户带了也忽略。
- `X-ClassLive-Effort: off|low|medium|high|xhigh|max|none` —— 压过 `CMD_REASONING` 表；`none` = 一个字不发（CC 默认档）。
- `X-ClassLive-Header-Ms: 1000–240000` —— CC 等响应头多久（量长尾用；生产大预算 75 s 一到就退 DeepSeek，量不到真实耗时）。
- 测试码的响应多带 `x-classlive-up`（实际走了哪条，如 `cmd:timeout>deepseek:200`），跑量脚本直接记，不用翻 AE。
- 判据：`test-routes.mjs` 新增 12 / 12b / 12c；Worker 全套 472/472 过。**要部署才能跑 A/C/E —— 请总筹问 Owen**（只影响测试码）。
- 跑量脚本已加开关：`notes_ab.py --effort low|medium|high|off|none --header K:V`（记每次调用耗时 + 上游进 run.json）；
  `notes_bench.py --effort … --call-class note --route cc --header-ms … --json`；`summary_replay.py --header K:V`（加原子耗时）。

## A. 课后笔记思考档位

### 现查（免费）
- **笔记现在其实已经是 low**：客户端 `obsidian_writer.NOTE_EFFORT = "low"`，请求体带 `reasoning_effort:"low"`；
  Worker `cmdChatBody` 只对表里的类覆盖，note 不在表里 → low 原样到 CC。所以「CC 默认档」不是现状，现状 = low。
- 预算：复习块 `REVIEW_MAX_TOKENS_THINKING = 14000`（≥4000 → 大预算，CC 头超时 75 s）；repair 4000 / verify 2000 / overview 1500 / shorten 4000。
  客户端单次上限 `NOTE_DEADLINE_S`：桌面 150 s，runner 200 s；整段复习 600 s（runner 900）；`REVIEW_WORKERS = 5` 并发。
- **12-15 bldcn 那节 4/5 超时不是小预算**：5 次都是 14000 大预算、同一秒并发发出；1 次 CC 42.5 s 回（推理 1240 tok），
  4 次卡满 75 s → 退 DeepSeek，DeepSeek 再写 25–35 s（推理 3870–7121 tok），合计 99–110 s。全体 12-15：note 23 次 CC 成、31 次 `cmd:timeout`（57%）。
  → 卡点是 **75 s 头超时短于 CC 在 low 下写 1 块的真实耗时**，不是档位太高。

### 臂 × 语料 × 次数
| 臂 | 怎么发 |
|---|---|
| low（现状） | `--effort low` |
| medium | `--effort medium` |
| off（下限） | `--effort off` |
| CC 默认（上限参照） | `--effort none` |
所有臂都带 `X-ClassLive-Route:cc` + `X-ClassLive-Header-Ms:240000`、客户端 `--deadline 260`，让 CC 写完，量真实耗时。

- 质量：`notes_bench.py` 冻结判据集 6 片（每片 1 个复习块）× 4 臂 ≈ 24 份、约 50 次调用。
- 整份耗时：`notes_ab.py` 跑全收尾链，3 节真课（ECON10770 11-27 / ECON10790 11-05 / SOC10020 11-09）× 4 臂 = 12 份，
  每份约 12 次调用（5 复习块 + repair / verify / overview / align / shorten）≈ 150 次。
- **合计 ≈ 200 次 CC 调用、约 2.5M token（输入 ~1.7M、输出含推理 ~0.9M）**，扣 CommandCode 额度；退 DeepSeek 预期 0（头等 240 s），
  最坏全退 ≈ 2.5M token × ~$0.07/M ≈ $0.2（单价按 12-11 记忆卡口径估，未现查）。墙钟：顺序跑约 2–2.5 h。
- 交回：臂 × program-verified % / dropped / downgraded / flags × 每份总耗时 p50/p90 × 单次 p50/p90 × 退 DeepSeek 次数。

### 预期要改的（跑完按数定）
- 头超时：改成**跟着客户端声明的单次上限走**——`X-ClassLive-Deadline`（opencode 已在用）减去 DeepSeek 兜底要的 ~40 s：
  桌面 150 → 等 110 s，runner 200 → 等 160 s；或直接 env `CMD_CHAT_LONG_HEADER_MS`。档位大概率维持 low。

## C. 实时总结关思考的质量核对

- 臂：off（现行）/ low / CC 默认（上限）。`summary_replay.py --header X-ClassLive-Route:cc --header X-ClassLive-Effort:<臂>`。
- 语料：4 节不同学科各 15 分钟（中段 `--start-min 15 --minutes 15`）：ECON10770 11-27、ECON10740 11-17（统计/数学）、SOC10020 11-09、ECON10790 11-05。
- 次数：每节 15 分钟 ≈ 11 原子 + 3 章节 ≈ 14 次 × 4 节 × 3 臂 ≈ **170 次、约 0.45M token**（全 CC）。假时钟，墙钟约 30 min。
- 判据：我逐条要点对原文（record-ref 的 Ref 点回原句）核「与原文不符 / 张冠李戴 / 编造」，错误条数 / 千字；其次覆盖、可读、延迟（章节 p50/p90、超时）。不拿 LLM 打分当唯一判据。
- 缺口：`summary_replay` 不走 merge 类（只有 atom / chapter）；merge 量小（12-15 共 11 次），先不测，结论里写明。

## E. DeepSeek 全走 CommandCode

### 盘点（`users_20261215/raw/ae_rows.json`，12-14 16:00 ~ 12-15 23:41，chat 路径 2788 行）
| 调用类 | 现上游（次数） | 延迟要求 |
|---|---|---|
| 实时翻译 / 草稿（流式，legacy） | OpenRouter 2335；对冲赢给 DeepSeek 15 | 实时，首字 |
| atom | cc 207 成；cc 超时 → DeepSeek 34；opencode 403/429 → DeepSeek 4 | 实时（客户端 20 s） |
| chapter | DeepSeek 105（12-15 晚已切 cc）；cc 成 2；cc 超时 → DeepSeek 11 | 实时（20 s） |
| merge | DeepSeek 11（已切 cc） | 实时 |
| note | cc 成 23；cc 超时 → DeepSeek 31；opencode 403 → DeepSeek 5 | 课后 |
| term / 其余小类（`*` 默认 deepseek） | DeepSeek 1 + legacy 长调用 4 | 课上查词 / 课后 |

**附带发现**：opencode 套餐 12-14 已到期，但它还在备用链里，每次都先吃一个 403 再退（`opencode:403>deepseek:200` 共 9 次）→ 建议从备用链拿掉（删 secret `OPENCODE_GO_KEY` 或路由表去掉）。

### 方案
1. 路由：`*` 改 cc；`CMD_REASONING` 按类配——短 / 结构化（atom、chapter、merge、seal、term、classify、keyentry）= off；
   长文（note、note-build、polish、prep、recap）= low（note 现状本就是 low）。seal（max_tokens 100）11-17 开思考全失败，off 后要重测。
2. cc 失败兜底：**建议改走 OpenRouter 非流式同款模型（不扣 DeepSeek 余额），DeepSeek 直连只留最后一道应急**。理由：opencode 已死；
   DeepSeek 余额 11-05 归零过、402 会把整层打挂；OpenRouter 已是翻译主路、key 现成。要 Owen 定「DeepSeek 直连留不留作最后应急」。
3. 实时翻译对冲：**代码注释说「CC 非流式」与官方文档不符**——CommandCode Provider API 文档写明支持 `stream:true`（SSE、末尾带 usage）：
   https://commandcode.ai/docs/provider （2026-12-16 读）、官方博客 2026-05-21 https://commandcode.ai/blog/command-code-provider-api 。
   我们的 Worker 是自己只发 `stream:false`。另有已知问题：大输出流式会静默断（issue #785，open，2026-12-05 更新）https://github.com/CommandCodeAI/command-code/issues/785 ——翻译输出短，影响应小。
   → 需实测 CC 流式首字（老数据 CC 1.3 s vs OpenRouter 0.46 s，是 11 月非流式口径）。要测得给 Worker 加「测试码 + 点名 cc 时放行流式」，未写，等批。
   若 CC 流式首字仍 >1 s：`FAST_LLM_HEDGE` 改 `or:inference-net/fp8`（现成 env 写法）。中国区影响（12-15 配对探针，全是 CN）：
   DeepSeek 直连首字 p50 307 / p90 537 ms；inference-net p50 430 / p90 641；wafer/us 446 / 581；alibaba 460 / 762；baidu 全 404。
   → 换掉 DeepSeek 中国区首字约 **+120 ms（p50）/ +50–100 ms（p90）**。
4. 跑量（批了再跑，test key）：小类 off 重测 seal / term / classify / keyentry 各 20 次 ≈ 80 次；CC 流式首字 200 次短翻译（合成句）；共约 **280 次、<0.2M token**。
5. 改完后对 DeepSeek 余额的依赖：只剩「cc 与 OpenRouter 同时挂」的最后应急（若 Owen 同意保留）；否则为零。

## 三件合计
| 件 | 调用 | token | 钱 |
|---|---|---|---|
| A | ~200 | ~2.5M | CC 额度；DeepSeek 最坏 ~$0.2 |
| C | ~170 | ~0.45M | CC 额度 |
| E | ~280 | <0.2M | CC 额度 + OpenRouter 几分钱 |
前置：部署本分支 Worker（只加测试码头，真用户零变化）。E 的 CC 流式测速另需一处 Worker 改动（未写）。
