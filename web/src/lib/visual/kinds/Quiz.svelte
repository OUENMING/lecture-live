<script lang="ts">
	// 先猜再看：选一个就揭晓全部选项的 why（错项写的是哪种误解）。不用颜色区分对错，用文字 + 图标。
	import type { QuizSpec } from '../registry.ts';

	let { spec }: { spec: QuizSpec } = $props();
	const uid = $props.id();

	// 可写 derived：spec 换了就清空作答
	let picked = $derived.by((): number | null => (void spec, null));
	const name = `quiz-${uid}`;
</script>

<fieldset class="quiz">
	<legend>{spec.question}</legend>
	{#each spec.options as o, i (i)}
		<label class:picked={picked === i} class:done={picked !== null}>
			<input type="radio" {name} value={i} disabled={picked !== null} onchange={() => (picked = i)} />
			<span class="key num" aria-hidden="true">{String.fromCharCode(65 + i)}</span>
			<span class="body">
				<span class="text">{o.text}</span>
				{#if picked !== null}
					<span class="why">
						<svg class="ic" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
							{#if o.correct}<path d="M3.5 8.5l3 3 6-7" />{:else}<path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />{/if}
						</svg>
						<b>{o.correct ? '对' : picked === i ? '不对' : '错项'}</b>　{o.why}
					</span>
				{/if}
			</span>
		</label>
	{/each}
	{#if picked !== null}
		<button type="button" onclick={() => (picked = null)}>再试一次</button>
	{/if}
</fieldset>

<style>
	.quiz {
		margin: 0;
		padding: 0;
		border: 0;
		display: grid;
		gap: 6px;
		min-width: 0;
	}
	legend {
		padding: 0;
		margin-bottom: 8px;
		font-size: var(--fs-s);
		font-weight: 600;
		line-height: 1.5;
	}
	label {
		display: grid;
		grid-template-columns: 22px 1fr;
		gap: 10px;
		padding: 8px 10px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-s);
		cursor: pointer;
		font-size: var(--fs-s);
		position: relative;
	}
	label:hover:not(.done) {
		background: var(--glass-hover);
	}
	label.done {
		cursor: default;
	}
	label.picked {
		border-color: var(--on-glass-2);
		background: var(--glass-hover);
	}
	label:has(input:focus-visible) {
		outline: 2px solid var(--focus-ring);
		outline-offset: 1px;
	}
	input {
		position: absolute;
		opacity: 0;
		pointer-events: none;
	}
	.key {
		width: 22px;
		height: 22px;
		border-radius: 50%;
		border: 1px solid var(--glass-line);
		display: grid;
		place-items: center;
		font-size: 12px;
		color: var(--on-glass-2);
	}
	.picked .key {
		background: var(--on-glass);
		color: var(--glass-ground);
		border-color: var(--on-glass);
	}
	.body {
		display: grid;
		gap: 4px;
		padding-top: 1px;
	}
	.why {
		color: var(--on-glass-2);
		line-height: 1.55;
	}
	.why b {
		color: var(--on-glass);
		font-weight: 600;
	}
	.ic {
		vertical-align: -3px;
		margin-right: 4px;
		fill: none;
		stroke: var(--on-glass);
		stroke-width: 1.4;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
	button {
		justify-self: start;
		margin-top: 4px;
		font: inherit;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
		background: none;
		border: 0;
		padding: 2px 0;
		cursor: pointer;
		text-decoration: underline;
		text-underline-offset: 3px;
		text-decoration-color: var(--glass-line);
	}
	button:hover {
		color: var(--on-glass);
	}
	button:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 2px;
	}
</style>
