#!/usr/bin/env python3
"""实验：收音增益对 Soniox 实时识别有没有影响（2026-12-04）。

    /Applications/ClassLive.app/Contents/MacOS/python docs/experiments/gain_soniox_20261204/gain_soniox_ab.py <语料名> <条件> <输出.json>

条件（同一份模拟课堂录音，先整体衰减到「真课常见的低电平」：说话峰值中位 ≈ −40 dBFS）：
  norm   现状：PeakNormalizer（滑动峰值动态增益，上限 30 dB）后送
  raw    不放大：低电平直接量化成 s16 送（Google 官方建议「不要用 AGC」的那一边）
  fixed  固定增益：整段一个常数增益，把说话峰值中位拉到 −12 dBFS（静态归一化，不随时间变）

只用 test key；Soniox 按实时速率送（官方要求不快于实时）。每个 token 的 confidence 也记下来，
给「低置信标记」那条想法离线评估用。语料：~/.classlive/eval/classroom_sim/mix/（不进仓库）。
"""
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.getcwd())
import cloud_translator          # noqa: E402
import stream_asr                # noqa: E402
from capture import CHUNK, SR, PeakNormalizer, load_file   # noqa: E402

MIX = os.path.expanduser("~/.classlive/eval/classroom_sim/mix")
TARGET_LOW_DB = -40.0    # 真课 23 节说话峰值中位的中位数约 −38…−41 dBFS（blocks.npz，12-04）
FIXED_DB = -12.0

RAW: list = []
_orig_parse = stream_asr.parse_tokens


def _parse(raw):
    if isinstance(raw, list):
        for t in raw:
            if isinstance(t, dict) and t.get("is_final") and isinstance(t.get("start_ms"), (int, float)):
                RAW.append({"text": t.get("text"), "s": t.get("start_ms"), "e": t.get("end_ms"),
                            "c": t.get("confidence")})
    return _orig_parse(raw)


stream_asr.parse_tokens = _parse


def speech_peak_db(x: np.ndarray) -> float:
    """逐 CHUNK 峰值，取最响的 60% 块的中位（≈ 说话块），dBFS。"""
    n = len(x) // CHUNK
    p = np.abs(x[: n * CHUNK]).reshape(n, CHUNK).max(axis=1)
    p = np.sort(p)[int(n * 0.4):]
    return float(20 * np.log10(np.median(p) + 1e-12))


def main() -> None:
    name, cond, out = sys.argv[1], sys.argv[2], sys.argv[3]
    x = load_file(os.path.join(MIX, name + ".wav"), dur=float(os.environ.get("SECS", "0")))
    x = x * 10 ** ((TARGET_LOW_DB - speech_peak_db(x)) / 20)
    if cond == "fixed":
        x = x * 10 ** ((FIXED_DB - speech_peak_db(x)) / 20)
    norm = PeakNormalizer() if cond == "norm" else None
    s = stream_asr.StreamASR(passcode=cloud_translator.load_test_key())
    t = time.monotonic()
    while not s.alive() and s.reason() == "" and time.monotonic() - t < 15:
        time.sleep(0.05)
    if not s.alive():
        raise SystemExit(f"连不上：{s.reason()}")
    t0 = time.monotonic()
    i = 0
    sent = []
    while i < len(x) and s.alive():
        c = x[i:i + CHUNK]
        if norm is not None:
            c = norm.process(c)
        sent.append(float(np.max(np.abs(c))) if c.size else 0.0)
        s.feed(c)
        i += CHUNK
        a = t0 + i / SR - time.monotonic()
        if a > 0:
            time.sleep(a)
    time.sleep(4)
    s.stop()
    sp = np.array(sent)
    json.dump({"name": name, "cond": cond, "tokens": RAW, "secs": i / SR,
               "sent_peak_db_med": float(20 * np.log10(np.median(np.sort(sp)[int(len(sp) * .4):]) + 1e-12)),
               "clipped_blocks": int((sp >= 0.999).sum())},
              open(out, "w"), ensure_ascii=False)
    print(name, cond, "tokens", len(RAW), "secs", round(i / SR))


if __name__ == "__main__":
    main()
