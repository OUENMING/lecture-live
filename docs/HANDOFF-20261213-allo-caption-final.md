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

## 12-14 打磨收尾

Owen 12-14 批的字幕打磨（任务池 #7）四项，结果如下。前面「已知遗留」里那条「视口特别矮时一帧整列错位」：重测 4 次没复现，30 s 真绘制帧一致，已关。

| 项 | 合进 main | 结果（用户看到的） |
|---|---|---|
| 1. 只改视口高度 | `a89cb60`（`78cb46b` + 审查 `fddeec2`） | 全屏 / 拖窗口高度后当前句马上回 0.8 高（原来等下一句才归位）。同批 ocr 审查修 5 条：认句去说话人标签、量底边扣残余平移、更新前快照按任务过期、过渡监听不再累积、减弱动效关掉退场过渡 |
| 2. 说明页门面 | `8b06dbf` | 示例字幕换成定稿版层次；交接时原来跳一次 66 px，现在 0 |
| 3. 小窗紧凑版 | `fc397b1`、`eb762b1` | `Stream` 的 `focus` / `final` 并成 `layout?: 'classic' \| 'focus' \| 'final' \| 'compact'`；小窗跟随上课页：定稿版时 `compact`（定稿版的层次，当前句不放大、贴底），`?cap=classic` / `focus` 时 `classic`。真小窗 480×320 逐帧 3 分钟：真跳 16 次 + 缩放一帧跳完 6 次 → 0 / 0（`pip-jumps.py` 复测：修前 `a521a8d` 22 / 6 —— 这次把 ±24 一帧去一帧回也算进去了 —— 修后 0 / 0） |
| 4. Windows 清单 | — | Mac 上去掉系统字 + Slow 4G 复现：第一句中文出来时还有 5 片 Noto 在下，约 1.4 s 里部分汉字先用兜底字再换。真机清单已交 Owen |

小窗 3 分钟那三类跳（读这段再动 `Stream` / `tail-glide.ts`）：
1. 英文折行：Grow 写字比 `Stream` 的同步重排晚一步，折行这一下量不到，等 ResizeObserver —— 小窗里它晚一帧派发，先画出没修正的一帧（中文下沉 24 px 再滑回）。定稿版的重排改成 `tick()` 之后（同一任务、绘制之前，「更新前」快照仍有效）。
2. 新草稿行只接旧草稿行的位置：否则刚冒出的 "So" 跟上一句 "So those are…" 前缀对得上，从上一句位置飞下来。
3. 「上一句」那一格 `{#key prevLine.en}` 按句换元素（同草稿行的 `{#key draftSeq}`）：同一个元素换字时 FLIP 按元素认人，刚下来的那句从「上一句」原位置起跳（79–112 px、缩放一帧跳完）。
另：`final` 从 prop 改成 `$derived` 时声明必须在草稿状态机 `$effect.pre` 前面（初始化时 `run()` → `remember()` 就读它）；放后面是 TDZ，只有真开小窗才炸。

### 判据脚本（`web/scripts/caption-judge/`，先起 dev server；退出码 0 = 过）

| 脚本 | 判什么 | 怎么跑 |
|---|---|---|
| `resize.py` | 只改视口高度时底部留白 ≤ 100 ms 重算、ResizeObserver 不连环 | `python3 scripts/caption-judge/resize.py http://localhost:5411`（无头） |
| `pip-console.py` | 真开小窗挂上 PipCaptions，主页面 + 小窗控制台 0 错误（默认 / `?cap=classic`） | `python3 scripts/caption-judge/pip-console.py http://localhost:5411`（有头 Edge，约 20 s） |
| `pip-jumps.py` | 真小窗逐帧：真跳 / 缩放一帧跳完，默认判据 0 / 0 | `python3 scripts/caption-judge/pip-jumps.py http://localhost:5411`（有头，默认 3 分钟 480×320；`--secs` `--size` `--query` `--px` `--scale` `--max-jumps` `--max-snaps`；`--save` 存帧、`--json` 只重算） |

小窗只能靠用户手势（按 P）打开，后两个必须有头。快照仍用 `scripts/class-snapshot/`（默认 / `?cap=classic` 对 main 0 差异）。

### 遗留

- **Windows 首次加载换字**：等 Owen 选 —— a. 字体栈 `'Microsoft YaHei UI'` 放 Noto 前（Windows 用系统字、不下载不换字，Mac 用苹方同理；我建议 a）· b. 留 Noto、预载最常用 2–3 片 · c. 不动。真机清单（Edge / Chrome）已交 Owen，结果没回来前别动字体栈。
- 桌面 / 手机上草稿行一帧 ±21–32 px 去而复返：DOM 采样抓到的没画出的中间态（CDP screencast 真绘制帧里没有），main 同样有，不算跳。
