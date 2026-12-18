// lib/visual/registry.ts —— 问答出图的注册表：kind → { 版本、schema、语义校验、提示词片段、文字摘要 }。
// 规格：docs/PLAN-ai-visual-20261217.md §2、取舍表 docs/experiments/ai_visual_20261217/README.md。
// 对外只有四样：
//   checkVisual(raw, ctx?) → { ok, spec } | { ok:false, issues }   三层校验里的 L0 形状 + L1 引用接地 + L2 语义，全是纯函数
//   visualText(spec)       → 一段文字（图的无障碍摘要，也是退文字时显示的内容）
//   promptFor(kinds)       → 系统提示（固定规则在前吃前缀缓存，只带选中 kind 的片段）
//   responseSchema(kinds)  → 给 OpenRouter json_schema strict 的 schema：{ fit, reason, visual | null }
// 加一个 kind = 在 KINDS 里加一项（+ Visual.svelte 里一行组件映射），系统提示和 schema 自动跟着变（R9）。
// 渲染组件不在这里（这个文件要能在 node 里给评测脚本用，不能 import .svelte）。

import { parseExpr, FUNCTIONS } from './expr.ts';
import { arr, bool, byKind, type Infer, type Issue, nullable, num, obj, oneOf, type Schema, str } from './schema.ts';

/** 规格版本：改了某个 kind 的字段就加一，旧版本的存档退文字，不写迁移（调研 §9.2） */
export const VISUAL_V = 1;

const BIG = 1e9;
const seq = num({ min: 0, max: 1e7, int: true });
const envelope = <K extends string>(kind: K) => ({
	v: num({ min: VISUAL_V, max: VISUAL_V, int: true }),
	kind: oneOf([kind] as const),
	title: str({ max: 40 }),
	title_en: str({ max: 60 }),
	/** 一行图注：这张图画的是什么、依据哪句（总筹 12-17：图挂在答案下面，可能和答案各说各的） */
	caption: str({ max: 80 }),
	refs: arr(seq, { max: 4 }),
	/** 追问按钮（S5）：学生看完图可能接着问的短问句，点了当问题发出去 */
	next: arr(str({ max: 30 }), { max: 2 })
});

// ---------- 各 kind 的形状 ----------

const range = obj({ min: num({ min: -BIG, max: BIG }), max: num({ min: -BIG, max: BIG }), label: str({ min: 0, max: 16 }) });

/** S12「演示一遍」：哪个滑块从多少走到多少（点了才走，约 2.5 s，用户一碰就接手） */
const playS = obj({ var: str({ max: 8 }), from: num({ min: -BIG, max: BIG }), to: num({ min: -BIG, max: BIG }) });

const plotS = obj({
	...envelope('plot'),
	x: range,
	y: nullable(range),
	params: arr(
		obj({
			name: str({ max: 8 }),
			/** 显示记号（θ、Δp、σ）：表达式里仍用 name，只在公式排版和滑块上显示它；null = 显示 name */
			sym: nullable(str({ max: 4 })),
			label: str({ max: 20 }),
			min: num({ min: -BIG, max: BIG }),
			max: num({ min: -BIG, max: BIG }),
			value: num({ min: -BIG, max: BIG })
		}),
		{ max: 3 }
	),
	curves: arr(obj({ expr: str({ max: 160 }), label: str({ max: 24 }) }), { min: 1, max: 3 }),
	marks: arr(
		obj({
			type: oneOf(['tangent', 'area', 'point', 'vline', 'hline'] as const),
			curve: num({ min: 0, max: 2, int: true }),
			at: str({ max: 60 }),
			to: nullable(str({ max: 60 })),
			label: nullable(str({ max: 16 }))
		}),
		{ max: 4 }
	),
	play: nullable(playS)
});

