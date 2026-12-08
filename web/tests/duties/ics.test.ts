// `lib/duties/ics.ts` 的判据（docs/PLAN-web-recap-duties-20261208.md）：
// 全天 / 带时间（浮动本地 +1 小时）/ 文本转义 / 中文 75 **字节**折行不切断字符 / 没日期不生成。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { foldLine, icsFor, type DutyItem } from '../../src/lib/duties/ics.ts';

const NOW = new Date('2026-12-08T12:34:56Z');
const base: DutyItem = {
	id: 'abc123def456', type: '考试', title: '期中考试', quote: 'The midterm is due next Friday',
	quote_kind: 'verbatim', date: '2026-12-15', time: '', inferred: true,
	phrase: 'next Friday', undecided: false
};
const ics = (over: Partial<DutyItem> = {}, opts: { course?: string } = { course: 'ECON 10770' }) =>
	icsFor({ ...base, ...over }, { now: NOW, ...opts });

test('没时间 = 全天（DTSTART;VALUE=DATE，DTEND 排他到次日）', () => {
	const out = ics();
	const lines = out!.split('\r\n');
	assert.ok(out!.endsWith('\r\n'));
	assert.ok(lines.includes('BEGIN:VCALENDAR'));
	assert.ok(lines.includes('VERSION:2.0'));
	assert.ok(lines.includes(`UID:${base.id}@class.bldcam.page`));
	assert.ok(lines.includes('DTSTAMP:20261208T123456Z'));
	assert.ok(lines.includes('DTSTART;VALUE=DATE:20261215'));
	assert.ok(lines.includes('DTEND;VALUE=DATE:20261216'));
	assert.ok(lines.includes('SUMMARY:期中考试'));
	assert.ok(lines.includes('DESCRIPTION:ECON 10770\\nThe midterm is due next Friday'),
		'课名在前、原话在后，换行转成字面 \\n');
});

test('带时间 = 浮动本地时间（不写 TZID），默认 1 小时', () => {
	const out = ics({ time: '18:00' })!;
	const lines = out.split('\r\n');
	assert.ok(lines.includes('DTSTART:20261215T180000'), out);
	assert.ok(lines.includes('DTEND:20261215T190000'), '默认持续 1 小时');
	assert.ok(!lines.some((l) => l.startsWith('DTSTART;VALUE=DATE')), '不是全天');
});

test('文本转义：\\ ; , 换行各就各位', () => {
	const out = ics({ title: 'HW 6; due, really\\hard', quote: 'line1\nline2' })!;
	assert.ok(out.includes('SUMMARY:HW 6\\; due\\, really\\\\hard'), out);
	assert.ok(out.includes('line1\\nline2'));
});

test('中文长行按 75 字节折行，不切断字符', () => {
	// 8(SUMMARY:) + 22×3 = 74 字节：不折；第 23 个字（77 字节）起要折
	const just = '一'.repeat(22);
	assert.equal(foldLine(`SUMMARY:${just}`), `SUMMARY:${just}`);
	assert.ok(new TextEncoder().encode(`SUMMARY:${just}`).byteLength <= 75);
	const long = '一'.repeat(26);
	const folded = foldLine(`SUMMARY:${long}`);
	const parts = folded.split('\r\n ');
	assert.equal(parts.length, 2, folded);
	// 8(SUMMARY:) + 22×3 = 74：3 字节字符填不满 75 时留一个字节的余量，不硬切
	assert.equal(new TextEncoder().encode(parts[0]).byteLength, 74);
	assert.equal(parts[1], '一'.repeat(4), '余下的完整字符全在续行');
	// 折回去 = 原文（续行去前导空格再接）
	assert.equal(parts.join(''), `SUMMARY:${long}`);
	// ⭐ 不切断字符：整份输出按 UTF-8 解码不出现替换符，且每行 ≤75 字节
	const out = ics({ title: long, quote: '句'.repeat(60), time: '09:30' })!;
	for (const line of out.split('\r\n')) {
		assert.ok(new TextEncoder().encode(line).byteLength <= 75, `超 75 字节：${line}`);
	}
	assert.ok(!out.includes('\uFFFD'), '多字节字符被切断了');
});

test('没日期 / 日期认不出 → 不生成（null）', () => {
	assert.equal(ics({ date: '' }), null);
	assert.equal(ics({ date: '2026-13-99' }), null);
	assert.equal(ics({ date: '周五见' }), null);
});

test('23:30 的时间跨天进位到次日 00:30，不出现 DTEND 早于 DTSTART', () => {
	const out = ics({ time: '23:30' })!;
	assert.ok(out.includes('DTSTART:20261215T233000'), out);
	assert.ok(out.includes('DTEND:20261216T003000'), out);
});

test('时间形状不对 → 当全天', () => {
	const out = ics({ time: '25:99' })!;
	assert.ok(out.includes('DTSTART;VALUE=DATE:20261215'));
	assert.equal(ics({ time: '18:00', date: '2026-12-15' })!.includes('DTSTART:20261215T180000'), true);
});
