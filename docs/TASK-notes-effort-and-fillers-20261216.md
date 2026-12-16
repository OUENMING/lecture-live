# 任务单：课后笔记思考档位 A/B + 附和词偏多排查（2026-12-16，总筹派）

接活会话先加载 skill：`verification-before-completion`、`diagnosing-bugs`（任务 B）、`research-sop`（只在要查 CC 文档时）。
交回时报已加载哪些。

## 背景（现查过的事实）

- Worker 的 CC 通道（`server/asr-worker/src/handler.js` `cmdChatBody`）按调用类补 `reasoning_effort`，表在 env
  `CMD_REASONING`（wrangler.toml，现值 `chapter:off,merge:off,atom:off`）。CC 认 `off/low/medium/high/xhigh/max`；
  不写 = CC 默认（开着思考，档位未知）。
- 课后笔记各类（note / note-build / polish / prep / recap）现在走 cc、开着思考。
- CC 非流式、写完才回响应头。头超时：大预算（max_tokens ≥ 4000）75 s，其余 10 s（`cmdHeaderMs`）；超时退 DeepSeek。
- 12-15 桌面 bldcn 那节（R2 会话 `0ef71bbdacce7afb`）：note 5 次里 4 次 `cmd:timeout>deepseek`，首字 p50 约 100 s。
  AE 行在 `~/lecture-live/docs/experiments/users_20261215/raw/ae_rows.json`（`name=bldcn88888888`, `call=note`）。

## Owen 12-16 定的方向

- 笔记**质量 > 时间**，但整份笔记最好 7–8 分钟、最多 10 分钟内出完。
- 不关思考；可以用低档（low）思考；给 CC 留够时间，别让它超时白等后再退 DeepSeek。
- 以后 AI 功能上线后，笔记改成用户选了才生成（不再每节自动），所以可以慢一点、但要好。

## 任务 A：笔记思考档位 A/B（先报方案，Owen 批了再花钱）

1. 现查：note 类每次调用的 max_tokens、客户端 deadline（`NOTE_DEADLINE_S` 等）、runner 侧网页笔记的同款参数；
   为什么 75 s 头超时下 12-15 还 4/5 超时（是不是那几次是小预算、或者真超过 75 s）。
2. 设计对照：臂 = CC 默认档 / low / medium（可加 off 当下限）。判据 = 冻结判据集 `tests/fixtures/notes_bench/` +
   `scripts/notes_bench.py` 的统计（program-verified %、dropped、downgraded、flags）+ 每份笔记总耗时 + 退 DeepSeek 次数。
3. 怎么让测试请求带档位：先找现成办法；没有就提最小改法（例：只给测试码的单请求头，同 `X-ClassLive-Route` 那套白名单）。
   **改 Worker 只写分支、不部署**；要部署交给总筹问 Owen。
4. 跑之前把「调哪个模型、几个臂 × 几份 × 每份约几次调用、大约多少钱」写给总筹，等批。只用 test key
   （`cloud_translator.load_test_key()`），不用 Owen 的码。
5. 交回：结论表（臂 × 指标 × 耗时 p50/p90 × 退 DeepSeek 次数）+ 推荐档位 + 推荐头超时 + 要改的 env / 代码行。

## 任务 B：附和词偏多（只读调查）

现象：网页用户 boluo 12-15 09:00（中国时间）那节，本机遥测 `~/.classlive/web-data/telemetry/2026-12-15/boluo/web-20261215-090045-440252/`，
`class_report.final.local = 129 / 686`（19%，整句附和词本地给中文，`web/src/lib/live/class-telemetry.ts` 的 `outcome === 'local'`）；
同人其余 3 节只有 1 / 14 / 16。越到后面越多（每 5 分钟 2 → 25）。说话人分离开关、sxzh（Soniox 中文草稿实验）4 节都开着 sxzh。

1. 拿到这节的英文原句（服务端会话 `s_d66d3abbfb79`；runner 当时的 job 目录已清；找 Worker 的 lines 读法或本机录音
   `~/.classlive/web-data/audio/`），看那 129 句到底是什么（"Okay." / "Yeah." / 学生应答 / Soniox 切碎）。
2. 判定：老师口头禅 / 课堂互动（正常）还是我们这边切句或识别的问题（对照 `docs/` 里 12-02 附和词根因 = 说话人分离那份结论）。
3. 只读：不改代码、不碰真 Worker 写接口、不删数据。交回：分类计数 + 5 条样例 + 判定 + 要不要修、修哪。

## 任务 C：实时总结关思考的质量核对（Owen 12-16 加；先报方案再花钱）

现状：实时总结 chapter / merge / atom 走 CC、`reasoning_effort:"off"`（12-15 晚上线，Worker 42d1a682 起）。
Owen 的标准：**可以略差，但不能有错**（与原文不符、张冠李戴、编造 = 错）。

