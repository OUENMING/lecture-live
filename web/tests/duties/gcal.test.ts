// `lib/duties/gcal.ts` 的判据：dates 的写法（全天排他 / 带时间浮动本地）、没日期不生成。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { googleCalendarUrl, type DutyItem } from '../../src/lib/duties/gcal.ts';

const base: DutyItem = {
	id: 'abc123def456', type: '作业截止', title: 'Problem set 6', quote: 'due next Monday',
	quote_kind: 'verbatim', date: '2026-12-14', time: '', inferred: true,
	phrase: 'next Monday', undecided: false
};

test('全天 → dates=YYYYMMDD/YYYYMMDD（次日排他）；参数齐全', () => {
	const url = googleCalendarUrl(base, { course: 'ECON 10770' })!;
	assert.ok(url.startsWith('https://calendar.google.com/calendar/render?'), url);
	const q = new URL(url).searchParams;
	assert.equal(q.get('action'), 'TEMPLATE');
	assert.equal(q.get('text'), 'Problem set 6');
	assert.equal(q.get('dates'), '20261214/20261215');
	assert.equal(q.get('details'), 'ECON 10770\ndue next Monday');
});

test('带时间 → 浮动本地（无时区后缀），+1 小时', () => {
	const url = googleCalendarUrl({ ...base, time: '18:00' })!;
	const dates = new URL(url).searchParams.get('dates')!;
	assert.equal(dates, '20261214T180000/20261214T190000', url);
});

test('没日期 → null；标题空了用原话兜底', () => {
	assert.equal(googleCalendarUrl({ ...base, date: '' }), null);
	assert.equal(googleCalendarUrl({ ...base, title: '', quote: 'read chapter 7' })
		?.includes('text=read+chapter+7'), true);
});
