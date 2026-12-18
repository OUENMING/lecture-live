<!--
	时间线里「你的问答」那一段：问句、回答（逐段带出处时间）、正在找、出错重试、空着时的示例。
	只管画；状态在 ask-thread.svelte.ts（AskThread），输入框在 Composer.svelte。
	「正在找」不再转圈：面板标题里的团子换成 searching 脸（Panel.svelte），这里只留一句字。
	附图（问答出图，PLAN-ai-visual）：part.type === 'visual' 交给 lib/visual/Visual.svelte —— 它自己校验规格、认不出就退成「标题：图注」；
	图里的时间小标跟引文同一口径（句号 → 课内秒数），点了跳到那句；图下的追问直接当新问题发。
-->
<script lang="ts">
	import { fade } from 'svelte/transition';
	import { mmss } from '#lib/time.ts';
	import type { SearchLine } from '#lib/ai/search.ts';
	import Visual from '#lib/visual/Visual.svelte';
	import { ASK_RETRY, ASK_SAY, type AskThread } from './ask-thread.svelte.ts';

	interface Props {
		thread: AskThread;
		/** 问不了时说为什么（一句话）；null = 能问 */
		blocked: string | null;
		/** 本节字幕：出处的时间 */
		lines: readonly SearchLine[];
		onjump: (seq: number) => void;
		/** 点了示例问题：放进输入框 */
		onexample: (q: string) => void;
		track: (type: string, data: Record<string, unknown>) => void;
	}
	let { thread, blocked, lines, onjump, onexample, track }: Props = $props();

	const EXAMPLES = ['这节课的重点是什么？', '老师举了哪些例子？', '有没有提到作业或考试？'];
	const tOf = $derived(new Map(lines.map((l) => [l.seq, l.t_s ?? 0])));

	// 新的一问 / 回答 / 出错进来：把最后一条带进视野（时间线是外面那个滚动框，不在这里滚整块）
	let list = $state<HTMLOListElement>();
	$effect(() => {
		void thread.msgs.length;
		void thread.busy;
		void thread.failed;
		list?.lastElementChild?.scrollIntoView({ block: 'nearest' });
	});

	function cite(seq: number) {
		track('hub_cite_click', { seq });
		onjump(seq);
	}
</script>

