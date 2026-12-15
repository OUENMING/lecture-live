// web/tests/misc/record-locate.test.ts —— 要点 Ref → 本页行号（lib/record/locate.ts）。
// 判据：位置对 → 那一行；接回的课减 seq_base；原话挪了 → 跟着原话走；原话没了 / 不在屏上 → null。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { locateRow } from '../../src/lib/record/locate.ts';
import type { SessionRef } from '../../src/lib/record/ref.ts';

const rows = [
	{ id: 1, en: 'Demand slopes down.' },
	{ id: 2, en: 'Supply slopes up.' },
	{ id: 3, en: 'They meet at equilibrium.' }
];
const ref = (a: number, b: number, exact?: string): SessionRef => ({
	kind: 'session',
	sid: 's_0123456789ab',
	seq: [a, b],
	...(exact ? { quote: { exact } } : {})
});

test('位置对、原话对 → 那一行', () => {
	assert.equal(locateRow(ref(2, 2, 'Supply slopes up.'), rows, 0), 2);
});

test('接回的课：服务端句号减 seq_base', () => {
	assert.equal(locateRow(ref(42, 42, 'Supply slopes up.'), rows, 40), 2);
});

test('原话挪了位置 → 跟着原话走', () => {
	assert.equal(locateRow(ref(1, 1, 'They meet at equilibrium.'), rows, 0), 3);
});

test('原话对不上 / 不在屏上 / 没引文时只看位置', () => {
	assert.equal(locateRow(ref(2, 2, 'Prices are sticky.'), rows, 0), null);
	assert.equal(locateRow(ref(9, 9), rows, 0), null);
	assert.equal(locateRow(ref(3, 3), rows, 0), 3);
});
