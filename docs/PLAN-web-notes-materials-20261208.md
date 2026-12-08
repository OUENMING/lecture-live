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
