# 交接：网页上课页拆分（第一步）· 2026-12-12

分支 `web-split-20261211`（worktree `~/lecture-live-split`，基于 origin/main b067e50），**未提交、未推**。
方向见 `docs/RESEARCH-desktop-shell-20261211.md` §14（不换框架，做结构重构）。

## 做了什么
`web/src/routes/class/+page.svelte` 2,372 → 1,096 行；拆出的东西在 `web/src/lib/class/`（模块表见 `web/README.md`）。
纯重构，**行为和长相不变**（判据见下）。按 Svelte 官方 best practices：状态放 `.svelte.ts` 类、可写 `$derived` 代替 effect 同步、
`<svelte:document>` 代替 onMount 里挂监听、`class={[…]}` 代替 `class:`。

## 怎么验的
- 结构 + 计算样式快照（37 个 CSS 属性，逐元素）：20 个状态对照 origin/main **0 差异**。含 `?state=listening|nomic|reconnect`、
  示例回放 + 更多 / 亮色 / 没听懂 / 关侧栏 / 中文、窄屏 700/600，以及拦截接口伪造的实时总结 / 一些事儿（打开、记下、存失败）/
  课前回顾（点开、收起）。比较器做过反例（换一个状态的快照进去 → 报 89 处差异）。脚本：`web/scripts/class-snapshot/`（用法见那里的 README）。
- `npm run check` 0 错 0 警告；`svelte-autofixer` 各组件 0 issue；网页各组测试除两条 drift（见「已知的」）外全过；`npm run build` 过；新增 `tests/class/status.test.ts`（70 格对照拆前原式，做过变异）。

## 没覆盖到的（只靠读代码）
真开课才有的：横幅（还在上课吗 / 自动下课倒计时 / 额度 / 本机翻译）、「更多」里麦克风 / 说话人 / 课件三行、拖课件遮罩、小窗、接回。
→ 合并前真开一节课（或 `scripts/e2e-live.mjs`，会花 test key）。

## 已知的
- 三个待验收分支都改过 `class/+page.svelte`：pause（+63 行）、caption-focus（+16）、meter（1 行）。先合哪边另一边要手搬，改动量小。
- `tests/core/drift`、`tests/prep/python-drift` 在这个 worktree 会红：脚本默认拿 `~/lecture-live`（停在旧分支）当桌面源。
  拿 origin/main 自己比也有 `stream_core.py` 切片漂移 —— **main 上本来就有**，和这次无关，另记。
- 页面还有约 560 行脚本：开课接线 / 离开回来 / 自动下课 / 标记。下一步可再拆「标记」（marks + 接回）和「离开回来」两块。
