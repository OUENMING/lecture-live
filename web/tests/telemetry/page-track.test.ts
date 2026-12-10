// lib/telemetry/page-track.ts 的判据：页面埋点漏不出课名 / 标题 / 字幕；发送器懒建、出错不抛；
// 事件名表与页面里真发的对得上（删了一处埋点、或埋了表上没有的名字都会红）。
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { PAGE_EVENTS, pageTracker, safeData } from '../../src/lib/telemetry/page-track.ts';
import type { Telemetry } from '../../src/lib/telemetry/index.ts';

test('safeData：数字 / 布尔 / 小写短标识照收；课号、中文、句子、NaN 一律丢', () => {
	const out = safeData({
		n: 3,
		ok: false,
		href: '/library',
		ver: '1.4.0',
		action: 'keep',
		course: 'ECON10790',
		title: '期中考试',
		q: 'price elasticity',
		long: 'a'.repeat(33),
		bad: Number.NaN,
		obj: { x: 1 }
	});
	assert.deepEqual(out, { n: 3, ok: false, href: '/library', ver: '1.4.0', action: 'keep' });
});

function fakeTel() {
	const sent: { type: string; data: Record<string, unknown> | undefined }[] = [];
	let flushes = 0;
	let stops = 0;
	const tel = {
		track(type: string, data?: Record<string, unknown>) {
			sent.push({ type, data });
		},
		flush: async () => void flushes++,
		stop() {
			stops++;
		}
	} as unknown as Telemetry;
	return { tel, sent, counts: () => ({ flushes, stops }) };
}

test('pageTracker：第一次 track 才建发送器；字段先过 safeData；每条都 flush；stop 停掉', () => {
	const f = fakeTel();
	let made = 0;
	const pt = pageTracker(() => (made++, f.tel));
	assert.equal(made, 0, '不记就不建');
	pt.track('duty_decide', { action: 'keep', title: '交作业' });
	pt.track('duty_ics', { ok: true });
	assert.equal(made, 1);
	assert.deepEqual(f.sent, [
		{ type: 'duty_decide', data: { action: 'keep' } },
		{ type: 'duty_ics', data: { ok: true } }
	]);
	assert.equal(f.counts().flushes, 2);
	pt.stop();
	assert.equal(f.counts().stops, 1);
});

test('pageTracker：建发送器出错不往外抛（遥测不挡界面）', () => {
	const pt = pageTracker(() => {
		throw new Error('boom');
	});
	assert.doesNotThrow(() => pt.track('library_view', { sessions: 1 }));
});

const SRC = ['src/routes/library/+page.svelte', 'src/routes/duties/+page.svelte', 'src/lib/ui/WhatsNew.svelte', 'src/lib/ui/ReleaseNotes.svelte']
	.map((f) => readFileSync(new URL(`../../${f}`, import.meta.url), 'utf8'))
	.join('\n');

test('事件名表 = 页面里真发的：表上每个都有地方发，页面里 tel.track 的名字都在表上', () => {
	const used = new Set([...SRC.matchAll(/tel\.track\('([a-z_]+)'/g)].map((m) => m[1]));
	for (const e of PAGE_EVENTS) assert.ok(used.has(e), `${e} 没有地方发`);
	for (const e of used) assert.ok((PAGE_EVENTS as readonly string[]).includes(e), `${e} 不在 PAGE_EVENTS 上`);
});