const formulaS = obj({
	...envelope('formula'),
	expr: str({ max: 160 }),
	vars: arr(
		obj({
			name: str({ max: 8 }),
			/** 显示记号（θ、Δp、σ）：表达式里仍用 name，只在公式排版和滑块上显示它；null = 显示 name */
			sym: nullable(str({ max: 4 })),
			label: str({ max: 20 }),
			unit: nullable(str({ max: 10 })),
			min: num({ min: -BIG, max: BIG }),
			max: num({ min: -BIG, max: BIG }),
			value: num({ min: -BIG, max: BIG })
		}),
		{ min: 1, max: 4 }
	),
	result: obj({ label: str({ max: 20 }), unit: nullable(str({ max: 10 })), digits: num({ min: 0, max: 6, int: true }) }),
	play: nullable(playS)
});

const flowS = obj({
	...envelope('flow'),
	direction: oneOf(['down', 'right'] as const),
	nodes: arr(obj({ id: str({ max: 12 }), label: str({ max: 24 }), detail: nullable(str({ max: 80 })) }), { min: 2, max: 12 }),
	edges: arr(obj({ from: str({ max: 12 }), to: str({ max: 12 }), label: nullable(str({ max: 16 })) }), { min: 1, max: 16 })
});

const compareS = obj({
	...envelope('compare'),
	columns: arr(str({ max: 20 }), { min: 2, max: 4 }),
	rows: arr(obj({ label: str({ max: 20 }), cells: arr(str({ max: 60 }), { min: 2, max: 4 }) }), { min: 1, max: 8 })
});

const stepsS = obj({
	...envelope('steps'),
	steps: arr(
		obj({
			title: str({ max: 30 }),
			body: str({ max: 160 }),
			calc: nullable(obj({ expr: str({ max: 120 }), value: num({ min: -BIG, max: BIG }), unit: nullable(str({ max: 10 })) }))
		}),
		{ min: 2, max: 8 }
	)
});

const quizS = obj({
	...envelope('quiz'),
	question: str({ max: 120 }),
	options: arr(obj({ text: str({ max: 60 }), correct: bool(), why: str({ max: 100 }) }), { min: 2, max: 4 })
});

export type PlotSpec = Infer<typeof plotS>;
export type FormulaSpec = Infer<typeof formulaS>;
export type FlowSpec = Infer<typeof flowS>;
export type CompareSpec = Infer<typeof compareS>;
export type StepsSpec = Infer<typeof stepsS>;
export type QuizSpec = Infer<typeof quizS>;
export type VisualSpec = PlotSpec | FormulaSpec | FlowSpec | CompareSpec | StepsSpec | QuizSpec;

// ---------- L2 语义校验（代码能验的都在这里验；schema 只管形状） ----------

const RESERVED = new Set(['x', 'y', 'e', 'pi', ...FUNCTIONS]);
const NAME = /^[a-z][a-z0-9_]{0,7}$/i;

function checkNames(names: string[], path: string, is: Issue[]) {
	const seen = new Set<string>();
	names.forEach((n, i) => {
		if (!NAME.test(n) || RESERVED.has(n)) is.push({ path: `${path}[${i}].name`, msg: `变量名「${n}」不可用（字母开头、≤8 位，不能是 x / y / e / pi 或函数名）` });
		if (seen.has(n)) is.push({ path: `${path}[${i}].name`, msg: `变量名「${n}」重复` });
		seen.add(n);
	});
}

const SYM = /^[\p{L}][\p{L}\p{N}′*_]{0,3}$/u;
function checkSyms(items: { sym: string | null }[], path: string, is: Issue[]) {
	items.forEach((v, i) => {
		if (v.sym !== null && !SYM.test(v.sym)) is.push({ path: `${path}[${i}].sym`, msg: `记号「${v.sym}」不可用（字母开头、≤4 个字符，不带空格和运算符）` });
	});
}

function checkSliders(ps: { min: number; max: number; value: number }[], path: string, is: Issue[]) {
	ps.forEach((p, i) => {
		if (!(p.min < p.max)) is.push({ path: `${path}[${i}]`, msg: 'min 要小于 max' });
		else if (p.value < p.min || p.value > p.max) is.push({ path: `${path}[${i}].value`, msg: `默认值 ${p.value} 不在 [${p.min}, ${p.max}]` });
	});
}

