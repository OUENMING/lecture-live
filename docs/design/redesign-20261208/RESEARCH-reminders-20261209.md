# 上课页提醒：补充调研 + 收敛方案（2026-12-09）

范围：上课页的三件提醒 —— 一些事儿（截止 / 作业）、课前回顾、认课（下课弹窗），以及底部控制条自动隐藏。
前文：`BRAINSTORM-a2.md`（HAI 准则、信息气味）、`DEAI-a3.md`（去 AI 味）、`docs/reference/RESEARCH-web-ux-behavior-20261208.md`（28% 课时页面隐藏、0/25 开课填课名）。本篇只补前几篇没覆盖的缺口。

## 一、结论表

| # | 结论（原子） | 来源 | 源日期 | 置信度 |
|---|---|---|---|---|
| 1 | 外围任务在主任务**进行中**弹出，比在任务边界弹出：完成时间多 3–27%，错误翻倍，烦躁多 31–106%；推迟几秒到粗边界就能大幅缓解 | [Bailey & Konstan, CHB](https://www.sciencedirect.com/science/article/pii/S074756320500107X) | 2006 | 高（原文摘要，N=50） |
| 2 | 把通知推迟到断点送达，比立即送达烦躁更低、反应更快；内容相关度决定该在哪一级断点送 | [Iqbal & Bailey, CHI](https://dl.acm.org/doi/10.1145/1357054.1357070) | 2008 | 高 |
| 3 | 粗断点打断 ≈ 没打断；细断点打断恢复更慢、负荷更高，频率高更糟 | [Powers & Scerbo, Human Factors](https://journals.sagepub.com/doi/10.1177/00187208211009010) | 2021/2023 | 高（与 #1#2 独立一致） |
| 4 | 外围显示的变化分级：突变 / 明显动效抓焦点（interrupt），慢淡入、极少运动只让人「知道」（make aware / change blind）；慢淡入是测试中最好的次要显示动效，对主任务不构成打断 | [Matthews et al. 2004](https://dl.acm.org/doi/pdf/10.1145/1029632.1029676)；[McCrickard et al. IJHCS](https://www.sciencedirect.com/science/article/abs/pii/S1071581903000223) | 2004 / 2003 | 高（两个独立组） |
| 5 | 看带字幕的讲课视频，眼睛约 28%（母语中文字幕）–44%（英文字幕）的时间停在字幕区；中文字幕降低走神、理解 +12% | [Yonamine & Zhao, Perspectives](https://www.tandfonline.com/doi/full/10.1080/0907676X.2026.2678403)（已读全文核数） | 2026-06 | 中（单篇，n=102） |
| 6 | HAI 准则：G3 按情境选时机；G8 忽略要省事；G9 改错要省事；G10 拿不准时给几个选项或退让；G11 说明为什么 | [Microsoft Research / Amershi et al. CHI](https://www.microsoft.com/en-us/research/blog/guidelines-for-human-ai-interaction-design) | 2019 | 高（canonical） |
| 7 | 系统在模糊样本上给**错的**建议，人的正确率 69%→42%；给对的建议只 69%→76%。拿不准就别给建议 | [Know What Not To Know, CHI EA](https://dl.acm.org/doi/fullHtml/10.1145/3563703.3596622)（已读全文核数） | 2023 | 中（单篇、虚构任务） |
| 8 | 给 3 个推荐比给 1 个，接受率更高（选择自主感）；6 个开始明显耗时 | [Fink et al. CHB](https://www.sciencedirect.com/science/article/pii/S0747563224001122)；[Buschek et al. CHI](https://dl.acm.org/doi/10.1145/3411764.3445372) | 2024 / 2021 | 中（两个独立组，场景不同） |
| 9 | Apple 的「找到事件」：邮件顶部横幅 添加 / 忽略；没确认的放进单独的「Siri 建议」日历，不进正式日历 | [Apple Mail 帮助](https://support.apple.com/guide/mail/use-information-found-in-mail-in-other-apps-mlhleed80167/mac)；[Apple Calendar 帮助](https://support.apple.com/guide/calendar/use-siri-suggestions-iclc121e66ee/mac) | 2026 抓取 | 高（canonical） |
| 10 | 学生端 Glean（glean.co）：课上只做一键标记（1 标题 / 2 重要 / 3 待复习），任务课后集中到一个列表 | [Glean Quick Notes](https://glean.co/resources/stay-focused-with-quick-notes)；[Glean 产品页](http://glean.co/product/glean-study-tool) | 抓取 2026-12 | 高 |
| 11 | 会议工具：Otter 会中有实时总结，行动项主要在会后摘要邮件里推；Teams 回顾在会后；企业版 Glean 会中「Catch me up」是**用户点了才**总结最近 2 分钟 | [Otter](https://otter.ai/zoom)；[Otter 摘要](https://help.otter.ai/hc/en-us/articles/9156381229079-Meeting-Summary-Overview)；[Teams](https://support.microsoft.com/en-us/teams/meetings/recap-in-microsoft-teams)；[Glean docs](https://docs.glean.com/user-guide/assistant/meeting-notes) | 2025–2026 | 高 |
| 12 | 课开头 5–8 分钟复习上节（老师主导）是有效教师的共同做法 | [Rosenshine, American Educator](https://www.aft.org/sites/default/files/Rosenshine.pdf) | 2012 | 高（canonical 综述） |
| 13 | 课前问题只对**被问到的内容**有效（g=.66），对其他内容无效（g=.01）；课堂环境里效果减弱 | [Educ Psych Review 元分析](https://link.springer.com/article/10.1007/s10648-025-10075-7)；[Geller et al. 2017](https://link.springer.com/article/10.1186/s41235-017-0078-z) | 2025 / 2017 | 高 |
| 14 | 网课开头做预测试能降低走神 | [Pan et al. JARMAC](https://www.sciencedirect.com/science/article/abs/pii/S2211368120300577) | 2020 | 中 |
| 15 | 播放器控件自动隐藏：2 秒无操作淡出；键盘焦点在控件里就不隐藏；打开的菜单「锁住」控件；暂停时常显；触屏轻点切换 | [Video.js 文档](https://videojs.org/docs/framework/html/how-to/show-and-hide-controls) | 抓取 2026-12 | 高（canonical） |
| 16 | WCAG 2.2 SC 2.4.11（AA）：拿到键盘焦点的控件不能被作者内容完全遮住 | [W3C WCAG 2.2](https://www.w3.org/TR/WCAG22/) | 2024-12 | 高 |

**未核 / 没查到**
- 课堂直播字幕场景下「提醒打断」的直接实验：没找到，上面 #1–#4 是一般任务的结论，外推。
- 「开课前回顾卡」对大学生的直接效果：没找到；#12 是老师主导复习，#13#14 是预测试，都不是「看一张卡」。
- 桌面端 8 秒变暗这个数字：没有文献依据，是作者手调。

## 二、三条原则（从上表收敛）

1. **课上只「让人知道」，不「要人处理」**（#1–#4、#11）。决定放到粗断点：下课。课上只亮一个计数，用慢淡入，不弹、不跳、不闪。
2. **拿不准就退让**（#6 G10、#7）。猜课、猜截止日期都可能错，错的建议比没建议伤得多：不预选、不自动归档，给 ≤3 个候选 + 自己输入 + 跳过。
3. **离字幕远一点**（#5）。字幕区吃掉三到四成的视线，提醒只放在控制条那一行，不压到字幕上，也不在字幕旁边动。

## 三、收敛方案

### A. 一些事儿

| 时刻 | 表现 |
|---|---|
| 识别到第 1 件 | 控制条左侧出现小胶囊「一些事儿 1」，400 ms 淡入，不位移、不闪烁。不自动展开 |
| 控制条自动隐藏时 | 胶囊**不跟着隐藏**，留在原位降到 55% 不透明（像 Video.js 的「锁」：有未处理就常驻） |
| 点胶囊 | 控制条上方弹卡片（同「更多」面板位置）：每件一行 = 事情 + 推断日期（可改）+ 原话引用和时间点 + 记下 / 忽略 |
| 不理它 | 什么都不用做（G8）。课上不再提醒 |
| 下课弹窗 | 「N 件事还没定」一行，点开同一张卡片。仍可跳过；跳过的留在一些事儿页「待确认」区（Apple「Siri 建议」日历那种隔离区，#9） |

- 日期只写「可能是 12-15 周一」这种带「可能」的说法（G2），原话引用给出处（G11）。
- 网页端识别要等一轮实时总结（约 80–166 s），对这件事反而合适：天然是批量送达，不追求即时。

### B. 课前回顾

- **只在有把握时出现**：按上课时间猜课（同星期几、开课时间 ±30 分钟、这门课已有 ≥2 节归过档）。猜不出就不显示（退让，#7），不问「这是哪门课」。
- 位置：字幕区还空着时放在舞台中央；标题写「像是 〈课名〉 的下一节」+「不是」按钮（G9，点了就收起，下课弹窗也不再预选这门）。
- 内容：上节 3 条要点 + 1 道自测题，答案点开才显示（先回忆再看答案，#13 对被问到的内容有效）。
- 第一句字幕出现 → 卡片 300 ms 淡出，收成「上节回顾」一个入口放进侧栏顶部，可再打开（G7）。不打断字幕。

### C. 认课（下课弹窗）

- 粗断点（#2#3），可以要用户做一次决定。
- 候选 ≤3 个 + 「新课程」输入 + 跳过（#8）。
- **不预选**，除非 B 的时间猜测和内容匹配都指向同一门；预选时也只是高亮，按钮仍要点（#7）。
- 跳过 = 不归档，之后在笔记库能补（G9）。不做「跳过后自动归课」（12-08 已定：留一法门槛泄漏）。

### D. 控制条自动隐藏（已做的部分 + 补两条）

已做：2.5 s 淡出、焦点在控制条里不隐藏、「更多」打开时不隐藏、点一下回来。
补：
1. 连接断开 / 出错时控制条常显（对应播放器「暂停时常显」，#15）。
2. 隐藏态用 `visibility: hidden` 配合淡出结束，或确认 Tab 进来会先唤醒再聚焦，满足 SC 2.4.11（#16）。

## 四、要 Owen 拍板的

1. 一些事儿课上**只亮计数、不弹卡片**（推荐），还是像桌面那样新出现时亮着 8 秒再变暗？
2. 课前回顾靠**上课时间猜课**，猜不出就不显示（推荐）；还是开课时问一句课名？（数据：0/25 开课填课名。）
3. 下课弹窗放两块（认课 + N 件事还没定），还是只放认课、一些事儿全留到一些事儿页？

## 五、工作量

| 块 | 估时 |
|---|---|
| A 胶囊 + 卡片 + 下课一行 | 约 2 h |
| B 按时间猜课（新纯函数 + 测试）+ 回顾卡 + 收起入口 | 约 2 h |
| C 下课弹窗候选 | 约 1.5 h |
| D 两条补丁 | 约 20 min |
