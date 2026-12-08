// `lib/prep/pending.ts` 的判据：纯模块内存的交接区 —— set 存、take 取走即清空、
// 形状不对的丢掉、覆盖前一次。不碰 localStorage / sessionStorage（不落盘）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { setPendingTexts, takePendingTexts } from '../../src/lib/prep/pending.ts';

test('set → take：原样取回（浅拷贝），取走即清空', async () => {
	setPendingTexts([
		{ name: 'wk1.pptx', text: 'chapter one' },
		{ name: 'wk2.pdf', text: 'chapter two' }
	]);
	const taken = takePendingTexts();
	assert.deepEqual(taken, [
		{ name: 'wk1.pptx', text: 'chapter one' },
		{ name: 'wk2.pdf', text: 'chapter two' }
	]);
	assert.deepEqual(takePendingTexts(), [], '取走即清空：第二次拿是空的（两次开课不会传两遍）');
	// 浅拷贝：set 之后改原数组不影响待传区
	const src = [{ name: 'a.pdf', text: 't' }];
	setPendingTexts(src);
	src.push({ name: 'late.pdf', text: '不该出现' });
	assert.deepEqual(takePendingTexts(), [{ name: 'a.pdf', text: 't' }]);
});

test('形状不对的丢掉；null / 空 = 清空；后一次 set 覆盖前一次', async () => {
	setPendingTexts([{ name: 'keep.pdf', text: 't' }]);
	setPendingTexts([
		{ name: 'ok.pdf', text: 't' },
		{ name: 1, text: 't' } as unknown as { name: string; text: string },
		null as unknown as { name: string; text: string },
		{ name: 'no-text' } as { name: string }
	]);
	assert.deepEqual(takePendingTexts(), [{ name: 'ok.pdf', text: 't' }], '覆盖 + 只收形状对的');
	setPendingTexts(null);
	assert.deepEqual(takePendingTexts(), [], 'null = 清空');
	setPendingTexts(undefined);
	assert.deepEqual(takePendingTexts(), [], 'undefined = 清空');
	setPendingTexts([]);
	assert.deepEqual(takePendingTexts(), [], '空数组 = 清空');
	// 没存过 / 已取走：回空数组，不抛
	assert.deepEqual(takePendingTexts(), []);
});
