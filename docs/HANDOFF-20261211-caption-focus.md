# 交接：网页字幕焦点 + 去跳动（2026-12-11）

分支 `web-caption-focus-20261211`（worktree `~/lecture-live-focus`），基于 `release-20261210`。**未推、未合**；上线分支冻结 → 排 1.4.x，合前问 Owen。

## 做了什么

| 提交 | 内容 |
|---|---|
| c1e327f | 焦点跟着正在说的那句（`?cap=focus`，默认不开）；示例回放 `?demo=1&lag=900` 模拟译文晚到 |
| ab84495 | 草稿清空 → 定稿到达的空档不收草稿行（修「每句一次上下弹」） |
| 1678edc | 定稿那一下一暗一亮 / 偶发硬跳；焦点模式所有变化带过渡（同步 FLIP） |
| 61f1852 | 上一句不再「先消失、再打出来」；整句改写用快速虚化交叉过渡 |
| 9b67fef | OCR 审查修 9 处（定稿认句、重挂、空白、示例回放） |

Owen 的三条反馈都对应上：「太跳跃」「定稿上下弹 + 要丝滑」「上移的同时被清空又打出来」。

## 关键逻辑（改之前先读）

- `web/src/lib/ui/draft-hold.ts`：草稿空档桥接状态机。`step(draftEn, draftZh, lastId, now, lastEn)`。
  - 定稿到达：`startsAlike(lastEn, prev.en)`（字母数字公共前缀 ≥ min(6, 长度)）认出是「上一句」的定稿 → 交接给它；认不出 → 交接当前显示的草稿并 `consumed`。
  - `seq` 只在换句时 +1（草稿从空变非空、或 consumed 后开头不同）；草稿行用 `{#key draftSeq}`，同一句不会整行重淡入。
  - `splitHead` 句末判定要求后面是空白或结尾，`3.5` 不算句号。
- `web/src/lib/ui/Stream.svelte`：`reflow()` 以最后一个 `.row[data-id]` 为锚**同步**做 FLIP（$effect + ResizeObserver）。`bridge` 关时直接清空 held/orphan。
- `web/src/lib/ui/Grow.svelte` / `grow.ts`：逐词生长 + 整句改写时 `.out`/`.in` 交叉虚化。**只对齐前导空白**；纯删除不算改写。
- `web/src/lib/demo/player.svelte.ts`：译文延迟定时器可在 pause 时结清。

## 坑

- Grow 若把**尾部空白**也对齐，整列会偶发向下错位 58 px 一帧（逐帧量 2/4 次）；只对齐前导空白 5/5 干净。用旧版本 worktree 做差分对照才定位到。
- `startsAlike` 起初要求前 10 字一致，Mars → Marr's 认不出，上一句行滞留、过期时往下滑。放宽到公共前缀 ≥ 6。
- OCR 建议把 reflow 改成每帧合并（rAF），**不采纳**：会慢一帧，硬跳回来。

## 怎么验

```bash
cd web
node --import tsx --test tests/misc/*.test.ts   # misc 36/36（draft-hold 18、grow 含纯删除）
npm run -s test:session && npm run -s test:live # 23 / 69 全过
npm run -s check                                # 只有既有的 +layout.svelte './$types' 一条
# 逐帧判据（需 dev server 和 Playwright + Edge）：
python3 scripts/caption-judge/dom.py   'http://localhost:5392/class?demo=1&lag=900&cap=focus'  # 下滑/硬跳（|位移|>12px 记一次）
python3 scripts/caption-judge/vanish.py 'http://localhost:5392/class?demo=1&lag=900&cap=focus' # 一句上过屏又消失再出现
```

最后一次结果：焦点模式 5/5 次 0 下滑 / 0 硬跳；vanish 焦点 0，默认模式 1（既有 HOLD 行为，没动）。

## 没做 / 待定

- 真课上还没看过；对照页 `~/classlive-proto/caption-focus-20261211/`（本地 5300）。
- 要不要默认开 `cap=focus`：Owen 定。
