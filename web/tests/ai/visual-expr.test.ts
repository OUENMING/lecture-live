// lib/visual/expr.ts 的判据：例子 + 性质测试（总筹 12-17：白名单、限深度和长度、非法输入一律拒不崩）。
// 仓库不加 PBT 依赖（WEB-GOVERNANCE：不改 package.json 依赖），用一个带种子的小生成器；失败时打印种子与输入，能复现。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { FUNCTIONS, MAX_DEPTH, MAX_LEN, parseExpr } from '../../src/lib/visual/expr.ts';

function rng(seed: number) {
	let s = seed >>> 0 || 1;
	return () => {
		s ^= s << 13;
		s ^= s >>> 17;
		s ^= s << 5;
		return (s >>> 0) / 2 ** 32;
	};
}
const pick = <T>(r: () => number, xs: readonly T[]) => xs[Math.floor(r() * xs.length)];
const RUNS = 2000;

const ev = (src: string, vars: string[], env: Record<string, number>) => {
	const r = parseExpr(src, vars);
	assert.ok(r.ok, `${src}: ${!r.ok && r.error}`);
	return r.fn(env);
};

test('例子：优先级、右结合、一元负号、隐式乘法', () => {
	assert.equal(ev('1 + 2 * 3', [], {}), 7);
	assert.equal(ev('2^3^2', [], {}), 512);
	assert.equal(ev('-x^2', ['x'], { x: 3 }), -9);
	assert.equal(ev('2^-1', [], {}), 0.5);
	assert.equal(ev('2x + 3(x+1)', ['x'], { x: 2 }), 13);
	assert.equal(ev('x(1-x)', ['x'], { x: 0.25 }), 0.1875);
	assert.equal(ev('(x+1)(x-1)', ['x'], { x: 3 }), 8);
	assert.equal(ev('P(1+r)^n', ['P', 'r', 'n'], { P: 1000, r: 0.1, n: 2 }), 1210.0000000000002);
	assert.equal(ev('2pi', [], {}), 2 * Math.PI);
	assert.equal(ev('max(x, 2) − 1 × 3', ['x'], { x: 5 }), 2);
	assert.equal(ev('1.5e-3 * 1000', [], {}), 1.5);
	assert.ok(Number.isNaN(ev('ln(x)', ['x'], { x: -1 })), 'ln 负数 → NaN，不抛');
	assert.ok(Number.isNaN(ev('1/x', ['x'], { x: 0 })), '除零 → NaN（不是 Infinity）');
});

test('例子：拒绝的写法都有原因、不抛', () => {
	for (const bad of ['', '   ', 'ab', 'x y 2', 'sin x', 'sin(x, 1)', 'max(1)', '2 3', '(x', 'x)', 'x +', '*x', 'eval(1)', 'x; alert(1)', 'constructor', '__proto__', 'Math.PI', '2**', 'f(x)', '1..2']) {
		const r = parseExpr(bad, ['x']);
		assert.equal(r.ok, false, `应拒：${JSON.stringify(bad)}`);
		assert.ok(!r.ok && r.error.length > 0);
	}
	assert.equal(parseExpr(null, ['x']).ok, false);
	assert.equal(parseExpr(42, ['x']).ok, false);
});

test('性质：任意字符串都只返回结果、不抛（含长度上限）', () => {
	const alphabet = 'x a 0123456789 .+-*/^(),eEπ×−sinlogmaxpi_ ;"{}[]=<>!@#$\\\'`';
	for (let seed = 1; seed <= RUNS; seed++) {
		const r = rng(seed);
		const len = Math.floor(r() * 200);
		let s = '';
		for (let i = 0; i < len; i++) s += pick(r, [...alphabet]);
		let res;
		assert.doesNotThrow(() => (res = parseExpr(s, ['x', 'a'])), `seed ${seed}: ${JSON.stringify(s)}`);
		if (s.length > MAX_LEN) assert.equal((res as unknown as { ok: boolean }).ok, false, `seed ${seed}: 超长应拒`);
		if (res!.ok) assert.equal(typeof res!.fn({ x: 1.3, a: -0.7 }), 'number');
	}
});

