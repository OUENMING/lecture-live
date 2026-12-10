<script lang="ts">
	// 网页版更新卡：**弹窗**（Owen 2026-12-02），长相照桌面开课面板那张 whatsnew 毛玻璃小卡（whatsnew.py）：
	// 深色玻璃、标题 + 日期、每版一个小标题、每条前一个中性标签（新增 / 改进 / 修复 同一个色）、按钮靠右。
	// 只挂在门面（上课页不弹，别打断课）；用过网页的人每版看一次，一次最多摊开 3 版。数据与判据在 lib/whatsnew.ts。
	// 用原生 <dialog> showModal：焦点关在卡里、Esc 原生能关、背后的表单点不到（旧版放在表单上方，会把按钮往下推）。
	// 点「知道了」/ Esc / 点卡外 都算看过。
	// 单条可带「去看看 →」（links，12-10 owen-60）：先关弹窗、记已看，再跳页；点了记一条 wn_click。
	import { onDestroy, onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { pendingReleases, markSeen, splitTag, linkOf, type LinkRoute, type WebRelease } from '#lib/whatsnew.ts';
	import { pageTracker } from '#lib/telemetry/page-track.ts';

	let rels = $state.raw<WebRelease[]>([]);
	let dlg: HTMLDialogElement | undefined;

	onMount(() => {
		rels = pendingReleases();
	});

	// 挂上就以模态打开（attachment：元素进 DOM 时跑一次）
	function open(el: HTMLDialogElement) {
		dlg = el;
		if (!el.open) el.showModal();
		// showModal 会把焦点给第一个能聚焦的元素 —— 有了「去看看」链接后那就成了链接（还带焦点框）；焦点留在「知道了」
		el.querySelector<HTMLButtonElement>('footer button')?.focus();
		return () => {
			dlg = undefined;
		};
	}

	function close() {
		if (rels[0]) markSeen(rels[0].ver);
		rels = [];
		dlg?.close();
	}
	const tel = pageTracker();
	onDestroy(() => tel.stop());
	function go(e: MouseEvent, ver: string, href: LinkRoute) {
		e.preventDefault();
		tel.track('wn_click', { ver, href, where: 'popup' });
		close();
		void goto(href);
	}
	// 点在卡外（::backdrop 也算 dialog 自己）才关；卡里的点击不关
	function onBackdrop(e: MouseEvent) {
		if (e.target === dlg) close();
	}
</script>

{#if rels.length}
	<dialog
		{@attach open}
		class="wn"
		data-cap="dark"
		aria-labelledby="wn-title"
		oncancel={(e) => {
			e.preventDefault();
			close();
		}}
		onclick={onBackdrop}
	>
		<div class="card">
			<header>
				<h2 id="wn-title">网页版更新了</h2>
				<p class="sub">上次打开之后改了这些</p>
			</header>
			<div class="body">
				{#each rels as rel (rel.ver)}
					<section>
						<h3><span class="v">{rel.ver}</span><time datetime={rel.day}>{rel.date}</time></h3>
						<ul>
							{#each rel.lines as line, i (line)}
								{@const l = splitTag(line)}
								{@const href = linkOf(rel, i)}
								<li class:greet={!l.tag}>
									{#if l.tag}<span class="chip">{l.tag}</span>{/if}
									<span>{l.text}{#if href}<a class="go" {href} onclick={(e) => go(e, rel.ver, href)}>去看看 →</a>{/if}</span>
								</li>
							{/each}
						</ul>
					</section>
				{/each}
			</div>
			<footer>
				<button type="button" onclick={close}>知道了</button>
			</footer>
		</div>
	</dialog>
{/if}

<style>
	.wn {
		width: min(460px, calc(100vw - 32px));
		max-height: calc(100vh - 64px);
		margin: auto; /* 全站 reset 把 dialog 的 margin 清成 0 了，不写就贴在左上角 */
		padding: 0;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius);
		/* 纸面上弹深色卡：玻璃再实一点（0.82 在浅底上发灰、底下的大标题会透上来） */
		background: color-mix(in oklch, var(--glass-ground) 95%, transparent);
		-webkit-backdrop-filter: var(--glass-blur);
		backdrop-filter: var(--glass-blur);
		box-shadow: var(--glass-shadow);
		color: var(--on-glass);
		font-family: var(--cl-font);
		overflow: hidden;
	}
	.wn[open] {
		animation: rise var(--move) var(--ease) both;
	}
	.wn::backdrop {
		background: oklch(0.2 0.01 60 / 0.18);
	}
	@keyframes rise {
		from {
			opacity: 0;
			transform: translateY(6px) scale(0.985);
		}
	}
	.card {
		display: flex;
		flex-direction: column;
		max-height: calc(100vh - 66px);
		padding: 20px;
	}
	header {
		margin-bottom: 14px;
	}
	h2 {
		margin: 0;
		font: 600 var(--fs-m) / var(--lh-tight) var(--cl-font);
		letter-spacing: 0.02em;
	}
	.sub {
		margin: 6px 0 0;
		font-size: var(--fs-xs);
		color: var(--on-glass-3);
	}
	/* 一下跳好几版时在里面滚（桌面 BODY_MAX_H = 300） */
	.body {
		display: grid;
		gap: 20px;
		max-height: 300px;
		overflow-y: auto;
		overscroll-behavior: contain;
	}
	h3 {
		display: flex;
		gap: 8px;
		align-items: baseline;
		margin: 0 0 8px;
		font: 600 var(--fs-xs) / 1.2 var(--cl-font);
		color: var(--on-glass-2);
		font-variant-numeric: tabular-nums;
		letter-spacing: 0.04em;
	}
	ul {
		display: grid;
		gap: 7px;
		margin: 0;
		padding: 0;
		list-style: none;
	}
	li {
		display: grid;
		grid-template-columns: 40px 1fr;
		align-items: baseline;
		gap: 10px;
		font-size: var(--fs-s);
		line-height: 1.5;
		color: var(--on-glass);
	}
	li.greet {
		grid-template-columns: 1fr;
	}
	h3 .v {
		color: var(--on-glass);
	}
	/* 中性标签：三种同一个色（桌面 CHIP_BG_A 0.10 / CHIP_FG_A 0.72），同宽，文字左边对齐成一条线 */
	.chip {
		display: inline-grid;
		place-items: center;
		height: 18px;
		border-radius: var(--radius-xs);
		background: var(--glass-hover);
		color: var(--on-glass-2);
		font: 600 var(--fs-xs) / 1 var(--cl-font);
		transform: translateY(-1px);
	}
	/* 跟在这条后面的小链接：比正文退一级，悬停回到正文色；不加下划线免得整卡花 */
	.go {
		margin-left: 8px;
		font-size: var(--fs-xs);
		font-weight: 600;
		color: var(--on-glass-2);
		text-decoration: none;
		white-space: nowrap;
		border-radius: var(--radius-xs);
		transition: color var(--fast) var(--ease);
	}
	.go:hover {
		color: var(--on-glass);
	}
	.go:focus-visible {
		outline: 1.5px solid var(--on-glass-3);
		outline-offset: 2px;
	}
	footer {
		display: flex;
		justify-content: flex-end;
		margin-top: 18px;
	}
	button {
		height: 30px;
		padding: 0 16px;
		border: 0;
		border-radius: var(--radius-s);
		background: var(--on-glass);
		color: var(--glass-ground);
		font: 600 var(--fs-s) / 1 var(--cl-font);
		cursor: pointer;
		transition: opacity var(--fast) var(--ease);
	}
	button:hover {
		opacity: 0.88;
	}
	button:focus-visible {
		outline: 1.5px solid var(--on-glass-3);
		outline-offset: 2px;
	}
	@media (prefers-reduced-motion: reduce) {
		.wn[open] {
			animation: none;
		}
	}
</style>
