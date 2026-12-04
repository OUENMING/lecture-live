# 浏览器回声消除开 / 关，会不会改动讲课声音（2026-12-04）

用 Chrome 的假麦克风把一段模拟课堂录音（`hall_back_snr10` 前 40 s，48 kHz）当成麦克风输入。
`getUserMedia` 分别用 `echoCancellation` 开和关（降噪、自动增益都关）各录 35 s，每种跑两次，再和原录音逐帧比较。
读音频用的是 `MediaStreamTrackProcessor`，不经过 AudioContext。这台机器无头模式下 AudioContext 的时钟不走，worklet 一帧都收不到。
这个测试不花钱，不连 Soniox。

    python3 -m http.server 5391 --bind 127.0.0.1 &      # 在本目录起
    node drive.mjs $PWD/in48.wav 0 0 0 35 off.f32       # 参数：wav ec ns agc 秒 输出
    node drive.mjs $PWD/in48.wav 1 0 0 35 on.f32
    ClassLive.app/Contents/MacOS/python an.py           # 和 in48.wav 比

## 结果

| | 和原声的线性残差 | 32 ms 帧能量差（有声帧 p1 / p50 / p99） | 对数谱距离中位 | 各频段电平 |
|---|---|---|---|---|
| 回声消除关 ×2 | 95.6 dB（逐位一致） | 0 / 0 / 0 | 0.00 dB | 0 |
| 回声消除开 ×2 | 0.5 dB（波形不再是原样） | −0.9 / 0.0 / +0.8 dB | 2.99 dB | 整体 +2.3…+2.9 dB，各频段一样 |

- 两次重复的数字完全一样，所以结果是确定的。
- **没有吞字**。回声消除开着时，有声帧能量的最大偏差不到 1 dB，没有任何一帧被压下去。
  资料里说的 AEC3「双讲时吃掉近端」需要有外放声音才会触发，这里没有外放。
- 打开后有两点变化：整体电平高了约 2.7 dB，且各频段一样（推测是通道下混或一级固定增益）；
  另外会经过一条不同的重采样和处理路径，所以波形不再逐位相同，频谱只差约 3 dB。
  网页之后还有 `PeakNormalizer`，这 2.7 dB 会被它吃掉。
- **局限**：
  - 只测了假麦克风和一台 Mac 上的无头 Chrome。真麦克风走系统音频设备，可能会走到别的处理。
  - 没测学生一边外放视频一边上课的情况。那种情况下回声消除本来就该开。

结论：没有外放时，开和关对讲课声音几乎没影响，**网页维持现状（开）**，不值得为此再花钱跑一轮 Soniox A/B。

## 补充调研与改动（12-04 下午）

我上面那句「维持现状（开）」没有考虑到下面几条，现在改成**关**。网页 `mic.ts` 已改，**还没发布**。

| 结论 | 来源 | 日期 | 置信度 |
|---|---|---|---|
| Chrome 开了回声消除，会把 **Chrome 自己放出的所有声音**都当回声减掉，跨标签页、跨网站都算。实测减了 37–43 dB；其他 app 放的声音不受影响 | Qiita ntaka329 实测（引了 Chromium `media_switches.cc` 源码注释）；Chromium 开发者在 issues.chromium.org/40877566 #12 的说明 | 2026-10-23 / 2022-11 | 高 |
| 另一个标签页放声音时，Chrome 的麦克风音质会明显下降 | issues.chromium.org/41491737 | 2024-01 | 中 |
| Safari 里关掉回声消除会**同时关掉自动增益**；反过来，开着就会带上自动增益 | WebKit 开发者 youenn fablet，bugs.webkit.org/179411 #19 | 2019-11 | 中（年份旧） |
| iOS 27 上开回声消除，页面放出的声音会有咔哒杂音；关掉就没有 | bugs.webkit.org/326286 | 2026-10 | 中 |
| Soniox 官方浏览器 SDK 默认三个开关全关 | `@soniox/client@2.5.0` 里的 `DEFAULT_AUDIO_CONSTRAINTS` | 2026-11 | 高 |
| Firefox 只要关掉降噪或回声消除中的任意一个，音量就会掉到约 −65 dBFS。我们现在本来就关了降噪，所以改不改回声消除，这一行都一样（−64.8 → −65.4） | zenn.dev/flourish（Firefox 151） | 2026-06 | 中 |

- 开了回声消除电平会高约 2.7 dB，但这**不算理由**：后面的 PeakNormalizer 会把电平拉齐。
- 关了以后的代价：如果网页自己放声音，会被录进去。现在只有首页演示会放声音，上课时不放。
- 改法：`echoCancellation: false`，同时改了 2 处测试。`test:devices` 19/19 通过，`test:audio-asr` 16/16 通过，svelte-check 0 错误。
