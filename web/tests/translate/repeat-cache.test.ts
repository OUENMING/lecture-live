// web/tests/translate/repeat-cache.test.ts —— 重复句译文复用（lib/translate/repeat-cache.ts）
//
// 2026-12-02：12-01 复读环 1809 句 "All right." 全排队去翻译（p90 92 s）。
// 判据：同一句（规范化后）第二次进来不发请求；只缓存短句；过期不返回。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createRepeatCache, normalizeSentence } from '../../src/lib/translate/repeat-cache.ts';

const T0 = 1_700_000_000_000;

function setup(opts: Parameters<typeof createRepeatCache>[0] = {}) {
	let nowMs = T0;
	const c = createRepeatCache({ now: () => nowMs, ...opts });
	const at = (ms: number) => {
		nowMs = T0 + ms;
	};
	return { c, at };
}

test('规范化：大小写 / 标点 / 首尾空白 / 连续空白都不计，"alright" 归一成 "all right"', () => {
	assert.equal(normalizeSentence('All right.'), 'all right');
	assert.equal(normalizeSentence('  ALL   RIGHT!  '), 'all right');
	assert.equal(normalizeSentence('Alright!'), 'all right');
	assert.equal(normalizeSentence('"Well, okay."'), 'well okay');
	assert.equal(normalizeSentence('...'), '');
	assert.equal(normalizeSentence(''), '');
});

test('命中：同一句换写法也认，返回上次的中文', () => {
	const { c } = setup();
	assert.equal(c.get('All right.'), null, '还没译过');
	c.put('All right.', '好。');
	assert.equal(c.get('all right'), '好。');
	assert.equal(c.get('  ALRIGHT! '), '好。', 'alright 与 all right 同一句');
	assert.equal(c.get('Any questions?'), null, '别的句子不受影响');
});

test('过期：超过 ttl 不返回（默认 120 s）', () => {
	const { c, at } = setup();
	c.put('All right.', '好。');
	at(119_000);
	assert.equal(c.get('All right.'), '好。', '119 s 还在');
	at(120_000);
	assert.equal(c.get('All right.'), null, '到 120 s 就该失效');
});

test('ttl 可注入', () => {
	const { c, at } = setup({ ttlMs: 1000 });
	c.put('Okay.', '好。');
	at(999);
	assert.equal(c.get('Okay.'), '好。');
	at(1000);
	assert.equal(c.get('Okay.'), null);
});

test(`超过 maxWords 个词的句子不缓存（默认 8 个词）`, () => {
	const { c } = setup();
	const eight = 'one two three four five six seven eight';
	c.put(eight, '八。');
	assert.equal(c.get(eight), '八。', '正好 8 个词要缓存');
	const nine = 'one two three four five six seven eight nine';
	c.put(nine, '九。');
	assert.equal(c.get(nine), null, '9 个词不缓存');
});

test('空键 / 空译文不记', () => {
	const { c } = setup();
	c.put('...', '。');
	assert.equal(c.get('...'), null);
	c.put('All right.', '');
	assert.equal(c.get('All right.'), null);
});

test('size 满了丢最早的；重复 put 同一个键只更新、不占两份', () => {
	const { c } = setup({ size: 2 });
	c.put('a.', 'A。');
	c.put('b.', 'B。');
	c.put('a.', 'A2。');
	assert.equal(c.get('a.'), 'A2。', '同一个键更新');
	c.put('c.', 'C。');
	assert.equal(c.get('b.'), null, '最早的那个被挤出去');
	assert.equal(c.get('a.'), 'A2。');
	assert.equal(c.get('c.'), 'C。');
});

test('问句与陈述分开缓存（Right? ≠ Right.）', () => {
	const c = createRepeatCache({ now: () => 0 });
	c.put('Right.', '对。');
	assert.equal(c.get('Right?'), null);
	c.put('Right?', '对吧？');
	assert.equal(c.get('right ?'), '对吧？');
	assert.equal(c.get('Right.'), '对。');
});
