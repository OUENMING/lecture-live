// 投机定稿翻译（translator.ts `speculate`）：候选句先发，封口逐字相同就接那条流，不同就取消。
// 网络换成手控的假 chat：每个请求的增量和结束时刻由测试决定，才能验「接手前到的增量要补上」。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Translator, type ChatFn, type TraceEvent } from '../../src/lib/translate/translator.ts';
import type { PromptBuilder } from '../../src/lib/translate/prompt.ts';

const prompt: PromptBuilder = {
	final: async (en, ctx) => ({ system: 's', user: `${ctx.join('|')}>${en}` }),
	draft: async (en) => ({ system: 'd', user: en }),
	draftBegin: async () => ({ send: false, seq: 0, gen: 0 }) as never,
	draftAccept: async () => false,
	draftFinal: async () => true
};

interface Call {
	user: string;
	signal?: AbortSignal;
	emit: (d: string) => void;
	end: () => void;
}

function rig() {
	const calls: Call[] = [];
	const chat: ChatFn = (opts) =>
		new Promise<string>((resolve, reject) => {
			let text = '';
			opts.signal?.addEventListener('abort', () => reject(Object.assign(new Error('已取消'), { aborted: true })));
			calls.push({
				user: opts.prompt.user,
				signal: opts.signal,
				emit: (d) => {
					text += d;
					opts.onDelta?.(d);
				},
				end: () => resolve(text)
			});
		});
	const events: { seg: number; zh: string; done: boolean }[] = [];
	const traces: TraceEvent[] = [];
	let now = 1000;
	const tr = new Translator({
		prompt,
		endpoint: () => ({ url: 'x', headers: {} }),
		chat,
		now: () => now,
		onFinal: (e) => events.push({ seg: e.seg, zh: e.zh, done: e.done }),
		onDraft: () => {},
		onTrace: (e) => traces.push(e)
	});
	return { tr, calls, events, traces, tick: (ms: number) => (now += ms) };
}
const flush = () => new Promise((r) => setTimeout(r, 0));
const S1 = ' The midterm covers chapters one to three.';

test('封口逐字相同：只发一次请求，接手前到的增量补上，打点带早了多少', async () => {
	const { tr, calls, events, traces, tick } = rig();
	tr.speculate(S1);
	await flush();
	assert.equal(calls.length, 1);
	calls[0].emit('ZH: 期中考试');
	tick(300);
	const done = tr.final(1, S1.trim());
	await flush();
	assert.equal(calls.length, 1, '没有第二次请求');
	calls[0].emit('覆盖第一到三章。\nEN: The midterm covers chapters one to three.');
	calls[0].end();
	await done;
	const last = events.at(-1)!;
	assert.deepEqual([last.seg, last.zh, last.done], [1, '期中考试覆盖第一到三章。', true]);
	assert.equal(traces.find((t) => t.kind === 'final')?.spec_ms, 300);
});

test('封出来的句子不一样：取消投机、照常发；候选变了也取消旧的', async () => {
	const { tr, calls, traces } = rig();
	tr.speculate('So the price.');
	tr.speculate('So the price falls.');
	await flush();
	assert.equal(calls.length, 2);
	assert.equal(calls[0].signal?.aborted, true, '旧候选被取消');
	void tr.final(1, 'So the price falls and demand rises.');
	await flush();
	assert.equal(calls.length, 3);
	assert.equal(calls[1].signal?.aborted, true, '不一致的投机被取消');
	assert.equal(traces.filter((t) => t.kind === 'spec' && t.outcome === 'stale').length, 2);
	calls[2].end();
});

test('定稿线忙（有在途）时不投机：前文窗口会变，请求体对不上', async () => {
	const { tr, calls } = rig();
	void tr.final(1, 'First sentence here.');
	await flush();
	tr.speculate('Second one.');
	await flush();
	assert.equal(calls.length, 1);
	calls[0].end();
});

test('前文跟着已定稿的句子走：投机请求体与不投机时逐字相同', async () => {
	const { tr, calls } = rig();
	const a = tr.final(1, 'First sentence here.');
	await flush();
	calls[0].emit('ZH: 第一句。\nEN: First sentence here.');
	calls[0].end();
	await a;
	tr.speculate('Second one.');
	await flush();
	assert.equal(calls[1].user, 'First sentence here.>Second one.');
	const b = tr.final(2, 'Second one.');
	await flush();
	assert.equal(calls.length, 2);
	calls[1].emit('ZH: 第二句。\nEN: Second one.');
	calls[1].end();
	await b;
});

test('附和词不投机；关课取消投机', async () => {
	const { tr, calls } = rig();
	tr.speculate('Yeah.');
	await flush();
	assert.equal(calls.length, 0);
	tr.speculate('A real sentence.');
	await flush();
	tr.close();
	assert.equal(calls[0].signal?.aborted, true);
});
