import { test } from 'node:test';
import assert from 'node:assert/strict';
import { greet, BACK_DAYS, type GreetInput } from '../../src/lib/desk/greet.ts';
import type { DeskDuty, DeskSession } from '../../src/lib/desk/desk.ts';

const Z = 'Europe/Dublin';
const s = (id: string, course: string, iso: string, lines = 10): DeskSession => ({ session_id: id, course, created_at: iso, lines_confirmed: lines });
const duty = (title: string, date: string, type = '作业截止'): DeskDuty => ({ title, date, type, num: '', sub: '' });
// 2026-12-08 周二（都柏林冬令时 = UTC）
const at = (iso: string) => Date.parse(iso);
const base = (o: Partial<GreetInput>): GreetInput => ({ now: at('2026-12-08T20:00:00Z'), zone: Z, sessions: [], guess: null, duties: [], ...o });

test('问候按当地钟点分五段', () => {
	const h = (iso: string) => greet(base({ now: at(iso) })).hello;
	assert.equal(h('2026-12-08T07:00:00Z'), '早上好');
	assert.equal(h('2026-12-08T11:30:00Z'), '中午好');
	assert.equal(h('2026-12-08T15:00:00Z'), '下午好');
	assert.equal(h('2026-12-08T20:00:00Z'), '晚上好');
	assert.equal(h('2026-12-08T23:30:00Z'), '夜深了');
	assert.equal(h('2026-12-08T04:59:00Z'), '夜深了');
	// 时区跟着 zone 走：UTC 20 点在上海是凌晨 4 点
	assert.equal(greet(base({ zone: 'Asia/Shanghai' })).hello, '夜深了');
});

test('列表没到：只给问候，line 空', () => {
	assert.deepEqual(greet(base({ sessions: null })), { hello: '晚上好', line: '', why: 'loading' });
});

test('① 猜到课：该上了 + 第几节；列表拿满了就不说第几节', () => {
	const ss = [s('a', 'ECON10770', '2026-12-01T10:00:00Z'), s('b', 'ECON10770', '2026-11-24T10:00:00Z'), s('c', 'SOC', '2026-12-02T10:00:00Z')];
	const g = { course: 'ECON10770', why: '你周二 10 点的课' };
	assert.equal(greet(base({ sessions: ss, guess: g })).line, '该上 ECON10770 了，这是第 3 节。');
	assert.equal(greet(base({ sessions: ss, guess: g, pageLimit: 3 })).line, '该上 ECON10770 了。');
	// 拿满一页但里面有空节：过滤后不满一页也不算拿全（按服务端回了几条判）
	assert.equal(greet(base({ sessions: [...ss, s('d', 'SOC', '2026-12-03T10:00:00Z', 0)], guess: g, pageLimit: 4 })).line, '该上 ECON10770 了。');
});

test('① 这门今天已经上过：不再催、不把今天这节再数一遍，落到「今天已经上了」', () => {
	const g = { course: 'ECON10770', why: '你周二 10 点的课' };
	const ss = [s('t', 'ECON10770', '2026-12-08T10:00:00Z'), s('a', 'ECON10770', '2026-12-01T10:00:00Z')];
	assert.deepEqual(greet(base({ sessions: ss, guess: g })), { hello: '晚上好', line: '今天已经上了 1 节课，笔记在右边。', why: 'today' });
	// 今天上的是别的课：照常催，第几节只数这门
	const other = [s('t', 'SOC', '2026-12-08T09:00:00Z'), s('a', 'ECON10770', '2026-12-01T10:00:00Z')];
	assert.equal(greet(base({ sessions: other, guess: g })).line, '该上 ECON10770 了，这是第 2 节。');
});

test('② 今天 / 明天截止优先于统计；考试另说；后天不提', () => {
	const ss = [s('a', 'X', '2026-12-08T09:00:00Z')];
	assert.equal(greet(base({ sessions: ss, duties: [duty('交 PS3', '2026-12-09')] })).line, '明天：交 PS3。');
	assert.equal(greet(base({ sessions: ss, duties: [duty('期中', '2026-12-08', '考试')] })).line, '今天考试：期中。');
	assert.equal(greet(base({ sessions: ss, duties: [duty('换教室', '2026-12-08', '调课')] })).line, '今天：换教室。');
	assert.equal(greet(base({ sessions: ss, duties: [duty('交 PS3', '2026-12-10')] })).why, 'today');
});

test('③–⑦ 第一次 / 今天上过 / 好久不见 / 周末 / 这周比上周', () => {
	assert.equal(greet(base({})).why, 'first');
	assert.equal(greet(base({ sessions: [s('x', 'X', '2026-12-08T09:00:00Z', 0)] })).why, 'first', '没字幕的空节不算');
	assert.equal(greet(base({ sessions: [s('a', 'X', '2026-12-08T09:00:00Z'), s('b', 'Y', '2026-12-08T13:00:00Z')] })).line, '今天已经上了 2 节课，笔记在右边。');
	const old = new Date(at('2026-12-08T09:00:00Z') - BACK_DAYS * 86400000).toISOString();
	assert.equal(greet(base({ sessions: [s('a', 'X', old)] })).line, '好久不见，上次上课是 11 月 24 日。');
	// 周六 12-12：这周（12-07 周一起）2 节
	const wk = [s('a', 'X', '2026-12-07T09:00:00Z'), s('b', 'Y', '2026-12-09T09:00:00Z')];
	assert.equal(greet(base({ now: at('2026-12-12T15:00:00Z'), sessions: wk })).line, '这周上了 2 节课，笔记都在笔记库。');
	// 周四 12-10：这周 2 节、上周 1 节
	const mix = [...wk, s('c', 'X', '2026-12-02T09:00:00Z')];
	assert.equal(greet(base({ now: at('2026-12-10T15:00:00Z'), sessions: mix })).line, '这周已经上了 2 节，比上周多 1 节。');
	assert.equal(greet(base({ now: at('2026-12-10T15:00:00Z'), sessions: [s('c', 'X', '2026-12-03T09:00:00Z')] })).line, '今天上哪门课？');
});