// 随机表达式树 → 带全括号的字符串；解析后求值必须与直接对树求值一致（oracle）。
type T = { k: 'n'; v: number } | { k: 'v'; n: string } | { k: 'neg'; a: T } | { k: 'op'; op: string; a: T; b: T } | { k: 'f'; f: string; args: T[] };
const F1 = FUNCTIONS.filter((f) => f !== 'min' && f !== 'max');
function gen(r: () => number, depth: number, vars: string[]): T {
	const leaf = depth <= 0 || r() < 0.3;
	if (leaf) return r() < 0.5 ? { k: 'n', v: Math.round(r() * 100) / 10 } : { k: 'v', n: pick(r, vars) };
	const c = r();
	if (c < 0.15) return { k: 'neg', a: gen(r, depth - 1, vars) };
	if (c < 0.3) {
		const f = pick(r, FUNCTIONS);
		return { k: 'f', f, args: f === 'min' || f === 'max' ? [gen(r, depth - 1, vars), gen(r, depth - 1, vars)] : [gen(r, depth - 1, vars)] };
	}
	return { k: 'op', op: pick(r, ['+', '-', '*', '/', '^']), a: gen(r, depth - 1, vars), b: gen(r, depth - 1, vars) };
}
const show = (t: T): string =>
	t.k === 'n' ? String(t.v) : t.k === 'v' ? t.n : t.k === 'neg' ? `(-${show(t.a)})` : t.k === 'f' ? `${t.f}(${t.args.map(show).join(', ')})` : `(${show(t.a)} ${t.op} ${show(t.b)})`;
const M: Record<string, (...a: number[]) => number> = { sin: Math.sin, cos: Math.cos, tan: Math.tan, asin: Math.asin, acos: Math.acos, atan: Math.atan, sinh: Math.sinh, cosh: Math.cosh, tanh: Math.tanh, exp: Math.exp, ln: Math.log, log: Math.log10, sqrt: Math.sqrt, abs: Math.abs, floor: Math.floor, ceil: Math.ceil, sign: Math.sign, min: Math.min, max: Math.max };
const truth = (t: T, env: Record<string, number>): number => {
	switch (t.k) {
		case 'n': return t.v;
		case 'v': return env[t.n];
		case 'neg': return -truth(t.a, env);
		case 'f': return M[t.f](...t.args.map((a) => truth(a, env)));
		case 'op': {
			const a = truth(t.a, env), b = truth(t.b, env);
			return t.op === '+' ? a + b : t.op === '-' ? a - b : t.op === '*' ? a * b : t.op === '/' ? a / b : a ** b;
		}
	}
};
void F1;

test('性质（oracle）：随机表达式树打印再解析，求值和直接算树一致', () => {
	let checked = 0;
	for (let seed = 1; seed <= RUNS; seed++) {
		const r = rng(seed * 7919);
		const tree = gen(r, 4, ['x', 'a']);
		const src = show(tree);
		const res = parseExpr(src, ['x', 'a']);
		if (src.length > MAX_LEN) {
			assert.equal(res.ok, false, `seed ${seed}: 超长应拒 ${src}`);
			continue;
		}
		if (!res.ok) {
			// 唯一允许的拒绝：节点 / 深度上限
			assert.match(res.error, /太长|太深/, `seed ${seed}: ${src} → ${res.error}`);
			continue;
		}
		for (const env of [{ x: 0.7, a: 2 }, { x: -1.3, a: 0.5 }]) {
			const want = truth(tree, env);
			const got = res.fn(env);
			if (!Number.isFinite(want)) assert.ok(Number.isNaN(got), `seed ${seed}: ${src} 应为 NaN，得 ${got}`);
			else assert.ok(Object.is(got, want) || Math.abs(got - want) <= 1e-9 * Math.max(1, Math.abs(want)), `seed ${seed}: ${src} @${JSON.stringify(env)} 得 ${got}，应 ${want}`);
			checked++;
		}
	}
	assert.ok(checked > RUNS, `有效样本太少（${checked}），生成器可能大多超长`);
});

test('性质：表达式里混进一个白名单外的名字就拒', () => {
	const intruders = ['foo', 'window', 'alert', 'constructor', 'prototype', 'y', 'Math', 'eval', 'process'];
	for (let seed = 1; seed <= RUNS; seed++) {
		const r = rng(seed * 104729);
		const src = show(gen(r, 3, ['x']));
		const bad = `(${src}) + ${pick(r, intruders)}`;
		const res = parseExpr(bad, ['x']);
		assert.equal(res.ok, false, `seed ${seed}: ${bad}`);
	}
});

