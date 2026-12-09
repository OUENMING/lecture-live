# 网页：每节课笔记里提的术语自动存回用户（2026-12-09）

Owen 12-09 定：「把缺口做掉，以后每节课的术语自动」。分支 `web-terms-auto-20261209`（基于 `web-course-match-20261208`）。后端与纯逻辑 pi（GLM 5.3）写；页面（显示 / 删自动加的词）等 Owen 的新前端。

## 缺口

runner 出笔记时 `note_glossary.append` 往 `<work>/glossary/<课名>.txt` 追加从笔记里抽出的本课术语，任务结束整个 `<work>` 删掉 —— 网页用户攒不下任何术语。下一节课的个人层、共享池、按内容认课的词表都拿不到这批词。（桌面这条路一直在：追加进本机 `glossary/<课号>.txt`。）

## 做法

```
runner 出完笔记 → 笔记术语行里的全部词（≤60，zh 照笔记行取）
  → PUT /v1/runner/session-terms {hash, session_id, course, terms:[{en, zh}]}
```

为什么不是 `<work>/glossary/` 前后差集：词进 auto 层后下节 context 就预写进表里，差集永远为空、
`n` 永远停在 1 —— 按节数排序是防「听错 / 抽错的词被学进去」的唯一手段，必须能涨。全量上报让
Worker 的 `mergeAuto` 对已在 auto 层的词 `n+1`（同一个词三节各报一次 → n=3）；同一节重报 / 重试
靠 `auto_sids` 幂等挡住，n 不变。
Worker：
  ① 存本节：R2 web/<hash16>/sessterms/<session_id>.json（DELETE /v1/web/data 一起删；web/ 前缀 30 天）
  ② 这节有课名（不空、不是「未命名」）→ 并进 WebTerms 该课的 auto 层
     没课名 → 先只存①；以后 PATCH /v1/web/session/:id 改课名成功时，把这节的词并进新课名的 auto 层