/** 一条曲线在 x 范围里能算出有限值的比例（< 20% 基本是表达式写错了，比如 ln 画在负半轴） */
export function finiteShare(fn: (env: Record<string, number>) => number, x0: number, x1: number, env: Record<string, number>, n = 60): number {
	let ok = 0;
	for (let i = 0; i <= n; i++) if (Number.isFinite(fn({ ...env, x: x0 + ((x1 - x0) * i) / n }))) ok++;
	return ok / (n + 1);
}

function semPlot(s: PlotSpec, is: Issue[]) {
	if (!(s.x.min < s.x.max)) is.push({ path: '$.x', msg: 'x.min 要小于 x.max' });
	if (s.y && !(s.y.min < s.y.max)) is.push({ path: '$.y', msg: 'y.min 要小于 y.max' });
	const names = s.params.map((p) => p.name);
	checkNames(names, '$.params', is);
	checkSliders(s.params, '$.params', is);
	checkSyms(s.params, '$.params', is);
	const env = Object.fromEntries(s.params.map((p) => [p.name, p.value]));
	s.curves.forEach((c, i) => {
		const r = parseExpr(c.expr, ['x', ...names]);
		if (!r.ok) is.push({ path: `$.curves[${i}].expr`, msg: r.error });
		else if (s.x.min < s.x.max && finiteShare(r.fn, s.x.min, s.x.max, env) < 0.2)
			is.push({ path: `$.curves[${i}].expr`, msg: '在给定 x 范围里几乎算不出值，检查表达式或 x 范围' });
	});
	s.marks.forEach((m, i) => {
		if (m.type !== 'vline' && m.type !== 'hline' && m.curve >= s.curves.length) is.push({ path: `$.marks[${i}].curve`, msg: '没有这条曲线' });
		for (const k of ['at', 'to'] as const) {
			const src = m[k];
			if (src === null) continue;
			const r = parseExpr(src, names);
			if (!r.ok) is.push({ path: `$.marks[${i}].${k}`, msg: r.error });
			else if (!Number.isFinite(r.fn(env))) is.push({ path: `$.marks[${i}].${k}`, msg: '默认参数下算不出数' });
		}
		if (m.type === 'area' && m.to === null) is.push({ path: `$.marks[${i}].to`, msg: 'area 要给 to（面积右端）' });
	});
	checkPlay(s.play, s.params, is);
}

function checkPlay(play: { var: string; from: number; to: number } | null, sliders: { name: string; min: number; max: number }[], is: Issue[]) {
	if (!play) return;
	const sl = sliders.find((x) => x.name === play.var);
	if (!sl) return void is.push({ path: '$.play.var', msg: `没有叫「${play.var}」的滑块` });
	if (play.from === play.to) is.push({ path: '$.play', msg: 'from 和 to 一样，演示不出变化' });
	for (const k of ['from', 'to'] as const)
		if (play[k] < sl.min || play[k] > sl.max) is.push({ path: `$.play.${k}`, msg: `${play[k]} 不在滑块范围 [${sl.min}, ${sl.max}]` });
}

function semFormula(s: FormulaSpec, is: Issue[]) {
	const names = s.vars.map((v) => v.name);
	checkNames(names, '$.vars', is);
	checkSliders(s.vars, '$.vars', is);
	checkSyms(s.vars, '$.vars', is);
	const r = parseExpr(s.expr, names);
	if (!r.ok) is.push({ path: '$.expr', msg: r.error });
	else if (!Number.isFinite(r.fn(Object.fromEntries(s.vars.map((v) => [v.name, v.value]))))) is.push({ path: '$.expr', msg: '默认值下算不出结果' });
	checkPlay(s.play, s.vars, is);
}

function semFlow(s: FlowSpec, is: Issue[]) {
	const ids = new Set<string>();
	s.nodes.forEach((n, i) => {
		if (ids.has(n.id)) is.push({ path: `$.nodes[${i}].id`, msg: `节点 id「${n.id}」重复` });
		ids.add(n.id);
	});
	s.edges.forEach((e, i) => {
		if (!ids.has(e.from)) is.push({ path: `$.edges[${i}].from`, msg: `没有节点「${e.from}」` });
		if (!ids.has(e.to)) is.push({ path: `$.edges[${i}].to`, msg: `没有节点「${e.to}」` });
		if (e.from === e.to) is.push({ path: `$.edges[${i}]`, msg: '不能自己连自己' });
	});
}

