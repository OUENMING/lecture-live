<script lang="ts">
	// 点「下课」先确认一下（防手滑），代替原来的「再点一次下课」。
	// 2026-12-17（Owen 定 P2a）：不再问要不要笔记 —— 下课只收尾，笔记在课后页点「生成笔记」才生成。
	// 自动下课（人不在 / 合盖）不弹这张卡。Esc / 点卡外 / 「继续上课」= 不下课。
	// 外观同首页更新弹窗（WhatsNew.svelte）：毛玻璃深色卡，主题跟上课页。
	import { untrack } from 'svelte';
	import { trapTab } from './focus-trap.ts';
	let {
		classS,
		theme = 'dark',
		onend,
		oncancel
	}: {
		/** 整节课上了多少秒（接回的课算上之前那页） */
		classS: number;
		theme?: 'dark' | 'light';
		onend: () => void;
		oncancel: () => void;
	} = $props();

	// 弹出那一刻的时长，之后计时还在走也不跳
	const minutes = untrack(() => Math.max(1, Math.round(classS / 60)));

	let dlg: HTMLDialogElement | undefined;
	function open(el: HTMLDialogElement) {
		dlg = el;
		if (!el.open) el.showModal();
		// 焦点给「下课」（showModal 会聚到第一个可聚焦的，那是「继续上课」）
		el.querySelector<HTMLButtonElement>('[data-default]')?.focus();
		return () => {
			dlg = undefined;
		};
	}
	function end() {
		dlg?.close();
		onend();
	}
	function cancel() {
		dlg?.close();
		oncancel();
	}
</script>

<dialog
	{@attach open}
	class="ed"
	data-cap={theme}
	aria-labelledby="ed-title"
	aria-describedby="ed-desc"
	onkeydown={(e) => dlg && trapTab(dlg, e)}
	oncancel={(e) => {
		e.preventDefault();
		cancel();
	}}
	onclick={(e) => {
		if (e.target === dlg) cancel();
	}}
>
	<div class="card">
		<h2 id="ed-title">下课吗？</h2>
		<p id="ed-desc">这节课 {minutes} 分钟，字幕都存好了。要笔记的话，下课后在课后页点「生成笔记」。</p>
		<footer>
			<button type="button" class="ghost" onclick={cancel}>继续上课</button>
			<button type="button" class="fill" data-default onclick={end}>下课</button>
		</footer>
	</div>
</dialog>

<style>
	.ed {
		width: min(440px, calc(100vw - 32px));
		margin: auto; /* 全站 reset 把 dialog 的 margin 清成 0 了 */
		padding: 0;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius);
		background: color-mix(in oklch, var(--glass-ground) 95%, transparent);
		-webkit-backdrop-filter: var(--glass-blur);
		backdrop-filter: var(--glass-blur);
		box-shadow: var(--glass-shadow);
		color: var(--on-glass);
		font-family: var(--cl-font);
	}
	.ed[open] {
		animation: rise var(--move) var(--ease) both;
	}
	.ed::backdrop {
		background: oklch(0.12 0.01 60 / 0.45);
	}
	@keyframes rise {
		from {
			opacity: 0;
			transform: translateY(6px) scale(0.985);
		}
	}
	.card {
		padding: 22px 22px 18px;
	}
	h2 {
		margin: 0;
		font: 600 var(--fs-m) / var(--lh-tight) var(--cl-font);
		letter-spacing: 0.02em;
		text-wrap: balance;
	}
	p {
		margin: 10px 0 0;
		font-size: var(--fs-s);
		line-height: 1.6;
		color: var(--on-glass-2);
	}
	footer {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		margin-top: 22px;
	}
	button {
		height: 32px;
		padding: 0 16px;
		border-radius: var(--radius-s);
		font: 600 var(--fs-s) / 1 var(--cl-font);
		cursor: pointer;
		transition:
			opacity var(--fast) var(--ease),
			background-color var(--fast) var(--ease);
	}
	.fill {
		border: 0;
		background: var(--on-glass);
		color: var(--glass-ground);
	}
	.fill:hover {
		opacity: 0.88;
	}
	.ghost {
		padding: 0 4px;
		border: 0;
		background: transparent;
		color: var(--on-glass-3);
		font-weight: 500;
	}
	.ghost:hover {
		color: var(--on-glass);
	}
	button:focus-visible {
		outline: 1.5px solid var(--on-glass-2);
		outline-offset: 2px;
	}
	@media (prefers-reduced-motion: reduce) {
		.ed[open] {
			animation: none;
		}
	}
</style>
