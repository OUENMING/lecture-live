# 全量用户 24 h 复盘（2026-12-01 01:21Z → 12-02 01:21Z）

> 2026-12-02 写。快照，状态以代码 / 面板为准。只读取数（cl_admin_ui 全部 SLOW 读操作 + 网页遥测 + R2 逐句 + Workers Logs + zone 日志），没改代码、没部署。

## 谁用了

| 端 | 用户 | 节数 | 版本 |
|---|---|---|---|
| 网页 | boluo（CN，Windows Chrome 132） | 8 节（01:00–02:26Z 4 节旧包 a12ce1a；06:50–09:51Z 4 节新包 3ad5ba8） | 网页 |
| 桌面 | bldcn88888888（CN，M2 8GB） | 2 节新课 + 1 节 11-30 补传 | 已自动升到 3.14.1 |

⭐ 06:33–07:54Z 的 BUSI3193：**bldcn（桌面）和 boluo（网页）在同一间教室**。桌面那份当对照组用。

## 问题（按严重度）

### 1. 🔴 网页续接失败后永远不换新流 → 「连不上，请重新开课」（2/8 节中招）
- 现场：322db1 在 +1944 s pong 超时断开，之后 6 次全走续接：`1001 Timeout` 一次，然后 5 次都是「收 1 条消息、close 1000」，全程只领过 1 次 key → 弹「自动重连 6 次都没成功」。52c7a4（旧包）同一形状：旧连接卡在 CLOSING 27 s，续接 1 条消息 + 1000 → 学生自己下课重开。
- 根因（真 Soniox 实测，`probe_rc2.mjs`）：超过约 20 s 窗口再续接，Soniox 回的是
  `{"tokens":[],"error_code":400,"error_type":"reconnect_failed","error_message":"The stream has ended. Start a new stream."}` 然后 close 1000。
  **没有 `type` 字段**。`web/src/lib/asr/soniox.ts:479` 只认 `m.type === 'reconnect_failed'` → 永远不命中 → token 不作废 → 6 次都拿死 token 续接 → giveUp。
- 单测假绿：`tests/audio-asr/soniox.test.mjs` 第 10 组假服务端发的是 `{type:'reconnect_failed'}`，真服务端不是这个形状。
- 离线复现：`repro_reconnect.mjs`（放进 `web/tests/audio-asr/` 跑）→ `getKey_calls: 1, state: failed`，与线上一致。
- 加重因素：pong 超时要 15 s 才判死，判死后还要等 `onclose`（52c7a4 等了 27 s）才开始重连 —— 很容易超出 20 s 窗口。
- 另测：用旧 token、或 1001 Timeout 之后再续，窗口内都能接上；开连接后 6 s 才发 reconnect 帧 → `1001 Timeout`（= 线上 id3，当时主线程被长任务卡着）。

### 2. 🔴 「All right.」复读环：一节课 71% 是假句，复读检测没触发
- 322db1：拉回 2548/2947 句，**1809 句是 "All right."**；第 7 分钟起每分钟 ~100 句（正常 15–30）。
- 同教室桌面同一时段 "All right." 只有 4–11 句/分钟（老师口头禅是真的，网页那条流放大了 10–20 倍）。
- 复读检测（`loop-guard.ts`）只认 `filler.ts` 词表，"all right" 不在表里 → 一次没触发（遥测无 `asr_loop_reset`）；1809 句全部发去翻译。
- 离线复现（`repro_loop.ts`，真实句序 + 时间戳）：现判据 **从不触发**；改成「同一句 60 s 内 ≥12 次且 ≥40%」**在 5:54 触发**；同一判据在另外 3 节正常课最多 2/2/6 次，不误触发（FE 9.1 老师每分钟 2–4 句 "Okay?"）。
- 重放复现不了（与 11-30「Yeah.」一样）：同一段录音前 14 分钟按实时速度重放 3 种配置，"All right." 只有 15–23 句，线上同 14 分钟 684 句（`replay_counts.json`）。端点参数不是充分条件。根因仍未定，两次都出在网页（boluo），桌面没出现过。
- 连带：翻译排队 p90 从 2.9 s 涨到 92 s（第 25–33 分钟）；下课时 87 句没中文。

