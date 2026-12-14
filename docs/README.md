# docs/ —— 分区与索引

> 这个目录会乱，因为文档是按「一轮工作」长出来的，不是按主题。
> 本文件只答一件事：**哪份是哪类、什么时候读**。
> ⚠️ **它不含任何状态判断。** 某份计划做没做完、哪条账还开着 ——
> 那些**必然腐坏**，唯一去处是 `HANDBOOK.md §10`（自己也会旧，但旧了会很明显）。
> 本文件只写「这份是什么」，不写「这份对不对」。

## 三层分区

| 层 | 位置 | 怎么对待 |
|---|---|---|
| ⭐ **活文档** | 本目录根的 `PLAN-*.md` / `RESEARCH-*.md` / `DESIGN.md` / `HANDBOOK.md` | 设计依据与依据的存档 |
| 🗄️ **归档快照** | `archive/`（9 份） | ⚠️ **只当史料读。里面的「下一步」「还剩什么」一律不作数** |
| 🔬 **可复跑实验** | `experiments/` | **结论的证据。** 实测数字出自这里，可重跑 |

## 活文档

### 入口

| 文件 | 什么时候读 |
|---|---|
| ⭐⭐ **`WEB-GOVERNANCE.md`** | **网页架构治理**：进度、决策 D1–D7、任务池，以及**别的会话接网页活的规矩**（用哪个出口、交回格式、总筹怎么验收）。**动 `web/` 前先读** |
| `HANDOFF-20261212-web-class-split.md` | 上课页拆分（第一阶段）的交接：怎么拆的、快照判据怎么跑 |
| `PLAN-free-tier-20261212.md` | 免费档治理：CI、Worker 本地测试、日志量与追踪采样 |
| ⭐ `PLAN-ai-hub-20261213.md` | **课后 AI 中心（搜 + 问 + 生成）**：现在要预留的 R1–R9（引用锚点 / 单一检索 / 消息 parts / 提议→确认 / Worker AI 入口 / 通用钱包 / 遥测 / 数据通路 / 组件）与分阶段待办。**动总结、检索、提示词闸、额度前读** |
| `RESEARCH-ai-interactive-review-20261213.md` | AI 交互组件 / 学习记忆调研的仓库对照：哪里对不上、架构要改什么、待 Owen 定（动问答 / 出图前读） |
| `BRIEF-caption-hierarchy-20261212.md` | 上课页字幕层次的设计说明（给做字幕层次的会话） |
| ⭐ **`HANDOFF-20261203-3.15.0-web-1.3.0.md`** | **桌面 3.15.0 + 网页 1.3.0 的交接**：附和词根因（说话人分离 × 端点参数）与开关、离开再回来接回正在下课那节的 bug、续接合并、验法与遗留。**动说话人分离、端点参数、下课 / 接回链路前先读它** |
| ⭐ **`HANDOFF-20261009-stream-eval.md`** | **流式字幕评估层 + 现场采集这一层的交接**：现状 / 怎么跑 / 全部实测数字 / 该不该用 / 缺口 / 教训。**这一层相关的改动先读它** |
| ⭐ **`HANDOFF-20261015-panel-redesign.md`** | **通行码管理面板这一层的交接**（`scripts/cl_admin_ui.py` + `.html`）：数据怎么摆 / 部署时间轴的数从哪来 / 哪些是**有意不做**的。**动面板呈现、`cf_health()`、用户表列之前先读它** |
| `../CLAUDE.md` | 改代码前。文件地图 + 本仓库的雷区 |
| `HANDBOOK.md` | 从零上手。现状、硬规矩、全部事故、**§10 公开的账** |
| `PLAN-roadmap.md` | 该做什么、按什么顺序 |

### 计划与设计（`PLAN-*`）

⚠️ **做没做完不在这里查** —— 见 `HANDBOOK.md §10`。下表只说每份**管什么**。