<section class="thread-wrap" aria-label="你的问答">
	{#if blocked}
		<div class="empty">
			<h3>这节暂时不能问</h3>
			<p class="sub">{blocked}</p>
		</div>
	{:else if thread.ready && thread.msgs.length === 0 && !thread.busy}
		<div class="empty">
			<h3>问这节课讲过的东西</h3>
			<p class="sub">回答只根据这节课的原话，每段后面标出是哪一句，点一下就回到字幕里那句。</p>
			<div class="examples">
				{#each EXAMPLES as ex (ex)}
					<button class="chip" type="button" onclick={() => onexample(ex)}>{ex}</button>
				{/each}
			</div>
		</div>
	{/if}

	{#if thread.msgs.length}
		<ol class="thread" aria-live="polite" bind:this={list}>
			{#each thread.msgs as m (m.at + m.role)}
				{#if m.role === 'user'}
					<li class="q">{m.text}</li>
				{:else}
					<li class="a" class:none={!m.found} in:fade={{ duration: 200 }}>
						{#each m.parts as p, i (i)}
							{#if p.type === 'text'}
								<p class:unverified={!p.verified && m.found}>
									{#if p.text.startsWith('延伸：')}<span class="lead">延伸：</span>{p.text.slice(3)}{:else}{p.text}{/if}{#if !p.verified && m.found}<span class="tag">未核实</span>{/if}
									{#if m.parts[i + 1]?.type === 'cite'}
										{@const next = m.parts[i + 1]}
										{#if next.type === 'cite'}
											{#each next.refs as r (r.seq[0])}
												<button
													class="cite num"
													type="button"
													title={r.quote?.exact ?? ''}
													aria-label={`跳到 ${mmss(r.t?.[0] ?? tOf.get(r.seq[0]) ?? 0)} 那句字幕`}
													onclick={() => cite(r.seq[0])}>{mmss(r.t?.[0] ?? tOf.get(r.seq[0]) ?? 0)}</button
												>
											{/each}
										{/if}
									{/if}
								</p>
							{:else if p.type === 'visual'}
								<div class="visual">
									<Visual spec={p.spec} timeOf={(seq) => tOf.get(seq)} onref={cite} onask={(q) => void thread.send(q)} />
								</div>
							{/if}
						{/each}
					</li>
				{/if}
			{/each}
			{#if thread.busy}
				<li class="a loading" aria-busy="true">
					<p class="sub">{thread.slow ? '这节课比较长，正在读…' : '正在这节课里找…'}</p>
				</li>
			{:else if thread.failed}
				<li class="a err" role="alert">
					<p>{ASK_SAY[thread.failed]}</p>
					{#if ASK_RETRY.has(thread.failed)}<button class="btn" type="button" onclick={() => thread.retry()}>再问一次</button>{/if}
				</li>
			{/if}
		</ol>
	{/if}
</section>

<style>
	.thread-wrap {
		display: grid;
		gap: 20px;
	}
	.empty h3 {
		margin: 0 0 6px;
		font-size: var(--fs-m);
		font-weight: 600;
		line-height: 1.4;
		color: var(--ink);
	}
	.sub {
		margin: 0;
		font-size: var(--fs-s);
		line-height: 1.6;
		color: var(--ink-3);
	}
	.examples {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin-top: 14px;
	}
	.chip {
		min-height: 32px;
		padding: 6px 12px;
		border-radius: var(--radius-pill);
		border: 1px solid var(--field-line);
		background: none;
		color: var(--ink-2);
		font: 400 var(--fs-s) / 1.3 var(--cl-font);
		text-align: left;
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.chip:hover {
		background: var(--paper-2);
		color: var(--ink);
	}
	.chip:active {
		transform: scale(0.97);
	}
	.thread {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 18px;
	}
	.q {
		justify-self: end;
		max-width: 85%;
		padding: 8px 12px;
		border-radius: var(--radius);
		background: var(--paper-2);
		color: var(--ink-2);
		font-size: var(--fs-s);
		line-height: 1.6;
		overflow-wrap: anywhere;
	}
	.a {
		display: grid;
		gap: 10px;
	}
	.a p {
		margin: 0;
		font-size: var(--fs-s);
		line-height: 1.7;
		color: var(--ink);
		text-wrap: pretty;
		line-break: strict;
		overflow-wrap: anywhere;
	}
	.lead {
		color: var(--ink-3);
	}
	.visual {
		margin: 4px 0;
	}
	.a p.unverified {
		color: var(--ink-3);
	}
	.a.none p {
		color: var(--ink-2);
	}
	.a p.sub {
		color: var(--ink-3);
	}
	.tag {
		margin-left: 8px;
		padding: 1px 6px;
		border-radius: var(--radius-s);
		box-shadow: inset 0 0 0 1px var(--line-2);
		font-size: var(--fs-xs);
		color: var(--ink-3);
		vertical-align: 1px;
	}
	.cite {
		margin-left: 6px;
		padding: 1px 6px;
		border: 0;
		border-radius: var(--radius-s);
		background: none;
		color: var(--ink-3);
		font: 500 var(--fs-xs) / 1.4 var(--cl-font);
		font-variant-numeric: tabular-nums;
		vertical-align: 1px;
		cursor: pointer;
		box-shadow: inset 0 0 0 1px var(--field-line);
		transition:
			color var(--fast) var(--ease),
			background-color var(--fast) var(--ease);
	}
	.cite:hover {
		color: var(--ink);
		background: var(--paper-2);
	}
	.err {
		justify-items: start;
	}
	.btn {
		height: 34px;
		padding: 0 14px;
		border-radius: var(--radius-s);
		border: 1px solid var(--field-line);
		background: none;
		color: var(--ink);
		font: 500 var(--fs-s) / 1 var(--cl-font);
		cursor: pointer;
	}
	.btn:hover {
		background: var(--paper-2);
	}
	.cite:focus-visible,
	.chip:focus-visible,
	.btn:focus-visible {
		outline: 2px solid var(--ink);
		outline-offset: 2px;
	}
</style>
