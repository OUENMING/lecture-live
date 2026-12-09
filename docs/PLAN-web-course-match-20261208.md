# 网页：没起名的课按内容认课 + 下课弹窗三档（2026-12-08）

分支 `web-course-match-20261208`（基于 `web-recap-duties-20261208`）。后端与纯逻辑 pi（GLM 5.3）写；页面等 Owen 的新前端，这里只出接口和纯函数。

## 已定的产品行为（Owen 12-08 / 12-09）

**下课弹窗**（只对没起名的课）：
- 像某门已有课 →「这节像是 FE」［是］［不是，起新名字］［跳过］；把握中等时给 2–3 个候选。
- 不像任何课 → 名字框预填建议名（课上念过的课号优先，否则用本节实时总结的第一个章节标题）［保存］［跳过］。
- 用户输入带讲次的名字（`FE L10.1` / `FE 9.2` / `ECON10770 Lecture 5` / `Week 3` / `第3讲`）→ 建议「归到 FE？」，讲次留作这节的副标题，不丢。

**三档**（Horvitz 混合主动：只猜 / 问 / 先不动；门槛由留一实测定，见「P0 结果」）：

| 档 | 条件（留一定数） | 做什么 |
|---|---|---|
| guess | 最像的课 ≥ T_GUESS=0.22 且比第二名高出 ≥ M_GUESS=0.02 | 弹窗只猜一门「这节像是 FE」 |
| ask | 最像的课 ≥ T_ASK=0.14 | 不猜；给 2–3 个候选课 `course_suggest` |
| none | 其余 | 不提；没起名的课里 ≥3 节两两都 ≥ T_ASK → 给这组一个建议名 |

**Owen 12-09 定：跳过后不自动归课**——后台永不写课名，归不归课只由用户点；服务器只存候选，没有自动归课标记。

用户点过「不是 / 不对」的（节, 课）对记进否定表，以后不再建议。

## 实现位置

- **算在浏览器**：下课时浏览器手里有整节转录；免费档 Worker 每请求 CPU 只有 10 ms，算不动。比对不调模型，弹窗出来时结果就有了。比对这节时，池里不该有这节自己贡献的术语（留一口径，见 P0）。
- **服务器只存**：每节一份「签名」（这节的特征术语，≤ 80 条，约 2 KB）、候选、否定表。

## 分段

- **P0 实测定签名与门槛（闸门，先交数字再写代码）**：
  - 语料：`sessions/` 里 Owen 的 ECON / SOC 课（按文件名课号当答案），`~/.classlive/terms-seed-20261122/raw-20261203/*.md`（别人的 9 节，课号见 `out/<sid>.json`）。只读。
  - **留一口径**：测第 t 节时，池里去掉 t 自己那份术语（池含被测节自己的术语等于看了答案）；两种池都报——含 / 不含五门课术语表（后者 = 网页用户现状，**门槛按它定数**）。
  - 输出：最像同课、前 3 候选含真课、T_ASK 权衡表、只猜一门的 (T_GUESS, M_GUESS) 猜中率扫描。结果写进本文件「P0 结果」。
- **P1 纯逻辑**（`web/src/lib/course/`）：`signature(lines, pool)`、`similarity(a, b)`、`decide(sig, others, negatives)` → `{tier: 'guess' | 'ask' | 'none', candidates, reason}`、`stripLecture(name)` → `{course, lecture}`、`heardCode(lines)`、`groupUnnamed(sigs)`。表驱动测试，用 P0 的门槛。
- **P2 Worker 存取**：
  - `PUT /v1/web/session/:id/sig`（≤ 16 KiB）。
  - `GET /v1/web/sigs` → 本码最近 50 节 `{session_id, course, sig}`。
  - `PUT /v1/web/session/:id/course-meta {course_suggest?, lecture?}`。
  - `PUT /v1/web/course-neg {session_id, course}`（追加）。
  - `DELETE /v1/web/data` 一并删（测试钉住）。
- **P3**：契约文档同步；本文件追加实现记录。

## 不做

- 页面（等新前端）。
- 用模型起名：建议名先用「课号 → 第一个章节标题」两级，不多一次调用。
- 自动归课：跳过后后台永不写课名（12-09 起，`course_auto` 已从接口与存储里删净）。

