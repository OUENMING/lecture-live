<script lang="ts">
	// 团子本体：Aora 引擎原版 mochi、纯色（Owen 12-17）。首页、以后的上课小球、加载 / 空状态都用这一个。
	// - 引擎懒加载（./engine.ts）：首屏先占住位置、不等它；到了淡入
	// - 点一下有互动（Owen 12-17：首页点团子是逗它，不是换色）：按下先缩一点表示收到，松开换脸 + 蹦 / 转，
	//   单戳轮着来、连戳越来越兴奋、戳狠了转晕（规则是纯函数 mascot.ts pokeReaction）
	// - 眼睛跟鼠标（followTarget）、悬停眼睛放大（emphasis）、发呆偶尔自己蹦一下（antics）
	// - 省电：引擎每帧重画 SVG，一直动着实测 Edge 整机多吃三四成单核 CPU（12-17，120 Hz 屏）；所以没人理它时歇着（停在当前帧），
	//   鼠标在它附近动 / 悬停 / 聚焦 / 刚戳过 / 刚进页面时醒着，另外每 20–40 秒自己醒 3 秒（眨眼、喘气、偶尔蹦），看着还是活的
	// - 页面隐藏 / 滚出视口引擎自己停（autoPause）；系统「减少动态效果」时只画一帧，换表情也只重画一帧
	// - 同屏只放一只会动的（调用方负责）
	import { untrack } from 'svelte';
	import { prefersReducedMotion } from 'svelte/motion';
	import type { HTMLButtonAttributes } from 'svelte/elements';
	import type { CharacterController } from './engine.ts';
	import { mascotColor } from './color.svelte.ts';
	import { STREAK_MS, pokeReaction, type MascotFace, type Poke } from './mascot.ts';

	interface Props extends Omit<HTMLButtonAttributes, 'onclick'> {
		face: MascotFace;
		/** 按钮的 aria-label 和 title */
		label: string;
		/** CSS 长度，宽高相同 */
		size?: string;
	}
	let { face, label, size = '56px', ...rest }: Props = $props();

	const WAKE_MS = { enter: 6000, move: 2500, poke: 2000, nap: 3000 } as const;

	let host = $state<HTMLElement>();
	let ch = $state<CharacterController | null>(null);
	let hover = $state(false);
	let focused = $state(false);
	let poke = $state<Poke | null>(null);
	let wakeUntil = $state(0);
	let now = $state(0);
	const shown = $derived(poke?.face ?? face);
	const still = $derived(prefersReducedMotion.current);
	const awake = $derived(!still && (hover || focused || poke !== null || now < wakeUntil));

	// 挂一次引擎；离开页面时拆掉（只认挂载那一刻的脸，之后的换脸走下面的 update）
	$effect(() => {
		const el = host;
		if (!el) return;
		let gone = false;
		let made: CharacterController | null = null;
		void import('./engine.ts').then((e) => {
			if (gone) return;
			for (const [k, v] of Object.entries(e.getInkVars(mascotColor))) el.style.setProperty(k, v);
			made = e.createCharacter(el, untrack(() => ({ shape: 'mochi', state: shown, autoPause: true, antics: true, reducedMotion: still, seed: 'desk' })));
			ch = made;
			wake(WAKE_MS.enter);
		});
		return () => {
			gone = true;
			made?.destroy();
			ch = null;
		};
	});

	$effect(() => {
		if (!ch) return;
		ch.update({ state: shown, emphasis: hover, reducedMotion: still });
		if (still) ch.settle(); // 停着的团子不会自己重画：换了表情要落定一帧
	});

	// 歇 / 醒：用 paused（宿主自己的暂停），跟引擎 autoPause 的「看不见就停」互不干扰
	$effect(() => {
		ch?.update({ paused: !awake });
	});

	// 醒到 until 为止；到点 now 追上来，awake 自然变 false
	let wakeTimer: ReturnType<typeof setTimeout> | undefined;
	function wake(ms: number) {
		const t = performance.now();
		now = t;
		if (t + ms <= wakeUntil) return;
		wakeUntil = t + ms;
		clearTimeout(wakeTimer);
		wakeTimer = setTimeout(() => (now = performance.now()), ms + 20);
	}

	// 每 20–40 秒自己醒一会儿
	$effect(() => {
		if (!ch || still) return;
		let t: ReturnType<typeof setTimeout>;
		const nap = () => {
			t = setTimeout(() => {
				wake(WAKE_MS.nap);
				nap();
			}, 20000 + Math.random() * 20000);
		};
		nap();
		return () => clearTimeout(t);
	});

	// 眼睛跟鼠标：鼠标在团子附近（中心 NEAR 倍身高以内）动才醒、才跟；在右栏 / 顶栏动不理它（醒着一直重画最费电），
	// 一帧最多处理一次
	const NEAR = 3.5;
	$effect(() => {
		const c = ch;
		const el = host;
		if (!c || !el || still) return;
		let raf = 0;
		let at = { x: 0, y: 0 };
		const move = (e: PointerEvent) => {
			at = { x: e.clientX, y: e.clientY };
			raf ||= requestAnimationFrame(() => {
				raf = 0;
				const r = el.getBoundingClientRect();
				if (Math.hypot(at.x - (r.left + r.width / 2), at.y - (r.top + r.height / 2)) > NEAR * r.height) return;
				wake(WAKE_MS.move);
				c.update({ followTarget: at });
			});
		};
		addEventListener('pointermove', move, { passive: true });
		return () => {
			removeEventListener('pointermove', move);
			cancelAnimationFrame(raf);
		};
	});

	let total = 0;
	let streak = 0;
	let lastPoke = 0;
	let pokeTimer: ReturnType<typeof setTimeout> | undefined;
	function onpoke() {
		const t = performance.now();
		streak = t - lastPoke <= STREAK_MS ? streak + 1 : 1;
		lastPoke = t;
		total += 1;
		const p = pokeReaction(total, streak);
		poke = p;
		wake(p.ms + WAKE_MS.poke);
		if (!still && ch) {
			ch.update({ paused: false }); // 歇着时先醒过来，动作才演得出来
			if (p.move === 'bounce') ch.bounce(p.amount);
			else if (p.move === 'spin') ch.spin(p.amount);
		}
		clearTimeout(pokeTimer);
		pokeTimer = setTimeout(() => (poke = null), p.ms);
	}
	$effect(() => () => {
		clearTimeout(pokeTimer);
		clearTimeout(wakeTimer);
	});
