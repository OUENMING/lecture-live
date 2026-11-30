# 网页版延迟五连修复 · 调研与实施计划（2026-11-26）

> 证据全部来自本轮实测（面板 API + 真实录音重放 + Chromium 源码核对），来源与日期随条目标注。

## 五个 bug（一句话版）

1. **Soniox 端点参数全默认**（桌面/网页都没配）→ 真实讲课下「说完未封口」积压 p50 47–51 s。
2. **幽灵会话**：mic 失败 → `#fail()` 不关 ASR → keepalive（setInterval 驱动）被后台节流 → Soniox 20 s idle 断 → 事件驱动重连不受节流 → 21.2 s 循环烧 key（11-26 实测 9 把）。
3. **量具口径错**：`seal_ms` 用 `draftStartAt` 当段尾（`live.svelte.ts:302`），20/199 句为 null。
4. **面板漏计网页课**：`cl_panel_remote.py:154` 只累加 `asr_s`，`rt_web_s` 恒 0.0 min。
5. **后台/合盖无处理**：`autoend.ts` 写好未接线（孤儿模块）；`watchHidden` 只打日志。

## 关键实测（来源：docs.soniox.com，抓取 2026-11-26）

- **端点参数**（docs/stt/rt/endpoint-detection）：`endpoint_latency_adjustment_level`(0-3, 默认0) / `endpoint_sensitivity`(-1..1, 默认0.0) / `max_endpoint_delay_ms`(500-3000, 默认2000)。
  A/B（11-25 真实录音 180s ×2 遍）：现状积压 p50 47.4/51.1 s → 官方推荐(lvl2+0.3+1500) **5.2/5.5 s**，句数 7→44。
- **idle timeout 20s**（docs/stt/rt/connection-keepalive）：无消息 20 s 断；**官方推荐 ping 而非 keepalive**，频率 = idle/4 = 5 s；ping id 必须整数。
- **stream reconnect**（docs/stt/rt/stream-reconnect）：`enable_reconnect:true` → 服务端先发 `reconnect`(token+url) → 掉线连 url 发 `{type:reconnect,reconnect_token,last_seq}` → `reconnected`(新 token+last_request) → 补发。实测：断后 8/12/18 s 全部接上，21 s+ 超窗；50 s 纯 ping 后仍接上（ping 重置窗口）；**temporary key 过期后仍可 reconnect**；超窗后同 key 不能开新流（401）→ 失败回退 = 领新 key。掉线时**不得 close(1000)**（会杀流），用 4000。
- **Chrome 节流**（chromium 150 源码 `page_scheduler_impl.cc` / `discard_eligibility_policy.cc:136`）：`IsCapturingAudio`（getUserMedia 在跑）豁免 intensive 档与 discard；有麦课 hidden 8.6 min 实测零断连（11-26）。Web Worker timer 实测豁免；主线程 setInterval hidden 后 1s 一拍、5min 后 1min 一拍（合成实测 98% 丢拍）。
- **soniox.ts 现状**：keepalive 15 s（`soniox.ts:146`）、backoff 500..4000×6、ring 300 帧、close() 用默认 1000（正常下课=正确，保持）。

## 改动清单（文件:行号 + 精确内容）

### 1. 端点参数 — `web/src/lib/asr/soniox.ts:60`（buildConfig）
`enable_endpoint_detection: true` 之后加三键（顺序进 CONFIG_ORDER 断言）：
`endpoint_latency_adjustment_level: 2, endpoint_sensitivity: 0.3, max_endpoint_delay_ms: 1500`。
测试：`tests/audio-asr/soniox.test.mjs:15` CONFIG_ORDER + :102 值断言。
桌面端**不动**（有 semantic_seal 兜底，11-24 实测 seal p50 1.1 s）。
风险：切句变碎（37 字/句 avg）→ 下游 `fragment_merge` 合句；观察笔记质量一周。

### 2a. `#fail()` 关 ASR — `web/src/lib/session/live.svelte.ts:408`
`#fail()` 里加 `try { this.#asr?.close(); } catch {}`（先关再 setState('error')）。
链路：close() 幂等（closed guard）；end() 路径调用无害（ASR 本来就关）。
效果：mic 失败后不再挂 Soniox 连接 → 幽灵循环从根上断。

