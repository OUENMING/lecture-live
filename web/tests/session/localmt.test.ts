// LiveSession 的本机机翻兜底（假核心 / 假翻译器 / 假 LocalMt，不碰网络、不碰浏览器 API）。
// 判据：云端定稿放弃（failed 且没中文）→ 用本机机翻补、标 mt、遥测一条；语言包没下 → 不补、状态 offer，
// 点了 enableMt → 补回之前失败的句子；成功的句子不受影响；Soniox 中文模式直接用那份占位。
import './runes.ts';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LiveSession, type TranslationHooks } from '../../src/lib/session/live.svelte.ts';
import type { AsrClient } from '../../src/lib/asr/index.ts';
import type { Core } from '../../src/lib/core/index.ts';
import type { ViewState, Row } from '../../src/lib/state/viewstate.ts';
import type { Translator } from '../../src/lib/translate/translator.ts';
import type { LocalMt, MtState } from '../../src/lib/translate/local-mt.ts';

const tick = () => new Promise<void>((r) => setTimeout(r, 0));

function fakeMt(state: MtState) {
	let st = state;
	const seen: string[] = [];
	const mt: LocalMt = {
		probe: async () => st,
		enable: async () => ((st = 'ready'), true),
		translate: async (en) => (st === 'ready' ? (seen.push(en), `机:${en}`) : null),
		dispose: () => {}
	};
	return { mt, seen };
}

async function setup(mt: LocalMt | undefined, sonioxZh = false) {
	let onView: ((vs: ViewState) => void) | null = null;
	let rev = 0;
	const core: Core = { ready: async () => {}, feed: () => {}, tick: () => {}, flush: () => {}, dispose: () => {}, onView: (cb) => void (onView = cb) };
	const push = (rows: Row[]) => onView?.({ rev: ++rev, rows, status: {}, course: '', elapsed_s: 0 });
	const asr: AsrClient = { send: () => {}, onMessage: () => {}, close: () => {}, get state() { return 'open' as const; } };
	let hooks!: TranslationHooks;
	const fakeTr = { context: [], final: async () => {}, noteFinal: async () => {}, draft: () => {}, speculate: () => {}, close: () => {} };
	const events: unknown[] = [];
	const s = new LiveSession({
		audio: { start: async () => {}, stop: () => {}, level: 0 },
		core,
		asr,
		getKey: async () => 'k',
		sonioxZh,
		localMt: mt,
		onMt: (ev) => void events.push(ev),
		makeTranslator: (h) => ((hooks = h), fakeTr as unknown as Translator)
	});
	await s.start();
	const row = (seg: number, en: string, zhDraft?: string): Row => ({
		id: `s${seg}`, kind: 'final', en, zh: '', zh_state: 'none', seg, t_s: seg, terms: [], ...(zhDraft ? { zhDraft } : {})
	});
	const fail = (seg: number, en: string) => hooks.onFinal({ seg, en, zh: '', done: true, failed: true });
	const ok = (seg: number, en: string, zh: string) => hooks.onFinal({ seg, en, zh, done: true, failed: false });
	return { s, push, row, fail, ok, events };
}

test('语言包已就绪：失败句补机翻、标 mt、记一条遥测；成功句不动', async () => {
	const { mt, seen } = fakeMt('ready');
	const { s, push, row, fail, ok, events } = await setup(mt);
	push([row(1, 'Hello class.'), row(2, 'Prices fall.')]);
	ok(1, 'Hello class.', '同学们好。');
	fail(2, 'Prices fall.');
	await tick();
	assert.equal(s.rows[0].zh, '同学们好。');
	assert.equal(s.rows[0].mt, undefined, '云端译好的句子不标机翻');
	assert.equal(s.rows[1].zh, '机:Prices fall.');
	assert.equal(s.rows[1].mt, true);
	assert.equal(s.mtState, 'on');
	assert.deepEqual(seen, ['Prices fall.'], '只译失败的那句');
	assert.deepEqual(events, [{ reason: 'failed', src: 'browser' }], '遥测只带原因和来源，不带正文');
});

