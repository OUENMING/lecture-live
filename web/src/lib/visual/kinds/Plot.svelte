<script lang="ts">
	// 函数图：曲线、滑块参数、切线 / 面积 / 点 / 参考线。所有数由 plot.ts 算，模型只给表达式。
	// 按实际像素宽度排版（不靠 viewBox 缩放）：手机上字号不缩小、轴名不和刻度叠（S6）；全屏时自动变大。
	import { parseExpr } from '../expr.ts';
	import { area, autoRange, fmt, fmtAt, readDigits, sample, sliderStep, slope, snap, ticks } from '../plot.ts';
	import type { PlotSpec } from '../registry.ts';
	import MathText from './MathText.svelte';
	import Slider from './Slider.svelte';
	import PlayButton from './PlayButton.svelte';
	import { runPlay } from '../play.ts';

	let { spec }: { spec: PlotSpec } = $props();
	const uid = $props.id();

	let cw = $state(480);
	let fh = $state(0); // 全屏时画布容器高（平时 CSS 不给高，读到的是 svg 自己的高，忽略）
	const W = $derived(Math.max(260, cw));
	const narrow = $derived(W < 480);
	let full = $state(false);
	const H = $derived(full && fh > 0 ? Math.max(240, fh) : narrow ? 240 : 300);
	const FS = 13.5; // = --fs-s：图区字号不小于它（S6）
	const M = $derived({ l: narrow ? 40 : 48, r: 14, t: spec.y?.label ? 24 : 10, b: spec.x.label ? 44 : 26 });
	const iw = $derived(W - M.l - M.r);
	const ih = $derived(H - M.t - M.b);
	// 曲线：实线 / 虚线 / 点线 + 数据色槽 c1–c3（单色模式下三个槽都是正文色，靠线型分）
	const DASH = ['', '7 4', '1.5 4'];

	// 可写 derived：spec 换了就回到初值，拖滑块时整体重赋值
	let vals = $derived<Record<string, number>>(Object.fromEntries(spec.params.map((p) => [p.name, p.value])));

	const names = $derived(spec.params.map((p) => p.name));
	// 每个滑块的步长（spec 不给，按范围推；演示每帧也按它取整）
	const steps = $derived(Object.fromEntries(spec.params.map((x) => [x.name, sliderStep(x.min, x.max, x.value)])));

	// S12 演示一遍：滑块自己走，用户一拖就停（取消后停在当前值）
	let stop = $state<(() => void) | null>(null);
	function togglePlay() {
		if (stop) return stop();
		const pl = spec.play;
		if (!pl) return;
		locked = spots;
		stop = runPlay({
			from: pl.from,
			to: pl.to,
			set: (x) => {
				const sl = spec.params.find((q) => q.name === pl.var)!;
				vals = { ...vals, [pl.var]: snap(x, steps[pl.var], sl.min, sl.max) };
			},
			done: () => (stop = null),
			reduced: matchMedia('(prefers-reduced-motion: reduce)').matches
		});
	}
	/** 组件卸载时停掉还在走的演示（attachment 的清理函数；不读任何状态，不会重跑） */
	const stopOnUnmount = () => () => stop?.();

	const fns = $derived(spec.curves.map((c) => parseExpr(c.expr, ['x', ...names])));
	const segs = $derived(fns.map((r) => (r.ok ? sample(r.fn, spec.x.min, spec.x.max, vals) : [])));
	const yr = $derived<[number, number]>(spec.y ? [spec.y.min, spec.y.max] : autoRange(segs.flat()));
	const sx = (x: number) => M.l + ((x - spec.x.min) / (spec.x.max - spec.x.min)) * iw;
	const sy = (y: number) => M.t + (1 - (y - yr[0]) / (yr[1] - yr[0])) * ih;
	const clampY = (y: number) => Math.max(yr[0] - (yr[1] - yr[0]), Math.min(yr[1] + (yr[1] - yr[0]), y));
	const path = (seg: [number, number][]) => seg.map(([x, y], i) => `${i ? 'L' : 'M'}${sx(x).toFixed(1)},${sy(clampY(y)).toFixed(1)}`).join('');

	const xt = $derived(ticks(spec.x.min, spec.x.max, narrow ? 4 : 6));
	const yt = $derived(ticks(yr[0], yr[1], narrow ? 4 : 5));
	const at = (src: string | null) => {
		if (src === null) return NaN;
		const r = parseExpr(src, names);
		return r.ok ? r.fn(vals) : NaN;
	};

	/** 轴名末尾的短记号（「数量 Q」→ Q）：公式和读数里用它代替 x / y */
	const sym = (label: string | undefined, fallback: string) => {
		const m = /(?:^|\s)([A-Za-zα-ωΑ-Ω][A-Za-z0-9_]{0,2})$/.exec(label ?? '');
		return m ? m[1] : fallback;
	};
	const xs = $derived(sym(spec.x.label, 'x'));
	const ys = $derived(sym(spec.y?.label, 'y'));

	// 读数位数按刻度（总筹 12-18）：x / y 各自比刻度细一档；斜率、面积用两轴刻度之比 / 之积
	const tstep = (t: number[]) => (t.length > 1 ? t[1] - t[0] : NaN);
	const xd = $derived(readDigits(tstep(xt)));
	const yd = $derived(readDigits(tstep(yt)));
	const kd = $derived(readDigits(tstep(yt) / tstep(xt)));
	const ad = $derived(readDigits(tstep(yt) * tstep(xt)));

	type Mark =
		| { kind: 'line'; d: string; label: string | null; lx: number; ly: number; c: number }
		| { kind: 'area'; d: string; label: string; lx: number; ly: number; c: number }
		| { kind: 'point'; x: number; y: number; label: string; c: number };

	const marks = $derived(
		spec.marks.flatMap((m): Mark[] => {
			const a = at(m.at);
			const span = spec.x.max - spec.x.min;
			if (m.type === 'vline') return Number.isFinite(a) ? [{ kind: 'line', d: `M${sx(a)},${M.t}V${M.t + ih}`, label: m.label, lx: sx(a) + 4, ly: M.t + FS, c: 0 }] : [];
			if (m.type === 'hline') return Number.isFinite(a) ? [{ kind: 'line', d: `M${M.l},${sy(a)}H${M.l + iw}`, label: m.label, lx: M.l + iw - 4, ly: sy(a) - 6, c: 0 }] : [];
			const r = fns[m.curve];
			const c = m.curve + 1;
			if (!r?.ok || !Number.isFinite(a)) return [];
			const y = r.fn({ ...vals, x: a });
			if (!Number.isFinite(y)) return [];
			// S3：关键读数直接标在图上，拖动时跟着走
			if (m.type === 'point') return [{ kind: 'point', x: a, y, label: `${m.label ? `${m.label}  ` : ''}${xs} = ${fmtAt(a, xd)}, ${ys} = ${fmtAt(y, yd)}`, c }];
			if (m.type === 'tangent') {
				const k0 = slope(r.fn, a, vals, span);
				const k = Math.abs(k0) < 1e-6 ? 0 : k0; // 中心差分的浮点残差，别显示成 3.6e-9
				if (!Number.isFinite(k)) return [];
				const w = span * 0.18;
				const x0 = Math.max(spec.x.min, a - w);
				const x1 = Math.min(spec.x.max, a + w);
				return [
					{ kind: 'line', d: `M${sx(x0)},${sy(clampY(y + k * (x0 - a)))}L${sx(x1)},${sy(clampY(y + k * (x1 - a)))}`, label: null, lx: 0, ly: 0, c },
					{ kind: 'point', x: a, y, label: `${m.label ? `${m.label}  ` : ''}斜率 ${fmtAt(k, kd)}`, c }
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
			return [{ kind: 'area', d, label: `${m.label ? `${m.label}  ` : ''}面积 ${fmtAt(area(r.fn, a, b, vals), ad)}`, lx: sx((lo + hi) / 2), ly: sy(base) - 10, c }];
		})
	);
	const x0 = $derived(spec.x.min <= 0 && spec.x.max >= 0 ? sx(0) : null);
	const y0 = $derived(yr[0] <= 0 && yr[1] >= 0 ? sy(0) : null);

	// 点的读数放在离曲线最远的那一处（按标签框算），不压线
	const screenPts = $derived(segs.flat(2).map(([x, y]) => [sx(x), sy(clampY(y))] as const));
	const SPOTS = [
		{ dx: 0, dy: -12, anchor: 'middle' },
		{ dx: 0, dy: 24, anchor: 'middle' },
		{ dx: 10, dy: -10, anchor: 'start' },
		{ dx: -10, dy: -10, anchor: 'end' },
		{ dx: 10, dy: 22, anchor: 'start' },
		{ dx: -10, dy: 22, anchor: 'end' },
		{ dx: 12, dy: 5, anchor: 'start' },
		{ dx: -12, dy: 5, anchor: 'end' },
		{ dx: 0, dy: -34, anchor: 'middle' },
		{ dx: 0, dy: 46, anchor: 'middle' },
		{ dx: 24, dy: -30, anchor: 'start' },
		{ dx: -24, dy: -30, anchor: 'end' },
		{ dx: 24, dy: 42, anchor: 'start' },
		{ dx: -24, dy: 42, anchor: 'end' }
	] as const;
	const textW = (t: string) => [...t].reduce((w, ch) => w + (/[\u3000-\u9fff]/.test(ch) ? FS : FS * 0.58), 0);
	const LH = FS * 1.25;
	/** 窄屏把「名称  读数」拆成两行，标签窄一半，少压线 */
	const linesOf = (label: string) => ((narrow || textW(label) > 140) && label.includes('  ') ? label.split('  ') : [label]);
	/** 第一行基线：在点上方 / 侧面时整块往上长，在下方时往下长 */
	const firstBase = (py: number, dy: number, n: number) => (dy <= 5 ? py + dy - (n - 1) * LH : py + dy);
	function labelSpot(px: number, py: number, lines: string[]) {
		const w = Math.max(...lines.map(textW));
		const h = FS + (lines.length - 1) * LH;
		let best: (typeof SPOTS)[number] = SPOTS[0];
		let bestD = -Infinity;
		for (const o of SPOTS) {
			const x = px + o.dx;
			const x1 = o.anchor === 'start' ? x : o.anchor === 'end' ? x - w : x - w / 2;
			const y1 = firstBase(py, o.dy, lines.length) - FS;
			let d = Infinity;
			for (const [qx, qy] of screenPts) {
				const ddx = Math.max(x1 - qx, 0, qx - (x1 + w));
				const ddy = Math.max(y1 - qy, 0, qy - (y1 + h));
				d = Math.min(d, Math.hypot(ddx, ddy));
			}
			d = Math.min(d, 24) - Math.hypot(o.dx, o.dy) * 0.05; // 离线 24px 以上就够，再远不加分；同样不压线时取近的
			// 出了绘图区的位置重罚（但全都出界时仍选最好的那个）
			if (x1 < M.l || x1 + w > M.l + iw || y1 < M.t || y1 + h > M.t + ih) d -= 1000;
			if (d > bestD) {
				bestD = d;
				best = o;
			}
		}
		return best;
	}
	// S11 出现时画出来（只第一次进入视口时播一次）：坐标淡入 → 曲线从左往右展开（裁剪框，虚线曲线也适用）→ 读数淡入。
	// 静止状态就是全图：没播到（屏幕外、减少动态效果）也什么都不缺；fill: 'backwards' 只管播放前那一瞬。
	function drawIn(svg: SVGSVGElement) {
		if (matchMedia('(prefers-reduced-motion: reduce)').matches || typeof IntersectionObserver === 'undefined') return;
		const io = new IntersectionObserver((es) => {
			if (!es.some((e) => e.isIntersecting)) return;
			io.disconnect();
			const fade = (sel: string, delay: number, dur: number) =>
				svg.querySelectorAll(sel).forEach((el) => el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: dur, delay, easing: 'ease-out', fill: 'backwards' }));
			fade('.grid, .axis, .tick', 0, 250);
			svg.querySelector('.rv')?.animate([{ transform: 'scaleX(0)' }, { transform: 'scaleX(1)' }], { duration: 800, delay: 150, easing: 'cubic-bezier(0.4, 0, 0.2, 1)', fill: 'backwards' });
			fade('.area, .mark, .pt, .ml', 850, 250);
		}, { threshold: 0.4 });
		io.observe(svg);
		return () => io.disconnect();
	}
	type Spot = (typeof SPOTS)[number];
	const spots = $derived(marks.map((m) => (m.kind === 'point' ? labelSpot(sx(m.x), sy(m.y), linesOf(m.label)) : null)));
	// 演示中把标签锁在开始那一刻选的一侧：逐帧重选会左右跳，且两条线都过动点、几何关系基本不变
	let locked = $state<(Spot | null)[] | null>(null);
	const shownSpots = $derived(stop && locked ? locked : spots);
	const anchorOf = (i: number, n: number) => (i === 0 && n > 1 ? 'start' : i === n - 1 && n > 1 ? 'end' : 'middle');
