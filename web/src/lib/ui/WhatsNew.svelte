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
		// showModal 会把焦点给第一个能聚焦的元素（「去看看」链接，一打开就带焦点框）。焦点放在卡片本身：
		// 不亮任何框，Tab 一下就到第一个链接 / 「知道了」，Esc 照样关
		el.focus();
		return () => {
			dlg = undefined;
		};
	}

	function close() {
		if (rels[0]) markSeen(rels[0].ver);
		// 不清空 rels：关掉的 <dialog> 留在 DOM 里（display:none，不占地方），退场动效才放得完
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
		tabindex="-1"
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
				<!-- 标题左边一颗四角星，同桌面卡的 SF Symbol `sparkles`（几何图形，按 16 格画） -->
				<svg class="spark" viewBox="0 0 16 16" aria-hidden="true"
					><path d="M8 1.5Q8.6 7.4 14.5 8Q8.6 8.6 8 14.5Q7.4 8.6 1.5 8Q7.4 7.4 8 1.5Z" /><path
						class="s2"
						d="M13 1Q13.2 2.8 15 3Q13.2 3.2 13 5Q12.8 3.2 11 3Q12.8 2.8 13 1Z"
					/></svg
				>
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
									<!-- unslop-anything-ignore clickable-div：点击在 <a> 上，检测器把外面的 span 算成了点击对象 -->
									<span>{l.text}{#if href}<a class="go" {href} onclick={(e) => go(e, rel.ver, href)}
											>去看看<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 6h7M6.5 3l3 3-3 3" /></svg></a
										>{/if}</span>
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
	/* 照桌面 whatsnew.py 的尺子：宽 460、内边距 20、圆角 16、版本间距 20、条目间距 7、标签 34×18 圆角 4。
	   底子是桌面 HUD 毛玻璃的网页版：深色半透明 + 背后模糊（压在首页滚动字幕上，字糊成光，不跟卡里的字抢）；
	   高度只靠阴影 + 顶边一道内高光，不再画一圈边框。字重按全站规矩只用 400 / 500 / 700。 */
	/* 深色界面里「浮起来」靠三样（2026 调研：Linear 的 luminance stacking、Sean Geng《Elevation in dark mode》）：
	   面比底亮一档；顶边一道 1px 内高光 + 一圈 4% 内发丝线 + 一圈 1px 外暗边，把面的边界画出来；
	   环境阴影几层叠、偏移和模糊逐层翻倍、spread 取负，免得糊成一团黑晕。
	   底子是桌面 HUD 毛玻璃的网页版：半透明 + 背后模糊，压在首页滚动字幕上，字糊成光，不跟卡里的字抢 */
	.wn {
		width: min(460px, calc(100vw - 32px));
		max-height: calc(100vh - 64px);
		margin: auto; /* 全站 reset 把 dialog 的 margin 清成 0 了，不写就贴在左上角 */
		padding: 0;
		border: 0;
		border-radius: var(--radius);
		background: rgb(28 29 33 / 0.78);
		-webkit-backdrop-filter: blur(32px) saturate(140%);
		backdrop-filter: blur(32px) saturate(140%);
		box-shadow:
			inset 0 1px 0 rgb(255 255 255 / 0.09),
			inset 0 0 0 1px rgb(255 255 255 / 0.05),
			0 0 0 1px rgb(0 0 0 / 0.5),
			0 1px 1px -0.5px rgb(0 0 0 / 0.2),
			0 3px 3px -1.5px rgb(0 0 0 / 0.2),
			0 6px 6px -3px rgb(0 0 0 / 0.2),
			0 12px 12px -6px rgb(0 0 0 / 0.2),
			0 24px 24px -12px rgb(0 0 0 / 0.2),
			0 48px 48px -24px rgb(0 0 0 / 0.25);
		color: var(--t1);
		font-family: var(--cl-font);
		overflow: hidden;
		outline: none; /* unslop-anything-ignore focus-removed：焦点停在卡片本身时不画框（见 open()）；卡里的链接和按钮各有焦点框 */
	}
	/* 不支持背后模糊 / 用户要减少透明：换成实底，字照样清楚 */
	@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
		.wn {
			background: #1c1d21;
		}
	}
	/* 进出场用 transition 而不是 keyframes：中途关掉能从当前位置倒回去，不会跳回起点。
	   进场 200ms 从略小略低处落定；退场 150ms 更快（走的东西别抢注意力）。都是 ease-out、不回弹。
	   display / overlay 要跟着过渡（allow-discrete），否则一 close() 就瞬间消失、退场看不见 */
	.wn,
	.wn::backdrop {
		opacity: 0;
		transition-property: opacity, transform, display, overlay;
		transition-duration: 150ms;
		transition-timing-function: var(--ease);
		transition-behavior: allow-discrete;
	}
	.wn {
		transform: translateY(4px) scale(0.98);
	}
	.wn[open],
	.wn[open]::backdrop {
		opacity: 1;
		transition-duration: var(--move);
	}
	.wn[open] {
		transform: none;
	}
	@starting-style {
		.wn[open],
		.wn[open]::backdrop {
			opacity: 0;
		}
		.wn[open] {
			transform: translateY(6px) scale(0.98);
		}
	}
	/* 背后压暗再微微糊开：卡浮起来，首页的字退到后面 */
	.wn::backdrop {
		background: rgb(6 6 8 / 0.5);
		-webkit-backdrop-filter: blur(4px);
		backdrop-filter: blur(4px);
	}
	/* 系统「降低透明度」：卡和背后都不虚化（放在基础规则后面才盖得住） */
	@media (prefers-reduced-transparency: reduce) {
		.wn {
			background: #1c1d21;
			backdrop-filter: none;
			-webkit-backdrop-filter: none;
		}
		.wn::backdrop {
			backdrop-filter: none;
			-webkit-backdrop-filter: none;
			background: rgb(6 6 8 / 0.7);
		}
	}
	/* 增强对比度：实心底 + 一圈看得清的边，阴影只留一层 */
	@media (prefers-contrast: more) {
		.wn {
			background: #1c1d21;
			backdrop-filter: none;
			-webkit-backdrop-filter: none;
			box-shadow:
				inset 0 0 0 1px var(--line-2),
				0 24px 48px rgb(0 0 0 / 0.5);
		}
		.wn::backdrop {
			backdrop-filter: none;
			-webkit-backdrop-filter: none;
			background: rgb(6 6 8 / 0.7);
		}
	}
	.card {
		display: flex;
		flex-direction: column;
		max-height: calc(100vh - 66px);
		padding: 20px;
	}
	header {
		display: grid;
		grid-template-columns: auto 1fr;
		column-gap: 8px;
		align-items: center;
		margin-bottom: 16px;
	}
	.spark {
		width: 17px;
		height: 17px;
		fill: var(--t1);
	}
	.spark .s2 {
		opacity: 0.6;
	}
	h2 {
		margin: 0;
		font: 500 var(--fs-l) / var(--lh-tight) var(--cl-font);
		letter-spacing: 0.01em;
	}
	.sub {
		grid-column: 1 / -1;
		margin: 6px 0 0;
		font-size: var(--fs-xs);
		color: var(--t3);
	}
	/* 一下跳好几版时在里面滚（桌面 BODY_MAX_H = 300），底边渐隐提示下面还有 */
	.body {
		display: grid;
		gap: 20px;
		max-height: 300px;
		overflow-y: auto;
		overscroll-behavior: contain;
		scrollbar-width: thin;
		scrollbar-color: var(--line-2) transparent;
		/* 底边渐隐只在真能滚时出现：渐隐高度挂在这块自己的滚动进度上（滚到底归零）；
		   不能滚 = 时间轴不生效 = 用基础值 0，最后一行不被吃掉。不支持滚动时间轴的浏览器就没有渐隐 */
		--fade: 0px;
		/* 渐隐按缓动曲线多放几个色标：直线渐变的上沿会看出一道边 */
		-webkit-mask-image: linear-gradient(to bottom, #000 calc(100% - var(--fade)), rgb(0 0 0 / 0.74) calc(100% - var(--fade) * 0.7), rgb(0 0 0 / 0.42) calc(100% - var(--fade) * 0.45), rgb(0 0 0 / 0.16) calc(100% - var(--fade) * 0.2), transparent);
		mask-image: linear-gradient(to bottom, #000 calc(100% - var(--fade)), rgb(0 0 0 / 0.74) calc(100% - var(--fade) * 0.7), rgb(0 0 0 / 0.42) calc(100% - var(--fade) * 0.45), rgb(0 0 0 / 0.16) calc(100% - var(--fade) * 0.2), transparent);
		animation: unfade linear both;
		animation-timeline: scroll(self);
	}
	@property --fade {
		syntax: '<length>';
		inherits: false;
		initial-value: 0px;
	}
	@keyframes unfade {
		from {
			--fade: 28px;
		}
		to {
			--fade: 0px;
		}
	}
	h3 {
		display: flex;
		gap: 8px;
		align-items: baseline;
		margin: 0 0 10px;
		font: 500 var(--fs-s) / 1.2 var(--cl-font);
		font-variant-numeric: tabular-nums;
	}
	h3 .v {
		color: var(--t1);
	}
	h3 time {
		font-size: var(--fs-xs);
		font-weight: 400;
		color: var(--t3);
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
		grid-template-columns: 34px 1fr;
		align-items: baseline;
		gap: 10px;
		font-size: var(--fs-s);
		line-height: 1.55;
		color: rgb(237 237 235 / 0.9);
		text-wrap: pretty;
	}
	li.greet {
		grid-template-columns: 1fr;
	}
	/* 中性标签：三种同一个色、同宽（桌面 CHIP_BG_A 0.10 / CHIP_FG_A 0.72），文字左边对齐成一条线 */
	.chip {
		display: inline-grid;
		place-items: center;
		height: 18px;
		border-radius: 4px;
		background: rgb(255 255 255 / 0.1);
		color: rgb(255 255 255 / 0.72);
		font: 500 11px / 1 var(--cl-font);
		transform: translateY(-1px);
	}
	/* 跟在这条后面的小链接：比正文退一级，悬停回到正文色；箭头是画的，跟字一样粗 */
	.go {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		margin-left: 8px;
		font-size: var(--fs-xs);
		font-weight: 500;
		color: var(--t3);
		text-decoration: none;
		white-space: nowrap;
		border-radius: var(--radius-xs);
		transition: color var(--fast) var(--ease);
	}
	.go svg {
		width: 11px;
		height: 11px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.5;
		stroke-linecap: round;
		stroke-linejoin: round;
		transition: transform var(--fast) var(--ease);
	}
	.go:hover {
		color: var(--t1);
	}
	/* 箭头右移只给真有鼠标的设备（触屏上 hover 会卡在按下后的状态） */
	@media (hover: hover) and (pointer: fine) {
		.go:hover svg {
			transform: translateX(2px);
		}
	}
	.go:focus-visible {
		outline: 1.5px solid var(--t3);
		outline-offset: 2px;
	}
	footer {
		display: flex;
		justify-content: flex-end;
		margin-top: 20px;
	}
	/* 能点的是胶囊（全站规矩）；主按钮是这一屏唯一的实心亮块 */
	button {
		height: 32px;
		padding: 0 18px;
		border: 0;
		border-radius: var(--radius-pill);
		background: var(--t1);
		color: var(--bg);
		font: 500 var(--fs-s) / 1 var(--cl-font);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	button:hover {
		background: var(--press);
	}
	button:active {
		transform: scale(0.97);
	}
	button:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 2px;
	}
	@media (prefers-reduced-motion: reduce) {
		.wn,
		.wn[open] {
			transform: none;
		}
		.go:hover svg {
			transform: none;
		}
	}
</style>