1. 臂：off（现行）/ low（可加 CC 默认档当上限）。同一套「测试请求带档位」办法（任务 A 第 3 步），两件事共用。
2. 语料：`scripts/summary_replay.py`（test key，经 Worker）重放 3–4 节不同学科的真课 `~/lecture-live/sessions/*.md`
   各 15 分钟（12-15 用过 `2026-11-27_120943_ECON10770.md`，耗时见 `docs/` 外的总筹记录：chapter 3.5–7.5 s、0 失败）。
3. 判据：逐条要点对原文核「有没有错」（错误条数 / 千字，零容忍）为主；其次覆盖、可读、延迟（chapter p50/p90、超时次数）。
   核错用人工规则 + 原文定位（record-ref 的 Ref 能点回原句），不用另一个 LLM 打分当唯一判据。
4. 交回：臂 × 错误数 × 延迟 表 + 每条错误的原文对照 + 推荐。若 off 有错而 low 没有，写清 low 的延迟代价。

## 任务 D：网页自动小窗在 Windows Chrome 上 0/4（Owen 12-16 加；先诊断）

现象：boluo（Windows，Chrome 159）12-15 四节课自动小窗一次都没成：
- 09:00、09:45 两节：`pip_auto_miss`（Chrome 没触发自动进小窗；`routes/class/+page.svelte:349`）。
- 16:03、17:10 两节：`pip_fail {auto:true, err:"Failed to execute 'requestWindow' on 'DocumentPictureInPicture': Internal error: no window"}`
  （`lib/class/pip.svelte.ts:132`）。四节开课时都报 `pip_cap: auto`（能力探测说能用）。
遥测：`~/.classlive/web-data/telemetry/2026-12-15/boluo/web-20261215-*/`。

1. 先加载 `diagnosing-bugs`；查 Chrome 自动 PiP（`navigator.mediaSession` "enterpictureinpicture" 动作 / Document PiP 自动进入）
   的触发条件与已知限制（Windows、Chrome 15x 版本、需要正在播放媒体 / 用户手势 / 站点设置），每条带来源 + 日期。
2. 对照我们的代码判定两种失败各是什么原因；查别的用户 / Owen 自己（Mac）同期有没有成功过，算成功率分母。
3. 交回：原因 + 证据 + 最小修法（含失败后给用户的手动入口提示是否到位）。修法写分支；改 `.svelte` 要 autofixer 0 问题、
   `npm run check` 0 错，界面变化要截图；不部署。

## 任务 E：DeepSeek 全走 CommandCode（Owen 12-16 定；先盘点 + 方案，Worker 改动写分支）

Owen 原话：「所有关于 DeepSeek 都要走 CommandCode」；通则「效果优先，保证效果下尽量省 token」。
12-15 AE（`users_20261215/raw/ae_rows.json`）里还直连 DeepSeek 的：chapter 105 / merge 11（12-15 晚已切 cc）；
cc 超时后退 DeepSeek：atom 34（已关思考）、note 31、chapter 11；实时翻译对冲 / 兜底 19（占翻译 0.8%）；term 1；
路由 `*` 默认 = deepseek（term / classify / seal / keyentry 等小类）。

1. 盘点每个调用类现在的上游、量、对延迟的要求（实时 / 课后）。
2. 方案：`*` 和各小类改 cc（按类配 `CMD_REASONING`，短输出类大概率要 off——11-17 seal max_tokens 100 走开思考的 cc 全失败，关思考后要重测）。
   cc 失败时的兜底走哪（DeepSeek 直连留作应急，还是别的）给出建议与理由。
3. 实时翻译的 DeepSeek 对冲：CC 是非流式（写完才回头），不能当实时翻译的对冲 / 兜底 —— 先核实 CC 现在是否仍非流式；
   若仍是，给替代方案（例：`FAST_LLM_HEDGE` 换成另一家 OpenRouter 供应商；`users_20261215` 的测速配对数据可用），并写清对中国区首字的影响。
4. 跑量只用 test key，先报次数；Worker 改动写分支（可与任务 A 的测试档位头同一分支），不部署。
5. 交回：调用类 × 现上游 × 新上游 × 档位 × 实测延迟 / 失败率 表 + 要改的 env / 代码行 + 对 DeepSeek 余额的依赖还剩什么。

## 硬边界

- 只写分支和 `docs/experiments/` 下新目录；不 push、不部署、不改 `wrangler.toml` 的线上值。
- 花钱的跑量先报方案等批。测试隔离读写两端（notes_bench 自带隔离 HOME）。
- 交回格式：分支名 + 提交号 + 结论表 + 跑过的命令输出尾行 + 已加载的 skill。
