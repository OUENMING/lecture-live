// lib/visual/expr.ts —— 模型写的数学表达式 → 能求值的函数。只认白名单，不用 eval / Function / math.js
// （调研 §3：math.js 官方警告任意表达式解析风险、历史上有沙盒逃逸）。
//
// 对外：parseExpr(src, vars) → { ok: true, fn, used } | { ok: false, error }
//   - vars：允许出现的变量名（如 ['x', 'a']）；不在里面的名字一律拒（不猜「ab」是 a·b）。
//   - fn(env)：缺变量按 NaN；结果非有限数（除零、ln 负数）返回 NaN —— 画图时当断点，不抛。
//   - 任何非法输入只返回 { ok:false }，不抛异常（性质测试钉着：随机串也不崩）。
// 语法：数字（含 1.5e-3）、+ - * / ^（右结合，-x^2 = -(x^2)）、括号、函数调用、常数 pi / π / e；
//   隐式乘法只在「数字、变量 / 常数或右括号」后面紧跟「名字或左括号」时成立（2x、3(x+1)、x(1-x)、(x+1)(x-1)、2pi），其余一律拒。
// 上限：长度 ≤ MAX_LEN、节点 ≤ MAX_NODES、嵌套 ≤ MAX_DEPTH。

export const MAX_LEN = 160;
export const MAX_NODES = 64;
export const MAX_DEPTH = 16;

type Fn = (...a: number[]) => number;
const F1: Record<string, Fn> = {
	sin: Math.sin,
	cos: Math.cos,
	tan: Math.tan,
	asin: Math.asin,
	acos: Math.acos,
	atan: Math.atan,
	sinh: Math.sinh,
	cosh: Math.cosh,
	tanh: Math.tanh,
	exp: Math.exp,
	ln: Math.log,
	log: Math.log10,
	sqrt: Math.sqrt,
	abs: Math.abs,
	floor: Math.floor,
	ceil: Math.ceil,
	sign: Math.sign
};
const F2: Record<string, Fn> = { min: Math.min, max: Math.max };
const CONST: Record<string, number> = { pi: Math.PI, π: Math.PI, e: Math.E };
export const FUNCTIONS = [...Object.keys(F1), ...Object.keys(F2)];

type Node =
	| { t: 'n'; v: number; c?: string }
	| { t: 'v'; name: string }
	| { t: 'neg'; a: Node }
	| { t: 'op'; op: '+' | '-' | '*' | '/' | '^'; a: Node; b: Node }
	| { t: 'call'; f: string; args: Node[] };

/** 解析好的表达式（不透明；只给 mathml 用） */
export type Expr = { readonly __expr: unique symbol };

type Tok = { k: 'num'; v: number } | { k: 'id'; v: string } | { k: 'sym'; v: string };

export type ParseResult = { ok: true; fn: (env: Record<string, number>) => number; used: string[]; pretty: Seg[]; ast: Expr } | { ok: false; error: string };

class ExprError extends Error {}
const fail = (msg: string): never => {
	throw new ExprError(msg);
};

