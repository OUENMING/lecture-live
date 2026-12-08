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
