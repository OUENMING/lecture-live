// web/tests/live/loop-guard.test.ts —— lib/live/loop-guard.ts 的离线自测。
//
// 背景（2026-11-30 一位网页用户）：Soniox 在同一条流里越来越多地吐单独一句 "Yeah."
// （每分钟 7→24→100 句），同一份录音新开流复现不了 = 生成式解码器的自我强化复读环。
// 判据在这里钉死：60 s 窗口内整句附和词 ≥12 句 **且** ≥40% → 该重开流；触发后冷却 300 s。
//
// 时钟全注入（`now`），不碰 DOM / 定时器 —— 与 autoend 同一套写法。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createLoopGuard } from '../../src/lib/live/loop-guard.ts';

const T0 = 1_700_000_000_000;

function setup(opts: Parameters<typeof createLoopGuard>[0] = {}) {
	let nowMs = T0;
	const g = createLoopGuard({ now: () => nowMs, ...opts });
	/** 在 s 秒（相对 T0）时喂一句；返回是否触发 */
	const say = (s: number, en: string) => {
		nowMs = T0 + s * 1000;
		return g.final(en);
	};
	const at = (s: number) => {
		nowMs = T0 + s * 1000;
	};
	return { g, say, at };
}

/** 在窗口里喂 n 句 "Yeah."（每句间隔 step 秒，⊂ 60 s） */
function feedYeah(say: (s: number, en: string) => boolean, n: number, from = 0, step = 1): boolean[] {
	const out: boolean[] = [];
	for (let i = 0; i < n; i++) out.push(say(from + i * step, 'Yeah.'));
	return out;
}

test('11 句附和词不触发，第 12 句触发（阈值边界）', () => {
	const { say } = setup();
	const fired = feedYeah(say, 11);
	assert.deepEqual(
		fired.filter(Boolean),
		[],
		'11 句不该触发'
	);
	assert.equal(say(12, 'Yeah.'), true, '第 12 句（60 s 内）该触发');
});

test('占比不足 40%：12 句附和词夹在大量真话里不触发', () => {
	const { say } = setup();
	let s = 0;
	const fired: boolean[] = [];
	// 先 20 句真话，再 12 组「一句附和 + 一句真话」：第 12 句附和时 12/44 = 27%
	for (let i = 0; i < 20; i++) fired.push(say(s++, 'The multiplier shifts the curve upward.'));
	let yeah = 0;
	for (let k = 0; k < 12; k++) {
		yeah += 1;
		fired.push(say(s++, 'Yeah.'));
		fired.push(say(s++, 'The multiplier shifts the curve upward.'));
	}
	assert.equal(yeah, 12);
	assert.deepEqual(fired.filter(Boolean), [], '12 句附和词但只占 27%，不该触发');

	// 边界含等号：18 句真话 + 11 句附和 = 29 句 → 37.9% 不触发；第 12 句 → 12/30 = 40% 整 → 触发
	const { say: say2 } = setup();
	for (let i = 0; i < 18; i++) say2(i, 'Real lecture sentence number one.');
	assert.equal(say2(20, 'Yeah.'), false, '1/19');
	const before = feedYeah(say2, 10, 21);
	assert.deepEqual(before.filter(Boolean), [], '11/29 = 37.9%，还不够');
	assert.equal(say2(32, 'Yeah.'), true, '12/30 = 40% 整，该触发');
});

test('一律不算：夹着词的句子、问句（Right?）不进计数', () => {
	const { say } = setup();
	for (let i = 0; i < 30; i++) say(i, 'Yeah, that is exactly what happens here.');
	assert.equal(say(31, 'Right?'), false, '问句不算附和词');
	assert.equal(say(32, 'Okay, so the derivative is linear.'), false);
});

test('触发后冷却 300 s：冷却内再积累也不触发，冷却过后重新可触发', () => {
	const { say } = setup();
	assert.equal(feedYeah(say, 12).filter(Boolean).length, 1, '第一次触发');
	// 冷却期内：再喂 20 句附和词（跨 60 s 窗口）
	const during = feedYeah(say, 20, 60, 3);
	assert.deepEqual(during.filter(Boolean), [], '冷却期内不触发');
	// 冷却结束（第 300 s 之后）+ 窗口里重新积够
	const after = feedYeah(say, 12, 400, 1);
	assert.equal(after.filter(Boolean).length, 1, '冷却过后可再次触发');
});

test('窗口滑出：60 s 之前攒的附和词不算', () => {
	const { say } = setup();
	// 前 30 s 喂 11 句附和词，隔 40 s 再喂 11 句 —— 两批不同时在窗口里
	assert.deepEqual(feedYeah(say, 11, 0, 2).filter(Boolean), []);
	const second = feedYeah(say, 11, 70, 2);
	assert.deepEqual(second.filter(Boolean), [], '70 s 时第一批已滑出窗口');
	// 第 12 句（同一窗口内）才触发
	assert.equal(say(95, 'Yeah.'), true);
});

test('参数可注入：调高阈值就按新阈值判', () => {
	const { say } = setup({ minCount: 3, ratio: 0.5, cooldownS: 10, windowS: 60 });
	assert.equal(say(0, 'Yeah.'), false);
	assert.equal(say(1, 'Yeah.'), false);
	assert.equal(say(2, 'Yeah.'), true, '3/3 = 100% ≥ 50%');
	assert.equal(say(5, 'Yeah.'), false, '冷却内');
	assert.equal(say(200, 'Yeah.'), false, '窗口已清空、只有 1 句，不够');
});

test('时段外的老数据不参与冷却以外的判断（窗口清零后不误触发）', () => {
	const { say } = setup();
	assert.deepEqual(feedYeah(say, 5).filter(Boolean), [], '5 句');
	// 500 s 后才回来：老数据早滑出，不该累积到 12
	assert.deepEqual(feedYeah(say, 5, 500).filter(Boolean), [], '500 s 后只有 5 句');
});
