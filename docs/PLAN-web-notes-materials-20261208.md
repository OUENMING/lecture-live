# 网页笔记用上课件和本课术语表（2026-12-08）

## 问题

网页课的笔记由 VPS runner 出（`server/runner/note_job.py`）。runner 只拿到逐句字幕，所以：

1. **没有课件**：`obsidian_writer._build_materials` → `materials.Materials.for_course` 读不到任何 `.md/.txt`，笔记头写「本课未做课件核对」，复习层走退化档。课件文字只在浏览器里抽出来提术语（`web/src/lib/prep/`），从没传上服务器。
2. **没有本课术语表**：`main.rebuild_note_for` 把 `glossary_path` 写死成仓库根的 `glossary.txt`，于是读的是 `<仓库>/glossary/<课名>.txt`。用户自己的术语表存在 Worker（`web-terms.js`，每码一个 DO），runner 没去拿。
3. **跨用户串数据（现存 bug）**：`note_glossary.append` 会往 `<仓库>/glossary/<课名>.txt` 追加。VPS 上 `/opt/classlive/glossary/` 已经有 `FE L10.1.txt`、`data 23-11.txt` 这类网页用户课名的文件。另一个用户课名撞上，就读到别人的术语；文件也不会在 30 天后删。

## 做法

每条笔记任务在自己的工作目录里放好**本课术语表**和**课件文字**，跑完删掉。全程 fail-soft：拿不到上下文照样出笔记，只是退回今天的效果。

```
浏览器 prep 抽出课件文字 ──PUT /v1/web/materials──▶ R2  web/<hash16>/materials/<课名键>/<名字哈希>.json
用户术语（已在 WebTerms DO）
                                   runner 领任务 ──GET /v1/runner/context──▶ {terms, materials}
                                   写 <work>/glossary/<课名>.txt + RUNNER_HOME 的 courses/<课名>/materials/*.md
                                   rebuild_note_for(..., glossary_path=<work>/glossary.txt) → 笔记
                                   finally：删 <work> 和 courses/
```

### Worker（`server/asr-worker/src/`）

- `PUT /v1/web/materials`，body `{course, name, text}`，一次一个文件。鉴权、CORS、通行码校验照 `/v1/web/terms` 那条走。
  - 存 R2 `WEB_DATA`，键 `web/<hash16>/materials/<courseKeyOf(course)>/<sha256(name) 前 16 位>.json`，值 `{name, course, text, at}`。同名覆盖（幂等）。
  - 上限：`text` ≤ 200 000 字符，超了回 413；同一门课最多 30 份，满了回 409 `too_many`；body 受 `MAX_BODY_BYTES`（256 KB）约束。
- `GET /v1/web/materials?course=` 回 `{files:[{name, chars, at}]}`，给界面以后显示用。
- `DELETE /v1/web/data` 必须连 materials 一起删。现在 DO `/delete` 按前缀删 R2：先核实前缀是 `web/<hash>/`（覆盖 materials），不是的话补上；加测试钉住。
- `GET /v1/runner/context?hash=&session_id=`：runner 鉴权同 `/v1/runner/lines`。课名以**会话账本里的 course** 为准（课后改过名就用新名）。回 `{course, terms:{personal:[], shared:[]}, materials:[{name, text}]}`。
  - `terms.personal` 来自 WebTerms DO 该课的 text（用 `parseTermsText`）；`terms.shared` 用 `mergeTiers` 那套与上课时同口径（看 `web/src/lib/terms/cloud.ts` 的 `termsForClass` / `mergeForContext` 对应的 Worker 接口）。共享池取不到就给空数组，不报错。
  - 会话 404 / 410 的处理同 `linesRoute`。

### runner（`server/runner/`）

