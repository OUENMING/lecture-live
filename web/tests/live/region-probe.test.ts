// web/tests/live/region-probe.test.ts —— Soniox 选区探测（lib/live/region-probe.ts）的离线自测。
// 钉的判据：决策表与桌面 `region_route.decide` 同口径（默认区没数 / 没别的区 / 差 <80 ms 都不改道）；
//          一个区量一次（按回的 region 去重）；到点没量完 = timeout、不卡住；全失败不缓存；
//          上课页只读新鲜结果，过期 / 没有就不带 region。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
	EDGE_MS, TTL_MS, decide, probeOne, probeSummary, regionChoice, runProbe, startRegionProbe, type ProbeResult, type RegionMeasure
} from '../../src/lib/live/region-probe.ts';

const m = (c: number | null, r: number | null, error = ''): RegionMeasure => ({ connect_ms: c, rtt_ms: r, error });

function mem(): Storage {
	const raw = new Map<string, string>();
	return {
		getItem: (k: string) => raw.get(k) ?? null,
		setItem: (k: string, v: string) => void raw.set(k, v),
		removeItem: (k: string) => void raw.delete(k),
		clear: () => raw.clear(),
		key: () => null,
		get length() {
			return raw.size;
		}
	} as Storage;
}

/** 假 Soniox：`script` 决定开了以后回什么 */
type Script = 'finished' | 'error' | 'silent' | 'close';
function fakeOpen(script: Record<string, Script>, delay: Record<string, number> = {}) {
	const opened: string[] = [];
	const socks: { sent: unknown[] }[] = [];
	const open = (url: string) => {
		opened.push(url);
		const ws = {
			onopen: null as null | (() => void),
			onmessage: null as null | ((e: { data: string }) => void),
			onerror: null as null | (() => void),
			onclose: null as null | (() => void),
			sent: [] as unknown[],
			send(x: unknown) {
				ws.sent.push(x);
				if (x !== '') return;
				const s = script[url];
				if (s === 'finished') setTimeout(() => ws.onmessage?.({ data: '{"tokens":[],"finished":true}' }), 5);
				if (s === 'error') setTimeout(() => ws.onmessage?.({ data: '{"error_type":"unauthenticated"}' }), 5);
				if (s === 'close') setTimeout(() => ws.onclose?.(), 5);
			},
			close() {}
		};
		socks.push(ws);
		setTimeout(() => ws.onopen?.(), delay[url] ?? 5);
		return ws as unknown as WebSocket;
	};
	return { open, opened, socks };
}

test('决策：与桌面 decide 同一张表', () => {
	assert.deepEqual(decide(null, { jp: m(100, 50) }), { selected: '', reason: 'default_missing' });
	assert.deepEqual(decide('us', { us: m(null, 50), jp: m(100, 50) }), { selected: '', reason: 'default_missing' });
	assert.deepEqual(decide('us', { us: m(900, 200) }), { selected: '', reason: 'no_other' });
	assert.deepEqual(decide('us', { us: m(900, 200), jp: m(null, 50, 'timeout') }), { selected: '', reason: 'no_other' });
	assert.deepEqual(decide('us', { us: m(300, 100), jp: m(250, 100 + 30) }), { selected: '', reason: 'close' });
	assert.deepEqual(decide('us', { us: m(900, 200), jp: m(300, 100), eu: m(600, 150) }), { selected: 'jp', reason: 'faster' });
	// 刚好差 EDGE_MS 算快（桌面 `d - bv >= edge`）
	assert.deepEqual(decide('us', { us: m(100 + EDGE_MS, 0), jp: m(100, 0) }), { selected: 'jp', reason: 'faster' });
});

test('量一个区：finished → 建连 + 往返；发的是 config + 两帧静音 + 空帧', async () => {
	const f = fakeOpen({ u: 'finished' });
	const r = await probeOne('u', 'k', 1000, f.open);
	assert.equal(r.error, '');
	assert.ok(typeof r.connect_ms === 'number' && typeof r.rtt_ms === 'number');
	const sent = f.socks[0].sent;
	assert.equal(sent.length, 4);
	assert.equal(JSON.parse(sent[0] as string).model, 'stt-rt-v6');
	assert.equal((sent[1] as Uint8Array).byteLength, 3200);
	assert.equal(sent[3], '');
});

