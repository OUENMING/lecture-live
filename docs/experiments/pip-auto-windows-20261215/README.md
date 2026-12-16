# 网页自动小窗：boluo 12-15 四节 0/4（任务 D）

## 结论：两种失败、两个设备，原因不同

| 节 | 设备（env） | 现象 | 判定 |
|---|---|---|---|
| 09:00、09:45（加拿大） | Windows · Chrome 159 | `pip_auto_miss`：切走了，浏览器没调我们 | **Chrome 设计如此**：自动小窗只在**切标签**时触发；切到别的程序 / 别的窗口不触发（推断，见证据 1–3，待 blur_gap 坐实） |
| 16:03、17:10（中国） | Windows · UA 报 **Chrome 132**（不是 159） | `pip_fail {auto:true}` "Internal error: no window" | **套壳浏览器**：露出 API、也会调 `enterpictureinpicture`，但宿主没实现小窗；与 12-01 线上 3 次同一报错同一 UA 版本。代码已按 `none` 降级 |

任务单写「四节都是 Chrome 159」不对：下午两节换了设备（UA Chrome 132、国家 CN）。

## 分母（全部 1.4.0 带 `pip_cap` 的会话，本机遥测 12-10 ~ 12-15）

| 用户 · 平台 · 浏览器 | 有切走的节 | 自动小窗开成 |
|---|---|---|
| text4 · Windows · Chrome 158 | 2 节（9 次 hidden） | 7 次 `pip_open:auto`（两节都成） |
| 6789 · macOS · Chrome 158 | 1 节 | 1 次（成） |
| test1 · macOS · Chrome 149/158（Owen / 测试） | 1 节有 1 次 hidden | 0（多为无头测试，不算） |
| boluo · Windows · Chrome 159 | 3 节（12-14 一节 + 12-15 两节） | 0，全部 `pip_auto_miss`；12-14 手动点开成功 1 次 |
| boluo · Windows · 套壳 Chrome 132 | 2 节 | 0，`pip_fail no window` |

→ 同是 Windows Chrome 15x，text4 能成、boluo 不成：不是平台 / 版本问题，是**怎么切走**不同。

## 证据（来源 + 日期）

1. Chrome for Developers《Automatic picture-in-picture for video conferencing web apps》（2023-11-16）：条件 = 注册 `enterpictureinpicture` + 正在用麦克风/摄像头 + 站点「自动画中画」设置允许（默认允许）；触发时机 "when the user switches focus to another tab"。
   https://developer.chrome.com/blog/automatic-picture-in-picture
2. Chromium `auto_picture_in_picture_tab_helper.cc`（main，2026-12-16 读）：入口两条——`OnTabActivatedChanged`（切标签）和 `OnOcclusionStateChanged`（窗口被别的程序盖住）；后者只在 feature `kAutoPictureInPictureOnWindowOccluded` 开时才挂。设置为 BLOCK 或被 embargo 也不触发。
   https://chromium.googlesource.com/chromium/src/+/main/chrome/browser/picture_in_picture/auto_picture_in_picture_tab_helper.cc
3. Chromium `media/base/media_switches.cc`（main，2026-11-30 抓取）：`kAutoPictureInPictureOnWindowOccluded` = **FEATURE_DISABLED_BY_DEFAULT**。
   https://chromium.googlesource.com/chromium/src/+/main/media/base/media_switches.cc
4. 规范：W3C Media Session（2026-11-14）`contentoccluded` 包括 "tab switching or tab minimization"——规范允许，Chrome 默认只实现了切标签。https://www.w3.org/TR/mediasession

boluo 的用法（Windows、看课件）更可能是 Alt+Tab 到 PPT / PDF 阅读器，正好落在 Chrome 默认不触发的那条。
排除：站点设置被关——那个设置的询问只在自动小窗**开成过一次后**出现在小窗里，boluo 从没自动开成过，没机会点「不允许」。

## 改了什么（分支，只加遥测，不改行为）

`web/src/routes/class/+page.svelte`：`pip_auto_miss` 多带两个字段——
- `blur_gap_ms`：窗口失焦到页面隐藏的毫秒数（切标签≈同时；切 App 先失焦、隐藏晚或之前就失焦了；`null` = 隐藏时没记到失焦）
- `away_s`：离开了多少秒
下一节 boluo 课就能坐实「切 App」推断。`npm run check` 0 错；svelte-autofixer 0 issues（11 条建议与改前完全相同，都是旧代码）。界面无变化，不需截图。

## 手动入口提示到不到位

- 套壳（`none`）：自动失败后降成 `none`，回来时提示「这个浏览器切走时用不了小窗…请换 Chrome 或 Edge」——到位（每节一次、离开 ≥10 s）。
- Chrome 切 App（`auto` 但没调）：**现在什么都不提示**（Owen 12-10 定「上线版不要这条提示」）。按上面的结论，这类用户永远等不到自动小窗，也不知道要手动点。
  **建议给 Owen 重新定**：auto-miss 时也回来提示一次，用 `LEAVE_HINT.manual` 那句（「切走时小窗不会自己弹出。下次切走前先点『小窗』（或按 P）…」），每节最多一次。改动 1 行，未做，等批。