### 3. 🔴 大课拿不到笔记：runner 拉逐句 500
- 322db1 共 2947 句，同步成 ≥911 个小批（`lines-<seq>.json`）。`/v1/runner/lines` 一批一个 R2 get → Workers Logs 15 次「Too many API requests by single Worker invocation」+ 1 次 10058 → runner 3 次都失败，**这节课没有笔记**。
- 本次是复读刷出来的量，但长课本身也会碰：正常每节 100–230 批，3 小时课 + 每句一批就会接近 1000。
- 现场复现：用 runner token GET 该课 → `error code: 1101`。

### 4. 🟡 句子多了页面卡（推断，未单独复现）
- 322db1 第 16 分钟（~1100 行）起出现长任务，后段每分钟 30–48 次、每次 200–600 ms。同用户 600–800 行的课 0 次。
- 和 1 的关系：主线程卡 → 连接打开 5.7 s、续接帧发晚 → 服务端 1001 Timeout。

### 5. 🟡 桌面：旁边中文聊天被改写成假英文（老问题，仍在）
- bldcn 12-01 BUSI3193：ASR 中文 114 行，87 行被定稿 EN 改写成英文（4%）；11-30 那节 31 行。work_state 里已有「UC Davis 中文聊天行被改写」待修。

### 6. 🟢 小问题 / 噪音
- 小窗：13ed89 点了 3 次小窗，`requestWindow` 报 "Internal error: no window"，未捕获，学生看不到提示（`routes/class/+page.svelte:435`）。
- 面板 zone 5xx 846 次是假警报：722+90 个 504 全部来自 Cloudflare Early Hints 预取（UA `nginx-ssl early hints` / `fl2 early hints`），与真实请求一一配对；学生端 summary/session 请求全是 200。
- 桌面 49add 只传了 report.json（等下次开 app 补传，已知模式）；merge 3 次全没替换；7d81 章节调用失败 2 次、翻译 ReadTimeout 1 次。
- 花费正常：OpenRouter 12-01 $0.39（16.8k 次），余额 $6.75。

## 建议修法（12-02 初稿；已按下节修完，见「修复」）

| # | 改哪里 | 怎么改 | 量级 |
|---|---|---|---|
| 1 | `soniox.ts` 续接分支 | `error_type === 'reconnect_failed'` 也算被拒；续接确认前收到任何 `error_code` 或 close → 作废 token 走新开流；pong 判死后不等 `onclose`，直接换连接；单测假服务端改成真线格式 | 半天 |
| 2 | `loop-guard.ts` + 翻译 | 判据加「同一句 60 s 内 ≥12 次且 ≥40%」（不靠词表）；同句近 N 秒内重复直接复用上一句译文，不发请求 | 半天 |
| 3 | `runner-routes.js linesRoute` | 在 `wrangler.toml` 提高 `[limits] subrequests`，或下课时把小批合并成一个对象；runner 失败要在课后页说明 | 2 小时 |
| 4 | 课堂页行列表 | 先量：3000 行合成数据跑长任务；再决定虚拟列表 / 折叠旧行 | 1 天 |

## 复现脚本

| 文件 | 干什么 | 花钱 |
|---|---|---|
| `repro_reconnect.mjs` | 假 socket 喂真 Soniox 错误帧 → 卡死在续接 | 否（复制到 `web/tests/audio-asr/` 跑） |
| `repro_loop.ts` | 真实句序喂 loop-guard（需要逐句 JSON，不入库） | 否（复制到 `web/tests/live/`） |
| `probe_rc.mjs` / `probe_rc2.mjs` | 真 Soniox：旧 token / 晚发 / 超窗续接 | test1 码，几秒音频；`CL_INSTALL_ID` 环境变量 = 本机 install id |
| `replay.mjs` | 实时速度重放三种配置 | test1 码，3×14 min |

## 修复（2026-12-02，未提交、未部署）

哲学（Owen 12-02）：**体验第一、链路稳第一**。允许小错，但兜底必须执行到位；不制造假警报、不把我们的网络问题算成用户的错。

