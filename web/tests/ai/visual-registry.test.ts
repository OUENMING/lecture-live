// lib/visual/registry.ts 的判据：每个 kind 的例子能过三层校验；schema 合 strict 规矩；语义错各抓得到；退文字。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { checkVisual, fallbackText, KIND_NAMES, KINDS, parseResponse, promptFor, responseSchema, visualText, calcMatches, userFor } from '../../src/lib/visual/registry.ts';

const ex = (k: keyof typeof KINDS) => structuredClone(KINDS[k].example) as Record<string, unknown>;
const issuesOf = (raw: unknown, ctx = {}) => {
	const r = checkVisual(raw, ctx);
	assert.equal(r.ok, false, '应校验失败');
	return r.ok ? [] : r.issues.map((i) => `${i.path} ${i.msg}`);
};

test('每个 kind 的提示词例子本身能过校验（例子错了模型会照着错）', () => {
	for (const k of KIND_NAMES) {
		const r = checkVisual(ex(k));
		assert.ok(r.ok, `${k}: ${!r.ok && JSON.stringify(r.issues)}`);
		assert.ok(visualText(r.spec).length > 10);
	}
});

test('schema 合 OpenRouter / OpenAI strict：每个对象 additionalProperties:false 且 required = 全部字段', () => {
	const walk = (s: unknown, path: string) => {
		if (!s || typeof s !== 'object') return;
		const o = s as Record<string, unknown>;
		if (o.type === 'object' || (Array.isArray(o.type) && o.type.includes('object'))) {
			assert.equal(o.additionalProperties, false, path);
			assert.deepEqual([...(o.required as string[])].sort(), Object.keys(o.properties as object).sort(), path);
		}
		for (const [k, v] of Object.entries(o)) {
			if (Array.isArray(v)) v.forEach((x, i) => walk(x, `${path}.${k}[${i}]`));
			else walk(v, `${path}.${k}`);
		}
	};
	walk(responseSchema(KIND_NAMES), '$');
	for (const k of KIND_NAMES) walk(responseSchema([k]), k);
});

test('形状：多余字段、缺字段、越界、版本不对、不认识的 kind 都拒', () => {
	assert.ok(issuesOf({ ...ex('plot'), extra: 1 }).some((s) => s.includes('多余')));
	const noCaption = ex('flow');
	delete noCaption.caption;
	assert.ok(issuesOf(noCaption).some((s) => s.includes('缺字段')));
	assert.ok(issuesOf({ ...ex('quiz'), v: 2 }).length > 0, '旧 / 新版本退文字');
	assert.ok(issuesOf({ ...ex('quiz'), kind: 'sankey' })[0].includes('不认识'));
	assert.ok(issuesOf({ ...ex('compare'), title: 'x'.repeat(41) }).some((s) => s.includes('超过')));
	assert.ok(issuesOf({ ...ex('plot'), refs: [1.5] }).some((s) => s.includes('整数')));
	assert.ok(issuesOf(null).length > 0);
	assert.ok(issuesOf('plot').length > 0);
});

test('L1 接地：refs 必须在给模型的上下文句号里', () => {
	assert.ok(checkVisual(ex('flow'), { seqs: new Set([301, 305]) }).ok);
	assert.ok(issuesOf(ex('flow'), { seqs: new Set([301]) }).some((s) => s.includes('305')));
});

