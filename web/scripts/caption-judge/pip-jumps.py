# 判据：真开 Document PiP 小窗逐帧录一段，数「真跳」和「缩放一帧跳完」（2026-12-14）。默认判据 0 / 0。
#
# 计数规则（每帧在绘制之后采样：rAF → setTimeout 0；每句记「英文行上沿 / 中文行上沿 / 缩放 / 种类」）：
# - 真跳：某行这一帧相对整列（各行位移的中位数）挪了 > --px（默认 20 px），且前后帧都没有同向的连续移动
#   —— 一帧到位的瞬移。分好几帧走完的是在滑（交接滑动、草稿行按住而整列在滑），单列「快滑」，不算跳。
#   一帧去一帧回（±24）也算真跳：DOM 采样会抓到这种没画出来的中间态，要排除得另用 CDP screencast 看真绘制帧。
# - 缩放一帧跳完：某行缩放一帧变 > --scale（默认 0.08）。
# - 行按英文开头 24 字认；?demo=1 回放约 164 s 循环回开头、字会重复，同一帧里前缀重复的行不参与比对。
#
# 用法（先起 dev server）：
#   python3 scripts/caption-judge/pip-jumps.py http://localhost:5411                 # 3 分钟，480×320
#   python3 scripts/caption-judge/pip-jumps.py http://localhost:5411 --secs 60 --size 320x180 --query 'demo=1&cap=classic'
#   python3 scripts/caption-judge/pip-jumps.py --json 录好的.json                      # 只重算，不开浏览器
# 退出码 0 = 真跳 ≤ --max-jumps 且缩放跳 ≤ --max-snaps（默认都是 0）。
# 小窗只能靠用户手势打开（按 P），无头浏览器开不了：用有头 Edge，会弹一个窗口，录完自己关。
from __future__ import annotations
import argparse, asyncio, json, statistics, sys

REC = '''(secs) => new Promise((res) => {
  const v = document.querySelector('.viewport'); const out = [];
  const t0 = performance.now();
  function f() {
    const vr = v.getBoundingClientRect(); const fr = [];
    for (const r of v.querySelectorAll('.track > .row:not(.probe)')) {
      const p = r.querySelector('.en'); const z = r.querySelector('.zh');
      // 认句用英文本体：去掉说话人标签（.spk）和 Grow 整句重写时留着淡出的旧句（.out），同 tail-glide.ts 的 enOf；
      // 不去的话交接 / 回改那一帧 key 对不上、被跳过，正好漏掉要抓的那一拍
      let t = ''; const walk = (n) => { for (const c of n.childNodes) { if (c.nodeType === 3) t += c.textContent; else if (c.nodeType === 1 && !c.matches('.spk, .out')) walk(c); } }; walk(p);
      const k = t.trim().slice(0, 24); if (!k) continue;
      const sc = r.offsetWidth ? r.getBoundingClientRect().width / r.offsetWidth : 1;
      const kind = r.classList.contains('draft') ? 'd' : r.classList.contains('orphan') ? 'o' : 'r';
      fr.push([k, p.getBoundingClientRect().top - vr.top, z.getBoundingClientRect().top - vr.top, sc, kind]);
    }
    out.push([Math.round(performance.now() - t0), fr]);
    if (performance.now() - t0 < secs * 1000) requestAnimationFrame(() => setTimeout(f, 0)); else res(out);
  }
  requestAnimationFrame(() => setTimeout(f, 0));
})'''


async def record(base: str, query: str, size: tuple[int, int], secs: int) -> list:
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        b = await p.chromium.launch(channel='msedge', headless=False)
        ctx = await b.new_context(viewport={'width': 1280, 'height': 800})
        pg = await ctx.new_page()
        await pg.goto(f'{base}/class?{query}')
        await pg.wait_for_selector('.track > .row:not(.probe)', state='attached')
        await pg.mouse.click(600, 300)  # 拿焦点：P 键是用户手势
        async with ctx.expect_page(timeout=5000) as info:
            await pg.keyboard.press('p')
        pip = await info.value
        await pip.set_viewport_size({'width': size[0], 'height': size[1]})
        await pip.wait_for_timeout(2500)
        frames = await pip.evaluate(REC, secs)
        await b.close()
        return frames


def analyse(frames: list, px: float, scale: float) -> dict:
    def frame(rows: list) -> dict:
        cur, dup = {}, set()
        for k, _en, zh, sc, kind in (r[:5] for r in rows):
            if k in cur:
                dup.add(k)
            cur[k] = (zh, sc, kind)  # 中文那行是眼睛看的那行
        for k in dup:
            cur.pop(k)
        return cur

    F = [(t, frame(r)) for t, r in frames]
    t0 = F[0][0] if F else 0

    def rel(i: int, k: str) -> float | None:
        if i < 1 or i >= len(F):
            return None
        a, b = F[i - 1][1], F[i][1]
        if k not in a or k not in b:
            return None
        col = statistics.median(b[x][0] - a[x][0] for x in b if x in a)
        return b[k][0] - a[k][0] - col

    jumps, glides, snaps = [], [], []
    for i in range(1, len(F)):
        a, b = F[i - 1][1], F[i][1]
        for k in b:
            r = rel(i, k)
            if r is None:
                continue
            tag = (F[i][0] - t0, k[:16], a[k][2] + '>' + b[k][2])
            if abs(b[k][1] - a[k][1]) > scale:
                snaps.append(tag + (round(a[k][1], 3), round(b[k][1], 3)))
            if abs(r) > px:
                near = [x for x in (rel(i - 1, k), rel(i + 1, k)) if x is not None]
                (glides if any(x * r > 0 and abs(x) > 2 for x in near) else jumps).append(tag + (round(r),))
    return {'secs': round((F[-1][0] - t0) / 1000) if F else 0, 'jumps': jumps, 'glides': glides, 'snaps': snaps}


def main() -> int:
    ap = argparse.ArgumentParser(description='小窗逐帧：真跳 / 缩放一帧跳完')
    ap.add_argument('base', nargs='?', default='http://localhost:5411')
    ap.add_argument('--query', default='demo=1&lag=900')
    ap.add_argument('--size', default='480x320')
    ap.add_argument('--secs', type=int, default=180)
    ap.add_argument('--json', help='分析这份录好的帧，不开浏览器')
    ap.add_argument('--save', help='录完把帧存到这里')
    ap.add_argument('--px', type=float, default=20)
    ap.add_argument('--scale', type=float, default=0.08)
    ap.add_argument('--max-jumps', type=int, default=0)
    ap.add_argument('--max-snaps', type=int, default=0)
    o = ap.parse_args()
    if o.json:
        frames = json.load(open(o.json))
    else:
        w, h = (int(x) for x in o.size.split('x'))
        frames = asyncio.run(record(o.base, o.query, (w, h), o.secs))
        if o.save:
            json.dump(frames, open(o.save, 'w'))
    r = analyse(frames, o.px, o.scale)
    print(f"{r['secs']} s · 真跳 {len(r['jumps'])} · 缩放一帧跳完 {len(r['snaps'])} · 快滑帧 {len(r['glides'])}（不算跳）")
    for x in r['jumps'][:8] + r['snaps'][:5]:
        print('   ', x)
    return 0 if len(r['jumps']) <= o.max_jumps and len(r['snaps']) <= o.max_snaps else 1


if __name__ == '__main__':
    sys.exit(main())
