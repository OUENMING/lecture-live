<script lang="ts">
	// 公式计算器（S2 / S4）：上面排版好的公式，中间滑块，下面「代入当前值 = 结果」一行，拖滑块跟着变。
	// 代入那一行的每个数都来自滑块和表达式解析器，模型不给数。变量、滑块钮、代入的数同一个数据色槽。
	import { parseExpr } from '../expr.ts';
	import type { FormulaSpec } from '../registry.ts';
	import MathText from './MathText.svelte';
	import Slider from './Slider.svelte';

	let { spec }: { spec: FormulaSpec } = $props();

	// 可写 derived：spec 换了就回到初值，拖滑块时整体重赋值
	let vals = $derived<Record<string, number>>(Object.fromEntries(spec.vars.map((v) => [v.name, v.value])));
	const names = $derived(spec.vars.map((v) => v.name));
	const syms = $derived(Object.fromEntries(spec.vars.flatMap((v) => (v.sym ? [[v.name, v.sym]] : []))));
	const color = $derived(Object.fromEntries(spec.vars.map((v, i) => [v.name, i + 1])));
	const fn = $derived(parseExpr(spec.expr, names));
	const result = $derived(fn.ok ? fn.fn(vals) : NaN);
	const shown = $derived(Number.isFinite(result) ? result.toLocaleString('zh-CN', { maximumFractionDigits: spec.result.digits, minimumFractionDigits: 0 }) : '—');
</script>

<div class="formula">
	<p class="expr">
		<span class="rl">{spec.result.label}</span>
		<math><mo>=</mo></math>
		<MathText expr={spec.expr} vars={names} opts={{ color, rename: syms }} />
	</p>
	<div class="vars">
		{#each spec.vars as v, i (v.name)}
			<Slider label={v.label} name={v.sym ?? v.name} value={vals[v.name] ?? v.value} min={v.min} max={v.max} unit={v.unit} color={i + 1} onchange={(x) => (vals = { ...vals, [v.name]: x })} />
		{/each}
	</div>
	<output aria-live="polite">
		<span class="sub"><MathText expr={spec.expr} vars={names} opts={{ env: vals, color }} /><math><mo>=</mo></math></span>
		<span class="rv num">{shown}{spec.result.unit ? ` ${spec.result.unit}` : ''}</span>
	</output>
</div>

<style>
	.formula {
		display: grid;
		gap: 14px;
	}
	.expr {
		margin: 0;
		display: flex;
		align-items: baseline;
		flex-wrap: wrap;
		gap: 6px;
		font-size: var(--fs-l);
	}
	.rl {
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
	math {
		color: var(--on-glass);
	}
	.vars {
		display: grid;
		gap: 10px;
	}
	output {
		display: flex;
		align-items: baseline;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: 4px 12px;
		padding-top: 12px;
		border-top: 1px solid var(--glass-line);
	}
	.sub {
		display: inline-flex;
		align-items: baseline;
		gap: 6px;
		font-size: var(--fs-m);
		min-width: 0;
		overflow-x: auto;
	}
	.rv {
		margin-left: auto;
		font-size: var(--fs-l);
		font-weight: 600;
		font-variant-numeric: tabular-nums;
		letter-spacing: -0.01em;
	}
</style>
