<script lang="ts">
	// 公式计算器：拖输入，结果由表达式解析器算。
	import { parseExpr } from '../expr.ts';
	import MathText from './MathText.svelte';
	import { fmt } from '../plot.ts';
	import type { FormulaSpec } from '../registry.ts';

	let { spec }: { spec: FormulaSpec } = $props();

	// 可写 derived：spec 换了就回到初值，拖滑块时整体重赋值
	let vals = $derived<Record<string, number>>(Object.fromEntries(spec.vars.map((v) => [v.name, v.value])));
	const fn = $derived(parseExpr(spec.expr, spec.vars.map((v) => v.name)));
	const result = $derived(fn.ok ? fn.fn(vals) : NaN);
	const shown = $derived(Number.isFinite(result) ? result.toLocaleString('zh-CN', { maximumFractionDigits: spec.result.digits, minimumFractionDigits: 0 }) : '—');
</script>

<div class="formula">
	<p class="expr"><span class="rl">{spec.result.label}</span> = <MathText expr={spec.expr} vars={spec.vars.map((v) => v.name)} /></p>
	<div class="vars">
		{#each spec.vars as v (v.name)}
			<label>
				<span class="vl">{v.label} <i>{v.name}</i></span>
				<input type="range" min={v.min} max={v.max} step={(v.max - v.min) / 200} value={vals[v.name]} oninput={(e) => (vals = { ...vals, [v.name]: +e.currentTarget.value })} />
				<span class="vv">{fmt(vals[v.name] ?? v.value)}{v.unit ? ` ${v.unit}` : ''}</span>
			</label>
		{/each}
	</div>
	<output aria-live="polite">
		<span class="rl">{spec.result.label}</span>
		<span class="rv">{shown}{spec.result.unit ? ` ${spec.result.unit}` : ''}</span>
	</output>
</div>

<style>
	.formula {
		display: grid;
		gap: 12px;
	}
	.expr {
		margin: 0;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
	.vars {
		display: grid;
		gap: 6px;
	}
	label {
		display: grid;
		grid-template-columns: minmax(6em, auto) 1fr 6em;
		align-items: center;
		gap: 10px;
		font-size: var(--fs-s);
	}
	.vl {
		color: var(--on-glass-2);
	}
	.vl i {
		color: var(--on-glass-3);
	}
	.vv {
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
	output {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: 12px;
		padding-top: 10px;
		border-top: 1px solid var(--glass-line);
	}
	output .rl {
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
	.rv {
		font-size: var(--fs-l);
		font-weight: 600;
		font-variant-numeric: tabular-nums;
		letter-spacing: -0.01em;
	}
</style>
