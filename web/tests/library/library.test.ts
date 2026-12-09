import { test } from 'node:test';
import assert from 'node:assert/strict';
import { libraryOf, resolveSession } from '../../src/lib/library/library.ts';

const srv = (id: string, course: string, day: number, lines = 10, title?: string) => ({
	session_id: id,
	course,
	created_at: new Date(Date.UTC(2026, 11, day, 10)).toISOString(),
	lines_confirmed: lines,
	title
});
const loc = (id: string, course: string, day: number) => ({ session_id: id, course, started_at: Date.UTC(2026, 11, day, 10) });
const map: Record<string, string> = { L1: 'S1' };
const srvOf = (l: string) => map[l] ?? null;

test('本机和服务器同一节只出一次，课名本机优先，句数取服务器', () => {
	const g = libraryOf([srv('S1', 'OLD', 2, 40, '需求曲线')], [loc('L1', 'ECON10770', 2)], srvOf);
	assert.equal(g.length, 1);
	assert.deepEqual(g[0].items, [
		{ id: 'L1', local: 'L1', server: 'S1', course: 'ECON10770', title: '需求曲线', at: Date.UTC(2026, 11, 2, 10), lines: 40 }
	]);
});

test('本机没起名时用服务器课名；只在服务器的课用服务器 id', () => {
	const g = libraryOf([srv('S1', 'SOC10020', 2), srv('S9', 'SOC10020', 5)], [loc('L1', '', 2)], srvOf);
	assert.deepEqual(
		g[0].items.map((i) => [i.id, i.course]),
		[
			['S9', 'SOC10020'],
			['L1', 'SOC10020']
		]
	);
});

test('空课不进库；没起名的组排最前，其余按最近一节', () => {
	const g = libraryOf(
		[srv('S2', 'A', 1), srv('S3', 'B', 6), srv('S4', '', 3), srv('S5', 'C', 7, 0)],
		[loc('L7', '  ', 4)],
		srvOf
	);
	assert.deepEqual(
		g.map((x) => [x.course, x.items.map((i) => i.id)]),
		[
			['', ['L7', 'S4']],
			['B', ['S3']],
			['A', ['S2']]
		]
	);
});

test('课后页的 id：本机 id / 服务器 id 反查本机 / 只在服务器', () => {
	const local = [loc('L1', 'X', 1)];
	assert.deepEqual(resolveSession('L1', local, srvOf), { local: 'L1', server: 'S1' });
	assert.deepEqual(resolveSession('S1', local, srvOf), { local: 'L1', server: 'S1' });
	assert.deepEqual(resolveSession('S8', local, srvOf), { local: null, server: 'S8' });
});
