<script lang="ts">
	// 网页版更新卡：放在门面右栏「开始上课」上面，纸面卡（同 .notice），用过网页的人每版看一次。数据与判据在 lib/whatsnew.ts。
	// 不浮在页面上：浮层会盖住开课表单（1440 宽实测盖住了按钮）。不抢焦点；点「知道了」或按 Esc 收起，收起即记成已看。
	import { onMount } from 'svelte';
	import { pendingRelease, markSeen, splitTag, type WebRelease } from '#lib/whatsnew.ts';

	let rel = $state<WebRelease | null>(null);

	// 挂上就出：卡在「开始上课」上面，晚出来会把按钮往下推，正要点的人会点空
	onMount(() => {
		rel = pendingRelease();
	});

	function close() {
		if (rel) markSeen(rel.id);
		rel = null;
	}
	function onKey(e: KeyboardEvent) {
		if (e.key === 'Escape' && rel) close();
	}
</script>

<svelte:window onkeydown={onKey} />

{#if rel}
	<section class="card" aria-labelledby="wn-title">
		<header>
			<h2 id="wn-title">网页版更新了</h2>
			<span class="date">{rel.date}</span>
		</header>
		<ul>
			{#each rel.lines as line (line)}
				{@const l = splitTag(line)}
				<li class:greet={!l.tag}>
					{#if l.tag}<span class="tag">{l.tag}</span>{/if}
					<span>{l.text}</span>
				</li>
			{/each}
		</ul>
		<button type="button" onclick={close}>知道了</button>
	</section>
{/if}

<style>
	.card {
		margin-bottom: 20px;
		padding: 16px 16px 12px;
		border-radius: var(--radius);
		background: var(--paper-2);
		color: var(--ink);
		font-family: var(--cl-font);
		animation: rise var(--stage) var(--ease) both;
	}
	@keyframes rise {
		from {
			opacity: 0;
			transform: translateY(6px);
		}
	}
	header {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: 12px;
		margin-bottom: 10px;
	}
	h2 {
		margin: 0;
		font: 600 var(--fs-m) / var(--lh-tight) var(--cl-font);
		letter-spacing: 0.02em;
	}
	.date {
		font-size: var(--fs-xs);
		color: var(--ink-3);
		font-variant-numeric: tabular-nums;
	}
	ul {
		display: grid;
		gap: 6px;
		margin: 0 0 10px;
		padding: 0;
		list-style: none;
	}
	li {
		display: grid;
		grid-template-columns: auto 1fr;
		align-items: baseline;
		gap: 8px;
		font-size: var(--fs-s);
		line-height: 1.55;
		color: var(--ink-2);
	}
	li.greet {
		grid-template-columns: 1fr;
		color: var(--ink);
	}
	.tag {
		padding: 0 6px;
		border-radius: var(--radius-xs);
		border: 1px solid var(--field-line);
		font-size: var(--fs-xs);
		font-weight: 600;
		color: var(--ink);
		white-space: nowrap;
	}
	button {
		display: block;
		margin-left: auto;
		padding: 0;
		border: 0;
		background: none;
		font: 500 var(--fs-s) / 1.6 var(--cl-font);
		color: var(--ink);
		text-decoration: underline;
		text-underline-offset: 3px;
		cursor: pointer;
	}
	button:focus-visible {
		outline: 2px solid var(--ink);
		outline-offset: 3px;
		border-radius: var(--radius-xs);
	}
	@media (prefers-reduced-motion: reduce) {
		.card {
			animation: none;
		}
	}
</style>
