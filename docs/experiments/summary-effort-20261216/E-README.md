# 任务 E：小类经 cc 的档位（2026-12-16，新口径：Worker 0bd01a3e，点名失败不退直连）

`e_small.py`，test key，点名 cc，每类 20 次。没有跑 DeepSeek 参照臂（Owen：测试期间 DeepSeek 官方调用为 0）。

| 类 | 档 | 成功 / 判对 | p50 / p90 | 推理 tok |
|---|---|---|---|---|
| seal | off | 20/20 · 20/20 | 1.5 / 2.7 s | 0 |
| term | off | 20/20 · 20/20 | 2.5 / 4.0 s | 0 |
| keyentry | off | 20/20 · 20/20 | 1.4 / 2.1 s | 0 |
| classify | off | 20/20 · 9/20 | 2.0 / 3.5 s | 0 |
| classify | low | 15/20（5 次 nocontent/length）· 10/20 | 4.7 / 6.4 s | 1354 |

结论：四类都用 off。classify 判对率低是语料造成的，和档位无关：喂的是课堂转写，不是课件；而且 ECON10740 的课名 "Exploring Economics" 太泛。
low 的判对率和 off 差不多，但慢一倍多，还有 5 次因推理吃光预算没出正文。
建议：`CMD_REASONING` 补 `seal:off,term:off,classify:off,keyentry:off`；recap 的档位等 A 的结果再定。
