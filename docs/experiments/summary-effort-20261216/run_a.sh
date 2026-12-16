#!/bin/bash
# 任务 A：课后笔记档位 × 头等待。test key，经 Worker 点名 cc，头等 240 s，客户端单次 260 s。
#   1) notes_bench：冻结判据集 6 片 × 4 臂（low / medium / off / none）
#   2) notes_ab：3 节真课 × 4 臂，跑全收尾链
# 每份之间歇 30 s；已有结果跳过（断了可续跑）。
cd "$(dirname "$0")/../../.."
PY=~/lecture-live/ClassLive.app/Contents/MacOS/python
OUT=${OUT:-/private/tmp/claude-501/s/144132704187/scratchpad/A}
MG="python3 $HOME/.claude/skills/opencode-worker/memguard.py run --max-gb 3 --"
mkdir -p "$OUT/bench"
for arm in low medium off none; do
  j="$OUT/bench/$arm.json"
  if [ -f "$j" ]; then echo "== bench $arm 已有，跳过"; continue; fi
  echo "== bench $arm $(date +%T)"
  $MG $PY scripts/notes_bench.py --effort $arm --call-class note --route cc --header-ms 240000 --deadline 260 \
    --json "$j" --home "$OUT/bench/home-$arm" 2>&1 | tail -4
  sleep 30
done
for s in 2026-11-27_120943_ECON10770 2026-11-05_130534_ECON10790 2026-11-09_111326_SOC10020; do
  for arm in low medium off none; do
    d="$OUT/ab/$s/$arm"
    if [ -f "$d/run.json" ]; then echo "== ab $s $arm 已有，跳过"; continue; fi
    echo "== ab $s $arm $(date +%T)"
    $MG $PY scripts/notes_ab.py ~/lecture-live/sessions/$s.md --arm $arm --out "$d" --effort $arm \
      --header X-ClassLive-Route:cc --header X-ClassLive-Header-Ms:240000 --deadline 260 2>&1 | tail -3
    sleep 30
  done
done
echo DONE
