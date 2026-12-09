// 首页幕布（lib/demo/showcase.ts）：只挑完整的长句；每句先英文后中文，出完再停够读的时间。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PACE, PICK, frameAt, lengthOf, pickSentences } from '../../src/lib/demo/showcase.ts';

const long = { en: 'So let us start with some basic questions about face recognition.', zh: '那么让我们从关于面孔识别的一些基本问题开始。' };

test('只要定稿里的长句：短句、没中文、草稿、区间外都不要', () => {
	const evs: [number, string, string, string?][] = [
		[5, 'f', long.en, long.zh], // 区间外
		[10, 'd', long.en], // 草稿
		[11, 'f', 'All right.', '好的。'], // 短句
		[12, 'f', long.en, ''], // 没中文
		[13, 'f', ` ${long.en} `, long.zh],
		[14, 'f', long.en, '这'.repeat(PICK.zhMax + 1)] // 中文超过三行
	];
	assert.deepEqual(pickSentences(evs, 8, 620), [long]);
});

test('先出英文，中文在英文出到三分之一左右才跟上；出完不再变', () => {
	const n = long.en.split(/\s+/).length;
	assert.deepEqual(frameAt(long, 0), { words: 1, chars: 0, typing: true });
	const zhStart = Math.ceil(n * PACE.zhAfter) * PACE.word;
	assert.equal(frameAt(long, zhStart - 1).chars, 0);
	assert.equal(frameAt(long, zhStart).chars, 1);
	const end = frameAt(long, lengthOf(long) - 1);
	assert.deepEqual(end, { words: n, chars: long.zh.length, typing: false });
});

test('出完至少停 1 秒（Owen 12-08）', () => {
	const n = long.en.split(/\s+/).length;
	const typed = Math.ceil(n * PACE.zhAfter) * PACE.word + (long.zh.length - 1) * PACE.char;
	assert.ok(lengthOf(long) - typed >= 1000);
	assert.equal(frameAt(long, typed).typing, false);
});
