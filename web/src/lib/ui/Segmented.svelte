<script lang="ts" module>
	/** 一段。`id` / `controls` 只有 `role="tablist"` 时要：按钮的 id 和它管的那个 tabpanel 的 id */
	export interface SegItem<V extends string = string> {
		value: V;
		label?: string;
		id?: string;
		controls?: string;
	}
</script>

<script lang="ts" generics="V extends string">
	// 分段控件（滑块跟着选中那段走）：上课页的字幕模式、侧栏两页、课后页笔记/字幕共用这一份。
	// 管：角色（radiogroup → radio / tablist → tab）、只有选中那段可 Tab 进来、左右键循环换选中且焦点跟过去、滑块位置。
	// 不管：皮肤。调用方在自己的元素下用 `:global(.seg)` 设变量 ——
	//   --seg-line  外框和滑块的描边    --seg-thumb  滑块底色
	//   --seg-fg / --seg-fg-on  未选中 / 选中（也是悬停、焦点环）的字色
	//   --seg-h / --seg-px / --seg-gap / --seg-min-w  按钮高度、左右内距、内容间距、最小宽
	//   --seg-fs / --seg-weight / --seg-weight-on / --seg-lh  字号、字重、选中字重、行高（不设 = 跟外面）
	import type { Snippet } from 'svelte';

	interface Props {
		items: readonly SegItem<V>[];
		value: V;
		onchange: (v: V) => void;
		role: 'radiogroup' | 'tablist';
		/** 无障碍名（「显示哪种字幕」） */
		label: string;
		/** 每段里画什么；不给就画 `label` */
		item?: Snippet<[SegItem<V>]>;
	}
	let { items, value, onchange, role, label, item }: Props = $props();

	const tab = $derived(role === 'tablist');
	const at = $derived(Math.max(0, items.findIndex((it) => it.value === value)));

	function onkeydown(e: KeyboardEvent) {
		if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
		e.preventDefault();
		const n = items.length;
		const next = items[(at + (e.key === 'ArrowRight' ? 1 : n - 1)) % n].value;
		onchange(next);
		const box = e.currentTarget as HTMLElement;
		box.querySelector<HTMLElement>(`[data-value="${CSS.escape(next)}"]`)?.focus();
	}
</script>

<div class="seg" {role} aria-label={label} tabindex="-1" style:--n={items.length} style:--i={at} {onkeydown}>
	<span class="thumb" aria-hidden="true"></span>
	{#each items as it (it.value)}
		<button
			type="button"
			role={tab ? 'tab' : 'radio'}
			id={it.id}
			data-value={it.value}
			aria-controls={it.controls}
			aria-selected={tab ? it.value === value : undefined}
			aria-checked={tab ? undefined : it.value === value}
			tabindex={it.value === value ? 0 : -1}
			onclick={() => onchange(it.value)}
		>
			{#if item}{@render item(it)}{:else}{it.label}{/if}
		</button>
	{/each}
</div>

<style>
	.seg {
		position: relative;
		display: grid;
		grid-template-columns: repeat(var(--n), 1fr);
		padding: 3px;
		border-radius: var(--radius-pill);
		box-shadow: inset 0 0 0 1px var(--seg-line);
	}
	.thumb {
		position: absolute;
		top: 3px;
		bottom: 3px;
		left: 3px;
		width: calc((100% - 6px) / var(--n));
		border-radius: var(--radius-pill);
		background: var(--seg-thumb);
		box-shadow: inset 0 0 0 1px var(--seg-line);
		transform: translateX(calc(var(--i) * 100%));
		transition: transform var(--move) var(--ease);
	}
	button {
		position: relative;
		z-index: 1;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: var(--seg-gap, 6px);
		height: var(--seg-h);
		min-width: var(--seg-min-w, 0);
		padding: 0 var(--seg-px);
		border: 0;
		background: none;
		color: var(--seg-fg);
		font-size: var(--seg-fs);
		font-weight: var(--seg-weight);
		line-height: var(--seg-lh);
		cursor: pointer;
		transition: color var(--fast) var(--ease);
	}
	button[aria-checked='true'],
	button[aria-selected='true'] {
		color: var(--seg-fg-on);
		font-weight: var(--seg-weight-on, var(--seg-weight));
	}
	button:hover {
		color: var(--seg-fg-on);
	}
	button:focus-visible {
		outline: 2px solid var(--seg-fg-on);
		outline-offset: -2px;
		border-radius: var(--radius-pill);
	}
</style>
