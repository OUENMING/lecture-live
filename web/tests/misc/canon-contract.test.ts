// 架构约束：一个语义只留一处实现（Single Source of Truth）。下面每条规则 = 一个写法 + 唯一许可它出现的文件；
// 别的文件一出现就红，并告诉你该用哪个出口。注释里提到不算。加规则：往 RULES 里加一行，先确认现有代码已经收口。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

const SRC = path.resolve(import.meta.dirname, '../../src');

interface Rule {
	name: string;
	pattern: RegExp;
	/** 许可出现的文件（相对 src/） */
	owners: string[];
	use: string;
}

const RULES: Rule[] = [
	{
		// 隐私窗口 / 禁用存储会抛：以前 15 个文件各写一份 try/catch，口径不一。`src/app.html` 开屏前那一行不在扫描范围
		name: 'localStorage',
		pattern: /\blocalStorage\b/,
		owners: ['lib/store/local.ts'],
		use: '`import * as storage from "#lib/store/local"`'
	},
	{
		// UTC 的日子 ≠ 本地那天（北京早 8 点前的课会落到前一天）
		name: '用 toISOString 取日期',
		pattern: /toISOString\(\)\.slice\(0,\s*10\)/,
		owners: ['lib/time.ts'],
		use: '`todayIso(时刻)`（本地那天）或 `addDays`（日历加法），都在 `#lib/time`'
	},
	{
		name: "toLocaleDateString('sv-SE') 取日期",
		pattern: /toLocaleDateString\(\s*['"]sv-SE/,
		owners: [],
		use: '`todayIso(时刻)`（`#lib/time`）'
	},
	{
		name: '占位课名「未命名」',
		pattern: /['"`]未命名['"`]/,
		owners: ['lib/course/naming.ts'],
		use: '`UNNAMED_COURSE` / `realCourse()`（`#lib/course/naming`）'
	},
	{
		name: '显示用课名「未命名的课」',
		pattern: /['"`]未命名的课['"`]/,
		owners: ['lib/env.ts'],
		use: '`courseLabel()`（`#lib/env`）'
	},
	{
		name: '认本机会话号的正则',
		pattern: /\^web-\\d/,
		owners: ['lib/store/session-id.ts'],
		use: '`newLocalSessionId` / `isLocalSessionId`（`#lib/store/session-id`）'
	},
	{
		// 字体名只在一个地方定（2026-12-13 全站拉丁字母改 Allo）：页面里写死字体名，换字体 / 笔记例外（--cl-font-system）就漏改
		name: "字体名字面量 'Allo'",
		pattern: /['"]Allo['"]/,
		owners: ['lib/ui/tokens.css'],
		use: '`var(--cl-font)`（全站栈）或 `var(--cl-font-system)`（不带 Allo 的系统栈），都在 `lib/ui/tokens.css`'
	},
	{
		// 图标描边只有两档（web/DESIGN.md「图标」，12-14 收口）：普通 1.4、上课控制条 1.2。示例幻灯片的插图线不是图标。
		// 问答出图（lib/visual/kinds/）的图表线也不是图标：线宽走 tokens.css 的 --chart-stroke-*，不写死数，所以不进 owners
		name: '图标描边不在 1.4 / 1.2 两档',
		pattern: /stroke-width[=:]\s*['"]?(?!1\.[24]\b)\d/,
		owners: ['lib/demo/DemoSlides.svelte'],
		use: '`stroke-width: 1.4`（普通 16px 图标）或 `1.2`（上课控制条 20px）'
	}
];

function* files(dir: string): Generator<string> {
	for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
		const p = path.join(dir, e.name);
		if (e.isDirectory()) yield* files(p);
		else if (/\.(ts|js|svelte|css)$/.test(e.name)) yield p;
	}
}

/** 去掉注释后的代码行（够用的粗剥：行注释、块注释、JSDoc 行） */
function codeLines(src: string): string[] {
	return src
		.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ''))
		.split('\n')
		.map((l) => l.replace(/(^|[^:'"`])\/\/.*$/, '$1'));
}

const all = [...files(SRC)].map((f) => ({ rel: path.relative(SRC, f).split(path.sep).join('/'), lines: codeLines(fs.readFileSync(f, 'utf8')) }));

for (const r of RULES) {
	test(`${r.name} 只在 ${r.owners.join('、') || '（哪儿都不许）'}`, () => {
		const bad: string[] = [];
		for (const f of all) {
			if (r.owners.includes(f.rel)) continue;
			f.lines.forEach((l, i) => {
				if (r.pattern.test(l)) bad.push(`${f.rel}:${i + 1}  ${l.trim()}`);
			});
		}
		assert.deepEqual(bad, [], `改用 ${r.use}`);
	});
}

test('每条规则的出口文件都还在、而且真的用着那个写法（规则没过期）', () => {
	for (const r of RULES) {
		for (const o of r.owners) {
			const f = all.find((x) => x.rel === o);
			assert.ok(f, `${r.name}：出口 ${o} 不在了`);
			assert.ok(f.lines.some((l) => r.pattern.test(l)), `${r.name}：${o} 里已经没有这个写法，规则该删或改`);
		}
	}
});