test('L2 语义：plot', () => {
	const p = ex('plot') as { curves: { expr: string }[]; x: { min: number; max: number }; params: unknown[]; marks: unknown[] };
	p.curves[0].expr = 'Q^2';
	assert.ok(issuesOf(p).some((s) => s.includes('不认识的名字')), '自变量写成 Q 而不是 x');
	const p2 = ex('plot') as typeof p;
	p2.x = { ...p2.x, min: 5, max: 5 };
	assert.ok(issuesOf(p2).some((s) => s.includes('x.min')));
	const p3 = ex('plot') as typeof p;
	p3.curves = [{ expr: 'ln(x)', label: 'ln' } as never];
	p3.x = { min: -10, max: -1, label: '' } as never;
	assert.ok(issuesOf(p3).some((s) => s.includes('算不出值')));
	const p4 = ex('plot') as typeof p;
	p4.params = [{ name: 'a', sym: null, label: '斜率', min: 0, max: 1, value: 2 }];
	assert.ok(issuesOf(p4).some((s) => s.includes('不在')));
	const p5 = ex('plot') as typeof p;
	p5.params = [{ name: 'sin', sym: null, label: 'x', min: 0, max: 1, value: 0.5 }];
	assert.ok(issuesOf(p5).some((s) => s.includes('不可用')));
	const p6 = ex('plot') as typeof p;
	p6.marks = [{ type: 'area', curve: 0, at: '1', to: null, label: null }];
	assert.ok(issuesOf(p6).some((s) => s.includes('area')));
	const p7 = ex('plot') as typeof p;
	p7.marks = [{ type: 'tangent', curve: 2, at: '1', to: null, label: null }];
	assert.ok(issuesOf(p7).some((s) => s.includes('没有这条曲线')));
	const p8 = ex('plot') as typeof p;
	p8.params = [{ name: 'a', sym: null, label: '切点', min: 0, max: 10, value: 3 }];
	p8.marks = [{ type: 'tangent', curve: 0, at: 'a', to: null, label: null }];
	assert.ok(checkVisual(p8).ok, '切点可以跟着滑块');
});

test('L2 语义：flow / compare / quiz / formula', () => {
	const f = ex('flow') as { edges: { from: string; to: string }[]; nodes: { id: string }[] };
	f.edges.push({ from: 'y', to: 'zz', label: null } as never);
	assert.ok(issuesOf(f).some((s) => s.includes('zz')));
	const f2 = ex('flow') as typeof f;
	f2.nodes[1].id = 'r';
	assert.ok(issuesOf(f2).some((s) => s.includes('重复')));
	const c = ex('compare') as { rows: { cells: string[] }[] };
	c.rows[0].cells.push('多一格');
	assert.ok(issuesOf(c).some((s) => s.includes('要 2 格')));
	const q = ex('quiz') as { options: { correct: boolean }[] };
	q.options[1].correct = true;
	assert.ok(issuesOf(q).some((s) => s.includes('正好 1 个')));
	const fm = ex('formula') as { expr: string };
	fm.expr = 'P * k';
	assert.ok(issuesOf(fm).some((s) => s.includes('不认识的名字')));
});

test('L2 语义：steps 的 calc 由代码核，写错的数拒', () => {
	const s = ex('steps') as { steps: { calc: { expr: string; value: number } | null }[] };
	s.steps[1].calc = { expr: '90 - 10', value: 70, unit: null } as never;
	assert.ok(issuesOf(s).some((m) => m.includes('代码算出 80')));
	assert.equal(calcMatches(1 / 3, 0.33), true, '按写出的位数四舍五入');
	assert.equal(calcMatches(1 / 3, 0.34), false);
	assert.equal(calcMatches(2 / 3, 0.667), true);
	assert.equal(calcMatches(100, 100), true);
	assert.equal(calcMatches(100.4, 100), true, '写整数时容 0.5');
	assert.equal(calcMatches(100.6, 100), false);
});

test('外层回答：fit=false / visual=null 不出图；fit=true 时走 checkVisual', () => {
	assert.deepEqual(parseResponse({ fit: false, reason: '定义题', visual: null }), { fit: false, reason: '定义题' });
	assert.equal(parseResponse({ fit: true, reason: '', visual: null }).fit, false);
	assert.equal(parseResponse(null).fit, false);
	const r = parseResponse({ fit: true, reason: '', visual: ex('quiz') });
	assert.ok(r.fit && r.result.ok);
});

test('退文字：认得的给摘要，认不得的给标题 + 图注，什么都没有给空串', () => {
	assert.match(fallbackText(ex('compare')), /完全竞争 vs 垄断：/);
	assert.equal(fallbackText({ kind: 'sankey', title: '能量流', caption: '从输入到损耗' }), '能量流：从输入到损耗');
	assert.equal(fallbackText({ kind: 'sankey' }), '');
	assert.equal(fallbackText(undefined), '');
});

test('系统提示：固定规则在前、只带选中的 kind', () => {
	const one = promptFor(['plot']);
	const two = promptFor(['plot', 'quiz']);
	assert.ok(one.includes('## plot') && !one.includes('## quiz'));
	const rules = one.slice(0, one.indexOf('# 可以用的图'));
	assert.ok(two.startsWith(rules), '规则段逐字相同，前缀缓存才命中');
});

