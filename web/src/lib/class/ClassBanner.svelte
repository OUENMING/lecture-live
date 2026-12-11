<script lang="ts">
	// 字幕已经在出、状态出了岔子：不清屏，只在字幕上方挂一条。一次只挂一条，按下面的先后：
	// 还在上课吗（离开回来）> 自动下课倒计时 / 额度 > 开不了小窗的那句 > 小窗没开成 > 麦克风 / 接回 >
	// 连接状态（没声音 / 重连 / 额度用完）> 云端没译出、可开本机翻译。
	import type { LiveSession } from '#lib/session/live.svelte.ts';
	import Btn from './Btn.svelte';
	import type { Mode } from './prefs.svelte.ts';

	type Props = {
		backAsk: { awayS: number; leftS: number } | null;
		onbackanswer: (stay: boolean) => void;
		autoNote: string;
		leaveNote: string;
		ondismissleave: () => void;
		pipFail: string;
		micNote: string;
		/** 真上课的会话（示例回放没有） */
		sess: LiveSession | null;
		/** 今天的网页额度是不是已经用完 */
		quotaOut: () => boolean;
		/** 用户说过「不用」本机翻译 / 现在只看英文：不提本机翻译 */
		mtQuiet: boolean;
		/** 「不用 / 先看英文」：这节课不再试 */
		ondeclinemt: () => void;
		/** 「知道了」：只收起提示 */
		onmtok: () => void;
	};
	let { backAsk, onbackanswer, autoNote, leaveNote, ondismissleave, pipFail, micNote, sess, quotaOut, mtQuiet, ondeclinemt, onmtok }: Props = $props();
	const away = (s: number) => (s >= 60 ? `${Math.round(s / 60)} 分钟` : `${s} 秒`);
</script>

{#if backAsk}
	<!-- ⭐ 2026-11-26：离开 ≥90 s 回来先问一声(合盖大概率是下课了);60 s 不答自动下课 -->
	<div class="banner backask" role="alertdialog" aria-label="还在上课吗">
		<span>刚才离开了 {away(backAsk.awayS)} —— 还在上课吗?{#if leaveNote}<small class="leave">{leaveNote}</small>{/if}</span>
		<span class="backask-buttons">
			<Btn variant="soft" onclick={() => onbackanswer(true)}>还在上,继续</Btn>
			<Btn variant="end" onclick={() => onbackanswer(false)}>下课了</Btn>
		</span>
	</div>
{:else if autoNote}
	<p class="banner" role="status">{autoNote}</p>
{:else if leaveNote}
	<p class="banner leave-banner" role="status">
		<span>{leaveNote}</span>
		<Btn variant="soft" onclick={ondismissleave}>知道了</Btn>
	</p>
{:else if pipFail}
	<p class="banner" role="status">{pipFail}</p>
{:else if micNote}
	<p class="banner" role="status">{micNote}</p>
{:else if sess && sess.status !== 'listening' && sess.status !== 'starting' && sess.status !== 'ended' && !(sess.status === 'paused' && !sess.message)}
	<p class="banner" role="status">
		{#if (sess.status === 'reconnecting' || sess.status === 'error') && quotaOut()}
			今天的网页额度用完了，识别已经停了。已经出来的字幕都存着，可以直接下课。
		{:else}
			{sess.status === 'silent' ? '6 秒没听到声音，检查一下麦克风' : sess.status === 'reconnecting' ? '网断了，正在自动重连（字幕恢复后接着出，不用重开课）' : sess.message}
		{/if}
	</p>
{:else if sess && !mtQuiet && (sess.mtState === 'offer' || sess.mtState === 'downloading' || sess.mtState === 'failed')}
	<!-- 云端翻译放弃了几句：浏览器自带的本机翻译能顶上，但语言包第一次下载必须由用户点（Translator API 的规矩） -->
	<p class="banner mt-banner" role="status">
		{#if sess.mtState === 'downloading'}
			<span>正在下载本机翻译（第一次要等十来秒）…</span>
			<span class="mt-buttons">
				<Btn variant="soft" onclick={ondeclinemt}>先看英文</Btn>
			</span>
		{:else if sess.mtState === 'failed'}
			<span>本机翻译这次没装上，没译出来的几句先看英文。</span>
			<span class="mt-buttons">
				<Btn variant="soft" onclick={onmtok}>知道了</Btn>
			</span>
		{:else}
			<span>云端翻译暂时连不上，有几句只有英文。可以先用浏览器自带的本机翻译顶上：第一次要下载约 80 MB，译得没那么准。</span>
			<span class="mt-buttons">
				<Btn variant="soft" onclick={ondeclinemt}>不用</Btn>
				<Btn variant="end" onclick={() => void sess.enableMt()}>用本机翻译</Btn>
			</span>
		{/if}
	</p>
{/if}

<style>
	.banner {
		position: absolute;
		left: 50%;
		top: 76px;
		z-index: 1;
		transform: translateX(-50%);
		margin: 0;
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 7px 16px 7px 12px;
		border-radius: var(--radius-pill);
		/* 和控制条同一块实底：横幅压在字幕上面，半透明的底会让后面的字透出来跟提示叠在一起（12-10 真开课截图） */
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 5%);
		box-shadow:
			inset 0 0 0 1px var(--glass-line),
			var(--dock-shadow);
		color: var(--on-glass);
		font-size: var(--fs-s);
		font-weight: 600;
		max-width: min(90vw, 640px);
	}
	.banner.backask {
		display: flex;
		gap: 1rem;
		align-items: center;
		justify-content: space-between;
		max-width: 46rem;
	}
	.banner.backask .backask-buttons {
		display: flex;
		gap: 0.5rem;
	}
	/* 开不了小窗的浏览器回来时那一句：并进「还在上课吗」时是第二行小字；单独出现时是一张能读完的卡 */
	.banner .leave {
		display: block;
		margin-top: 4px;
		font-size: var(--fs-xs);
		font-weight: 400;
		color: var(--on-glass-2);
	}
	.banner.leave-banner {
		width: max-content;
		max-width: min(36rem, calc(100vw - 32px));
		padding: 10px 10px 10px 16px;
		border-radius: var(--radius, 16px);
		font-weight: 400;
		line-height: 1.6;
	}
	.banner.leave-banner :global(.soft) {
		flex: none;
	}
	.banner.mt-banner {
		display: flex;
		gap: 1rem;
		align-items: center;
		max-width: min(44rem, calc(100vw - 32px));
		padding: 10px 10px 10px 16px;
		border-radius: var(--radius, 16px);
		font-weight: 400;
		line-height: 1.6;
	}
	.banner.mt-banner .mt-buttons {
		display: flex;
		flex: none;
		gap: 0.5rem;
	}
</style>
