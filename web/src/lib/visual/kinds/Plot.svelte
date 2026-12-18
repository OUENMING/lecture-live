<script lang="ts">
	// 函数图：曲线、滑块参数、切线 / 面积 / 点 / 参考线。所有数由 plot.ts 算，模型只给表达式。
	import { parseExpr } from '../expr.ts';
	import { area, autoRange, fmt, sample, slope, ticks } from '../plot.ts';
	import type { PlotSpec } from '../registry.ts';

	let { spec }: { spec: PlotSpec } = $props();
	const uid = $props.id();
	// SVG 按宽度缩放：窄屏把字号按比例放大，保证屏幕上 ≥ 11px
	let cw = $state(560);
	const k = $derived(Math.max(1, 560 / Math.max(cw, 1)));

	const W = 560;
	const H = 320;
	const M = { l: 44, r: 16, t: 12, b: 34 };
	const iw = W - M.l - M.r;
	const ih = H - M.t - M.b;
	// 曲线笔画：没有彩色，靠实线 / 虚线 / 点线区分（DESIGN：不用彩色强调）
	const DASH = ['', '6 4', '1.5 4'];

	// 滑块值：初值取自 spec，之后由用户拖（spec 换了才重置）
	// 可写 derived：spec 换了就回到初值，拖滑块时整体重赋值
	let vals = $derived<Record<string, number>>(Object.fromEntries(spec.params.map((p) => [p.name, p.value])));

	const names = $derived(spec.params.map((p) => p.name));
	const fns = $derived(spec.curves.map((c) => parseExpr(c.expr, ['x', ...names])));
	const segs = $derived(fns.map((r) => (r.ok ? sample(r.fn, spec.x.min, spec.x.max, vals) : [])));
	const yr = $derived<[number, number]>(spec.y ? [spec.y.min, spec.y.max] : autoRange(segs.flat()));
	const sx = (x: number) => M.l + ((x - spec.x.min) / (spec.x.max - spec.x.min)) * iw;
	const sy = (y: number) => M.t + (1 - (y - yr[0]) / (yr[1] - yr[0])) * ih;
	const clampY = (y: number) => Math.max(yr[0] - (yr[1] - yr[0]), Math.min(yr[1] + (yr[1] - yr[0]), y));
	const path = (seg: [number, number][]) => seg.map(([x, y], i) => `${i ? 'L' : 'M'}${sx(x).toFixed(1)},${sy(clampY(y)).toFixed(1)}`).join('');

	const xt = $derived(ticks(spec.x.min, spec.x.max, 6));
	const yt = $derived(ticks(yr[0], yr[1], 5));
	const at = (src: string | null) => {
		if (src === null) return NaN;
		const r = parseExpr(src, names);
		return r.ok ? r.fn(vals) : NaN;
	};

	type Mark =
		| { kind: 'line'; d: string; label: string | null; lx: number; ly: number }
		| { kind: 'area'; d: string; label: string; lx: number; ly: number }
		| { kind: 'point'; x: number; y: number; label: string };

	const marks = $derived(
		spec.marks.flatMap((m): Mark[] => {
			const a = at(m.at);
			const span = spec.x.max - spec.x.min;
			if (m.type === 'vline') return Number.isFinite(a) ? [{ kind: 'line', d: `M${sx(a)},${M.t}V${M.t + ih}`, label: m.label, lx: sx(a) + 4, ly: M.t + 12 }] : [];
			if (m.type === 'hline') return Number.isFinite(a) ? [{ kind: 'line', d: `M${M.l},${sy(a)}H${M.l + iw}`, label: m.label, lx: M.l + iw - 4, ly: sy(a) - 6 }] : [];
			const r = fns[m.curve];
			if (!r?.ok || !Number.isFinite(a)) return [];
			const y = r.fn({ ...vals, x: a });
			if (!Number.isFinite(y)) return [];
			if (m.type === 'point') return [{ kind: 'point', x: a, y, label: m.label ?? `(${fmt(a)}, ${fmt(y)})` }];
			if (m.type === 'tangent') {
				const k0 = slope(r.fn, a, vals, span);
				const k = Math.abs(k0) < 1e-6 ? 0 : k0; // 中心差分的浮点残差，别显示成 3.6e-9
				if (!Number.isFinite(k)) return [];
				const w = span * 0.18;
				const x0 = Math.max(spec.x.min, a - w);
				const x1 = Math.min(spec.x.max, a + w);
				return [
					{ kind: 'line', d: `M${sx(x0)},${sy(clampY(y + k * (x0 - a)))}L${sx(x1)},${sy(clampY(y + k * (x1 - a)))}`, label: m.label ?? `斜率 ${fmt(k)}`, lx: sx(x1) + 4, ly: sy(clampY(y + k * (x1 - a))) },
					{ kind: 'point', x: a, y, label: '' }
				];
			}
			// area：曲线和 y=0（夹在纵轴范围里）之间
			const b = at(m.to);
			if (!Number.isFinite(b)) return [];
			const lo = Math.min(a, b);
			const hi = Math.max(a, b);
			const base = Math.max(yr[0], Math.min(yr[1], 0));
			const pts = sample(r.fn, lo, hi, vals, 120).flat();
			if (pts.length < 2) return [];
			const d = `M${sx(lo)},${sy(base)}` + pts.map(([x, yy]) => `L${sx(x)},${sy(clampY(yy))}`).join('') + `L${sx(hi)},${sy(base)}Z`;
			return [{ kind: 'area', d, label: m.label ?? `面积 ${fmt(area(r.fn, a, b, vals))}`, lx: sx((lo + hi) / 2), ly: sy(base) - 8 }];
		})
	);
	// 点的标签放在离曲线最远的那一角（四角里挑），不压线
	const screenPts = $derived(segs.flat(2).map(([x, y]) => [sx(x), sy(clampY(y))] as const));
	const SPOTS = [
		{ dx: 0, dy: -12, anchor: 'middle' },
		{ dx: 0, dy: 22, anchor: 'middle' },
		{ dx: 10, dy: -10, anchor: 'start' },
		{ dx: -10, dy: -10, anchor: 'end' },
		{ dx: 10, dy: 20, anchor: 'start' },
		{ dx: -10, dy: 20, anchor: 'end' },
		{ dx: 12, dy: 4, anchor: 'start' },
		{ dx: -12, dy: 4, anchor: 'end' }
	] as const;
	/** 标签框（基线锚点 → 矩形）到所有曲线点的最近距离最大的那一处；字宽按 12px/字估 */
	function labelSpot(px: number, py: number, text: string) {
		const w = text.length * 12 * k;
		const h = 12 * k;
		let best: (typeof SPOTS)[number] = SPOTS[0];
		let bestD = -1;
		for (const o of SPOTS) {
			const x = px + o.dx * k;
			const x1 = o.anchor === 'start' ? x : o.anchor === 'end' ? x - w : x - w / 2;
			const y1 = py + o.dy * k - h;
			if (x1 < M.l || x1 + w > M.l + iw || y1 < M.t || py + o.dy * k > M.t + ih) continue;
			let d = Infinity;
			for (const [qx, qy] of screenPts) {
				const ddx = Math.max(x1 - qx, 0, qx - (x1 + w));
				const ddy = Math.max(y1 - qy, 0, qy - (y1 + h));
				d = Math.min(d, Math.hypot(ddx, ddy));
			}
			if (d > bestD) {
				bestD = d;
				best = o;
			}
		}
		return { dx: best.dx * k, dy: best.dy * k, anchor: best.anchor };
	}
	const x0 = $derived(spec.x.min <= 0 && spec.x.max >= 0 ? sx(0) : null);
	const y0 = $derived(yr[0] <= 0 && yr[1] >= 0 ? sy(0) : null);
