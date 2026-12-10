import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LEAVE_HINT, createLeaveHint, pipCap, registerAutoPip } from '../../src/lib/live/auto-pip.ts';

test('pipCap：两样 API 都有才是 auto；没小窗是 none', () => {
	assert.equal(pipCap({}), 'none');
	assert.equal(pipCap({ documentPictureInPicture: {}, navigator: {} }), 'manual');
	assert.equal(pipCap({ documentPictureInPicture: {}, navigator: { mediaSession: { setActionHandler: () => {} } } }), 'auto');
});

test('registerAutoPip：浏览器不认动作名（抛）→ null；认 → 注销时传 null', () => {
	assert.equal(registerAutoPip(undefined, () => {}), null);
	assert.equal(registerAutoPip({ setActionHandler: () => { throw new TypeError('bad action'); } }, () => {}), null);
	const calls: Array<[string, unknown]> = [];
	const un = registerAutoPip({ setActionHandler: (a, h) => void calls.push([a, h]) }, () => {});
	assert.ok(un);
	un();
	assert.deepEqual(calls.map(([a, h]) => [a, h === null]), [['enterpictureinpicture', false], ['enterpictureinpicture', true]]);
});

test('离开提示：每节一次、离开太短 / 小窗开过都不提示；auto 没弹给遥测标记', () => {
	let t = 0;
	const h = createLeaveHint({ now: () => t, minAwayS: 10 });
	h.hidden(); t = 5_000;
	assert.equal(h.shown('none', false), null, '太短');
	h.hidden(); t += 20_000;
	assert.equal(h.shown('manual', true), null, '离开时小窗开着');
	h.hidden(); t += 20_000;
	assert.equal(h.shown('manual', false), LEAVE_HINT.manual);
	h.hidden(); t += 20_000;
	assert.equal(h.shown('none', false), null, '这节已经提示过');
	assert.equal(createLeaveHint().shown('none', false), null, '没离开过');
	// auto：浏览器真开了小窗就什么都不给；注册了但没调 → 给 auto 标记（页面不展示，只记 pip_auto_miss）
	const a = createLeaveHint({ now: () => t, minAwayS: 10 });
	a.hidden(); t += 20_000;
	assert.equal(a.shown('auto', true), null, '自动开成了');
	a.hidden(); t += 20_000;
	assert.equal(a.shown('auto', false), LEAVE_HINT.auto, '注册了但没弹');
});
