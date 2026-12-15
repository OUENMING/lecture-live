// `lib/live/warm.ts`：开课前预热的判据 —— 接手交出同一对、只交一次、热坏了不交、没人接手按时放掉、
// 课名在接手时才定（核心每版快照现读）。真 Worker 不进测试：工厂全注入假件。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createWarmer, WARM_IDLE_MS } from '../../src/lib/live/warm.ts';

function rig(opts: { coreFails?: boolean; promptThrows?: boolean } = {}) {
	const made = { core: 0, prompt: 0, coreDisposed: 0, promptDisposed: 0 };
	let courseOf: (() => string) | null = null;
	let clock = 1_000;
	const timers = new Map<number, () => void>();
	let nextTimer = 1;
	const w = createWarmer({
		makeCore: (course) => {
			made.core++;
			courseOf = course;
			return {
				ready: () => (opts.coreFails ? Promise.reject(new Error('boot')) : Promise.resolve()),
				feed() {},
				tick() {},
				flush() {},
				onView() {},
				dispose: () => {
					made.coreDisposed++;
				}
			};
		},
		makePrompt: () => {
			if (opts.promptThrows) throw new Error('no worker');
			made.prompt++;
			return {
				ready: () => Promise.resolve(),
				dispose: () => {
					made.promptDisposed++;
				}
			} as unknown as ReturnType<Parameters<typeof createWarmer>[0]['makePrompt']>;
		},
		now: () => clock,
		setTimer: (f, ms) => {
			assert.equal(ms, WARM_IDLE_MS);
			const id = nextTimer++;
			timers.set(id, f);
			return id;
		},
		clearTimer: (t) => {
			timers.delete(t as number);
		}
	});
	return {
		w,
		made,
		timers,
		course: () => courseOf?.() ?? null,
		advance: (ms: number) => {
			clock += ms;
		},
		fireTimers: () => {
			for (const [id, f] of [...timers]) {
				timers.delete(id);
				f();
			}
		}
	};
}

const tick = () => new Promise((r) => setTimeout(r, 0));

test('没预热：take 给 null，什么都不造', () => {
	const r = rig();
	assert.equal(r.w.take('ECON'), null);
	assert.equal(r.made.core, 0);
});

test('预热后接手：交出同一对、带年龄，课名接手时才定；只交一次', async () => {
	const r = rig();
	r.w.prewarm();
	r.w.prewarm(); // 幂等：不造第二份
	assert.equal(r.made.core, 1);
	assert.equal(r.made.prompt, 1);
	assert.equal(r.course(), '');
	await tick();
	r.advance(4_000);
	const got = r.w.take('ECON10770');
	assert.ok(got);
	assert.equal(got.age_ms, 4_000);
	assert.equal(r.course(), 'ECON10770');
	assert.equal(r.timers.size, 0, '接手后不再按时放掉（归调用方了）');
	assert.equal(r.made.coreDisposed, 0);
	assert.equal(r.w.take('ECON10770'), null, '只交一次');
});

test('核心 boot 失败：接手时丢掉（释放两份）、给 null，开课照旧现造', async () => {
	const r = rig({ coreFails: true });
	r.w.prewarm();
	await tick();
	assert.equal(r.w.take('X'), null);
	assert.equal(r.made.coreDisposed, 1);
	assert.equal(r.made.promptDisposed, 1);
});

test('没人接手：到点放掉两份；之后 take 给 null、再预热会重造', () => {
	const r = rig();
	r.w.prewarm();
	r.fireTimers();
	assert.equal(r.made.coreDisposed, 1);
	assert.equal(r.made.promptDisposed, 1);
	assert.equal(r.w.take('X'), null);
	r.w.prewarm();
	assert.equal(r.made.core, 2);
});

test('再次预热只续期：旧倒计时撤掉，只剩一个', () => {
	const r = rig();
	r.w.prewarm();
	r.w.prewarm();
	assert.equal(r.timers.size, 1);
});

test('提示词 Worker 造不出来：放掉造了一半的核心，不留半份', () => {
	const r = rig({ promptThrows: true });
	r.w.prewarm();
	assert.equal(r.made.core, 1);
	assert.equal(r.made.coreDisposed, 1);
	assert.equal(r.w.take('X'), null);
});

test('drop：主动放掉', () => {
	const r = rig();
	r.w.prewarm();
	r.w.drop();
	assert.equal(r.made.coreDisposed, 1);
	assert.equal(r.timers.size, 0);
	assert.equal(r.w.take('X'), null);
});