| 文件 | 管什么 | 什么时候读 |
|---|---|---|
| `PLAN-live-summary.md` | AI 实时总结（原子 / 章节 / 纲要） | 改 `live_summary.py` / `chapter.py` 前 |
| `PLAN-test-mode.md` | 测试模式（采集 → 打包 → 上传） | 改 `testmode.py` / `upload.py` 前 |
| `PLAN-streaming-asr.md` | 草稿层换真流式 ASR（Nemotron）· 失败回退 · 验收 | 改草稿 / `asr.py` / 加 ASR 模型前 |
| `PLAN-passkey.md` | 一人一码：通行码经 Worker 代付转写 + DeepSeek · 限额 / 记账 / 扩展功能 · 待拍板项 | 动 Worker 鉴权、DeepSeek 调用点、key 输入前 |
| `PLAN-entry-panel.md` | P3 第二批 · 课程卡片面板 | 改 `entry_panel.py` 前 |
| `PLAN-paragraph-panel.md` | 段落侧栏（按段整合、整段重译、可展开收起）· 只有计划 · 顺带判掉的两条提速提议 | 做课上段落视图 / 动定稿翻译链路前 |
| `PLAN-p3-prep.md` | P3 第一批 · 课件 → 候选术语 | 改 `prep.py` / `extract.py` 前 |
| `PLAN-update-mechanism.md` | 分级更新 / 引导式更新 | 改 `update.py` / `whatsnew.py` 前 |
| `PLAN-update-distribution-cn.md` | 更新分发复核 + 中国可达性：git 分发仍最优；缺口=单源 GitHub / fetch 不走系统代理 / 检查失败无痕；P0 代理注入+日志+报告（3.12.0 已做）、P1 VPS 镜像（未做） | 改 `update.py` 的联网 / 换源 / 迁移存量客户端之前 |
| `PLAN-panel-ux.md` | 面板启用逻辑 · UX 定案 | 做新面板前 |
| `PLAN-notes-and-ui.md` | 笔记复习层重做 + UI 动效 | ⚠️ **§0 是病根诊断**（「知识点详解」像复述），其余设计已被现实现代 |
| `PLAN-ai-explain-qa.md` | 按需讲解 + 追问线程 | 改问答链路前 |
| `PLAN-audio-gain.md` | 收音电平归一化（增益上限 / 两级归一） | 调 `capture.PeakNormalizer` 前 |
| `PLAN-p1-app-launcher.md` | P1 脱离终端（`.app` 启动器） | 改 `make-app.sh` / `install.sh` 前 |
| `PLAN-per-user-tz-20261021.md` | 面板按**各自时区**显示时刻（实测优先：客户端头 → AE blob8）+ 面板不脱敏的原文入口 + Cloudflare 侧数据盘点 | 动 `cl_admin_ui.py` 的时区/原文入口、动 Worker 的 `track()` 列之前 |
| `PLAN-semantic-seal-20261029.md` | Soniox 标点崩塌时按「语意」封口（`semantic_seal.py`）：数据依据、取舍、已做 / 未验证 | 动封口 / `stream_asr.seal_through_word` / 无标点长草稿之前 |
| `PLAN-stream-reconnect-20261029.md` | 流式识别**重连策略**（退避档位 / 预算还原 / 发送卡死看门狗 / 逐次掉线日志）：10-29 中国用户数据的依据、社区与官方来源表、**故意没做**与未验证项 | 动 `stream_asr` 的 `RETRY_*` / `RESPONSE_TIMEOUT_S` / `SEND_STUCK_S` / `metrics()["sessions"]` 之前 |
| `PLAN-web-cloud-20261114.md` | **重构 + 网页版（全云端）总计划**：先重构到哪为止、4 个穿刺、P0–P6 各阶段的步骤 / 完成判据 / 闸门、要作者拍板的 8 项、止损线 | 动 `main.run()` 的结构、UI 端口、笔记流水线的调用方式，或开始做网页版 / 服务端 runner 之前 |
| `PLAN-drop-parakeet-20261110.md` | 去掉 Parakeet、Nemotron 改必需 + 断网整段重解码定稿：两处占位、要动的文件、先量 WER 再切（**未实施**） | 动 `models.py` 的 required、`draft_engine.choose()`、`final_asr.load_final()` 之前 |
| `TASKS-web-cloud-20261114.md` | 上面那份计划的**逐张任务单**（给实现的 AI 照着做）：通用规矩、交回格式、U 桌面体验线 / S 穿刺 / P0–P6 每张的前置、只许改的文件、步骤、完成判据 | 要派活或接活时：读「通用规矩」+ 对应那一张 |
| `ANALYSIS-术语误听-20261021.md` | 美国用户两节课的**严重错误复盘**：ASR 把术语听错 → 笔记照抄（`volume mass` / `RLM` / `CLM`）+ 修法三档 | 谈 3.11 正确率、改术语注入 / 笔记层术语一致性之前 |

### 调研（`RESEARCH-*`）

调研类的时效性比计划类长 —— 前提变了结论就要重跑。**引用前先看「口径」那一节的日期。**

