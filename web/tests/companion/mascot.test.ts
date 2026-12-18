import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ALL_COLOR_IDS, CHARACTER_STATES } from '@aora-bot/engine';
import { COLOR_KEY, DEFAULT_COLOR, MASCOT_COLORS, deskFace, parseColor, pokeReaction, type MascotFace } from '../../src/lib/companion/mascot.ts';
import type { Greeting } from '../../src/lib/desk/greet.ts';

const WHYS: Greeting['why'][] = ['loading', 'now', 'due', 'today', 'back', 'weekend', 'week', 'first', 'ask'];

test('首页每种问候都有一张脸，且是引擎认得的状态', () => {
	for (const why of WHYS) assert.ok((CHARACTER_STATES as readonly string[]).includes(deskFace(why)), why);
});

test('脸跟着那句话走：该上课兴奋、有截止提醒、第一次好奇、默认和加载平常脸', () => {
	const want: Record<Greeting['why'], MascotFace> = {
		now: 'excited', due: 'notifying', first: 'curious', back: 'happy', today: 'proud',
		week: 'humming', weekend: 'playful', ask: 'idle', loading: 'idle'
	};
	for (const why of WHYS) assert.equal(deskFace(why), want[why], why);
});

test('截止提醒不用带红色感叹号的 alerting（全站不用彩色强调）', () => {
	assert.notEqual(deskFace('due'), 'alerting');
});

test('换色只有 6 个 Aora 自带色，默认奶黄排第一', () => {
	assert.deepEqual(MASCOT_COLORS.map((c) => c.id), ['butter', 'blush', 'sky', 'lilac', 'meadow', 'cream']);
	assert.equal(DEFAULT_COLOR, 'butter');
	for (const c of MASCOT_COLORS) assert.ok((ALL_COLOR_IDS as readonly string[]).includes(c.id), c.id);
	assert.equal(COLOR_KEY, 'cl.orb.color');
});

test('存的颜色：认得的原样用；没存 / 不认识 / 引擎有但不在预设里 → 奶黄', () => {
	assert.equal(parseColor('sky'), 'sky');
	assert.equal(parseColor(null), 'butter');
	assert.equal(parseColor('#ff0000'), 'butter');
	assert.equal(parseColor('lemon'), 'butter');
});

const isState = (f: string) => (CHARACTER_STATES as readonly string[]).includes(f);

test('戳一下：单戳轮着换反应，四下一轮，脸都是引擎认得的状态', () => {
	const faces = [1, 2, 3, 4, 5].map((n) => pokeReaction(n, 1).face);
	assert.deepEqual(faces, ['happy', 'laughing', 'shy', 'playful', 'happy']);
	for (let n = 1; n <= 8; n++) assert.ok(isState(pokeReaction(n, 1).face));
	assert.equal(pokeReaction(0, 1).face, 'happy'); // 不合法的计数不崩
});

test('连着戳越跳越高，第 5 下转两圈晕了，再戳只晕不动', () => {
	const h = [2, 3, 4].map((s) => pokeReaction(9, s));
	assert.ok(h.every((p) => p.face === 'excited' && p.move === 'bounce'));
	assert.ok(h[0].amount < h[1].amount && h[1].amount < h[2].amount && h[2].amount <= 1);
	assert.deepEqual(pokeReaction(9, 5), { face: 'confused', move: 'spin', amount: 2, ms: 2400 });
	for (const s of [6, 7, 20]) assert.equal(pokeReaction(9, s).move, 'none');
	assert.ok(isState('confused'));
});

test('每个反应都会回到原来的脸（有时长，且不超过 2.5 秒）', () => {
	for (let s = 1; s <= 7; s++) for (let n = 1; n <= 4; n++) {
		const p = pokeReaction(n, s);
		assert.ok(p.ms > 0 && p.ms <= 2500, `${n}/${s}`);
	}
});
