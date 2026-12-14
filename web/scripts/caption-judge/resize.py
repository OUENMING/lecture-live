# 判据：只改视口高度（track 宽度不变）时，定稿版的底部留白马上重算（≤100 ms）（2026-12-14）。
# 原来 ResizeObserver 只看 .track：按 F 全屏 / 拖窗口高度 / 手机地址栏收起时留白不动，当前句偏离 0.8 高，等下一句字幕才归位。
# 还查：ResizeObserver 回调不连环触发（改的是 .col 的 padding，不会改 .viewport 的尺寸）。
# 用法：先起 dev server，python3 scripts/caption-judge/resize.py http://localhost:5411   （退出码 0 = 过）
import asyncio, sys
from playwright.async_api import async_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:5411'
# 页面脚本跑之前包一层 ResizeObserver：数回调次数
COUNT = '''(() => { const RO = window.ResizeObserver; window.__ro = 0;
  window.ResizeObserver = class extends RO { constructor(cb) { super((...a) => { window.__ro++; cb(...a); }); } }; })()'''
# restPad 的同一条公式：max(8, 视口高 × 0.2 − 预留槽 / 2 − 当前句眼睛那行超出预留的部分)
STATE = '''() => { const vp = document.querySelector('.viewport'), col = document.querySelector('.col'), pr = document.querySelector('.probe');
  const cur = [...document.querySelectorAll('.track > .row:not(.probe)')].at(-1);
  const over = Math.max(0, cur.querySelector('.zh').offsetHeight - pr.querySelector('.zh').offsetHeight);
  return { pad: parseFloat(col.style.paddingBottom || '0'), expect: Math.round(Math.max(8, vp.clientHeight * 0.2 - pr.offsetHeight / 2 - over)), ro: window.__ro }; }'''


async def main() -> int:
    async with async_playwright() as p:
        b = await p.chromium.launch(channel='msedge', headless=True)
        pg = await b.new_page(viewport={'width': 1280, 'height': 800})
        await pg.add_init_script(COUNT)
        await pg.clock.install()  # 假时钟：先照常走，下面停住
        await pg.goto(f'{BASE}/class?demo=1')
        await pg.wait_for_selector('.track > .row:not(.probe)', state='attached')
        await pg.clock.run_for(5000)
        # 停住：示例回放不再出字，只剩 resize 这一个触发源
        await pg.clock.pause_at(await pg.evaluate('Date.now() + 10'))
        await pg.wait_for_timeout(1000)
        still = await pg.evaluate("document.querySelector('.track').textContent")
        a = await pg.evaluate(STATE)
        await pg.set_viewport_size({'width': 1280, 'height': 500})
        # 时钟冻着 rAF / setTimeout 都不走，只能按真时间等：100 ms ≈ 6 帧（ResizeObserver 在下一帧渲染时派发）
        await pg.wait_for_timeout(100)
        c = await pg.evaluate(STATE)
        await pg.wait_for_timeout(1500)
        d = await pg.evaluate(STATE)
        if await pg.evaluate("document.querySelector('.track').textContent") != still:
            print('作废：冻结期间字幕还在变'); return 2
        await b.close()
    print(f'800 高：留白 {a["pad"]} 应为 {a["expect"]}；改成 500 高后 100 ms：{c["pad"]} 应为 {c["expect"]}；ResizeObserver 回调 +{d["ro"] - a["ro"]} 次')
    ok = abs(a['pad'] - a['expect']) <= 1 and abs(c['pad'] - c['expect']) <= 1 and d['ro'] - a['ro'] <= 2
    print('过' if ok else '不过')
    return 0 if ok else 1


sys.exit(asyncio.run(main()))
