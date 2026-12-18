// lib/visual/plot.ts 的判据：滑块步长、取整、读数精度（总筹 12-18：演示每帧按 step 取整；读数按刻度定位数）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fmtAt, readDigits, sliderStep, snap, ticks } from '../../src/lib/visual/plot.ts';

test('sliderStep：整数范围走整数，其余约 1/100 凑整', () => {
	assert.equal(sliderStep(0, 50, 10), 1, '年数');
	assert.equal(sliderStep(0, 90, 45), 1, '角度');
	assert.equal(sliderStep(60, 120, 100), 1, '需求截距');
	assert.equal(sliderStep(0, 10000, 1000), 100, '本金：整数但范围大');
	assert.equal(sliderStep(0, 0.2, 0.05), 0.002);
	assert.equal(sliderStep(-2.5, 2.5, 1), 0.05);
});

test('snap：落在步长格点上、夹在范围里、没有浮点尾巴', () => {
	assert.equal(snap(33.97, 1, 0, 50), 34);
	assert.equal(snap(91.96, 1, 60, 120), 92);
	assert.equal(snap(0.0531, 0.002, 0, 0.2), 0.054);
	assert.equal(snap(-1.0249, 0.05, -2.5, 2.5), -1);
	assert.equal(snap(130, 1, 60, 120), 120);
	for (let i = 0; i < 500; i++) {
		const v = -3 + (6 * i) / 499;
		const s = snap(v, 0.05, -2.5, 2.5);
		assert.ok(Math.abs(s / 0.05 - Math.round(s / 0.05)) < 1e-9, `${v} → ${s}`);
		assert.ok(String(s).length <= 6, `${s} 有浮点尾巴`);
	}
});

test('readDigits / fmtAt：刻度 20 取整、刻度 5 一位、刻度 0.1 两位', () => {
	assert.equal(readDigits(ticks(0, 100, 6)[1] - ticks(0, 100, 6)[0]), 0);
	assert.equal(readDigits(20), 0);
	assert.equal(readDigits(5), 1);
	assert.equal(readDigits(0.1), 2);
	assert.equal(fmtAt(44.97, readDigits(20)), '45');
	assert.equal(fmtAt(-0.04, 1), '0.0');
	assert.equal(fmtAt(-3.25, 1), '−3.3'.replace('3.3', (-3.25).toFixed(1).slice(1)));
});
