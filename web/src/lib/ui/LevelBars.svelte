<script lang="ts">
	// 麦克风电平条：只跟真实声音动（DESIGN.md「签名」）。没有麦克风（示例回放）就平躺着，不假装在听。
	// 算法在 meter.ts（2026-12-11「A · 中线电平条」）：从中线上下长、每根吃这一帧里不同的 20 ms、
	// 参考电平跟着这节课的响度走、快升慢落。levels 是 lib/audio 的分段 RMS（100 ms 一帧切 5 段）。
	// 旧调用只给 level 时，5 根都用它（行为退回整排同步，但映射照新的）。
	import { createMeter, WEIGHT } from './meter';

	let { level = null, levels = null }: { level?: number | null; levels?: readonly number[] | null } = $props();

	const meter = createMeter();
	const hs = $derived.by(() => {
		if (level == null && levels == null) return meter.step(null);
		return meter.step(levels ?? WEIGHT.map(() => level ?? 0));
	});
</script>

<span class="bars" class:off={level == null && levels == null} aria-hidden="true">
	{#each hs as h, i (i)}
		<i style:--h={h}></i>
	{/each}
</span>

<style>
	.bars {
		display: inline-flex;
		align-items: center;
		gap: 2px;
		height: 18px;
	}
	i {
		width: 3px;
		height: 100%;
		border-radius: 3px;
		background: currentColor;
		transform: scaleY(var(--h));
		transform-origin: 50% 50%;
		transition: transform 160ms ease-out;
	}
	.off i {
		opacity: 0.45;
	}
	@media (prefers-reduced-motion: reduce) {
		i {
			transition: none;
		}
	}
</style>
