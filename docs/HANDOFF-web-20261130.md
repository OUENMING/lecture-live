# 网页版 11-30 交接：只能录半小时 / Yeah 刷屏 / 1–4 / 语义断句 / 卡顿 / 小窗

> 写于 2026-11-30 夜。⚠️ 这是某一天的快照，状态以 `git status` / `git log` 为准。

## 现在在哪

| 项 | 状态 |
|---|---|
| 分支 | `web-20261130-fixes`（从 main 切出，**未合 main、未推送、未部署**） |
| 已提交 | `d9ef4e7`：下表 1–9 |
| 未提交 | 小窗 × 人在判据（下表 10）：`web/src/lib/live/back-ask.ts`、`web/src/lib/ui/PipCaptions.svelte`、`web/src/routes/class/+page.svelte`、`web/tests/live/back-ask.test.ts` |
| 验证 | 12 套 web 测试全绿、`npm run check` 0 错、`npm run build` 过、`python3 web/scripts/sync-core.py --check` 无漂移 |

## 下一步（按顺序）

1. 提交未提交那 4 个文件（同一分支）。
2. 合 main → 推送 → 发版网页（`deploy/publish.sh`）+ 面板（`scripts/cl_admin_ui.html`）。**先问 Owen**。
3. 发版前截图核对：课后页「正在补译 N / M」提示、上课页额度横幅。
4. 真机验小窗（headless 开不了 Document PiP）：开课 → P 开小窗 → 切别的 app，看字幕一直出、屏幕不熄、倒计时提示在小窗里出现。
5. 看 boluo / 别的用户下节课数据（`scripts/cl_web_data.py report --day …`）：`class_end.reason`、`final.local`、`asr_loop_reset`、快照 `caps`（标点崩塌硬切次数）、`tr` 的 `par`（并发）。

## 改了什么、为什么

| # | 问题 | 根因 | 改法（文件） |
|---|---|---|---|
| 1 | 「只能录半小时」 | 离开回来弹窗只看「页签隐藏 ≥90 s」，60 s 不答就下课；切窗口看课件也被问 | 只在**睡过（音频帧断档 ≥30 s）或离开期间一个字没出**才问；60 s 只在页面可见时计；下课原因进遥测（`lib/live/back-ask.ts`、`connect.ts` 的 `EndReason`） |
| 2 | 528 句「Yeah.」堵死翻译队列 | Soniox 同一条流里复读环（重放不复现） | 整句附和词本地给中文（`lib/translate/filler.ts`）；60 s 内附和词 ≥12 句且 ≥40% → 重开识别流，冷却 5 min，遥测 `asr_loop_reset`（`lib/live/loop-guard.ts`、`soniox.ts` `restart()`） |
| 3 | 新开流后字幕空白（旧 bug） | Soniox 每条新流 token 时间从 0 起，核心水位线把新流定稿当旧词丢 | `soniox.ts` `streamOffsetMs` 平移回本课时间轴（= 桌面 `_t_off`） |
| 4 | 下课后 258 句「没译出」 | 翻译串行排队 60–90 s，网页没有课后补译 | 课后页自动补译（`lib/after/backfill.ts` + `store.fillZh`，只改本机） |
| 5 | 额度用完显示「网断了」 | 没读 `web_rt_left_s` | 读出 → `quotaEndsAt`；剩 10 min 提示，用完说额度用完（`soniox-key.ts`、`connect.ts`、class 页） |
| 6 | 翻译积压 | 定稿串行 | 队首等 ≥4 s 或排队 ≥4 句 → 并发到 3，前文按句号排（`translator.ts`，pi 写、Claude 审） |
| 7 | 标点崩塌时草稿无限长（11-24 一句 1494 字，>530 字译文被截断） | 网页核心只在句末标点 / 换人封口；11-26 调研「端点上限已兜底」前提不成立 | 移植桌面 `semantic_seal` 硬切：≥40 词无标点 / ≥60 词无句号 → `cap_cut`（sync-core 新切片 `static/core-py/semantic_seal.py`，`rt.py` `_seal_cap`）。两盘真课磁带与基线仍逐字相同。**模型断句那步没做**（要改 Worker 提示词白名单），看真课 `caps` 再定 |
| 8 | 长课卡顿 | 每来一句所有行的亮度档 `--age` 都变 → 整列重算样式；2000 行 4× 降频每句卡 ~260 ms | `Stream.svelte` `AGE_MAX = 3` 封顶 → 0 长任务。`content-visibility` 试过（跳动变多），已撤 |
| 9 | 面板开头几条红竖线 | 实时总结还没出时轮询的 404 `not_ready`（`expected:true`）被画成异常 | `cl_admin_ui.html` `isBadEv` 排除 `expected` |
| 10 | 小窗与「人在不在」判据冲突 | 盯小窗时主页面算后台 | autoend 小窗开着不算后台；back-ask 离开期间开过小窗只认睡过；小窗顶上显示倒计时 / 额度提示、点小窗算人在；小窗自持屏幕唤醒锁 |

## Owen 已定

- 网页全屏**不做**草稿行截断。
- 推送 / 发版 / 部署先问。

## 没做 / 待定

- 语义断句的模型那一步（Worker 白名单 + 部署）。
- Yeah 根因（疑网络 / 解码器复读环），只做了检测与自愈。
- `restart()` 那一刻还没定稿的半句会丢（新流快照整批替换）。
- 小窗按 F 会去切主页面全屏（无用户手势会静默失败），未处理。

## 相关

- 记忆卡：`~/.claude/projects/-Users-owen/memory/classlive-web-30min-backask-20261130.md`
- 调研文档已就地更正：`docs/RESEARCH-web-latency-20261126.md`「不做」一节
- 桌面同一套：`semantic_seal.py`、`stream_asr.py` `_t_off`、`docs/PLAN-semantic-seal-20261029.md`
