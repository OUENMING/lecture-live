// lib/course/schedule 的判据：同时段的口径（同星期几 + 当地分钟差 ≤WINDOW_MIN）、
// 70 天回看窗、课名归一（去空白 + 小写，显示用最近一节原拼写）、排序与 MAX_HITS 截断、
// confidentCourse 只认「独占」。zone 一律 Europe/Dublin（12 月是 GMT，epoch 可直接用 Date.UTC 算当地时刻）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { confidentCourse, scheduleMatches, LOOKBACK_DAYS, MAX_HITS, MIN_COUNT, WINDOW_MIN } from '../../src/lib/course/schedule.ts';
import type { PastSession } from '../../src/lib/course/schedule.ts';

const Z = 'Europe/Dublin';
const DAY = 86_400_000;
const S = (course: string, started_at: number): PastSession => ({ course, started_at });
// 12 月的 Dublin = GMT：UTC 时 = 当地时；70 天窗内还有 IST 周（10-25 前），那种周用 UTC 9 点 = 当地 10 点
const GMT = (weeksBack: number, utcHour: number, atMin = 0): number =>
	Date.UTC(2026, 11, 9, utcHour, atMin) - weeksBack * 7 * DAY;
const IST = (weeksBack: number, atMin = 0): number =>
	Date.UTC(2026, 11, 9, 9, atMin) - weeksBack * 7 * DAY; // IST 周：UTC 9 点 = 当地 10 点
const NOW = Date.UTC(2026, 11, 9, 10); // 2026-12-09 周三 10:00

test('门槛常数 = 任务单（30 / 2 / 70 / 3）', () => {
	assert.equal(WINDOW_MIN, 30);
	assert.equal(MIN_COUNT, 2);
	assert.equal(LOOKBACK_DAYS, 70);
	assert.equal(MAX_HITS, 3);
});

test('同星期同时段 2 节 → 命中；count / last / 显示拼写都对', () => {
	const hits = scheduleMatches([S('ECON10770', GMT(2, 10, 5)), S('ECON10770', GMT(1, 9, 50))], NOW, Z);
	assert.equal(hits.length, 1);
	assert.equal(hits[0].course, 'ECON10770');
	assert.equal(hits[0].count, 2);
	assert.equal(hits[0].last, GMT(1, 9, 50));
});

test('只 1 节 → 不命中；差 30 分钟算、差 31 分钟不算', () => {
	assert.deepEqual(scheduleMatches([S('X', GMT(1, 10))], NOW, Z), []);
	assert.equal(scheduleMatches([S('X', GMT(2, 10, 30)), S('X', GMT(1, 10, 30))], NOW, Z).length, 1);
	assert.deepEqual(scheduleMatches([S('X', GMT(2, 10, 31)), S('X', GMT(1, 10, 31))], NOW, Z), []);
});

test('不同星期 → 不算（哪怕同分钟）', () => {
	assert.deepEqual(scheduleMatches([S('X', Date.UTC(2026, 11, 8, 10)), S('X', Date.UTC(2026, 11, 1, 10))], NOW, Z), []);
});

test('出了 70 天窗的同星期同时段 → 不算；窗内的算', () => {
	// 77 天前（Sep 16）与 70 天整前差 1 小时的 Sep 30 都在 cutoff 外 → 只剩窗内 1 节，不够 MIN_COUNT
	assert.deepEqual(scheduleMatches([S('X', IST(11)), S('X', IST(10)), S('X', IST(9))], NOW, Z), []);
	// Oct 7 / Oct 14（IST）都在窗内、当地都是 10:00 → 命中
	assert.equal(scheduleMatches([S('X', IST(9)), S('X', IST(8))], NOW, Z).length, 1);
});

test('未来 / 正是 now 的 → 不算', () => {
	assert.deepEqual(scheduleMatches([S('X', NOW + DAY), S('X', NOW), S('X', GMT(1, 10))], NOW, Z), []);
});

test('大小写 / 空白不同归一组，显示用最近一节的原拼写（trim）', () => {
	const hits = scheduleMatches([S('  ECON 10770 ', GMT(2, 10)), S('econ10770', GMT(1, 10))], NOW, Z);
	assert.equal(hits.length, 1);
	assert.equal(hits[0].course, 'econ10770'); // 最近一节是后者
	assert.equal(hits[0].count, 2);
});

test('空课名 / 坏 started_at 跳过，不抛', () => {
	assert.deepEqual(scheduleMatches([S('  ', GMT(1, 10)), S('  ', GMT(2, 10)), S('X', NaN), S('X', Infinity), S('X', Number.NaN)], NOW, Z), []);
});

test('confidentCourse：两门同数 → null；一门更多 → 它；独一个 / 空 → 对应值', () => {
	const tie = [
		{ course: 'A', count: 3, last: 1 },
		{ course: 'B', count: 3, last: 0 }
	];
	assert.equal(confidentCourse(tie), null);
	assert.equal(confidentCourse([{ course: 'A', count: 4, last: 1 }, { course: 'B', count: 3, last: 0 }]), 'A');
	assert.equal(confidentCourse([{ course: 'A', count: 2, last: 1 }]), 'A');
	assert.equal(confidentCourse([]), null);
});

test('排序 count 降序 → last 降序 → 课名升序；截到 MAX_HITS', () => {
	const past: PastSession[] = [
		S('c4', GMT(4, 10)),
		S('c4', GMT(3, 10)),
		S('c4', GMT(2, 10)),
		S('c4', GMT(1, 10)), // c4 = 4 节
		S('c3', GMT(3, 10)),
		S('c3', GMT(2, 10)),
		S('c3', GMT(1, 10)), // c3 = 3 节
		S('b', GMT(4, 10)),
		S('b', GMT(3, 10)), // b = 2 节，last 更近
		S('z', GMT(4, 10)),
		S('z', GMT(3, 10)), // z 与 b 同 count 同 last → 课名升序
		S('a', GMT(6, 10)),
		S('a', GMT(5, 10)) // a = 2 节，last 更远
	];
	const hits = scheduleMatches(past, NOW, Z);
	assert.equal(hits.length, 3); // 4 门够格，截到 MAX_HITS
	assert.deepEqual(hits.map((h) => h.course), ['c4', 'c3', 'b']); // count 降序 → last 降序 → 名字升序
});

test('夏令时：都林 10 月底换冬令时前后，同一当地时刻仍算同时段（不吃 UTC 时）', () => {
	const n = Date.UTC(2026, 10, 4, 14); // 2026-11-04 周三 14:00 GMT
	const hits = scheduleMatches(
		[
			S('ECON', Date.UTC(2026, 9, 7, 13)), // 10-07 周三 14:00 IST（=13:00 UTC）
			S('ECON', Date.UTC(2026, 9, 14, 13)), // 10-14 周三 14:00 IST
			S('ECON', Date.UTC(2026, 9, 28, 14)) // 10-28 周三 14:00 GMT（10-25 已换冬令时）
		],
		n,
		Z
	);
	assert.equal(hits.length, 1);
	assert.equal(hits[0].course, 'ECON');
	assert.equal(hits[0].count, 3);
});

test('占位课名「未命名」不算一门课（没起名的节不聚成一组）', () => {
	assert.deepEqual(scheduleMatches([S('未命名', GMT(1, 10)), S('未命名', GMT(2, 10)), S(' 未命名 ', GMT(3, 10))], NOW, Z), []);
});
