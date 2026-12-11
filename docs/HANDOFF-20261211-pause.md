# 交接：网页上课暂停 / 继续（2026-12-11）

分支 `web-pause-20261211`（worktree `~/lecture-live-pause`），基于 `release-20261210`。**未推、未合**；上线分支冻结 → 排 1.4.x，合前问 Owen。

## 决定（Owen 12-11 定）

- 只做网页。
- Soniox 暂停 / keepalive 期间**照样按整条流时长计费**（官方 https://docs.soniox.com/stt/rt/connection-keepalive ，12-11 查）→ 按「不行就全部停下」：暂停 = 真关流。
- 长时间暂停不自动处理（一直停着）；字幕和笔记里不标暂停段。

## 行为

- 暂停：关麦 → 给 Soniox 发 finalize、等 `<fin>`（最多 1.5 s）→ `close(1000)`；手上半句照常定稿、翻译。
- 继续：**先**开麦（失败就停在暂停态并提示「请在地址栏允许使用麦克风，再点「继续」」）→ 新开一条 Soniox 流；帧 seq 接着暂停前往下走（`#seqBase`），字幕时间轴连续。
- 界面：「下课」左边「暂停 / 继续」按钮（`.tool.wide.pause`），状态「已暂停」；课时计时扣掉暂停段；暂停时不弹回看提问、电平条熄灭。

| 提交 | 内容 |
|---|---|
| b831f01 | 功能本体：`asr/index.ts` 加 `paused`/`pause()`/`resume()`；`soniox.ts` finalize→等 fin→关；`live.svelte.ts` pause/resume；`class/+page.svelte` 按钮与计时 |
| ffd0eb9 | OCR 审 10 条全修：暂停中旧连接报错不再翻回「重连」（`pauseEpoch` + `isStopped()`）；暂停收尾中点继续会排队；开麦失败可重试；按钮忙碌文案写反 |

## 怎么验

```bash
cd web
npm run -s test:audio-asr   # soniox 85/85，含 14 / 14b / 14c（14c 去掉修复会红）
npm run -s test:session     # 29 全过，tests/session/pause.test.ts 6 条
npm run -s test:live        # 69
npm run -s check && npx vite build
# 真链路（花 test key 的 Soniox 额度，wav 当麦克风；需 puppeteer + dev server 5393）：
node scripts/pause-e2e/e2e-pause.mjs <课堂录音.wav> http://localhost:5393 45 30 45
```

真链路结果（12-11）：点暂停后 `<fin>` 65 ms 回、随即 close 1000；暂停期 0 音频帧、0 新行、计时冻结；继续后新流，行数 5 → 15、时间 12 → 38.6 s 连续。

## 坑

- puppeteer `page.click` 在本页会卡 `Runtime.callFunctionOn timed out` → 用 `page.evaluate(() => el.click())`。
- Soniox 的 `<fin>` 在原始 JSON 里是 `<fin>`，抓包脚本按字面找会漏。

## 没做 / 待定

- 桌面端没做。
- Owen 还没在自己 Chrome 真课上点过。
