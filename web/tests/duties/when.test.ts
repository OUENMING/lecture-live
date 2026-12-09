import assert from 'node:assert/strict';
import { test } from 'node:test';
import { dutyWhen } from '../../src/lib/duties/when.ts';

const base = { date: '', time: '', inferred: false, undecided: false };

test('一些事儿的时间行：日期 + 星期 + 时间 + 推算标记', () => {
	const cases: [Partial<typeof base>, string][] = [
		[{ date: '2026-12-14' }, '12月14日 周一'],
		[{ date: '2026-12-14', time: '14:00' }, '12月14日 周一 14:00'],
		[{ date: '2026-12-14', inferred: true }, '12月14日 周一（推算）'],
		[{ date: '2026-03-01' }, '3月1日 周日'],
		[{ date: '2026-12-14', time: '2pm' }, '12月14日 周一'],
		[{ undecided: true }, '说到了时间，没听出是哪天'],
		[{ date: 'next week', undecided: true }, '说到了时间，没听出是哪天'],
		[{}, '']
	];
	for (const [d, want] of cases) assert.equal(dutyWhen({ ...base, ...d }), want, JSON.stringify(d));
});
