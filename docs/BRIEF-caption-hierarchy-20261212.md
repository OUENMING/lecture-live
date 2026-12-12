# 设计说明：上课页字幕的信息层次（给新对话，2026-12-12）

## 要解决什么（Owen 12-12 真课后的原话归纳）
- 最新一句压在屏幕**最底下只有一行**，上面的旧字幕占了大半屏；视线要一直盯着屏幕下边，累、也不好看。
- 要重新想「哪一句最重要、放在哪、旧的退到多后」——是**层次**问题，不只是滚动。

## 起点（别从零开始）
- 分支 `web-caption-focus-20261211`（worktree `~/lecture-live-focus`）：`?cap=focus` 焦点跟着正在说的那句、去上下弹、整句改写交叉虚化。
  交接：`docs/HANDOFF-20261211-caption-focus.md`（坑：Grow 只对齐前导空白；reflow 同步做 FLIP，别改 rAF）。
- 合并顺序（Owen 12-12 定）：`web-split-20261211` 先进 main → 暂停 / 字幕焦点 / 电平条三个分支接上 → 再开始本设计。
- 上课页结构（拆分后）：`web/src/routes/class/+page.svelte` + `web/src/lib/class/*`；字幕流 `web/src/lib/ui/Stream.svelte`；
  模式 / 字号偏好 `lib/class/prefs.svelte.ts`；小窗 `lib/class/pip.svelte.ts` + PipCaptions。

## 约束
- 暗色字幕页、亮色笔记（已定）；只用 runes；改 `.svelte` 过 svelte-autofixer 0 问题、svelte-check 0。
- 小窗（PiP）是学生真正盯着的那块：主页面的层次改了，小窗要同一套。
- 三种显示模式（中英 / 只中 / 只英）和字号档位都要成立；窄屏（≤ 600 px）也要成立。
- 验证：`web/scripts/class-snapshot/`（结构 + 样式 + 焦点快照，27 个状态）先补新状态再改；示例回放 `?demo=1&lag=900`。
- UI 由 Claude 写，交付前自己截图量对齐 / 边距（别让 Owen 当质检）。

## 先出什么
1. 2–3 个层次方案的静态原型（同一段示例回放），每个写一句取舍；Owen 选。
2. 选定后再落代码。
