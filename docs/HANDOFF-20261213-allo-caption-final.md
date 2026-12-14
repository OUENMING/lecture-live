# 交接：Allo 全站字体 + 字幕层次定稿版（2026-12-13）

> 会话「CLife审美设计规范调研记录」。分支 `caption-final-20261213`（worktree `~/lecture-live-caption`），基于 main `eee4c79`。不 push。

## 提交

| 批 | 提交 | 内容 |
|---|---|---|
| A 字体 | `cee67d7` | `static/fonts/allo/`（66 KB 拉丁子集 + OFL）、`tokens.css` 的 `--cl-font = 'Allo', var(--cl-font-system)`、`app.html` 预载、课后笔记走 `--cl-font-system`、`Stream .en` 开 ss02 / 关 clig、`DESIGN.md` 字体规矩 |
| B 字幕定稿版 | 见 `git log` | `Stream` 新 prop `final`；上课页 `?cap=final` |
| C Stream 精简 | 见 `git log`（分支 `stream-tidy-20261213`） | 逐格 FLIP 抽到 `ui/tail-glide.ts`；canon-contract 加「'Allo' 只在 tokens.css」 |

## 接口

`Stream` 新增 `final?: boolean`（默认 false）。带上它：当前句停在视口 0.8 高、大一档，历史句缩到 0.8、暗到 0.5，含 `focus` 的全部行为。不带时默认路径快照 0 差异（27 态）。

## B 批的动效做法（Stream 是风险区，读这段再改）

1. **整列 FLIP**：原有的锚点逻辑不变；底部留白（`restPad`）变了多少并进位移 `d`。
2. **最底 4 格逐格 FLIP（`ui/tail-glide.ts`：`remember` / `take` / `apply`）**：草稿行 → 「上一句」行 → 定稿行是三个不同元素，原来接手那一帧直接跳（桌面 40 s 里 8 次、最大 136 px，9 次缩放一帧跳完）。DOM 更新前记下每格「眼睛看的那行」的屏上位置 / 缩放 / 透明度（`remember`：`$effect.pre` 和草稿状态机 `run()` 里各叫一次，8 ms 内只留第一份），更新后**按字认人**：先给新来的非草稿行，再给原元素，最后给新草稿行；英文开头字母数字公共前缀 ≥ 12（短的看全长），多个候选取最长。
3. **当前句按住（`pinEl`）**：当前句自己排版没挪、只是上面被推走（英文折行 / 留白变化）→ 反着抵掉整列的 `d`。`restPad` 只按「眼睛看的那行」（中文，只英时英文）超出预留来吃留白。
4. 退场缩小与整列滑同一时长：`--slide` = 脚本里的 `DUR`（420 ms）。

量具（scratchpad，非仓库）：逐帧记录每句的位置 / 缩放，判「某行相对整列一帧挪 > 20 px」和「缩放一帧变 > 0.08」；采样放在绘制之后（rAF → setTimeout 0）。

| | 改前（final 初版） | 改后 |
|---|---|---|
| 桌面 1440×900 | 8 次跳（最大 136 px）+ 9 次缩放一帧跳完 / 40 s | 0 + 0 / 60 s |
| 手机 375×700 | — | DOM 采样 4 次 27 px；按真实绘制帧（CDP screencast）25 s 只有 1 次 14 px |
| 只中 / 只英 | — | 0 / 0 |

已知遗留：视口特别矮（≤ 320 px）且当前句比视口还高时，偶有一帧整列错位（DOM 采样看到 217 px），没查完。小窗不用 `final`，不受影响。

## 还没做

2. 关键词粗体：英文可直接按术语表；中文要先补英 → 中译名（网页没有，`term_zh` 没人填）。
3. 走神回来提示（原型有）。
4. ~~`?cap=final` 改默认~~：12-14 Owen 真课录音验过「没有什么问题」，已改（分支 `cap-default-20261214`）。上课页默认定稿版，`?cap=classic` 回旧版对照；小窗 / 门面仍是旧版。发版要 Owen 点头。
