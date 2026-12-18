<script lang="ts">
	// 问答出图 · 图廊（V1）：每个 kind 2–3 个跨学科示例 + 一个退文字示例。深色 / 亮色切换看两套主题。
	import { page } from '$app/state';
	import Visual from '#lib/visual/Visual.svelte';
	import { SAMPLES } from '#lib/visual/samples.ts';
	import { KIND_NAMES } from '#lib/visual/registry.ts';

	let light = $state(page.url.searchParams.get('theme') === 'light');
	// S9 数据色（待 Owen 定）：默认单色；?chart=color 或按钮切换
	let color = $state(page.url.searchParams.get('chart') === 'color');
	// 示例没有真课：句号按 1 句 ≈ 1 秒造个时间，只为显示时间小标
	const timeOf = (seq: number) => seq * 1.03;
	let asked = $state('');
	let kind = $state<string>('all');
	const shown = $derived(kind === 'all' ? SAMPLES : SAMPLES.filter((s) => (s.spec as { kind: string }).kind === kind));
	const legacy = { v: 0, kind: 'sankey', title: '能量流向', caption: '旧版本存档里的图，现在认不得，退成文字' };
</script>

<svelte:head>
	<title>图廊 · 问答出图 · ClassLive</title>
	<meta name="robots" content="noindex" />
</svelte:head>

<div class="lab" data-cap={light ? 'light' : undefined} data-chart={color ? 'color' : undefined}>
	<header>
		<h1>问答出图 · 图廊</h1>
		<p>手写示例，不调模型。数都由程序算：模型只给表达式。{#if asked}<span class="asked">　会发出：“{asked}”</span>{/if}</p>
		<div class="bar" role="toolbar" aria-label="筛选与主题">
			<div class="kinds">
				{#each ['all', ...KIND_NAMES] as k (k)}
					<button type="button" aria-pressed={kind === k} onclick={() => (kind = k)}>{k === 'all' ? '全部' : k}</button>
				{/each}
			</div>
			<div class="kinds">
				<button type="button" aria-pressed={color} onclick={() => (color = !color)}>{color ? '数据色' : '单色'}</button>
				<button type="button" aria-pressed={light} onclick={() => (light = !light)}>{light ? '亮色' : '深色'}</button>
			</div>
		</div>
	</header>

	<main>
		{#each shown as s, i (i)}
			<section>
				<p class="tag">{s.subject} · {(s.spec as { kind: string }).kind}</p>
				<Visual spec={s.spec} {timeOf} onref={() => {}} onask={(q) => (asked = q)} />
			</section>
		{/each}
		{#if kind === 'all'}
			<section>
				<p class="tag">退文字 · 不认识的 kind</p>
				<Visual spec={legacy} />
			</section>
		{/if}
	</main>
</div>

<style>
	.lab {
		min-height: 100dvh;
		background: var(--glass-ground);
		color: var(--on-glass);
		padding: 32px 20px 64px;
	}
	header,
	main {
		max-width: 1120px;
		margin-inline: auto;
	}
	h1 {
		margin: 0;
		font-size: var(--fs-l);
		font-weight: 600;
		letter-spacing: -0.02em;
	}
	header p {
		margin: 4px 0 16px;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
	.bar {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: 8px;
	}
	.kinds {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
	}
	button {
		font: inherit;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
		background: none;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		padding: 3px 12px;
		cursor: pointer;
	}
	button:hover {
		color: var(--on-glass);
	}
	button[aria-pressed='true'] {
		color: var(--on-glass);
		background: var(--glass-raise);
	}
	button:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 2px;
	}
	main {
		margin-top: 28px;
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(min(100%, 480px), 1fr));
		gap: 28px 24px;
		align-items: start;
	}
	section {
		display: grid;
		gap: 8px;
		min-width: 0;
	}
	.asked {
		color: var(--on-glass);
	}
	.tag {
		margin: 0;
		font-size: var(--fs-xs);
		color: var(--on-glass-3);
	}
</style>
