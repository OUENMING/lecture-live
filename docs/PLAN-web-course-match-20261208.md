# 网页：没起名的课按内容认课 + 跳过后三档处理（2026-12-08）

分支 `web-course-match-20261208`（基于 `web-recap-duties-20261208`）。后端与纯逻辑 pi（GLM 5.3）写；页面等 Owen 的新前端，这里只出接口和纯函数。

## 已定的产品行为（Owen 12-08）

**下课弹窗**（只对没起名的课）：
- 像某门已有课 →「这节像是 FE」［是］［不是，起新名字］［跳过］；把握中等时给 2–3 个候选。
- 不像任何课 → 名字框预填建议名（课上念过的课号优先，否则用本节实时总结的第一个章节标题）［保存］［跳过］。
- 用户输入带讲次的名字（`FE L10.1` / `FE 9.2` / `ECON10770 Lecture 5` / `Week 3` / `第3讲`）→ 建议「归到 FE？」，讲次留作这节的副标题，不丢。

**跳过后三档**（Horvitz 混合主动：动手 / 问 / 先不动；门槛由 P0 实测定）：

| 档 | 条件（P0 定数） | 做什么 |
|---|---|---|
| 高 | 最像的课分数 ≥ T_act，且比第二名的课高出 ≥ M | 直接归课，标 `course_auto=true`，附理由（双方共有的前 3 个术语） |
| 中 | ≥ T_ask | 不归；存 2–3 个候选课 `course_suggest` |
| 低 | 其余 | 不动；没起名的课里有 ≥3 节两两都 ≥ T_ask → 给这组一个建议名 |

用户点过「不是 / 不对」的（节, 课）对记进否定表，以后不再建议。

## 实现位置

- **算在浏览器**：下课时浏览器手里有整节转录；免费档 Worker 每请求 CPU 只有 10 ms，算不动。比对不调模型，弹窗出来时结果就有了。
- **服务器只存**：每节一份「签名」（这节的特征术语，≤ 80 条，约 2 KB）、候选、否定表、自动标记。

## 分段

- **P0 实测定签名与门槛（闸门，先交数字再写代码）**：
  - 语料：`sessions/` 里 Owen 的 ECON / SOC 课（按文件名课号当答案），`~/.classlive/terms-seed-20261122/raw-20261203/*.md`（别人的 9 节，课号见 `out/<sid>.json`）。只读。
  - 至少比两种签名：① 命中共享池词表（参考 `~/pi-runs/coursematch-20261208/ref/cluster.py`，现成结果：最像的一节同课 16/21）；② 不靠词表：本节的 1–3 词短语按「本节频率 × 在用户其他节里少见」打分取前 80（去停用词）。
  - 输出：每种签名的「最像的一节是同课」比例；以及让高档**零错**的 T_act / M、中档的 T_ask，各档覆盖多少节。结果写进本文件「P0 结果」一节。
- **P1 纯逻辑**（`web/src/lib/course/`）：`signature(lines)`、`similarity(a, b)`、`decide(sig, others, negatives)` → `{tier, course?, candidates, reason}`、`stripLecture(name)` → `{course, lecture}`、`heardCode(lines)`、`groupUnnamed(sigs)`。表驱动测试，用 P0 的门槛。
- **P2 Worker 存取**：
  - `PUT /v1/web/session/:id/sig`（≤ 16 KiB）。
  - `GET /v1/web/sigs` → 本码最近 50 节 `{session_id, course, course_auto, sig}`。
  - `PUT /v1/web/session/:id/course-meta {course_auto?, course_suggest?, lecture?}`。
  - `PUT /v1/web/course-neg {session_id, course}`（追加）。
  - `DELETE /v1/web/data` 一并删（测试钉住）。
- **P3**：契约文档同步；本文件追加实现记录。

## 不做

- 页面（等新前端）。
- 用模型起名：建议名先用「课号 → 第一个章节标题」两级，不多一次调用。

