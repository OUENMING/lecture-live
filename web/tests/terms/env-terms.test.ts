// `lib/env.ts` 术语判据：单条上限对齐服务端 80（H13）、改名合并不吃展示用的 100 条上限（H14）。
// 全部假 localStorage，不连服务器。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { TERM_MAX_LEN, mergeTermsInto, parseTerms, termsText } from '../../src/lib/env.ts';

class FakeStorage {
	readonly map = new Map<string, string>();
	getItem(k: string): string | null {
		return this.map.get(k) ?? null;
	}
	setItem(k: string, v: string): void {
		this.map.set(k, String(v));
	}
	removeItem(k: string): void {
		this.map.delete(k);
	}
}

beforeEach(() => {
	(globalThis as unknown as { localStorage: FakeStorage }).localStorage = new FakeStorage();
});

test('H13：单条 >80 字不进术语表（服务端 TERM_MAX_LEN=80 且整段 400，本机留着就永远推不上云）', () => {
	const t80 = 'a'.repeat(TERM_MAX_LEN);
	const t81 = 'b'.repeat(TERM_MAX_LEN + 1);
	assert.deepEqual(parseTerms([t80, t81].join('\n')), [t80], '80 留、81 丢');
	assert.equal(TERM_MAX_LEN, 80, '与服务端 web-terms-core.js 的 TERM_MAX_LEN 一致');
});

test('H13：合并（改名并草稿术语）也按 80 字剔除，写进去的每条都推得上云', () => {
	const ok = 'c'.repeat(TERM_MAX_LEN);
	const tooLong = 'd'.repeat(TERM_MAX_LEN + 1);
	assert.equal(mergeTermsInto('ECON10770', [ok, tooLong].join('\n')), 1);
	assert.deepEqual(termsText('ECON10770').split('\n'), [ok]);
});

test('合并不删本机已存的长条（81–200 字是 1.3.0 前存下的，整体覆写时要原样留着）', () => {
	const old = 'e'.repeat(120);
	localStorage.setItem('cl.terms.econ10770', old);
	assert.equal(mergeTermsInto('ECON10770', 'fresh'), 1);
	assert.deepEqual(termsText('ECON10770').split('\n'), [old, 'fresh']);
});

test('H14：改名合并时 >100 条的课不截断（展示上限不是存储上限，服务端允许 500）', () => {
	const many = Array.from({ length: 150 }, (_, i) => `term${i}`);
	localStorage.setItem('cl.terms.econ10770', many.join('\n'));

	assert.equal(mergeTermsInto('ECON10770', 'brand new'), 1, '只新增 1 条');

	const after = termsText('ECON10770').split('\n');
	assert.equal(after.length, 151, '原有的 150 条一条都不能丢');
	assert.deepEqual(after.slice(0, 150), many);
	assert.equal(after[150], 'brand new');
});

test('H14：合并去重仍不分大小写，重复的不算新增', () => {
	localStorage.setItem('cl.terms.econ10770', 'Linear\nmatrix');
	assert.equal(mergeTermsInto('ECON10770', 'linear\nMATRIX\nvector'), 1);
	assert.deepEqual(termsText('ECON10770').split('\n'), ['Linear', 'matrix', 'vector']);
});
