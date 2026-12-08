// 2026-12-08 判据：prepareTerms 的 `texts`（每份抽出来的课件一条 → 上云给 runner 出笔记用）
// + `uploadMaterials`（逐份 PUT、永不抛、只回计数）。假 `PrepPython`（不 boot Pyodide）+ 假 fetch。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import type { PrepBlock, PrepExtract, PrepPython } from '../../src/lib/prep/py.ts';
import {
	MATERIALS_TEXT_MAX,
	prepareTerms,
	type PrepFile
} from '../../src/lib/prep/prepare.ts';
import { uploadMaterials } from '../../src/lib/prep/upload.ts';

const CODE = 'cl-owen-0123456789abcdef';

class FakeStorage {
	readonly map = new Map<string, string>();
	getItem(k: string): string | null {
		return this.map.get(k) ?? null;
	}
	setItem(k: string, v: string): void {
		this.map.set(k, String(v));
	}
}

beforeEach(() => {
	(globalThis as unknown as { localStorage: FakeStorage }).localStorage = new FakeStorage();
});

/** 假 Python 接缝：两份 pptx 各回固定的块；chunks 一份一块；score 全过复核。 */
const mkPy = (blocksOf: (name: string) => PrepBlock[]): PrepPython => ({
	pptxFile: (f): PrepExtract => {
		const blocks = blocksOf(f.name);
		// 真 `extract()` 的口径：一块都没有 → status 'empty'（prepare 那头进 failed，不进 texts）
		return blocks.length
			? { status: 'ok', error: '', blocks, stats: null }
			: { status: 'empty', error: 'no shapes', blocks: [], stats: null };
	},
	docxFile: (): PrepExtract => ({ status: 'ok', error: '', blocks: [], stats: null }),
	prompt: () => 'sys',
	chunks: (perFile) => [perFile],
	user: () => 'user',
	score: () => [{ term: 'elasticity', confidence: 1, why: '', verified: true, count: 1, spread: 1, spread_ratio: 1, title_hits: 1, score: 1, rank: 1 }]
});

/** 假 LLM fetch：回一个候选词（走通整条流水线到 score 那步） */
const llmFetch = async (): Promise<Response> =>
	new Response(
		JSON.stringify({
			choices: [{ message: { content: JSON.stringify({ candidates: [{ term: 'elasticity', confidence: 0.9, why: 'x' }] }) } }]
		}),
		{ status: 200, headers: { 'content-type': 'application/json' } }
	);

test('texts：每份抽出来的课件一条，块文字空行相连；坏文件不进', async () => {
	const blocks = (name: string): PrepBlock[] =>
		name === 'wk1.pptx'
			? [['chapter one', 'body', 1], ['chapter one · b', 'body', 2]]
			: [['chapter two', 'title', 1]];
	const files: PrepFile[] = [
		{ name: 'wk1.pptx', data: new Uint8Array() },
		{ name: 'wk2.pptx', data: new Uint8Array() },
		{ name: 'bad.pptx', data: new Uint8Array([1, 2, 3]) } // 抽不出 → failed，不进 texts
	];
	const py = mkPy((name) => (name === 'bad.pptx' ? [] : blocks(name)));
	const res = await prepareTerms(files, 'ECON10770', { py, fetch: llmFetch, code: CODE });
	assert.deepEqual(
		res.texts.map((t) => t.name),
		['wk1.pptx', 'wk2.pptx']
	);
	assert.equal(res.texts[0].text, 'chapter one\n\nchapter one · b', '块间空行相连');
	assert.equal(res.texts[1].text, 'chapter two');
	assert.equal(res.failed.length, 1, '坏文件进 failed');
});

test('texts 截到上传上限：超长块文字只留前 200 000 字符', async () => {
	const long = 'x'.repeat(MATERIALS_TEXT_MAX + 50);
	const py = mkPy(() => [['seed', 'title', 1], [long, 'body', 1]]);
	const res = await prepareTerms(
		[{ name: 'big.pptx', data: new Uint8Array() }],
		'ECON10770',
		{ py, fetch: llmFetch, code: CODE }
	);
	assert.equal(res.texts[0].text.length, MATERIALS_TEXT_MAX);
	assert.equal(res.texts[0].text.slice(0, 4), 'seed');
});

test('uploadMaterials：逐份 PUT、sessionId 透传；一份失败不带走其余、永不抛', async () => {
	const SID = 's_0123456789ab';
	const calls: { sessionId: string; name: string; text: string }[] = [];
	let n = 0;
	const api = {
		putMaterial: async (sessionId: string, name: string, text: string) => {
			calls.push({ sessionId, name, text });
			n += 1;
			if (n === 2) throw new Error('413 too_large');
		}
	};
	const texts = [
		{ name: 'wk1.pptx', text: 'a' },
		{ name: 'wk2.pptx', text: 'b' },
		{ name: 'wk3.pptx', text: 'c' },
		{ name: 'bad', text: 1 as unknown as string }
	];
	const got = await uploadMaterials(api, SID, texts);
	assert.deepEqual(got, { ok: 2, failed: 2 });
	assert.deepEqual(
		calls.map((c) => c.name),
		['wk1.pptx', 'wk2.pptx', 'wk3.pptx'],
		'形状不对的那条不发请求，只计数'
	);
	assert.equal(calls[0].sessionId, SID, 'sessionId 原样透传（与课名无关，改名不影响）');
	// 全挂也回计数、不抛
	const dead = { putMaterial: async () => Promise.reject(new Error('network')) };
	assert.deepEqual(await uploadMaterials(dead, SID, [{ name: 'x', text: '' }]), { ok: 0, failed: 1 });
	assert.deepEqual(await uploadMaterials(dead, SID, []), { ok: 0, failed: 0 });
});