## P0 结果（2026-12-08 实测；复跑 `python3 docs/experiments/course-match-20261208/eval_sigs.py`，确定性无随机）

语料 45 节：别人 9（BUSI3193×4 / BUSI3243×2 / CHE002A×2 / BUSI3222×1，答案在 `out/<sid>.json`）
+ Owen 36（≥150 句：ECON10730×2 / ECON10740×15 / ECON10770×9 / ECON10790×4 / SOC10020×6，答案按文件名）。
池 57 份 / 2799 条术语（runs+out 每节术语 + 五门课 glossary）。「可比」= 语料里同课还有别的节（44 节可比；BUSI3222 单节不可比）。

| 签名 | 最像的节同课 | 高档（零错） | 中档 / 低档 |
|---|---|---|---|
| ① 池词表命中，按 idf 截前 80，idf 加权 Jaccard | **37/44** | **33 节**（T_act=0.14，M=0.03） | 中 10（候选含真课 8，漏 2）/ 低 2 |
| ② 1–3 词短语 tf×罕见度，前 80，加权 Jaccard | 36/44 | 6 节（T_act=0.21，M=0.10） | 中 0 / 低 39 |

**选 ①**：headline 与高档覆盖都赢（33 vs 6；②的高档门槟能收下的节太少，等于几乎每节都要弹窗问）。
截前 80 反而比全命中集更分得开（去掉高频泛词后，高档覆盖 17 → 33）。门槛边界：T_act=0.12 就出第一个错档，
T_act=0.14 时任何 M 都零错、覆盖 33 的最大 M=0.03；T_ask = T_act（不设死区，缺口不足的节归中档问候选）。
中档漏的 2 节都是 ECON10730（语料里仅 2 节，冷启动）——产品路径上用户点「不是」进否定表，可恢复。

**P1/P2 采用**：签名 = 命中池词表按 idf 截前 80；相似度 = idf 加权 Jaccard；T_act=0.14、M=0.03、T_ask=0.14。

## 实现记录（2026-12-08，后端与纯逻辑 pi 交）

- **P0**（commit 06c919b）：`docs/experiments/course-match-20261208/{data,eval_sigs,export_fixture}.py`。选①；
  零错邻域与每节分档明细见脚本输出与 `~/pi-runs/coursematch-20261208/P0.md`。
- **P1**（commit 688d0d3）：`web/src/lib/course/{signature,decide,naming}.ts` +
  `web/tests/course/{signature,decide,naming}.test.ts`（19 例）+ `fixture.json`（62 KB，三节真课，
  Python 与 TS 逐数对：签名 / 两两相似度 / 三档判定 / 否定降档）。
  **偏离**：`signature(lines, pool)` 比计划多了 pool（term→idf）参数——①的口径必须吃池，池从哪取是页面层的事，
  纯函数不该自己找；`T_ask` 定为 = `T_act`（不设死区，见 P0 结果）。
- **P2**（commit a96cb41）：四个接口落在 `web-session-core.js`（形状判据）+ DO `POST /sig /sigs /cmeta /neg`
  + `handler.js`（路由 / 16 KiB 真字节判）；`test-web-course.mjs`（9 例，含 DELETE 后三族键全清）；
  `npm test` 383 例全绿。
- **P3**（本 commit）：契约文档同步——`docs/API-web-v0-20261117.md` 新增 §3.11（四接口 + 错误码表 +
  鉴权 / CORS 说明），顶部版本摘要同步。**未动** `CONTRACT-runner-20261120.md`：runner 不碰这条线。
- **留给页面的三件事**：① 池（term→idf）从哪取（候选：Worker 共享池加一个无课号的整体出口，或
  首次用 GET /sigs 的历史签名并池）；② 否定表缺 GET（重开页面拿不回已点过的「不是」，§3.11 末已记）；
  ③ 建议名两级（`heardCode` → 第一个章节标题）的页面接线。
