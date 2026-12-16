<script lang="ts">
	// 课前回顾卡的内容（标题 + 先想想再点开的要点 + 快到了 + 上节没弄懂）。
	// 两处用：字幕出来前的舞台上（big：要点最多 3 个、标题带日期）、侧栏「上节回顾」折叠里（要点最多 6 个）。
	import Btn from './Btn.svelte';
	import type { Recap } from './recap.svelte.ts';
	import { afterHref } from '#lib/record/jump.ts';

	let { recap, big }: { recap: Recap; big: boolean } = $props();
</script>

{#if recap.view}
	{@const v = recap.view}
	<header class="rc-head">
		<p class="rc-title">
			{v.guessed ? `像是「${v.card.course}」的下一节` : `「${v.card.course}」上一节`}{#if big && v.date}<span class="d">{v.date}</span>{/if}
		</p>
		<Btn variant="pill" onclick={() => (recap.dismissed = true)}>{v.guessed ? '不是这门' : '收起'}</Btn>
	</header>
	{#if v.card.points.length}
		<p class="rc-hint">先想想这几个是什么，再点开对一下</p>
		<ul class="rc-points">
			{#each v.card.points.slice(0, big ? 3 : 6) as pt, i (i)}
				<li>
					<button type="button" class="rc-pt" aria-expanded={!!recap.revealed[i]} onclick={() => recap.reveal(i)}>{pt.name}</button>
					{#if recap.revealed[i] && pt.explain}<p class="rc-ex">{pt.explain}</p>{/if}
					{#if recap.revealed[i] && pt.ref}
						<a class="rc-src" href={afterHref(pt.ref)} target="_blank" rel="noopener">上节原话 ↗</a>
					{/if}
				</li>
			{/each}
		</ul>
	{/if}
	{#if v.card.duties.length}
		<p class="rc-sub">快到了</p>
		<ul class="rc-list">
			{#each v.card.duties as x, i (i)}
				<li>{x.title}{#if x.when}<span class="d">{x.when}</span>{/if}</li>
			{/each}
		</ul>
	{/if}
	{#if v.card.open.length}
		<p class="rc-sub">上节没弄懂</p>
		<ul class="rc-list">
			{#each v.card.open as x, i (i)}<li>{x}</li>{/each}
		</ul>
	{/if}
{/if}

<style>
	.rc-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 16px;
	}
	.rc-title {
		margin: 0;
		font-size: var(--fs-m);
		font-weight: 600;
		line-height: 1.4;
	}
	.rc-title .d,
	.rc-list .d {
		margin-left: 10px;
		color: var(--on-glass-3);
		font-size: var(--fs-xs);
		font-weight: 400;
		font-variant-numeric: tabular-nums;
	}
	.rc-hint,
	.rc-sub {
		margin: 16px 0 6px;
		color: var(--on-glass-3);
		font-size: var(--fs-xs);
	}
	.rc-points,
	.rc-list {
		margin: 0;
		padding: 0;
		list-style: none;
		display: grid;
		gap: 4px;
	}
	.rc-pt {
		padding: 6px 0;
		border: 0;
		background: none;
		color: var(--on-glass);
		font: inherit;
		text-align: left;
		text-decoration: underline dotted var(--on-glass-3);
		text-underline-offset: 4px;
		cursor: pointer;
	}
	.rc-pt[aria-expanded='true'] {
		text-decoration: none;
	}
	.rc-pt:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
		border-radius: 4px;
	}
	.rc-ex {
		margin: 0 0 6px;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		line-height: 1.6;
	}
	/* 上节原话：解释下面单独一行的小链接，新标签打开（正在上课的这页不动） */
	.rc-src {
		display: inline-block;
		margin: 0 0 8px;
		color: var(--on-glass-3);
		font-size: var(--fs-xs);
		text-decoration: underline;
		text-underline-offset: 3px;
		white-space: nowrap;
	}
	.rc-src:hover {
		color: var(--on-glass);
	}
	.rc-src:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
		border-radius: 4px;
	}
	.rc-list li {
		color: var(--on-glass-2);
		line-height: 1.5;
	}
	/* 侧栏折叠里那份：标题小一号、和「上节回顾」那行隔开一点 */
	:global(.recap-mini) .rc-head {
		margin-top: 10px;
	}
	:global(.recap-mini) .rc-title {
		font-size: var(--fs-s);
	}
</style>
