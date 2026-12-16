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

## 硬边界

- 只写分支和 `docs/experiments/` 下新目录；不 push、不部署、不改 `wrangler.toml` 的线上值。
- 花钱的跑量先报方案等批。测试隔离读写两端（notes_bench 自带隔离 HOME）。
- 交回格式：分支名 + 提交号 + 结论表 + 跑过的命令输出尾行 + 已加载的 skill。
