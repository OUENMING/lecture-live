import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createDraftHold, GRACE_MS } from '../../src/lib/ui/draft-hold.ts';

test('草稿先清空、0.3 s 后定稿才到：中间这段草稿行不收（不往下掉一行）', () => {
	const h = createDraftHold();
	h.step('And is that answer', '那个答案', 5, 0);
	const gap = h.step('', '那个答案', 5, 100);
	assert.equal(gap.en, 'And is that answer', '清空那一下还显示上一版');
	assert.equal(gap.wake, 100 + GRACE_MS);
	assert.equal(h.step('', '那个答案', 5, 400).en, 'And is that answer');
	// 定稿到了（最新一行换了）：草稿行让位
	assert.equal(h.step('', '', 6, 410).en, '');
});

test('清空 0.2 s 后来了新草稿：直接换成新的', () => {
	const h = createDraftHold();
	h.step('Do we', '我们', 3, 0);
	h.step('', '', 3, 50);
	const r = h.step('Do we are we running', '我们是否', 3, 250);
	assert.deepEqual([r.en, r.zh, r.wake], ['Do we are we running', '我们是否', null]);
});

test('一直没定稿也没新草稿：到点收起，不永远挂着', () => {
	const h = createDraftHold();
	h.step('Okay so', '好的', 2, 0);
	h.step('', '', 2, 0);
	assert.equal(h.step('', '', 2, GRACE_MS - 1).en, 'Okay so');
	assert.equal(h.step('', '', 2, GRACE_MS).en, '');
});

test('定稿和清空同一拍到：马上让位，不多挂', () => {
	const h = createDraftHold();
	h.step('Hello there', '你好', 1, 0);
	assert.equal(h.step('', '', 2, 10).en, '');
});

test('从没有过草稿：什么都不显示', () => {
	const h = createDraftHold();
	assert.deepEqual(h.step('', '', 0, 0), { en: '', zh: '', wake: null });
});

test('行数封顶（示例回放只留 80 行）：靠最新一行的 id 认出定稿到了', () => {
	const h = createDraftHold();
	h.step('So the', '所以', 80, 0);
	assert.equal(h.step('', '所以', 80, 100).en, 'So the');
	assert.equal(h.step('', '', 81, 300).en, '', '行数没变、id 变了也要让位');
});
