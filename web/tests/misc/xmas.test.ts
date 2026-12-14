import { test } from 'node:test';
import assert from 'node:assert/strict';
import { xmasDue } from '../../src/lib/ui/xmas-window.ts';

test('窗口：每年 12-01 到 12-14，首尾两天都播，12-15 和 11-30 不播', () => {
	assert.equal(xmasDue('2026-12-01', '', false), '2026-12-01');
	assert.equal(xmasDue('2026-12-14', '', false), '2026-12-14');
	assert.equal(xmasDue('2026-12-15', '', false), null);
	assert.equal(xmasDue('2026-11-30', '', false), null);
	assert.equal(xmasDue('2027-12-03', '', false), '2027-12-03', '年年生效');
});

test('次数：一天一次、每人每年最多 2 次；去年的不占今年的额度', () => {
	assert.equal(xmasDue('2026-12-14', '2026-12-14', false), null, '今天播过');
	assert.equal(xmasDue('2026-12-14', '2026-12-02,2026-12-03', false), null, '今年满 2 次');
	assert.equal(xmasDue('2026-12-14', '2026-12-02', false), '2026-12-02,2026-12-14');
	assert.equal(xmasDue('2027-12-02', '2026-12-13,2026-12-14', false), '2027-12-02', '只留今年的日子');
});

test('减少动态效果：不自动播', () => {
	assert.equal(xmasDue('2026-12-05', '', true), null);
});