</script>

<svelte:document onfullscreenchange={() => (full = !!document.fullscreenElement)} />

<div class="plot" bind:clientWidth={cw} {@attach stopOnUnmount}>
	<div class="canvas" bind:clientHeight={fh}>
		<svg {@attach drawIn} width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={spec.curves.map((c) => `${c.label}：${ys} = ${c.expr}`).join('；')}>
			<g class="grid">
				{#each xt as t (t)}<line x1={sx(t)} x2={sx(t)} y1={M.t} y2={M.t + ih} />{/each}
				{#each yt as t (t)}<line x1={M.l} x2={M.l + iw} y1={sy(t)} y2={sy(t)} />{/each}
			</g>
			<g class="axis">
				{#if x0 !== null}<line x1={x0} x2={x0} y1={M.t} y2={M.t + ih} />{/if}
				{#if y0 !== null}<line x1={M.l} x2={M.l + iw} y1={y0} y2={y0} />{/if}
			</g>
			<g class="tick">
				{#each xt as t, i (t)}<text x={sx(t)} y={M.t + ih + 18} text-anchor={anchorOf(i, xt.length)}>{fmt(t)}</text>{/each}
				{#each yt as t (t)}<text x={M.l - 6} y={sy(t) + 4} text-anchor="end">{fmt(t)}</text>{/each}
				{#if spec.x.label}<text class="axl" x={M.l + iw} y={H - 4} text-anchor="end">{spec.x.label}</text>{/if}
				{#if spec.y?.label}<text class="axl" x={M.l} y={14}>{spec.y.label}</text>{/if}
			</g>
			<clipPath id={`clip-${uid}`}><rect x={M.l} y={M.t} width={iw} height={ih} /></clipPath>
			<clipPath id={`reveal-${uid}`}><rect class="rv" x={M.l - 4} y={0} width={iw + 8} height={H} /></clipPath>
			<g clip-path={`url(#clip-${uid})`}>
				{#each marks as m, i (i)}
					{#if m.kind === 'area'}<path class="area" d={m.d} style:fill={`var(--c${m.c})`} />{/if}
				{/each}
				<g clip-path={`url(#reveal-${uid})`}>
					{#each segs as ss, ci (ci)}
						{#each ss as seg, si (si)}<path class="curve" d={path(seg)} stroke-dasharray={DASH[ci]} style:stroke={`var(--c${ci + 1})`} />{/each}
					{/each}
				</g>
				{#each marks as m, i (i)}
					{#if m.kind === 'line'}<path class="mark" d={m.d} style:stroke={m.c ? `var(--c${m.c})` : null} />{/if}
				{/each}
			</g>
			{#each marks as m, i (i)}
				{#if m.kind === 'point'}
					{@const ls = linesOf(m.label)}
					{@const o = shownSpots[i] ?? SPOTS[0]}
					<circle class="pt" cx={sx(m.x)} cy={sy(m.y)} r="4" style:fill={`var(--c${m.c})`} />
					<text class="ml" y={firstBase(sy(m.y), o.dy, ls.length)} text-anchor={o.anchor}
						>{#each ls as l, li (li)}<tspan x={sx(m.x) + o.dx} dy={li ? LH : 0}>{l}</tspan>{/each}</text
					>
				{:else if m.label}
					<text class="ml" x={m.lx} y={m.ly} text-anchor={m.kind === 'area' ? 'middle' : m.lx > M.l + iw - 60 ? 'end' : 'start'}>{m.label}</text>
				{/if}
			{/each}
		</svg>
	</div>

	<ul class="legend">
		{#each spec.curves as c, i (i)}
			<li>
				<svg width="24" height="10" aria-hidden="true"><line x1="1" x2="23" y1="5" y2="5" stroke-dasharray={DASH[i]} style:stroke={`var(--c${i + 1})`} /></svg>
				<span class="lab">{c.label}</span>
				<span class="eq"><math><mi>{ys}</mi><mo>=</mo></math><MathText expr={c.expr} vars={['x', ...names]} opts={{ rename: { ...Object.fromEntries(spec.params.flatMap((p) => (p.sym ? [[p.name, p.sym]] : []))), x: xs } }} /></span>
			</li>
		{/each}
	</ul>

	{#if spec.params.length}
		<div class="params">
			{#if spec.play}<PlayButton playing={!!stop} onclick={togglePlay} />{/if}
			{#each spec.params as p (p.name)}
				<Slider label={p.label} name={p.sym ?? p.name} value={vals[p.name] ?? p.value} min={p.min} max={p.max} step={steps[p.name]} onchange={(v) => (stop?.(), (vals = { ...vals, [p.name]: v }))} />
			{/each}
		</div>
	{/if}
</div>

<style>
	.plot {
		display: grid;
		gap: 12px;
		min-width: 0;
	}
	.canvas {
		min-width: 0;
	}
	:global(:fullscreen) .canvas {
		height: 62vh;
	}
	svg {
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
		font-size: var(--fs-s);
		font-variant-numeric: tabular-nums;
	}
	.tick .axl {
		fill: var(--on-glass-2);
	}
	.rv {
		transform-box: fill-box;
		transform-origin: left center;
	}
	.curve {
		fill: none;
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
		opacity: 0.16;
	}
	.pt {
		stroke: var(--glass-ground);
		stroke-width: var(--chart-stroke-curve);
	}
	.ml {
		fill: var(--on-glass);
		font-size: var(--fs-s);
		font-variant-numeric: tabular-nums;
		paint-order: stroke;
		stroke: var(--glass-ground);
		stroke-width: var(--chart-stroke-halo);
		stroke-linejoin: round;
	}
	.legend {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 4px;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
	.legend li {
		display: flex;
		align-items: center;
		gap: 8px;
		min-width: 0;
	}
	.legend .lab {
		white-space: nowrap;
	}
	.eq {
		display: inline-flex;
		align-items: baseline;
		gap: 4px;
		color: var(--on-glass);
		overflow-x: auto;
	}
	.eq math {
		color: var(--on-glass);
	}
	.legend line {
		stroke-width: var(--chart-stroke-curve);
	}
	.params {
		display: grid;
		gap: 10px;
	}
</style>
