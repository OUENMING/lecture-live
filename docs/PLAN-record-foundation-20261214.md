# 课记录地基：Ref + 只追加的课事件 + 投影（2026-12-14）

**为什么现在做**：Owen 12-14 定了顺序：先打地基，再修实时总结，再做问答入口，主动调度放最后。实时总结、问答、主动卡三样东西要读写**同一份课记录**，而且每条产出都要能点回原句（`PLAN-ai-hub-20261213.md` R1、R3、R4）。地基不先定，三样东西会各写一份存储，以后合不回来。
**这份管什么**：①现状里哪些东西会挡路（§1）；②地基的三件东西长什么样（§2）；③抄了谁、为什么不整包引入（§3）；④分几期做、每期落到哪件活上（§4）；⑤重构时要小心的地方（§5）。
**交互组件 / 问答协议的仓库参考**（AG-UI、A2UI、json-render、OpenUI、OpenIntelligentUI，12-14 读过，暂不引入）：Obsidian `Projects/ClassLive-生成式UI仓库参考-20261214.md`。
**F0 已做**（本分支 `record-foundation-20261214`）：`web/src/lib/record/ref.ts` + 根目录 `record_ref.py` + 两边共用的判据 `contracts/record-ref.cases.json`。不接线，不改运行时行为。

## 1. 现状（12-14 在 main c369b4b 上现查）

| 东西 | 存在哪 | 怎么指回原句 | 挡路的地方 |
|---|---|---|---|
| 逐句 | 本机 IndexedDB `lines`，主键 `[session_id, seq]`（`store/idb.ts`）；服务端 R2 `web/<hash>/sessions/<sid>/lines-*.json` + DO `seq:<sid>:<n>` | `(session_id, seq)` ✅ | 本机用本机会话号，服务端用服务端会话号（见下） |
| 会话号 | 本机 `web-YYYYMMDD-HHMMSS-xxxxxx`（`store/session-id.ts`）；服务端 `s_` + 12 位十六进制（`web-session-core.js`）；两者靠 localStorage `cl.srv.<本机号>` 连起来；桌面版是会话文件名 | — | **一节课有三种号**。Ref 不能假设只有一种 |
| 句号 | 网页按「页内句号 + `seq_base`」编，接回时垫高（`live/connect.ts`）；服务端按 `(session, seq)` 幂等 | — | **句号中间会缺**（没译完的、接回的）。区间只能是「范围内真有的句」，不能当下标用 |
| 没听懂标记 | 本机 localStorage `cl.marks.<本机号>`（`env.marksOf`）；下课时随 `endSession` 交一次 | 句号列表 | 课上不同步；换设备就没了 |
| 实时总结 | R2 `summary.json`：章节有 `start_seq/end_seq`，`points` 是**纯字符串** | 只到章节 | 要点指不回原句（R1 待办） |
| 课前回顾 / 一些事儿 | R2 `recap.json`、`duties.json`；一些事儿带 `quote` 原话 | 回顾 ❌；一些事儿只有原话、没有句号 | |
| 课后笔记 | runner 把逐句转成桌面 Markdown 再跑 `note_v2`；桌面那套只认**位置**（`session_md.write_marks` 写的 `n = i + 1` 是「第几句」，句号另放在 `seq` 字段） | ❌ | 笔记里的段落指不回句号；碎句合并、整课精修会改原文 |

结论：逐句本身已经有好锚点，缺的是**会话号互认**和**派生内容带锚点**。地基不动现有存储，只在上面加一层统一的写法。

## 2. 地基的三件东西

### 2.1 Ref：一条产出指回哪里（F0 已写）
```ts
type Ref =
  | { kind: 'session'; sid; seq: [a, b]; t?: [t0, t1]; quote?: { exact; prefix?; suffix? } }
  | { kind: 'doc'; doc; page; block?; quote? };
```
- **位置和引文都存**：句号快，但原文改了会静默指错；引文慢，但对不上会大声失败。找回顺序照 Hypothesis：先按位置找，再用引文核对；核不上就在全节里找原话。结果有五种：`verified`（原位置核对通过）、`unverified`（没带引文，只按位置）、`moved`（在别处找到）、`changed`（哪里都找不到，界面要明说「原文已改」）、`missing`（位置上没有句子，也没有引文可找）。
- **链接形** `cl:session/<sid>#seq=12-15&t=61.2,75`、`cl:doc/<id>#page=3&block=2`，写法学 URL 片段和 W3C Media Fragments 的 `#t=`。可以直接放进 Markdown 链接、Obsidian 笔记和模型输出里；认不出的就当普通文字。
- **会话号互认不归 Ref 管**：Ref 里存产出那一刻知道的号，读的时候交给现有的 `library.resolveSession` 去认。已经存下的 Ref 不改写。
- 引文核对用的是 **EN**，不用中文，这条跟「EN 为基准」一致。暂时只做规整后的精确子串匹配（`shortcut:` 注释写了上限）；以后要模糊匹配，直接抄 hypothesis/client 的 `match-quote.ts`（BSD-2）和 `approx-string-match`（MIT）。

