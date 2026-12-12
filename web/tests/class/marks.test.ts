// 「没听懂」标记的页内句号 ↔ 整节序号换算（lib/class/marks.ts）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mergeMarks, priorMarks } from '../../src/lib/class/marks.ts';

test('没接回过（base 0）：存的就是页内句号', () => {
	assert.deepEqual(mergeMarks([3, 9], 0, () => true, [2, 5]), [2, 5]);
	assert.deepEqual(priorMarks([3], 0, new Set([3])), []);
});

test('接回：刷新前那页读回来的标记换成页内句号；没读回来的不在屏上', () => {
	// 刷新前已有 10 句；标过 4、7、12（12 是接回后的第 2 句）；读回来了页内 -6..0 中的 -6、-3
	assert.deepEqual(priorMarks([4, 7, 12], 10, new Set([-6, -3])), [-6, -3]);
	assert.deepEqual(priorMarks([4, 7], 10, new Set([-6])), [-6]);
});

test('接回后再点：屏上看得到的旧标记以屏幕为准，看不到的原样留，新的加 base', () => {
	const onScreen = (id: number) => id === -6; // 只有整节第 4 句读回来了
	// 用户在屏上把第 4 句取消了（pageMarks 里没有 -6），又标了接回后的第 3 句
	assert.deepEqual(mergeMarks([4, 7], 10, onScreen, [3]), [7, 13]);
	// 屏上第 4 句仍标着
	assert.deepEqual(mergeMarks([4, 7], 10, onScreen, [-6, 3]), [7, 4, 13]);
});
