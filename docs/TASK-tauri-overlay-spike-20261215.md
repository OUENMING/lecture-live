# 任务单：Tauri 悬浮窗 spike（12-15 总筹排，D8 的分水岭）

**目的**：回答两个问题，决定桌面走 D8「薄壳」还是要把链路挪进 Rust。
1. Tauri 窗口能不能盖在 **Zoom / Keynote / 浏览器全屏** 上面，并且不抢焦点、点得穿？（已知 bug tauri#11488，社区解法是运行时把窗口改成 NSPanel）
2. 链路跑在 **webview 里**，窗口被遮挡 / 最小化 / 切到别的桌面 10 分钟，会不会被降速、掉字？

**范围**：约半天。独立目录 `~/classlive-tauri-spike/`，**不进仓库、不改 `~/lecture-live*`**。

**开工前**：问 Owen 能不能在这台 Mac 装 Rust（rustup）和 Tauri CLI；不许全局改系统设置。先加载 `verification-before-completion`、`diagnosing-bugs`。

**步骤**
1. `npm create tauri-app`（Tauri 2，前端用 Svelte），窗口装一个本机页面：每 100 ms 记一行时间戳，WebSocket 连一个本机回声服务每秒收发一条（模拟 Soniox 流），全部写进本机日志。
2. 悬浮：透明、无边框、置顶、所有桌面可见、点穿（`set_ignore_cursor_events`）；然后 Zoom 进全屏 / Keynote 放映 / Chrome 全屏各试一次；不行就按 #11488 的 NSPanel 做法改，记下用到的 crate 和代码行数。
3. 降速：分别「被别的窗口全挡住」「最小化」「切到另一个桌面」各 10 分钟，看日志里定时器间隔和 WebSocket 收发有没有拉长或断档。
4. 顺带：ScreenCaptureKit 截一张当前屏幕（为以后读课件），记下权限弹窗长什么样。

**交回**（写在 `~/classlive-tauri-spike/REPORT.md`，再回总筹一句）
- 问题 1：三种全屏各「盖住 / 盖不住」，附截图；用了什么办法，多少行 Rust。
- 问题 2：三种情况下定时器间隔的中位和最大值、WebSocket 断档次数（贴日志统计，不贴感受）。
- 截屏：成没成，权限流程。
- 结论一句：薄壳够用 / 链路要挪进 Rust / 不确定（缺什么数据）。
