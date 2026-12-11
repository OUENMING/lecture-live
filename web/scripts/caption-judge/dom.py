import asyncio, sys, json
from playwright.async_api import async_playwright
URL = sys.argv[1]
JS = '''() => new Promise(res => {
  const ev = []; let prev = new Map(); let f = 0;
  const tick = () => {
    f++;
    const track = document.querySelector('.track');
    const m = track ? new DOMMatrixReadOnly(getComputedStyle(track).transform).m42 : 0;
    const cur = new Map();
    for (const el of document.querySelectorAll('.row[data-id]')) cur.set(el.dataset.id, el.getBoundingClientRect().top);
    let worst = 0, wid = null;
    for (const [id, t] of cur) if (prev.has(id)) { const d = t - prev.get(id); if (Math.abs(d) > Math.abs(worst)) { worst = d; wid = id; } }
    const draft = document.querySelector('.row.draft');
    if (Math.abs(worst) > 12) ev.push({f, t: Math.round(performance.now()), d: Math.round(worst), m: Math.round(m), rows: cur.size, draft: !!draft, last: [...cur.keys()].at(-1), lastPending: document.querySelector('.row[data-id]:last-of-type')?.className.includes('pending')});
    prev = cur; requestAnimationFrame(() => setTimeout(tick, 0));
  };
  requestAnimationFrame(() => setTimeout(tick, 0));
  setTimeout(() => res(ev), 40000);
})'''
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(channel='msedge', headless=True)
        pg = await b.new_page(viewport={'width': 900, 'height': 700})
        await pg.goto(URL); await pg.wait_for_timeout(3000)
        ev = await pg.evaluate(JS)
        for e in ev: print(e)
        await b.close()
asyncio.run(main())
