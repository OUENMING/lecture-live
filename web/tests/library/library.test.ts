import { test } from 'node:test';
import assert from 'node:assert/strict';
import { libraryOf, resolveSession, srvOfWith } from '../../src/lib/library/library.ts';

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
		{ id: 'L1', local: 'L1', server: 'S1', course: 'ECON10770', title: '需求曲线', at: Date.UTC(2026, 11, 2, 10), lines: 40, minutes: null, suggest: [] }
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

test('本机记了下课时间才有分钟数', () => {
	const g = libraryOf([], [{ session_id: 'L1', course: 'X', started_at: 0, ended_at: 52 * 60000 }, loc('L2', 'X', 1)], () => null);
	assert.deepEqual(
		g[0].items.map((i) => i.minutes).sort(),
		[52, null].sort()
	);
});

import { dayParts, searchLibrary, type LibItem } from '../../src/lib/library/library.ts';

const item = (id: string, o: Partial<LibItem> = {}): LibItem => ({
	id,
	local: id,
	server: null,
	course: 'ECON10770',
	title: '',
	at: 0,
	lines: null,
	minutes: null,
	suggest: [],
	...o
});

test('日期两行：有分钟数才写分钟', () => {
	const at = new Date(2026, 11, 1, 10).getTime(); // 本地时间 12 月 1 日，周二
	assert.deepEqual(dayParts(at, 52), { day: '12 月 1 日', sub: '周二，52 分钟' });
	assert.deepEqual(dayParts(at, null), { day: '12 月 1 日', sub: '周二' });
});

test('搜索：字幕命中带前后文、不分大小写；命中多的在前；只命中标题时没有片段', () => {
	const lines: Record<string, { seq: number; en: string; zh: string }[]> = {
		A: [{ seq: 3, en: 'The Instrument must be relevant', zh: '工具变量必须相关' }],
		B: [
			{ seq: 1, en: 'instrument one', zh: '' },
			{ seq: 2, en: 'another instrument', zh: '' }
		]
	};
	const hits = searchLibrary(
		[item('A', { at: 2 }), item('B', { at: 1 }), item('C', { title: '工具变量 Instrument 的两个条件', at: 3 })],
		(l) => lines[l],
		'instrument'
	);
	assert.deepEqual(hits.map((h) => [h.item.id, h.count]), [['B', 2], ['A', 1], ['C', 0]]);
	assert.deepEqual(hits[1].snip, { before: 'The ', match: 'Instrument', after: ' must be relevant', seq: 3 });
	assert.equal(hits[2].snip, null);
});

test('搜索：一句中英都命中只算一次；空查询不出结果', () => {
	const ls = [{ seq: 1, en: 'GDP rises', zh: 'GDP 上升' }];
	assert.equal(searchLibrary([item('A')], () => ls, 'gdp')[0].count, 1);
	assert.deepEqual(searchLibrary([item('A')], () => ls, '  '), []);
});

import { suggestionsFor } from '../../src/lib/library/library.ts';

test('建议归课：只用 guess 档；否定过的课不再建议；没签名的节跳过', () => {
	const econ = { instrument: 1, '2sls': 1, exclusion: 1, endogeneity: 1 };
	const soc = { durkheim: 1, anomie: 1, weber: 1, bureaucracy: 1 };
	const sigs = [
		{ session_id: 's1', course: 'ECON10770', sig: econ },
		{ session_id: 's2', course: 'SOC10020', sig: soc },
		{ session_id: 's3', course: '', sig: { ...econ, gdp: 1 } }, // 像 ECON
		{ session_id: 's4', course: '', sig: { ...econ } }, // 像 ECON，但用户否定过
		{ session_id: 's5', course: '未命名', sig: { random: 1, words: 1 } } // 谁都不像
	];
	const loose = [
		item('L3', { server: 's3', course: '' }),
		item('L4', { server: 's4', course: '' }),
		item('L5', { server: 's5', course: '' }),
		item('L6', { server: null, course: '' })
	];
	const m = suggestionsFor(loose, sigs, { s4: ['ECON10770'] });
	assert.deepEqual([...m.keys()], ['ECON10770']);
	assert.deepEqual(m.get('ECON10770')!.items.map((i) => i.id), ['L3']);
	assert.equal(m.get('ECON10770')!.terms.length, 3);
	assert.ok(m.get('ECON10770')!.terms.every((t) => t in econ));
});

test('候选课名：只给还没归课的，去重去空、最多 3 个；本机改过名的不给', () => {
	const rows = [
		{ ...srv('S1', '', 3), course_suggest: ['ECON10770', ' ECON10770 ', '', 'SOC10020', 'ECON10790', 'ECON10740'] },
		{ ...srv('S2', '', 2), course_suggest: ['ECON10770'] },
		{ ...srv('S3', 'ECON10770', 1), course_suggest: ['SOC10020'] }
	];
	const g = libraryOf(rows, [loc('L2', 'ECON10770', 2)], (l) => (l === 'L2' ? 'S2' : null));
	const all = g.flatMap((x) => x.items);
	assert.deepEqual(all.find((i) => i.server === 'S1')?.suggest, ['ECON10770', 'SOC10020', 'ECON10790']);
	assert.deepEqual(all.find((i) => i.server === 'S2')?.suggest, [], '本机已改名');
	assert.deepEqual(all.find((i) => i.server === 'S3')?.suggest, [], '已归课');
});

test('服务器占位课名「未命名」当没起名：进还没归课那组、能挂建议，不出一门叫「未命名」的课', () => {
	const g = libraryOf(
		[srv('S1', '未命名', 2), { ...srv('S7', '未命名', 4), course_suggest: ['ECON10770'] }],
		[loc('L1', '', 2)],
		srvOf
	);
	assert.equal(g.length, 1);
	assert.equal(g[0].course, '');
	assert.deepEqual(
		g[0].items.map((i) => [i.id, i.course, i.suggest]),
		[
			['S7', '', ['ECON10770']],
			['L1', '', []]
		]
	);
});

test('srvOfWith：服务器列表带的 client_sid 优先，对不上再退本机 cl.srv；空串不算', () => {
	const server = [
		{ ...srv('S7', 'A', 3), client_sid: 'L7' },
		{ ...srv('S8', 'A', 4), client_sid: '' },
		{ ...srv('S9', 'A', 5), client_sid: 'L1' }
	];
	const f = srvOfWith(server, srvOf);
	assert.equal(f('L7'), 'S7', '本机映射没有（换了浏览器 / 清过）也认得出');
	assert.equal(f('L1'), 'S9', '两边不一致时以服务器为准');
	assert.equal(f('L2'), null);
	assert.equal(f(''), null, '空 client_sid 不当会话号');
	// 并进笔记库：同一节只出一次
	const g = libraryOf(server, [loc('L7', 'A', 3)], f);
	assert.equal(g.flatMap((x) => x.items).filter((it) => it.server === 'S7').length, 1);
});