| # | 改了什么 | 社区 / 官方依据 | 验证 |
|---|---|---|---|
| 1 续接 | `soniox.ts`：认 `error_type` / 任何 `error_code` 帧 = 被拒 → 作废 token 走新开流；pong 超 1 个周期（5 s）就判死、**不等 onclose** 立刻续接；续接窗口 18 s、单次 5 s 超时、续接不耗新流额度；新流退避从 6 次（≈15 s 放弃）拉长到 14 档 ≈2 分钟；上课页 `persist: true` → 之后每 15 s 一直试，直到下课 | docs.soniox.com/stt/rt/stream-reconnect（错误帧无 type、窗口 = idle 20 s、ping 每 5 s、5 s 没 reconnected 换连接） | soniox 单测 64 项（含真线格式、persist）；`repro_reconnect.mjs` 改前 `getKey 1 / failed` → 改后正常换新流 |
| 1b 不误下课 | 重连中不累计「太久没新内容」自动下课；提示改成「正在自动重连，不用重开课」 | — | svelte-check 0 错 |
| 2 复读 | `loop-guard`：加「同一句 60 s ≥12 次且 ≥40%」；`filler` 加 all right / alright；新 `repeat-cache`：8 词内短句 2 分钟内重复直接用上次译文、不发请求、不进前文窗口（问句陈述分开） | CAST（arXiv 2611.31055）类滚动重复检测 | 真实句序重放：5:54 触发；3 节正常课不误触发；translate 59 / live 55 / session 9 全绿 |
| 3 runner | `/v1/runner/lines` 按 R2 cursor 分页（一页 ≤500 get，回 `X-Lines-Cursor`）；runner `client.lines()` 跟页合并 | developers.cloudflare.com/workers/platform/limits（免费档每次调用 1000 子请求，不能调高） | Worker 317 全绿（含红绿：旧实现 1203 次 get）；runner unittest 16 OK |
| 4 卡顿 | `live.svelte.ts #render` 没变的行沿用旧对象；`Stream.svelte` 只挂最后 200 行，回看到顶往上补 200 行（按原顶行屏幕位置补偿，不跳）；`jumpTo` 自动把目标挂进来 | 长聊天列表贴底窗口化 | 量具 3000 行 4× 降频 20 s：长任务 94 次 / 19.2 s → 0；回看补行位置不跳；跳到第 120 句可见 |
| 5 小窗 | `requestWindow` 失败接住，提示「再点一次」6 s | — | svelte-check |
| 6 面板 | zone 表排除 Early Hints UA | — | 12-01：504 794 → 4 |
| 7 圣诞 | 每人最多自动播 2 次（桌面标记文件按行记日期、网页 localStorage 逗号记），之后只有点 🎄 | — | test_xmas 21/21 |

check.py：除老的 `test_panel.py` 外全绿（149 通过）。web build 通过。

## 中国区延迟评估（以 Owen 都柏林桌面为基准）

数据：桌面 report.json（`stream.p50` 封口、`tl.first_p50` 翻译首字）+ 网页遥测 `zh` 样本 + Worker AE 首 token。只读。

| 谁 | 封口 p50 | 翻译首字 p50 | 讲完→中文 p50 | Worker 侧首 token |
|---|---|---|---|---|
| Owen 桌面 EU（11-24~27，3 节） | 0.5–1.1 s | 368–430 ms | ≈0.9–1.5 s | 248–287 ms |
| bldcn 桌面 CN（12-01，2 节） | 0.9–1.1 s | 538–573 ms | ≈1.5–1.7 s | 362 ms |
| boluo 网页 CN（12-01，3 节正常课） | 1.06–1.54 s | 578–614 ms | 1.77–2.08 s | 336 ms |

