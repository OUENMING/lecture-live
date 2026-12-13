# 字幕信息层次：调研 + 原型交接（2026-12-12）

分支 `web-integrate-20261212`（worktree `~/lecture-live-integrate`）。本文档只记录「上课页字幕的注意力 / 焦点」这一条线的调研结论、原型与落地方案。原型是独立 HTML，**仓库代码未改动**。

## 1. 结论先行

- 现状问题：焦点被钉在贴底一行（中心 y ÷ 视口高 = 0.95、底边留白 2px），屏幕上 13 行里 11 行是 0.5 透明度；旧句占了 60% 高度却不可读。
- 推荐落地：**V18**（只有当前句亮 + 草稿不灰）。若「当前句明显更大且少跳」优先，选 **V16**（当前句脱离滚动流）。
- 不推荐：V2 / V3（钉住当前句、历史淡掉）——唯一找到的用户视角证据说连续滚动流更利于跟课。

## 2. 现状（只读量测，2026-12-12）

代码位置（`web/src`）：

| 职责 | 文件 |
|---|---|
| 字幕流组件（上课页 / 门面 / 小窗共用） | `lib/ui/Stream.svelte`（618 行） |
| 草稿空档桥接状态机 | `lib/ui/draft-hold.ts` |
| 换字只淡变了的词 | `lib/ui/grow.ts`、`Grow.svelte` |
| 小窗字幕 | `lib/ui/PipCaptions.svelte` |
| 上课页接线（`?cap=focus`、`?bridge=0`） | `routes/class/+page.svelte:44-46, 113-123, 726-737` |
| 会话（`rows / draftEn / draftZh` 出口） | `lib/session/live.svelte.ts` |
| 识别 / 翻译 | `lib/asr/soniox.ts`、`lib/translate/*` |

关键实现行（`Stream.svelte`）：

- `:383` `.col` flex-end 贴底；`:385` 底部留白 `2px`
- `:400` `opacity = max(0.5, 1 − age × 0.22)`；`:472` focus 模式 0.3/档
- `:367` 顶部渐隐 mask 32%；`:120` `HOLD_MS = 2500`；`:132` `WINDOW = 200`
- `reflow()`（约 `:230-260`）：以「上一句定稿」为锚做整列 FLIP

实测（puppeteer + focus worktree 的 `static/demo/replay.json`，1440×900 / 480×400）：

| | 上课页 | 窄屏 |
|---|---|---|
| 字幕视口 | 922 × 711 | 413 × 256 |
| 行宽 | 876（已顶满容器） | 374（已顶满） |
| 中文 / 英文字号 | 30.3 / 17.6 px | 25.6 / 14.8 px |
| 当前句中心 y ÷ 视口高 | 0.945 | 0.849 |
| 底边留白 | 2px | −3px（被裁） |
| opacity ≥ 0.7 的行数 | 2 | 2 |

## 3. 调研结论（逐条回过原文）

| 结论 | 来源 | 日期 | 置信 |
|---|---|---|---|
| 字幕每行 ≤42 字符、最多 2 行、优先一行；成人 ≤20 字符/秒 | Netflix Timed Text Style Guide（partnerhelp.netflixstudios.com/hc/en-us/articles/217350977） | 抓 12-12 | 高 |
| 字幕 ≤2 行、≤45 字符/行、**放在画面下三分之一居中** | Section508.gov/create/captions-transcripts/ | 抓 12-12 | 高 |
| 正文对比度 ≥4.5:1，大字 ≥3:1 | WCAG 2.2 SC 1.4.3（w3.org/WAI/WCAG22/Understanding/contrast-minimum.html） | 抓 12-12 | 高 |
| **低水平 L2 学习者优先读字幕**（阅读 > 听力，Z=−4.55, r=.82），高水平优先听；多说话人放大依赖 | Listen or Read?（pmc.ncbi.nlm.nih.gov/articles/PMC12024247/） | 2025 | 高 |
| 同文建议：分层移除字幕、**可调字幕不透明度**、动态字幕 | 同上 | 2025 | 高 |
| 双语字幕时视线强烈转向文字，**偏好上面那行**，母语置顶有优势 | Hearing once, reading twice（Cambridge, Bilingualism: Language and Cognition） | 2026-01 | 高（受试是 L2 学习者） |
| 人能跟上快字幕且偏好快 | Viewers can keep up with fast subtitles（PLOS One 10.1371/journal.pone.0199331） | 抓 12-12 | 高 |
| **实时字幕的视觉不稳定（改写 / 闪烁）损害体验**；稳定化：逐词对齐、语义相似度更新、平滑动画；N=123 | Modeling and Improving Text Stability in Live Captions（research.google，CHI 2023） | 2023 | 高 |
| 文本增强（加粗/高亮）长期暴露后效果混合，结论未定 | Applied Psycholinguistics（Cambridge, S0142716425100258） | 2025 | 中 |
| 关键词高亮比较过颜色 vs 粗体、句级 vs 词级、是否只标首次出现，结论与既有建议部分相反 | Kafle et al., ACM TACCESS 14(4)（dl.acm.org/doi/full/10.1145/3470651） | 2021 | 中（**具体结论未核**） |
| 在教师与字幕界面之间分配注意力显著增加认知负荷 | SeEar（CHI 2024, dl.acm.org/doi/full/10.1145/3613905.3650974） | 2024 | 中 |
| 自适应字幕 + 情绪线索，面向 DHH / ADHD 学习者 | arXiv 2603.15977 | 2026-03 | 中（预印本） |
| Teams 实时字幕：字号 / 颜色 / **行数 / 位置**可调 + 弹出独立窗口 | support.microsoft.com（use-live-captions-in-a-teams-meeting） | 抓 12-12 | 高 |
| Apple Music 歌词：逐行显示 + 实时高亮 + 翻译 + 可调大文本 | support.apple.com/en-cn/HT204459 | 抓 12-12 | 高 |
| 中文用户视角：连续滚动流让「眼睛随课堂往下走、不必跳出去」 | 今日头条文章（社区层） | 抓 12-12 | 低 |

