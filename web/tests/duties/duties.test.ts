import assert from 'node:assert/strict';
import { test } from 'node:test';
import { addDays, dayLabel, groupDuties, monthGrid, weekdayName } from '../../src/lib/duties/duties.ts';
import type { DutyRow } from '../../src/lib/api/web-duties.ts';

const row = (id: string, date: string, undecided = false): DutyRow => ({
	id, type: '作业截止', title: id, quote: '', date, undecided, course: 'ECON10770', session_id: 's_000000000001', session_date: '2026-12-01'
});

test('分组：今天(周三)→周日算这周，下周一起算以后，过去的最近在前，没日期垫底', () => {
	const today = '2026-12-09'; // 周三
	const g = groupDuties(
		[row('old1', '2026-12-01'), row('old2', '2026-12-08'), row('today', '2026-12-09'), row('sun', '2026-12-13'),
		 row('mon', '2026-12-14'), row('none', ''), row('und', '2026-12-20', true)],
		today
	);
	assert.deepEqual(g.week.map((r) => r.id), ['today', 'sun']);
	assert.deepEqual(g.later.map((r) => r.id), ['mon']);
	assert.deepEqual(g.past.map((r) => r.id), ['old2', 'old1']);
	assert.deepEqual(g.undated.map((r) => r.id), ['none', 'und']);
});

test('周日当天：这周只剩今天', () => {
	const g = groupDuties([row('a', '2026-12-13'), row('b', '2026-12-14')], '2026-12-13');
	assert.deepEqual([g.week.map((r) => r.id), g.later.map((r) => r.id)], [['a'], ['b']]);
});

test('日期工具：跨月加天、星期、跨年才带年份', () => {
	assert.equal(addDays('2026-12-31', 1), '2027-01-01');
	assert.equal(weekdayName('2026-12-09'), '周三');
	assert.equal(dayLabel('2026-12-01', '2026-12-09'), '12 月 1 日');
	assert.equal(dayLabel('2027-01-05', '2026-12-09'), '2027 年 1 月 5 日');
	assert.equal(dayLabel('', '2026-12-09'), '');
});

test('月历：2026-12 从 11-30(周一) 到 2027-01-03(周日)，五周', () => {
	const m = monthGrid('2026-12-09');
	assert.equal(m.title, '12 月');
	assert.equal(m.weeks.length, 5);
	assert.equal(m.weeks[0][0].iso, '2026-11-30');
	assert.equal(m.weeks[0][0].outside, true);
	assert.equal(m.weeks[4][6].iso, '2027-01-03');
	assert.ok(m.weeks.every((w) => w.length === 7));
});
