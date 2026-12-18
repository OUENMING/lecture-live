<script lang="ts">
	// S12「演示一遍」按钮：走的时候变成「停」。图标 16px / 描边 1.4（DESIGN「图标」）。
	let { playing, onclick }: { playing: boolean; onclick: () => void } = $props();
</script>

<button type="button" class="play" aria-pressed={playing} {onclick}>
	<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
		{#if playing}<path d="M5.5 4v8M10.5 4v8" />{:else}<path d="M5 3.5v9l7.5-4.5z" />{/if}
	</svg>
	{playing ? '停' : '演示一遍'}
</button>

<style>
	.play {
		justify-self: start;
		display: inline-flex;
		align-items: center;
		gap: 6px;
		font: inherit;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
		background: none;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		padding: 3px 12px 3px 9px;
		cursor: pointer;
		transition:
			color var(--fast) var(--ease),
			background-color var(--fast) var(--ease);
	}
	.play:hover {
		color: var(--on-glass);
		background: var(--glass-hover);
	}
	.play:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 2px;
	}
	svg {
		fill: none;
		stroke: currentColor;
		stroke-width: 1.4;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
</style>
