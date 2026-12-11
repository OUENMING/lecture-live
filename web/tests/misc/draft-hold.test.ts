import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createDraftHold, GRACE_MS, ORPHAN_MS, splitHead } from '../../src/lib/ui/draft-hold.ts';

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

test('清空 0.2 s 后同一句接着来（从上一版接着说）：直接换成新的，不留上一句', () => {
	const h = createDraftHold();
	h.step('Do we', '我们', 3, 0);
	h.step('', '', 3, 50);
	const r = h.step('Do we are we running', '我们是否', 3, 250);
	assert.deepEqual([r.en, r.zh, r.prev, r.wake], ['Do we are we running', '我们是否', null, null]);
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
	const r = h.step('', '', 0, 0);
	assert.deepEqual([r.en, r.zh, r.prev, r.wake], ['', '', null, null]);
});

test('行数封顶（示例回放只留 80 行）：靠最新一行的 id 认出定稿到了', () => {
	const h = createDraftHold();
	h.step('So the', '所以', 80, 0);
	assert.equal(h.step('', '所以', 80, 100).en, 'So the');
	assert.equal(h.step('', '', 81, 300).en, '', '行数没变、id 变了也要让位');
});

test('清空后下一句草稿先到、上一句定稿还在路上：上一句留在上面（prev），定稿到了原地换掉', () => {
	const h = createDraftHold();
	h.step("That's Marr's level.", '那就是马尔', 7, 0);
	h.step('', '', 7, 100); // 清空
	const r = h.step('We', '我们', 7, 300); // 下一句先来
	assert.deepEqual([r.en, r.prev?.en], ['We', "That's Marr's level."], '上一句没被顶掉');
	assert.equal(r.wake, 300 + ORPHAN_MS);
	const f = h.step('We want', '我们想', 8, 900); // 上一句的定稿到了
	assert.equal(f.prev, null, '定稿行接手，上一句让位');
	assert.equal(f.handoff.en, "That's Marr's level.", '定稿行从上一句的字长过来，不是从新草稿');
	assert.equal(f.en, 'We want', '新草稿照常');
});

test('上一句的定稿一直不来（被当附和词滤掉）：到点收掉', () => {
	const h = createDraftHold();
	h.step('Yeah so', '是的', 1, 0);
	h.step('', '', 1, 50);
	h.step('Next', '下一个', 1, 200);
	assert.notEqual(h.step('Next one', '下一个', 1, 200 + ORPHAN_MS - 1).prev, null);
	assert.equal(h.step('Next one', '下一个', 1, 200 + ORPHAN_MS).prev, null);
});

test('草稿没清空、直接被识别改写：不算新一句，不留 prev', () => {
	const h = createDraftHold();
	h.step('We are running different code', '我们在运行', 1, 0);
	assert.equal(h.step('Are we running different code', '我们是否在运行', 1, 100).prev, null);
});

test('handoff：没有上一句时就是最后一版草稿', () => {
	const h = createDraftHold();
	h.step('Hello there', '你好', 1, 0);
	h.step('', '', 1, 10);
	assert.equal(h.step('', '', 2, 300).handoff.en, 'Hello there');
});

test('新一句刚冒出一个词、恰好是上一句的开头（"So"）：仍算新一句', () => {
	const h = createDraftHold();
	h.step('So those are the big questions.', '这些就是大问题', 4, 0);
	h.step('', '', 4, 50);
	assert.equal(h.step('So', '所以', 4, 250).prev?.en, 'So those are the big questions.');
});

test('没清空、草稿直接切到下一句（句尾半个词划给新句）：句号前那段留作上一句', () => {
	const h = createDraftHold();
	h.step(' We want to know how it works in humans? Wh', '我们想知道', 5, 0);
	const r = h.step(' What comp', '什么', 5, 200);
	assert.equal(r.prev?.en, 'We want to know how it works in humans?');
	const f = h.step(' What computations', '什么计算', 6, 600);
	assert.equal(f.prev, null);
	assert.equal(f.handoff.en, 'We want to know how it works in humans?');
});

test('splitHead：只认「句末标点 + 尾巴接得上」', () => {
	assert.equal(splitHead('Right? Just as', 'Just as we'), 'Right?');
	assert.equal(splitHead('It is hard.', 'So'), 'It is hard.');
	assert.equal(splitHead('We are running different code', 'Are we running'), null, '没句末标点 = 回改');
	assert.equal(splitHead('Is it? Yes', 'Is it? Yes we'), null, '接着往后说');
	assert.equal(splitHead('Done. Wh', 'Because'), null, '尾巴对不上');
});
