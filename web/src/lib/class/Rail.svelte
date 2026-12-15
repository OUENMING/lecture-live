<script module lang="ts">
	export type RailTab = 'sum' | 'marks';
</script>

<script lang="ts">
	// 侧栏：这节课的「实时总结 / 没听懂」两页 + 快捷键。工具条隐去时它只变淡，不消失。
	// 实时总结的数据由上课页轮询好传进来；这里只管显示、新章进来时跟到底（往上翻着看就不拽）。
	import ChapterList from '#lib/ui/ChapterList.svelte';
	import type { SummaryChapter } from '#lib/api/index.ts';
	import type { SessionRef } from '#lib/record/ref.ts';
	import type { CapRow } from '#lib/demo/player.svelte.ts';
	import RecapCard from './RecapCard.svelte';
	import Segmented, { type SegItem } from '#lib/ui/Segmented.svelte';
	import type { Recap } from './recap.svelte.ts';

	type Props = {
		tab: RailTab;
		/** 课前回顾：字幕出来以后才在这里给一个折叠的 */
		recap: Recap;
		showRecap: boolean;
		/** 示例回放没有实时总结 */
		sumOn: boolean;
		chapters: SummaryChapter[];
		sumError: string;
		sumLoaded: boolean;
		/** 「刚刚更新 / 3 分钟前更新」 */
		sumAge: string;
		marks: CapRow[];
		/** 某句是开课后几分几秒（mm:ss） */
		markTime: (id: number) => string;
		/** 章节里的句号 → mm:ss；这页没见过的句子 = null */
		rowTime: (seq: number) => string | null;
		canJump: (seq: number) => boolean;
		onjump: (id: number) => void;
		/** 服务端句号 → 本页行号（接回的课差一个 seq_base；章节、要点用服务端句号，rowTime / canJump / onjump 吃本页行号） */
		toRow: (seq: number) => number;
		/** 要点的出处 → 屏上那一行；原话核不上 / 不在屏上 = null */
		locate: (ref: SessionRef) => number | null;
		onunmark: (row: CapRow) => void;
		/** 同步出岔子时的一句（正常 = 空，不占地方） */
		syncTrouble: string;
		pipSupported: boolean;
	};
	let {
		tab = $bindable(),
		recap,
		showRecap,
		sumOn,
		chapters,
		sumError,
		sumLoaded,
		sumAge,
		marks,
		markTime,
		rowTime,
		canJump,
		onjump,
		toRow,
		locate,
		onunmark,
		syncTrouble,
		pipSupported
	}: Props = $props();

	const tabItems: SegItem<RailTab>[] = [
		{ value: 'sum', id: 'tab-sum', controls: 'rail-sum' },
		{ value: 'marks', id: 'tab-marks', controls: 'rail-marks' }
	];

	// 新的一章进来：用户本来就停在底部就跟到底，往上翻着看就不拽他
	let sumBox = $state<HTMLElement>();
	let sumPinned = true;
	const onSumScroll = () => {
		if (sumBox) sumPinned = sumBox.scrollHeight - sumBox.scrollTop - sumBox.clientHeight < 40;
	};
	$effect(() => {
		void chapters.length;
		void chapters.at(-1)?.summary;
		if (sumBox && sumPinned) queueMicrotask(() => sumBox?.scrollTo({ top: sumBox.scrollHeight, behavior: 'smooth' }));
	});
</script>

