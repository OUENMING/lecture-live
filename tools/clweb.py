#!/usr/bin/env python3
"""clweb —— 网页端**只读**调试通道的客户端（服务端：`server/asr-worker/src/admin-tail.js`，`POST /v1/admin/web/tail`）。

桌面那条是 `tools/clctl.py`（本机 socket，可控制）；这条看的是**别人浏览器里**正在上的网页课，只看不控：
  · 字幕正文（英 / 中）：网页每 10 句或 30 s 才传一批 → 比用户屏幕**晚 ≤30 s**
  · 遥测事件（延迟、断线、电平、同步状态）：约每秒一批 → 近实时
测试用户已授权（2026-12-03）。用只读令牌 `~/.classlive/asr-admin-ro-token`，不打印令牌、不打印通行码。

用法：
  tools/clweb.py                      # 现在谁在上课
  tools/clweb.py tail boluo           # 跟一个码：字幕 + 关键事件，Ctrl+C 停
  tools/clweb.py tail boluo --all     # 事件全打（含每秒的 pulse / perf）
  tools/clweb.py tail boluo --json    # 原样 JSON（给脚本 / AI 用）
  tools/clweb.py tail boluo --audio ~/Downloads/clweb   # 顺带把新传上来的录音段（60 s 一段 webm）下到本地

逐句延迟（⏱ 行，近实时）：说完 → 英文封口（seal）→ 中文首字（zh）= 共（total），都是用户浏览器里量的。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import asr_endpoint  # noqa: E402

TOKEN = pathlib.Path.home() / ".classlive" / "asr-admin-ro-token"
QUIET = {"pulse", "perf", "longtask", "api", "zh", "tr"}   # 默认不逐条打，汇总成一行


def post(body: dict) -> dict:
    import httpx
    base = asr_endpoint.endpoint().rsplit("/", 1)[0]
    r = httpx.post(f"{base}/admin/web/tail", json=body, timeout=30,
                   headers={"Authorization": f"Bearer {TOKEN.read_text().strip()}"})
    out = r.json()
    if r.status_code != 200 or out.get("error"):
        raise SystemExit(f"❌ HTTP {r.status_code}: {out}")
    return out


def show_live() -> None:
    live = post({}).get("live", [])
    if not live:
        print("现在没有网页课在上。")
        return
    for v in live:
        flag = "（≥10 分钟没新句）" if v.get("stale") else ""
        print(f"· {v.get('name') or '?':10} {v.get('course') or '未命名':12} 开始 {v.get('started_at', '')[11:19]}Z"
              f"  最后一句 {v.get('last_line_at', '')[11:19]}Z  共 {v.get('high_water')} 句{flag}")
    print("\n跟一个：tools/clweb.py tail <名字>")


def fmt_event(e: dict) -> str | None:
    t = e.get("type")
    if t == "status":
        return f"状态 {e.get('status')} {e.get('step') or ''}".strip()
    if t == "sync":
        return f"同步 {e.get('phase')}：{e.get('message')}"
    if t in ("ws_new", "ws_open", "ws_close", "ws_error"):
        return f"{t} " + " ".join(f"{k}={e[k]}" for k in ("id", "host", "ms", "code", "reason") if k in e)
    if t == "tr" and e.get("outcome") != "ok":
        return f"⚠ 翻译 seg={e.get('seg')} {e.get('outcome')} 第 {e.get('attempt')} 次"
    if t == "zh":
        if e.get("failed"):
            return f"⚠ 中文失败 seg={e.get('seg')}"
        sec = lambda v: "—" if not isinstance(v, (int, float)) else f"{v / 1000:.1f} s"  # noqa: E731
        if not e.get("total_ms") and e.get("seal_ms") is None:
            return f"⏱ 第 {e.get('seg')} 句  （没走在线翻译：缓存 / 本地 / 太短，不计时）"
        return (f"⏱ 第 {e.get('seg')} 句  说完→英文 {sec(e.get('seal_ms'))}  英文→中文 {sec(e.get('zh_ms'))}"
                f"  共 {sec(e.get('total_ms'))}")
    if t == "loaf":   # 网页掉帧 ≥200 ms（Chrome 才有；collect.ts 每分钟最多 10 条）
        who = " ".join(str(e[k]) for k in ("inv", "src", "fn") if e.get(k))
        return (f"⚠ 卡了 {e.get('dur')} ms（渲染 {e.get('render')} ms，样式布局 {e.get('layout')} ms）"
                + (f"  最长脚本 {e.get('ms')} ms：{who}" if who else ""))
    if t in QUIET:
        return None
    rest = {k: v for k, v in e.items() if k not in ("type", "t", "n", "rx_at", "session_id", "mono")}
    return f"{t} {json.dumps(rest, ensure_ascii=False)[:160]}"


def summarize(events: list) -> str | None:
    zh = [e["total_ms"] for e in events if e.get("type") == "zh" and isinstance(e.get("total_ms"), (int, float))]
    pulse = [e for e in events if e.get("type") == "pulse"]
    perf = [e for e in events if e.get("type") == "perf" and "frames" in e]
    bits = []
    if len(zh) >= 3:
        bits.append(f"这 {len(zh)} 句共延迟中位 {int(statistics.median(zh))} ms")
    if pulse:
        p = pulse[-1]
        bits.append(f"电平 {p.get('level_avg')} 安静 {p.get('quiet_s')} s ws={p.get('ws_state')} 草稿 {p.get('draft_len')} 字")
    if perf:
        f = perf[-1]
        bits.append(f"上一分钟 ≥100 ms 的卡顿 {f.get('jank')} 帧，最长 {f.get('frame_max')} ms")
    return "· " + " | ".join(bits) if bits else None


def fetch_audio(items: list, out: pathlib.Path) -> None:
    import httpx
    base = asr_endpoint.endpoint().rsplit("/", 1)[0]
    out.mkdir(parents=True, exist_ok=True)
    for a in items:
        dest = out / a["key"].replace("/", "_")
        if dest.exists():
            continue
        r = httpx.post(f"{base}/admin/web/get", json={"key": a["key"]}, timeout=60,
                       headers={"Authorization": f"Bearer {TOKEN.read_text().strip()}"})
        if r.status_code == 200:
            dest.write_bytes(r.content)
            print(f"  🎧 录音 {dest.name}（{len(r.content) // 1024} KB）")


def tail(name: str, every: float, show_all: bool, raw: bool, audio_dir: pathlib.Path | None = None) -> None:
    cur = {"name": name, "lines_since": 0, "tel_after": "", "audio_after": ""}
    seen: dict[int, tuple] = {}
    first = True
    while True:
        try:
            j = post(cur)
        except Exception as e:                       # noqa: BLE001  网络抖一下别退出
            print(f"(拉取失败，{every:.0f} s 后重试：{str(e)[:80]})", file=sys.stderr)
            time.sleep(every)
            continue
        if raw:
            print(json.dumps(j, ensure_ascii=False), flush=True)
        else:
            if first:
                s = j.get("session")
                print(f"== {name}：" + (f"{s.get('course') or '未命名'} · {s['session_id']}" if s else "现在没在上课（只看遥测）"))
                first = False
            for e in j.get("events", []):
                line = fmt_event(e) if not show_all else f"{e.get('type')} {json.dumps(e, ensure_ascii=False)[:200]}"
                if line:
                    print(f"  ⚙ {line}")
            if not show_all and (sm := summarize(j.get("events", []))):
                print(f"  {sm}")
            for r in j.get("lines", []):
                key = (r.get("en"), r.get("zh"))
                if seen.get(r["seq"]) == key:
                    continue
                mark = "↻" if r["seq"] in seen else " "
                seen[r["seq"]] = key
                print(f"{mark}[{r['seq']:>4}] {r.get('en', '')}\n        {r.get('zh', '')}")
            if audio_dir and j.get("audio"):
                fetch_audio(j["audio"], audio_dir)
            sys.stdout.flush()
        cur["audio_after"] = j.get("audio_next") or cur["audio_after"]
        cur["lines_since"] = j.get("lines_next") or cur["lines_since"]
        cur["tel_after"] = j.get("tel_next") or cur["tel_after"]
        time.sleep(every)


def main() -> None:
    ap = argparse.ArgumentParser(description="网页端只读调试通道")
    sub = ap.add_subparsers(dest="cmd")
    t = sub.add_parser("tail", help="跟一个码正在上的课")
    t.add_argument("name")
    t.add_argument("--every", type=float, default=3.0, help="几秒拉一次（默认 3）")
    t.add_argument("--all", action="store_true", help="事件全打")
    t.add_argument("--json", action="store_true", help="原样 JSON")
    t.add_argument("--audio", type=pathlib.Path, help="把新传上来的录音段下到这个目录")
    a = ap.parse_args()
    try:
        if a.cmd == "tail":
            tail(a.name, max(1.0, a.every), a.all, a.json, a.audio.expanduser() if a.audio else None)
        else:
            show_live()
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
