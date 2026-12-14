<script lang="ts">
	let { current = '' }: { current?: '' | 'about' | 'library' | 'duties' } = $props();
</script>

<header class="top">
	<a class="mark" href="/" aria-label="ClassLive 开课页">
		<!-- LiveMark：字幕行收成菠萝轮廓 + 光标点（同 app 图标 assets/icon，2026-11-20）。深色页上只画白色的行，不带底板 -->
		<svg class="livemark" viewBox="0 0 424 426" aria-hidden="true"
			><rect x="110" y="0" width="204" height="46" rx="23" /><rect x="32" y="76" width="360" height="46" rx="23" /><rect
				x="0"
				y="152"
				width="424"
				height="46"
				rx="23"
			/><rect x="0" y="228" width="424" height="46" rx="23" /><rect x="32" y="304" width="360" height="46" rx="23" /><rect
				x="110"
				y="380"
				width="90"
				height="46"
				rx="23"
			/><circle cx="261" cy="403" r="27" /></svg
		>
		<span>ClassLive</span>
	</a>
	<nav>
		<a href="/library" aria-current={current === 'library' ? 'page' : undefined}>笔记库</a>
		<a href="/duties" aria-current={current === 'duties' ? 'page' : undefined}>一些事儿</a>
		<a href="/about" class="about" aria-current={current === 'about' ? 'page' : undefined}>功能介绍</a>
		<a href="/about#mac" class="mac">Mac 版</a>
		<!-- BLDdoc（双语读课件）：同源 /doc/，是另一个应用，整页跳（data-sveltekit-reload）；两边都开了跨页过渡，顶栏 site-header 原地不动 -->
		<a href="/doc/" class="doc" data-sveltekit-reload>BLDdoc</a>
		<span class="links">
			<a class="icon" href="https://bldcam.page" target="_blank" rel="noopener" aria-label="菠萝丁的摄影集" title="菠萝丁的摄影集">
				<svg viewBox="0 0 24 24" aria-hidden="true"
					><path d="M4 8.5A1.5 1.5 0 0 1 5.5 7h2.2l1.4-2h5.8l1.4 2h2.2A1.5 1.5 0 0 1 20 8.5v9A1.5 1.5 0 0 1 18.5 19h-13A1.5 1.5 0 0 1 4 17.5z" /><circle
						cx="12"
						cy="13"
						r="3.4"
					/></svg
				>
			</a>
			<a class="icon" href="https://github.com/OUENMING" target="_blank" rel="noopener" aria-label="GitHub" title="GitHub">
				<!-- GitHub 官方 mark（Octicons mark-github） -->
				<svg viewBox="0 0 16 16" aria-hidden="true" class="solid"
					><path
						d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z"
					/></svg
				>
			</a>
		</span>
	</nav>
</header>

<style>
	.top {
		view-transition-name: site-header; /* 换页时顶栏原地不动，只有下面的内容换（layout.css）；里面三块各有名字，见下 */
		display: flex;
		align-items: center;
		justify-content: space-between;
		min-height: 72px;
		box-sizing: border-box;
		padding: 0 clamp(16px, 4vw, 56px);
		font-family: var(--cl-font);
	}
	.mark {
		display: inline-flex;
		align-items: center;
		gap: 9px;
		color: var(--ink);
		text-decoration: none;
		font-weight: 500;
		font-size: var(--fs-m);
		letter-spacing: -0.01em;
	}
	/* 去 BLDdoc（/doc/，同源另一个应用、同一套顶栏）时：菠萝标、导航原地不动，只有字标 ClassLive ↔ BLDdoc 原地交叉淡（layout.css）。
	   名字和 BLDdoc 那边的顶栏一一对上，改名两边一起改 */
	.livemark {
		view-transition-name: site-mark;
		width: 18px;
		height: 18px;
		fill: currentColor;
	}
	.mark span {
		view-transition-name: site-word;
	}
	nav {
		view-transition-name: site-nav;
		display: flex;
		align-items: center;
		gap: clamp(20px, 2.4vw, 36px);
	}
	/* 作者的两个外链：只用黑白图标，和导航文字之间一根细竖线隔开 */
	.links {
		display: flex;
		align-items: center;
		gap: 4px;
		padding-left: 14px;
		border-left: 1px solid var(--rule);
	}
	.icon {
		width: 30px;
		height: 30px;
		display: grid;
		place-items: center;
		border-radius: var(--radius-xs);
	}
	.icon:hover {
		background: var(--paper-2);
	}
	.icon svg {
		width: 20px;
		height: 20px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.4;
		stroke-linejoin: round;
	}
	.icon svg.solid {
		width: 17px;
		height: 17px;
		fill: currentColor;
		stroke: none;
	}
	nav a {
		white-space: nowrap;
		color: var(--ink-2);
		text-decoration: none;
		font-size: var(--fs-m);
		transition: color var(--fast) var(--ease);
	}
	nav a:hover,
	nav a[aria-current='page'] {
		color: var(--ink);
	}
	nav a:focus-visible,
	.mark:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 4px;
		border-radius: var(--radius-xs);
	}
	/* 窄屏让出「Mac 桌面版」，「笔记库」是回到字幕的唯一入口，不能藏 */
	@media (max-width: 520px) {
		nav {
			gap: 16px;
		}
		nav > a[href='/about#mac'] {
			display: none;
		}
		/* 窄屏只留回到字幕的入口和说明，作者的外链让出去 */
		.links {
			display: none;
		}
	}
	/* 加了 BLDdoc 入口后 390 宽一行放不下：最窄时让出「功能介绍」（新访客才看，回访的人用不到；Owen 2026-12-14 定），品牌名保住 */
	@media (max-width: 400px) {
		nav > a.about {
			display: none;
		}
	}
	/* 再窄（320 及以下，折叠屏外屏 280）：三个导航 + 字标放不下，字标让出去、只留菠萝标（还是回首页的入口） */
	@media (max-width: 330px) {
		.mark span {
			display: none;
		}
	}
</style>
