<script lang="ts">
	// 分步：一步一步揭开（默认第一步，按「下一步」再出；可一键全展开）。calc 已被 registry 用代码核过，这里标「已核算」。
	import { fmt } from '../plot.ts';
	import type { StepsSpec } from '../registry.ts';

	let { spec }: { spec: StepsSpec } = $props();

	// 可写 derived：spec 换了回到第一步
	let shown = $derived.by(() => (void spec, 1));
	const all = $derived(shown >= spec.steps.length);
</script>

<div class="steps">
	<ol>
		{#each spec.steps.slice(0, shown) as s, i (i)}
			<li>
				<span class="n num" aria-hidden="true">{i + 1}</span>
				<div>
					<p class="t">{s.title}</p>
					<p class="b">{s.body}</p>
					{#if s.calc}
						<p class="calc"><code>{s.calc.expr}</code> = <b class="num">{fmt(s.calc.value, 8)}</b>{s.calc.unit ? ` ${s.calc.unit}` : ''}<span class="ok">已核算</span></p>
					{/if}
				</div>
			</li>
		{/each}
	</ol>
	{#if !all}
		<div class="ctl">
			<button type="button" onclick={() => shown++}>下一步（{shown + 1}/{spec.steps.length}）</button>
			<button type="button" class="quiet" onclick={() => (shown = spec.steps.length)}>全部展开</button>
		</div>
	{/if}
</div>

<style>
	.steps {
		display: grid;
		gap: 10px;
	}
	ol {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 12px;
	}
	li {
		display: grid;
		grid-template-columns: 22px 1fr;
		gap: 10px;
	}
	.n {
		width: 22px;
		height: 22px;
		border-radius: 50%;
		border: 1px solid var(--glass-line);
		display: grid;
		place-items: center;
		font-size: 12px;
		color: var(--on-glass-2);
		font-variant-numeric: tabular-nums;
	}
	p {
		margin: 0;
	}
	.t {
		font-weight: 600;
		font-size: var(--fs-s);
	}
	.b {
		font-size: var(--fs-s);
		color: var(--on-glass-2);
		line-height: 1.6;
	}
	.calc {
		margin-top: 4px;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
	code {
		font-family: var(--cl-mono);
		color: var(--on-glass);
	}
	.calc b {
		color: var(--on-glass);
		font-variant-numeric: tabular-nums;
	}
	.ok {
		margin-left: 8px;
		font-size: var(--fs-xs);
		color: var(--on-glass-3);
	}
	.ctl {
		display: flex;
		gap: 8px;
		padding-left: 32px;
	}
	button {
		font: inherit;
		font-size: var(--fs-s);
		color: var(--on-glass);
		background: var(--glass-hover);
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		padding: 4px 12px;
		cursor: pointer;
	}
	button:hover {
		background: var(--glass-raise);
	}
	button.quiet {
		background: none;
		border-color: transparent;
		color: var(--on-glass-2);
	}
	button:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 2px;
	}
</style>