### 2.2 课事件：只追加的事实（F3 落存储；格式现在定）
```ts
interface ClassEvent {
  id: string;        // 时间可排序的唯一号（UUIDv7），重复写入按 id 幂等
  v: number;         // 这一类事件的格式版本；读的一方不认识就跳过，不报错
  type: string;      // 见下表
  sid: string;       // 会话号（同 Ref）
  at: number;        // epoch 毫秒
  by: 'speech' | 'user' | 'model' | 'rule';   // 溯源：老师说的 / 用户点的 / 模型生成的 / 确定性规则算的
  model?: string;    // by = model 时写模型名
  refs?: Ref[];      // 依据：这条事实从哪几句来
  data: object;
}
```
| type | by | 什么时候写 | 现在对应 |
|---|---|---|---|
| `line` / `line.zh` | speech / model | 定稿句、补译 | IndexedDB / R2 逐句（不搬，逐句仍是主存储，事件只记引用） |
| `mark` / `mark.undo` | user | 课上点「没听懂」 | localStorage `cl.marks.*` |
| `chapter` / `bullet` | model | 实时总结：开章、追加一条要点（**只追加，不改写**，对应调研 S11） | `summary.json` |
| `duty` / `duty.decision` | rule+model / user | 一些事儿：识别、记下或忽略 | `summary.json` duties、`duties.json` |
| `term` | rule | 课上出现的术语 | `sessterms` |
| `ai.msg` | user / model | 问答一轮；内容用 parts（§2.3） | 无（P1 新增） |
| `ask` / `ask.resolved` | model / user | AI 想写东西：提议，然后用户确认或拒绝（R4） | 无 |
| `signal` | rule / model | **影子记录**：主动调度、Jev 的判断输入和分数，先记下、不拿来做决定 | 无 |

- **`signal` 这一类是抄 OpenWorker 的**（`coworker/session_facts.py`：「v1 里不改变任何决定……现在记下来，v2 的问题就能靠重放影子运行回答，而不用重新争论」）。主动调度的门槛、Jev 的校准（外部评审提的 conformal 和 top-two margin）都需要真课里的分数分布。现在就记下来，到时候不用再补数据。
- **溯源 `by` 是硬字段**：界面上「老师说的」和「AI 补充的」必须分得开，课中「AI 补充」要标出来（调研 §3）。OpenWorker 也是这样分的：来源标了是谁的消息，不当成用户本人授权。
- **只追加**：要点写错了，就追加一条 `bullet` 去取代它（`data.replaces = <id>`），不改原来那条。好处有三：①界面不会整段闪着重写（RTSS 论文点过名的问题）；②可以回放任意时刻的状态（`live` scope 的 `upto_seq` 直接就有）；③离线可以拿真课事件重放，评估实时总结（和现有的磁带回放同一个思路）。

### 2.3 投影：页面看到的都是事件算出来的
- `summary.json`、课后回顾、笔记库条目，都是事件的**投影**。F1 起 `summary.json` 加 `v: 2` 和 `bullets[{id, text, refs}]`，老字段照写，老版网页不受影响。
- AI 消息的格式**直接用 AI SDK 的 `UIMessage.parts`**：`text` 段带 `citations`（这个字段 12-14 在 vercel/ai 的 main 分支上现查到了，是否已经发版**未核**）；交互组件用 `data-<kind>` 段，数据里带 `v`。Cloudflare Agents 的会话存储也用 `UIMessage`。字段名一样，以后要换成 SDK 或 Agents 就不用迁移数据。

## 3. 抄谁、为什么不整包引入（12-14 现查）

