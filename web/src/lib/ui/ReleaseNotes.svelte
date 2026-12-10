<script lang="ts">
	// 首页右栏顶上的「更新记录」（Owen 2026-12-02：弹窗弹完，更新记录要一直留在网页上）。
	// 最新一版摊开；更早的收在「更早的更新」里，点开在框里滚。版号即当前网页版版号。
	// 数据与弹窗同一份（lib/whatsnew.ts）；样式跟门面纸面走（白底、墨色、不加彩色），标签与弹窗同一套中性小方块。
	// 单条可带「去看看 →」（同弹窗，lib/whatsnew.ts 的 links）；这里是普通链接，点了记一条 wn_click。
	import { onDestroy } from 'svelte';
	import { WEB_RELEASES, splitTag, linkOf } from '#lib/whatsnew.ts';
	import { pageTracker } from '#lib/telemetry/page-track.ts';

	const [cur, ...older] = WEB_RELEASES;
	const tel = pageTracker();
	onDestroy(() => tel.stop());
</script>

{#if cur}
	<section class="rn" aria-labelledby="rn-h">
		<header>
			<h2 id="rn-h">更新记录</h2>
			<span class="meta">网页版 {cur.ver} · <time datetime={cur.day}>{cur.date}</time></span>
		</header>
		<ul>
			{#each cur.lines as line, i (line)}
				{@const l = splitTag(line)}
				{@const href = linkOf(cur, i)}
				<li class:greet={!l.tag}>
					{#if l.tag}<span class="chip">{l.tag}</span>{/if}
					<span
						>{l.text}{#if href}<a class="go" {href} onclick={() => tel.track('wn_click', { ver: cur.ver, href, where: 'notes' })}
								>去看看 →</a
							>{/if}</span
					>
				</li>
			{/each}
		</ul>
		{#if older.length}
			<details>
				<summary>
					更早的更新<span class="n">{older.length} 版</span>
					<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6l4 4 4-4" /></svg>
				</summary>
				<div class="older">
					{#each older as rel (rel.ver)}
						<section>
							<h3>{rel.ver}<time datetime={rel.day}>{rel.date}</time></h3>
							<ul>
								{#each rel.lines as line (line)}
									{@const l = splitTag(line)}
									<li class:greet={!l.tag}>
										{#if l.tag}<span class="chip">{l.tag}</span>{/if}
										<span>{l.text}</span>
									</li>
								{/each}
							</ul>
						</section>
					{/each}
				</div>
			</details>
		{/if}
	</section>
{/if}

<style>
	.rn {
		font-family: var(--cl-font);
	}
	header {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: 12px;
		margin-bottom: 12px;
	}
	h2 {
		margin: 0;
		font-size: var(--fs-s);
		font-weight: 600;
		color: var(--ink);
	}
	.meta {
		font-size: var(--fs-xs);
		color: var(--ink-3);
		font-variant-numeric: tabular-nums;
		white-space: nowrap;
	}
	ul {
		display: grid;
		gap: 8px;
		margin: 0;
		padding: 0;
		list-style: none;
	}
	li {
		display: grid;
		grid-template-columns: 34px 1fr;
		align-items: baseline;
		gap: 10px;
		font-size: var(--fs-s);
		line-height: 1.55;
		color: var(--ink-2);
	}
	li.greet {
		grid-template-columns: 1fr;
	}
	/* 中性小方块：三种标签同一个色、同宽（同更新弹窗），文字左边对成一条线 */
	.chip {
		display: inline-grid;
		place-items: center;
		height: 18px;
		border-radius: var(--radius-xs);
		background: color-mix(in oklch, var(--ink) 6%, transparent);
		color: var(--ink-2);
		font-size: var(--fs-xs);
		font-weight: 600;
		line-height: 1;
		transform: translateY(-1px);
	}
	.go {
		margin-left: 8px;
		font-size: var(--fs-xs);
		font-weight: 600;
		color: var(--ink-3);
		text-decoration: none;
		white-space: nowrap;
		border-radius: var(--radius-xs);
		transition: color var(--fast) var(--ease);
	}
	.go:hover {
		color: var(--ink);
	}
	.go:focus-visible {
		outline: 2px solid var(--ink);
		outline-offset: 2px;
	}
	details {
		margin-top: 14px;
	}
	summary {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		font-size: var(--fs-xs);
		color: var(--ink-3);
		cursor: pointer;
		list-style: none;
		border-radius: var(--radius-xs);
		transition: color var(--fast) var(--ease);
	}
	summary::-webkit-details-marker {
		display: none;
	}
	summary:hover {
		color: var(--ink);
	}
	summary:focus-visible {
		outline: 2px solid var(--ink);
		outline-offset: 2px;
	}
	.n {
		color: var(--ink-3);
		font-variant-numeric: tabular-nums;
	}
	summary svg {
		width: 12px;
		height: 12px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.6;
		stroke-linecap: round;
		stroke-linejoin: round;
		transition: transform var(--fast) var(--ease);
	}
	details[open] summary svg {
		transform: rotate(180deg);
	}
	.older {
		display: grid;
		gap: 18px;
		max-height: 260px;
		margin-top: 14px;
		/* 底边淡出：还有没露出来的就看得出「下面还有」；留 24px 让滚到底时最后一条落在淡出区上面 */
		padding-bottom: 24px;
		-webkit-mask-image: linear-gradient(#000 calc(100% - 28px), transparent);
		mask-image: linear-gradient(#000 calc(100% - 28px), transparent);
		overflow-y: auto;
		overscroll-behavior: contain;
		scrollbar-width: thin;
		scrollbar-color: color-mix(in oklch, var(--ink) 18%, transparent) transparent;
	}
	h3 {
		display: flex;
		gap: 8px;
		align-items: baseline;
		margin: 0 0 8px;
		font-size: var(--fs-xs);
		font-weight: 600;
		color: var(--ink-2);
		font-variant-numeric: tabular-nums;
	}
	h3 time {
		font-weight: 400;
		color: var(--ink-3);
	}
	@media (prefers-reduced-motion: reduce) {
		summary,
		summary svg {
			transition: none;
		}
	}
</style>
