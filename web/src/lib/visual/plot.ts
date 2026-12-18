// lib/visual/plot.ts —— 函数图的数值部分（纯函数，组件只负责画）：取样成折线、自动纵轴、刻度、切线斜率。
// 数值全由这里算（取舍表 #9：模型只给表达式）。

export type Fn = (env: Record<string, number>) => number;

/** 在 [x0, x1] 上取 n+1 个点，算不出或跳变太大（渐近线）的地方断开，返回若干段 */
export function sample(fn: Fn, x0: number, x1: number, env: Record<string, number>, n = 320): [number, number][][] {
	const pts: [number, number][] = [];
	for (let i = 0; i <= n; i++) {
		const x = x0 + ((x1 - x0) * i) / n;
		pts.push([x, fn({ ...env, x })]);
	}
	const ys = pts.map((p) => p[1]).filter(Number.isFinite);
	const span = ys.length ? Math.max(...ys) - Math.min(...ys) : 0;
	const segs: [number, number][][] = [];
	let cur: [number, number][] = [];
	for (let i = 0; i < pts.length; i++) {
		const p = pts[i];
		const prev = pts[i - 1];
		const jump = prev && Number.isFinite(prev[1]) && Number.isFinite(p[1]) && span > 0 && Math.abs(p[1] - prev[1]) > span * 0.5;
		if (!Number.isFinite(p[1]) || jump) {
			if (cur.length > 1) segs.push(cur);
			cur = Number.isFinite(p[1]) ? [p] : [];
			continue;
		}
		cur.push(p);
	}
	if (cur.length > 1) segs.push(cur);
	return segs;
}

/** 自动纵轴：取所有点的 2%–98% 分位（一条渐近线不把整张图压扁），再留 8% 边；全平时给 ±1 */
export function autoRange(segs: [number, number][][]): [number, number] {
	const ys = segs.flat().map((p) => p[1]).sort((a, b) => a - b);
	if (!ys.length) return [-1, 1];
	const q = (f: number) => ys[Math.min(ys.length - 1, Math.max(0, Math.round(f * (ys.length - 1))))];
	let lo = q(0.02);
	let hi = q(0.98);
	if (hi - lo < 1e-9) {
		lo -= 1;
		hi += 1;
	}
	const pad = (hi - lo) * 0.08;
	return [lo - pad, hi + pad];
}

/** 好看的刻度：步长取 1 / 2 / 5 × 10^k，大约 count 个 */
export function ticks(lo: number, hi: number, count = 5): number[] {
	if (!(hi > lo)) return [];
	const raw = (hi - lo) / count;
	const mag = 10 ** Math.floor(Math.log10(raw));
	const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag;
	const out: number[] = [];
	for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(+v.toPrecision(12));
	return out;
}

/** 数值导数（中心差分，步长按 x 范围缩放）；算不出返回 NaN */
export function slope(fn: Fn, x: number, env: Record<string, number>, span: number): number {
	const h = Math.max(1e-6, Math.abs(span) * 1e-5);
	const a = fn({ ...env, x: x - h });
	const b = fn({ ...env, x: x + h });
	return Number.isFinite(a) && Number.isFinite(b) ? (b - a) / (2 * h) : NaN;
}

/** 梯形法积分（面积标记用） */
export function area(fn: Fn, a: number, b: number, env: Record<string, number>, n = 400): number {
	let s = 0;
	for (let i = 0; i < n; i++) {
		const x0 = a + ((b - a) * i) / n;
		const x1 = a + ((b - a) * (i + 1)) / n;
		const y0 = fn({ ...env, x: x0 });
		const y1 = fn({ ...env, x: x1 });
		if (!Number.isFinite(y0) || !Number.isFinite(y1)) return NaN;
		s += ((y0 + y1) / 2) * (x1 - x0);
	}
	return s;
}

/** 显示用的数：最多 4 位有效数字，去掉多余的 0 */
export function fmt(v: number, digits = 4): string {
	if (!Number.isFinite(v)) return '—';
	if (Math.abs(v) < 1e-12) return '0';
	return String(+v.toPrecision(digits)).replace('-', '−');
}

/**
 * 滑块步长（spec 不给 step，按范围推）：min / max / 默认值都是整数且范围 ≤ 200 → 1（年数、角度只走整数）；
 * 否则取约 1/100 范围、凑成 1 / 2 / 5 × 10^k。
 */
export function sliderStep(min: number, max: number, value: number): number {
	const ints = [min, max, value].every(Number.isInteger);
	if (ints && max - min <= 200) return 1;
	const raw = (max - min) / 100;
	if (!(raw > 0)) return 1;
	const mag = 10 ** Math.floor(Math.log10(raw));
	const s = [1, 2, 5, 10].map((m) => m * mag).find((x) => x >= raw * 0.999) ?? 10 * mag;
	return ints ? Math.max(1, Math.round(s)) : +s.toPrecision(6);
}

/** 按步长取整（从 min 起算，夹在 [min, max]），去掉浮点尾巴 */
export function snap(v: number, step: number, min: number, max: number): number {
	const k = Math.round((v - min) / step);
	const out = Math.min(max, Math.max(min, min + k * step));
	const dec = Math.max(0, -Math.floor(Math.log10(step)));
	return +out.toFixed(Math.min(12, dec + 2));
}

/** 图上读数的小数位：比坐标刻度细一档（刻度 20 → 整数；刻度 5 → 1 位；刻度 0.1 → 2 位），最多 4 位 */
export function readDigits(tickStep: number): number {
	if (!(tickStep > 0) || !Number.isFinite(tickStep)) return 2;
	return Math.min(4, Math.max(0, Math.ceil(-Math.log10(tickStep)) + 1));
}

/** 按小数位显示（负号用 −，−0 显示 0） */
export function fmtAt(v: number, digits: number): string {
	if (!Number.isFinite(v)) return '—';
	const s = v.toFixed(digits);
	return (/^-0(\.0+)?$/.test(s) ? s.slice(1) : s).replace('-', '−');
}
