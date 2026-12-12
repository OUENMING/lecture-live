// lib/time.ts：上课页 / 课后页 / 导出共用的 MM:SS，与 .ics 之外各处的「今天」。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mmss, todayIso } from '../../src/lib/time.ts';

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
});