function semCompare(s: CompareSpec, is: Issue[]) {
	s.rows.forEach((r, i) => {
		if (r.cells.length !== s.columns.length) is.push({ path: `$.rows[${i}].cells`, msg: `要 ${s.columns.length} 格，给了 ${r.cells.length}` });
	});
}

/** 步骤里写的数和代码算的差多少算对：按模型写出的小数位四舍五入的半个单位，至少 1e-9 */
export function calcMatches(computed: number, claimed: number): boolean {
	const dec = (String(claimed).split('.')[1] ?? '').replace(/e.*/i, '').length;
	const tol = Math.max(1e-9, 0.5 * 10 ** -dec, Math.abs(claimed) * 1e-9);
	return Math.abs(computed - claimed) <= tol;
}

function semSteps(s: StepsSpec, is: Issue[]) {
	s.steps.forEach((st, i) => {
		if (!st.calc) return;
		const r = parseExpr(st.calc.expr, []);
		if (!r.ok) is.push({ path: `$.steps[${i}].calc.expr`, msg: r.error });
		else {
			const got = r.fn({});
			if (!Number.isFinite(got) || !calcMatches(got, st.calc.value))
				is.push({ path: `$.steps[${i}].calc.value`, msg: `代码算出 ${Number.isFinite(got) ? +got.toPrecision(8) : '无效'}，写的是 ${st.calc.value}` });
		}
	});
}

function semQuiz(s: QuizSpec, is: Issue[]) {
	const n = s.options.filter((o) => o.correct).length;
	if (n !== 1) is.push({ path: '$.options', msg: `要正好 1 个正确选项，现在 ${n} 个` });
}

// ---------- 文字摘要（role=img 的 aria-label，也是退文字时显示的内容） ----------

const head = (s: { title: string; caption: string }) => `${s.title}：${s.caption}`;

const textOf = {
	plot: (s: PlotSpec) =>
		`${head(s)}。函数图，横轴 ${s.x.label || 'x'} 从 ${s.x.min} 到 ${s.x.max}；` +
		s.curves.map((c) => `${c.label}：y = ${c.expr}`).join('；') +
		(s.params.length ? `。可调：${s.params.map((p) => `${p.label} ${p.name} = ${p.value}`).join('，')}` : ''),
	formula: (s: FormulaSpec) => `${head(s)}。${s.result.label} = ${s.expr}，其中 ${s.vars.map((v) => `${v.name} 是${v.label}`).join('，')}`,
	flow: (s: FlowSpec) => {
		const label = new Map(s.nodes.map((n) => [n.id, n.label]));
		return `${head(s)}。` + s.edges.map((e) => `${label.get(e.from)} → ${label.get(e.to)}${e.label ? `（${e.label}）` : ''}`).join('；');
	},
	compare: (s: CompareSpec) => `${head(s)}。` + s.rows.map((r) => `${r.label}：` + r.cells.map((c, i) => `${s.columns[i]} ${c}`).join('，')).join('；'),
	steps: (s: StepsSpec) => `${head(s)}。` + s.steps.map((st, i) => `第 ${i + 1} 步 ${st.title}：${st.body}`).join('；'),
	quiz: (s: QuizSpec) => `${head(s)}。${s.question} ` + s.options.map((o, i) => `${String.fromCharCode(65 + i)}. ${o.text}`).join(' ')
};

// ---------- 提示词片段（TS 签名 + 1 个例子；取舍表 #8） ----------

interface KindDef {
	schema: Schema<VisualSpec>;
	sem: (s: never, is: Issue[]) => void;
	text: (s: never) => string;
	/** 什么时候用它（给模型选） */
	when: string;
	/** 字段签名与写法要点 */
	sig: string;
	example: object;
}

