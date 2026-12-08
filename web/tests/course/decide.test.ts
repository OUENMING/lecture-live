// lib/course/decide 的判据：三档（act / ask / none）边界、否定表剔除、未起名分组；
// 门槛常数与 P0 定案一致，并用 fixture 把 decide 的整条路和 Python 对一遍。
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { test } from 'node:test';
import { M_GAP, T_ACT, T_ASK, decide, groupUnnamed } from '../../src/lib/course/decide.ts';
import { similarity } from '../../src/lib/course/signature.ts';

const EPS = 1e-9;

test('门槛常数 = P0 定案（T_act=0.14、M=0.03、T_ask=0.14）', () => {
	assert.equal(T_ACT, 0.14);
	assert.equal(M_GAP, 0.03);
	assert.equal(T_ASK, 0.14);
});

const sig = (ws: Record<string, number>) => ws;

test('act：最像的课够高且比第二名高出 ≥ M → 直接归课，理由 = 共有前 3 术语', () => {
	const mine = sig({ a: 2, b: 3, c: 4, d: 5 });
	const sameCourse = sig({ a: 2, b: 3, c: 4, d: 5, e: 1 });
	const otherCourse = sig({ x: 1, y: 1 });
	const d = decide(mine, [
		{ course: 'FE', sig: sameCourse },
		{ course: 'IE3', sig: otherCourse }
	]);
	assert.equal(d.tier, 'act');
	assert.equal(d.course, 'FE');
	assert.deepEqual(d.candidates, []);
	assert.ok(d.reason.length <= 3 && d.reason.length > 0);
	assert.deepEqual(d.reason, ['d', 'c', 'b']); // 按 idf 降序的共有词
});

test('ask：够 T_ask 但缺口 < M → 不归课，给前 3 候选带分数', () => {
	const mine = sig({ a: 10 });
	const c1 = sig({ a: 10, p: 57 }); // sim = 10/67 ≈ 0.1493
	const c2 = sig({ a: 10, q: 58.5 }); // sim = 10/68.5 ≈ 0.1460，缺口 ≈ 0.0033 < M
	const d = decide(mine, [
		{ course: 'FE', sig: c1 },
		{ course: 'IE3', sig: c2 }
	]);
	assert.equal(d.tier, 'ask');
	assert.equal(d.course, null);
	assert.equal(d.candidates.length, 2);
	assert.equal(d.candidates[0].course, 'FE');
	assert.ok(Math.abs(d.candidates[0].score - similarity(mine, c1)) < EPS);
	assert.ok(Math.abs(d.candidates[1].score - similarity(mine, c2)) < EPS);
	assert.ok(d.candidates[0].score >= T_ACT); // 顶上够强，但第二名咬得太紧
	assert.ok(d.candidates[0].score - d.candidates[1].score < M_GAP);
});

test('none：最像的课都不到 T_ask → 先不动；others 空 / 课名空也走这条', () => {
	const mine = sig({ a: 1 });
	const weak = sig({ a: 1, z: 99 }); // sim ≈ 0.0099
	assert.equal(decide(mine, [{ course: 'FE', sig: weak }]).tier, 'none');
	assert.equal(decide(mine, []).tier, 'none');
	assert.equal(decide(mine, [{ course: '  ', sig: weak }]).tier, 'none'); // 空课名的节不参与判定
});

test('否定表：点过「不是」的课整门剔除（不分大小写 / 带空白），剔完没人就 none', () => {
	const mine = sig({ a: 2, b: 3 });
	const fe = sig({ a: 2, b: 3 });
	const ie3 = sig({ a: 2, b: 3, c: 1 }); // 拉黑 FE 后 IE3 能当上 act
	const others = [
		{ course: 'FE', sig: fe },
		{ course: 'IE3', sig: ie3 }
	];
	assert.equal(decide(mine, others, [' fe ']).course, 'IE3'); // 归到剩下的
	assert.equal(decide(mine, others, ['FE', 'ie3']).tier, 'none'); // 全拉黑
	const neg = decide(mine, others, ['FE']);
	assert.ok(neg.candidates.every((c) => c.course !== 'FE'));
});

