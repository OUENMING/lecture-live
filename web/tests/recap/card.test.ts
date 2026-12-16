// `lib/recap/card.ts` 的判据 —— 与 Python `tests/test_recap.py` 同一批样例（两边一套过滤）：
// 「没有就不显示」、stars 不带数字、每块条数上限、「临近的一些事儿」按今天过滤（upcoming 表驱动）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
	card, DUTIES_MAX, DUTIES_WINDOW_DAYS, POINTS_MAX, STARS_MAX, upcoming
} from '../../src/lib/recap/card.ts';

const DAY = '2026-10-16';   // 周五（与 Python 那批样例同一天）

test('空数据什么都不显示（空块 = 空数组，UI 整行不画）', () => {
	for (const rows of [card({}), card(null), card(undefined)]) {
		assert.deepEqual(rows.points, []);
		assert.deepEqual(rows.stars, []);
		assert.deepEqual(rows.open, []);
		assert.deepEqual(rows.duties, []);
		assert.deepEqual(rows.today, []);
	}
});

test('只有知识点时其余块是空；空字符串不占行', () => {
	const rows = card({ points: [{ name: '停业价格', explain: '价格低于它就停产' }] });
	assert.equal(rows.points[0].name, '停业价格');
	assert.deepEqual(rows.stars, []);
	assert.deepEqual(rows.today, []);

	const r2 = card({ stars: ['', '   '], open: ['', '真没懂的那句'],
		duties: [{ title: '', type: '调课' }, { title: '本周三停课', type: '调课' }] });
	assert.deepEqual(r2.stars, []);
	assert.deepEqual(r2.open, ['真没懂的那句']);
	assert.equal(r2.duties.length, 1);
});

test('不带数字的重点句被挡下', () => {
	const rows = card({ stars: ['平均成本最低处，边际成本与它相等', 'p=0.81 的那一条', '2026 年考过这个'] });
	assert.deepEqual(rows.stars, ['平均成本最低处，边际成本与它相等']);
});

test('条数上限：points 6 / stars 3', () => {
	const zh = '甲乙丙丁戊己庚辛壬';
	const rows = card({
		points: Array.from({ length: 20 }, (_, i) => ({ name: `p${i}` })),
		stars: Array.from({ length: 9 }, (_, i) => `重点${zh[i]}`)
	});
	assert.equal(rows.points.length, POINTS_MAX);
	assert.equal(rows.stars.length, STARS_MAX);
	assert.equal(DUTIES_WINDOW_DAYS, 14);
	assert.equal(DUTIES_MAX, 3);
});

test('坏形状不炸', () => {
	const rows = card({ points: ['不是 dict', null], duties: [3, null] });
	assert.deepEqual(rows.points, []);
	assert.deepEqual(rows.duties, []);
});

test('upcoming 表驱动：边界日（含第 14 天整 / 第 15 天）', () => {
	const rows: [string, string, boolean][] = [
		['昨天', '2026-10-15', false],
		['今天', '2026-10-16', true],
		['明天', '2026-10-17', true],
		['第 14 天整', '2026-10-30', true],
		['第 15 天', '2026-10-31', false]
	];
	for (const [label, d, want] of rows) {
		const got = upcoming([{ type: '调课', title: '这件事', when: d, date: d }], DAY);
		assert.equal(got.length > 0, want, `${label}（${d}）`);
	}
});

test('upcoming 表驱动：没日期的按 carry 限寿（认不出的日期当没日期）', () => {
	const rows: [string, Record<string, unknown>, boolean][] = [
		['没日期', {}, true],
		['没日期·传过 1 次', { carry: 1 }, true],
		['没日期·传满 2 次', { carry: 2 }, false],
		['没日期·越界 9 次', { carry: 9 }, false],
		['日期认不出（老数据）', { date: '10-14（周三）' }, true]
	];
	for (const [label, kw, want] of rows) {
		const got = upcoming([{ type: '其他', title: '这件事', ...kw }], DAY);
		assert.equal(got.length > 0, want, label);
	}
});

test('不知道今天是哪天就不过滤（日期一律放行，carry 照旧）', () => {
	const rows = [
		{ type: '调课', title: '过去的', when: '2020-01-01', date: '2020-01-01' },
		{ type: '调课', title: '将来的', when: '2030-01-01', date: '2030-01-01' }
	];
	assert.equal(upcoming(rows, null).length, 2);
	assert.deepEqual(upcoming([rows[0], { ...rows[0], carry: 2 }], null).map((x) => x.title),
		['过去的'], 'day=null 时有日期的也受 carry 管');
});

test('carry 只管没日期的：窗口内的考试传了 7 次也不丢（DB D-17）', () => {
	const row = { type: '考试', title: '考试', when: '2026-10-26', date: '2026-10-26', carry: 7 };
	assert.equal(upcoming([row], DAY).length, 1, '窗口内的有条目被 carry 丢了');
});

test('card() 那一层也按今天过滤（存下来的可能已旧）', () => {
	const rows = card({
		points: [{ name: '停业价格', explain: 'x' }],
		duties: [{ type: '调课', title: '过去的', when: 'x', date: '2026-10-14' },
			{ type: '调课', title: '本周三停课', when: 'x', date: '2026-10-21' }]
	}, { day: DAY });
	assert.deepEqual(rows.duties.map((d) => d.title), ['本周三停课']);
	assert.equal(card({ duties: [{ title: '过去的', date: '2026-10-14' }] }, { day: DAY }).duties.length, 0);
});

test('card() 不传 day → 不过滤日期（与 upcoming(null) 同口径）', () => {
	const rows = card({ duties: [{ title: '过去的', date: '2026-10-14' }] });
	assert.equal(rows.duties.length, 1);
});

test('要点出处（R1 收尾 12-16）：refs 第一条收窄成 Ref；老回顾 / 坏形状 = null（界面不给链接）', () => {
	const ref = { kind: 'session', sid: 's_3f9a1c2e7b40', seq: [12, 12], quote: { exact: 'Price elasticity of demand.' } };
	const rows = card({
		points: [
			{ name: '需求价格弹性', explain: 'x', seqs: [12, 15], refs: [ref, { ...ref, seq: [15, 15] }] },
			{ name: '老回顾', explain: 'y' },
			{ name: '坏形状', explain: 'z', refs: [{ kind: 'session', sid: 's_1', seq: [0, 0] }] },
			{ name: '空数组', explain: 'w', seqs: [], refs: [] }
		]
	});
	assert.deepEqual(rows.points[0].ref, { kind: 'session', sid: 's_3f9a1c2e7b40', seq: [12, 12], quote: { exact: 'Price elasticity of demand.' } });
	assert.deepEqual(rows.points.slice(1).map((p) => p.ref), [null, null, null]);
});
