// web/tests/live/back-ask.test.ts —— lib/live/back-ask.ts 的离线自测。
//
// 钉的判据（2026-11-30 boluo 第 1 节被误收的回归）：
//   · 离开期间字幕在涨、音频帧连续 → 不问（切窗口看课件 ≠ 合盖）；
//   · 离开期间帧断档 ≥30 s（合盖 / 睡眠）→ 问（why=slept）；
//   · 离开期间帧连续但一个字没出 → 问（why=no-text）；
//   · 离开 <90 s → 不问。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createBackAsk } from '../../src/lib/live/back-ask.ts';

const T0 = 1_700_000_000_000;

function setup() {
	let nowMs = T0;
	const b = createBackAsk({ now: () => nowMs });
	const at = (s: number) => {
		nowMs = T0 + s * 1000;
	};
	/** 从 a 秒到 b 秒每 0.1 s 喂一帧；textAt(s) 给出该时刻的文字计数 */
	const frames = (a: number, z: number, textAt: (s: number) => number) => {
		for (let s = a; s <= z; s += 0.1) {
			at(s);
			b.frame(textAt(s));
		}
	};
	return { b, at, frames };
}

test('boluo 回归：离开 27 min、字幕一直在涨 → 不问', () => {
	const { b, at, frames } = setup();
	frames(0, 250, (s) => Math.floor(s / 7));
	at(251);
	b.hidden();
	frames(251, 1857, (s) => Math.floor(s / 7));
	at(1857);
	assert.deepEqual(b.shown(), { ask: false, why: 'text-flowing' });
});

test('合盖睡了 10 min（帧断档）→ 问 slept', () => {
	const { b, at, frames } = setup();
	frames(0, 300, (s) => Math.floor(s / 7));
	at(300);
	b.hidden();
	frames(300, 305, () => 43);
	// 305 → 905 没有帧（系统睡了）；醒来先回前台、帧还没来
	at(905);
	const v = b.shown();
	assert.equal(v.ask, true);
	assert.equal(v.ask && v.why, 'slept');
	assert.equal(v.ask && v.awayS, 605);
});

test('合盖醒来帧先到、再回前台：断档照样算', () => {
	const { b, at, frames } = setup();
	frames(0, 100, () => 5);
	at(100);
	b.hidden();
	frames(700, 702, () => 5);
	at(702);
	assert.equal(b.shown().ask, true);
});

test('后台 3 min 帧连续但一个字没出 → 问 no-text', () => {
	const { b, at, frames } = setup();
	frames(0, 60, (s) => Math.min(50, Math.floor(s)));
	at(60);
	b.hidden();
	frames(60, 240, () => 50);
	at(240);
	const v = b.shown();
	assert.equal(v.ask, true);
	assert.equal(v.ask && v.why, 'no-text');
});

test('离开不到 90 s → 不问', () => {
	const { b, at, frames } = setup();
	frames(0, 10, () => 0);
	at(10);
	b.hidden();
	at(99);
	assert.deepEqual(b.shown(), { ask: false, why: 'short' });
});

test('没藏过就 shown → 不问；重复 hidden 不重置起点', () => {
	const { b, at } = setup();
	at(5);
	assert.deepEqual(b.shown(), { ask: false, why: 'short' });
	at(10);
	b.hidden();
	at(50);
	b.hidden();
	at(200);
	assert.equal(b.shown().ask, true);
});

test('置顶小窗开着、课上安静 3 min（一个字没出）→ 不问：人在盯小窗', () => {
	const { b, at } = setup();
	at(60);
	b.frame(50, true);
	b.hidden();
	for (let s = 60; s <= 240; s += 0.1) {
		at(s);
		b.frame(50, true);
	}
	at(240);
	assert.deepEqual(b.shown(), { ask: false, why: 'pip' });
});

test('置顶小窗开着但合盖睡了 → 照样问 slept', () => {
	const { b, at } = setup();
	at(60);
	b.frame(50, true);
	b.hidden();
	at(61);
	b.frame(50, true);
	at(700);
	const v = b.shown();
	assert.equal(v.ask && v.why, 'slept');
});
