<script lang="ts">
	// 「更多」：从控制条右上方弹出的一张卡，一行一项。不常用的都收在这里：
	// 麦克风 / 说话人 / 课件（只在真上课时）、字号、底色、全屏、侧栏。
	import MicMenu from '#lib/ui/MicMenu.svelte';
	import Btn from './Btn.svelte';
	import DockPanel from './DockPanel.svelte';
	import { SCALES, type CaptionPrefs } from './prefs.svelte.ts';
	import type { SlideDrop } from './slides.svelte.ts';

	type Props = {
		course: string;
		prefs: CaptionPrefs;
		/** 真上课且已连上：才有麦克风 / 说话人 / 课件三行 */
		live: boolean;
		mic: string;
		onpickmic: (id: string) => Promise<boolean>;
		diarize: boolean;
		ontogglediarize: () => void;
		slides: SlideDrop;
		full: boolean;
		ontogglefull: () => void;
	};
	let { course, prefs, live, mic, onpickmic, diarize, ontogglediarize, slides, full, ontogglefull }: Props = $props();
	let slideInput = $state<HTMLInputElement>();
</script>

<DockPanel id="more-panel" label="更多设置" head={course} headTitle={course}>
	{#if live}
		<div class="mp-row">
			<span>麦克风</span>
			<MicMenu onpick={onpickmic} current={mic} compact={false} />
		</div>
		<div class="mp-row">
			<span>区分说话人<small>换人说话时标出 A / B。偶尔会多出几个词，平时建议关；切换时识别重连约 1 秒。</small></span>
			<Btn variant="pill" role="switch" aria-checked={diarize} onclick={ontogglediarize}>{diarize ? '开着' : '关着'}</Btn>
		</div>
		<div class="mp-row slides">
			<span>课件<small>{slides.note || '挑出里面的术语，这节翻译马上用上。也可以直接拖进这页。'}</small></span>
			<Btn variant="pill" disabled={slides.busy} onclick={() => slideInput?.click()}>{slides.busy ? '在读…' : '传课件'}</Btn>
			<input bind:this={slideInput} type="file" accept=".pdf,.pptx,.docx" multiple hidden onchange={slides.pick} />
		</div>
	{/if}
	<div class="mp-row">
		<span>字号</span>
		<span class="group">
			<Btn variant="tool" onclick={() => prefs.setScale(prefs.scaleIdx - 1)} disabled={prefs.scaleIdx === 0} aria-label="字小一点" title="字小一点（−）">
				<span class="a sm">A</span>
			</Btn>
			<Btn
				variant="tool"
				onclick={() => prefs.setScale(prefs.scaleIdx + 1)}
				disabled={prefs.scaleIdx === SCALES.length - 1}
				aria-label="字大一点"
				title="字大一点（+）"
			>
				<span class="a">A</span>
			</Btn>
		</span>
	</div>
	<div class="mp-row">
		<span>字幕底色</span>
		<Btn variant="pill" onclick={() => prefs.setTheme(prefs.theme === 'dark' ? 'light' : 'dark')}>{prefs.theme === 'dark' ? '深色' : '亮色'}</Btn>
	</div>
	<div class="mp-row">
		<span>全屏<small>快捷键 F</small></span>
		<Btn variant="pill" role="switch" aria-checked={full} onclick={ontogglefull}>{full ? '开着' : '关着'}</Btn>
	</div>
	<div class="mp-row rail-row">
		<span>侧栏<small>实时总结和没听懂</small></span>
		<Btn variant="pill" role="switch" aria-checked={prefs.rail} onclick={() => prefs.toggleRail()}>{prefs.rail ? '开着' : '关着'}</Btn>
	</div>
</DockPanel>

<style>
	.mp-row {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 16px;
		min-height: 48px;
		padding: 6px 0;
		border-top: 1px solid var(--glass-line);
		color: var(--on-glass);
	}
	.mp-row > span:first-child {
		display: grid;
		gap: 3px;
	}
	.mp-row small {
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		line-height: 1.5;
	}
	/* 「更多」里的换麦克风：按钮缩到一行高，菜单靠右往上开（默认靠左会伸出面板） */
	.mp-row :global(.mic .soft) {
		height: 32px;
		font-size: var(--fs-xs);
	}
	.mp-row :global(.mic:has(.soft) .menu) {
		left: auto;
		right: 0;
	}
	.group {
		display: flex;
	}
	.a {
		font: 600 var(--fs-m) / 1 var(--cl-font);
	}
	.a.sm {
		font-size: var(--fs-xs);
	}
	/* 窄屏没有侧栏，这一行也藏 */
	@media (max-width: 860px) {
		.rail-row {
			display: none;
		}
	}
</style>
