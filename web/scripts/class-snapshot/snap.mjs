// 结构 + 计算样式快照：重构前后对比 /class、/after 页各状态，判「长得一模一样」
import fs from 'node:fs';
import { createRequire } from 'node:module';
const req = createRequire('/opt/homebrew/lib/node_modules/@mermaid-js/mermaid-cli/');
const puppeteer = req('puppeteer');
const [base, out, only] = process.argv.slice(2); // only：逗号分隔的用例名前缀，只拍这几个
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
  { name: 'demo-more', url: '/class?demo=1', demo: true, act: async (p) => { await p.click('[aria-label="更多"]'); await new Promise((r) => setTimeout(r, 600)); } },
  { name: 'demo-more-light', url: '/class?demo=1', demo: true, act: async (p) => { await p.click('[aria-label="更多"]'); await new Promise((r) => setTimeout(r, 600)); await p.click('[aria-label^="现在是深色"]'); await new Promise((r) => setTimeout(r, 600)); } },
  { name: 'demo-marks', url: '/class?demo=1', demo: true, act: async (p) => { await clickText(p, '没听懂'); } },
  { name: 'demo-norail', url: '/class?demo=1', demo: true, act: async (p) => { await p.keyboard.press('s'); } },
  { name: 'demo-zh', url: '/class?demo=1', demo: true, act: async (p) => { await clickText(p, '中文'); } },
  { name: 'demo-narrow', url: '/class?demo=1', demo: true, w: 700 },
  // 分段控件的键盘：左右键换选中 + 焦点跟着走（焦点在哪一格进快照：tabindex 0/-1）
  { name: 'demo-segkey', url: '/class?demo=1', demo: true, act: async (p) => { await p.focus('[role=radio][aria-checked=true]'); await p.keyboard.press('ArrowLeft'); await new Promise((r) => setTimeout(r, 400)); } },
  { name: 'demo-railkey', url: '/class?demo=1', demo: true, act: async (p) => { await p.focus('[role=tab][aria-selected=true]'); await p.keyboard.press('ArrowRight'); await new Promise((r) => setTimeout(r, 400)); } },
  // 课后页：只在服务器上的那节（本机库是空的）→ 走 /v1/web/session/* 那几条（下面拦截伪造）
  { name: 'after-note', url: '/after?session=s_0123456789ab' },
  { name: 'after-lines', url: '/after?session=s_0123456789ab', act: async (p) => { await clickText(p, '字幕'); } },
  { name: 'after-keys', url: '/after?session=s_0123456789ab', act: async (p) => { await p.focus('[role=tab][aria-selected=true]'); await p.keyboard.press('ArrowRight'); await new Promise((r) => setTimeout(r, 400)); } },
  { name: 'after-light', url: '/after?session=s_0123456789ab', act: async (p) => { await p.click('[aria-label="换成亮色"]'); await new Promise((r) => setTimeout(r, 600)); } },
  { name: 'after-narrow', url: '/after?session=s_0123456789ab', w: 420 },
];
const SESS = { session_id: 's_0123456789ab', course: 'ECON', created_at: '2026-12-11T09:00:00Z', ended_at: '2026-12-11T09:50:00Z', note: { state: 'done', expires_at: null } };
const LINES = { lines: [ { seq: 1, en: 'Demand curves slope downward.', zh: '需求曲线向下倾斜。', t_ms: 1000 }, { seq: 2, en: 'Supply curves slope upward.', zh: '供给曲线向上倾斜。', t_ms: 6000 } ] };
const NOTE = '<!doctype html><html><body><h1>ECON</h1><p>供给和需求。</p></body></html>';
async function clickText(p, t) {
  const ok = await p.evaluate((t) => { const b = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === t || x.textContent.trim().startsWith(t)); if (b) { b.click(); return true; } return false; }, t);
  if (!ok) throw new Error('no button ' + t);
  await new Promise((r) => setTimeout(r, 600));
}
const browser = await puppeteer.launch({ headless: true });
const res = {};
for (const c of CASES.filter((c) => !only || only.split(',').some((o) => c.name.startsWith(o)))) {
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
    if (u.includes('/v1/web/session/s_0123456789ab/lines')) return json(LINES);
    if (u.includes('/v1/web/session/s_0123456789ab/note')) return r.respond({ status: 200, contentType: 'text/html', headers: { 'access-control-allow-origin': '*' }, body: NOTE });
    if (/\/v1\/web\/session\/s_0123456789ab(\?|$)/.test(u)) return json(SESS);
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
    const f = document.activeElement; // 焦点落在哪（键盘用例要看它跟没跟着走）
    if (f && f !== document.body) lines.push('FOCUS ' + f.tagName.toLowerCase() + ' ' + [...f.attributes].filter((x) => /^(role|aria-|id)/.test(x.name)).map((x) => `${x.name}=${x.value}`).join(' ') + ' ' + f.textContent.trim().slice(0, 20));
    return lines.join('\n');
  }, PROPS, !!c.demo);
  await page.screenshot({ path: `${out}-${c.name}.png` });
  await page.close();
}
await browser.close();
fs.writeFileSync(out + '.json', JSON.stringify(res, null, 1));
console.log('ok', Object.keys(res).length);