| 文件 | 主题 | 什么时候读 |
|---|---|---|
| `RESEARCH-web-cloud-20261114.md` | 重构 + 网页版的事实底稿：代码基线、上云容量实测、浏览器 / Soniox / Cloudflare / InstaBox 的结论表（带来源与置信度）、未核清单 | 读 `PLAN-web-cloud-20261114.md` 时；引用浏览器能力或额度数字之前（先看口径日期） |
| `TASKS-auto-lang-20261116.md` | 自动语种任务单（L-1 识别层带出语种、中文能封口；L-2 连续 3 句中文就切纯转录档）：Owen 11-16 定中文只做转录 | 派这两张活时；动句末标点判据之前 |
| `TASKS-debug-ctl-20261117.md` | 调试通道（`clctl`）任务单 D-1/D-2：学 cicada `lsctl`，开发用 | 动 `debug_ctl.py` / `tools/clctl.py` 之前 |
| `RESEARCH-speaker-multilang-20261116.md` | 说话人分离 / 多语言插在网页版计划的哪一步：代码现状、以前三次「不做」的理由还成不成立、Soniox 与开源项目的结论表、分档改动量、第一步穿刺 | 动 Soniox 配置的语种 / 分离开关之前；给 P1 契约加字段时 |
| `RESEARCH-macos-aesthetic.md` | macOS 视觉语言 | ⭐ 动 `overlay.py` 外观前 |
| `RESEARCH-live-caption-rollup.md` | 2 行 roll-up 的台账 | ⭐ 动草稿或字幕行前 |
| `RESEARCH-stream-eval.md` | ⭐ **流式字幕量具 + 2026-10-08 夜间改动 + 现场采集**（回改率/延迟/WER 的口径与全部数字）| 改草稿/ASR/音源前 · **上课采数前** |
| `RESEARCH-entry-and-export.md` | 导入入口 + 无 Obsidian 时的导出 | 做 P4/P5 前 |
| `RESEARCH-product-shape.md` | 产品形态 + VPS 评估 | 做 P4 前 |
| `RESEARCH-p3-seams.md` | P3 的代码接缝钉到 `file:line` | ⚠️ **行号会漂**，按符号名查 |
| `RESEARCH-p3-extract.md` | 课件抽文本选型 | 同上 |
| `RESEARCH-p3-community.md` | 社区与同类产品怎么做「开课前的准备」 | 同上 |
| `RESEARCH-asr-worker-placement.md` | asr-worker 该不该开 Cloudflare Placement / DO 能不能短缓存（含实测数字与口径）| 同上（⚠️ **行号会漂**） |

### 长期

| 文件 | 说明 |
|---|---|
| `DESIGN.md` | 深度工程笔记：每条性能数字、每个坑的原始记录。**「实测」数字的可信出处** |
| `HANDBOOK.md` | ⭐ 从零上手的全景手册 |
| `archive/` | 9 份某一天的快照，2026-09-24 → 09-30 |
| `experiments/` | 20 个可复跑脚本 + `experiments/RESULTS-live-summary.md`；子目录 `experiments/classroom_sim_20261011/`＝**模拟课堂语料**（噪声/远场，怎么造 + 全部结果） |

## archive/ 是什么

都是**某一轮交接 / 现状 / 评审 / 作者原话**的快照。归档的理由统一是：
**它们讲的「下一步」在归档当天就已经做完了，留在原地会引人去读一份过期的账。**

保留而不删，是因为它们记着**决策过程**（为什么这么做、哪些路被否了）——
那部分不会过期，而仓库根的 `../CHANGELOG.md` 只记结果。

⚠️ 归档文档里的「还剩什么」是**当时的账**，不是现在的。现在的账唯一看 `HANDBOOK.md §10`。

## 怎么验这份索引没烂

本文件不含状态判断，只含**路径**。路径会坏（文件改名/搬家），所以抽查这两条：

```sh
# 1. 死链：只查 docs/ 前缀的（裸名如 CHANGELOG.md 在仓库根，不在这条判据范围）
grep -rno "docs/[A-Za-z0-9_-]*\.md" --include="*.md" . 2>/dev/null \
  | sed 's/:[0-9]*:/ /' | sort -u | awk '{print $2}' | sort -u \
  | while read f; do [ -f "$f" ] || echo "死链: $f"; done
#   ⚠️ 已知的**故意例外**：`docs/REVIEW-2026-09-24.md` 出现在 CHANGELOG 与
#   RESEARCH-entry-and-export 里 —— 那两处记的是「**它本来就不在仓库里**」。

# 2. 本文件列的每一份是否还在 docs/ 下（排除 ../ 那些仓库根的）
grep -oE '`[A-Za-z][a-zA-Z0-9_-]*\.md`' docs/README.md | tr -d '`' | grep -v '^CHANGELOG' \
  | sort -u | while read f; do [ -f "docs/$f" ] || echo "不在 docs/: $f"; done
```

**做没做完、哪条账开着** —— 不在这里查，见 `HANDBOOK.md §10`。