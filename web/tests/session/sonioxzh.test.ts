// LiveSession 的「Soniox 中文草稿」实验开关接线（假核心 / 假翻译器，不碰 Python、不碰网络）。
// 判据：开了 → 不再发 DeepSeek 草稿请求；草稿槽显示核心给的 draftZh；封口句的占位 = 这句的 zhDraft，
// 晚到的那块补进占位；DeepSeek 定稿照发、回来后整句替换。没开 → 草稿照旧走 DeepSeek。
import './runes.ts';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LiveSession, type TranslationHooks } from '../../src/lib/session/live.svelte.ts';
import type { AsrClient } from '../../src/lib/asr/index.ts';
import type { Core } from '../../src/lib/core/index.ts';
import type { ViewState, Row } from '../../src/lib/state/viewstate.ts';
import type { Translator } from '../../src/lib/translate/translator.ts';

async function setup(sonioxZh: boolean) {
	let onView: ((vs: ViewState) => void) | null = null;
	let rev = 0;
	const core: Core = { ready: async () => {}, feed: () => {}, tick: () => {}, flush: () => {}, dispose: () => {}, onView: (cb) => void (onView = cb) };
	const push = (rows: Row[], draftZh?: string, extra: Partial<ViewState> = {}) =>
		onView?.({ rev: ++rev, rows, status: {}, course: '', elapsed_s: 0, ...(draftZh ? { draftZh } : {}), ...extra });
	const asr: AsrClient = { send: () => {}, onMessage: () => {}, close: () => {}, get state() { return 'open' as const; } };
	const calls = { draft: 0, final: [] as string[], spec: [] as string[] };
	let hooks!: TranslationHooks;
	const fakeTr = {
		context: [],
		final: async (_seg: number, en: string) => void calls.final.push(en),
		noteFinal: async () => {},
		draft: () => void calls.draft++,
		speculate: (en: string) => void calls.spec.push(en),
		close: () => {}
	};
	const s = new LiveSession({
		audio: { start: async () => {}, stop: () => {}, level: 0 },
		core,
		asr,
		getKey: async () => 'k',
		sonioxZh,
		makeTranslator: (h) => ((hooks = h), fakeTr as unknown as Translator)
	});
	await s.start();
	const row = (seg: number, kind: 'final' | 'draft', en: string, zhDraft?: string): Row => ({
		id: `s${seg}`, kind, en, zh: '', zh_state: 'none', seg, t_s: seg, terms: [], ...(zhDraft ? { zhDraft } : {})
	});
	return { s, push, row, calls, hooks: () => hooks };
}

test('开：草稿不发 DeepSeek，草稿槽跟 Soniox；封口占位 = 这句的 Soniox 中文，晚到块补进去；定稿回来整句换', async () => {
	const { s, push, row, calls, hooks } = await setup(true);
	push([row(1, 'draft', 'Today we talk about many many things in this class')], ' 今天我们');
	assert.equal(calls.draft, 0, '开了 Soniox 中文就不该再发草稿请求');
	assert.equal(s.draftZh, ' 今天我们');
	push([row(1, 'final', 'Today we talk about power.', ' 今天我们'), row(2, 'draft', 'Next')], '');
	assert.equal(s.rows[0].zh, '今天我们', '封口占位 = 核心交给这句的中文');
	assert.deepEqual(calls.final, ['Today we talk about power.'], 'DeepSeek 定稿照发');
	push([row(1, 'final', 'Today we talk about power.', ' 今天我们 讲市场力量。'), row(2, 'draft', 'Next week')], ' 下周');
	assert.equal(s.rows[0].zh, '今天我们 讲市场力量。', '晚到的那块补进占位');
	assert.equal(s.draftZh, ' 下周', '草稿槽是下一句的，不被封口清掉');
	hooks().onFinal({ seg: 1, en: 'Today we talk about power.', zh: '今天我们讲市场力量。', done: true, failed: false } as never);
	assert.equal(s.rows[0].zh, '今天我们讲市场力量。', 'DeepSeek 定稿整句替换');
	assert.equal(s.rows[0].pending, false);
	const lat = s.sampleOf(1);
	assert.ok(lat && typeof lat.sx_ms === 'number', '记下 Soniox 中文相对封口的时刻');
});

test('关：草稿照旧走 DeepSeek、核心的 draftZh 不进草稿槽', async () => {
	const { s, push, row, calls } = await setup(false);
	push([row(1, 'draft', 'Today we talk about many many things in this class')], ' 今天我们');
	assert.equal(calls.draft, 1);
	assert.notEqual(s.draftZh, ' 今天我们'); // 测试的 runes 垫片里没赋过值的 $state 是个包装对象，只比「没被写成 Soniox 的」
});

