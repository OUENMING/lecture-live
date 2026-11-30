# ClassLive 桌面版 · 用户可改设置全清单

已加载 skill：`verification-before-completion`、`codebase-design`

读的范围：`entry_panel.py`、`overlay.py`、`entry_launch.py`、`cl`、`paths.py`、`final_asr.py`、`main.py`、`docs/HANDBOOK.md`（只读，未跑 `main.py` / `cl`，无网络）。
行号为当前工作区版本。

## A. 开课面板（`entry_panel.py`，双击 .app → 课程卡片）

| 设置 | 现在在哪改 | 存储 | 代码出处 | 面向谁 |
|---|---|---|---|---|
| 云端转写（勾选项，筹码「云端转写 · 英文更准」） | 标题行「就绪胶囊」→ 弹出菜单顶层勾选 | `~/.classlive/cloud-asr.json:{enabled,acknowledged}` | `entry_panel.py:3329`、`:3418`、`final_asr.py:105/123`、`paths.py:358` | 普通用户（隐私开关） |
| 测试模式（勾选项，「测试模式：开/关」） | 同上胶囊菜单 | 仓库根 `.test-mode`（内容 `1`/`0`） | `entry_panel.py:383`、`:2898`、`:3428`；`entry_launch.py:66-98` | 开发/作者（界面上看不出「会录音+上传」） |
| 笔记库路径（Obsidian vault） | 就绪胶囊「笔记库 → 选文件夹」 | `~/.classlive/vault`（纯文本一行） | `entry_panel.py:3072`、`obsidian_writer.py:79`、`paths.py:253` | 普通用户 |
| 翻译 key / Jev key（通行码） | 就绪胶囊「翻译引擎 → 填 key」，或 `cl setkey` | `~/.classlive/credentials`、`~/.classlive/jev-key`（0600） | `entry_panel.py:3007`、`:3487`、`paths.py:151/345`、`keyentry.py:74` | 普通用户 |
| 语音模型（下载缺的 / 下载推荐草稿模型） | 胶囊菜单「语音模型」子菜单 | `~/models/…` + `~/.classlive/models.json` | `entry_panel.py:3358`、`:2966`、`:3117`、`paths.py:240` | 普通用户（一次性，非调参） |
| 课程选择 / 开始上课 | 卡片「开始上课」 | 仓库根 `.course` | `entry_launch.py:66`、`:153` | 普通用户 |
| 课表导入（.ics 拖进来 → 解析确认后才建课） | 面板拖放 | `~/.classlive/timetable.json` | `entry_panel.py:4208`、`:5635`、`paths.py:300` | 普通用户 |
| 删除课程 | 卡片右键菜单「删除课程…」 | `paths.removed_dir()`（`~/.classlive/removed/`） | `entry_panel.py:1961`、`paths.py:115` | 普通用户 |
| 更新（现在更新 / 下课后自动装 / 跳过） | 胶囊「更新」项 | `~/.classlive/update-check.json`、安装目录 `.update-seen`/`.update-skip` | `entry_panel.py:3286-3327`、`update.py:1590/2174`、`paths.py:311` | 普通用户 |
| 就绪条已读（提示不再弹） | 关掉就绪条本身 | `~/.classlive/ready-dismissed` | `paths.py:210` | 内部（用户无入口） |

## B. 课上悬浮窗（`overlay.py`）

