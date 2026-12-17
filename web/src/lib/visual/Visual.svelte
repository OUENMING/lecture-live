<script lang="ts">
	// 问答出图的唯一入口：给一份 spec（可能来自存档、可能是旧版本），校验通过就画对应 kind，否则退文字。
	// 颜色只用 --on-glass* / --glass-*：深色是默认，[data-cap='light'] 底下自动变亮色（tokens.css）。
	import type { Component } from 'svelte';
	import { checkVisual, fallbackText, type VisualSpec, type Kind } from './registry.ts';
	import Plot from './kinds/Plot.svelte';
	import Formula from './kinds/Formula.svelte';
	import Flow from './kinds/Flow.svelte';
	import Compare from './kinds/Compare.svelte';
	import Steps from './kinds/Steps.svelte';
	import Quiz from './kinds/Quiz.svelte';

	let {
		spec,
		seqLabel = (seq: number) => `第 ${seq} 句`,
		onref
	}: {
		spec: unknown;
		/** 引用句号怎么显示（问答面板里换成 mm:ss） */
		seqLabel?: (seq: number) => string;
		/** 点「依据」跳到那句字幕；不给就只显示不能点 */
		onref?: (seq: number) => void;
	} = $props();
	const uid = $props.id();

	const VIEWS: Record<Kind, Component<{ spec: never }>> = {
		plot: Plot as never,
		formula: Formula as never,
		flow: Flow as never,
		compare: Compare as never,
		steps: Steps as never,
		quiz: Quiz as never
	};

	const checked = $derived(checkVisual(spec));
	const ok: VisualSpec | null = $derived(checked.ok ? checked.spec : null);
	const fallback = $derived(checked.ok ? '' : fallbackText(spec));
	const View = $derived(ok ? VIEWS[ok.kind] : null);
</script>

{#if ok && View}
	<figure class="vis" aria-labelledby={`vt-${uid}`}>
		<figcaption>
			<span class="title" id={`vt-${uid}`}>{ok.title}</span>
			<span class="cap">{ok.caption}</span>
		</figcaption>
		<View spec={ok as never} />
		{#if ok.refs.length}
			<p class="refs">
				依据：{#each ok.refs as r, i (r)}{#if i}、{/if}{#if onref}<button type="button" class="ref" onclick={() => onref(r)}>{seqLabel(r)}</button>{:else}<span class="ref">{seqLabel(r)}</span>{/if}{/each}
			</p>
		{/if}
	</figure>
{:else if fallback}
	<p class="vis-fallback">（附图：{fallback}）</p>
{/if}

<style>
	.vis {
		margin: 0;
		padding: 14px 16px 12px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius);
		color: var(--on-glass);
		display: grid;
		gap: 12px;
		min-width: 0;
	}
	figcaption {
		display: grid;
		gap: 2px;
	}
	.title {
		font-size: var(--fs-m);
		font-weight: 600;
		letter-spacing: -0.01em;
	}
	.cap {
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
	.refs {
		margin: 0;
		font-size: var(--fs-xs);
		color: var(--on-glass-3);
	}
	.ref {
		font: inherit;
		color: var(--on-glass-2);
		background: none;
		border: 0;
		padding: 0;
		font-variant-numeric: tabular-nums;
	}
	button.ref {
		cursor: pointer;
		text-decoration: underline;
		text-decoration-color: var(--glass-line);
		text-underline-offset: 3px;
	}
	button.ref:hover {
		color: var(--on-glass);
	}
	button.ref:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 2px;
		border-radius: 2px;
	}
	.vis-fallback {
		margin: 0;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
</style>
