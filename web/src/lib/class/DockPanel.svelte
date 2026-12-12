<script lang="ts">
	// 从控制条上方弹出的一张卡（「更多」和「一些事儿」共用的外壳）：顶上一行小字，下面放内容。
	// 位置默认贴控制条右边、往上开；要换方向的调用方用 class 加自己的规则（见 DutyTray 的 .duty-panel）。
	import type { Snippet } from 'svelte';

	type Props = {
		id: string;
		label: string;
		/** 顶上那行小字（课名 / 一句说明） */
		head: string;
		/** 小字被截断时悬停看全文 */
		headTitle?: string;
		class?: string;
		children: Snippet;
	};
	let { id, label, head, headTitle, class: cls, children }: Props = $props();
</script>

<div class={['more-panel', cls]} {id} role="group" aria-label={label}>
	<p class="mp-course" title={headTitle}>{head}</p>
	{@render children()}
</div>

<style>
	.more-panel {
		position: absolute;
		right: 0;
		bottom: calc(100% + 10px);
		width: min(340px, calc(100vw - 32px));
		box-sizing: border-box;
		display: grid;
		padding: 8px 16px;
		border-radius: var(--radius-m, 16px);
		border: 1px solid var(--glass-line);
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 6%);
		box-shadow: var(--dock-shadow);
		font-size: var(--fs-s);
		transform-origin: 100% 100%;
		animation: panel-in var(--spring-open-dur) var(--spring-open) both;
	}
	@keyframes panel-in {
		from {
			opacity: 0;
			transform: translateY(8px) scale(0.97);
		}
	}
	.mp-course {
		margin: 6px 0 4px;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	@media (prefers-reduced-motion: reduce) {
		.more-panel {
			animation: none;
		}
	}
</style>
