#!/bin/bash
# 任务 C：实时总结 off / low × 3 节 × 中段 15 分钟，test key，经 Worker 点名 cc。
# none 臂砍掉（调次超限 + 冷却风险）；第 4 节 ECON10790 砍掉（前面重复跑了一份 off，留够 1.5 倍上限的余量）。
cd "$(dirname "$0")/../../.."
PY=~/lecture-live/ClassLive.app/Contents/MacOS/python
OUT=${OUT:-/private/tmp/claude-501/s/144132704187/scratchpad/C}
SESS=~/lecture-live/sessions
for s in 2026-11-27_120943_ECON10770 2026-11-17_145925_ECON10740 2026-11-09_111326_SOC10020; do
  for arm in off low; do
    if [ -f "$OUT/$s/$arm/report.md" ]; then echo "== $s $arm 已有，跳过"; continue; fi
    echo "== $s $arm $(date +%T)"
    $PY scripts/summary_replay.py "$SESS/$s.md" --start-min 15 --minutes 15 \
      --out "$OUT/$s/$arm" --label "$arm" --header X-ClassLive-Route:cc --header "X-ClassLive-Effort:$arm" \
      --header X-ClassLive-Header-Ms:19000 2>&1 | tail -2
    grep -h "调用\|耗时" "$OUT/$s/$arm/report.md" | head -3
    sleep 20
  done
done
echo DONE
