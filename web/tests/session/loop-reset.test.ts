// web/tests/session/loop-reset.test.ts —— LiveSession 的「复读环自愈」接线（假核心 / 假识别，不碰 Python、不碰网络）。
//
// 判据（2026-11-30）：整句附和词扎堆 → 调 `asr.restart()` 一次、发一次 `onLoopReset`；
// 重开只发生一次（冷却）；重开后新流从 0 数的时间戳接回本课时间轴（core-py 的水位线是绝对毫秒）。
import './runes.ts';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LiveSession } from '../../src/lib/session/live.svelte.ts';
import type { AsrClient, AsrConn } from '../../src/lib/asr/index.ts';
import type { Core } from '../../src/lib/core/index.ts';
import type { ViewState, Row } from '../../src/lib/state/viewstate.ts';
import type { AudioSource } from '../../src/lib/audio/index.ts';

function fakeCore() {
	let onView: ((vs: ViewState) => void) | null = null;
	let rev = 0;
	const core: Core = {
		ready: async () => {},
		feed: () => {},
		tick: () => {},
		flush: () => {},
		dispose: () => {},
		onView: (cb) => {
			onView = cb;
		}
	};
	/** 一次性推一版快照（rows 全给，与真核心一样每次都是完整一份） */
	const push = (rows: Row[]) => {
		rev += 1;
		onView?.({ rev, rows, status: {}, course: '', elapsed_s: 0 });
	};
	const row = (seg: number, en: string, t_s = 0): Row => ({
		id: `f${seg}`,
		kind: 'final',
		en,
		zh: '',
		zh_state: 'none',
		seg,
		t_s,
		terms: []
	});
	return { core, push, row };
}

function fakeAsr() {
	let state: AsrConn = 'open';
	let restarts = 0;
	const client: AsrClient = {
		send: () => {},
		onMessage: () => {},
		close: () => {
			state = 'closed';
		},
		restart: () => {
			restarts += 1;
		},
		get state() {
			return state;
		}
	};
	return { client, count: () => restarts };
}

function fakeAudio(): AudioSource {
	return {
		start: async (onFrame) => {
			void onFrame;
		},
		stop: () => {},
		level: 0
	};
}

async function setup(withRestart = true) {
	const f = fakeCore();
	const a = fakeAsr();
	let resets = 0;
	const asr: AsrClient = withRestart ? a.client : { ...a.client, restart: undefined };
	const s = new LiveSession({
		audio: fakeAudio(),
		core: f.core,
		asr,
		getKey: async () => 'k',
		onLoopReset: () => {
			resets += 1;
		}
	});
	await s.start();
	return { s, push: f.push, row: f.row, restarts: a.count, resets: () => resets };
}

test('整句附和词扎堆 → restart 一次 + onLoopReset 一次（冷却内不重复）', async () => {
	const { push, row, restarts, resets } = await setup();
	for (let i = 1; i <= 20; i++) push([row(i, 'Yeah.', i)]);
	assert.equal(restarts(), 1, '20 句 Yeah. 只该触发一次（其余被 300 s 冷却挡住）');
	assert.equal(resets(), 1, 'onLoopReset 也该只发一次');
});

test('正常课堂（句子夹着 yeah / 真内容）不触发', async () => {
	const { push, row, restarts } = await setup();
	// 每句都不一样（2026-12-02 起同一整句 60 s 内重复 ≥12 次也算复读环，见 loop-guard.ts）
	for (let i = 1; i <= 40; i++) push([row(i, `Yeah, so the multiplier shifts curve ${i} upward.`, i)]);
	assert.equal(restarts(), 0);
});

test('客户端没有 restart 能力（磁带）时只记账不炸', async () => {
	const { push, row, restarts, resets } = await setup(false);
	for (let i = 1; i <= 20; i++) push([row(i, 'Okay.', i)]);
	assert.equal(restarts(), 0);
	assert.equal(resets(), 0, '没重开就不该发 asr_loop_reset');
});

test('硬切计数（2026-12-08）：按 gate / hard 分开数，同一句不重复数，按句号封的不算', async () => {
	const { s, push, row } = await setup(false);
	assert.deepEqual(s.caps(), { gate: 0, hard: 0, segs: [] });
	push([row(1, 'Normal sentence.'), { ...row(2, 'no punctuation at all for a long while'), cut: 'gate' }]);
	push([row(1, 'Normal sentence.'), { ...row(2, 'no punctuation at all for a long while'), cut: 'gate' }, { ...row(3, 'commas, commas, but no period'), cut: 'hard' }]);
	assert.deepEqual(s.caps(), { gate: 1, hard: 1, segs: [2, 3] });
});