拆差（CN 比 EU 慢在哪）：
- 翻译一跳 +150–200 ms：Worker→OpenRouter 上游（供应商在美国）+70–100 ms；客户端↔HKG +100–130 ms。
- 封口 +~0.2 s：Soniox 没有中国区，最近是 jp（CN 实测 rtt 223 ms，EU 几十 ms）。端点等停顿本身人人都有。
- 网页比桌面同教室再慢 ~0.2–0.3 s：网页多了端点三参数（sensitivity 0.3 / delay 1500 / level 2），桌面没有；网页封口量的起点也不同（节流后的草稿时刻），两者不完全可比。
- 复读环那两节（510992 / 8bacfc / 322db1）翻译排队 p90 5–180 s，是复读刷出来的，本次已修。

能压多少（预计，未实测）：
1. 翻译换离亚洲近的上游（OpenRouter `provider.sort=latency` 或亚洲供应商，按 colo 分）→ CN −100–200 ms。要 test key A/B。
2. 封口前预翻（定稿 token 已到句号就先发，封口时文本没变直接用）→ 所有人 −~0.3 s，多 10–20% 请求。
3. 网页端点参数对齐桌面 A/B → 网页 −0.1–0.3 s（同一段录音 test key 重放即可量）。
4. 底线：Soniox jp 的往返（~0.2 s）去不掉；最终定稿中文 CN 可到 ~1.3–1.5 s，接近但不等于 EU 1.0–1.3 s。
5. 「同传感」主要靠草稿中文（边说边出），它现在没有延迟打点 → 先补量具再谈。

## 追加调查（12-02 下午）

### 大课没笔记的根因：网页同步把批切碎了
- 2548 句存成 911 个对象，**中位 2 句/批**（1 句 221 个、2 句 381 个、3 句 197 个；满 10 句的只有 23 个）。
- 原因在 `web/src/lib/store/sync.ts`：一批在路上时来了新句子，一律标 `dirty`，上一批一回来**立刻**再发，不管攒没攒够 10 句 / 30 s。句子快（复读环 ~100 句/分）+ 每批往返 ~1 s → 每批只剩 1–3 句。runner 拉逐句时每批一次 R2 读 → 超子请求上限。
- 修：在飞期间来的句子也照「攒够 10 句或等满 flushMs」算；`connect.ts` 改成句子落盘后再通知同步器。新测试（每 300 ms 一句、每批在路上 800 ms）：旧代码 60 句 20 批（10,2,3,2,3…，和线上一致），新代码 ≤7 批、每批 ≥5 句。runner 分页那条照留（长课兜底）。

