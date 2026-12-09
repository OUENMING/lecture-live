// lib/course/signature 的判据：与 P0 的 Python 口径逐数对（fixture 由
// docs/experiments/course-match-20261208/export_fixture.py 从真课语料导出），
// 加上截断 / 词尾容忍 / 边界这些口径细节的单元钉子。
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { test } from 'node:test';
import { SIG_MAX, sharedTerms, signature, similarity } from '../../src/lib/course/signature.ts';

const fixture = JSON.parse(
	readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixture.json'), 'utf8')
) as {
	sessions: { id: string; course: string; pool: Record<string, number>; lines: string[]; sig: Record<string, number> }[];
	pairs: { a: string; b: string; sim: number }[];
};

const EPS = 1e-9;

test('留一对拍：四节真课的签名逐数一致（各用自己的留一池，命中集、idf 权重、前 80 截断）', () => {
	for (const s of fixture.sessions) {
		const sig = signature(s.lines, s.pool);
		assert.deepEqual(Object.keys(sig).sort(), Object.keys(s.sig).sort(), s.id);
		for (const [w, v] of Object.entries(s.sig)) {
			assert.ok(Math.abs(sig[w] - v) < EPS, `${s.id} ${w}: ${sig[w]} vs ${v}`);
		}
	}
});

test('P0 对拍：两两相似度逐数一致', () => {
	const byId = new Map(fixture.sessions.map((s) => [s.id, s.sig] as const));
	for (const p of fixture.pairs) {
		const sim = similarity(byId.get(p.a)!, byId.get(p.b)!);
		assert.ok(Math.abs(sim - p.sim) < EPS, `${p.a}~${p.b}: ${sim} vs ${p.sim}`);
	}
});

test('空输入：没池 / 没句子都给空签名；两份空签名相似度 0', () => {
	assert.deepEqual(signature(['hello world'], {}), {});
	assert.deepEqual(signature([], fixture.sessions[0].pool), {});
	assert.equal(similarity({}, {}), 0);
});

test('命中边界：词尾 s / es 容忍，贴着词中不算命中，预筛是口径的一部分', () => {
	const pool = { curve: 1, class: 1, economy: 1 };
	assert.deepEqual(Object.keys(signature(['the curves bend'], pool)), ['curve']);
	assert.deepEqual(Object.keys(signature(['two classes today'], pool)), ['class']);
	assert.deepEqual(Object.keys(signature(['mycurve is not a word boundary'], pool)), []);
	// 预筛快路可能比正则更严（"lecture's" 词元带撇号，裸形不在词集里就跳过）——
	// P0 的 Python 同样跳过，两边一致就算「口径正确」，这里把它钉住。
	assert.deepEqual(Object.keys(signature(["the lecture's over"], { lecture: 1 })), []);
});

test('截断：按 idf 降序取前 80，平手按字典序', () => {
	const lines = Array.from({ length: 80 }, (_, i) => `t${i} present`);
	const pool: Record<string, number> = {};
	for (let i = 0; i < 100; i++) pool[`t${i}`] = 1; // 同权：全部平手 → 字典序前 80
	const sig = signature(lines, pool);
	assert.equal(Object.keys(sig).length, SIG_MAX);
	assert.equal(sig['t0'], 1);
	assert.equal(sig['t79'], 1);
	assert.equal(sig['t80'], undefined);
	// 权重不同的：高 idf 挤掉低 idf
	const pool2 = { ...pool, z: 5, t0: 0.5 };
	const sig2 = signature([...lines, 'z present'], pool2);
	assert.equal(sig2['z'], 5);
	assert.equal(sig2['t0'], undefined);
	assert.equal(sig2['t79'], 1);
});

test('similarity：加权 Jaccard = 交 min / 并 max', () => {
	const a = { x: 2, y: 3 };
	const b = { x: 1, z: 4 };
	// 交 {x}：min(2,1)=1；并 {x,y,z}：max(2,1)+3+4 = 9
	assert.ok(Math.abs(similarity(a, b) - 1 / 9) < EPS);
	assert.ok(Math.abs(similarity(a, a) - 1) < EPS);
});

test('sharedTerms：按 a 侧权重降序取前 3，平手字典序', () => {
	const a = { alpha: 1, beta: 2, gamma: 3, delta: 0.5 };
	const b = { alpha: 1, beta: 1, gamma: 1, other: 9 };
	assert.deepEqual(sharedTerms(a, b), ['gamma', 'beta', 'alpha']); // delta 不在 b 里
	assert.deepEqual(sharedTerms(a, b, 2), ['gamma', 'beta']);
	const ties = { m: 1, a: 1, z: 1 };
	assert.deepEqual(sharedTerms(ties, { ...ties }, 5), ['a', 'm', 'z']);
});