## P0 结果（留一实测；复跑 `python3 docs/experiments/course-match-20261208/eval_sigs.py`，确定性无随机）

语料 45 节：别人 9（BUSI3193×4 / BUSI3243×2 / CHE002A×2 / BUSI3222×1，答案在 `out/<sid>.json`）
+ Owen 36（≥150 句：ECON10730×2 / ECON10740×15 / ECON10770×9 / ECON10790×4 / SOC10020×6，答案按文件名）。
「可比」= 语料里同课还有别的节（44 节；BUSI3222 单节不可比）。签名 = 命中池词表的术语按**留一 idf** 降序截前 80，相似度 = idf 加权 Jaccard，每门课得分 = 与该课各节相似度的最大值。

| 池 | 最像同课 | 前 3 候选含真课 |
|---|---|---|
| 含五门课术语表 | 38/44 | 42/44 |
| **不含（网页用户现状，门槛按此定数）** | 35/44 | 42/44 |

**T_ASK（存候选）权衡**（不含术语表池；含术语表池数字见脚本输出）：
T_ASK=0.14 → 存候选 44/44，前 3 含真课 42/44 = 0.955；0.18 → 40/44，39/40；0.20 → 38/44，38/38。
**取 0.14**：漏的 2 节都是 ECON10730 冷启动（语料里仅 2 节），代价 = 用户手起一次名；
把门槛抬到 0.20 换 100% 的代价是 6 节连候选都没有（同样要手起名），总手工次数更多。

**T_GUESS + M_GUESS（只猜一门）**：猜错只是多点一下，按「只猜一门时猜中率 ≥ 90%」定。
不含术语表池：满足 ≥ 90% 的最大覆盖是 (0.21, 0.02) 与 (0.22, 0.02)，都猜 34/44、猜中 31/34 = 0.912；
**取 (0.22, 0.02)**（同覆盖里门槛更高更稳）。含术语表池上同组门槛猜 26/44、全对。
猜错的 3 节（BUSI3193→ECON10770 / ECON10770→ECON10740 / ECON10790→ECON10770，s1 0.25–0.30）
都在「别的课也讲得像」的灰区；不可比的 BUSI3222（新课单节）最像 BUSI3243 s1=0.32——
分数分不出「新课但像老课」，这条靠用户点「不是」进否定表恢复。

## 实现记录

- **P0**（commit d8971ad）：`docs/experiments/course-match-20261208/{data,eval_sigs,export_fixture}.py`。
  留一口径 + 两种池；门槛扫描只出 T_ASK 权衡与只猜一门猜中率（无零错扫描）。签名 = 池词表命中
  （2026-12-08 与「tf×罕见度短语」签名比过选它，这轮只重估口径与门槛，签名不变）。
- **P1**（commit 1f440a5）：`web/src/lib/course/{signature,decide,naming}.ts` +
  `web/tests/course/{signature,decide,naming}.test.ts` + `fixture.json`（85 KB，四节真课
  guess / guess / ask / none + 否定降档，Python 与 TS 逐数对：签名 / 两两相似度 / 三档判定）。
  **偏离**：`signature(lines, pool)` 比计划多了 pool（term→idf）参数——命中口径必须吃池，池从哪取是页面层的事；
  fixture 逐节带各自的留一池（评估里每节的 idf 本来就按去掉自己算）。
- **P2**（commit 6d48a68 收口）：四个接口落在 `web-session-core.js`（形状判据）+ DO
  `POST /sig /sigs /cmeta /neg` + `handler.js`（路由 / 16 KiB 真字节判）；`test-web-course.mjs` 9 例，
  `npm test` 383 例全绿。**course-meta 只收 `course_suggest` / `lecture`**（无自动归课标记，未知字段
  整个忽略）；`/sigs` 回包 `{session_id, course, sig}`。
- **P3**：契约 §3.11 同步（`docs/API-web-v0-20261117.md`，含错误码表 + 鉴权 / CORS 说明），顶部版本摘要
  同步。**未动** `CONTRACT-runner-20261120.md`：runner 不碰这条线。