| 项目 | 许可 | 抄什么 | 为什么现在不整包用 |
|---|---|---|---|
| **LiveStore** 0.5.1（2026-11-23） | Apache-2.0 | 事件日志的形状：事件名加版本化参数，「先记事件再投影」；Cloudflare 那边是一个 DO 一份有序日志，存在 DO 自带的 SQLite 里（`eventlog_<V>_<storeId>`：`seqNum`、`parentSeqNum`、`name`、`args`） | 还没到 1.0；Svelte 集成没有正式文档（issue #315 还开着）；要带上 Effect 依赖；还要把现有 IndexedDB 整套换掉。**我们的事件格式按它的形状定**，等它到 1.0、桌面换 Tauri 的时候（它有 Tauri 适配器），迁过去只是换个存储 |
| **AI SDK** `UIMessage`（vercel/ai） | Apache-2.0 | parts 的字段名：`text` + `citations`、`data-*`、`source-document` | 现在不装包，只按它的形状写；P1 再决定装不装 |
| **Cloudflare Agents**（文档 2026-10-29 更新） | — | DO 里存 `UIMessage` 会话、流断了能续上、data part 分三种（原地更新 / 追加 / 临时不落盘） | P1 问答线程的候选后端；它的客户端钩子只有 React 版，Svelte 要自己接 |
| **W3C Web Annotation** + **Hypothesis** | W3C / BSD-2 | `TextQuoteSelector`（exact、prefix、suffix，前后文各 32 字）和四步找回顺序 | 只抄形状和匹配顺序，用不着装它的库 |
| **OpenWorker**（23.5k★） | MIT | ①会话存引用，重启后接回原来那个，不新建；重放不重做副作用 ②审批四档 always / only / auto（审核模型）/ never，硬性底线先查 ③影子记录（session facts）④格式对不上就**明确报错**（`SessionExecutionMismatch`），不静默照跑 | 它是通用 agent 框架（Rust 运行时 + 沙盒），太重；我们只抄这四个做法 |
| Zero / Electric / PowerSync | — | 不抄 | 都要求服务端是 Postgres，我们是 DO + R2 |
| Automerge / Yjs（CRDT） | — | 不抄 | 一节课只有一个写入方（开课那台设备），用不着多人合并 |

**外部评审 12-14 补充的几条，各自落在哪**：「审批抄 OpenWorker 四层治理」落在 §2.2 的 `ask` / `ask.resolved`，默认 always（每次都要用户点），以后可以加 auto（Jev 当审核模型）；「conformal 校准、100–300 条标注」落在 §2.2 的 `signal` 影子记录，数据从现在开始攒；「OpenClaw 默认放开、Hermes 定时任务自动批准」是反面教材，所以我们默认不自动批准。

## 4. 分期（每期一个分支、一批提交，跑完判据才进 main）

| 期 | 做什么 | 落在哪件活上 | 大概多久 |
|---|---|---|---|
| **F0 ✅** | Ref 两份实现 + 共用判据（TS 5 条、Python 5 条；把 Python 的 `changed` 分支故意改坏，判据会红） | 本分支 | 已完成 |
| **F1** ✅ 12-15 写完（未合） | 实时总结要点挂 Ref：runner 的 `summary_job` 用 `record_ref.quote_for` 给每条要点造 Ref；`summary.json` 加 `v:2` 和 `bullets`；网页的要点点了能跳回原句。同时把调研 S1（打开逐段刷新）和 S11（只追加）一起做 | 任务池第 2 项「实时总结重构」 | 1–1.5 天（不算提示词 A/B） |
| **F2** | 标记、一些事儿、课前回顾都带 Ref；标记课上就同步（§5.1 第 10 条）；meta 加 `client_sid`（第 8 条）；**先修句号重用**（第 9 条，只动网页，可以提前单独做） | 课后页 / 回顾卡；Worker 部署 1 次 | 约 1.5 天 |
| **F3** | 事件真正落存储：服务端在 WebSessions DO 里用 `ctx.storage.sql` 建 `events` 表（照 LiveStore 的列）；本机 IndexedDB 升到 v2，加 `events` 库；同步复用现有的 `createSyncer` | 问答 P1 开工前 | 2–3 天 |
| **F4** | 问答 P1：`ai.msg` 事件 + `UIMessage` parts；检索返回 `Hit{ref}`；引用逐字核对用 `resolveRef` | AI 中心 P1 | 按 P1 排 |
| **F5**（看情况） | 桌面换 Tauri 时评估迁到 LiveStore（Tauri 适配器 + Cloudflare 同步）；事件格式不用改 | 桌面重构 | 到时候再调研 |

