<script lang="ts">
	// 正在长的那句话：已经显示过的部分不动，新冒出来的字从模糊里浮出来。
	// 识别回改 / 草稿译文重译（前面的词变了）：只让变了的那几个词淡入，前后不变的词不动、不闪
	// （分段规则见 lib/ui/grow.ts；2026-12-09 照桌面 text_diff 改，原来是从改动处往后整段重新模糊）。
	import { growRuns, isRewrite } from './grow.ts';

	// from：挂上那一刻屏上已经是这段字（草稿行原地变成定稿行，字是从草稿接过来的）——
	// 只让和它不同的词淡入，相同的不再浮一遍
	let { text, from = '' }: { text: string; from?: string } = $props();

	// svelte-ignore state_referenced_locally -- 只取挂上时的初值
	let prev = from;
	const view = $derived.by(() => {
		// 前导空白跟新句对齐（草稿 " Why is it hard" → 定稿 "Why is it hard?"：只多了个问号，不是整句变）。
		// 两边前导相同（流式追加）时 old 就是 prev 原样，不动 —— 连尾巴空白也别碰，碰了逐帧量出过整列错位一行
		const lead = (s: string) => s.length - s.trimStart().length;
		const old = lead(prev) === lead(text) ? prev : text.slice(0, lead(text)) + prev.trimStart();
		const runs = growRuns(old, text);
		prev = text;
		return { runs, old, rewrite: isRewrite(old, text, runs) };
	});
</script>

{#if view.rewrite}{#key text}<span class="out" aria-hidden="true">{view.old}</span><span class="in">{text}</span>{/key}{:else}{#each view.runs as run, i (i)}{#if run.kind === 'same'}{run.text}{:else if run.kind === 'new'}{#key text.length}<span
				class="new">{run.text}</span
			>{/key}{:else}{#key text}<span class="changed">{run.text}</span>{/key}{/if}{/each}{/if}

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
	/* 整句重写：旧句在原位快速虚掉（不占高度，行高跟新句走），新句稍晚一点从虚里浮出。
	   两段只叠 50 ms、叠的时候都很淡 —— 等量交叉淡变在中间那一刻两句字叠成一团（12-11 截图），
	   先出后进又像「清空再打字」。定位参照外层 <p>（Stream 里给了 position: relative） */
	.out {
		position: absolute;
		inset: 0 0 auto 0;
		pointer-events: none;
		animation: out 140ms cubic-bezier(0.4, 0, 1, 1) both;
	}
	.in {
		animation: morph-in 220ms var(--ease) 90ms both;
	}
	@keyframes out {
		to {
			opacity: 0;
			filter: blur(3px);
		}
	}
	@keyframes morph-in {
		from {
			opacity: 0;
			filter: blur(3px);
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.out {
			display: none;
		}
		.in,
		.new,
		.changed {
			animation: none;
		}
	}
</style>
