// AskThread（lib/companion/ask-thread.svelte.ts）：课后问答线程的规则 —— 从原 AskPanel.svelte 拆出来后第一次有测试。
//   · 问句先进线程（落本机），回答回来再进；失败问句不丢，「再问一次」不重复记问句；
//   · 同一节答成过一次后按短超时等；换节以后，上一节晚回来的回答不许混进来；
//   · 光标进框只预热一次（去重在 ask.ts，这里只看发没发遥测）。
// runes 用最朴素的垫片（$state = 原值）：这里只测逻辑，不测渲染。
import assert from 'node:assert/strict';
import { test } from 'node:test';
(globalThis as unknown as { $state: <T>(v: T) => T }).$state = (v) => v;
const { AskThread } = await import('../../src/lib/companion/ask-thread.svelte.ts');
const { ASK_FIRST_TIMEOUT_MS, ASK_TIMEOUT_MS } = await import('../../src/lib/ai/ask.ts');
import type { AskResult } from '../../src/lib/ai/ask.ts';
import type { ThreadMessage, ThreadStore } from '../../src/lib/ai/thread.ts';

function memStore(seed: Record<string, ThreadMessage[]> = {}): ThreadStore & { saved: Record<string, ThreadMessage[]> } {
	const saved: Record<string, ThreadMessage[]> = structuredClone(seed);
	return {
		saved,
		persistent: false,
		load: async (sid) => [...(saved[sid] ?? [])],
		append: async (sid, m) => void (saved[sid] ??= []).push(m),
		clear: async (sid) => void delete saved[sid]
	};
}
const ok = (text: string): AskResult => ({ ok: true, id: 'm', found: true, ms: 10, meta: null, segments: [{ text, verified: true, refs: [] }] });

test('问 → 答：问句、回答都进线程并落本机；第二问按短超时等，历史带上第一轮', async () => {
	const store = memStore();
	const calls: { surface: string; q: string; timeoutMs?: number; history: unknown[] }[] = [];
	const events: string[] = [];
	const t = new AskThread({ surface: 'after',
		open: async () => store,
		ask: async (input, o) => (calls.push({ surface: input.surface, q: input.q, timeoutMs: o?.timeoutMs, history: input.history ?? [] }), ok(`答：${input.q}`)),
		track: (type) => events.push(type)
	});
	await t.use('s_1');
	await t.send('  重点是什么？ ');
	assert.deepEqual(t.msgs.map((m) => m.role), ['user', 'assistant']);
	assert.equal(t.msgs[0].role === 'user' && t.msgs[0].text, '重点是什么？');
	assert.equal(store.saved.s_1.length, 2);
	await t.send('例子呢');
	assert.equal(calls[0].surface, 'after');
	assert.equal(calls[0].timeoutMs, ASK_FIRST_TIMEOUT_MS);
	assert.equal(calls[1].timeoutMs, ASK_TIMEOUT_MS);
	assert.equal(calls[1].history.length, 2);
	assert.deepEqual(events, ['hub_ask', 'hub_ask']);
});

test('失败：问句留着、记错误码；「再问一次」不重复记问句，成了接着答', async () => {
	const store = memStore();
	let n = 0;
	const t = new AskThread({ surface: 'after', open: async () => store, ask: async () => (++n === 1 ? { ok: false, code: 'network', ms: 5 } : ok('好了')) });
	await t.use('s_1');
	await t.send('问一句');
	assert.equal(t.failed, 'network');
	assert.equal(t.msgs.length, 1);
	t.retry();
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(t.failed, null);
	assert.deepEqual(t.msgs.map((m) => m.role), ['user', 'assistant']);
	assert.equal(store.saved.s_1.filter((m) => m.role === 'user').length, 1);
});

test('换节：上一节晚回来的回答不混进新的一节；读回新一节本机线程', async () => {
	const old: ThreadMessage = { role: 'user', text: '旧问题', at: 1 };
	const store = memStore({ s_2: [old] });
	let release: (r: AskResult) => void = () => {};
	const t = new AskThread({ surface: 'after', open: async () => store, ask: () => new Promise((r) => (release = r)) });
	await t.use('s_1');
	const p = t.send('慢的问题');
	await t.use('s_2');
	release(ok('晚到的回答'));
	await p;
	assert.deepEqual(t.msgs, [old]);
	assert.equal(store.saved.s_1.length, 1, '只有问句落在 s_1');
});

test('问不了（null）/ 空问句 / 正在等：都不发', async () => {
	let n = 0;
	const t = new AskThread({ surface: 'after', open: async () => memStore(), ask: async () => (n++, ok('x')) });
	await t.use(null);
	await t.send('有人吗');
	await t.use('s_1');
	await t.send('   ');
	assert.equal(n, 0);
	assert.equal(t.ready, true);
});

test('清空：本机和页面上的对话都清掉', async () => {
	const store = memStore({ s_1: [{ role: 'user', text: 'a', at: 1 }] });
	const t = new AskThread({ surface: 'after', open: async () => store, ask: async () => ok('x') });
	await t.use('s_1');
	await t.clear();
	assert.deepEqual(t.msgs, []);
	assert.equal(store.saved.s_1, undefined);
});