<aside class="rail" aria-label="这节课">
	<Segmented role="tablist" label="侧栏内容" items={tabItems} value={tab} onchange={(v) => (tab = v)}>
		{#snippet item(it)}
			{#if it.value === 'sum'}实时总结{#if chapters.length}<span class="n">{chapters.length}</span>{/if}
			{:else}没听懂{#if marks.length}<span class="n">{marks.length}</span>{/if}{/if}
		{/snippet}
	</Segmented>

	<div class="summary" id="rail-sum" role="tabpanel" aria-labelledby="tab-sum" hidden={tab !== 'sum'}>
		{#if showRecap}
			<details class="recap-mini">
				<summary>上节回顾{#if recap.view?.date}<span class="d">{recap.view.date}</span>{/if}</summary>
				<RecapCard {recap} big={false} />
			</details>
		{/if}
		{#if !sumOn}
			<p class="hint">示例回放没有实时总结。真上课时，这里每讲完一个话题就多一章：标题、这一章讲了什么、要点。</p>
		{:else if chapters.length === 0}
			<div class="sum-empty">
				<p class="lead">{sumError && sumLoaded ? '总结暂时取不到' : '讲一会儿就有第一章'}</p>
				<p class="hint">
					{sumError && sumLoaded ? '字幕不受影响，稍后自动再试。' : '服务器每 20 秒读一次这节课的字幕，话题一收口就把这一章写出来：标题、讲了什么、要点。'}
				</p>
			</div>
		{:else}
			<div class="sum-scroll" bind:this={sumBox} onscroll={onSumScroll}>
				<ChapterList
					{chapters}
					timeOf={(seq) => rowTime(toRow(seq))}
					onjump={(seq) => onjump(toRow(seq))}
					canJump={(seq) => canJump(toRow(seq))}
					onref={(ref) => {
						const id = locate(ref);
						if (id !== null) onjump(id);
					}}
					refOk={(ref) => locate(ref) !== null}
				/>
			</div>
			<p class="sum-foot" role="status">
				{sumError ? '这会儿连不上服务器，显示的是上一版' : sumAge}
			</p>
		{/if}
	</div>

	<div class="marks" id="rail-marks" role="tabpanel" aria-labelledby="tab-marks" hidden={tab !== 'marks'}>
		{#if marks.length === 0}
			<p class="hint">点一下哪句字幕，或按 <kbd>M</kbd> 标记最新一句。标记会列在这里，点它就跳回那句。</p>
		{:else}
			<ol>
				{#each marks as m (m.id)}
					<li>
						<button type="button" class="mark" onclick={() => onjump(m.id)}>
							<span class="t">{markTime(m.id)}</span>
							<span class="txt">{m.zh || m.en}</span>
						</button>
						<button type="button" class="x" onclick={() => onunmark(m)} aria-label="取消这个标记">
							<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" /></svg>
						</button>
					</li>
				{/each}
			</ol>
		{/if}
	</div>

	<!-- 同步正常就不占地方；只有出岔子（存不住 / 连不上 / 出错）才说，失败不许静默 -->
	{#if syncTrouble}
		<p class="saved" role="status">{syncTrouble}</p>
	{/if}

	<footer class="keys">
		<span><kbd>M</kbd> 标记</span>
		<span><kbd>F</kbd> 全屏</span>
		<span><kbd>S</kbd> 侧栏</span>
		{#if pipSupported}<span><kbd>P</kbd> 小窗</span>{/if}
		<span><kbd>+</kbd><kbd>−</kbd> 字号</span>
		<span>往上滚回看，<kbd>Esc</kbd> 回到最新</span>
	</footer>
</aside>

<style>
	button {
		font-family: inherit;
		color: inherit;
	}
	svg {
		width: 16px;
		height: 16px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.4;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
	.rail {
		--rail-bg: oklch(from var(--glass-ground) calc(l + 0.015) c h);
		--cl-sum-ground: var(--rail-bg);
		position: absolute;
		top: 0;
		right: 0;
		bottom: 0;
		width: var(--rail-w);
		box-sizing: border-box;
		display: flex;
		flex-direction: column;
		gap: 28px;
		padding: 32px 22px 22px;
		border-left: 1px solid var(--glass-line);
		background: var(--rail-bg);
		font-size: var(--fs-s);
		transition: opacity var(--move) var(--ease);
		animation: rail-in var(--move) var(--ease) both;
	}
	@keyframes rail-in {
		from {
			opacity: 0;
			transform: translateX(16px);
		}
	}
	:global(.idle) .rail {
		opacity: 0.8;
	}
	/* 上下两页：实时总结 / 没听懂，同工具条那种滑块分段（控件在 lib/ui/Segmented） */
	.rail > :global(.seg) {
		flex: none;
		margin-bottom: -12px;
		--seg-line: var(--glass-line);
		--seg-thumb: var(--glass-hover);
		--seg-fg: var(--on-glass-2);
		--seg-fg-on: var(--on-glass);
		--seg-h: 28px;
		--seg-px: 10px;
		--seg-fs: var(--fs-xs);
		--seg-weight: 500;
		--seg-lh: 1;
	}
	.n {
		min-width: 16px;
		padding: 0 4px;
		border-radius: var(--radius-pill);
		background: var(--glass-raise);
		font-size: 11px;
		line-height: 16px;
		font-variant-numeric: tabular-nums;
	}
	.summary,
	.marks {
		flex: 1;
		min-height: 0;
		display: flex;
		flex-direction: column;
	}
	.summary[hidden],
	.marks[hidden] {
		display: none;
	}
	.recap-mini {
		flex: none;
		margin: 0 0 12px;
		padding: 0 0 12px;
		border-bottom: 1px solid var(--glass-line);
		font-size: var(--fs-s);
	}
	.recap-mini summary {
		color: var(--on-glass-2);
		cursor: pointer;
	}
	.recap-mini summary .d {
		margin-left: 10px;
		color: var(--on-glass-3);
		font-size: var(--fs-xs);
		font-weight: 400;
		font-variant-numeric: tabular-nums;
	}
	.sum-scroll {
		flex: 1;
		min-height: 0;
		margin: 0 -8px;
		padding: 4px 8px 0;
		overflow-y: auto;
		overscroll-behavior: contain;
		scrollbar-width: thin;
		scrollbar-color: var(--glass-raise) transparent;
		/* 上下缘淡出，长列表不像被刀切 */
		mask-image: linear-gradient(to bottom, transparent, #000 10px, #000 calc(100% - 18px), transparent);
	}
	.sum-empty .lead {
		margin: 0 0 6px;
		font-size: var(--fs-m);
		font-weight: 600;
		color: var(--on-glass);
	}
	.sum-foot {
		flex: none;
		margin: 8px 0 0;
		font-size: var(--fs-xs);
		color: var(--on-glass-3);
		font-variant-numeric: tabular-nums;
	}
	.hint {
		margin: 0;
		line-height: 1.7;
		color: var(--on-glass-3);
	}
	.marks ol {
		margin: 0 -8px;
		padding: 0;
		list-style: none;
		overflow-y: auto;
		scrollbar-width: thin;
	}
	.marks li {
		position: relative;
		display: flex;
		align-items: flex-start;
		animation: rail-in var(--move) var(--ease) both;
	}
	.mark {
		flex: 1;
		min-width: 0;
		display: grid;
		grid-template-columns: auto 1fr;
		gap: 10px;
		padding: 8px;
		border: 0;
		border-radius: var(--radius-s);
		background: none;
		text-align: left;
		cursor: pointer;
		transition: background-color var(--fast) var(--ease);
	}
	.mark:hover {
		background: var(--glass-hover);
	}
	.mark .t {
		color: var(--on-glass-3);
		font-variant-numeric: tabular-nums;
	}
	.mark .txt {
		line-height: 1.55;
		display: -webkit-box;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		-webkit-box-orient: vertical;
		overflow: hidden;
	}
	.x {
		flex: none;
		width: 28px;
		height: 28px;
		margin-top: 4px;
		display: grid;
		place-items: center;
		padding: 0;
		border: 0;
		border-radius: var(--radius-s);
		background: none;
		color: var(--on-glass-3);
		opacity: 0;
		cursor: pointer;
		transition: opacity var(--fast) var(--ease);
	}
	.marks li:hover .x,
	.x:focus-visible {
		opacity: 1;
	}
	.x:hover {
		background: var(--glass-hover);
		color: var(--on-glass);
	}
	.saved {
		flex: none;
		margin: -12px 0 0;
		font-size: var(--fs-xs);
		line-height: 1.6;
		font-weight: 600;
		color: var(--on-glass-2);
	}
	kbd {
		display: inline-block;
		min-width: 1.6em;
		padding: 1px 5px;
		border-radius: var(--radius-xs);
		box-shadow: inset 0 0 0 1px var(--glass-line);
		font: 500 var(--fs-xs) / 1.5 var(--cl-font);
		text-align: center;
		color: var(--on-glass-2);
	}
	.keys {
		display: flex;
		flex-wrap: wrap;
		gap: 8px 14px;
		font-size: var(--fs-xs);
		color: var(--on-glass-3);
	}
	.keys kbd + kbd {
		margin-left: 3px;
	}
	@media (max-width: 860px) {
		.rail {
			display: none;
		}
	}
</style>
