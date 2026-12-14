<script lang="ts" module>
	import * as storage from '#lib/store/local.ts';
	import { todayIso } from '#lib/time.ts';
	// 圣诞开场动画（网页版）：和桌面同一份页面（`xmas/page/`，build 前 sync-xmas.mjs 拷进 static/xmas/），
	// 门面上每天第一次打开自动播一遍、**每人最多自动播 2 次**（Owen 2026-12-02）。SiteHeader 的 🎄 重播 2026-12-14 下线（Owen）。
	// ⏸ 2026-12-14 整个下线但留着代码（Owen：明年还能用）。重新上线 = 改 XMAS_FIRST / XMAS_LAST 到明年，
	//    在 routes/+layout.svelte 挂回 `<XmasIntro />`、routes/+page.svelte 开场那段（verdict 判完后）调回 `autoXmas()`。
	// 窗口与次数同桌面 `xmas/__init__.py`。
	// 每年 12-01 到 12-14 自动播（Owen 2026-12-14 定；之前是 2026-11-30 到 12-10 只此一年）。只比月-日，年年生效
	export const XMAS_FIRST = '12-01';
	export const XMAS_LAST = '12-14';
	const KEY = 'cl.xmas.played'; // 自动播过的日子，逗号分隔（旧版只存一个日期 = 一次）
	const AUTO_MAX = 2;

	/** 今天该不该自动播：窗口内、今天没播过、总共不到 AUTO_MAX 次、没开「减少动态效果」。判了就记下（宁可少播，不反复弹，同桌面）。 */
	function shouldAuto(): boolean {
		const d = todayIso();
		const md = d.slice(5);
		if (md < XMAS_FIRST || md > XMAS_LAST) return false;
		if (matchMedia('(prefers-reduced-motion: reduce)').matches) return false;
		// 「每人最多 2 次」按年算：只数今年的日子（旧版只存一个日期，也是 YYYY-MM-DD，同样按年筛）
		const days = (storage.get(KEY) ?? '').split(',').filter((x) => x.startsWith(d.slice(0, 4)));
		if (days.includes(d) || days.length >= AUTO_MAX) return false;
		return storage.set(KEY, [...days, d].join(',')); // 存不了就不自动播，免得每次刷新都弹
	}

	let open = $state(false);
	export function autoXmas(): void {
		if (shouldAuto()) open = true;
	}
	export const xmas = {
		get open() {
			return open;
		},
		close() {
			open = false;
		}
	};
</script>

<script lang="ts">
	// 叠在页面最上面：底下一层毛玻璃（桌面版是系统 NSVisualEffectView，这里用 backdrop-filter），中间 iframe 透明画布，
	// 最上一层透明接点击。页面发 start / fadeout / end（postMessage）→ 毛玻璃淡入 / 淡出 / 整层拿掉。
	// 点任意处或按 Esc = 跳到退场（同桌面）。20 s 兜底拿掉（正常 11.6 s 播完）。
	let frame = $state<HTMLIFrameElement | null>(null);
	let shown = $state(false);

	$effect(() => {
		if (!xmas.open) return;
		shown = false;
		const onMsg = (e: MessageEvent) => {
			if (e.origin !== location.origin || e.source !== frame?.contentWindow) return;
			const m = (e.data as { clXmas?: string } | null)?.clXmas;
			if (m === 'start') shown = true;
			else if (m === 'fadeout') shown = false;
			else if (m === 'end') xmas.close();
		};
		const onKey = (e: KeyboardEvent) => {
			if (e.key === 'Escape') skip();
		};
		addEventListener('message', onMsg);
		addEventListener('keydown', onKey);
		const dog = setTimeout(() => xmas.close(), 20_000);
		return () => {
			removeEventListener('message', onMsg);
			removeEventListener('keydown', onKey);
			clearTimeout(dog);
		};
	});

	function skip() {
		try {
			(frame?.contentWindow as (Window & { clSkip?: () => void }) | null)?.clSkip?.();
		} catch {
			xmas.close();
		}
	}
</script>

{#if xmas.open}
	<div class="xmas" role="presentation">
		<div class="frost" class:on={shown}></div>
		<iframe bind:this={frame} src="/xmas/index.html?app=1" title="圣诞开场动画" tabindex="-1"></iframe>
		<button type="button" class="catch" aria-label="跳过圣诞动画" onclick={skip}></button>
	</div>
{/if}

<style>
	.xmas {
		position: fixed;
		inset: 0;
		z-index: 100;
	}
	.frost {
		position: absolute;
		inset: 0;
		opacity: 0;
		/* ⚠️ 先写 -webkit- 再写不带前缀的：构建的 CSS 压缩把这两条当同一属性、只留后写的那条；
		   反过来写会只剩 -webkit-，Chrome / Edge 没有虚化（12-01 实测） */
		-webkit-backdrop-filter: blur(48px) saturate(1.25) brightness(0.55);
		backdrop-filter: blur(48px) saturate(1.25) brightness(0.55);
		background: oklch(0.18 0.03 265 / 0.35);
		transition: opacity 1s var(--ease);
	}
	/* 系统「降低透明度」：不虚化底下的页面，换成一层几乎实心的深底，动画照放 */
	@media (prefers-reduced-transparency: reduce) {
		.frost {
			-webkit-backdrop-filter: none;
			backdrop-filter: none;
			background: oklch(0.14 0.02 265 / 0.94);
		}
	}
	.frost.on {
		opacity: 1;
	}
	iframe {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
		border: 0;
		background: transparent;
		color-scheme: normal;
	}
	.catch {
		position: absolute;
		inset: 0;
		border: 0;
		padding: 0;
		background: transparent;
		cursor: pointer;
	}
	/* 整屏透明按钮：键盘聚焦时沿屏幕内缘画一圈，告诉人回车能关 */
	.catch:focus-visible {
		outline: 2px solid rgb(255 255 255 / 0.5);
		outline-offset: -6px;
	}
</style>
