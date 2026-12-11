<script lang="ts">
	// 正在长的那句话：已经显示过的部分不动，新冒出来的字从模糊里浮出来。
	// 识别回改 / 草稿译文重译（前面的词变了）：只让变了的那几个词淡入，前后不变的词不动、不闪
	// （分段规则见 lib/ui/grow.ts；2026-12-09 照桌面 text_diff 改，原来是从改动处往后整段重新模糊）。
	import { growRuns } from './grow.ts';

	// quiet：挂上那一刻已经显示的字不再浮出（草稿行原地变成定稿行时，字是从上一个元素接过来的，不该再闪一遍）
	let { text, quiet = false }: { text: string; quiet?: boolean } = $props();

	// svelte-ignore state_referenced_locally -- 只取挂上时的初值
	let prev = quiet ? text : '';
	const runs = $derived.by(() => {
		const r = growRuns(prev, text);
		prev = text;
		return r;
	});
</script>

{#each runs as run, i (i)}{#if run.kind === 'same'}{run.text}{:else if run.kind === 'new'}{#key text.length}<span
				class="new">{run.text}</span
			>{/key}{:else}{#key text}<span class="changed">{run.text}</span>{/key}{/if}{/each}

<style>
	.new {
		animation: grow var(--move) var(--ease) both;
	}
	@keyframes grow {
		from {
			opacity: 0;
			filter: blur(4px);
		}
	}
	/* 改字只淡、不模糊：模糊会让整个词的亮度先塌再起，比直接换还扎眼（桌面同口径：α 0→1，0.2 s） */
	.changed {
		animation: swap var(--move) var(--ease) both;
	}
	@keyframes swap {
		from {
			opacity: 0;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.new,
		.changed {
			animation: none;
		}
	}
</style>
