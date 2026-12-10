# 去 AI 味：调研结论和第三轮改动（12-08）

稿子：`a3-screens.html`，截图 `a3-home / a3-class / a3-desk / a3-library / a3-duties.png`。上一轮是 `a2-screens.html`，原样留着对比。

## 第二轮补充（12-08 晚）

Owen 又给了 3 份材料：unslop-anything（MIT，2026-11-09 建，今天 3,407 星）、Anthropic 官方 frontend-design skill、一份 last30days 社区汇总。读完后改了 4 处判断。

| 结论 | 来源 | 日期 | 置信度 |
|---|---|---|---|
| 「新的 AI 默认」在网页上很具体：Inter 或 **Geist** 全站、zinc/slate 灰、带边框阴影的卡片、标题下一行灰字、暗色模式只是同一布局换成灰 | unslop-anything `reference/web.md`, https://github.com/erkamyaman/unslop-anything | 2026-12-07 | 中高（和 Anthropic skill 第 5 类、tasteskill 互相印证） |
| 用户流失主要因为卡顿、bug、打断，不因为长得像 AI：500 万条应用商店差评里，稳定性约 41%、bug 约 35%、能靠设计解决的约 25%，「AI 功能打扰」只有 1–2% | unslop-anything `research/results/summary.md`（人工标 600 条 + 规则推全量，kappa 0.3–0.7） | 2026-11-16 | 中（规则一致性一般，只看手机应用） |
| Anthropic 仓库里的 frontend-design 和插件版是同一份，最近一次改写在 2026-09-03 | https://github.com/anthropics/skills/tree/main/skills/frontend-design | 今天核对，逐字节相同 | 高 |
| 不同模型的「设计人格」稳定且不同（Claude 像产品/品牌设计师，Kimi 中文排版强），可以多模型出稿再挑 | fomoxx 两轮实测, https://fomoxx.com/posts/ai-frontend-design-experiments/ | 2026-09-17，11-13 更新 | 中（作者自己说是模型×工具组合，不是纯模型排名） |
| 先写死设计规范（DESIGN.md：字体、色值、圆角、布局）再让 AI 写，比事后改有效 | last30days 汇总；Anthropic skill 的「先出 token 计划再写代码」 | 2026-12-08 | 中 |

未核：「只有 Anthropic 的 skill 把 AI 味从 5/10 降到 0」（汇总说出自 aiwithadele，页面抓不到正文）；「本月最火 4 个新 skill 里 3 个是去 AI 味」（Reddit 帖，站内被挡）；Frontier Design Benchmark 的 Elo 数字。这几条不进决定。

**因此改的 4 处**

1. **不用 Geist，也不用等宽字。** 它俩正是「新默认」的一部分。拉丁字母用系统字（Mac 是 SF，Windows 是 Segoe UI），中文 Mac 用苹方，没有苹方的电脑才下载 Noto Sans SC 切片（按 unicode-range，用到哪片下哪片，Mac 用户一个字体文件都不下）。时间码和通行码用系统字 + 等宽数字（tabular-nums）。
2. **首页三门课随机放，去掉学科切换。** 署名行写「每次打开随机放一门」。
3. **开课台中间那块空白换成 1 道自测题**（上节课的内容，答错能跳到老师第 24 分钟的原话）。把大片空白当「高级」本身就是一种 AI 默认；放题有依据：先回忆再上课（Roediger & Karpicke 2006）。
4. **代码检测**：unslop-anything 的检测器（只读代码、无依赖、不联网）扫 a3 稿 0 条。扫**现在线上的 web/src** 21 条，真问题集中在：「出错了」不说原因和下一步（class 页 2 处，人工核过）、5 个装饰小圆点、3 个一直闪的动画、1 个能点的 div（键盘够不到）、1 处去掉了焦点框。这些进代码时一起改。

这轮最重要的是第 2 条结论：**看着像不像 AI 不是用户走的主因。** 网页 UX 调研里那 5 条（自动小窗、回顾不靠课名、离开提示……）比换皮更影响留存，重设计要和它们一起做，不能只换外观。

## 一句话

AI 味是「没人做过决定」，不是哪种颜色或字体。把一个默认禁掉，模型会落到下一个默认。所以清单只用来查，真正让页面有自己的脸，靠的是只有这个产品才有的那一刻：**正在出来的那句字幕**。

## 调研结论

| 结论 | 来源 | 日期 | 置信度 |
|---|---|---|---|
| 用了生成式 AI，单人作品更好，但人和人之间更像 | Doshi & Hauser, Science Advances, https://www.science.org/doi/10.1126/sciadv.adn5290 | 2024-07-12 | 高（原文摘要） |
| 19 项研究、61 个效应量的元分析：同质化效应小但显著，d = 0.334 | ECCE 2026, https://dl.acm.org/doi/10.1145/3822301.3822304 ；同题期刊版 Behaviour & IT, https://www.tandfonline.com/doi/full/10.1080/0144929X.2026.2726451 | 2026-09 / 2026-08 | 高（两处同组作者，算一个来源；数字读了原文） |
| AI 生成界面能过无障碍检查，但设计模式高度一致（90 个界面 + 8 位设计师访谈） | DIS 2025, https://dl.acm.org/doi/10.1145/3715336.3735691 | 2025-07-04 | 高 |
| 原因叫「分布收敛」：没方向时模型取训练数据的中间值 | Anthropic, https://claude.com/blog/improving-frontend-design-through-skills | 2025-11-12 | 高 |
| 禁掉一个默认，下一个最可能的默认会补上；清单给不了方向，决定才能 | regards.design, https://www.regards.design/blog/make-website-look-less-vibe-coded ；LLM UI Smells 第 8 条, https://gist.github.com/birep/bb865b2799d3f86d55fde62d7911afbb | 2026-10-21 / 2026-12-08 | 中高（两个独立来源同意） |
| 同质化不是模型天生的，换输入方式能缓解（多人设提示词保住了多样性，样本小） | Computers in Human Behavior: Artificial Humans, https://www.sciencedirect.com/science/article/pii/S294988212600040X | 2026-05 | 中（作者自己说功效不够） |