test('量一个区：上游报错 / 被关 / 不回 → 都有 error，不挂住', async () => {
	const f = fakeOpen({ a: 'error', b: 'close', c: 'silent' });
	assert.match((await probeOne('a', 'k', 1000, f.open)).error, /^upstream:/);
	assert.equal((await probeOne('b', 'k', 1000, f.open)).error, 'closed');
	const t0 = Date.now();
	const r = await probeOne('c', 'k', 120, f.open);
	assert.equal(r.error, 'timeout');
	assert.ok(Date.now() - t0 < 1000, '到点就放');
	assert.equal(r.rtt_ms, null);
});

test('四个问题并行：默认 = 不带 region 那次回的区；同区只开一条流', async () => {
	const f = fakeOpen({ 'wss://us': 'finished', 'wss://jp': 'finished', 'wss://eu': 'silent' });
	const asked: string[] = [];
	const getKey = async (r: string) => {
		asked.push(r);
		const reg = r || 'us';
		return { api_key: 'k', ws_url: `wss://${reg}`, region: reg, expires_in_seconds: 60, max_session_s: 15, web_rt_left_s: null };
	};
	const res = await runProbe({ getKey, open: f.open, budgetMs: 300, now: () => 42 });
	assert.deepEqual(asked.sort(), ['', 'eu', 'jp', 'us']);
	assert.equal(res.default, 'us');
	assert.equal(f.opened.filter((u) => u === 'wss://us').length, 1, 'us 只量一次');
	assert.equal(res.regions.eu.error, 'timeout');
	assert.equal(res.at, 42);
});

test('领 key 失败的区不进结果；全失败不缓存（下次进首页再量）', async () => {
	const kv = mem();
	const getKey = async () => {
		throw new Error('403');
	};
	const r = await startRegionProbe({ getKey, open: fakeOpen({}).open, budgetMs: 100, kv, now: () => 1000 });
	assert.ok(r);
	assert.equal(r!.default, null);
	assert.deepEqual(r!.regions, {});
	assert.equal(regionChoice(1000, kv).reason, 'none');
});

test('上课页：只读新鲜结果；过期 / 没有 → 不带 region', async () => {
	const kv = mem();
	const p: ProbeResult = { default: 'us', regions: { us: m(900, 200), jp: m(300, 100) }, at: 1_000_000, ms: 800 };
	kv.setItem('cl.regionProbe', JSON.stringify(p));
	assert.deepEqual(regionChoice(1_000_000 + 60_000, kv), { region: 'jp', reason: 'faster', age_s: 60 });
	assert.deepEqual(regionChoice(1_000_000 + TTL_MS + 1, kv), { region: '', reason: 'stale', age_s: Math.round((TTL_MS + 1) / 1000) });
	assert.equal(regionChoice(0, mem()).reason, 'none');
	kv.setItem('cl.regionProbe', '{坏的');
	assert.equal(regionChoice(1_000_000, kv).reason, 'none');
	// 遥测摘要：各区给总毫秒，量不成的给错误名，不带 key
	kv.setItem('cl.regionProbe', JSON.stringify({ ...p, regions: { ...p.regions, eu: m(null, null, 'timeout') } }));
	const c = regionChoice(1_000_000 + 1000, kv);
	assert.deepEqual(probeSummary(c, kv), { pick: 'jp', reason: 'faster', age_s: 1, def: 'us', ms: { us: 1100, jp: 400, eu: 'timeout' } });
});

test('有新鲜结果就不再量', async () => {
	const kv = mem();
	kv.setItem('cl.regionProbe', JSON.stringify({ default: 'us', regions: { us: m(1, 1) }, at: 5000, ms: 1 }));
	let called = 0;
	const getKey = async () => {
		called++;
		throw new Error('x');
	};
	const r = await startRegionProbe({ getKey, kv, now: () => 5000 + 1000 });
	assert.equal(called, 0);
	assert.equal(r?.at, 5000);
});