```

### WebTerms：auto 层与用户手写分开存

- 用户手写的 `text` **不动**。网页客户端按本机缓存整段 PUT `text`，并进 text 会被旧缓存覆盖掉。
- 同一个键 `course:<课名>` 里加 `auto: [{en, zh, n, first_sid, last_at}]`（`n` = 出现过的节数，同词再来就 +1、zh 取最新非空），最多 300 条，超了先丢 `n` 最小里最老的；加 `auto_del: [en…]`（用户删过的自动词，不再加回来；照桌面 `prep-state` 墓碑的口径）。
- 去重：`termKey` 同词算一个；`text` 里已有的不进 auto。
- 排序：个人层先 `text`，再 auto 按 `n` 降序（多节都出现的词更可能是这门课真的术语；只出现一节的可能是听错 / 抽错）。
- 读：`/all`（与 `GET /v1/web/terms`）的 `text` **只回手写原文**，另附 `auto: [{en, zh, n}]`（已减 `auto_del`、按 `n` 降序）—— 回合并视图会让自动词在用户下一次整段 PUT 时「升格」进手写 `text`（升格后 auto-del 管不到、`n` 丢、术语本分不出哪些是自动的）。合并口径在两端各有一份**同口径**纯函数：服务端 `web-terms-core.personalTerms`（`/v1/runner/context` 的 personal 用它）、网页客户端 `web/src/lib/terms/personal.ts` 的 `personalTerms(text, auto)`（上课 `termsForClass` 用它），表驱动测试两边同一组数（`web/tests/terms/personal-cases.json`）。
- 共享池：auto 层照「DO 写完 → 通知池」同一条路走池的 `/auto` 增量；规则不变（course / subject 层 ≥2 枚码写过才共享）。**受码级 `share` 管**：`WebTerms` 记这枚码最近一次 PUT 的 `share`（没 PUT 过 = 默认开，与客户端默认一致）—— 关着时自动词不进池；`PUT share=false` 照手写那条 `text:""` 的口径把这枚码在池里的贡献整条撤掉（含 auto 加进去的行）；重开后只进新来的。
- 新接口 `POST /v1/web/terms/auto-del {course, en}`：把一个自动词移进 `auto_del`（给页面「删掉这个词」用，页面后做）。

### runner（`server/runner/`）

- `note_job`：出完笔记扫术语行 `- **en** — zh`（占位释义不算译名），全部词 ≤60 上报；已在 auto 层 / 术语表里的照报（`n` 由 Worker 涨）。fallback 路径同样处理。
- 没有术语行就不调接口。`client.put_session_terms(hash, session_id, course, terms)`：失败重试同 `put_summary`，最终失败只记日志，不影响笔记完成。
- runner 里本节课名就用 context 回的 `course`；空 / `未命名` 照样上报，由 Worker 决定并不并。

## 边界

- 桌面不动（`note_glossary` / `prep` / `main.py` 一行不改）。
- 不碰 `.svelte`、`web/src/routes/`、`web/src/lib/ui/`、`web/static/`（Owen 在另一个 worktree 改前端）。
- 读个人层的网页逻辑（`web/src/lib/terms/`）如需改成读 `personalTerms` 口径，可以改，测试同步。

## 用户看得见的价值（12-09 调研，页面等新前端）

- 识别：几乎没有（12-08 A/B：带上节术语 13.5%→13.3%）。不要在文案里承诺「越用越准」。
- 翻译：同一个词每节课译法一致（术语进翻译提示词）。
- 复习：每门课自动攒一本中英术语本（词、译法、出现过几节），考前能直接看 —— 这是用户最能感到的一块，页面放「我的课」里每门课下面。
- 控制：每个自动词能单独删、删了不回来（iPhone 键盘学错词只能整本重置，是反例）。

## 不做

- 页面：设置里显示「自动加的词」并可删 —— 等新前端。
- 认课词池出口（term→idf 给浏览器）：另起一条。
- 回填历史：VPS 备份 `~/.classlive/terms-seed-20261122/vps-glossary-20261209.tgz` 先不导。

---

## 实现记录（2026-12-09，pi）

### 第 0 步查清的四件事

1. **个人术语今天怎么进 `WebTermsPool`**：`handler.termsRoute` 的 `PUT /v1/web/terms/:course` 在 DO `/put` 成功之后，`courseKeyOf(课名)` 是课号且池绑定时 `call(pool, "/set", {course_key, hash, text: share ? text : "", updated_at})` —— 一码一课**一条**贡献、覆盖语义；失败只记 `pool_write_failed`。auto 层照这条「DO 写完 → 通知池」的路，但换成池的新 `/auto`：**增量**加行，不覆盖手写那次 `/set` 的贡献；进不进池由**码级 `share`**（最近一次 PUT 的值）决定 —— 用户关了「共享术语」，自动词不进池、已进的随 `share=false` 那次整条撤掉。
2. **读「个人层」的所有地方**：Worker 侧全从 DO `/all` 走（`GET /v1/web/terms`、`handler.personalTerms(env,hash,course)` → `GET /v1/runner/context` 的 personal、`adminTermsAll` 统计）；网页侧 `pullTerms`（存本机）与 `termsForClass`（读本机）。**统一改法**：`/all` 的 `text` 只回手写原文、`auto: [{en, zh, n}]` 另附（`autoRows`：已减 auto_del、按 n 降序）；`/v1/runner/context` 的 personal 由 `handler.personalTerms` 合（仍是 `text ∪ auto − auto_del`）；网页 `pullTerms` 把 `auto` 另存本机（`cl.autoTerms.<课名>`，旧缓存没存过当空），`termsForClass` 用客户端 `personalTerms(text, auto)` 合 —— 两边同一组表驱动（`web/tests/terms/personal-cases.json`），自动词不会被整段 PUT 升格进手写层。`updated_at` 在 /auto 真有变化时才动（客户端 pull 靠它判 remote 赢）。
3. **`note_glossary.append` 的路径与格式**：管道拿 `glossary_path = <work>/glossary.txt`（公共表拷贝），`append(keep, course, glossary_txt=…)` 经 `courses.glossary_file` → `translator.course_terms_path` 落到 `<work>/glossary/<课名>.txt`（先剥课型后缀 `TUT` 等、精确文件优先、后缀唯一匹配兜底）。格式：**一行一个英文词、`#` 注释、新建文件首行 `# <课号>`、追加按小写去重 —— 文件里没有 zh**。zh 只在笔记 md 的术语行 `- **en** — zh · 来源　`时间``（占位「（本课术语）」/ `—` 算没有译名）。所以 runner 上报**笔记术语行里的全部词**（`_TERM_ROW` 扫笔记 md，zh 从同一行捞、占位「（本课术语）」/ `—` 不算译名），不读 `<work>/glossary/`：词进 auto 层后下节 context 就预写进表里，差集永远为空、`n` 涨不动。
4. **空课名的字符串**：网页开课发占位 `"未命名"`（`runner-hub-core.js` 的 `UNNAMED_COURSE`，与 `web/src/lib/live/connect.ts` 是一对）；hub enqueue 后 `job.input.course` 可为 `""`；`run_note` 管道抬头用 `"LECTURE"` 兜底，但**上报课名不用它** —— context 回的为准，没 context 用 input 原值（可空），空 / 未命名照原样报、并不并不由 Worker 的 `isUnnamed` 决。

