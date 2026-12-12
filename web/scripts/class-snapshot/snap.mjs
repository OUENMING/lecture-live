// 结构 + 计算样式快照：重构前后对比 /class 页各状态，判「长得一模一样」
import fs from 'node:fs';
import { createRequire } from 'node:module';
const req = createRequire('/opt/homebrew/lib/node_modules/@mermaid-js/mermaid-cli/');
const puppeteer = req('puppeteer');
const [base, out] = process.argv.slice(2);
const PROPS = ['display','position','color','background-color','font-size','font-weight','font-family','line-height','padding','margin','border','border-radius','width','height','opacity','transform','gap','box-shadow','visibility','z-index','top','left','right','bottom','backdrop-filter','grid-template-columns','flex-direction','justify-content','align-items','overflow','text-align','cursor','max-width','inset','letter-spacing','transition-duration','animation-name'];
const SUM = { session_id: 's_0123456789ab', updated_at: '2026-12-11T10:00:00Z', final: false,
  chapters: [ { idx: 0, title: 'Supply and demand', start_seq: 1, end_seq: 5, closed: true, summary: '供给和需求如何决定价格。', points: ['需求曲线向下', '供给曲线向上'] },
              { idx: 1, title: 'Elasticity', start_seq: 6, end_seq: 9, closed: false, summary: '弹性衡量对价格的敏感度。', points: [] } ],
  duties: [ { id: 'aaaaaaaaaaa1', type: '作业', title: '第三章习题', quote: 'Problem set three is due next Friday', quote_kind: 'verbatim', date: '2026-12-18', time: '', inferred: true, phrase: 'next Friday', undecided: false },
            { id: 'aaaaaaaaaaa2', type: '考试', title: '期中考试', quote: 'Midterm in week eight', quote_kind: 'paraphrase', date: '', time: '', inferred: false, phrase: '', undecided: true } ] };
