// lib/record/jump.ts：「上节原话」的地址与课后页读回句号（两头对得上）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { afterHref, seqFromHash } from '../../src/lib/record/jump.ts';

test('afterHref → 课后页地址；seqFromHash 读回同一个句号', () => {
	const href = afterHref({ kind: 'session', sid: 's_3f9a1c2e7b40', seq: [847, 849] });
	assert.equal(href, '/after?session=s_3f9a1c2e7b40#l847');
	assert.equal(seqFromHash(new URL(href, 'https://x.test').hash), 847);
	assert.equal(afterHref({ kind: 'session', sid: 'web-20261216-101500-abcdef', seq: [3, 3] }),
		'/after?session=web-20261216-101500-abcdef#l3');
});

test('seqFromHash 只认 #l<正整数>', () => {
	for (const h of ['', '#', '#top', '#l', '#l0', '#l012', '#l12x', '#L12', 'l12', '#l1234567890'])
		assert.equal(seqFromHash(h), null, h);
	assert.equal(seqFromHash('#l1'), 1);
});
