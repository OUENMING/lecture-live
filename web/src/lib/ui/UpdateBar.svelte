<script lang="ts">
	// 网页发了新版、这个页面还是旧的：顶部中间一条提示（SvelteKit 每分钟查 /_app/version.json，见 vite.config）。
	// 上课中刷新会接回同一节课（e2e-resume 钉着），所以上课页也提示，只是多说一句「字幕不丢」。
	// 不自动刷新：上课的人自己挑时机点；点 × 收起，这次打开不再出。
	import { updated, page } from '$app/state';

	let hidden = $state(false);
	const inClass = $derived(page.url.pathname.startsWith('/class'));
	// 上课页的离开确认（onbeforeunload）看这个标记放行：点「刷新」是有意的，再弹「确定离开？」只会吓人
	function reload() {
		(globalThis as { __clReload?: boolean }).__clReload = true;
		location.reload();
	}
</script>

{#if updated.current && !hidden}
	<div class="bar" role="status" data-cap="dark">
		<span>{inClass ? '网页有新版本。刷新一下就是新版，这节课会接着上，字幕不丢。' : '网页有新版本，刷新一下就是新版。'}</span>
		<button type="button" class="go" onclick={reload}>刷新</button>
		<button type="button" class="x" aria-label="先不刷新" onclick={() => (hidden = true)}>
			<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" /></svg>
		</button>
	</div>
{/if}

<style>
	.bar {
		position: fixed;
		top: 14px;
		left: 50%;
		transform: translateX(-50%);
		z-index: 90;
		display: flex;
		align-items: center;
		gap: 10px;
		max-width: calc(100vw - 24px);
		padding: 6px 6px 6px 14px;
		border-radius: var(--radius-s);
		background: var(--glass);
		-webkit-backdrop-filter: var(--glass-blur);
		backdrop-filter: var(--glass-blur);
		border: 1px solid var(--glass-line);
		box-shadow: var(--glass-shadow);
		color: var(--on-glass);
		font: 500 var(--fs-s) / 1.4 var(--cl-font);
		animation: drop var(--move) var(--ease) both;
	}
	@keyframes drop {
		from {
			opacity: 0;
			transform: translate(-50%, -6px);
		}
	}
	button {
		border: 0;
		cursor: pointer;
		color: var(--on-glass);
		font: 600 var(--fs-s) / 1 var(--cl-font);
		transition: background var(--fast) var(--ease);
	}
	.go {
		height: 28px;
		padding: 0 12px;
		border-radius: var(--radius-xs);
		background: var(--glass-raise);
	}
	.x {
		width: 28px;
		height: 28px;
		display: grid;
		place-items: center;
		border-radius: var(--radius-xs);
		background: none;
		color: var(--on-glass-2);
	}
	.go:hover,
	.x:hover {
		background: var(--glass-hover);
	}
	button:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
	}
	.x svg {
		width: 12px;
		height: 12px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.6;
		stroke-linecap: round;
	}
	@media (prefers-reduced-motion: reduce) {
		.bar {
			animation: none;
		}
	}
</style>