const RECAP = { session_id: 's_prev', date: '2026-12-04', recap: { course: 'ECON', points: [ { name: 'Opportunity cost', explain: '放弃的次优选择的价值' }, { name: 'Marginal benefit', explain: '多一单位带来的好处' } ], open: ['为什么需求曲线向下'], duties: [ { type: '作业', title: '读第二章', when: '2026-12-20' } ], stars: [], today: [] } };
const CASES = [
  { name: 'srv-demo', url: '/class?demo=1&srv=s_0123456789ab&course=ECON', demo: true },
  { name: 'srv-duty-open', url: '/class?demo=1&srv=s_0123456789ab&course=ECON', demo: true, act: async (p) => { await clickText(p, '一些事儿'); } },
  { name: 'srv-duty-keep', url: '/class?demo=1&srv=s_0123456789ab&course=ECON', demo: true, act: async (p) => { await clickText(p, '一些事儿'); await clickText(p, '记下'); } },
  { name: 'srv-duty-fail', url: '/class?demo=1&srv=s_0123456789ab&course=ECON', demo: true, failPut: true, act: async (p) => { await clickText(p, '一些事儿'); await clickText(p, '忽略'); } },
  { name: 'srv-duty-narrow', url: '/class?demo=1&srv=s_0123456789ab&course=ECON', demo: true, w: 600, act: async (p) => { await clickText(p, '一些事儿'); } },
  { name: 'srv-listening', url: '/class?state=listening&srv=s_0123456789ab&course=ECON' },
  { name: 'srv-listening-reveal', url: '/class?state=listening&srv=s_0123456789ab&course=ECON', act: async (p) => { await clickText(p, 'Opportunity cost'); } },
  { name: 'srv-listening-narrow', url: '/class?state=listening&srv=s_0123456789ab&course=ECON', w: 600 },
  { name: 'srv-listening-dismiss', url: '/class?state=listening&srv=s_0123456789ab&course=ECON', act: async (p) => { await clickText(p, '收起'); } },
  { name: 'listening', url: '/class?state=listening' },
  { name: 'nomic', url: '/class?state=nomic' },
  { name: 'reconnect', url: '/class?state=reconnect' },
  { name: 'listening-narrow', url: '/class?state=listening', w: 700 },
  { name: 'demo', url: '/class?demo=1', demo: true },
  { name: 'demo-more', url: '/class?demo=1', demo: true, act: async (p) => { await clickText(p, '更多'); } },
  { name: 'demo-more-light', url: '/class?demo=1', demo: true, act: async (p) => { await clickText(p, '更多'); await clickText(p, '深色'); } },
  { name: 'demo-marks', url: '/class?demo=1', demo: true, act: async (p) => { await clickText(p, '没听懂'); } },
  { name: 'demo-norail', url: '/class?demo=1', demo: true, act: async (p) => { await p.keyboard.press('s'); } },
  { name: 'demo-zh', url: '/class?demo=1', demo: true, act: async (p) => { await clickText(p, '中文'); } },
  { name: 'demo-narrow', url: '/class?demo=1', demo: true, w: 700 },
];
async function clickText(p, t) {
  const ok = await p.evaluate((t) => { const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === t || x.textContent.trim().startsWith(t)); if (b) { b.click(); return true; } return false; }, t);
  if (!ok) throw new Error('no button ' + t);
  await new Promise((r) => setTimeout(r, 600));
}
const browser = await puppeteer.launch({ headless: true });
const res = {};
for (const c of CASES) {
  const page = await browser.newPage();
  await page.emulateMediaFeatures([{ name: 'prefers-reduced-motion', value: 'reduce' }]);
  await page.setViewport({ width: c.w ?? 1280, height: 800 });
  await page.evaluateOnNewDocument(() => { try { localStorage.clear(); } catch {} });
  await page.setRequestInterception(true);
  page.on('request', (r) => {
    const u = r.url();
    const json = (o, st = 200) => r.respond({ status: st, contentType: 'application/json', headers: { 'access-control-allow-origin': '*' }, body: JSON.stringify(o) });
    if (u.includes('/v1/web/session/s_0123456789ab/summary')) return json(SUM);
    if (u.includes('/v1/web/session/s_0123456789ab/duties')) return c.failPut ? json({ error: 'x' }, 500) : json({ ok: true });
    if (u.includes('/v1/web/recap')) return json(RECAP);
    if (u.includes('/v1/')) return json({ error: 'blocked' }, 404);
    r.continue();
  });
  await page.goto(base + c.url, { waitUntil: 'networkidle0' });
  await new Promise((r) => setTimeout(r, 1200));
  if (c.act) await c.act(page);
  await page.mouse.move(400, 300);
  await new Promise((r) => setTimeout(r, 400));
  res[c.name] = await page.evaluate((PROPS, demo) => {
    const lines = [];
    const walk = (el, d) => {
      if (el.nodeType !== 1) return;
      const cls = [...el.classList].filter((x) => !/^svelte-/.test(x)).join('.');
      const attrs = [...el.attributes].filter((a) => /^(role|aria-|data-|type|title|hidden|tabindex|id|disabled|lang|href)/.test(a.name)).map((a) => `${a.name}=${a.value}`).join(' ');
      const text = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent.trim()).join('|');
      const cs = getComputedStyle(el);
      const st = PROPS.map((p) => `${p}:${cs.getPropertyValue(p)}`).join(';');
      const inStream = demo && el.closest('.stream, [class*="stream"]') && !el.matches('.stream');
      lines.push(`${'  '.repeat(d)}<${el.tagName.toLowerCase()} ${cls} ${attrs}> ${inStream ? '' : text} {${inStream ? '' : st}}`);
      if (inStream) return;
      for (const ch of el.children) walk(ch, d + 1);
      for (const ps of ['::before', '::after']) { const c2 = getComputedStyle(el, ps); if (c2.content && c2.content !== 'none') lines.push(`${'  '.repeat(d + 1)}${ps} ${c2.content} ${PROPS.map((p) => c2.getPropertyValue(p)).join(';')}`); }
    };
    walk(document.body, 0);
    return lines.join('\n');
  }, PROPS, !!c.demo);
  await page.screenshot({ path: `${out}-${c.name}.png` });
  await page.close();
}
await browser.close();
fs.writeFileSync(out + '.json', JSON.stringify(res, null, 1));
console.log('ok', Object.keys(res).length);