const ENV_SIG = 'v:1, kind, title(中文≤40), title_en(≤60), caption(一行图注≤80：画的是什么、依据哪句), refs(句号 seq ≤4，必须来自上下文里的 [#seq]), next(≤2 个追问短句，每句≤30字)';

export const KINDS = {
	plot: {
		schema: plotS,
		sem: semPlot,
		text: textOf.plot,
		when: '函数关系 / 曲线形状 / 参数变化怎么影响图像 / 切线、面积、交点（数学、经济、物理、工程）',
		sig: `x{min,max,label}, y{min,max,label}|null(自动), params[{name,sym|null,label,min,max,value}]≤3(滑块，name 用于表达式), curves[{expr,label}]1–3(expr 的自变量一律写 x，横轴叫什么写在 x.label), marks[{type:tangent|area|point|vline|hline, curve(曲线序号), at(表达式，可含 params), to(area 的右端)|null, label|null}]≤4, play{var(某个 params 的 name),from,to}|null(「演示一遍」：滑块自己走一遍；只在「这个量变了图怎么变」正是要点时给)`,
		example: {
			v: 1, kind: 'plot', title: '边际成本与平均成本', title_en: 'MC and AC', caption: '老师给的 C(Q) = Q³ − 12Q² + 60Q，MC 在 AC 最低点穿过 AC', refs: [155], next: ['为什么 MC 一定穿过 AC 的最低点？'],
			x: { min: 0, max: 12, label: 'Q' }, y: null, params: [],
			curves: [{ expr: '3x^2 - 24x + 60', label: 'MC' }, { expr: 'x^2 - 12x + 60', label: 'AC' }],
			marks: [{ type: 'point', curve: 1, at: '6', to: null, label: 'AC 最低' }], play: null
		}
	},
	formula: {
		schema: formulaS,
		sem: semFormula,
		text: textOf.formula,
		when: '一条公式里各变量怎么影响结果，要能拖动输入看结果（理化、金融、统计）',
		sig: 'expr(结果的表达式，只用 vars 的 name), vars[{name,sym|null,label,unit|null,min,max,value}]1–4, result{label,unit|null,digits}, play{var,from,to}|null(「演示一遍」：某个输入自己走一遍)',
		example: {
			v: 1, kind: 'formula', title: '复利终值', title_en: 'Future value', caption: '课上例子：本金 1000、年利率 5%、10 年', refs: [88], next: ['利率翻倍，终值也翻倍吗？'],
			expr: 'P(1+r)^n', vars: [{ name: 'P', sym: null, label: '本金', unit: '€', min: 0, max: 10000, value: 1000 }, { name: 'r', sym: null, label: '年利率', unit: null, min: 0, max: 0.2, value: 0.05 }, { name: 'n', sym: null, label: '年数', unit: '年', min: 0, max: 50, value: 10 }],
			result: { label: '终值', unit: '€', digits: 2 }, play: { var: 'n', from: 0, to: 30 }
		}
	},
	flow: {
		schema: flowS,
		sem: semFlow,
		text: textOf.flow,
		when: '过程、因果链、程序步骤、分支决策（法律程序、生物过程、算法、历史因果）',
		sig: 'direction(down|right), nodes[{id,label(≤24),detail|null}]2–12, edges[{from,to,label|null}]1–16',
		example: {
			v: 1, kind: 'flow', title: '货币政策传导', title_en: 'Monetary transmission', caption: '老师讲的降息到产出的链条', refs: [301, 305], next: ['降息为什么有时刺激不了投资？'], direction: 'right',
			nodes: [{ id: 'r', label: '央行降息', detail: null }, { id: 'i', label: '投资增加', detail: null }, { id: 'y', label: '总需求与产出上升', detail: null }],
			edges: [{ from: 'r', to: 'i', label: '借贷成本降' }, { from: 'i', to: 'y', label: null }]
		}
	},
	compare: {
		schema: compareS,
		sem: semCompare,
		text: textOf.compare,
		when: '两到四样东西逐项对比（概念辨析、方法比较、正反两面）',
		sig: 'columns[被比较的东西]2–4, rows[{label(比哪一项), cells(每列一格，格数 = columns 数)}]1–8',
		example: {
			v: 1, kind: 'compare', title: '完全竞争 vs 垄断', title_en: 'Perfect competition vs monopoly', caption: '对照老师第 4 周讲的三点', refs: [412], next: ['寡头更像哪一边？'],
			columns: ['完全竞争', '垄断'], rows: [{ label: '价格', cells: ['P = MC', 'P > MC'] }, { label: '长期利润', cells: ['零', '可以为正'] }]
		}
	},
	steps: {
		schema: stepsS,
		sem: semSteps,
		text: textOf.steps,
		when: '逐步推导、例题解法、计算过程（每步一句；有数值的步骤给 calc 让代码核）',
		sig: 'steps[{title(≤30), body(≤160), calc{expr(只含数字的算式), value(你算出的数), unit|null}|null}]2–8',
		example: {
			v: 1, kind: 'steps', title: '求垄断产量', title_en: 'Monopoly output', caption: '课上 Q = 180 − 2P 的例子', refs: [456], next: ['如果 MC 变成 20 呢？'],
			steps: [{ title: '写出 MR', body: 'P = 90 − Q/2，所以 MR = 90 − Q', calc: null }, { title: '令 MR = MC = 10', body: '90 − Q = 10', calc: { expr: '90 - 10', value: 80, unit: null } }]
		}
	},
	quiz: {
		schema: quizS,
		sem: semQuiz,
		text: textOf.quiz,
		when: '学生想自测、或这个点有常见误解（先猜再看）；错项的 why 写清是哪种误解',
		sig: 'question(≤120), options[{text(≤60), correct(正好一个 true), why(≤100：对的说为什么对，错的说是哪种误解)}]2–4',
		example: {
			v: 1, kind: 'quiz', title: '需求增加之后', title_en: 'After demand rises', caption: '检查价格和数量的方向', refs: [91], next: [],
			question: '需求曲线右移、供给不变，均衡数量怎么变？',
			options: [{ text: '上升', correct: true, why: '沿着供给曲线往上走，价格和数量都升' }, { text: '下降', correct: false, why: '把价格上升误当成需求量减少（沿曲线移动和曲线移动混了）' }]
		}
	}
} satisfies Record<string, KindDef>;

