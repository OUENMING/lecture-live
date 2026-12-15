// lib/record/ref.ts 跑共用判据 contracts/record-ref.cases.json（与根目录 tests/test_record_ref.py 同一份）。
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { asSessionRef, formatRef, parseRef, quoteFor, resolveRef, type Ref } from '../../src/lib/record/ref.ts';

const CASES = JSON.parse(readFileSync(new URL('../../../contracts/record-ref.cases.json', import.meta.url), 'utf8'));
type SessionRef = Extract<Ref, { kind: 'session' }>;

test('format ↔ parse 互逆', () => {
	for (const c of CASES.format) {
		assert.equal(formatRef(c.ref), c.uri);
		assert.deepEqual(parseRef(c.uri), c.ref);
	}
});

test('认不出的链接回 null', () => {
	for (const s of CASES.parse_bad) assert.equal(parseRef(s), null, s);
});

test('resolveRef：先位置、再引文、找不到就大声说', () => {
	for (const c of CASES.resolve) {
		const r = resolveRef(c.ref as SessionRef, CASES.lines);
		assert.deepEqual([r.status, r.seq], [c.status, c.seq], c.name);
	}
});

test('quoteFor：前后文各 ≤32 字、空白规整', () => {
	for (const c of CASES.quote) {
		assert.deepEqual(quoteFor(CASES.lines, c.a, c.b), { exact: c.exact, prefix: c.prefix, suffix: c.suffix });
	}
});

test('自己造的引文自己核得上', () => {
	const quote = quoteFor(CASES.lines, 2, 3)!;
	assert.equal(resolveRef({ kind: 'session', sid: 's', seq: [2, 3], quote }, CASES.lines).status, 'verified');
});

test('asSessionRef：summary.json 的 JSON 形收窄；坏形状回 null，超长引文 / 前后文丢掉', () => {
	const ok = { kind: 'session', sid: 's_0123456789ab', seq: [12, 14], t: [301.5, 322], quote: { exact: 'x y', prefix: 'p', suffix: 's' } };
	assert.deepEqual(asSessionRef(ok), ok);
	assert.equal(asSessionRef({ ...ok, seq: [14, 12] }), null);
	assert.equal(asSessionRef({ ...ok, seq: [0, 1] }), null);
	assert.equal(asSessionRef({ ...ok, sid: 'bad sid' }), null);
	assert.equal(asSessionRef({ ...ok, kind: 'doc' }), null);
	assert.equal(asSessionRef({ ...ok, t: [5] }), null);
	assert.equal(asSessionRef('cl:session/s_x#seq=1'), null);
	const long = asSessionRef({ ...ok, quote: { exact: 'a'.repeat(301) } });
	assert.equal(long?.quote, undefined, '引文超长 = 不带引文（位置还在）');
	assert.deepEqual(asSessionRef({ ...ok, quote: { exact: 'q', prefix: 'p'.repeat(33) } })?.quote, { exact: 'q' });
});
