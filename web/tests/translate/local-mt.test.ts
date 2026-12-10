// lib/translate/local-mt：浏览器 Translator API 的包装（注入假 API）。
// 判据：没 API → unsupported 且 translate 回 null；downloadable 时 translate 不偷偷 create（要用户点）；
// enable 在同一个调用里同步发起 create（用户激活不能被 await 吃掉）；就绪后串行、超时 / 抛错回 null 不抛。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createLocalMt, type TranslatorApi } from '../../src/lib/translate/local-mt.ts';

function api(avail: string, impl: (t: string) => Promise<string> = async (t) => `zh(${t})`) {
	const log: string[] = [];
	let a = avail;
	const x: TranslatorApi = {
		availability: async () => a,
		create: (o) => {
			log.push('create');
			a = 'available';
			return Promise.resolve({ translate: (t: string) => (log.push(`tr:${t}`), impl(t)) });
		}
	};
	return { x, log };
}

test('没有 API：unsupported，translate 回 null', async () => {
	const m = createLocalMt({ api: null });
	assert.equal(await m.probe(), 'unsupported');
	assert.equal(await m.translate('Hi.'), null);
});

test('downloadable：translate 不 create；enable 同步发起 create，之后能译', async () => {
	const { x, log } = api('downloadable');
	const m = createLocalMt({ api: x });
	assert.equal(await m.probe(), 'downloadable');
	assert.equal(await m.translate('Hi.'), null);
	assert.deepEqual(log, [], '没有用户点击不许下载');
	const p = m.enable();
	assert.deepEqual(log, ['create'], 'create 必须在 enable 的同一个同步调用里发出');
	assert.equal(await p, true);
	assert.equal(await m.probe(), 'ready');
	assert.equal(await m.translate(' Hi. '), 'zh(Hi.)');
});

test('已下好（available）：不用点，第一次 translate 自己建', async () => {
	const { x, log } = api('available');
	const m = createLocalMt({ api: x });
	assert.equal(await m.translate('A.'), 'zh(A.)');
	assert.deepEqual(log, ['create', 'tr:A.']);
});

test('串行：两句同时来也一句接一句；抛错 / 空结果回 null 不卡后面', async () => {
	const order: string[] = [];
	const { x } = api('available', async (t) => {
		order.push(`start ${t}`);
		await new Promise((r) => setTimeout(r, 5));
		order.push(`end ${t}`);
		if (t === 'bad') throw new Error('boom');
		return t === 'empty' ? '  ' : `zh(${t})`;
	});
	const m = createLocalMt({ api: x });
	const r = await Promise.all([m.translate('a'), m.translate('bad'), m.translate('empty'), m.translate('b')]);
	assert.deepEqual(r, ['zh(a)', null, null, 'zh(b)']);
	assert.deepEqual(order.slice(0, 4), ['start a', 'end a', 'start bad', 'end bad']);
});

test('create 卡住：到上限回 false、链不堵；晚到的实例被销毁', async (t) => {
	t.mock.timers.enable({ apis: ['setTimeout'] });
	const { MT_CREATE_TIMEOUT_MS } = await import('../../src/lib/translate/local-mt.ts');
	let resolveCreate!: (v: { translate(s: string): Promise<string>; destroy(): void }) => void;
	let destroyed = 0;
	const x: TranslatorApi = {
		availability: async () => 'downloadable',
		create: () => new Promise((r) => (resolveCreate = r))
	};
	const m = createLocalMt({ api: x });
	const p = m.enable();
	await Promise.resolve();
	t.mock.timers.tick(MT_CREATE_TIMEOUT_MS);
	assert.equal(await p, false, '下载卡住到上限 → false（界面能出「没装上」）');
	resolveCreate({ translate: async () => 'x', destroy: () => void destroyed++ });
	await new Promise((r) => setImmediate(r));
	assert.equal(destroyed, 1, '晚到的实例销毁掉，不留着');
	assert.equal(await m.probe(), 'downloadable', '没有复活成 ready');
});

test('dispose 之后 create 才建好：不复活、实例销毁', async () => {
	let resolveCreate!: (v: { translate(s: string): Promise<string>; destroy(): void }) => void;
	let destroyed = 0;
	const x: TranslatorApi = { availability: async () => 'downloadable', create: () => new Promise((r) => (resolveCreate = r)) };
	const m = createLocalMt({ api: x });
	const p = m.enable();
	m.dispose();
	resolveCreate({ translate: async () => 'x', destroy: () => void destroyed++ });
	assert.equal(await p, false);
	assert.equal(destroyed, 1);
	assert.equal(await m.translate('a'), null);
});

test('单句超时：卡住的实例销毁，下一句换新实例、不再白等', async (t) => {
	t.mock.timers.enable({ apis: ['setTimeout'] });
	const { MT_TIMEOUT_MS } = await import('../../src/lib/translate/local-mt.ts');
	let made = 0;
	let destroyed = 0;
	const x: TranslatorApi = {
		availability: async () => 'available',
		create: async () => {
			made += 1;
			const n = made;
			return { translate: (s: string) => (n === 1 ? new Promise<string>(() => {}) : Promise.resolve(`zh(${s})`)), destroy: () => void destroyed++ };
		}
	};
	const m = createLocalMt({ api: x });
	const p1 = m.translate('a');
	for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r));
	t.mock.timers.tick(MT_TIMEOUT_MS);
	assert.equal(await p1, null);
	assert.equal(destroyed, 1, '卡住的那份销毁');
	t.mock.timers.reset();
	assert.equal(await m.translate('b'), 'zh(b)', '下一句重建后马上能译');
	assert.equal(made, 2);
});
