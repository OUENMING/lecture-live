// web/tests/after/backfill.test.ts —— lib/after/backfill.ts：课后补译（boluo 11-30：258 句「没译出」）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { backfill, needsBackfill } from '../../src/lib/after/backfill.ts';
import type { Line } from '../../src/lib/store/index.ts';
import type { StreamChatOptions } from '../../src/lib/translate/stream.ts';

const L = (seq: number, en: string, zh = ''): Line => ({ session_id: 's', seq, en, zh, t_s: seq });

function deps(reply: (en: string, n: number) => string | Error) {
	const saved = new Map<number, string>();
	const asked: { en: string; ctx: readonly string[] }[] = [];
	let inflight = 0;
	let peak = 0;
	const calls = new Map<string, number>();
	return {
		saved,
		asked,
		peak: () => peak,
		d: {
			prompt: {
				final: async (en: string, ctx: readonly string[]) => {
					asked.push({ en, ctx });
					return { system: 's', user: en };
				}
			},
			endpoint: () => ({ url: 'https://x.test/v1/chat/completions', headers: {} }),
			save: async (seq: number, zh: string) => {
				saved.set(seq, zh);
			},
			chat: async (o: StreamChatOptions) => {
				inflight++;
				peak = Math.max(peak, inflight);
				await new Promise((r) => setTimeout(r, 5));
				inflight--;
				const n = (calls.get(o.prompt.user) ?? 0) + 1;
				calls.set(o.prompt.user, n);
				const r = reply(o.prompt.user, n);
				if (r instanceof Error) throw r;
				o.onDelta?.(r);
				return r;
			}
		}
	};
}

test('只补没中文的句子；前文是前 5 句英文；并发不超过 3', async () => {
	const lines = [L(1, 'one', '一'), ...Array.from({ length: 9 }, (_, i) => L(i + 2, `s${i + 2}`))];
	assert.equal(needsBackfill(lines).length, 9);
	const t = deps((en) => `ZH: 译${en}\nEN: ${en}`);
	const r = await backfill(lines, t.d);
	assert.deepEqual(r, { total: 9, filled: 9, failed: 0 });
	assert.equal(t.saved.get(2), '译s2');
	assert.ok(t.peak() <= 3 && t.peak() >= 2, `peak=${t.peak()}`);
	const s7 = t.asked.find((a) => a.en === 's7');
	assert.deepEqual(s7?.ctx, ['s2', 's3', 's4', 's5', 's6']);
});

test('失败重试一次；两次都失败留空计 failed；附和词不发请求', async () => {
	const lines = [L(1, 'flaky'), L(2, 'dead'), L(3, 'Yeah.')];
	const t = deps((en, n) => (en === 'dead' || n === 1 ? new Error('503') : `ZH: 好了\nEN: ${en}`));
	const r = await backfill(lines, t.d);
	assert.deepEqual(r, { total: 3, filled: 2, failed: 1 });
	assert.equal(t.saved.get(1), '好了');
	assert.equal(t.saved.has(2), false);
	assert.equal(t.saved.get(3), '是的。');
	assert.equal(t.asked.some((a) => a.en === 'Yeah.'), false);
});

test('没有要补的：一个请求都不发', async () => {
	const t = deps(() => 'x');
	const r = await backfill([L(1, 'a', '甲'), L(2, '  ', '')], t.d);
	assert.deepEqual(r, { total: 0, filled: 0, failed: 0 });
	assert.equal(t.asked.length, 0);
});
