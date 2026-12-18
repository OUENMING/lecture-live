<!--
	伴学面板的外壳（PLAN-ai-companion §1）：上课页侧栏、课后页侧栏是同一个。
	宽屏（>860）：贴右边一整列（推开式，页面自己让出 --rail-w）；窄屏：底部抽屉（盖一层薄罩，点罩 / Esc 收起）。
	标题里是团子：面板开着时角落里的小球藏起来，团子就是这个头像（一页只动一只）；忙着（在找答案）换 searching 脸、一直醒着。
	里面放什么由调用方给（body / foot）：上课页 = 回顾 + 章节 / 我的标记；课后页 = 章节 + 你的问答 + 输入框。
-->
<script lang="ts" generics="F extends string">
	import type { Snippet } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { trapTab } from '#lib/ui/focus-trap.ts';
	import Mascot from './Mascot.svelte';
	import type { MascotFace } from './mascot.ts';
	import Segmented, { type SegItem } from '#lib/ui/Segmented.svelte';

	interface Props {
		/** 无障碍名（「这节课」） */
		label: string;
		face: MascotFace;
		/** 忙着：团子一直醒着 */
		active?: boolean;
		/** 「全部 / 我的标记」这种筛选；不给就没有 */
		filter?: { items: readonly SegItem<F>[]; value: F; onchange: (v: F) => void; item?: Snippet<[SegItem<F>]> };
		/** 收起。宽屏上调用方已有开关（上课页右上角）时传 wideClose=false，只在抽屉里给「收起」 */
		onclose: () => void;
		wideClose?: boolean;
		body: Snippet;
		foot?: Snippet;
	}
	let { label, face, active = false, filter, onclose, wideClose = true, body, foot }: Props = $props();

	// 窄屏抽屉是模态的：打开时焦点进来、Tab 只在抽屉里转、Esc 收起（焦点还给谁由调用方定：打开它的小球这时已收起，收起后才回来）。
	// 宽屏侧栏常驻在页面旁边，不抢焦点也不圈焦点
	const narrow = new MediaQuery('max-width: 860px');
	function modal(el: HTMLElement) {
		if (!narrow.current) return;
		el.querySelector<HTMLElement>('.close')?.focus();
		const onkey = (e: KeyboardEvent) => {
			if (e.key === 'Escape') {
				e.stopPropagation();
				onclose();
			} else trapTab(el, e);
		};
		el.addEventListener('keydown', onkey);
		return () => el.removeEventListener('keydown', onkey);
	}
</script>

<button class="scrim" type="button" aria-label="收起" tabindex="-1" onclick={onclose}></button>
<aside
	class="panel"
	aria-label={label}
	role={narrow.current ? 'dialog' : undefined}
	aria-modal={narrow.current ? 'true' : undefined}
	{@attach modal}
>
	<header>
		<Mascot {face} {active} label="团子" size="28px" />
		{#if filter}
			<Segmented role="radiogroup" label="看哪些" items={filter.items} value={filter.value} onchange={filter.onchange} item={filter.item} />
		{/if}
		<button class={['close', { 'narrow-only': !wideClose }]} type="button" aria-label="收起" title="收起" onclick={onclose}>
			<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" /></svg>
		</button>
	</header>
	<div class="body">{@render body()}</div>
	{#if foot}<div class="foot">{@render foot()}</div>{/if}
</aside>

<style>
	.panel {
		--rail-bg: oklch(from var(--glass-ground) calc(l + 0.015) c h);
		--cl-sum-ground: var(--rail-bg);
		/* 面板里的东西（问答、输入框、标记）用页面那套旧名写；这里按面板的底色重新指一遍：
		   上课页亮色字幕（data-cap='light'）只换玻璃那组变量，不换 --ink / --paper，不重指的话亮底上是浅字 */
		--ink: var(--on-glass);
		--ink-2: var(--on-glass-2);
		--ink-3: var(--on-glass-3);
		--paper: var(--rail-bg);
		--paper-2: color-mix(in oklch, var(--on-glass) 6%, var(--rail-bg));
		--field-line: color-mix(in oklch, var(--on-glass) 16%, transparent);
		--line-2: var(--field-line);
		--hover: var(--glass-hover);
		position: fixed;
		top: 0;
		right: 0;
		bottom: 0;
		z-index: 5;
		width: var(--rail-w);
		box-sizing: border-box;
		display: flex;
		flex-direction: column;
		gap: 20px;
		padding: 20px 22px 20px;
		border-left: 1px solid var(--glass-line);
		background: var(--rail-bg);
		color: var(--on-glass);
		font-size: var(--fs-s);
		transition: opacity var(--move) var(--ease);
		animation: panel-in var(--move) var(--ease) both;
	}
	@keyframes panel-in {
		from {
			opacity: 0;
			transform: translateX(16px);
		}
	}
	header {
		flex: none;
		display: flex;
		align-items: center;
		gap: 12px;
		min-height: 34px;
		/* 宽屏右上角留给上课页的侧栏开关（它贴在侧栏左边，不进来） */
	}
	header > :global(.mascot) {
		flex: none;
	}
	header > :global(.seg) {
		--seg-line: var(--glass-line);
		--seg-thumb: var(--glass-hover);
		--seg-fg: var(--on-glass-2);
		--seg-fg-on: var(--on-glass);
		--seg-h: 28px;
		--seg-px: 10px;
		--seg-fs: var(--fs-xs);
		--seg-weight: 500;
		--seg-lh: 1;
	}
	.close {
		flex: none;
		margin-left: auto;
		width: 32px;
		height: 32px;
		display: grid;
		place-items: center;
		padding: 0;
		border: 0;
		border-radius: var(--radius-pill);
		background: none;
		color: var(--on-glass-2);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease);
	}
	.close:hover {
		background: var(--glass-hover);
		color: var(--on-glass);
	}
	.close:focus-visible {
		outline: 2px solid var(--on-glass-2);
		outline-offset: 2px;
	}
	.close svg {
		width: 16px;
		height: 16px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.4;
		stroke-linecap: round;
	}
	.close.narrow-only {
		display: none;
	}
	.body {
		flex: 1;
		min-height: 0;
		display: flex;
		flex-direction: column;
		gap: 20px;
	}
	.foot {
		flex: none;
		display: grid;
		gap: 14px;
	}
	.scrim {
		display: none;
	}
	@media (prefers-reduced-motion: reduce) {
		.panel {
			animation: none;
		}
	}

	/* 窄屏：底部抽屉。占屏高的大半，上缘圆角；后面一层薄罩，点了收起 */
	@media (max-width: 860px) {
		.scrim {
			display: block;
			position: fixed;
			inset: 0;
			z-index: 5;
			padding: 0;
			border: 0;
			background: oklch(0.12 0.01 60 / 0.45);
			cursor: default;
			animation: scrim-in var(--move) var(--ease) both;
		}
		.panel {
			top: auto;
			left: 0;
			width: auto;
			height: min(78dvh, 640px);
			padding: 14px 16px max(16px, env(safe-area-inset-bottom));
			border-left: 0;
			border-top: 1px solid var(--glass-line);
			border-radius: 16px 16px 0 0;
			box-shadow: var(--glass-shadow);
			z-index: 6;
			animation-name: drawer-in;
		}
		.close.narrow-only {
			display: grid;
		}
	}
	@keyframes drawer-in {
		from {
			transform: translateY(24px);
			opacity: 0;
		}
	}
	@keyframes scrim-in {
		from {
			opacity: 0;
		}
	}
</style>