- `client.py` 加 `context(hash16, session_id)`；失败（网络、4xx、5xx 重试完）返回 `None`，由调用方 fail-soft。
- `note_job.run_note`：
  1. 拉 context；拿不到就记一行日志，按今天的路径继续。
  2. 每任务术语表：`<work>/glossary.txt`（仓库根 `glossary.txt` 存在就复制过来，否则空文件）+ `<work>/glossary/<课名>.txt`（先 personal 再 shared，去重，最多 300 条，格式照 `translator._load_terms`：一行一条，`#` 开头是注释）。
  3. 课件：先整个清掉 `RUNNER_HOME/.classlive/courses/`，再把每份写成 `paths.materials_dir(课名) / <安全文件名>.md`。课名里带 `/`、`\`、`..`、开头是 `.`，或写出的路径不在 `courses/` 里面，就跳过课件、记日志。
  4. 调 `main.rebuild_note_for(..., glossary_path=str(<work>/glossary.txt))`；fallback 那条（`_run_fallback`）同样改用这个路径。
  5. `finally`：删 `<work>`（已有），也删 `RUNNER_HOME/.classlive/courses/`。runner 并发是 1（`loop.py`），所以「每任务清空」是安全的；在代码注释里写明这个前提。
- 跑完任何一条任务，仓库根 `glossary/` 下不新增、不改动任何文件。

### 桌面那一刀（`main.py`）

`rebuild_note_for` 加关键字参数 `glossary_path: str | None = None`：给了就用，不给保持今天的值。桌面调用点不改。补一条测试钉住「默认值不变 + 给了就透传」。

### 网页逻辑（`web/src/lib/`，不碰 `.svelte`）

- `lib/api/web-materials.ts`：`putMaterial(course, name, text)`、`listMaterials(course)`；在 `lib/api/index.ts` 的 `api` 上导出。
- `lib/prep/prepare.ts`：`PrepResult` 加 `texts: {name, text}[]`，每份课件一条，块文字用空行连起来，截到 200 000 字符。原有字段和行为不变。
- `lib/prep/upload.ts`：`uploadMaterials(api, course, texts)` 逐个上传，永不抛，回 `{ok, failed}`。
- 界面接线（`+page.svelte` 调 `uploadMaterials`）、隐私文案（about 页和首页「存了什么」加「课件抽出的文字」）由 Claude 写。

## 不在本轮

- 笔记里新加入的术语回写到用户云端术语表。
- R2 `web/` 前缀 30 天生命周期（HANDBOOK 记着未配，页面写了 30 天）：部署前单独核。
- VPS 上 `/opt/classlive/glossary/` 里已有的用户文件：先问 Owen 再删。
- 部署 Worker / runner、发网页版：先问 Owen。

## 验收

1. `cd server/asr-worker && npm test` 全绿，新增用例覆盖：materials 上限 413/409、同名覆盖、`DELETE /v1/web/data` 删掉 materials、context 回的是改名后的课名、共享池失败给空数组。
2. `ClassLive.app/Contents/MacOS/python -m unittest discover -s server/runner/tests -t .` 全绿，新增用例覆盖：context 拿到时术语表和课件写对位置、拿不到时照常出笔记、跑完 `courses/` 与 `<work>` 都没了、仓库根 `glossary/` 没有新文件、带 `..` 的课名跳过课件。
3. `ClassLive.app/Contents/MacOS/python scripts/check.py` 全绿。
4. `cd web && node --import tsx --test tests/prep/*.test.ts` 和 api 相关测试全绿；`npm run check` 零 error。
5. Claude 抽查：用测试替身跑一遍 `run_note`，看笔记头不再写「本课未做课件核对」。

## 实现记录（2026-12-08，pi 执行）

四段各一个 commit，全部测试绿后再进下一段：

1. `cc24f2d` —— `main.rebuild_note_for` 加 `glossary_path` 关键字参数（不给 = 仓库根
   `glossary.txt`，给了就透传给 `ObsidianWriter`）；`tests/test_wrapup.py` 新用例
   `t_rebuild_note_for_glossary_path` 钉「默认不变 + 透传」。
2. `23da377` —— Worker：新文件 `src/web-materials.js`（PUT/GET `/v1/web/materials`，
   键 `web/<hash>/materials/<materialsCourseKey(课名)>/<sha256(name)16>.json`，text ≤ 200 000
   → 413、每课 ≤ 30 份 → 409 `too_many`、同名覆盖幂等）；`runner-routes.js` 加
   `GET /v1/runner/context`（课名以账本为准、404/410 同 `linesRoute`、术语/课件全 fail-soft）；
   `web-terms.js` 抽出 `personalTerms`（课名精确优先、折叠唯一命中）与 `sharedMerged`
   （与 `/terms/shared` 同一条）给 context 复用；`DELETE /v1/web/data` 的前缀 `web/<hash>/`
   本就覆盖 materials（代码没动，新测试钉住）。新测试 `test-web-materials.mjs`（M1–M5）、
   `test-runner-context.mjs`（C1–C4），都进了 `package.json` 的 test 脚本。
3. `a5acb7e` —— runner：`client.context(hash, session_id)`（任何失败回 `None` 不抛）；
   `note_job.run_note` 拉 context → `<work>/glossary.txt`（仓库根拷贝）+
   `<work>/glossary/<课名>.txt`（personal 前 shared 补、折叠去重、≤300）+
   `RUNNER_HOME/.classlive/courses/<课名>/materials/*.md`（先清空 `courses/`，并发 1 的前提
   写在注释里）；`glossary_path` 透传 `rebuild_note_for` 与 `_run_fallback` 两条管道；
   finally 连 `courses/` 一起删。课名带 `/`、`\`、`..`、点开头 → 跳过课件/课程术语、记日志。
   测试：`test_note_job.py` 4 条新用例（写入位置 / 缺 context 照常 / 仓库根 glossary 不动 /
   `..` 课名）、`test_client.py` 2 条（context 正常 / 各种失败回 None）、`fakes.py` 假 Worker
   加 context 端点。
4. `b519097` —— 网页：`lib/api/web-materials.ts`（`putMaterial` / `listMaterials`，挂上
   `api`）；`prepare.ts` 的 `PrepResult` 加 `texts`（每份课件一条、块文字空行相连、截
   `MATERIALS_TEXT_MAX` = 200 000，与服务端同一个数）；新文件 `lib/prep/upload.ts`
   （`uploadMaterials` 逐份上传、永不抛、回 `{ok, failed}`）。测试
   `web/tests/api/web-materials.test.ts`、`web/tests/prep/materials.test.ts`（假 `PrepPython`，
   不 boot Pyodide）。界面接线（`+page.svelte`）与隐私文案留给 Claude。

与计划的偏差（计划没写、执行时定的）：

- **课名键 `materialsCourseKey`**：计划写的是 `courseKeyOf(course)`，但它对自由文字课名
  （`微观经济学`、`FE L10.1`）返回 null —— 而这恰是网页用户课名的主流。执行版 =
  「去全部空白转大写 + `encodeURIComponent`」：课号结果与 `courseKeyOf` 完全一致，
  自由文字也能当键、不会因含 `/` `.` 撞别人前缀。PUT 与 context 用同一段代码拼前缀。
- **个人术语按课名取**：课名以账本为准后，改名只动大小写/空格会让精确键落空 ——
  `personalTerms` 精确优先，否则按「去空白 + 小写」折叠唯一命中；两个候选宁可不要
  （同 `paths.course_dir` 的纪律）。
- **术语课名不安全时同样跳过**（计划只写了课件那条）：`<work>/glossary/<课名>.txt` 的
  课名带 `/` `..` 会跑出 `<work>`，与课件同一套 `_safe_course` 判据，跳过、记日志。
- **`uploadMaterials` 的 `{ok, failed}` 是计数**（各几份），不带失败名单。
- **`run_note` 里 `client.context` 用 `getattr` 取**：老 Worker / 老测试替身没这个方法也照跑
  （滚动升级窗口 + 存量 FakeClient 不用改）。

环境注记（非代码问题，已核实在主检出同样内容是绿的）：

- 本 worktree 的 `web/node_modules` 是指向主检出的软链，TS realpath 后 `$app/tsconfig` 的
  rootDirs 落在主检出 —— `npm run check` 因此恒有 1 条 `+layout.svelte` 的 `./$types`
  找不到（stash 掉全部改动后依旧；同一 commit 在主检出 `web/` 跑 0 error）。本次新增/
  修改的文件 0 诊断。
- worktree 缺被 gitignore 的 `xmas/page/assets`（五张猫图），`scripts/check.py` 的
  `test_xmas.py` 因此挂；照 `link-runtime.sh` 的同款做法补了一条只读软链
  `xmas/page/assets -> ~/lecture-live/xmas/page/assets`，之后 check.py 全绿。

## 实现记录 · 返工：按会话存（2026-12-08 夜）

- 审查结论：课名开课前常常是空占位（「未命名」）、下课后才 PATCH 改名 —— 按课名键会在没填真课名时
  PUT 回 400、改名后 context 按新课名找不到旧课件；且通用 readJson 的 256 KiB 上限先于
  20 万字符判（中文 ≈ 3 字节/字，约 8.5 万字就 413）。
- 返工版：PUT/GET `/v1/web/materials` 一律带 `session_id`（PUT 查账本：不在 404 / 已删 410），
  键 `web/<hash>/materials/<sid>/<sha256(name)16>.json`；本路由自己的 body 上限 `MATERIALS_BODY_MAX`
  = 1 MiB（text ≤ 20 万字符照旧）。context 按 sid 列课件，课名怎么改都不影响；`sessionState` 从
  runner-routes 挪进 web-materials 共用（全仓库一份）。网页侧 `putMaterial` / `listMaterials` /
  `uploadMaterials` 改传 sessionId，新增 `lib/prep/pending.ts`（纯内存交接区，取走即清空）——
  首页 prep 完放进去，上课页拿到 session_id 后取出上传；页面接线留给 Claude。
