<script lang="ts">
	// 一些事儿：控制条左边一颗小胶囊，只报数；点开从胶囊正上方长出浮层，一条条「忽略 / 记下」。
	// 状态和决定全在 DutyDesk（duties.svelte.ts），这里只管长相。没事儿时整块不渲染。
	import { dutyWhen } from '#lib/duties/when.ts';
	import Btn from './Btn.svelte';
	import DockPanel from './DockPanel.svelte';
	import type { DutyDesk } from './duties.svelte.ts';

	type Props = {
		desk: DutyDesk;
		/** 点了胶囊（上课页借此收起「更多」） */
		ontoggle: () => void;
	};
	let { desk, ontoggle }: Props = $props();
</script>

{#if desk.list.length}
	<div class="duty">
		<button
			class="duty-chip"
			type="button"
			onclick={() => {
				desk.toggle();
				ontoggle();
			}}
			aria-expanded={desk.show}
			aria-controls="duty-panel"
			title="老师说到的截止和安排"
		>
			一些事儿<span class="n">{desk.list.length}</span>
		</button>
		{#if desk.show}
			<DockPanel id="duty-panel" label="一些事儿" head="老师说到的截止和安排。是听出来的，记下前看一眼原话" class="duty-panel">
				<ul class="duty-list">
					{#each desk.list as d (d.id)}
						{@const when = dutyWhen(d)}
						<li>
							<p class="d-title">{#if d.type}<span class="d-type">{d.type}</span>{/if}{d.title || d.quote}</p>
							{#if when}<p class="d-when">{when}</p>{/if}
							{#if d.quote && d.title}<p class="d-quote" lang="en">{d.quote}</p>{/if}
							<span class="d-act">
								<Btn variant="pill" onclick={() => void desk.decide(d, 'ignore')}>忽略</Btn>
								<Btn variant="pill" class="keep" onclick={() => void desk.decide(d, 'keep')}>记下</Btn>
							</span>
						</li>
					{/each}
				</ul>
				{#if desk.err}<p class="d-err" role="status">{desk.err}</p>{/if}
			</DockPanel>
		{/if}
	</div>
{/if}

<style>
	/* 胶囊和它的浮层一起挂在控制条左边：浮层从胶囊正上方长出来。出现时慢慢淡入，不位移、不闪（外围提示，不抢字幕的眼睛） */
	.duty {
		position: absolute;
		right: calc(100% + 10px);
		bottom: 8px;
	}
	.duty-chip {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		height: 40px;
		padding: 0 8px 0 16px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 5%);
		box-shadow: var(--dock-shadow);
		color: var(--on-glass);
		font-family: inherit;
		font-size: var(--fs-s);
		white-space: nowrap;
		cursor: pointer;
		animation: chip-in 400ms ease-out both;
		transition:
			opacity var(--move) var(--ease),
			background-color var(--fast) var(--ease);
	}
	/* 控制条隐去时胶囊留在原位、变淡（像播放器的锁：有事就常驻） */
	:global(.idle) .duty-chip {
		opacity: 0.55;
	}
	.duty-chip:hover,
	.duty-chip[aria-expanded='true'] {
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 10%);
		opacity: 1;
	}
	.duty-chip:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
	}
	.duty-chip .n {
		min-width: 24px;
		height: 24px;
		border-radius: var(--radius-pill);
		background: var(--glass-raise);
		font-size: var(--fs-xs);
		line-height: 24px;
		text-align: center;
		font-variant-numeric: tabular-nums;
	}
	@keyframes chip-in {
		from {
			opacity: 0;
		}
	}
	.duty :global(.duty-panel) {
		right: auto;
		left: 0;
		width: min(380px, calc(100vw - 32px));
		max-height: min(60vh, 520px);
		overflow-y: auto;
		overscroll-behavior: contain;
		transform-origin: 0 100%;
	}
	.duty-list {
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.duty-list li {
		display: grid;
		gap: 4px;
		padding: 12px 0;
		border-top: 1px solid var(--glass-line);
	}
	.d-title {
		margin: 0;
		color: var(--on-glass);
		line-height: 1.5;
	}
	.d-type {
		margin-right: 8px;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
	}
	.d-when,
	.d-quote,
	.d-err {
		margin: 0;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		line-height: 1.5;
	}
	.d-quote {
		color: var(--on-glass-3);
	}
	.d-err {
		padding: 8px 0 4px;
		color: var(--on-glass);
	}
	.d-act {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		margin-top: 6px;
	}
	/* 窄窗口：控制条铺满了，胶囊挪到屏幕右上角（那里是淡出去的旧字幕，不挡最新一句）；浮层往下开 */
	@media (max-width: 620px) {
		.duty {
			position: fixed;
			top: max(12px, env(safe-area-inset-top));
			right: 12px;
			bottom: auto;
		}
		.duty :global(.duty-panel) {
			top: calc(100% + 10px);
			bottom: auto;
			left: auto;
			right: 0;
			transform-origin: 100% 0;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.duty-chip {
			animation: none;
		}
	}
</style>