**未核**：Kafle 2021 的具体结论（ACM 全文被挡）；Apple Music「当前行放大」的倍率；CHI 2025 SpeechCompass 细节；2026 年 Meet / Zoom / Teams 的具体字幕更新；中文课堂场景的字幕眼动实证。

本机计算（非引用）：t1 在 `#101113` 上，opacity 1 → 16.12:1、0.86 → 12.00:1、0.72 → 8.61:1、0.6 → 6.31:1、**0.5 → 4.70:1**、0.38 → 3.23:1、0.3 → 2.45:1。EN 17.6px 不算大字，**0.5 是它的合规下限**。

## 4. 原型

- 文件：`/tmp/caption-proto/index.html`（独立 HTML，不依赖仓库；截图在 `/tmp/caption-proto/shots/`）
- 预览：`http://127.0.0.1:3425/a/zdodlenamj3enrn6fxlekrp3xu/`（本机私有，artifact id `zdodlenamj3enrn6fxlekrp3xu`，v7）
- 时间轴：草稿打字（含模拟回改）→ 封口（定稿挂 pending）→ 0.9 s 后定稿译文到；每 3.4 s 一句
- 顶部实时指标：当前句中心 y ÷ 视口高、底边留白、当前句中文字号、opacity ≥ 0.7 行数、回改字符/分钟、行内容变化/分钟、当前句位移 px/分钟

| 版本 | 一句话 | 当前句位移 px/分钟 | 可读行数 |
|---|---|---|---|
| V0 | 现状（对照） | 2374 | 2 |
| V1 | 台阶 1/.86/.72 + 抬底 12% + 竖线 | 2515 | 3 |
| V2 | 当前句钉在视口 60%、×1.35 | 1518 | 2 |
| V3 | 歌词式（当前句 ×1.5 + 上一句小字） | 1657 | 3 |
| V4 | V1 + 中文在上（母语置顶） | 2886 | 3 |
| V5 / V6 | V1 + 句内关键词（色块 / 粗体） | 2778 | 3 |
| V7 | 块内 3 句同亮度同字号，离块慢淡 720ms | 2372 | 3 |
| V8 / V9 | V7 + 块 ×1.15 / 只当前句 ×1.25 | 2629 / 2662 | 3 |
| V10 | V8 + 当前块淡底板 + transform 平滑 | 2621 | 3 |
| V11 | V9 + transform 平滑 | 2835 | 3 |
| V12 | 当前句中英并排 | 3296 | 3 |
| V13 | 块内统一占位 + transform 做层级（零重排），×1.25 | 2797 | 3 |
| V14 / V15 | V13 / V11 思路，×1.42 | 3081 / 3029 | 3 |
| V16 | 当前句脱离滚动流（钉在底部），历史照常滚 | 0（只量当前句） | 3 |
| **V17** | V13 骨架，**只有当前句亮**，其余统一 0.5 | 2804 | 1 |
| **V18** | V17 + 草稿 / 未定稿不灰 | 2802 | 1 |

