<script lang="ts">
	// 滑块一行（S6 / S8）：上面「名称 变量 …… 当前值」，下面细轨滑块占满宽。变量记号和公式里同色同字（S4）。
	import { fmtAt, readDigits } from '../plot.ts';

	let {
		label,
		name,
		value,
		min,
		max,
		step,
		unit = null,
		color = 0,
		onchange
	}: { label: string; name: string; value: number; min: number; max: number; step: number; unit?: string | null; color?: number; onchange: (v: number) => void } = $props();
	const uid = $props.id();
	// 显示位数跟步长：步长 1 → 整数，0.05 → 2 位
	const digits = $derived(Math.max(0, readDigits(step) - 1));
</script>

<div class="sl" style:--knob={color ? `var(--c${color})` : 'var(--on-glass-2)'}>
	<label for={`sl-${uid}`}>
		<span class="l">{label}</span>
		<math><mi class={color ? `c${color}` : ''}>{name}</mi></math>
		<span class="v num">{fmtAt(value, digits)}{unit ? ` ${unit}` : ''}</span>
	</label>
	<input id={`sl-${uid}`} type="range" {min} {max} {step} {value} oninput={(e) => onchange(+e.currentTarget.value)} />
</div>

<style>
	.sl {
		display: grid;
		gap: 4px;
	}
	label {
		display: flex;
		align-items: baseline;
		gap: 6px;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
	math {
		color: var(--on-glass);
	}
	.c1 {
		color: var(--c1);
	}
	.c2 {
		color: var(--c2);
	}
	.c3 {
		color: var(--c3);
	}
	.c4 {
		color: var(--c4);
	}
	.v {
		margin-left: auto;
		color: var(--on-glass);
		font-variant-numeric: tabular-nums;
	}
	input {
		-webkit-appearance: none;
		appearance: none;
		width: 100%;
		height: 18px;
		margin: 0;
		background: transparent;
		cursor: pointer;
	}
	input::-webkit-slider-runnable-track {
		height: 2px;
		border-radius: 1px;
		background: var(--glass-line);
	}
	input::-moz-range-track {
		height: 2px;
		border-radius: 1px;
		background: var(--glass-line);
	}
	input::-webkit-slider-thumb {
		-webkit-appearance: none;
		appearance: none;
		width: 12px;
		height: 12px;
		margin-top: -5px;
		border-radius: 50%;
		background: var(--knob);
		box-shadow: 0 0 0 3px var(--glass-ground);
		transition: transform var(--fast) var(--ease);
	}
	input::-moz-range-thumb {
		width: 12px;
		height: 12px;
		border: 0;
		border-radius: 50%;
		background: var(--knob);
		box-shadow: 0 0 0 3px var(--glass-ground);
		transition: transform var(--fast) var(--ease);
	}
	input:hover::-webkit-slider-thumb,
	input:active::-webkit-slider-thumb {
		transform: scale(1.35);
	}
	input:hover::-moz-range-thumb,
	input:active::-moz-range-thumb {
		transform: scale(1.35);
	}
	input:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 2px;
		border-radius: 4px;
	}
</style>