export type Kind = keyof typeof KINDS;
export const KIND_NAMES = Object.keys(KINDS) as Kind[];

// ---------- 对外 ----------

export type CheckResult = { ok: true; spec: VisualSpec } | { ok: false; issues: Issue[] };

/**
 * L0 形状 + L1 接地 + L2 语义。ctx.seqs：这次给模型的上下文里出现过的句号；给了就要求 refs 全在里面（L1）。
 * 不认识的 kind、版本不对 → 失败（调用方退文字）。
 */
export function checkVisual(raw: unknown, ctx: { seqs?: ReadonlySet<number> } = {}): CheckResult {
	const issues: Issue[] = [];
	const kind = (raw as { kind?: unknown } | null)?.kind;
	if (typeof kind !== 'string' || !(kind in KINDS)) return { ok: false, issues: [{ path: '$.kind', msg: `不认识的 kind：${String(kind)}` }] };
	const def = KINDS[kind as Kind] as KindDef;
	const spec = def.schema.check(raw, '$', issues);
	if (!spec) return { ok: false, issues };
	if (ctx.seqs) spec.refs.forEach((r, i) => !ctx.seqs!.has(r) && issues.push({ path: `$.refs[${i}]`, msg: `句号 ${r} 不在给你的上下文里` }));
	def.sem(spec as never, issues);
	return issues.length ? { ok: false, issues } : { ok: true, spec };
}

export function visualText(spec: VisualSpec): string {
	return (KINDS[spec.kind].text as (s: VisualSpec) => string)(spec);
}

/** 存档里的 spec（可能是旧版本 / 不认识的 kind）→ 退文字时显示什么；连标题都没有就返回空串 */
export function fallbackText(raw: unknown): string {
	const r = checkVisual(raw);
	if (r.ok) return visualText(r.spec);
	return visualLabel(raw);
}

