# 判据：真开一次 Document PiP 小窗，挂上 PipCaptions，主页面和小窗的控制台 0 个错误（2026-12-14）。
# 起因：Stream 的 final 从 prop 改成 $derived 后声明落在草稿状态机后面，初始化时 TDZ 抛错 ——
# 主页面快照全绿，只有真开小窗才炸（PipCaptions 在另一个 window 里 mount，走的是另一条初始化顺序）。
# 小窗只能由用户手势打开、无头浏览器开不了，所以这里用有头 Edge（会弹出一个窗口，约 20 s 后自己关）。
# 用法：先起 dev server，python3 scripts/caption-judge/pip-console.py http://localhost:5411   （退出码 0 = 过）
import asyncio, sys
from playwright.async_api import async_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:5411'
# 默认（定稿版 → 小窗 compact）和对照版（→ 小窗 classic）各开一次
QUERIES = ['demo=1', 'demo=1&cap=classic']


async def one(b, q: str) -> list[str]:
    ctx = await b.new_context(viewport={'width': 1280, 'height': 800})
    errs: list[str] = []

    def watch(page, who: str) -> None:
        def on_console(m) -> None:
            if m.type == 'error':
                errs.append(f'{who} console: {m.text} @ {m.location.get("url", "")}')

        page.on('console', on_console)
        page.on('pageerror', lambda e: errs.append(f'{who} pageerror: {e}'))

    try:
        pg = await ctx.new_page()
        watch(pg, 'main')
        # 小窗里的 Svelte 代码是主页面那个 JS 环境在跑（PipWindow 往小窗 document 里 render），它抛的错报在 main 上
        # （12-14 红绿：只给 compact 布局抛错 → 报 main pageerror）。小窗自己的错（资源加载等）一建出来就挂上，不等 expect_page 返回
        ctx.on('page', lambda p: p is not pg and watch(p, 'pip'))
        await pg.goto(f'{BASE}/class?{q}')
        await pg.wait_for_selector('.track > .row:not(.probe)', state='attached')
        await pg.mouse.click(600, 300)  # 拿焦点：P 键是用户手势，小窗只认这个
        async with ctx.expect_page(timeout=5000) as info:
            await pg.keyboard.press('p')
        pip = await info.value
        # 小窗里真挂上了字幕（不是空窗）：等到有字的一行
        await pip.wait_for_function(
            "() => [...document.querySelectorAll('.track > .row:not(.probe)')].some(r => r.textContent.trim())", timeout=8000
        )
        # 多跑几句：草稿状态机的计时器、交接、改小窗尺寸都走一遍
        for w, h in [(480, 320), (320, 180)]:
            await pip.set_viewport_size({'width': w, 'height': h})
            await pip.wait_for_timeout(3000)
    finally:  # 中途超时 / 抛错也要关掉这个 context 和它的小窗，下一个 query 不叠着旧窗口跑
        await ctx.close()
    return errs


async def main() -> int:
    async with async_playwright() as p:
        b = await p.chromium.launch(channel='msedge', headless=False)
        bad = 0
        for q in QUERIES:
            try:
                errs = await one(b, q)
            except Exception as e:  # 小窗没开出来 / 没挂上字幕，也算不过
                errs = [f'harness: {type(e).__name__}: {e}']
            print(f'[{q}] errors {len(errs)}')
            for e in errs[:5]:
                print('   ', e[:300])
            bad += len(errs) > 0
        await b.close()
        return 1 if bad else 0


sys.exit(asyncio.run(main()))
