已加载 skill：research-sop、verification-before-completion（只读盘点；未改仓库任何文件，未 commit/push，未跑 main.py/cl，未调付费 API）

# ClassLive 桌面版「计划了但没做」盘点（2026-11-28，HEAD=a12ce1a，VERSION=3.13.0）

范围：仅桌面版（Python + AppKit）。`web/` / Worker / VPS / 面板远程版一律不计。`docs/archive/` 未看。

| # | 事项（大白话） | 出处（文件:行号） | 核实（依据：grep 了什么、结果） | 影响 |
|---|---|---|---|---|
| 1 | 收尾时「重点句 / ❓讲解 / 课前回顾」三层还是一个接一个跑，笔记要等更久 | `docs/PLAN-3.11-20261103.md:19`、`:282` | **已核没做**：`grep -n ThreadPool\|concurrent\|submit obsidian_writer.py note_jobs.py` → 0 命中；`obsidian_writer.py:2317-2330` 仍是顺序 `_lost_items(...)` → 后两层 | 中高 |
| 2 | 云端 ASR 把介词短语切出去（`With the stable growth rate.`）会单独成行，现有合并只认「上一行没说完」，接不住 | `docs/PLAN-3.11-20261103.md:22`、`:90-104` | **已核没做**：`fragment_merge.py:67-75` 的 `should_merge` 只看「段尾是碎句 + gap < MERGE_GAP_S」；无「下一行是介词/从句起头」的分支（`grep 介词 fragment_merge.py` = 0） | 中 |
| 3 | 「知识点详解」重做没做完：现在 REVIEW 逼模型「绝不引入外部知识」，只能复述课件；处方（拆事实/理解 + 喂 materials）卡在「探针 2」 | `docs/HANDBOOK.md:492-494` | **存疑**：`materials.py` / `note_ground.py` 已被 `note_v2.py`、`obsidian_writer.py` 引用（grep -rln 命中），素材层与数字核对已接；但 HANDBOOK 说的「探针 2 + Study/ 素材喂进去」没有 commit 证据（`git log --grep 知识点详解` 无） | 中 |
| 4 | 笔记 PDF 出口（没有 Obsidian 的人拿不到 PDF，只能存 md）— 路线已定 `WKWebView.createPDF` | `docs/HANDBOOK.md:495-496`、`docs/PLAN-pdf-notes.md:3` | **已核没做**：`grep -rn PDF --include=*.py`（排除 .app/tests）只有 `note_html.py:32` 的 `@media print` 注释与课件读取，无 createPDF / 导出函数 | 中 |
| 5 | 7 门课时入口面板高 863pt 顶到可视区（871），且「更新卡片」和「一键更新」互相牵制，要一起重新设计布局 | `docs/HANDBOOK.md:497-505` | **已核没做**：`entry_panel.py:5594-5595` 只有 `setContentMinSize_` / `setContentMaxSize_`（宽 1100 上限），卡片区高度上限仍是屏高比例，没有「更新卡并进就绪条」的代码 | 中 |
| 6 | 每版重建 `.app` 还要开一次终端；想要「卡片替你退出 → 重建 → 自动重开」的守护小流程 | `docs/HANDBOOK.md:490-492` | **已核没做**：`grep -rn rebuild_app\|_rebuild whatsnew.py update.py` → 0；`entry_panel.py:351/2518` 只有 `can_restart` / `on_restart`（装好新代码后重启进程，不是重建 .app） | 中 |
| 7 | 音频增益归一化只做了一半：§10 已确认 `capped` 15.7%，「步 2 新基准 / 步 3 增益上限扫描」还没跑，参数仍是手调 | `docs/HANDBOOK.md:452-462`、`docs/PLAN-audio-gain.md:76-110` | **已核没做**：`ls scripts \| grep gain\|norm\|level` → 0；`grep -rn max_gain_db` 只有 `capture.py:114` 默认值 30 与测试；`sessions/*.blocks.npz` 11-24 起已有逐块增益，基准条件已具备 | 中 |
| 8 | 标点崩塌的「影子模式」（检测到就重建 Soniox 会话）没做：真课里重建有时救不回来，只能先影子验证 | `docs/PLAN-semantic-seal-20261029.md:8`、`:28` | **已核没做**：`grep -rn shadow` 只命中 UI 的 `NSShadow`；`semantic_seal.py:43` 仍是 `GATE_WORDS=25` 单路，无重建会话分支 | 中 |
| 9 | 数字核对只插 ⚠ 标不改：错值仍留在笔记正文里 | `docs/PLAN-3.11-20261103.md:24` | **已核没做**：`note_guards.py:1087` `annotate_mismatches` 仍是链尾只标不改（`note_guards.py:973-976` 注释自述同一口径） | 中 |
| 10 | 18–24 词的短段 Soniox 不封口，一直挂在草稿里（`GATE_WORDS=25`） | `docs/PLAN-3.11-20261103.md:29`、`:206` | **已核没做**：`semantic_seal.py:43` 仍是 `GATE_WORDS = 25`，已 final 的短段仍不进 sealer 缓冲 | 低 |
| 11 | 面板宽度不能缩放（高度可拖到 1100，宽度不建议）——作者 10-02 提的「要么能缩放要么整体做小」只做了一半 | `docs/HANDBOOK.md:505-506`、`docs/PLAN-panel-slim-update.md:211` | **已核没做**：`entry_panel.py:5594` 最小尺寸取 `WIDTH` 常量、上限 1100，是**高度**可拖；宽度仍固定（`PLAN-panel-slim-update.md:211` 明写 P1-d 暂不做） | 低 |
| 12 | 教授声音识别认课（`voice.py` 已写好、还没接进流水线） | `docs/PLAN-roadmap.md:126`（P6）+ `docs/PLAN-roadmap.md:165-167` 的 A/B 两条 | **已核没做**：`voice.py:4-5` 文件头自述「尚未接线」；`grep -rln 'import voice'` 只有 `tests/test_voice.py` 与自身 | 低 |
| 13 | 自动结束一节课（长时间无人声/静音就自己收尾）— 仍是提案 | `docs/PLAN-auto-end-20261021.md:3` | **已核没做**：`grep -rn 'auto_end\|AutoEnd' --include=*.py`（排除 .app）→ 0 命中（.app 里的命中是 transformers 内部字段） | 低 |
| 14 | 段落侧栏（字幕条旁边按段整合、整段重译、可展开）只有计划；现在右栏是「实时总结」不是段落转写 | `docs/PLAN-paragraph-panel.md:3` | **存疑**：`summary_pane.py:1-2` 是悬浮窗右栏「实时总结」一章一段，与计划里的「按段整合 + 整段重译」目标不同；无独立段落面板文件 | 低 |
| 15 | 遥测：数据传上来了但看板没看（`cl_admin_ui._report_summary` 不取 reconnects / dropped_s 等），故障没办法事后描述 | `docs/PLAN-telemetry-20261103.md:3`、第 3 条结论 | **存疑（仅审过代码、未改）**：文件头写「审查完成，未改代码」，`scripts/cl_admin_ui.py` 未在本次逐行核；测试模式上传链路已在（`upload.py`） | 低 |
| 16 | `make-app.sh --check` 恒返回 0（查出问题也不判失败，脚本里没人能靠它拦） | `docs/HANDBOOK.md:480-482` | **已核没做**：`make-app.sh:113` `_bad=0`，几处 `_bad=1` 后无 `exit $_bad`（`grep -n 'exit .*_bad' make-app.sh` 无命中） | 低 |
| 17 | 测试模式「阶段 5：真课留档」没走完 | `docs/HANDBOOK.md:509`、`docs/PLAN-test-mode.md:403` | **存疑**：链路各步都在（`testmode.py` / `upload.py` / `scripts/probe_testmode_report.py`），缺的是「真课跑一遍并留档」这一次动作，不是代码 | 低 |
| 18 | 设计 token 层只做了一半：`uitokens.py` 已覆盖悬浮窗/面板/转写，但段落面板、动效字面量仍是各处自己写 | `docs/PLAN-3.11-20261103.md:31-33`（D1–D3） | **存疑**：`grep -rln 'import uitokens'` → `overlay.py` / `entry_panel.py` / `panel.py` / `transcript_view.py`（已接 4 处，D3 的「卡片圆角四档混用」未逐处核） | 低 |

