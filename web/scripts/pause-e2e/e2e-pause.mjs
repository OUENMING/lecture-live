// 暂停 / 继续 真链路：wav 当麦克风 → 上课 → 暂停 → 等 → 继续 → 下课。只用 test key（不打印）。
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
const [, , wav, base = 'http://localhost:5393', runS = '45', pauseS = '30', afterS = '45'] = process.argv;
const key = fs.readFileSync(path.join(os.homedir(), '.classlive', 'test-key'), 'utf8').trim();
const install = fs.readFileSync(path.join(os.homedir(), '.classlive', 'install-id'), 'utf8').trim();
const req = createRequire('/opt/homebrew/lib/node_modules/@mermaid-js/mermaid-cli/');
const puppeteer = req('puppeteer');
const browser = await puppeteer.launch({ headless: true, args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-audio-capture=${wav}`, '--autoplay-policy=no-user-gesture-required', '--no-sandbox', '--disable-features=AudioServiceSandbox,AudioServiceOutOfProcess'] });
const page = await browser.newPage();
const logs = [];
page.on('console', (m) => logs.push(`[${m.type()}] ${m.text()}`));
page.on('pageerror', (e) => logs.push(`[pageerror] ${e.message}`));
// 旁听 WebSocket：开 / 关（code）/ 发了多少音频帧 / 发没发 finalize / 收没收 <fin>
await page.evaluateOnNewDocument(() => {
	const W = window.WebSocket;
	window.__ws = [];
	window.WebSocket = function (url, prot) {
		const ws = new W(url, prot);
		const rec = { url: String(url).slice(0, 40), opened: 0, closed: null, bin: 0, finalize: 0, fin: 0, binAt: [] };
		window.__ws.push(rec);
		ws.addEventListener('open', () => (rec.opened = Date.now()));
		ws.addEventListener('close', (e) => (rec.closed = { code: e.code, at: Date.now() }));
		ws.addEventListener('message', (e) => { const t = typeof e.data === 'string' ? e.data : '[bin]'; if (rec.fzAt && !rec.afterFz) rec.afterFz = []; if (rec.afterFz && rec.afterFz.length < 6) rec.afterFz.push((Date.now() - rec.fzAt) + 'ms ' + t.slice(0, 160)); if (t.includes('<fin>')) rec.fin++; });
		const send = ws.send.bind(ws);
		ws.send = (d) => { if (typeof d === 'string') { if (d.includes('finalize')) { rec.finalize++; rec.fzAt = Date.now(); } } else { rec.bin++; rec.lastBin = Date.now(); } return send(d); };
		ws.close = ((c) => (code) => { rec.closeCall = code ?? 1000; rec.closeAt = Date.now(); return c(code); })(ws.close.bind(ws));
		return ws;
	};
	window.WebSocket.prototype = W.prototype;
	Object.assign(window.WebSocket, { CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 });
});
await page.goto(base + '/', { waitUntil: 'networkidle0' });
await page.evaluate((k, inst) => { localStorage.setItem('cl.pass', k); if (/^[0-9a-f]{32}$/.test(inst)) localStorage.setItem('cl.install', inst); }, key, install);
await page.goto(`${base}/class?course=E2E-PAUSE`, { waitUntil: 'domcontentloaded' });
const snap = () => page.evaluate(() => {
	const s = globalThis.__clLive?.session;
	const tracks = globalThis.__clLive?.audio?.stream?.getAudioTracks?.() ?? [];
	return { status: s?.status, paused: s?.paused, rows: s?.rows?.length ?? 0, lastT: s?.rows?.at(-1)?.t ?? null, lastEn: (s?.rows?.at(-1)?.en ?? '').slice(0, 50), draft: (s?.draftEn ?? '').slice(0, 30), mic: tracks.map((t) => t.readyState).join(','), clock: document.querySelector('.clock')?.textContent, btn: document.querySelector('button.pause')?.getAttribute('aria-label'), ws: (window.__ws || []).map((w) => ({ ...w, binAt: undefined, afterFz: w.afterFz })) };
});
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (tag, s) => console.log(tag, JSON.stringify({ ...s, ws: s.ws.map((w) => `${w.url.slice(6, 20)} open=${!!w.opened} closed=${w.closed?.code ?? '-'} call=${w.closeCall ?? '-'} bin=${w.bin} fz=${w.finalize} fin=${w.fin}`) }));
const until = async (f, ms) => { const t = Date.now(); while (Date.now() - t < ms) { if (await f()) return true; await sleep(500); } return false; };
await until(async () => (await snap()).status === 'listening', 30000);
for (let i = 0; i < Number(runS); i += 15) { await sleep(15000); log(`run+${i + 15}s`, await snap()); }
const before = await snap();
await page.evaluate(() => document.querySelector('button.pause')?.click());
await sleep(200);
log('pause-click', await snap());
await until(async () => (await snap()).btn === '继续', 8000);
const p0 = await snap();
log('paused', p0);
await sleep(Number(pauseS) * 1000);
const p1 = await snap();
log(`paused+${pauseS}s`, p1);
const binDuring = p1.ws.reduce((n, w) => n + w.bin, 0) - p0.ws.reduce((n, w) => n + w.bin, 0);
await page.evaluate(() => document.querySelector('button.pause')?.click());
await until(async () => (await snap()).status === 'listening', 20000);
log('resumed', await snap());
for (let i = 0; i < Number(afterS); i += 15) { await sleep(15000); log(`after+${i + 15}s`, await snap()); }
const end = await snap();
const verdict = {
	pausedStatus: p0.status === 'paused',
	micEndedWhilePaused: p0.mic === '' || /ended/.test(p0.mic),
	oldStreamFinalized: p0.ws[0]?.finalize === 1,
	finReceived: p0.ws[0]?.fin >= 1,
	oldClosed1000: p0.ws[0]?.closeCall === 1000,
	noAudioWhilePaused: binDuring === 0,
	noNewRowsWhilePaused: p1.rows === p0.rows,
	clockFrozen: p0.clock === p1.clock,
	newStreamOpened: end.ws.length >= 2 && !!end.ws.at(-1).opened,
	rowsGrewAfterResume: end.rows > p1.rows,
	timeContinuous: end.lastT !== null && p1.lastT !== null && end.lastT > p1.lastT && end.lastT - p1.lastT < Number(afterS) + 20,
};
console.log('FZ', JSON.stringify(p0.ws.map((w) => ({ fz2close: w.closeAt && w.fzAt ? w.closeAt - w.fzAt : null, afterFz: w.afterFz })), null, 1));
console.log('VERDICT', JSON.stringify(verdict, null, 1));
fs.writeFileSync(path.join(os.tmpdir(), 'pause-e2e-console.log'), logs.join('\n').replaceAll(key, '<KEY>'));
// 下课（点两次：第二次是弹窗里的「下课」/不要笔记 由页面决定）
await page.click('button.end').catch(() => {});
await sleep(800);
const dlg = await page.$$eval('button', (bs) => bs.map((b) => b.textContent.trim()));
console.log('buttons', dlg.join(' | ').slice(0, 200));
await browser.close();