| 设置 | 现在在哪改 | 存储 | 代码出处 | 面向谁 |
|---|---|---|---|---|
| 窗口尺寸（宽 × 收起态高） | 直接拖面板右下角 | 仓库根 `.window`（`860x292` 形式） | `overlay.py:204`、`:2652`、`:2676` | 普通用户 |
| 显示行数（可视行） | 不直接暴露，随宽度按档位算（`LINE_TIERS`） | 代码常量 `overlay.py:167`、`transcript_view.py:240` | `overlay.py:208` | 开发 |
| 字号（中文 18pt / 英文 12pt / 章节条 12pt） | 无界面上调 | `uitokens.py:45/49`、`overlay.py:673` | `overlay.py:166`、`uitokens.py` | 开发 |
| 透明度（scrim α、文字 α 阶梯） | 无界面上调 | `uitokens.py:18`、`SCRIM_ALPHA` / `TEXT`/`TEXT_EN`/`DRAFT_ZH` | `uitokens.py:18-33` | 开发 |
| 位置（右上角 -40px / 底部 +78px） | 只能拖动窗口，位置**不记忆** | 硬编码 | `overlay.py:2200` | 开发（记忆只有尺寸） |
| 翻译档位（双语 ↔ 只英·校） | 顶栏胶囊点一下循环 | 运行时状态，不落盘 | `overlay.py:299`、`:6652` | 普通用户（每次重开回默认） |
| 保持在最前 | 菜单栏图标 → 勾选项 | 运行时不落盘 | `overlay.py:2091`、`:6996` | 普通用户 |
| 鼠标穿透 | 菜单栏图标 → 「开启/关闭鼠标穿透」 | 运行时不落盘 | `overlay.py:2101`、`:7006` | 普通用户 |
| 隐藏字幕 / 显示字幕 | 顶栏「–」+ 屏幕边小把手 + 菜单栏 | 运行时不落盘 | `overlay.py:1879`、`:6723` | 普通用户 |
| 实时总结 / 右栏 | 顶栏章节条 或 菜单栏「实时总结」 | 运行时不落盘 | `overlay.py:2112`、`:5464` | 普通用户 |
| 布局 d / classic | 只能环境变量 `CLASSLIVE_LAYOUT` | 环境变量 | `overlay.py:60` | 开发 |

## C. 环境变量（`docs/HANDBOOK.md` §6.1，行号 327–372）

用户会关心（隐私 / 行为）：

| 设置 | 存储 | 代码出处 | 面向谁 |
|---|---|---|---|
| 云端定稿总闸 `CLASSLIVE_CLOUD_ASR=0` | 环境变量 | HANDBOOK:355、`final_asr.cloud_forced_off` | 普通用户（但只能走终端，.app 用户没有） |
| 实时识别 `CLASSLIVE_STREAM_ASR=off` | 环境变量 | HANDBOOK:356 | 普通用户（同上） |
| 草稿开关 `CLASSLIVE_DRAFT_ENGINE=auto\|off` | 环境变量；`.app` 用户写仓库根 `.draft-engine` | HANDBOOK:331、`cl:339-345` | 普通用户（只能手写文件） |
| 自动更新 `CLASSLIVE_NO_AUTO_UPDATE` | 环境变量 | HANDBOOK:362 | 普通用户 |
| 更新检查 `CLASSLIVE_NO_UPDATE_CHECK` | 环境变量 | HANDBOOK:363 | 普通用户 |
| 镜像 `CLASSLIVE_NO_MIRROR` | 环境变量 | HANDBOOK:364 | 普通用户 |
| 实时总结 `CLASSLIVE_LIVE_SUMMARY=0` | 环境变量 | HANDBOOK:347 | 普通用户 |
| 跳过面板 `CL_NO_PANEL` | 环境变量 | HANDBOOK:371 | 开发 |

纯开发 / 调试 / 测试接缝（这批**不应进设置面板**）：
`CLASSLIVE_DRAFT_TRIGGER`(327)、`DRAFT_CONTEXT`(328)、`DRAFT_MODEL_DIR`(332)、`DRAFT_HOLDBACK`(333)、
`CLASSLIVE_VAD_VALLEY`(329)、`SEG_SENTENCE`(330)、`LAYOUT`(334)、
`NOTE_MERGE`(335)、`NOTE_PLAN`(336)、`NOTE_READER`(337)、`NOTE_GROUND`(338)、`NOTE_VISUAL`(339)、
`NOTE_VGATE`(340)、`NOTE_DEBUG`(341)、`NOTE_TERM_EN`(342)、`NOTE_WORKER`(343)、
`CLASSLIVE_DEBUG_CTL`(344)、`DEBUG_CTL_TEXT`(345)、`LLM_DIRECT`(346)、`LIVE_TERMS_MAX`(348)、
`JEV_TERMS`(349)、`TERM_ZH`(350)、`TERM_ZH_MAX`(351)、`LIVE_LOG`(352)、`UPLOAD`(353)、
`UPLOAD_ENDPOINT/_TOKEN`(354)、`REGION_PROBE`(357)、`SEMANTIC_SEAL`(358)、
`STREAM_ASR_ENDPOINT`(359)、`ASR_ENDPOINT`(360)、`ASR_TOKEN`(361)、`DEBUG`(365)、
`FROM_APP`(366)、`NO_STARTUP_HUD`(367)、`STARTUP_TRACE`(368)、`PYVER`(369)、`LOCK_DIR`(370)、
`CL_RESTARTS`(372)。