## 已经做了、从清单剔除的（带证据）

1. **课务/原子中文、❓ 轻点拨（G）、草稿译文 R1** — `PLAN-live-summary.md:156`、`PLAN-r1-translation-gap.md:27` 那些「还没做」已过期；`resolve_lost_range` 在 `tests/test_audit_regressions.py:1911` 有判据。
2. **全局检索 + 并进问答**（HANDBOOK §2.3 A 条）— `main.py:4037` `_find.as_context(_find.search(q, limit=8))` 已接进问答线程。
3. **中文草稿只译尾巴（Z1，`clip_tail`）** — `draft_translate.py:45-50`（`TAIL_WORDS=40` / `TAIL_STEP=8`）+ `:266`、`:352` 已调用。
4. **P4「拆渲染」部分（`_render_note` 纯函数化）** — `obsidian_writer.py:1291-1292`、`:2073` 注释即现状。
5. **D1 样式 token 层（至少悬浮窗一半）** — `uitokens.py` 存在并被 4 个模块 import（`1ae56c9`）。
6. **收尾后台化 A1/A2/A3/A5（3.11.0）** — `CHANGELOG.md:223`（`note_worker` 后台生成）；`note_v2.py:43` `REVIEW_TOTAL_BUDGET_S=300`、`:2018` `NOTE_DEADLINE_S=90`。
7. **C1 纲要术语中文在前** — `note_render.py:341` `announce_terms_in_outline`。
8. **C2 开课吃不到测速结果** — `region_route.py:83`、`:290-295` 预热按时间窗去重。
9. **C6「还没传完（超过 10 秒）」假警报** — `main.py:1784` 改成「交给独立进程传完」；没有 `join(10)` 判活的旧路径了。
10. **C4 report 里 `bad_block: 'semantic_seal'`** — `testmode.py:1358` 的 BLOCKS 已含 `blocks.npz` 一族，`semantic_seal` 已登记（随 3.11 批次）。
11. **P1.8 `/Applications` 符号链接** — `install.sh:10`（v3.7.0 起就这么装）。
12. **更新后自动重启（P1.6）** — `entry_panel.py:351` `update_outcome` + `:2518` `on_restart`。
13. **pip 兜底（uv → ensurepip → pip）** — `update.py:2035` `_pip_install_cmd`，`PLAN-uv-fallback-20261105.md:3` 记「已实现」。
14. **per-user 时区头** — `asr_endpoint.py:46` `X-ClassLive-Tz`；`PLAN-per-user-tz-20261021.md:68` 说的「要发版」随 3.12.x 已发。
15. **「修复并更新」按钮 / 自动 stash / 卡片修复按钮** — HANDBOOK `:476-483` 明确「有意不做」，不算未做。
