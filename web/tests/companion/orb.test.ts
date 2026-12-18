import { test } from 'node:test';
import assert from 'node:assert/strict';
import { CHARACTER_STATES } from '@aora-bot/engine';
import {
	IGNORE_LIMIT,
	awayLine,
	PEEK_GAP_MS,
	PEEK_INIT,
	chapterLine,
	closedChapters,
	orbFace,
	parsePeekMode,
	peekIgnored,
	peekOpened,
	peekPolicy,
	type PeekCtx,
	type PeekState
} from '../../src/lib/companion/orb.ts';
import type { SummaryChapter } from '../../src/lib/api/web-artifacts.ts';

const T = 10 * 60_000;
const ctx = (over: Partial<PeekCtx> = {}): PeekCtx => ({ now: T, mode: 'active', busy: false, ...over });
const ch = (idx: number, closed: boolean): SummaryChapter => ({
	idx, title: `T${idx}`, start_seq: 0, end_seq: 0, closed, summary: '', points: [], bullets: []
});

test('平常：冒一行，记下时刻、清掉小点', () => {
	const r = peekPolicy({ ...PEEK_INIT, unread: 2 }, ctx());
	assert.deepEqual(r.verdict, { act: 'show', last: false });
	assert.equal(r.state.lastShownAt, T);
	assert.equal(r.state.unread, 0);
});

test('安静：不冒也不记点', () => {
	const r = peekPolicy(PEEK_INIT, ctx({ mode: 'quiet' }));
	assert.deepEqual(r.verdict, { act: 'drop' });
	assert.deepEqual(r.state, PEEK_INIT);
});

test('只亮点 / 忙着（打字、弹窗、面板）：记成小点', () => {
	for (const c of [ctx({ mode: 'dot' }), ctx({ busy: true })]) {
		const r = peekPolicy(PEEK_INIT, c);
		assert.deepEqual(r.verdict, { act: 'dot' });
		assert.equal(r.state.unread, 1);
		assert.equal(r.state.lastShownAt, null);
	}
});

test('两次冒泡至少隔 PEEK_GAP_MS：近了只亮点，到点再冒', () => {
	const s: PeekState = { ...PEEK_INIT, lastShownAt: T - PEEK_GAP_MS + 1 };
	assert.deepEqual(peekPolicy(s, ctx()).verdict, { act: 'dot' });
	assert.deepEqual(peekPolicy({ ...s, lastShownAt: T - PEEK_GAP_MS }, ctx()).verdict, { act: 'show', last: false });
});

test('连着没理够 IGNORE_LIMIT 次：说一次「之后只亮点」，之后只亮点；点开过就恢复', () => {
	let s = PEEK_INIT;
	for (let i = 0; i < IGNORE_LIMIT; i++) s = peekIgnored(s);
	const first = peekPolicy(s, ctx());
	assert.deepEqual(first.verdict, { act: 'show', last: true });
	const later = peekPolicy(peekIgnored(first.state), ctx({ now: T + 2 * PEEK_GAP_MS }));
	assert.deepEqual(later.verdict, { act: 'dot' });
	const back = peekPolicy(peekOpened(later.state), ctx({ now: T + 4 * PEEK_GAP_MS }));
	assert.deepEqual(back.verdict, { act: 'show', last: false });
	assert.equal(peekOpened(later.state).unread, 0);
});

test('没理不到上限：照常冒', () => {
	let s = PEEK_INIT;
	for (let i = 0; i < IGNORE_LIMIT - 1; i++) s = peekIgnored(s);
	assert.deepEqual(peekPolicy(s, ctx()).verdict, { act: 'show', last: false });
});

test('设置值：认不出来的当「主动」', () => {
	assert.equal(parsePeekMode('dot'), 'dot');
	assert.equal(parsePeekMode('quiet'), 'quiet');
	assert.equal(parsePeekMode(null), 'active');
	assert.equal(parsePeekMode('loud'), 'active');
});

test('哪章刚讲完：第一次读到的已闭合章不算；之后 false→true 和新出现就闭合的算', () => {
	const a = closedChapters(null, [ch(0, true), ch(1, false)]);
	assert.deepEqual(a.fresh, []);
	const b = closedChapters(a.seen, [ch(0, true), ch(1, true), ch(2, false)]);
	assert.deepEqual(b.fresh.map((c) => c.idx), [1]);
	const c = closedChapters(b.seen, [ch(0, true), ch(1, true), ch(2, true), ch(3, true), ch(4, false)]);
	assert.deepEqual(c.fresh.map((x) => x.idx), [2, 3]);
	assert.deepEqual(closedChapters(c.seen, [ch(0, true), ch(1, true), ch(2, true), ch(3, true)]).fresh, []);
});

test('那一行：章号从 1 数', () => {
	assert.equal(chapterLine({ idx: 2, title: '需求弹性' }), '第 3 章讲完：需求弹性');
});

test('小球的脸：断网 / 出错只灰掉；暂停睡、没声犯困、冒泡提醒、小点好奇、平常在听；都是引擎认得的状态', () => {
	const cases: [Parameters<typeof orbFace>[0], ReturnType<typeof orbFace>][] = [
		[{ status: 'reconnecting', peeking: true, unread: true }, { face: 'idle', gray: true }],
		[{ status: 'error', peeking: false, unread: false }, { face: 'idle', gray: true }],
		[{ status: 'paused', peeking: true, unread: false }, { face: 'sleeping', gray: false }],
		[{ status: 'silent', peeking: false, unread: false }, { face: 'drowsy', gray: false }],
		[{ status: 'listening', peeking: true, unread: true }, { face: 'notifying', gray: false }],
		[{ status: 'listening', peeking: false, unread: true }, { face: 'curious', gray: false }],
		[{ status: 'listening', peeking: false, unread: false }, { face: 'listening', gray: false }],
		[{ status: undefined, peeking: false, unread: false }, { face: 'listening', gray: false }]
	];
	for (const [sig, want] of cases) {
		assert.deepEqual(orbFace(sig), want, JSON.stringify(sig));
		assert.ok((CHARACTER_STATES as readonly string[]).includes(want.face));
	}
});

test('离开回来那一行：一章没错过不冒；分钟向上取整；连着几章写成区间', () => {
	assert.equal(awayLine(10 * 60_000, []), null);
	assert.equal(awayLine(30_000, [2]), '你离开 1 分钟，错过第 3 章');
	assert.equal(awayLine(4 * 60_000 + 1, [3, 2, 4]), '你离开 5 分钟，错过第 3–5 章');
});