### 2b. keepalive → ping — `soniox.ts:140-152`
- 发 `{type:'ping', id:<int>}`，默认间隔 `keepaliveMs: 15000 → 5000`（选项名保留，语义改 ping 间隔，测试 over 参数不变）。
- `onmessage` 收 `{type:'pong'}` → 记 `lastPongAt`（2c 的 outbox 截断也挂这里）。
- pong 超 `3×keepaliveMs` 未回 → 视为静默掉线 → 主动 `close(4000)` 旧连接 + 重连路径。
- 测试 5（keepalive case）改断言 ping 形状；新增 pong 注入。

### 2c. stream reconnect — `soniox.ts`（状态与重连路径，~80 行）
新状态：`rcToken/rcUrl/lastSeq/outbox[{n,data}]/msgN/pendingPingN`。
- `connectOnce` 拆 start / reconnect 两条路径；`onmessage` 轻量 JSON.parse 提取 `type/seq/reconnect_token/reconnect_url/last_request`（core.feed 本来就忽略无 tokens 消息，reconnect 控制帧照传 cb 无害）。
- `send(pcm)`：open 时 `outbox.push({n:++msgN, data})` 同步发送；pong 到达丢 `n<pendingPingN` 的条目。
- 掉线 → 有 rcToken 时先试 reconnect（连 rcUrl → 首条 reconnect 消息 → 5 s 等 reconnected → 补发 last_request+1 起的 outbox）；`reconnect_failed`/超时/无 token → 现有 startFresh 路径（领新 key）。
- 主动杀连接一律 `close(4000)`；`SocketLike.close(code?)` 加可选参（假 socket 同步改）。
- `close()`（用户下课）保持默认 1000 = 真正结束流，**不改**。
- backoff 序列复用（reconnect 失败也计入 attempts，防风暴）。
- 测试：token 存取 / rcUrl 重连首条消息 / reconnected 补发 / failed 回退新 key / pong 截断 outbox / close(4000)。

### 5a. 开盖弹窗 + autoend 接线 — `web/src/routes/class/+page.svelte:241,265`
- `watchHidden` 回调：`hiddenSpan ≥ 90 s` 且 live 且非 error/ending → 弹「刚才离开了 X 分钟，还在上课吗？」
  - 「继续上课」→ 关弹窗（会话没断，无需恢复动作）
  - 「下课了」→ `endClass(true)`（endClass 加 force 参跳过二次确认）
  - 60 s 无操作 → 自动下课（弹窗出现即回前台，setTimeout 正常跑）
- **接线孤儿 `autoend.ts`**：tick 挂在现成的 1 s elapsed setInterval（:265）；sig = rows+draft 字数、`document.visibilityState==='hidden'`、quota=null。`kind==='end'` → `endClass(true)`；countdown → banner 显示剩余秒 + 任何 pointer/key 操作 `cancel()`。
  判据默认：hidden+quiet 300 s 倒计时 60 s（人不在 → 自动关）；quiet 600 s；no-speech 900 s（已出过字才判 quiet）。
  hidden 时 elapsed setInterval 被节流到 1 s 一拍——判据是墙钟差，tick 变慢不影响正确性。有麦课豁免 intensive（已证）。
- 90 s 弹窗与 autoend 300 s 并存：回来问人（弹窗），不回来自动关（autoend）。

### 3. 面板统计 — `scripts/cl_panel_remote.py:154`
「今日转写 min」列 = `(asr_s + rt_web_s) / 60`。
测试 `tests/test_cl_panel_remote.py:66`：fixture 加 `rt_web_s`，断言相应变化。

### 5b. 桌面合盖问句 — `main.py:5544`（gap > 90 s 分支）
最小落地：睡醒通知文案升级为问句（notify 既有链路，零新线程）；AppKit 确认框需 overlay run loop + 新消息类型（overlay.ask_save 先例），**单独批次做**，本轮不做。

### 4. 量具口径 — 延后
等 1/2 上线、新基线建立后单独做（跨 Pyodide 快照投影，动 CPython 基线）。