/** 只要「标题：图注」（不校验）：问答历史里带给模型的一行、认不得的 kind 退文字时显示的内容 */
export function visualLabel(raw: unknown): string {
	const o = (raw ?? {}) as { title?: unknown; caption?: unknown };
	return [o.title, o.caption].filter((x): x is string => typeof x === 'string' && x.trim() !== '').join('：');
}

const RULES = `你给大学课堂问答配一张图。只能从下面列出的图里选，按字段签名填 JSON。
规则：
1. 这个问题用图讲不清、或者讲的是定义 / 历史 / 观点，就 fit=false、visual=null，reason 写一句为什么。宁可不出，不要硬凑。
2. 学生问题的前提错了，fit=false，reason 写前提哪里错。
3. 数字、函数、例子优先用老师在上下文里说的；refs 填你依据的句号（上下文每句开头的 [#seq]）。
4. 不要自己算点坐标、交点、导数、面积：给表达式，程序会算。steps 里的数值写成 calc，程序会核。
5. 表达式只用 + - * / ^ ( )、数字、变量名、pi、e 和这些函数：${FUNCTIONS.join(' ')}。乘号可省（2x、3(x+1)），其他都要写全。
   变量名只用 ASCII（theta、dp、sigma 这样写）；课上习惯的记号写进 sym：角度用 θ、变化量用 Δ、标准差用 σ。和 name 一样就写 null。
6. 文字用中文，术语第一次出现可在括号里给英文。图注一句话说清这张图画的是什么。
7. next：学生看完这张图最可能接着问的 0–2 句，短、具体、能用这节课的内容回答；想不出好的就给空数组。
8. 每个字段都要写；没有的写 null 或空数组。`;

/** 系统提示：固定规则在前（前缀缓存），后面只带选中的 kind */
export function promptFor(kinds: readonly Kind[]): string {
	const parts = kinds.map((k) => {
		const d = KINDS[k];
		return `## ${k}\n用在：${d.when}\n字段：${ENV_SIG}, ${d.sig}\n例子：${JSON.stringify(d.example)}`;
	});
	return `${RULES}\n\n# 可以用的图\n\n${parts.join('\n\n')}`;
}

/** 用户消息：上下文逐句带句号（规则 3 的 [#seq]），问题放最后（前面的系统提示吃前缀缓存）。V0 评测与 V2 接线共用这一处 */
export function userFor(lines: readonly { seq: number; text: string }[], question: string): string {
	const ctx = lines.map((l) => `[#${l.seq}] ${l.text.replace(/\s+/g, ' ').trim()}`).join('\n');
	return `上下文（老师原话，每句开头是句号）：\n${ctx}\n\n学生问题：${question.trim()}`;
}

/** 回答的外层：{ fit, reason, visual }；只有一个 kind 时 visual 就是那个 kind 的 schema，多个时按 kind 分派（anyOf） */
export function responseSchema(kinds: readonly Kind[]): Record<string, unknown> {
	const visual = kinds.length === 1 ? KINDS[kinds[0]].schema : byKind(Object.fromEntries(kinds.map((k) => [k, KINDS[k].schema])) as Record<string, Schema<VisualSpec>>);
	return obj({ fit: bool(), reason: str({ min: 0, max: 80 }), visual: nullable(visual) }).json;
}

/** 解析模型回来的外层：不合 schema 当解码失败；fit=false 时 visual 必须是 null */
export function parseResponse(raw: unknown, ctx: { seqs?: ReadonlySet<number> } = {}):
	| { fit: false; reason: string }
	| { fit: true; reason: string; result: CheckResult } {
	const o = raw as { fit?: unknown; reason?: unknown; visual?: unknown } | null;
	const reason = typeof o?.reason === 'string' ? o.reason : '';
	if (o?.fit !== true || o.visual === null || o.visual === undefined) return { fit: false, reason };
	return { fit: true, reason, result: checkVisual(o.visual, ctx) };
}