## D. `~/.classlive/` 与仓库根的小文件（`paths.py`）

| 设置 | 现在在哪改 | 存储 | 代码出处 | 面向谁 |
|---|---|---|---|---|
| 笔记库 | 面板「笔记库」 | `~/.classlive/vault` | `paths.py:253` | 普通用户 |
| 云端转写开关 | 面板勾选项 | `~/.classlive/cloud-asr.json` | `paths.py:358` | 普通用户 |
| 通行码 / Jev key | 面板填 key 框 | `~/.classlive/credentials`、`jev-key` | `paths.py:151/345` | 普通用户 |
| 课表 | 拖 .ics | `~/.classlive/timetable.json` | `paths.py:300` | 普通用户 |
| 测试模式 | 面板勾选项 | `<repo>/.test-mode` | `entry_launch.py:67` | 开发 |
| 草稿开/关 | **手写文件** | `<repo>/.draft-engine` | `cl:339-345` | 普通用户（唯一入口是个文本文件） |
| 当前课号 | 面板开始上课 | `<repo>/.course` | `entry_launch.py:66` | 内部 |
| 悬浮窗尺寸 | 拖窗口 | `<repo>/.window` | `overlay.py:204` | 普通用户 |
| 见过哪版介绍 / 老 key 已搬 | 无界面 | `tour-seen`、`key-cleared` | `paths.py:232`、`:220` | 内部 |
| 模型版本、更新结论、地区探测、上传台账 | 无界面 | `models.json`、`update-check.json`、`region-probe.json`、`upload-*.json` | `paths.py:240/311/371/268` | 内部 |

（`paths.py` 工作区当前为 ` M` 修改态 —— 行号按**当前磁盘版本**读，非 HEAD。）

## E. 命令行（`main.py` argparse，5702–5757）

普通用户会用：`--course`(5746)、`--vault`(5757)、`--save-notes ask|yes|no`(5747)、`--api-key`(5745)、
`--ui terminal|overlay`(5705)、`--polish auto|off`(5753)、`--context`(5735)、`--cloud-model`(5743)。
偏测试 / 开发：`--source`(5702)、`--path`(5703)、`--speed`(5704)、`--model-dir`(5706)、
`--final-model-dir`(5730)、`--test-mode`(5708)、`--record-audio`(5714/5717)、`--record-float`(5723/5726)、
`--no-bundle`(5728)、`--cloud-context`(5737)、`--engine`(5740)、`--polish-model`(5756)、`--glossary`(5733)。

## 散落、用户找不到的设置

1. **`.draft-engine` 是个手写文本文件** —— 面板里没有入口，路径在仓库根（.app 用户根本不知道仓库在哪），HANDBOOK:331 自己写着「App 用户唯一开关」。
2. **`.test-mode` / `.window` 藏在仓库根** —— 目录被 `git pull` 重写风险区，且用户从界面上完全看不到「这节课会录音 + 上传」。
3. **隐私总闸只有环境变量**（`CLASSLIVE_CLOUD_ASR` / `CLASSLIVE_STREAM_ASR`）—— 双击 .app 起的那条路继承 launchd 环境（`paths.py:253` 注释里就吃过同款亏），普通用户没有路走。
4. **字体 / 行数 / 透明度 / 位置全是常量** —— 四个维度在 `uitokens.py:18/45/49` 和 `overlay.py:167/2200` 硬编码，只有尺寸能从界面拖，位置连记都不记。
5. **翻译档位、置顶、穿透不落盘** —— 每次重开都回默认（`overlay.py:299/6996/7006` 只有运行态），用户每次上课要重设一遍。
6. **同一件事三个入口三个名字**：`测试模式`（面板菜单）、`云端转写`（面板菜单）、14 个 `CLASSLIVE_NOTE_*`（课后笔记行为）—— 用户找不到，作者也只能靠 HANDBOOK 表格查。
7. **命令行与面板语义重复**：`--course` / `--vault` / `--save-notes` / `--engine` 在面板上都有对应项（或没有），值域还不同（`--engine local` 已退休只打印警告，`cl:250`）。
8. **`~/.classlive/` 里 12 个文件用户全看不见** —— `ready-dismissed`、`tour-seen`、`key-cleared`、`models.json` 这些"用户决定"类状态没有查看/重置入口，只能删文件。

（未验证项：以上均为静态阅读 `path:line` 结论；未启动程序做运行时核对 —— 任务边界要求不跑 `main.py` / `cl`。）
