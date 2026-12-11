// web/tests/session/pause.test.ts —— LiveSession 的暂停 / 续上接线（假核心 / 假识别 / 假麦克风，不碰 Python、不碰网络）。
//
// 判据（2026-12-11 Owen：「点了暂停整条链路，再点恢复续接」）：
//   · 暂停：关麦克风 → 识别流收口（asr.pause）→ 手上半句 flush → status=paused；暂停中不发音频；
//   · 续上：asr.resume → 重开麦克风 → 帧序号接着暂停前往后数 → status 回到在听；
//   · 暂停中下课照常收尾；重复点 / 没开课点都不出事。
import './runes.ts';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LiveSession } from '../../src/lib/session/live.svelte.ts';
import type { AsrClient, AsrConn } from '../../src/lib/asr/index.ts';
import type { Core } from '../../src/lib/core/index.ts';
import type { ViewState } from '../../src/lib/state/viewstate.ts';
import type { AudioFrame, AudioSource } from '../../src/lib/audio/index.ts';

function setup() {
	const log: string[] = [];
	let onView: ((vs: ViewState) => void) | null = null;
	let rev = 0;
	const ticks: number[] = [];
	const core: Core = {
		ready: async () => {},
		feed: () => {},
		tick: (seq) => {
			ticks.push(seq);
		},
		flush: () => {
			log.push('flush');
			// 真核心 flush 后回一版快照（LiveSession 等它落地）
			queueMicrotask(() => onView?.({ rev: ++rev, rows: [], status: {}, course: '', elapsed_s: 0 }));
		},
		dispose: () => {},
		onView: (cb) => {
			onView = cb;
		}
	};
	let state: AsrConn = 'open';
	let sent = 0;
	const asr: AsrClient = {
		send: () => {
			sent += 1;
		},
		onMessage: () => {},
		close: () => {
			log.push('asr.close');
			state = 'closed';
		},
		pause: async () => {
			log.push('asr.pause');
			state = 'paused';
			await new Promise((r) => setTimeout(r, 5));
		},
		resume: () => {
			log.push('asr.resume');
			state = 'open';
		},
		get state() {
			return state;
		}
	};
	let cb: ((f: AudioFrame) => void) | null = null;
	let micOn = false;
	let micFail = false;
	const audio: AudioSource = {
		start: async (onFrame) => {
			if (micFail) throw new Error('denied');
			log.push('mic.start');
			cb = onFrame;
			micOn = true;
		},
		stop: () => {
			log.push('mic.stop');
			cb = null;
			micOn = false;
		},
		level: 0.5
	};
	/** 麦克风开着才真的有帧（和浏览器一样：stop 之后 worklet 不再 post） */
	const frames = (n: number, from = 0) => {
		for (let i = 0; i < n; i++) cb?.({ seq: from + i, pcm: new ArrayBuffer(3200) } as AudioFrame);
	};
	const s = new LiveSession({ audio, core, asr, getKey: async () => 'k' });
	return { s, log, ticks, frames, sent: () => sent, mic: () => micOn, failMic: (v = true) => (micFail = v) };
}

test('暂停：关麦 → 识别收口 → flush 手上半句 → status=paused；暂停中不发音频', async () => {
	const t = setup();
	await t.s.start();
	t.frames(3);
	assert.equal(t.s.status, 'listening');
	await t.s.pause();
	assert.deepEqual(t.log.slice(-3), ['mic.stop', 'asr.pause', 'flush'], '顺序：先关麦，再收口，最后 flush');
	assert.equal(t.s.status, 'paused');
	assert.equal(t.s.paused, true);
	assert.equal(t.mic(), false, '麦克风关了（标签页的麦克风灯灭）');
	const before = t.sent();
	t.frames(5);
	assert.equal(t.sent(), before, '暂停中一帧都不发');
});

test('续上：asr.resume → 重开麦克风 → 帧序号接着往后数 → 回到在听', async () => {
	const t = setup();
	await t.s.start();
	t.frames(4); // seq 0..3
	await t.s.pause();
	await t.s.resume();
	assert.deepEqual(t.log.slice(-2), ['mic.start', 'asr.resume'], '先起麦，再开流');
	assert.equal(t.s.paused, false);
	t.frames(2); // 麦克风重开后又从 0 数
	assert.deepEqual(t.ticks.slice(-2), [4, 5], '核心看到的序号单调，不倒回 0');
	assert.equal(t.s.status, 'listening');
});

test('暂停中下课：照常收尾（关识别、状态 ended），不再 flush 出重复句以外的东西', async () => {
	const t = setup();
	await t.s.start();
	await t.s.pause();
	await t.s.end();
	assert.equal(t.s.status, 'ended');
	assert.equal(t.s.paused, false, '下课后界面不再按暂停画');
	assert.ok(t.log.includes('asr.close'));
	await t.s.resume();
	assert.equal(t.s.status, 'ended', '下课后点继续不复活');
});

test('重复点暂停只收口一次；收口还没完就点继续 → 等收口做完再续', async () => {
	const t = setup();
	await t.s.start();
	const p1 = t.s.pause();
	const p2 = t.s.pause();
	const r = t.s.resume(); // 收口中途点继续
	await Promise.all([p1, p2, r]);
	assert.equal(t.log.filter((x) => x === 'asr.pause').length, 1);
	assert.ok(t.log.indexOf('asr.resume') > t.log.indexOf('flush'), '续上排在收口（flush）之后');
	assert.equal(t.s.status, 'listening');
});

test('没开课就点暂停：什么都不做', async () => {
	const t = setup();
	await t.s.pause();
	assert.equal(t.log.length, 0, '没关麦、没收口');
	assert.notEqual(t.s.status, 'paused');
});

test('续上时麦克风打不开：留在暂停态 + 中文提示，识别流不动；允许后再点继续就能续上', async () => {
	const t = setup();
	await t.s.start();
	await t.s.pause();
	t.failMic(true);
	await t.s.resume();
	assert.equal(t.s.status, 'paused');
	assert.equal(t.s.paused, true);
	assert.match(t.s.message, /麦克风/);
	assert.ok(!t.log.includes('asr.resume'), '麦没起来就不开新流（不领 key、不计费）');
	t.failMic(false);
	await t.s.resume();
	assert.equal(t.s.status, 'listening');
	assert.equal(t.s.message, '');
	assert.deepEqual(t.log.slice(-2), ['mic.start', 'asr.resume'], '先起麦，再开流');
});