跳动分解：基线 V7 的 2372 是「每句上移一格」的必然位移；放大字号多出来的 250–710 是字号变化 → 行高变化 → 整列重排的无意义跳动。V17 / V18 没有额外跳动（降级只改 opacity + scale，不重排）。

## 5. 落地改法（V18，逐点对 `Stream.svelte`）

1. **亮度映射**（`:400` / `:472`）：只有当前句 `opacity: 1`；其余所有行统一 `0.5`（想灰得轻一点可提到 `0.6`，实测 6.31:1）。去掉逐行 age 衰减与 focus 的 0.3/档。
2. **布局统一 + transform 层级**：所有行 `font-size` 统一按当前句的大字号占位（`calc(var(--z) * 1.25)`），视觉层级用 `transform: scale(var(--sc))`，`transform-origin: left bottom`，`transition: transform 420ms var(--ease)`。当前句 `--sc: 1`，其余 `--sc: .8`。**不新增 layout 属性的过渡**。
3. **草稿不灰**：去掉 `.draft .zh, .pending .zh` 的 `--draft-zh`，改成主色 `--on-glass`。**字重不动**（保持 400，不跟定稿的 500）——字重一变宽度就变、换行跟着变、整列就跳。英文行保持 `--on-glass-2`（那是中英层级）。
4. **关键词粗体**：术语表驱动（`glossary/<课号>.txt` + `prep.py` 候选术语，零额外模型成本）。规则：每句 ≤2 个、同一词隔 3 句才再标、**只标当前句**（旧句的色块/粗体在 0.5 下会变成噪点，反把视线吸到旧句）。HTML 转义后再插 `<mark class="kw">`；缓存键必须是「纯文本 + 是否高亮」，否则重复 render 会把自己刚标的词抹掉。跨行要 `box-decoration-break: clone`。
5. **竖线**：当前句左侧 4px（复用 `.marked::before` 的做法，语义不同）。
6. **底边留白**：`calc(var(--z) * 3.2)`（现在 2px）。
7. **顶部 mask**：32% → 44%。

## 6. 硬约束（已踩过的坑）

- **不给 `font-size` / `max-width` / `line-height` 加 transition**：逐帧重排 + `ResizeObserver` 每帧派发，与 `reflow()` 的 FLIP transform 打架 → 抖动。要变就瞬切，视觉平滑交给 `transform`。
- **不动 `reflow()` / FLIP 时序**（`Stream.svelte` 注释里全是踩坑记录；交接文档 `docs/HANDOFF-20261211-caption-focus.md` 也明说）。
- **对比度下限**：历史句 ≥0.5（EN 17.6px 的 4.5:1 下限）。想让历史「退后」用字号 / mask / 间距，不要降 opacity。
- **拉宽无效**：行宽已顶满容器（876/922、374/413），`max-width: 34em` 不是瓶颈。
- **小窗（字幕视口 256px 高）装不下放大后的三句块**：V14/V15/V16/V17/V18 在 480×400 下都顶出视口。小窗要单独规则（建议只留当前句 + 上一句，不放大）。
- 原型未复刻 `HOLD_MS` / 草稿桥接 / `Grow`，**原型里的稳定性读数不是结论**；V2 / V3 / V16 的「回改」读数虚高（stage 换行时整段重建）。

## 7. 验证

- `web/scripts/class-snapshot/`（27 个状态，结构 + 37 个计算样式）：先补新状态再改，`node scripts/class-snapshot/snap.mjs <url> /tmp/new` + `python3 scripts/class-snapshot/cmp.py`。
- `web/scripts/caption-judge/`：逐帧判据；新增三个量——当前句中心 y ÷ 视口高（目标 0.60–0.72）、底边留白（≥10% 视口高）、opacity ≥ 0.7 行数。
- 稳定性（Google CHI 2023 口径）：回改字符/分钟、行内容变化次数/分钟、当前句位移 px/分钟。**V16 的「并入历史那一下」位移当前指标量不到，要单独加判据。**
- 示例回放：`?demo=1&lag=900`（`static/demo/replay.json` 在 `.gitignore`，当前 worktree 没有，借 focus worktree 的）。

## 8. 遗留 / 未做

- 小窗（PiP）规则未做。
- B 方向（密度分层：逐字 / 只中文 / 要点提炼）未做——研究显示低水平学习者优先读字幕，缩短文本是直接降负荷，可能是比「焦点在哪」更根本的解法。
- Kafle 2021 的结论未核（决定关键词用色块还是粗体；原型里 V5/V6 两版并列）。
- V4（母语在上）未验证是否值得做成选项。
