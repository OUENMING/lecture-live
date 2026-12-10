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
