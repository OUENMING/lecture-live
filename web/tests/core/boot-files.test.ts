// `bootFiles`：Pyodide 两个大文件的资源计时整理（进 core_ready 遥测）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { bootFiles, type ResourceLike } from '../../src/lib/core/boot-files.ts';

const ORIGIN = 'https://classlive.example';
const SELF = `${ORIGIN}/vendor/pyodide/314.0.8/`;
const CDN = 'https://cdn.jsdelivr.net/pyodide/v314.0.8/full/';
const r = (name: string, transferSize: number, encodedBodySize: number, duration: number): ResourceLike => ({
	name,
	transferSize,
	encodedBodySize,
	duration
});

test('同源走网络：字节、耗时照记，src=self', () => {
	const out = bootFiles(
		[
			r(`${SELF}pyodide.mjs`, 5000, 4700, 30),
			r(`${SELF}pyodide.asm.wasm`, 9_300_300, 9_300_000, 1834.6),
			r(`${SELF}python_stdlib.zip`, 2_400_300, 2_400_000, 612.2),
			r(`${ORIGIN}/core-py/rt.py`, 900, 600, 4)
		],
		ORIGIN
	);
	assert.deepEqual(out, {
		wasm: { transfer: 9_300_300, encoded: 9_300_000, ms: 1835, src: 'self' },
		stdlib: { transfer: 2_400_300, encoded: 2_400_000, ms: 612, src: 'self' }
	});
});

test('命中缓存：transfer=0、encoded>0；同名多条取最后一条', () => {
	const out = bootFiles(
		[
			r(`${SELF}pyodide.asm.wasm`, 9_300_300, 9_300_000, 1800),
			r(`${SELF}pyodide.asm.wasm?v=2`, 0, 9_300_000, 21.4),
			r(`${SELF}python_stdlib.zip`, 0, 2_400_000, 8)
		],
		ORIGIN
	);
	assert.deepEqual(out.wasm, { transfer: 0, encoded: 9_300_000, ms: 21, src: 'self' });
	assert.deepEqual(out.stdlib, { transfer: 0, encoded: 2_400_000, ms: 8, src: 'self' });
});

test('CDN 兜底跨域：size 全 0 照实记，src=cdn；缺的文件是 null', () => {
	const out = bootFiles([r(`${CDN}pyodide.asm.wasm`, 0, 0, 3021.9)], ORIGIN);
	assert.deepEqual(out, { wasm: { transfer: 0, encoded: 0, ms: 3022, src: 'cdn' }, stdlib: null });
});

test('没有 origin（Node / 取不到）一律算 cdn；名字只认路径末段', () => {
	const out = bootFiles(
		[r(`${SELF}pyodide.asm.wasm`, 1, 1, 1), r(`${SELF}not-python_stdlib.zip`, 1, 1, 1)],
		''
	);
	assert.equal(out.wasm?.src, 'cdn');
	assert.equal(out.stdlib, null);
});
