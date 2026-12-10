<script lang="ts">
	import './layout.css';
	// 没有苹方的电脑（Windows 等）落到这里；按 unicode-range 只下用到的切片，Mac 不下载
	import '@fontsource-variable/noto-sans-sc';
	import { onNavigate } from '$app/navigation';
	import type { LayoutProps } from './$types';
	import XmasIntro from '#lib/ui/XmasIntro.svelte';
	import UpdateBar from '#lib/ui/UpdateBar.svelte';

	let { children }: LayoutProps = $props();

	// 门面 → 上课的原地过渡（View Transitions；Chrome / Edge 有，别的浏览器直接切）
	onNavigate((navigation) => {
		if (!document.startViewTransition) return;
		// 换页过渡本身就是入场：标一下，开课台等页面就不再各放一遍自己的入场（两层动效叠在一起会乱）
		document.documentElement.dataset.nav = '1';
		return new Promise((resolve) => {
			try {
				document.startViewTransition(async () => {
					resolve();
					await navigation.complete.catch(() => {});
				});
			} catch {
				resolve(); // 过渡起不来（已有一个在跑等）：直接切页，别让导航永远挂着（2026-12-02 审查）
			}
		});
	});
</script>

<svelte:head>
	<link rel="icon" href="/favicon.png" />
</svelte:head>

{@render children()}
<XmasIntro />
<UpdateBar />