Anthropic 现行的 frontend-design skill（今天读的）列了 5 类 AI 稿常见长相，**其中第 2 类「近黑底 + 一个亮色强调」和第 5 类的「中点连接的元信息、等宽小标签、偏色近黑代替黑」都和方向 A 沾边**。A 是 Owen 定的方向，照做；但这说明暗色本身不是 A 的辨识度，辨识度只能来自字幕那一刻。

知乎那篇（陶刚，2026-12-07）是 LLM UI Smells 的中文转述，把 8 种毛病分成两类，这个分法有用：
- **撞衫**：眉标、紫色、套娃卡片、表情、米色纸。平庸，但不算错。
- **说假话**：上下文泄漏的文案、常亮的状态灯、空洞营销腔。这是缺陷，必须改。

没查到 / 没核：「AI 味」在中文设计圈有没有正式研究（只找到文章和讨论）；Owen 给的 3 个链接里 zacharyzhang 那篇没有讲 AI 味，只讲动效连贯，我按动效规格用了。

## 方向（照 unslop 的五行写法）

- 产品：英文课实时看中文，下课拿到笔记和课务
- 性格：安静，不抢老师的话
- 世界：放映厅，灯关了，幕布上只有字
- 那一刻：一句英文还没说完，中文已经在长出来，没定的字是暗的
- 签名：没定的字变亮；麦克风电平条只跟真实声音动

换名字测试：把 ClassLive 换成别的产品名，首页还成立吗？不成立，因为整个首页就是一句正在翻译的课。

## a2 → a3 改了什么

1. **字体**（第二轮已改，见上）：第一版用过 Geist，它自带的全角逗号是窄的，中文逗号会变成「识别,也」；第二轮整个去掉 Geist。
2. **形状规矩**：能点的才是胶囊（按钮、输入框、开课胶囊、切换）；成块内容 16px；侧栏选中 10px。章节标签、课程签、事项类型不再做成胶囊，改成「、」连接的普通文字。
3. **说真话**：去掉「在听」+ 闪烁绿点，换成麦克风电平条（没声音就不动，出事了才写字）；日历的小圆点改下划线；「按上课时间猜的」改成「你周二 10 点的课」；「不装任何东西」改成「用 Chrome 或 Edge 打开就能用」。
4. **少装饰**：中点 0 个、破折号 0 个、感叹号 0 个（脚本扫过）；标题上方没有小灰眉标；数字和单位不拆行；首页说明拆成两句，不留单字孤行。
5. **首页署名**：演示片段写明来自 MIT OCW 9.13（CC BY-NC-SA 4.0），译文由 ClassLive 实时生成。正式上线前要按选定的经济学 / 计算机片段各自核许可。

## 动效规格（写代码时照这个）

一条曲线：`cubic-bezier(.22, 1, .36, 1)`。时长：按压 120 ms（缩到 0.97）、浮层 180–220 ms、面板和页面 300–400 ms。旧内容在前 30% 淡出，新内容在后半段进来。只动 transform 和 opacity，从不锁输入。减少动效时全部退成 150 ms 淡入淡出。

| 哪里 | 怎么动 | 为什么 |
|---|---|---|
| 字幕定稿 | 暗字在 160 ms 内变亮；整行用 transform 上移，不逐字弹出 | 告诉你哪句已经定了 |
| 开课台 → 上课 | 底部开课胶囊直接变成上课页的控制条（View Transitions，同一个 `view-transition-name`） | 点下去的东西就是下一个状态 |
| 一些事儿确认 | 点「记下」后卡片收起，这条落进下面列表对应日期，日历那天出现下划线（Svelte flip） | 看得见事儿去了哪 |
| 笔记库换课 | 侧栏选中块滑过去（200 ms），右侧列表交叉淡入，前 5 行每行晚 40 ms | 主次：先选中，后内容 |
| 进页 | 全站只有首页字幕在「打字」这一个入场动效，其他页面直接出现 | 一处用力，其余安静 |

## 还没定

- 亮色模式：Owen 选了全暗，暂时不做亮色；投影仪、白天自习时可能需要，先记下。
- Windows 125%/150% 缩放下的实测还没做，等进代码再跑截图。

参考：unslop（Damir Sokolovsky，CC BY 4.0，https://github.com/heydamir/unslop），本文的五行方向、形状和动效数字改编自它；oil-ui / oil-frontend（https://github.com/oil-oil/oil-frontend）；Zachary Zhang 的 App 动效文章（https://zacharyzhang.com/blog/app-animation，2026-12-01）。