## 5. 重构时要小心的
1. **会话号三种并存**（改法见 §5.1 第 8 条）：所有新代码都按「Ref 里存什么号就认什么号，读时用 `resolveSession` 互认」来写，不要在页面里自己拼 `cl.srv.*`。（canon-contract 已经钉住了本机号的正则只许出现在一处。）
2. **句号不连续**：区间语义是「范围内真有的句子」，不要用 `seq - 1` 当数组下标。runner 转桌面 Markdown 时的 `n` 是位置，**不能当句号写进 Ref**（同一行里的 `seq` 才是）。F1 要从 runner 拿真句号（`summary_job` 喂进去的就是 `seq`）。
3. **桌面笔记流水线会改原文**（碎句合并、整课精修）：Ref 的引文要从**直播定稿的 EN** 取，不从精修后的文本取，否则一核对就是 `changed`。
4. **`summary.json` 有老读者**（已上线的网页 1.4.0）：新字段只加不改，`v:2` 并存，等老版本没人用了再删老字段。
5. **R2 前缀**：新产物（事件、问答线程）一律放在 `web/<hash>/sessions/<sid>/` 下面，这样「删光我的数据」`DELETE /v1/web/data` 能一并删掉（有测试钉着）。
6. **提示词白名单**：F1 如果改了网页端走 Worker 的提示词，要重新生成并校验 `gen-prompt-allow.py --check`；runner 自己调模型，不经过这道闸。
7. **合并走「多会话接活」**：交回总筹验收后才进 main；F2 要改 Worker（下面 §5.1 的 8–10 条），部署前先跑 `tools/clweb.py` 看有没有人在上课。

### 5.1 与总筹（Soniox WebSocket 会话）12-15 对过的结论（main c369b4b 现查，我回源抽查了 project.ts / connect.ts / web-session.js）
8. **会话号**：不换主键（`s_` 已写进 R2 前缀和 5 处 `SESSION_ID_RE`，老课永远是 `s_`）。开课的 Idempotency-Key 本来就是本机号，但只在 DO 里存 24 h（`idem:` 键）。改法：`#open` 把它写进 meta 的 `client_sid`（入库前过 `LOCAL_SID` 正则），`list` / `get` 时一起返回；`resolveSession` 以服务端返回的为准，`cl.srv.*` 降为离线兜底。老课没有这个字段，只能靠本机映射。桌面会话号要不要进这张表：未核。
9. **句号会被重用（真 bug，接回时）**：句号 = `finals.length + 1`（`core/project.ts`），同一页里单调不回退。但一句要译完或放弃才落盘（`connect.ts` 的 `persist`），刷新接回时 `seqBase` = 本机库里最大的句号，所以刷新那一刻已经封口、还在译的一两句会被新页**重用同一个号**。旧页对这些号打的标记、造的 Ref，接回后会指到别的句子。Ref 的原话核对能把这种情况报成 `changed`，但根子要修：每封口一句就把最大句号记进本机，接回时取 `max(记下的, 库里最大的)`，留空号，不重用。换浏览器接回同一节能不能接上：未核。
10. **标记课上同步**：不塞进 `putLines`（两者的确认和重试语义不同）。单开一个幂等的全量接口 `PUT /v1/web/session/:id/marks`，标记变了防抖约 3 s 发一次，页面隐藏时再补发一次；下课的 `endSession` 照旧带上标记，当最终版。DO 请求量可以忽略（免费档 10 万/天，12-01 峰值 6.7 万）。

### 5.2 F1 落地（12-15，Owen 同意三件一起做）
- runner：逐段刷新用桌面默认；`summary.json` v2 的 `bullets` 只追加（「新内容」= 引用的最大句号 > 上一版覆盖到的；结论句只在第一版收），每条带 Ref（`record_ref.quote_for`）。`summary` 改成要点一条一行，老版网页照旧能看。
- 网页：`asSessionRef` 收窄、`locateRow` 先按句号再核原话；侧栏要点核得上、在屏上才可点。顺手修了接回的课里章节时间 / 跳转差一个 `seq_base`。
- 还没做：S12 逐条小闸、课后页要点可点、真课重放量「出现延迟 / 漏点率」（要花 test key，先问 Owen）。

## 6. 待 Owen 定
1. F1 是否就按「要点挂 Ref + 打开逐段刷新 + 只追加」一起做（推荐），还是先只挂 Ref、不改总结行为？
2. AI 中心 P1 前还没定的 4 件事里，第 1 件（对话线程存哪）现在可以有一个默认答案：作为 `ai.msg` 事件存进同一份课记录，课内问答跟着那节课走；跨课的问答另开一个「无课」记录。同意吗？
