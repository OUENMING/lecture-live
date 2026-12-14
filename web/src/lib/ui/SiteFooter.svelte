<!--
	窄屏页脚（2026-12-14 Owen：「页脚留一个功能介绍入口」）。顶栏 ≤520px 让出「Mac 版」、≤400px 让出「功能介绍」，
	手机上就没有别的路去 /about —— 这两条挪到页面最底下一行小字。宽屏顶栏里都有，这里不显示（不重复）。
-->
<footer class="foot">
	<a href="/about">功能介绍</a>
	<span aria-hidden="true">·</span>
	<a href="/about#mac">Mac 版</a>
</footer>

<style>
	.foot {
		display: none;
	}
	@media (max-width: 520px) {
		.foot {
			display: flex;
			justify-content: center;
			align-items: center;
			gap: 10px;
			padding: 24px 16px calc(24px + env(safe-area-inset-bottom));
			font-family: var(--cl-font);
			font-size: var(--fs-s);
			color: var(--t3);
		}
	}
	a {
		color: var(--t2);
		text-decoration: none;
	}
	a:hover {
		color: var(--t1);
	}
	a:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 3px;
		border-radius: var(--radius-xs);
	}
</style>