test('定稿带草稿：开着时 draftOf 给这句屏上的 Soniox 中文（含晚到的那块）；关着时给空串', async () => {
	const on = await setup(true);
	on.push([on.row(1, 'final', 'Today we talk about power.', ' 今天我们'), on.row(2, 'draft', 'Next')], '');
	assert.equal(on.hooks().draftOf(1), '今天我们');
	on.push([on.row(1, 'final', 'Today we talk about power.', ' 今天我们 讲市场力量。'), on.row(2, 'draft', 'Next')], '');
	assert.equal(on.hooks().draftOf(1), '今天我们 讲市场力量。', '请求发出时取最新的占位');
	assert.equal(on.hooks().draftOf(9), '', '没这句 → 空');
	const off = await setup(false);
	off.push([off.row(1, 'draft', 'Today we talk')], ' 今天');
	off.push([off.row(1, 'final', 'Today we talk about power.')], '');
	assert.equal(off.hooks().draftOf(1), '', 'sxzh 关着：定稿请求必须和原来一样，不带任何草稿');
});

test('等草稿长完：开着且封口有草稿 → 等到这句长过一次就放行；一直不长等满 PH_SETTLE_MS；没草稿 / 关着 → null 不等', async () => {
	const { PH_SETTLE_MS } = await import('../../src/lib/session/live.svelte.ts');
	const on = await setup(true);
	on.push([on.row(1, 'final', 'Today we talk about power.', ' 今天我们'), on.row(2, 'draft', 'Next')], '');
	const w1 = on.hooks().draftReady(1);
	assert.ok(w1, '有草稿 → 要等');
	let done1 = false;
	void w1.then(() => (done1 = true));
	await new Promise((r) => setTimeout(r, 20));
	assert.equal(done1, false, '还没长 → 还在等');
	on.push([on.row(1, 'final', 'Today we talk about power.', ' 今天我们 讲市场力量。'), on.row(2, 'draft', 'Next')], '');
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(done1, true, '尾巴到了 → 立刻放行');
	assert.equal(on.hooks().draftOf(1), '今天我们 讲市场力量。', '放行后取到的是长完的那版');
	assert.equal(on.hooks().draftReady(1), null, '只交一次');

	on.push([on.row(1, 'final', 'Today we talk about power.', ' 今天我们 讲市场力量。'), on.row(2, 'final', 'Prices fall.', ' 价格')], '');
	const t0 = Date.now();
	await on.hooks().draftReady(2);
	const waited = Date.now() - t0;
	assert.ok(waited >= PH_SETTLE_MS - 20 && waited < PH_SETTLE_MS + 200, `一直不长 → 等满 ${PH_SETTLE_MS} ms（实际 ${waited}）`);

	on.push([on.row(1, 'final', 'Today we talk about power.', ' 今天我们 讲市场力量。'), on.row(2, 'final', 'Prices fall.', ' 价格'), on.row(3, 'final', 'Okay so.')], '');
	assert.equal(on.hooks().draftReady(3), null, '封口时没草稿 → 不等');

	const off = await setup(false);
	off.push([off.row(1, 'draft', 'Today we talk')], ' 今天');
	off.push([off.row(1, 'final', 'Today we talk about power.')], '');
	assert.equal(off.hooks().draftReady(1), null, 'sxzh 关着 → 不等，时序和原来一样');
});

test('sxzh 开着不投机（投机请求带不上这句的 Soniox 中文）；关着照旧投机', async () => {
	const on = await setup(true);
	on.push([on.row(1, 'draft', 'Prices fall.')], ' 价格', { cand: 'Prices fall.' });
	assert.deepEqual(on.calls.spec, [], '开着：不投机');
	const off = await setup(false);
	off.push([off.row(1, 'draft', 'Prices fall.')], '', { cand: 'Prices fall.' });
	assert.deepEqual(off.calls.spec, ['Prices fall.'], '关着：照旧投机');
});

test('等草稿：放行后不留条目（附和词 / 缓存句不发请求，也不该一直挂着）', async () => {
	const { PH_SETTLE_MS } = await import('../../src/lib/session/live.svelte.ts');
	const on = await setup(true);
	on.push([on.row(1, 'final', 'Okay.', ' 好的')], '');
	await new Promise((r) => setTimeout(r, PH_SETTLE_MS + 30));
	assert.equal(on.hooks().draftReady(1), null, '到点放行后条目已删（没人来取也不泄漏）');
});
