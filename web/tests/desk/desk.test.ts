import { test } from 'node:test';
import assert from 'node:assert/strict';
import { dayLabel, deskDuties, guessCourse, recapCourse, recapLabel, recentNotes, type DeskSession } from '../../src/lib/desk/desk.ts';

const Z = 'Europe/Dublin';
const s = (id: string, course: string, iso: string, lines = 10, title?: string): DeskSession => ({
	session_id: id, course, created_at: iso, lines_confirmed: lines, title
});
// 2026-12-08 周二 10:05 都柏林（冬令时 = UTC）
const NOW = Date.parse('2026-12-08T10:05:00Z');
const tue = [s('a', 'ECON10770', '2026-12-01T10:00:00Z'), s('b', 'ECON10770', '2026-11-24T10:02:00Z'), s('c', 'SOC10020', '2026-11-27T14:00:00Z')];

test('按上课时间猜：同星期几同时段 ≥2 节、一门独占 → 猜它，理由写当地星期和钟点', () => {
	assert.deepEqual(guessCourse(tue, NOW, Z), { course: 'ECON10770', why: '你周二 10 点的课' });
});

test('猜不准不猜：只上过 1 节 / 两门打平 → null', () => {
	assert.equal(guessCourse(tue.slice(0, 1), NOW, Z), null);
	const tie = [...tue.slice(0, 2), s('d', 'FIN20010', '2026-12-01T10:10:00Z'), s('e', 'FIN20010', '2026-11-24T10:20:00Z')];
	assert.equal(guessCourse(tie, NOW, Z), null);
});

test('钟点取最近的半点：10:28 → 10:30，9:58 → 10 点（晚按几分钟不该显示成 9:58）', () => {
	const half = [s('a', 'X', '2026-12-01T10:28:00Z'), s('b', 'X', '2026-11-24T10:30:00Z')];
	assert.equal(guessCourse(half, Date.parse('2026-12-08T10:35:00Z'), Z)?.why, '你周二 10:30 的课');
	const late = [s('a', 'X', '2026-12-01T09:58:00Z'), s('b', 'X', '2026-11-24T10:01:00Z')];
	assert.equal(guessCourse(late, Date.parse('2026-12-08T10:00:00Z'), Z)?.why, '你周二 10 点的课');
});

test('回顾看哪门：选中的 > 猜到的 > 最近一节有课名的；没字幕的节不算', () => {
	const g = { course: 'ECON10770', why: '' };
	assert.equal(recapCourse(' FIN ', g, tue), 'FIN');
	assert.equal(recapCourse('', g, tue), 'ECON10770');
	assert.equal(recapCourse('', null, [...tue, s('z', 'NEW', '2026-12-07T09:00:00Z', 0)]), 'ECON10770');
	assert.equal(recapCourse('', null, [s('u', '', '2026-12-07T09:00:00Z')]), null);
});

test('小字：有把握写「上节停在这里」，没把握写「最近一节是」', () => {
	assert.equal(recapLabel('ECON10770', '12 月 1 日', true), 'ECON10770 上节停在这里，12 月 1 日');
	assert.equal(recapLabel('ECON10770', '12 月 1 日', false), '最近一节是 ECON10770，12 月 1 日');
	assert.equal(recapLabel('ECON10770', '', false), '最近一节是 ECON10770');
	assert.equal(recapLabel('', '12 月 1 日', true), '上节停在这里，12 月 1 日');
	assert.equal(recapLabel('', '12 月 1 日', false), '最近一节，12 月 1 日');
});

test('最近的笔记：新的在前、≤3 节、没起名写「没起名的课」、日期带空格', () => {
	const r = recentNotes([...tue, s('n', ' ', '2026-12-07T09:00:00Z', 5, '需求弹性'), s('x', 'Y', '2026-12-07T11:00:00Z', 0)], 3, Z);
	assert.deepEqual(r.map((x) => [x.id, x.course, x.title, x.day]), [
		['n', '没起名的课', '需求弹性', '12 月 7 日'],
		['a', 'ECON10770', '', '12 月 1 日'],
		['c', 'SOC10020', '', '11 月 27 日']
	]);
	assert.equal(dayLabel(NaN), '');
});

test('接下来的事儿：14 天窗口内按日期排，没日期的排后、写原来的说法，过期的不显示', () => {
	const raw = [
		{ type: 'deadline', title: 'PS4 截止', when: '下周五', date: '2026-12-11' },
		{ type: 'exam', title: '期中', when: '下下周一' },
		{ type: 'room', title: '换教室', when: '', date: '2026-12-09' },
		{ type: 'old', title: '已过', when: '', date: '2026-12-01' },
		{ type: 'x', title: '', when: '', date: '2026-12-10' }
	];
	assert.deepEqual(deskDuties(raw, '2026-12-08'), [
		{ title: '换教室', type: 'room', num: '9', sub: '周三', date: '2026-12-09' },
		{ title: 'PS4 截止', type: 'deadline', num: '11', sub: '周五', date: '2026-12-11' },
		{ title: '期中', type: 'exam', num: '', sub: '下下周一', date: '' }
	]);
	assert.deepEqual(deskDuties('坏', '2026-12-08'), []);
});
