import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createMeter, IDLE_SCALE, MIN_SCALE, WEIGHT } from '../../src/lib/ui/meter.ts';
import { METER_BARS, subLevels } from '../../src/lib/audio/mic.ts';

const db = (d: number) => 10 ** (d / 20);
const flat = (d: number) => WEIGHT.map(() => db(d));

test('切段：5 段各算各的 RMS，安静段是 0、满幅段是 1', () => {
	const s = new Int16Array(1600);
	for (let i = 640; i < 960; i++) s[i] = 32767; // 只有第 3 段（640..960）有声音
	const lv = subLevels(s.buffer, METER_BARS);
	assert.equal(lv.length, 5);
	assert.deepEqual(lv.map((x) => Math.round(x * 100) / 100), [0, 0, 1, 0, 0]);
	assert.deepEqual(subLevels(new ArrayBuffer(0), 5), [0, 0, 0, 0, 0]);
});

test('没麦克风：静止轮廓，按峰形摆，不随时间变', () => {
	const m = createMeter();
	const a = m.step(null);
	assert.deepEqual(a, WEIGHT.map((w) => w * IDLE_SCALE));
	assert.deepEqual(m.step(null), a);
});

test('没声音就不动：-60 dB 底噪即使参考电平降到最低，也全在最矮', () => {
	const m = createMeter();
	for (let i = 0; i < 600; i++) m.step(flat(-60)); // 一分钟底噪，参考电平早降到底
	assert.deepEqual(m.step(flat(-60)), WEIGHT.map(() => MIN_SCALE));
});

test('大声的课不顶满：-17 dB 平稳讲话时最高那根到顶，两边按峰形矮下去', () => {
	const m = createMeter();
	let h: number[] = [];
	for (let i = 0; i < 50; i++) h = m.step(flat(-17));
	assert.ok(Math.abs(h[2] - 1) < 1e-9, `中间那根 ${h[2]}`);
	assert.ok(h[0] < 0.6 && h[4] < 0.6, `两边 ${h[0]} ${h[4]}`);
	// 比参考电平低 15 dB 的一句（持续半秒，等慢落走完）：明显矮一截，但不是归零（旧版这里还是满格）
	let q: number[] = [];
	for (let i = 0; i < 6; i++) q = m.step(flat(-32));
	assert.ok(q[2] < 0.5 && q[2] > MIN_SCALE, `轻一点的一句 ${q[2]}`);
});

test('快升慢落：一下子到顶，落回去要几帧，每帧最多落 0.2', () => {
	const m = createMeter();
	for (let i = 0; i < 20; i++) m.step(flat(-20));
	const top = m.step(flat(-20))[2];
	const seq = [1, 2, 3].map(() => m.step(flat(-70))[2]);
	assert.ok(Math.abs(top - seq[0] - 0.2) < 1e-9 && seq[0] > seq[1] && seq[1] > seq[2]);
	assert.ok(Math.abs(m.step(flat(-20))[2] - top) < 1e-9, '再出声立刻回到顶');
});

test('各段不同：只有中间片段响时，不是整排一起跳', () => {
	const m = createMeter();
	for (let i = 0; i < 10; i++) m.step(flat(-20));
	for (let i = 0; i < 10; i++) m.step(flat(-70)); // 落回底
	const h = m.step([db(-70), db(-70), db(-20), db(-70), db(-70)]);
	assert.ok(h[2] > 0.9 && h[0] === MIN_SCALE && h[4] === MIN_SCALE, JSON.stringify(h));
});