- **留给页面的三件事**：① 池（term→idf）从哪取（候选：Worker 共享池加一个无课号的整体出口，或
  首次用 GET /sigs 的历史签名并池；比对当前节时去掉它自己）；② 否定表缺 GET（重开页面拿不回已点过的
  「不是」，§3.11 末已记）；③ 建议名两级（`heardCode` → 第一个章节标题）的页面接线。
  → **三件都在 2026-12-09 做掉了**（见下一条实现记录）。

## 实现记录：词池出口 + 下课认课深模块（2026-12-09，分支 web-terms-auto-20261209）

「留给页面的三件事」的收口（Owen 定了两件事：词池从 Worker 拿；否定表随 sigs 回，不单独开 GET）：

- **`GET /v1/web/course-pool`**：`{n_docs, df}`。文档口径 = P0：共享池每条「码×课」贡献一份（含
  seed 层，每门课一份）+ 本码每门 WebTerms 一份（text∪auto−auto_del，`personalTerms` 同口径）
  + 本码每节 `sessterms` 一份；术语小写折叠空白；只回 df≥1 前 5000 条（df 降序再字母序）。
  idf 不在服务端算 —— 浏览器 `log(1 + n_docs/df)` 与 `eval_sigs.py` 同式。规则在
  `web-terms-core.coursePoolDf`（纯函数），池 DO 新内部接口 `/pool`（share+seed 全量，startAfter 分页），
  handler 侧 `coursePoolRoute` 合本码那两种份。不碰会话账本（缺 `WEB_SESSIONS` 照答）；池 DO 没绑 → 503；
  个人层 / sessterms 读不到只少那几份（fail-soft）。
- **`GET /v1/web/sigs` 带 `negatives`**：本码全部否定对按节分组（键 `neg:<sid>:<course>` 位置切分，
  课名含冒号不坏），浏览器只用本节那一组 ——「重开页面拿不回已点过的不是」补上了。
- **`web/src/lib/course/end-match.ts`（深模块，接口已冻结给 owen-89 的前端）**：`matchSession`
  （词池 → 签名 → PUT sig → GET sigs 去本节 → 否定表 → decide；任何一步失败回 none 不抛；
  词池同会话内存缓存不进 localStorage）+ `rejectCourse` / `saveCourseMeta`（用户点的动作，失败抛
  ApiError）。suggest 两级：`heardCode` 优先，否则第一个章节标题。没课名（空 / 未命名）的节不当候选。
- **`web/src/lib/api/web-course.ts`**：sig / sigs / course-meta / course-neg / course-pool 五个客户端
  包装（`ApiError` 出口；坏 session_id 本地挡；sigs 坏行整行丢；池回包形状破抛错不装成功）。
- 测试：`web/tests/course/end-match.test.ts`（11 例：三档 / 两级 suggest / 池挂·sig 挂回 none /
  否定表剔真课 / 本节与未命名不当候选 / 缓存只拉一次 / rejectCourse 抛错）、
  `web/tests/api/web-course.test.ts`（8 例）、Worker `test-web-course-pool.mjs`（4 例：三来源计数 /
  大小写折叠 / 5000 截断纯逻辑 / DELETE 后本码 sessterms 消失 / 绑定豁免与 503）+
  `test-web-course.mjs` C8a（sigs 否定表分组与键序）。

落地决策（计划没写死、这里拍的）：

1. **sessterms 只读最近 40 节**（`SESSTERMS_POOL_MAX`）：免费档子请求预算 50/请求（list 1 + 逐节 get），
   键里没有时间序，超的那几份对 df 影响可忽略。
2. **空集合的份不计数**：对 df 无贡献，计进 n_docs 只会虚抬全部 idf（P0 语料里没有空份，不构成口径偏移）。
3. **本码 WebTerms 的一份用 `personalTerms` 合并口径**（text∪auto−auto_del）：与 /auto 的并池同一条规则，
   不另起一套。
4. **同一次 PUT terms（share 开）会算两份**（池贡献一份 + 本码 WebTerms 一份）：口径按计划字面执行
   （「共享池每条码×课贡献一份 + 本码 WebTerms 每门课一份」），份与份之间不去重 —— idf 只看稀疏度，
   双计不会把任何词推进 / 退出签名，只轻微抬高分母。
5. **词池缓存在模块变量**，`resetCoursePoolCache()` 只给测试用（接口冻结，不能加参数）。