### 落地偏离 / 决策（都记在这，出问题先看这）

1. **/all 只回手写原文 + auto 列表，合并口径两端各一份纯函数**：服务端 `web-terms-core.personalTerms`（`/v1/runner/context` 的 personal）、网页客户端 `web/src/lib/terms/personal.ts`（pull 把 `auto` 另存本机、`termsForClass` 合并），表驱动测试两边同一组数（`web/tests/terms/personal-cases.json`）。这样自动词不会在用户整段 PUT 时「升格」进手写 `text` —— 升格的词 auto-del 管不到、`n` 丢、术语本（每门课的自动词列表 + 删除）也分不出哪些是自动的。
2. **`/auto` 有变化才动 `updated_at`**：不动它客户端 pull 永远判 same、看不到新词；同 `/put` 的「无谓不刷新」纪律。幂等靠 DO 里新加的 `auto_sids`（PUT 重试 / 改名重并不双计 n）。
3. **`n` 的语义是「出现过的节数」**：runner 每节上报笔记术语行的全部词，Worker `mergeAuto` 对已在 auto 层的词 `n+1`（同一节重报 / 重试靠 `auto_sids` 幂等不双计；改名 / 换课的重并同）。这是按节数排序能护住「多节都出现的词更可能是真术语」的前提。
4. **PUT 空 text 仍整键删除（含 auto 层）**：契约「一个字节不留」不变，用户清空术语 = 这门课全清（含自动词，墓碑也没了，下节会重新长）。
5. **DELETE /v1/web/data**：sessterms 在 `web/<hash>/` 前缀下天然被删，测试另钉住。
6. `web/src/lib/terms/`、`web/src/lib/api/` **零改动**（服务端已合并，客户端口径自动跟上；测试 109/109 绿）。

### commits（web-terms-auto-20261209）

- `cbdc1f3` web-terms-core 纯规则（mergeAuto / personalTerms / isUnnamed / checkAutoTerms）+ 表驱动测试
- `5ca0d6a` WebTerms `/auto`·`/auto-del`、`/all` 合并口径、`/put` 保 auto 层、Pool `/auto` 增量贡献
- `bc9c3b0` `PUT /v1/runner/session-terms` + PATCH 改课名补并 + `POST /v1/web/terms/auto-del`
- `e75937c` runner `put_session_terms` + note_job 术语行上报（失败不挡笔记）
- 同日返工（Claude 审 diff 的三处）：`d70ac07` runner 改报笔记术语行**全部词**（`n` 按节可涨）·
  `4d71d53` 码级 `share` 管 auto 进池（隐私：关了「共享术语」自动词不进池、已进的整条撤）·
  `b40c6cd` `/all` 回手写原文 + `auto` 列表，客户端 `personalTerms(text, auto)` 同口径合并
  （表驱动两边同一组数 `web/tests/terms/personal-cases.json`）
- 本条 docs 提交：契约 §3.9 / CONTRACT-runner §3 同步 + 本记录