test('性质：嵌套超过上限一律拒，刚好在上限内的接受', () => {
	const nest = (n: number) => '('.repeat(n) + 'x' + ')'.repeat(n);
	assert.equal(parseExpr(nest(MAX_DEPTH), ['x']).ok, true);
	assert.equal(parseExpr(nest(MAX_DEPTH + 1), ['x']).ok, false);
	const negs = (n: number) => '-'.repeat(n) + 'x';
	assert.equal(parseExpr(negs(MAX_DEPTH), ['x']).ok, true);
	assert.equal(parseExpr(negs(MAX_DEPTH + 1), ['x']).ok, false);
	assert.equal(parseExpr('x+'.repeat(80) + 'x', ['x']).ok, false, '超长');
});

test('显示：转成数学写法（上标、π、× ÷ −、√），计算不受影响', async () => {
	const { segText } = await import('../../src/lib/visual/expr.ts');
	const pp = (src: string, vars: string[]) => {
		const r = parseExpr(src, vars);
		assert.ok(r.ok, src);
		return segText(r.pretty);
	};
	assert.equal(pp('P(1+r)^n', ['P', 'r', 'n']), 'P(1 + r)^n');
	assert.equal(pp('v^2 sin(2t pi/180)/9.81', ['v', 't']), 'v^2 sin(2tπ ÷ 180) ÷ 9.81');
	assert.equal(pp('exp(-x^2/2)/sqrt(2pi)', ['x']), 'exp(−x^2 ÷ 2) ÷ √(2π)');
	assert.equal(pp('3x^2 - 24x + 60', ['x']), '3x^2 − 24x + 60');
	assert.equal(pp('2^(x+1)', ['x']), '2^(x + 1)');
	assert.equal(pp('x*2', ['x']), 'x × 2', '右边是纯数字要写 ×，不然像 x2');
	assert.equal(pp('(a/b)*c', ['a', 'b', 'c']), 'a ÷ b × c', '除法后面不省乘号');
	assert.equal(pp('a-(b-c)', ['a', 'b', 'c']), 'a − (b − c)', '右结合要括号');
	const r = parseExpr('P(1+r)^n', ['P', 'r', 'n']);
	assert.ok(r.ok && r.pretty.some((g) => g.sup && g.s === 'n'), '指数是上标段');
	for (let seed = 1; seed <= RUNS; seed++) {
		const res = parseExpr(show(gen(rng(seed * 31), 4, ["x", "a"])), ['x', 'a']);
		if (res.ok) assert.ok(segText(res.pretty).length > 0, `seed ${seed}`);
	}
});

test('MathML：排版树和代入行（代入的数只来自 env，代入后乘号一律写 ×）', async () => {
	const { mathml, mathText } = await import('../../src/lib/visual/expr.ts');
	const r = parseExpr('P(1+r)^n', ['P', 'r', 'n']);
	assert.ok(r.ok);
	assert.equal(mathText(mathml(r.ast)), 'P(1+r)^(n)');
	assert.equal(mathText(mathml(r.ast, { env: { P: 1000, r: 0.05, n: 10 } })), '1000×(1+0.05)^(10)');
	const t = mathml(r.ast, { color: { P: 1, r: 2 } });
	const tags = JSON.stringify(t);
	assert.ok(tags.includes('"cls":"c1"') && tags.includes('"cls":"c2"'), '变量带数据色槽');
	const q = parseExpr('a - x', ['a', 'x']);
	assert.ok(q.ok);
	assert.equal(mathText(mathml(q.ast, { rename: { x: 'Q' } })), 'a−Q', 'x 换成轴名记号');
	assert.equal(mathText(mathml(q.ast, { env: { a: -3 }, rename: { x: 'Q' } })), '(−3)−Q', '负数代入加括号');
	const f = parseExpr('(100-20)/4', []);
	assert.ok(f.ok && mathml(f.ast).tag === 'mfrac', '除法排成分数');
	// 标签只会是那 7 种（组件按 tag 建元素）
	const ok = new Set(['mrow', 'mi', 'mn', 'mo', 'msup', 'mfrac', 'msqrt']);
	for (let seed = 1; seed <= RUNS; seed++) {
		const res = parseExpr(show(gen(rng(seed * 53), 4, ['x', 'a'])), ['x', 'a']);
		if (!res.ok) continue;
		const walk = (n: { tag: string; kids?: unknown[] }): void => {
			assert.ok(ok.has(n.tag), n.tag);
			(n.kids as { tag: string }[] | undefined)?.forEach(walk);
		};
		walk(mathml(res.ast, { env: { x: 1.5, a: -2 } }));
	}
});