</script>

<button
	{...rest}
	type="button"
	class="mascot"
	style:--size={size}
	aria-label={label}
	title={label}
	onclick={onpoke}
	onpointerenter={() => (hover = true)}
	onpointerleave={() => (hover = false)}
	onfocus={() => (focused = true)}
	onblur={() => (focused = false)}
>
	<span class="body" class:ready={ch} bind:this={host} aria-hidden="true"></span>
</button>

<style>
	.mascot {
		flex: none;
		display: grid;
		width: var(--size);
		height: var(--size);
		padding: 0;
		border: 0;
		border-radius: 50%;
		background: none;
		cursor: pointer;
		-webkit-tap-highlight-color: transparent;
	}
	.mascot:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 2px;
	}
	/* 引擎到之前先占住位置（不推动问候语），到了淡入；按下缩一点 = 收到了 */
	.body {
		width: 100%;
		height: 100%;
		opacity: 0;
		transition:
			opacity var(--move) var(--ease),
			transform var(--fast) var(--ease);
	}
	.body.ready {
		opacity: 1;
	}
	.mascot:active .body {
		transform: scale(0.93);
	}
	.body :global(svg) {
		display: block;
		width: 100%;
		height: 100%;
		overflow: visible;
	}
	@media (prefers-reduced-motion: reduce) {
		.body {
			transition: none;
		}
		.mascot:active .body {
			transform: none;
		}
	}
</style>