function tokenize(src: string): Tok[] {
	const s = src.replace(/[−–]/g, '-').replace(/[×·]/g, '*').replace(/÷/g, '/').replace(/\*\*/g, '^');
	const out: Tok[] = [];
	let i = 0;
	while (i < s.length) {
		const c = s[i];
		if (c === ' ' || c === '\t') {
			i++;
			continue;
		}
		const num = /^(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?/.exec(s.slice(i));
		if (num) {
			out.push({ k: 'num', v: Number(num[0]) });
			i += num[0].length;
			continue;
		}
		const id = /^([A-Za-z_][A-Za-z_0-9]*|π)/.exec(s.slice(i));
		if (id) {
			out.push({ k: 'id', v: id[0] });
			i += id[0].length;
			continue;
		}
		if ('+-*/^(),'.includes(c)) {
			out.push({ k: 'sym', v: c });
			i++;
			continue;
		}
		fail(`不认识的字符「${c}」`);
	}
	return out;
}

function parse(toks: Tok[], vars: ReadonlySet<string>): Node {
	let i = 0;
	let nodes = 0;
	const peek = () => toks[i];
	const isSym = (v: string) => peek()?.k === 'sym' && peek()!.v === v;
	const count = (n: Node, depth: number): Node => {
		if (++nodes > MAX_NODES) fail(`表达式太长（超过 ${MAX_NODES} 个节点）`);
		if (depth > MAX_DEPTH) fail(`嵌套太深（超过 ${MAX_DEPTH} 层）`);
		return n;
	};

	// sum := term (('+'|'-') term)*
	const sum = (d: number): Node => {
		let a = term(d);
		while (isSym('+') || isSym('-')) {
			const op = toks[i++].v as '+' | '-';
			a = count({ t: 'op', op, a, b: term(d) }, d);
		}
		return a;
	};
	// term := unary (('*'|'/'|隐式) unary)*
	const term = (d: number): Node => {
		let a = unary(d);
		for (;;) {
			if (isSym('*') || isSym('/')) {
				const op = toks[i++].v as '*' | '/';
				a = count({ t: 'op', op, a, b: unary(d) }, d);
			} else if (implicitNext()) {
				a = count({ t: 'op', op: '*', a, b: power(d) }, d);
			} else return a;
		}
	};
	// 隐式乘法：上一个记号是数字、名字（到这里只可能是变量 / 常数，函数名已连括号吃掉）或 ')'，下一个是名字或 '('
	const implicitNext = () => {
		const prev = toks[i - 1];
		const next = peek();
		if (!prev || !next) return false;
		const prevOk = prev.k === 'num' || prev.k === 'id' || (prev.k === 'sym' && prev.v === ')');
		const nextOk = next.k === 'id' || (next.k === 'sym' && next.v === '(');
		return prevOk && nextOk;
	};
	// unary := '-' unary | '+' unary | power
	const unary = (d: number): Node => {
		if (isSym('-')) {
			i++;
			return count({ t: 'neg', a: unary(d + 1) }, d);
		}
		if (isSym('+')) {
			i++;
			return unary(d + 1);
		}
		return power(d);
	};
	// power := atom ('^' unary)?   —— 右结合，且 2^-1 合法
	const power = (d: number): Node => {
		const a = atom(d);
		if (isSym('^')) {
			i++;
			return count({ t: 'op', op: '^', a, b: unary(d + 1) }, d);
		}
		return a;
	};
	const atom = (d: number): Node => {
		const t = peek();
		if (!t) return fail('表达式不完整');
		if (t.k === 'num') {
			i++;
			return count({ t: 'n', v: t.v }, d);
		}
		if (t.k === 'sym' && t.v === '(') {
			i++;
			const inner = sum(d + 1);
			if (!isSym(')')) fail('括号没配对');
			i++;
			return inner;
		}
		if (t.k === 'id') {
			i++;
			const name = t.v;
			if (name in F1 || name in F2) {
				if (!isSym('(')) fail(`函数 ${name} 后面要跟括号`);
				i++;
				const args: Node[] = [sum(d + 1)];
				while (isSym(',')) {
					i++;
					args.push(sum(d + 1));
				}
				if (!isSym(')')) fail('括号没配对');
				i++;
				const want = name in F1 ? 1 : 2;
				if (args.length !== want) fail(`${name} 要 ${want} 个参数`);
				return count({ t: 'call', f: name, args }, d);
			}
			if (vars.has(name)) return count({ t: 'v', name }, d);
			if (name in CONST) return count({ t: 'n', v: CONST[name], c: name }, d);
			return fail(`不认识的名字「${name}」`);
		}
		return fail(`这里不该出现「${t.v}」`);
	};

	const root = sum(0);
	if (i < toks.length) fail(`多余的「${toks[i].v}」`);
	return root;
}

function compile(n: Node): (env: Record<string, number>) => number {
	switch (n.t) {
		case 'n': {
			const v = n.v;
			return () => v;
		}
		case 'v': {
			const name = n.name;
			return (env) => env[name] ?? NaN;
		}
		case 'neg': {
			const a = compile(n.a);
			return (env) => -a(env);
		}
		case 'call': {
			const f = F1[n.f] ?? F2[n.f];
			const args = n.args.map(compile);
			return (env) => f(...args.map((g) => g(env)));
		}
		case 'op': {
			const a = compile(n.a);
			const b = compile(n.b);
			switch (n.op) {
				case '+':
					return (env) => a(env) + b(env);
				case '-':
					return (env) => a(env) - b(env);
				case '*':
					return (env) => a(env) * b(env);
				case '/':
					return (env) => a(env) / b(env);
				case '^':
					return (env) => a(env) ** b(env);
			}
		}
	}
}

function usedVars(n: Node, out: Set<string>): Set<string> {
	if (n.t === 'v') out.add(n.name);
	else if (n.t === 'neg') usedVars(n.a, out);
	else if (n.t === 'op') {
		usedVars(n.a, out);
		usedVars(n.b, out);
	} else if (n.t === 'call') n.args.forEach((a) => usedVars(a, out));
	return out;
}

export function parseExpr(src: unknown, vars: readonly string[]): ParseResult {
	if (typeof src !== 'string') return { ok: false, error: '表达式应为字符串' };
	if (src.length > MAX_LEN) return { ok: false, error: `表达式超过 ${MAX_LEN} 字` };
	if (!src.trim()) return { ok: false, error: '表达式为空' };
	try {
		const root = parse(tokenize(src), new Set(vars));
		const raw = compile(root);
		const fn = (env: Record<string, number>) => {
			const y = raw(env);
			return Number.isFinite(y) ? y : NaN;
		};
		return { ok: true, fn, used: [...usedVars(root, new Set())], pretty: merge(show(root, false)), ast: root as unknown as Expr };
	} catch (e) {
		if (e instanceof ExprError) return { ok: false, error: e.message };
		// 深递归爆栈等：同样只报不抛
		return { ok: false, error: '表达式无法解析' };
	}
}

// ---------- 显示：AST → 数学写法（上标、π、×、÷、√）。只管显示，计算永远用原表达式 ----------

/** 一段显示文字；sup = 上标（指数里的一切都是上标，不再嵌套） */
export interface Seg {
	s: string;
	sup: boolean;
}

const PREC = (n: Node): number => (n.t === 'op' ? { '+': 1, '-': 1, '*': 2, '/': 2, '^': 4 }[n.op] : n.t === 'neg' ? 3 : 5);
const isAtomLike = (n: Node): boolean => n.t === 'v' || n.t === 'call' || (n.t === 'n' && n.c !== undefined) || (n.t === 'op' && n.op === '^' && isAtomLike(n.a));

function num(v: number): string {
	return String(+v.toPrecision(10)).replace('-', '−');
}

function show(n: Node, sup: boolean): Seg[] {
	const t = (s: string): Seg[] => [{ s, sup }];
	const wrap = (c: Node, need: boolean) => (need ? [...t('('), ...show(c, sup), ...t(')')] : show(c, sup));
	switch (n.t) {
		case 'n':
			return t(n.c ? (n.c === 'e' ? 'e' : 'π') : num(n.v));
		case 'v':
			return t(n.name);
		case 'neg':
			return [...t('−'), ...wrap(n.a, PREC(n.a) < 3)];
		case 'call':
			if (n.f === 'sqrt') return [...t('√('), ...show(n.args[0], sup), ...t(')')];
			if (n.f === 'abs') return [...t('|'), ...show(n.args[0], sup), ...t('|')];
			return [...t(`${n.f}(`), ...n.args.flatMap((a, i) => [...(i ? t(', ') : []), ...show(a, sup)]), ...t(')')];
		case 'op': {
			const p = PREC(n);
			if (n.op === '^') {
				const base = wrap(n.a, PREC(n.a) <= 4 && n.a.t !== 'call');
				const exp = show(n.b, true).map((g) => ({ ...g, sup: true }));
				return [...base, ...exp];
			}
			const left = wrap(n.a, PREC(n.a) < p);
			const right = wrap(n.b, PREC(n.b) < p || (PREC(n.b) === p && (n.op === '-' || n.op === '/')));
			if (n.op === '*') {
				// 数字或常数在前、后面是字母 / 函数 / 括号：省略乘号（2x、2πt、P(1 + r)）
				// 右边是字母 / 函数 / 常数 / 括号、左边不是除法时省略乘号（2x、2tπ、v² sin(…)、P(1 + r)）；右边是纯数字一律写 ×
				const rightNum = n.b.t === 'n' && n.b.c === undefined;
				const leftDiv = n.a.t === 'op' && n.a.op === '/';
				const rightParen = PREC(n.b) < p || (n.b.t === 'op' && n.b.op === '^' && PREC(n.b.a) <= 4);
				if (!rightNum && !leftDiv && (isAtomLike(n.b) || rightParen)) return [...left, ...(n.b.t === 'call' ? t(' ') : []), ...right];
				return [...left, ...t(' × '), ...right];
			}
			return [...left, ...t(n.op === '+' ? ' + ' : n.op === '-' ? ' − ' : ' ÷ '), ...right];
		}
	}
}

function merge(segs: Seg[]): Seg[] {
	const out: Seg[] = [];
	for (const g of segs) {
		const last = out[out.length - 1];
		if (last && last.sup === g.sup) last.s += g.s;
		else out.push({ ...g });
	}
	return out;
}

/** 纯文本版（无障碍 / 测试用）：上标写成 ^(…) */
export function segText(segs: Seg[]): string {
	return segs.map((g) => (g.sup ? (/^[\w.π]+$/.test(g.s) ? `^${g.s}` : `^(${g.s})`) : g.s)).join('');
}

// ---------- MathML：浏览器原生排版（不引 KaTeX）。只由 AST 生成，名字都过了白名单，没有注入面 ----------

export interface MathOpts {
	/** 给了就把变量换成当前值（代入那一行） */
	env?: Record<string, number>;
	/** 变量 → 显示名（x → Q） */
	rename?: Record<string, string>;
	/** 变量 → 数据色序号 1–4（S4：滑块、曲线、公式里同一个变量同一个标记） */
	color?: Record<string, number>;
	/** 代入时数字的有效位数 */
	digits?: number;
}

/** MathML 节点树（不拼 HTML 字符串：组件按树逐个建元素，没有 {@html}） */
export interface MNode {
	tag: 'mrow' | 'mi' | 'mn' | 'mo' | 'msup' | 'mfrac' | 'msqrt';
	cls?: string;
	text?: string;
	kids?: MNode[];
}
const FN_NAME: Record<string, string> = { ln: 'ln', log: 'log' };

/** 表达式 → MathML 节点（外层 <math> 由组件给） */
export function mathml(ast: Expr, o: MathOpts = {}): MNode {
	const root = ast as unknown as Node;
	const digits = o.digits ?? 4;
	const mo = (x: string): MNode => ({ tag: 'mo', text: x });
	const row = (...kids: MNode[]): MNode => ({ tag: 'mrow', kids });
	const paren = (inner: MNode) => row(mo('('), inner, mo(')'));
	const cls = (name: string) => (o.color?.[name] ? `c${o.color[name]}` : undefined);
	// 渲染时的优先级：分数排成 mfrac，算原子
	const prec = (n: Node, inSup: boolean): number => (n.t === 'op' && n.op === '/' && !inSup ? 5 : n.t === 'n' && o.env === undefined ? 5 : n.t === 'n' && n.v < 0 ? 3 : PREC(n));
	const isNum = (n: Node) => n.t === 'n' && n.c === undefined;
	const sub = (n: Node) => o.env !== undefined && n.t === 'v' && n.name in o.env;
	const go = (n: Node, inSup: boolean): MNode => {
		const wrap = (c: Node, need: boolean) => (need ? paren(go(c, inSup)) : go(c, inSup));
		switch (n.t) {
			case 'n':
				return n.c ? { tag: 'mi', text: n.c === 'e' ? 'e' : 'π' } : { tag: 'mn', text: num(n.v) };
			case 'v': {
				if (sub(n)) {
					const v = o.env![n.name];
					const t: MNode = { tag: 'mn', cls: cls(n.name), text: Number.isFinite(v) ? String(+v.toPrecision(digits)).replace('-', '−') : '?' };
					return v < 0 ? paren(t) : t;
				}
				return { tag: 'mi', cls: cls(n.name), text: o.rename?.[n.name] ?? n.name };
			}
			case 'neg':
				return row(mo('−'), wrap(n.a, prec(n.a, inSup) < 3));
			case 'call': {
				if (n.f === 'sqrt') return { tag: 'msqrt', kids: [go(n.args[0], inSup)] };
				if (n.f === 'abs') return row(mo('|'), go(n.args[0], inSup), mo('|'));
				if (n.f === 'exp' && !inSup) return { tag: 'msup', kids: [{ tag: 'mi', text: 'e' }, row(go(n.args[0], true))] };
				const args = n.args.flatMap((a, i) => (i ? [mo(','), go(a, inSup)] : [go(a, inSup)]));
				return row({ tag: 'mi', text: FN_NAME[n.f] ?? n.f }, mo('\u2061'), paren(row(...args)));
			}
			case 'op': {
				if (n.op === '^') {
					const bp = prec(n.a, inSup);
					return { tag: 'msup', kids: [wrap(n.a, bp <= 4 && n.a.t !== 'call'), row(go(n.b, true))] };
				}
				if (n.op === '/' && !inSup) return { tag: 'mfrac', kids: [row(go(n.a, inSup)), row(go(n.b, inSup))] };
				const p = PREC(n);
				const left = wrap(n.a, prec(n.a, inSup) < p);
				const rp = prec(n.b, inSup);
				const right = wrap(n.b, rp < p || (rp === p && (n.op === '-' || n.op === '/')));
				if (n.op === '*') {
					// 代入后两边有数：必须写 ×；否则沿用显示版的省乘号规则
					const subbed = o.env !== undefined && (isNum(n.b) || sub(n.b) || isNum(n.a) || sub(n.a));
					const rightParen = rp < p || (n.b.t === 'op' && n.b.op === '^' && prec(n.b.a, inSup) <= 4);
					if (!subbed && !isNum(n.b) && (isAtomLike(n.b) || rightParen)) return row(left, mo('\u2062'), right);
					return row(left, mo('×'), right);
				}
				return row(left, mo(n.op === '+' ? '+' : n.op === '-' ? '−' : '/'), right);
			}
		}
	};
	return go(root, false);
}

/** 节点树 → 纯文本（测试、无障碍兜底） */
export function mathText(n: MNode): string {
	if (n.tag === 'msup') return `${mathText(n.kids![0])}^(${mathText(n.kids![1])})`;
	if (n.tag === 'mfrac') return `(${mathText(n.kids![0])})/(${mathText(n.kids![1])})`;
	if (n.tag === 'msqrt') return `√(${mathText(n.kids![0])})`;
	if (n.text !== undefined) return n.text === '\u2061' || n.text === '\u2062' ? '' : n.text;
	return (n.kids ?? []).map(mathText).join('');
}
