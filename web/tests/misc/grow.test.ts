import assert from 'node:assert/strict';
import { test } from 'node:test';
import { growRuns, tokens, isRewrite } from '../../src/lib/ui/grow.ts';

const show = (prev: string, text: string) => growRuns(prev, text).map((r) => `${r.kind}:${r.text}`);

test('分词保形：拼回去逐字等于原文', () => {
	for (const t of ['', ' a', 'the  cat sat.', '边际成本随产量上升，所以供给曲线向上。', 'GDP 增长了 3%'])
		assert.equal(tokens(t).join(''), t, t);
});

test('末尾追加：旧的不动，只有新冒出来的浮出', () => {
	assert.deepEqual(show('', 'the cat'), ['new:the cat']);
	assert.deepEqual(show('the cat', 'the cat sat'), ['same:the cat', 'new: sat']);
	assert.deepEqual(show('the cat', 'the cat'), ['same:the cat']);
});

test('回改前面的词：只有变了的那一段淡入，前后不动', () => {
	assert.deepEqual(show('the cat sat on', 'this cat sat on'), ['changed:this ', 'same:cat sat on']);
	assert.deepEqual(show('so the marginal costs', 'so the marginal cost'), ['same:so the marginal ', 'changed:cost']);
	assert.deepEqual(show('we will see a rise in price', 'we will see a fall in price'), ['same:we will see a ', 'changed:fall ', 'same:in price']);
});

test('回改 + 追加：变化段连到末尾（宁可多淡几个词）', () => {
	assert.deepEqual(show('the cat', 'this cat sat'), ['changed:this cat sat']);
});

test('只删了词：直接换，不做动画', () => {
	assert.deepEqual(show('the big cat sat', 'the cat sat'), ['same:the cat sat']);
});

test('中文重译：按词对齐，只淡入换掉的词', () => {
	const r = growRuns('边际成本随产量上升', '边际成本随产量下降');
	assert.equal(r.map((x) => x.text).join(''), '边际成本随产量下降');
	assert.equal(r[0].kind, 'same');
	assert.ok(r[0].text.startsWith('边际成本'));
	assert.equal(r.at(-1)?.kind, 'changed');
	assert.ok(!r.at(-1)?.text.includes('边际'));
});

test('不变量：拼回去逐字等于新串，变化段至多一段', () => {
	const cases = [['a b c', 'a x c'], ['hello world', 'help world'], ['', 'x'], ['供给曲线', '需求曲线'], ['a b', 'c d e f']];
	for (const [o, n] of cases) {
		const r = growRuns(o, n);
		assert.equal(r.map((x) => x.text).join(''), n);
		assert.ok(r.filter((x) => x.kind === 'changed').length <= 1);
	}
});

test('isRewrite：定稿译文整句顶掉草稿译文 → 整句交叉淡变；只改一两个词 / 往后长 → 不算', () => {
	const r = (a: string, b: string) => isRewrite(a, b, growRuns(a, b));
	assert.equal(r('那这个答案是不同的', '那么这个答案会有所不同吗？'), true);
	assert.equal(r('We are running different code', 'Are we running different code'), false);
	assert.equal(r('我们是否', '我们是否在运行'), false);
	assert.equal(r('', '新的一句'), false);
});

test('isRewrite：纯删减（识别把句尾删掉）不算重写', () => {
	const prev = 'So the brain does this every single time we look at it';
	const text = 'So the brain does';
	assert.equal(isRewrite(prev, text, growRuns(prev, text)), false);
});
