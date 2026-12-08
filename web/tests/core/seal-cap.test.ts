// 标点崩塌兜底（rt.py `_seal_cap`，2026-11-30）：Soniox 一大段不给标点时按词数硬切。
//
// 判据：
// - 没标点一路说 126 词 → 每 ≤40 词切一句（桌面 semantic_seal 同一组常量），草稿不会无限长；
// - 切出来的句子带 `cut: "cap"`，快照 `caps` 计数（遥测看崩塌多不多）；
// - 有标点的正常讲课：一次都不切（逗号也不抢，60 词以内交给句号路径）。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { loadPyodide } from 'pyodide';
import { loadCore, type CoreLoad } from '../../src/lib/core/pyodide-runtime.ts';

const CORE_PY = path.resolve(import.meta.dirname, '../../static/core-py');
const PYODIDE_DIR = path.dirname(new URL(import.meta.resolve('pyodide/package.json')).pathname);

let booted: Promise<CoreLoad> | null = null;
function core(): Promise<CoreLoad> {
	booted ??= (async () => {
		const { files } = JSON.parse(fs.readFileSync(path.join(CORE_PY, 'manifest.json'), 'utf8')) as { files: string[] };
		return loadCore({
			load: () => loadPyodide({ indexURL: `${PYODIDE_DIR}/`, stdout: () => {} }),
			read: async (rel) => new Uint8Array(await fs.promises.readFile(path.join(CORE_PY, rel))),
			manifest: files
		});
	})();
	return booted;
}

const PHRASE = 'we are going to talk about the market structure and then we look at how firms set the price given demand';

/** 每个词一条 final 消息（崩塌时 Soniox 就是这样：词一直变 final，就是不出标点） */
function feedWords(c: CoreLoad, words: string[]) {
	let t = 0;
	const sealed: { text: string; cut?: string; cap?: string }[] = [];
	let last = c.feed('{"tokens":[]}');
	words.forEach((w, i) => {
		last = c.feed(JSON.stringify({ tokens: [{ text: (i ? ' ' : '') + w, start_ms: t, end_ms: t + 300, is_final: true, language: 'en' }] }));
		t += 300;
		sealed.push(...(last.sealed as typeof sealed));
	});
	return { sealed, last };
}

test('标点崩塌：126 词没标点 → 每句 ≤40 词硬切，草稿不无限长', async () => {
	const c = await core();
	c.reset();
	const words = Array.from({ length: 6 }, () => PHRASE.split(' ')).flat();
	const { sealed, last } = feedWords(c, words);
	assert.ok(sealed.length >= 3, `切了 ${sealed.length} 句`);
	for (const s of sealed) {
		const n = s.text.trim().split(/\s+/).length;
		assert.ok(n >= 5 && n <= 40, `一句 ${n} 词`);
		assert.equal(s.cut, 'cap');
		assert.equal(s.cap, 'gate', '通篇没标点 = gate');
	}
	assert.ok(last.draft.trim().split(/\s+/).length < 40, '草稿留下的尾巴不到 40 词');
	assert.equal((last as unknown as { caps: number }).caps, sealed.length);
	// 切下来的字一个不丢、不重复
	assert.equal([...sealed.map((s) => s.text), last.draft].join('').trim(), words.join(' '));
});

test('有标点的正常讲课：一次都不硬切', async () => {
	const c = await core();
	c.reset();
	const words = Array.from({ length: 3 }, () => (PHRASE + ',').split(' ')).flat(); // 63 词、全是逗号没有句号
	const { sealed, last } = feedWords(c, words.slice(0, 55));
	assert.deepEqual(sealed, [], '55 词带逗号：交给句号路径，不抢');
	assert.equal((last as unknown as { caps: number }).caps, 0);
});

test('有逗号、一路没句号到 60 词：硬切，记成 hard', async () => {
	const c = await core();
	c.reset();
	const words = Array.from({ length: 4 }, () => (PHRASE + ',').split(' ')).flat(); // 84 词、只有逗号
	const { sealed, last } = feedWords(c, words);
	assert.ok(sealed.length >= 1, `切了 ${sealed.length} 句`);
	for (const s of sealed) assert.deepEqual([s.cut, s.cap], ['cap', 'hard']);
	assert.equal((last as unknown as { caps: number }).caps, sealed.length);
});
