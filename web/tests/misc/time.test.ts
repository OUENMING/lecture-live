// lib/time.ts：上课页 / 课后页 / 导出共用的 MM:SS，与 .ics 之外各处的「今天」。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { addDays, mmss, todayIso } from '../../src/lib/time.ts';

test('mmss：补零、过 1 小时照写分钟、小数取整、坏值按 0', () => {
	assert.equal(mmss(0), '00:00');
	assert.equal(mmss(65.9), '01:05');
	assert.equal(mmss(3725), '62:05');
	assert.equal(mmss(6000), '100:00');
	assert.equal(mmss(-3), '00:00');
	assert.equal(mmss(Number.NaN), '00:00');
});

test('todayIso：本地日期，月日补零', () => {
	assert.equal(todayIso(new Date(2026, 0, 5, 23, 59)), '2026-01-05');
	assert.equal(todayIso(new Date(2026, 11, 31, 0, 0)), '2026-12-31');
	// 给 epoch ms 也认：本地 0:30 那一刻仍是本地那天（不是 UTC 的前一天）
	assert.equal(todayIso(new Date(2026, 5, 2, 0, 30).getTime()), '2026-06-02');
});

test('addDays：跨月、跨年、减天', () => {
	assert.equal(addDays('2026-12-31', 1), '2027-01-01');
	assert.equal(addDays('2026-03-01', -1), '2026-02-28');
	assert.equal(addDays('2026-10-24', 7), '2026-10-31');
});
