# 网页：每节课笔记里提的术语自动存回用户（2026-12-09）

Owen 12-09 定：「把缺口做掉，以后每节课的术语自动」。分支 `web-terms-auto-20261209`（基于 `web-course-match-20261208`）。后端与纯逻辑 pi（GLM 5.3）写；页面（显示 / 删自动加的词）等 Owen 的新前端。

## 缺口

runner 出笔记时 `note_glossary.append` 往 `<work>/glossary/<课名>.txt` 追加从笔记里抽出的本课术语，任务结束整个 `<work>` 删掉 —— 网页用户攒不下任何术语。下一节课的个人层、共享池、按内容认课的词表都拿不到这批词。（桌面这条路一直在：追加进本机 `glossary/<课号>.txt`。）

## 做法

```
runner 出完笔记 → 读 <work>/glossary/<课名>.txt 前后差 = 本节新词（≤60）
  → PUT /v1/runner/session-terms {hash, session_id, terms:[{en, zh}]}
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
- 读：凡是今天读「个人层」的地方（`/all`、`/v1/runner/context` 的 personal、上课时 `termsForClass`），一律读 `text ∪ auto − auto_del`，用 `web-terms-core` 里一个纯函数 `personalTerms(entry)`，不在各处各拼一遍。
- 共享池：今天个人术语怎么进 `WebTermsPool`（查清 `/put` 之后怎么通知池），auto 层就照同一条路进；规则不变（course / subject 层 ≥2 枚码写过才共享）。
- 新接口 `POST /v1/web/terms/auto-del {course, en}`：把一个自动词移进 `auto_del`（给页面「删掉这个词」用，页面后做）。

### runner（`server/runner/`）

- `note_job`：调 `rebuild_note_for` 前记下 `<work>/glossary/<课名>.txt` 的词集合，跑完再读一次，差集 = 本节新词。fallback 路径同样处理。
- 没新词就不调接口。`client.put_session_terms(hash, session_id, terms)`：失败重试同 `put_summary`，最终失败只记日志，不影响笔记完成。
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