test('图廊示例每一份都过校验、每个 kind 至少 2 份', async () => {
	const { SAMPLES } = await import('../../src/lib/visual/samples.ts');
	const n: Record<string, number> = {};
	for (const s of SAMPLES) {
		const r = checkVisual(s.spec);
		assert.ok(r.ok, `${s.subject}: ${!r.ok && JSON.stringify(r.issues)}`);
		n[r.spec.kind] = (n[r.spec.kind] ?? 0) + 1;
	}
	for (const k of KIND_NAMES) assert.ok((n[k] ?? 0) >= 2, `${k} 只有 ${n[k] ?? 0} 份`);
});

test('next（追问）：≤2 句、每句 ≤30 字；示例都带这个字段', () => {
	const q = ex('quiz') as { next: string[] };
	q.next = ['一', '二', '三'];
	assert.ok(issuesOf(q).some((s) => s.includes('最多 2')));
	const q2 = ex('quiz') as { next: string[] };
	q2.next = ['问'.repeat(31)];
	assert.ok(issuesOf(q2).some((s) => s.includes('超过 30')));
	assert.ok(promptFor(['plot']).includes('next'));
});

test('sym（显示记号）：表达式仍用 ASCII name，记号只做显示；非法记号拒，null 回退 name', async () => {
	const { parseExpr, mathml, mathText } = await import('../../src/lib/visual/expr.ts');
	const { SAMPLES } = await import('../../src/lib/visual/samples.ts');
	const proj = SAMPLES.find((s) => (s.spec as { title: string }).title === '平抛射程')!.spec as { expr: string; vars: { name: string; sym: string | null }[] };
	const names = proj.vars.map((v) => v.name);
	const rename = Object.fromEntries(proj.vars.flatMap((v) => (v.sym ? [[v.name, v.sym]] : [])));
	const r = parseExpr(proj.expr, names);
	assert.ok(r.ok);
	assert.match(mathText(mathml(r.ast, { rename })), /sin\(\(2θπ\)\/\(180\)\)/, '显示 θ');
	assert.match(mathText(mathml(r.ast)), /2thetaπ/, '不给 rename 就显示 name');
	assert.ok(!mathText(mathml(r.ast, { rename, env: { v: 20, theta: 45 } })).includes('θ'), '代入行只有数');
	const f = ex('formula') as { vars: { sym: string | null }[] };
	f.vars[0].sym = 'a b';
	assert.ok(issuesOf(f).some((s) => s.includes('记号')));
	const f2 = ex('formula') as { vars: { sym: string | null }[] };
	f2.vars[0].sym = 'σ';
	assert.ok(checkVisual(f2).ok);
	const p = ex('plot') as { params: unknown[] };
	p.params = [{ name: 'a', sym: '+', label: 'x', min: 0, max: 1, value: 0.5 }];
	assert.ok(issuesOf(p).some((s) => s.includes('记号')));
	assert.ok(promptFor(['formula']).includes('θ'));
});

test('play（演示一遍）：var 必须是滑块、from/to 在范围里且不相等', () => {
	const f = ex('formula') as { play: unknown };
	assert.ok(checkVisual(f).ok, '例子带 play 能过');
	f.play = { var: 'zz', from: 0, to: 1 };
	assert.ok(issuesOf(f).some((s) => s.includes('没有叫')));
	const f2 = ex('formula') as { play: unknown };
	f2.play = { var: 'n', from: 0, to: 99 };
	assert.ok(issuesOf(f2).some((s) => s.includes('不在滑块范围')));
	const f3 = ex('formula') as { play: unknown };
	f3.play = { var: 'n', from: 5, to: 5 };
	assert.ok(issuesOf(f3).some((s) => s.includes('一样')));
	const p = ex('plot') as { play: unknown };
	p.play = { var: 'a', from: 0, to: 1 };
	assert.ok(issuesOf(p).some((s) => s.includes('没有叫')), 'plot 例子没有滑块');
});

test('userFor：每句带 [#seq]、问题在最后、多余空白压掉', () => {
	const u = userFor([{ seq: 12, text: 'Q equals  180 minus\n2P.' }, { seq: 13, text: 'MC is 10.' }], ' 最优产量？ ');
	assert.equal(u, '上下文（老师原话，每句开头是句号）：\n[#12] Q equals 180 minus 2P.\n[#13] MC is 10.\n\n学生问题：最优产量？');
});
