<script lang="ts">
	// 麦克风电平条：只跟真实声音动（DESIGN.md「签名」）。没有麦克风（示例回放）就平躺着，不假装在听。
	// level 是 lib/audio 的 RMS（0..1，100 ms 一帧），按分贝映射：-54 dB 以下算没声音，-12 dB 顶满。
	let { level = null }: { level?: number | null } = $props();

	const WEIGHT = [0.55, 0.85, 1, 0.7, 0.45];
	const v = $derived.by(() => {
		if (level == null || level <= 0) return 0;
		const db = 20 * Math.log10(level);
		return Math.max(0, Math.min(1, (db + 54) / 42));
	});
</script>

<span class="bars" class:off={level == null} aria-hidden="true">
	{#each WEIGHT as w, i (i)}
		<!-- 没麦克风：静止的轮廓（像个图标，不跳）；有麦克风：按真实电平 -->
		<i style:--h={level == null ? w * 0.7 : Math.max(0.28, Math.min(1, v * w * 1.15))}></i>
	{/each}
</span>

<style>
	.bars {
		display: inline-flex;
		align-items: flex-end;
		gap: 2px;
		height: 16px;
	}
	i {
		width: 3px;
		height: 100%;
		border-radius: 1px;
		background: currentColor;
		transform: scaleY(var(--h));
		transform-origin: bottom;
		transition: transform 100ms linear;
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
