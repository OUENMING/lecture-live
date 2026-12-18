<script lang="ts">
	// 「更多」：从控制条右上方弹出的一张卡，一行一项。不常用的都收在这里：
	// 麦克风 / 说话人 / 课件（只在真上课时）、字号、底色、全屏、侧栏。
	import MicMenu from '#lib/ui/MicMenu.svelte';
	import Btn from './Btn.svelte';
	import DockPanel from './DockPanel.svelte';
	import { SCALES, type CaptionPrefs } from './prefs.svelte.ts';
	import Segmented from '#lib/ui/Segmented.svelte';
	import { PEEK_MODES } from '#lib/companion/orb.ts';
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
			<MicMenu onpick={onpickmic} current={mic} />
		</div>
		<div class="mp-row">
			<span id="mp-diarize">区分说话人<small>换人时标出 A / B。不总准，平时建议关</small></span>
			<Btn variant="switch" aria-checked={diarize} aria-labelledby="mp-diarize" onclick={ontogglediarize} />
		</div>
		<div class="mp-row slides">
			<span>课件<small>{slides.note || '挑出里面的术语，这节翻译马上用上。也可以直接拖进这页。'}</small></span>
			<Btn
				variant="tool"
				disabled={slides.busy}
				onclick={() => slideInput?.click()}
				aria-label={slides.busy ? '正在读课件' : '传课件'}
				title={slides.busy ? '正在读课件…' : '传课件（PDF / PPTX / DOCX）'}
			>
				<svg viewBox="0 0 16 16" aria-hidden="true" class={['ic', { busy: slides.busy }]}><path d="M8 10.5V2.5M4.8 5.7 8 2.5l3.2 3.2M2.5 10v2.2c0 .7.6 1.3 1.3 1.3h8.4c.7 0 1.3-.6 1.3-1.3V10" /></svg>
			</Btn>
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
		<Btn
			variant="tool"
			onclick={() => prefs.setTheme(prefs.theme === 'dark' ? 'light' : 'dark')}
			aria-label={prefs.theme === 'dark' ? '现在是深色，换成亮色' : '现在是亮色，换成深色'}
			title={prefs.theme === 'dark' ? '深色（点一下换亮色）' : '亮色（点一下换深色）'}
		>
			{#if prefs.theme === 'dark'}
				<svg viewBox="0 0 16 16" aria-hidden="true" class="ic"><path d="M13.2 9.6A5.5 5.5 0 0 1 6.4 2.8a5.5 5.5 0 1 0 6.8 6.8Z" /></svg>
			{:else}
				<svg viewBox="0 0 16 16" aria-hidden="true" class="ic"
					><circle cx="8" cy="8" r="2.8" /><path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" /></svg
				>
			{/if}
		</Btn>
	</div>
	<div class="mp-row">
		<span id="mp-full">全屏<small>快捷键 F</small></span>
		<Btn variant="switch" aria-checked={full} aria-labelledby="mp-full" onclick={ontogglefull} />
	</div>
	<div class="mp-row">
		<span id="mp-peek">团子冒泡<small>一章讲完时团子冒一行</small></span>
		<Segmented
			role="radiogroup"
			label="团子冒泡"
			items={PEEK_MODES.map((m) => ({ value: m.id, label: m.label }))}
			value={prefs.peek}
			onchange={(v) => prefs.setPeek(v)}
		/>
	</div>
	<div class="mp-row rail-row">
		<span id="mp-rail">侧栏<small>实时总结和没听懂</small></span>
		<Btn variant="switch" aria-checked={prefs.rail} aria-labelledby="mp-rail" onclick={() => prefs.toggleRail()} />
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
	/* 「更多」里的换麦克风：菜单靠右往上开（默认靠左会伸出面板） */
	.mp-row :global(.mic .menu) {
		left: auto;
		right: 0;
	}
	.group {
		display: flex;
	}
	/* 图标钮和开关同宽（44）：图标中心对齐开关中心，右边一列是一条竖线 */
	.mp-row :global(.tool) {
		min-width: 44px;
	}
	/* 与仓库里其余图标同一套：16 px、描边 1.4（MicMenu / Rail / PipCaptions） */
	.ic {
		width: 16px;
		height: 16px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.4;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
	.ic.busy {
		animation: mp-pulse 1.2s var(--ease) infinite alternate;
	}
	@keyframes mp-pulse {
		to {
			opacity: 0.35;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.ic.busy {
			animation: none;
		}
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
