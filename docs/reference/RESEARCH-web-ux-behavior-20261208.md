# 网页版前端 × 用户行为调研（2026-12-08）

范围：说服性技术 / 用户引导 / 交互设计 / 生成式 UI 四个方向，对照网页版代码与真实遥测。
数据：`~/.classlive/web-data/telemetry`（截至 12-08），只算 boluo（22 节）+ xioazhu（3 节）有字幕的 25 节、共 15.3 h。**只有 2 人：结论是方向，不是统计。**

## 用户实际怎么用

| 观察 | 数 |
|---|---|
| 页面隐藏占课时 | 28.3%（11/25 节 ≥30%；12-01 上午三节 95–99%） |
| 开过置顶小窗的节数 | 2/25；另 1 节（12-01，UA Chrome 132，疑似套壳浏览器）连失败 3 次 `Internal error: no window` |
| 开课时填了课名 | 0/25 |
| 「没听懂」标记 | 共 8 个，7 节有 |
| 开课 → 首条中文 | 中位 13.6 s，p90 20.6 s，最大 45.6 s（xioazhu 首节，默认麦无声） |
| 下课选笔记 | 8/9（`note` 字段 12-02 起才有） |

盲区：`handler.js` 的 AE 把 `/v1/web/*` 全记成 `path=other`；前端只在上课页埋点。课后页看没看笔记、字幕模式 / 字号 / 侧栏 / 主题都量不到。

## 优化建议（按收益）

1. **自动小窗**：注册 `navigator.mediaSession.setActionHandler('enterpictureinpicture', …)`，在里面开 Document PiP。Chrome 120+ 条件是页面正在 getUserMedia 用麦克风，切标签页自动开、回来自动关。补的是那 28% 看不见字幕的时间。约 1–2 h（含 Windows Chrome 实测）。
2. **回顾别依赖开课课名**：回顾计划（`PLAN-web-recap-duties-20261208.md`）「没课名 → 不弹」对真实用户永不触发。接「第 4 节弹窗起名 / 跳过按内容归课」，并在下课弹窗顺带问课名。
3. **补埋点约 6 个**：after_view、自测揭晓、下载、模式切换、字号、侧栏。约 1 h。
4. **自测做成循环**：每题「会 / 不会」→ 不会的进下节课前回顾。约半天。
5. **离开那一刻提示一次**：小窗里有「没听懂」（M 键已支持）；开不了小窗的浏览器在用户切回来时提示一次换浏览器。约 1 h。

生成式 UI：笔记已是「模型出 JSON → 固定组件渲染」，与 A2UI 的组件目录思路一致，别改成模型直接写界面。

不建议：上课页做生成式界面（伤可预测性）、连续打卡 / 积分（与「克制」冲突，易成操纵）、新手引导教程。

## 来源（12-08 抓取）

| 结论 | 来源 | 源日期 | 置信度 |
|---|---|---|---|
| 正在用麦克风的网页，切标签页可自动开小窗 | https://developer.chrome.com/blog/automatic-picture-in-picture ；chromium `auto_picture_in_picture_tab_helper.h` | 2023-11-16 | 高 |
| 真实课堂：检索练习 g=0.37、间隔 g=0.20 | https://link.springer.com/article/10.1007/s10648-026-10225-5 | 2026-10-29 | 高 |
| NotebookLM 闪卡加「会 / 不会」+ 进度保存 | https://workspaceupdates.googleblog.com/2026/03/new-ways-to-customize-and-interact-with-your-content-in-NotebookLM.html | 2026-03-20 | 高 |
| A2UI 用组件目录约束模型；生成式界面对 Markdown 胜率 82.8% | https://developers.googleblog.com/a2ui-10-build-delightful-fast-reliable-agentic-experiences ；https://arxiv.org/html/2604.09577 | 2026-11-11 / 2025-11 | 高 |
| 界面不断变化伤可预测性 | https://www.nngroup.com/articles/generative-ui/ | 2024-03-22 | 中 |
| 中国学习者看双语字幕时中文行停留更久 | https://doi.org/10.1017/S0272263122000493 | 2023-09 | 中 |
| 引导要贴着任务、可跳过、讲收益 | https://fluent2.microsoft.design/onboarding | — | 中 |

## 未核

- 切到别的 app（不是切标签页）会不会触发自动小窗：官方只写了切标签页，要真机测。
- 英上中下要不要换：研究结论冲突，先不动。
- xioazhu 11-24 后不再用的原因：前 3 节每节都要手动换麦（「记住麦克风」12-02 才上线），也可能是学期结束。
