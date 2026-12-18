<script lang="ts">
	// 问答出图的唯一入口：给一份 spec（可能来自存档、可能是旧版本），校验通过就画对应 kind，否则退文字。
	// 颜色只用 --on-glass* / --glass-*：深色是默认，[data-cap='light'] 底下自动变亮色（tokens.css）。
	// 图内数据色槽 --c1…--c4：默认都是正文色（单色）；祖先带 [data-chart='color'] 时换成 --chart-1…4（S9，待 Owen 定）。
	import type { Component } from 'svelte';
	import { mmss } from '#lib/time.ts';
	import { checkVisual, fallbackText, type VisualSpec, type Kind } from './registry.ts';
	import Plot from './kinds/Plot.svelte';
	import Formula from './kinds/Formula.svelte';
	import Flow from './kinds/Flow.svelte';
	import Compare from './kinds/Compare.svelte';
	import Steps from './kinds/Steps.svelte';
	import Quiz from './kinds/Quiz.svelte';

	let {
		spec,
		timeOf,
		onref,
		onask
	}: {
		spec: unknown;
		/** 句号 → 课内秒数（S1：引用显示成时间小标，和问答引文同一口径）；查不到的句子不显示 */
		timeOf?: (seq: number) => number | null | undefined;
		/** 点时间小标跳到那句字幕（问答面板里接 onjump，同引文） */
		onref?: (seq: number) => void;
		/** 点追问按钮（S5）：当一个新问题发出去；不给就不显示追问 */
		onask?: (q: string) => void;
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
	const stamps = $derived(ok && timeOf ? ok.refs.flatMap((r) => { const t = timeOf(r); return t === null || t === undefined ? [] : [{ seq: r, t }]; }) : []);

	// S10：全屏（图和流程图看细节用）
	let fig: HTMLElement | undefined;
	const grab = (el: HTMLElement) => {
		fig = el;
		return () => (fig = undefined);
	};
	let full = $state(false);
	const canFull = $derived(ok?.kind === 'plot' || ok?.kind === 'flow');
	function toggleFull() {
		if (document.fullscreenElement) void document.exitFullscreen();
		else void fig?.requestFullscreen?.();
	}
</script>

<svelte:document onfullscreenchange={() => (full = document.fullscreenElement === fig && !!fig)} />

{#if ok && View}
	<figure class="vis" aria-labelledby={`vt-${uid}`} {@attach grab}>
		<figcaption class:pad={canFull}>
				<span class="title" id={`vt-${uid}`}>{ok.title}</span>
				<span class="cap">{ok.caption}{#each stamps as s (s.seq)}{#if onref}<button type="button" class="ref num" aria-label={`跳到 ${mmss(s.t)} 那句字幕`} onclick={() => onref(s.seq)}>{mmss(s.t)}</button>{:else}<span class="ref num">{mmss(s.t)}</span>{/if}{/each}</span>
		</figcaption>
		{#if canFull}
				<button type="button" class="icon" aria-label={full ? '退出全屏' : '全屏看'} title={full ? '退出全屏' : '全屏看'} onclick={toggleFull}>
					<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
						{#if full}<path d="M6 2.5V6H2.5M10 2.5V6h3.5M6 13.5V10H2.5M10 13.5V10h3.5" />{:else}<path d="M2.5 6V2.5H6M13.5 6V2.5H10M2.5 10v3.5H6M13.5 10v3.5H10" />{/if}
					</svg>
				</button>
		{/if}
		<View spec={ok as never} />
		{#if onask && ok.next.length}
			<div class="next">
				{#each ok.next as q (q)}<button type="button" onclick={() => onask(q)}>{q}</button>{/each}
			</div>
		{/if}
	</figure>
{:else if fallback}
	<p class="vis-fallback">（附图：{fallback}）</p>
{/if}

<style>
	.vis {
		--c1: var(--on-glass);
		--c2: var(--on-glass);
		--c3: var(--on-glass);
		--c4: var(--on-glass);
		position: relative;
		margin: 0;
		background: var(--glass-ground);
		padding: 14px 16px 12px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius);
		color: var(--on-glass);
		display: grid;
		gap: 12px;
		min-width: 0;
	}
	:global([data-chart='color']) .vis {
		--c1: var(--chart-1);
		--c2: var(--chart-2);
		--c3: var(--chart-3);
		--c4: var(--chart-4);
	}
	.vis:fullscreen {
		padding: 32px max(24px, calc((100vw - 1080px) / 2));
		align-content: start;
		overflow: auto;
	}
	figcaption {
		display: grid;
		gap: 2px;
		min-width: 0;
	}
	figcaption.pad {
		padding-right: 32px;
	}
	.icon {
		position: absolute;
		top: 10px;
		right: 10px;
		display: grid;
		place-items: center;
		width: 28px;
		height: 28px;
		border: 0;
		border-radius: var(--radius-xs);
		background: none;
		color: var(--on-glass-3);
		cursor: pointer;
		transition: background var(--fast) var(--ease), color var(--fast) var(--ease);
	}
	.icon:hover {
		background: var(--glass-hover);
		color: var(--on-glass);
	}
	.icon svg {
		fill: none;
		stroke: currentColor;
		stroke-width: 1.4;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
	.icon:focus-visible,
	.next button:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 2px;
	}
	.next {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.next button {
		font: inherit;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
		background: none;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		padding: 4px 12px;
		cursor: pointer;
		text-align: left;
		transition: background var(--fast) var(--ease), color var(--fast) var(--ease);
	}
	.next button:hover {
		color: var(--on-glass);
		background: var(--glass-hover);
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
	/* 时间小标：和问答引文 .cite 同一个样子（AskPanel） */
	.ref {
		margin-left: 6px;
		padding: 1px 6px;
		border: 0;
		border-radius: var(--radius-s);
		background: none;
		color: var(--on-glass-3);
		font: 500 var(--fs-xs) / 1.4 var(--cl-font);
		font-variant-numeric: tabular-nums;
		vertical-align: 1px;
		box-shadow: inset 0 0 0 1px var(--glass-line);
		transition:
			color var(--fast) var(--ease),
			background-color var(--fast) var(--ease);
	}
	button.ref {
		cursor: pointer;
	}
	button.ref:hover {
		color: var(--on-glass);
		background: var(--glass-hover);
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