test('每门课取与各节相似度的最大值，不是平均（P0 同口径）', () => {
	const mine = sig({ a: 10 });
	const strong = sig({ a: 10, p: 57 });
	const weak = sig({ a: 10, p: 5000 });
	const d = decide(mine, [
		{ course: 'FE', sig: weak },
		{ course: 'FE', sig: strong },
		{ course: 'IE3', sig: sig({ x: 1 }) }
	]);
	assert.equal(d.tier, 'act');
	assert.equal(d.course, 'FE');
	assert.equal(d.candidates.length, 0);
	// 平均会被 weak 拖到 T_act 之下（(0.002+0.149)/2 ≈ 0.076），act 说明取的是最大值
	assert.ok(similarity(mine, weak) < T_ACT && similarity(mine, strong) >= T_ACT);
});

// ---- P0 fixture 对拍：decide 整条路（act / none / 否定降档）与 Python 同数 ----
type Fixture = {
	sessions: { id: string; course: string; sig: Record<string, number> }[];
	decisions: {
		id: string;
		negatives: string[];
		expected: { tier: string; course: string | null; candidates: { course: string; score: number }[]; reason: string[] };
	};
};
const fixture = JSON.parse(
	readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), 'fixture.json'), 'utf8')
) as Fixture;

test('P0 对拍：三节真课的三档判定与否定降档逐数一致', () => {
	const byId = new Map(fixture.sessions.map((s) => [s.id, s] as const));
	for (const dc of fixture.decisions) {
		const me = byId.get(dc.id)!;
		const others = fixture.sessions
			.filter((s) => s.id !== dc.id)
			.map((s) => ({ course: s.course, sig: s.sig }));
		const got = decide(me.sig, others, dc.negatives);
		assert.equal(got.tier, dc.expected.tier, dc.id);
		assert.equal(got.course, dc.expected.course, dc.id);
		assert.equal(got.candidates.length, dc.expected.candidates.length, dc.id);
		got.candidates.forEach((c, i) => {
			assert.equal(c.course, dc.expected.candidates[i].course, dc.id);
			assert.ok(Math.abs(c.score - dc.expected.candidates[i].score) < EPS, dc.id);
		});
		assert.deepEqual(got.reason, dc.expected.reason, dc.id);
	}
});

test('groupUnnamed：≥3 节两两 ≥ T_ask 才成组；抱不上的单飞；组分数 = 最差一对', () => {
	const a = sig({ x: 1, y: 1, z: 1 });
	const near = (tag: string) => sig({ x: 1, y: 1, z: 1, [tag]: 0.5 }); // 与 a 相似度 ≈ 3/6.5 ≈ 0.46
	const far = sig({ totally: 1, different: 1 });
	const groups = groupUnnamed([
		{ id: 's1', sig: a },
		{ id: 's2', sig: near('n2') },
		{ id: 's3', sig: near('n3') },
		{ id: 's4', sig: far }
	]);
	assert.equal(groups.length, 1);
	assert.deepEqual(groups[0].ids, ['s1', 's2', 's3']);
	assert.ok(groups[0].score >= T_ASK);

	// 两两判据是真的：s2 与 s3 之间也必须 ≥ threshold，否则 s3 进不了组
	const lone = groupUnnamed([
		{ id: 's1', sig: sig({ x: 1 }) },
		{ id: 's2', sig: sig({ y: 1 }) },
		{ id: 's3', sig: sig({ z: 1 }) }
	]);
	assert.equal(lone.length, 0);

	// 不到 3 节不成组；阈值可以注入
	assert.equal(groupUnnamed([{ id: 'a', sig }, { id: 'b', sig: near('n') }]).length, 0);
	assert.equal(groupUnnamed([{ id: 'a', sig }, { id: 'b', sig: near('n') }, { id: 'c', sig: near('m') }], 0.9).length, 0);
});