## 不做（明确排除）

- 翻译泵搬 Worker：11-26 有麦课实测劣化轻微（zh p50 391→502 ms），不值 200 行跨 Worker 复杂度。
- 网页移植 semantic_seal 的**模型那一步**（要在 Worker 提示词白名单加一条）。硬切那一步 2026-11-30 已移植（`rt.py` `_seal_cap`）：`max_endpoint_delay_ms` 只让 token 更快变 final，网页核心仍只在句末标点 / 换人时封口，标点崩塌时草稿没有上限。
- 桌面端参数：有兜底且健康。
- 合盖瞬间自动下课：合盖可能只是课间；且 power.py 明说拦不住合盖，只能开盖事后确认。

## 验收闸门

1. `cd web && npm run check`（svelte-check）零 error
2. `node tests/audio-asr/run.mjs` 全绿（含新 reconnect cases，假 socket 不花钱）
3. `node --import tsx --test tests/live/autoend.test.ts` 全绿（既有）
4. `python3 -m pytest tests/test_cl_panel_remote.py` 全绿
5. 真链路 replay 一次（Soniox ~$0.01）：新 config backlog p50 ≤ 10 s
6. 面板 `fresh=1` 核对 boluo 11-25 显示 17.7 min

## 独立审计（DeepSeek V4.1 Flash 子代理，2026-11-26 晚）与二轮修复

审计判定「不通过」，抓到 2 个严重回归 + 4 个中低问题，全部有独立复现：

1. 🔴 **连续音频 15s 必自断**：ping 被关在「静音才发」语义里（lastSendAt 被音频刷满 → ping 永不发出 → pong 超时判死 → close(4000) 循环；真链路 16.3s 复现，计费 2.24×）。官方原文 "ping **even when you send audio**"。
   → 修：ping 走独立节拍（`lastPingAt`），判死条件改为「发过 ping 且 pong 落后 3 周期」。回归钉子：tests「连续音频时 ping 照发且不自断」+ 真链路 25s 连续音频零自断（ping=5/pong=5）。
2. 🔴 **enable_reconnect 没写进 buildConfig** → 服务端不发凭证、reconnect 全死代码（首轮「真链路终验」用手写 config 是假阳性）。
   → 修：buildConfig 加 `enable_reconnect: true` + CONFIG_ORDER 断言；真链路用**生产截获 config**（prod-cfg.mts 走 createSonioxClient 真实路径）验证凭证下发。
3. 🟠 **编号 off-by-one**：start 请求占了 1 号但服务端 last_request 不含它（审计实测 config+10 帧 → last_request=10）。
   → 修：编号体系 = 音频帧从 1 数。真链路：`last_request=243` 与已发帧数完全对上，补发 0 帧无重复。
4. 🟡 **pong 不按 id 配对**（迟到旧 pong 越权删帧，丢 200ms 音频）→ 修：`pendingPings Map<id,水位>`，pong 带 id 各删各的。
5. 🟠 **面板口径**：rt_s 本身含网页（passes-core #addRt），今日列 asr_s+rt_web_s 漏桌面、周列双计。→ 修：两列统一 `(asr_s + rt_s)`，并修掉上游周累加 `rt_s + rt_web_s` 的双计。部署后真值核对：owen 桌面 40.3 min / boluo 0.3 h / xioazhu 2.34 h。
6. 🟡 onKey 漏 cancel → 补 `userActive()`。
7. 🟡 autoend 无帧场景（mic 失败）不 tick → **已知限制**：该场景已被 #fail 关流兜住（页面 error 态提示回开课页），no-speech 判据在纯静音课上仍有效（有帧无字）。

审计同时证实：端点三参数、#fail 关 ASR、gen 竞态守卫、close(1000/4000) 划分、整仓 check.py 82.8s 全绿——这些没有被推翻。

最终闸门（二轮修复后全部重跑）：svelte-check 0 error；audio-asr 71 断言全绿；live+session 41/41；面板 14/14；check.py --changed 全绿；真链路 A（凭证）/B（连续音频零自断）/C（续接 + last_request 对账）全过。