test('语言包没下：不补、出 offer；点了启用 → 补回之前失败的句子', async () => {
	const { mt } = fakeMt('downloadable');
	const { s, push, row, fail, events } = await setup(mt);
	push([row(1, 'One.'), row(2, 'Two.')]);
	fail(1, 'One.');
	fail(2, 'Two.');
	await tick();
	assert.equal(s.rows[0].zh, '', '没下好不能偷偷下（要用户点）');
	assert.equal(s.mtState, 'offer');
	assert.equal(await s.enableMt(), true);
	await tick();
	assert.deepEqual(s.rows.map((r) => r.zh), ['机:One.', '机:Two.']);
	assert.deepEqual(events, [{ reason: 'backfill', src: 'browser' }, { reason: 'backfill', src: 'browser' }]);
});

test('浏览器没有这个 API / 没给 LocalMt：照旧显示英文，状态不变', async () => {
	for (const m of [fakeMt('unsupported').mt, undefined]) {
		const { s, push, row, fail } = await setup(m);
		push([row(1, 'One.')]);
		fail(1, 'One.');
		await tick();
		assert.equal(s.rows[0].zh, '');
		assert.notEqual(s.mtState, 'offer'); // 垫片里没赋过值的 $state 是包装对象：只比「没被置成 offer / on」
		assert.notEqual(s.mtState, 'on');
	}
});

test('Soniox 中文模式：失败句直接用这句的 Soniox 中文，不调本机模型', async () => {
	const { mt, seen } = fakeMt('ready');
	const { s, push, row, fail, events } = await setup(mt, true);
	push([row(1, 'Prices fall.', '价格下降。')]);
	fail(1, 'Prices fall.');
	await tick();
	assert.equal(s.rows[0].zh, '价格下降。');
	assert.equal(s.rows[0].mt, true);
	assert.deepEqual(seen, []);
	assert.deepEqual(events, [{ reason: 'failed', src: 'soniox' }]);
});

test('点「不用」：之后失败句不再去试本机翻译', async () => {
	const { mt, seen } = fakeMt('ready');
	const { s, push, row, fail } = await setup(mt);
	s.declineMt();
	push([row(1, 'One.')]);
	fail(1, 'One.');
	await tick();
	assert.equal(s.rows[0].zh, '');
	assert.deepEqual(seen, [], '拒绝过就不再调');
	assert.equal(s.mtState, 'off');
});

test('点了「用」却没装上：状态 failed（界面要明说），之后不再试；下载途中点「先看英文」不被覆盖', async () => {
	const seen: string[] = [];
	const bad: LocalMt = { probe: async () => 'downloadable', enable: async () => false, translate: async (en) => (seen.push(en), null), dispose: () => {} };
	const a = await setup(bad);
	assert.equal(await a.s.enableMt(), false);
	assert.equal(a.s.mtState, 'failed');
	a.push([a.row(1, 'One.')]);
	a.fail(1, 'One.');
	await tick();
	assert.deepEqual(seen, [], 'failed 之后不再试');

	let finish!: (ok: boolean) => void;
	const slow: LocalMt = { probe: async () => 'downloadable', enable: () => new Promise((r) => (finish = r)), translate: async () => null, dispose: () => {} };
	const b = await setup(slow);
	const p = b.s.enableMt();
	assert.equal(b.s.mtState, 'downloading');
	b.s.declineMt();
	finish(true);
	await p;
	assert.equal(b.s.mtState, 'off', '用户已经选了先看英文');
});

test('下课：本机翻译实例被销毁', async () => {
	let disposed = 0;
	const { mt } = fakeMt('ready');
	const { s } = await setup({ ...mt, dispose: () => void disposed++ });
	await s.end();
	assert.equal(disposed, 1);
});
