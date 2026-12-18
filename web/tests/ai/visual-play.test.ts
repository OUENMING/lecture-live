// lib/visual/play.ts 的判据：起止值准、单调、取消后不再写、减少动态效果下只跳 5 档。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ease, runPlay } from '../../src/lib/visual/play.ts';

function fakeClock() {
	let t = 0;
	let q: (() => void)[] = [];
	return {
		now: () => t,
		frame: (cb: () => void) => (q.push(cb), q.length),
		cancelFrame: () => (q = []),
		advance(ms: number) {
			t += ms;
			const run = q;
			q = [];
			run.forEach((f) => f());
		}
	};
}

test('ease：0→0、1→1、单调不减', () => {
	assert.equal(ease(0), 0);
	assert.equal(ease(1), 1);
	let last = -1;
	for (let i = 0; i <= 100; i++) {
		const v = ease(i / 100);
		assert.ok(v >= last);
		last = v;
	}
});

test('走完一遍：第一帧是 from、最后是 to、中间单调、done 只调一次', () => {
	const c = fakeClock();
	const seen: number[] = [];
	let done = 0;
	runPlay({ from: 70, to: 120, set: (v) => seen.push(v), done: () => done++, ms: 1000, ...c });
	for (let i = 0; i < 70; i++) c.advance(16);
	assert.equal(seen[0], 70);
	assert.equal(seen.at(-1), 120);
	for (let i = 1; i < seen.length; i++) assert.ok(seen[i] >= seen[i - 1]);
	assert.equal(done, 1);
});

test('用户一碰就停：取消后不再写值', () => {
	const c = fakeClock();
	const seen: number[] = [];
	const stop = runPlay({ from: 0, to: 10, set: (v) => seen.push(v), ms: 1000, ...c });
	c.advance(300);
	stop();
	const n = seen.length;
	c.advance(1000);
	assert.equal(seen.length, n);
	assert.ok(seen.at(-1)! < 10);
});

test('减少动态效果：只出现 from + 5 档', () => {
	const c = fakeClock();
	const seen = new Set<number>();
	runPlay({ from: 0, to: 10, set: (v) => seen.add(v), reduced: true, ...c });
	for (let i = 0; i < 200; i++) c.advance(16);
	assert.deepEqual([...seen].sort((a, b) => a - b), [0, 2, 4, 6, 8, 10]);
});