### 小窗打不开
- 3 次全是 `InvalidStateError: … Internal error: no window`，都在 13ed89，按钮点击里调用（有用户手势）。这台的 UA 报 Chrome 132（同一个用户别的课是 Chrome 158，正版 Chrome 早自动升级了）→ 推断是带 Chromium 内核的套壳 / 国产浏览器：API 露出来了，宿主没实现小窗。同一报错在 Electron / CEF / Tauri 社区都是「宿主不支持」（[tauri#14411](https://github.com/tauri-apps/tauri/issues/14411)、[cef#3685](https://github.com/chromiumembedded/cef/issues/3685)）。置信度：中（没法确认是哪个浏览器）。
- 修：这种报错直接提示「这个浏览器开不了小窗，换 Chrome 或 Edge」；加遥测 `pip_open` / `pip_fail`（带 UA），下次能确认。

### Soniox 官方建议对照（docs.soniox.com，12-02 读）
| 官方清单 | 网页 | 桌面 |
|---|---|---|
| `enable_reconnect` + 存 token/url | ✅ | ❌ 没用续接，掉线开新流，缺口靠定稿 ASR 补 |
| 每 5 s ping（发音频时也发），pong 晚 5 s 判断线 | ✅（今天从 15 s 改成 5 s） | ❌ 只在静音时发 keepalive，判死口径是 8 s 没收到任何消息 |
| pong 计时从收到 `reconnect` 起算 | ✅ 今天补上（之前开流慢会被 5 s 判据误杀） | — |
| 旧连接别用 1000 关；一次只开一条续接 | ✅ | — |
| 续接 5 s 没 `reconnected` → 同 token 重试 | ✅（今天补上） | — |
| `reconnect_failed` 按 error_type 处理 → 通常开新流 | ✅（今天修的主 bug） | — |
| 结束：发空帧读到 finished（或 1000 关） | 用 1000 关，最后半句用本地草稿封 | — |
| 客户端要持续读回包，否则服务端断连 | 今天的行窗口化修掉了主线程卡死 | ✅ 收线程独立 |
- 结论：网页现在基本对齐官方清单；**桌面没用续接**，是下一个值得做的（需发版）。

### 翻译为什么走 OpenRouter 不走 DeepSeek 直连
- 11-19 实测（Worker 在香港节点量的首 token）：DeepSeek 官方 605–786 ms；OpenRouter 281–349 ms。12-01：OpenRouter 336–362 ms。DeepSeek 官方虽在国内，但它自己的排队 / 首 token 慢，抵消了距离优势。所以 11-19 起中国区也走 OpenRouter（客户端首字从 999–1610 降到 540–650 ms）。
- OpenRouter 能不能指定区域：只有 US / EU 的「区域内路由」（Business / Enterprise 套餐，换 us./eu. 域名），**没有亚洲**。能做的是按供应商钉死、或 `sort: latency`（按 OpenRouter 自己量的首 token 排，不看用户在哪）。来源：[in-region routing](https://openrouter.ai/docs/guides/features/in-region-routing)、[provider selection](https://openrouter.ai/docs/guides/routing/provider-selection)。
- 下一步要试：香港出口下，几个有亚洲机房的供应商 vs 现在钉的三家，用 test key A/B。

### 其它扫过的
- 8 节网页课：译文失败 0；自动下课 / 同步 offline 都正常；长任务只在复读那节（已修）。
- boluo 的 404 全是课中轮询实时总结（还没生成时 404），不是故障，但会污染面板错误数。

## 上线后（12-02 03:30–03:48Z，新包 20261202T0258-8912808）两节在上的课
- 6789（都柏林 Mac Edge，s_9a4095826287）、boluo（VPN 出口 US/LAX，Win Chrome 158，s_0043e9960d1f）。翻译 0 失败、首字 300–760 ms；续接/断线 0 次；两人都在 03:42–03:44 点了「刷新」接回（我 03:41 第二次发布触发 UpdateBar），断字幕约 8 s。
- ⚠️ 新问题：**定稿句之间插单独的附和词**。6789：Okay. 29 / Mm-hm. 21 / Yeah. 19（259 句）；boluo：Mm-hm. 50 / 222 句，几乎每句后面跟一个（seq 98–128）。
  - boluo 刷新前 12 分钟 0 个，刷新后第一分钟 14/26；复读检测 03:43:59 重开流，之后每分钟 3→9→12→15，**重开没治好**。6789 第一次重开后 6 分钟归零，刷新后又涨。
  - 判读：大概率是识别模型在端点处自己补的附和词（同 11-30 Yeah 环），未拿音频核实；翻译不受影响（本地「嗯」，不发请求），但字幕隔一行一个「Mm-hm」。

## 附和词是模型补的（12-02 04:00Z，Owen 测试课 6789 音频重放）
- 同一段音频（第一页 300–540 s）：线上那条流只出 3 个 Okay / 1 个 Yeah；新开流重放出 **36 个 Mm-hmm**。第二页音频重放：网页参数 10 个 Okay、桌面参数 16 个 Mm-hmm、去端点参数 16 个 Mm-hmm（线上 21 Mm-hm + 18 Yeah + 9 Okay）。
  → 同音频结果随流而变、和端点参数无关 = 识别模型在句间停顿处自己补附和词；Owen 实听说教授没说。重开流只是换一次骰子。
- 长句不是问题：4 天 13 节网页课最长一句 318 字符（~55 词），40/60 词硬切在起作用；问题在反方向 —— ≤12 字符的碎句占 38%（6789）。
- 新 bug：页面刷新接回后录音段从 0001 重编，**覆盖了 R2 上第一页的 0001–0005**（recorder 的 nextN 只看本地 IndexedDB 未传完的段，传完就删了）。
- 脚本：`filler_replay/replay_region.mjs <pcm> web|web_noep|desk <out>`（REGION 环境变量，test key）。
