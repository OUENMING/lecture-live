"""判据：一句英文（定稿 / 上一句 / 草稿）一旦上过屏，在它的定稿上屏之前不该从屏上消失。逐帧（绘制后）查。"""
import asyncio, sys
from playwright.async_api import async_playwright
JS = '''() => new Promise(res => {
  // 「消失又回来」：一句（按英文前 14 个字认）上过屏、从屏上没了、隔几帧又出现 = 清空再打出来
  const gone = new Map(); let prev = new Set(); let back = 0, frames = 0; const ex = [];
  const key = s => s.trim().toLowerCase().replace(/[^a-z0-9 ]/g, '').slice(0, 14);
  const snap = () => {
    frames++;
    const now = new Set([...document.querySelectorAll('.track > .row .en')].map(e => key(e.textContent)).filter(k => k.length >= 10));
    for (const k of prev) if (!now.has(k)) gone.set(k, frames);
    for (const k of now) if (gone.has(k)) { if (frames - gone.get(k) > 1) { back++; if (ex.length < 6) ex.push(k + ' 消失 ' + (frames - gone.get(k)) + ' 帧'); } gone.delete(k); }
    prev = now;
    requestAnimationFrame(() => setTimeout(snap, 0));
  };
  snap(); setTimeout(() => res({frames, back, ex}), 40000);
})'''
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(channel='msedge', headless=True)
        pg = await b.new_page(viewport={'width': 900, 'height': 700})
        await pg.goto(sys.argv[1]); await pg.wait_for_timeout(2000)
        print(await pg.evaluate(JS)); await b.close()
asyncio.run(main())
