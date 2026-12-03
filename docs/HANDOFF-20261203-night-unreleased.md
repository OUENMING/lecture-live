# 交接：12-03 夜 —— 已提交、**未推送 / 未发版**的一批 + 已上线的 Worker

> 快照（2026-12-03）。状态以 `git log` / 线上为准。
> 本地 main 比 origin/main 多 5 个提交（`2c89f62`…`320a48b`），**Owen 定：没有严重 bug，先不推送**，攒到下一版一起发。

## 1. 已上线（Worker，不随桌面发版）

| 版本 | 内容 |
|---|---|
| `1fe534aa` | `/v1/admin/terms/all`：全码个人术语汇总（只读，不回明文码） |
| `3cee9280` | 术语共享池 seed 层 + `POST /v1/admin/terms/seed`（只全权令牌）+ 课号放宽到 3 位数字；**10 门课种子已导入**（902 词，含 Owen 的 ECON×4 + SOC10020） |
| `e1274012` | 网页只读调试通道 `/v1/admin/web/tail` + `tools/clweb.py` |

三次部署时都有网页课在上（boluo），部署后其句数继续涨、没断。网页录音直连 Soniox，Worker 部署不影响识别。

## 2. 已提交未推送（桌面 / 网页源码）

| 提交 | 内容 | 严重程度 |
|---|---|---|
| `2c89f62` | 测试改写仓库根 `.window` / `.course` 等 → `CLASSLIVE_INSTALL_STATE_DIR` 临时目录 | 只影响开发机 |
| `2425081` | 开课补笔记跳过还在上的那节；`SPIN_MAX_S` 600 → 1200 s | 低：正常下课会覆盖；只有崩溃那节不再自动补笔记。SPIN 只在进程内收尾路径（回滚开关 / worker 起不来）才触发 |
| `0b7f984` | 译文先 EN 后 ZH 也拆对（桌面 + 网页） | 低：本机 1/111 句，11-26/27 0/1406 |
| `a7d1547` | 课件抽取：Word 内容控件里的表格行不再丢；UTF-16 实体炸弹拒收 | 低：输入是用户自己拖的课件 |
| `320a48b` | 上面 Worker 的源码 + `docs/PLAN-shared-terms-20261203.md` | 已部署 |

判断：都不是严重 bug → 不单独发版。下一版带上时要写更新日志（Owen 确认）。

## 3. 网页只读调试通道（怎么用）

```
cd ~/lecture-live
ClassLive.app/Contents/MacOS/python tools/clweb.py                 # 谁在上课
ClassLive.app/Contents/MacOS/python tools/clweb.py tail boluo --audio ~/Downloads/clweb
```

- 逐句延迟（`zh` 遥测，约每秒一批，近实时）：说完→英文封口 / 封口→中文首字 / 合计。12-03 boluo 217 句：p50 1.4 s / 0.75 s / 2.2 s，p90 2.7 / 1.2 / 3.4 s。
- 字幕正文晚 ≤30 s（网页 10 句或 30 s 一批）。更实时要改网页上传间隔并发版 —— Owen 选了先不做。
- 录音：网页本来就在传，60 s 一段 webm（`audio/<码名>/`，30 天删）。
- 只看不控；只读令牌 `~/.classlive/asr-admin-ro-token`。

## 4. 共享词库结论（详见 PLAN 文档）

- 留一节评估：同学科**别的课**的词只有 6–19% 在这节原文出现；同课别的节 19–34% → 按**课号**共享，学科层暂不上线。
- 线上取词还没用真码验过（test1 设备满 403）；等下一个开这些课的网页用户自然验证。
- 种子文件：`~/.classlive/terms-seed-20261203/seed/`（不进仓库）。

## 5. 其他已处理

- 选课栏 7 个别人课号（11-22 A/B 残留）已移到 `~/.Trash/classlive-glossary-AB残留-20261203/`。
- Owen 本机 `.window` = 793x591，可能已是早先测试写进去的值。

## 6. 还剩

1. OCR 审查 `main.py` / `overlay.py` / `stream_asr.py` 那组：magpie 连续 502，逐文件重跑 `stream_asr` 也失败，没出结论。下次换时段重跑。
2. `test_panel.py` 的「开关 3/9 轮存活对象数」老失败（改动前就红）。
3. 录音重放比 WER（共享词有没有让识别变准）要花 Soniox，先问 Owen。
4. 推送 + 发版：等下一批改动。
