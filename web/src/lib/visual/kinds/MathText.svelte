<script lang="ts">
	// 表达式的显示版：expr.ts 的 pretty 段（上标、π、× ÷ −）。解析失败就原样显示。读屏读纯文本版。
	import { parseExpr, segText } from '../expr.ts';

	let { expr, vars }: { expr: string; vars: readonly string[] } = $props();
	const r = $derived(parseExpr(expr, vars));
</script>

{#if r.ok}<span class="m" aria-label={segText(r.pretty)}
		>{#each r.pretty as g, i (i)}{#if g.sup}<sup aria-hidden="true">{g.s}</sup>{:else}<span aria-hidden="true">{g.s}</span>{/if}{/each}</span
	>{:else}<code>{expr}</code>{/if}

<style>
	.m {
		font-family: var(--cl-serif);
		font-style: italic;
		color: var(--on-glass);
		white-space: nowrap;
	}
	sup {
		font-size: 0.72em;
		line-height: 0;
		margin-left: 0.05em;
	}
	code {
		font-family: var(--cl-mono);
		color: var(--on-glass);
	}
</style>