</script>

<div class="plot" bind:clientWidth={cw} style:--k={k}>
	<svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={spec.curves.map((c) => `${c.label}：y = ${c.expr}`).join('；')}>
		<g class="grid">
			{#each xt as t (t)}<line x1={sx(t)} x2={sx(t)} y1={M.t} y2={M.t + ih} />{/each}
			{#each yt as t (t)}<line x1={M.l} x2={M.l + iw} y1={sy(t)} y2={sy(t)} />{/each}
		</g>
		<g class="axis">
			{#if x0 !== null}<line x1={x0} x2={x0} y1={M.t} y2={M.t + ih} />{/if}
			{#if y0 !== null}<line x1={M.l} x2={M.l + iw} y1={y0} y2={y0} />{/if}
		</g>
		<g class="tick">
			{#each xt as t (t)}<text x={sx(t)} y={H - 14} text-anchor="middle">{fmt(t)}</text>{/each}
			{#each yt as t (t)}<text x={M.l - 6} y={sy(t) + 4} text-anchor="end">{fmt(t)}</text>{/each}
			{#if spec.x.label}<text class="axl" x={M.l + iw} y={H - 2} text-anchor="end">{spec.x.label}</text>{/if}
			{#if spec.y?.label}<text class="axl" x={M.l + 4} y={M.t + 10}>{spec.y.label}</text>{/if}
		</g>
		<clipPath id={`clip-${uid}`}><rect x={M.l} y={M.t} width={iw} height={ih} /></clipPath>
		<g clip-path={`url(#clip-${uid})`}>
			{#each marks as m, i (i)}
				{#if m.kind === 'area'}<path class="area" d={m.d} />{/if}
			{/each}
			{#each segs as ss, ci (ci)}
				{#each ss as seg, si (si)}<path class="curve" d={path(seg)} stroke-dasharray={DASH[ci]} />{/each}
			{/each}
			{#each marks as m, i (i)}
				{#if m.kind === 'line'}<path class="mark" d={m.d} />{/if}
			{/each}
		</g>
		{#each marks as m, i (i)}
			{#if m.kind === 'point'}
				<circle class="pt" cx={sx(m.x)} cy={sy(m.y)} r="3.5" />
				{#if m.label}{@const o = labelSpot(sx(m.x), sy(m.y), m.label)}<text class="ml" x={sx(m.x) + o.dx} y={sy(m.y) + o.dy} text-anchor={o.anchor}>{m.label}</text>{/if}
			{:else if m.label}
				<text class="ml" x={m.lx} y={m.ly} text-anchor={m.kind === 'area' ? 'middle' : m.lx > M.l + iw - 60 ? 'end' : 'start'}>{m.label}</text>
			{/if}
		{/each}
	</svg>

	{#if spec.curves.length > 1}
		<ul class="legend">
			{#each spec.curves as c, i (i)}
				<li><svg width="22" height="8" aria-hidden="true"><line x1="1" x2="21" y1="4" y2="4" stroke-dasharray={DASH[i]} /></svg>{c.label}</li>
			{/each}
		</ul>
	{/if}

	{#if spec.params.length}
		<div class="params">
			{#each spec.params as p (p.name)}
				<label>
					<span class="pl">{p.label} <i>{p.name}</i></span>
					<input type="range" min={p.min} max={p.max} step={(p.max - p.min) / 100} value={vals[p.name]} oninput={(e) => (vals = { ...vals, [p.name]: +e.currentTarget.value })} />
					<span class="pv num">{fmt(vals[p.name] ?? p.value)}</span>
				</label>
			{/each}
		</div>
	{/if}
</div>

<style>
	.plot {
		display: grid;
		gap: 10px;
		min-width: 0;
	}
	svg {
		width: 100%;
		height: auto;
		display: block;
		overflow: visible;
	}
	.grid line {
		stroke: var(--glass-line);
		stroke-width: var(--chart-stroke-grid);
		opacity: 0.6;
	}
	.axis line {
		stroke: var(--on-glass-3);
		stroke-width: var(--chart-stroke-grid);
	}
	.tick text {
		fill: var(--on-glass-3);
		font-size: calc(11px * var(--k, 1));
		font-variant-numeric: tabular-nums;
	}
	.tick .axl {
		fill: var(--on-glass-2);
		font-style: italic;
	}
	.curve {
		fill: none;
		stroke: var(--on-glass);
		stroke-width: var(--chart-stroke-curve);
		stroke-linejoin: round;
		stroke-linecap: round;
	}
	.mark {
		fill: none;
		stroke: var(--on-glass-2);
		stroke-width: var(--chart-stroke-mark);
		stroke-dasharray: 4 3;
	}
	.area {
		fill: var(--glass-raise);
	}
	.pt {
		fill: var(--on-glass);
		stroke: var(--glass-ground);
		stroke-width: var(--chart-stroke-curve);
	}
	.ml {
		fill: var(--on-glass-2);
		font-size: calc(12px * var(--k, 1));
		paint-order: stroke;
		stroke: var(--glass-ground);
		stroke-width: var(--chart-stroke-halo);
		stroke-linejoin: round;
	}
	.legend {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-wrap: wrap;
		gap: 4px 16px;
		font-size: var(--fs-xs);
		color: var(--on-glass-2);
	}
	.legend li {
		display: flex;
		white-space: nowrap;
		align-items: center;
		gap: 6px;
	}
	.legend line {
		stroke: var(--on-glass);
		stroke-width: var(--chart-stroke-curve);
	}
	.params {
		display: grid;
		gap: 6px;
	}
	label {
		display: grid;
		grid-template-columns: minmax(6em, auto) 1fr 4.5em;
		align-items: center;
		gap: 10px;
		font-size: var(--fs-s);
	}
	.pl {
		color: var(--on-glass-2);
	}
	.pl i {
		color: var(--on-glass-3);
	}
	.pv {
		text-align: right;
		font-variant-numeric: tabular-nums;
	}
	input[type='range'] {
		width: 100%;
		accent-color: var(--on-glass);
	}
	input[type='range']:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 4px;
	}
</style>
