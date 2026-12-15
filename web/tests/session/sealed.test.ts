// web/tests/session/sealed.test.ts —— LiveSession 的 onSealed 接线（12-15 接回续号）：每封一句调一次，不重复、按封口顺序。
// 续号规则本身（noteSealed / resumeSeqBase）在 tests/live/resume.test.ts。
import './runes.ts';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LiveSession } from '../../src/lib/session/live.svelte.ts';
import type { Core } from '../../src/lib/core/index.ts';
import type { ViewState, Row } from '../../src/lib/state/viewstate.ts';

test('每封一句调一次 onSealed，快照重复带着旧句不重复调', async () => {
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
	const row = (seg: number): Row => ({ id: `f${seg}`, kind: 'final', en: `S${seg}.`, zh: '', zh_state: 'none', seg, t_s: seg, terms: [] });
	const push = (n: number) => onView?.({ rev: ++rev, rows: Array.from({ length: n }, (_, k) => row(k + 1)), status: {}, course: '', elapsed_s: 0 });
	const sealed: number[] = [];
	const s = new LiveSession({
		audio: { start: async () => {}, stop: () => {}, level: 0 },
		core,
		asr: { send: () => {}, onMessage: () => {}, close: () => {}, state: 'open' },
		getKey: async () => 'k',
		onSealed: (seg) => sealed.push(seg)
	});
	await s.start();
	push(1);
	push(2);
	push(2);
	push(3);
	assert.deepEqual(sealed, [1, 2, 3]);
});
