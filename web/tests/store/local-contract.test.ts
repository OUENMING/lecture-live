// 架构约束：网页代码里 localStorage 只许 `src/lib/store/local.ts` 一处碰（Single Source of Truth）。
// 为什么：隐私窗口 / 禁用存储会抛异常，以前 15 个文件各写一份 try/catch，口径不一（有的吞、有的返回默认值、
// 有的用 Object.keys 枚举在假存储上失效）。其它文件一律 `import * as storage from '#lib/store/local'`。
// 例外：`src/app.html` 开屏前那一行（框架代码还没加载）。注释里提到不算。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

const SRC = path.resolve(import.meta.dirname, '../../src');
const OWNER = path.join('lib', 'store', 'local.ts');

function* files(dir: string): Generator<string> {
	for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
		const p = path.join(dir, e.name);
		if (e.isDirectory()) yield* files(p);
		else if (/\.(ts|js|svelte)$/.test(e.name)) yield p;
	}
}

/** 去掉注释后的代码行（够用的粗剥：行注释、块注释、JSDoc 行） */
function codeLines(src: string): string[] {
	return src
		.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ''))
		.split('\n')
		.map((l) => l.replace(/(^|[^:'"`])\/\/.*$/, '$1'));
}

test('localStorage 只在 lib/store/local.ts 里出现', () => {
	const bad: string[] = [];
	for (const f of files(SRC)) {
		const rel = path.relative(SRC, f);
		if (rel === OWNER) continue;
		codeLines(fs.readFileSync(f, 'utf8')).forEach((l, i) => {
			if (/\blocalStorage\b/.test(l)) bad.push(`${rel}:${i + 1}  ${l.trim()}`);
		});
	}
	assert.deepEqual(bad, [], '改用 `import * as storage from "#lib/store/local"`');
});

test('判据自己会报：塞一行违规代码进去能抓到', () => {
	assert.ok(codeLines("const x = localStorage.getItem('a'); // ok").some((l) => /\blocalStorage\b/.test(l)));
	assert.ok(!codeLines('// localStorage 只是注释\n/* localStorage */').some((l) => /\blocalStorage\b/.test(l)));
});
