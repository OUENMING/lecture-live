<script lang="ts">
	// 上课页小球：团子（Mascot）+ 冒出来的一行（Peek）。规格 docs/PLAN-ai-companion-20261217.md §2 §3。
	// 三个开口点（§3）：章节讲完（这里比前后两次总结哪章刚闭合）、离开回来（这里听 visibilitychange）、下课（课后页 bind:this 调 say()）。
	// 三种走同一个 peekPolicy：间隔、忙不忙、没理几次都一起算。
	// 规则全在 orb.ts（纯函数）；这里只管接线、计时和长相。位置由上课页定（字幕不挡）。
	// - 点小球或那一行 = 「打开」：调用方打开侧栏（窄屏还没有侧栏，第 3 步补抽屉），清掉小点
	// - 那一行停 PEEK_SHOW_MS 没人理 = 「没理」；悬停 / 聚焦时不计时
	// - 引擎没到 / 加载失败：Mascot 只是一块空位，冒泡照样出，上课不受影响
	import { untrack } from 'svelte';
	import type { SummaryChapter } from '#lib/api/index.ts';
	import Mascot from './Mascot.svelte';
	import {
		PEEK_INIT,
		PEEK_SHOW_MS,
		awayLine,
		chapterLine,
		closedChapters,
		orbFace,
		peekIgnored,
		peekOpened,
		peekPolicy,
		type PeekMode,
		type PeekState
	} from './orb.ts';

	type Props = {
		/** 这节课的章节；总结还没读到过 = null（第一次读到时已经讲完的章不冒） */
		chapters: readonly SummaryChapter[] | null;
		mode: PeekMode;
		/** 打字 / 弹窗 / 面板开着 */
		busy: boolean;
		/** 会话状态（LiveSession.status） */
		status: string | undefined;
		track: (type: string, data: Record<string, unknown>) => void;
		onopen: () => void;
	};
	let { chapters, mode, busy, status, track, onopen }: Props = $props();

	let seen: Set<number> | null = null;
	let ps: PeekState = PEEK_INIT;
	type Kind = 'chapter' | 'away' | 'end';
	let peek = $state<{ kind: Kind; text: string; last: boolean; idx: number | null } | null>(null);
	let unread = $state(0);
	const look = $derived(orbFace({ status, peeking: peek !== null, unread: unread > 0 }));

	let timer: ReturnType<typeof setTimeout> | undefined;
	function arm(ms: number) {
		clearTimeout(timer);
		timer = setTimeout(() => {
			if (!peek) return;
			track('companion_peek_ignored', { kind: peek.kind, idx: peek.idx });
			ps = peekIgnored(ps);
			peek = null;
		}, ms);
	}

	/** 来了一件值得说的事 → 按 peekPolicy 冒一行 / 记小点 / 不出 */
	function arrive(kind: Kind, text: string, idx: number | null) {
		const r = peekPolicy(ps, { now: Date.now(), mode, busy: busy || document.hidden });
		ps = r.state;
		unread = ps.unread;
		if (r.verdict.act !== 'show') return;
		peek = { kind, text, last: r.verdict.last, idx };
		track('companion_peek_shown', { kind, idx, last: r.verdict.last });
		arm(PEEK_SHOW_MS);
	}

	/** 下课（课后页）：调用方给那一行（orb.ts END_LINE），走同一套规则 */
	export function say(kind: 'end', text: string) {
		arrive(kind, text, null);
	}

	// ---- 离开回来（§2）：切走时记下已讲完的章；回来后（总结可能在后台没读；「还在上课吗」那张卡最长 60 s —— 等 90 s）有新讲完的章 →
	// 冒「你离开 4 分钟，错过第 3 章」，代替那几章各自的「第 N 章讲完」。忙着（「还在上课吗」那张卡等）就先压着，答完再冒
	let hiddenFrom: { at: number; before: Set<number> } | null = null;
	let away = $state<{ ms: number; before: Set<number> } | null>(null);
	function tryAway() {
		if (!away || busy || !chapters) return;
		const before = away.before;
		const missed = chapters.filter((c) => c.closed && !before.has(c.idx)).map((c) => c.idx);
		const line = awayLine(away.ms, missed);
		if (!line) return;
		away = null;
		arrive('away', line, null);
	}
	$effect(() => {
		const onvis = () => {
			if (document.hidden) {
				hiddenFrom = { at: Date.now(), before: new Set(seen ?? []) };
			} else if (hiddenFrom) {
				away = { ms: Date.now() - hiddenFrom.at, before: hiddenFrom.before };
				hiddenFrom = null;
				tryAway();
			}
		};
		document.addEventListener('visibilitychange', onvis);
		return () => document.removeEventListener('visibilitychange', onvis);
	});
	$effect(() => {
		if (!away) return;
		const t = setTimeout(() => (away = null), 90_000);
		return () => clearTimeout(t);
	});
	$effect(() => {
		if (!busy) untrack(tryAway);
	});

	$effect(() => {
		if (!chapters) return;
		const r = closedChapters(seen, chapters);
		seen = r.seen;
		const latest = r.fresh.at(-1);
		// 只跟着章节变：设置 / 侧栏 / 忙不忙在冒的那一刻现读，变了不重跑。刚回来还在等「离开回来」那一行时，新章归它说
		if (!latest) return;
		untrack(() => {
			if (away) tryAway();
			else arrive('chapter', chapterLine(latest), latest.idx);
		});
	});

	if (import.meta.env.DEV) {
		(globalThis as unknown as { __clOrb?: unknown }).__clOrb = {
			chapter: (title = '需求弹性和税负归宿', idx = 2) => arrive('chapter', chapterLine({ idx, title }), idx),
			say
		};
	}

	function open() {
		if (peek) track('companion_peek_opened', { kind: peek.kind, idx: peek.idx, via: 'peek' });
		else if (unread) track('companion_peek_opened', { via: 'dot', n: unread });
		ps = peekOpened(ps);
		unread = 0;
		peek = null;
		clearTimeout(timer);
		onopen();
	}

	$effect(() => () => clearTimeout(timer));
</script>

<div class={['orb', { gray: look.gray }]}>
	{#if peek}
		<button
			type="button"
			class="peek"
			onclick={open}
			onpointerenter={() => clearTimeout(timer)}
			onpointerleave={() => arm(PEEK_SHOW_MS / 2)}
			onfocus={() => clearTimeout(timer)}
			onblur={() => arm(PEEK_SHOW_MS / 2)}
		>
			<span class="line">{peek.text}</span>
			{#if peek.last}<small>没顾上看也没关系，之后只亮小点</small>{/if}
		</button>
	{/if}
	<span class="me">
		<Mascot face={look.face} label={unread ? `团子：${unread} 章讲完了，点开看` : '团子：点开看实时总结'} size="var(--orb-size)" onpoke={open} />
		{#if unread && !peek}<span class="dot" aria-hidden="true"></span>{/if}
	</span>
	<!-- 读屏：冒出来的那行念一遍（礼貌地，不打断） -->
	<span class="sr" aria-live="polite">{peek?.text ?? ''}</span>
</div>

<style>
	.orb {
		--orb-size: 44px;
		position: relative;
		display: flex;
		align-items: center;
		gap: 10px;
		transition: opacity var(--move) var(--ease);
	}
	.me {
		position: relative;
		display: grid;
	}
	/* 断网 / 出错：小球只灰掉（横幅负责说话） */
	.gray .me {
		filter: grayscale(1);
		opacity: 0.55;
	}
	.dot {
		position: absolute;
		top: 2px;
		right: 2px;
		width: 9px;
		height: 9px;
		border-radius: 50%;
		background: var(--on-glass);
		box-shadow: 0 0 0 2px var(--glass-ground);
	}
	/* 冒出来的一行：和控制条同一种玻璃胶囊；最多两行，长标题截断（全文在侧栏） */
	.peek {
		display: grid;
		gap: 2px;
		max-width: var(--peek-max, 320px);
		padding: 8px 14px;
		border: 1px solid var(--glass-line);
		border-radius: 18px;
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 7%);
		box-shadow: var(--dock-shadow);
		color: var(--on-glass);
		font: inherit;
		font-size: var(--fs-s);
		line-height: 1.4;
		text-align: left;
		cursor: pointer;
		animation: peek-in var(--move) var(--ease) both;
	}
	.peek:hover {
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 11%);
	}
	.peek:focus-visible {
		outline: 2px solid var(--on-glass-2);
		outline-offset: 2px;
	}
	.line {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		overflow: hidden;
	}
	.peek small {
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
	}
	@keyframes peek-in {
		from {
			opacity: 0;
			transform: translateX(6px);
		}
	}
	.sr {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}
	@media (prefers-reduced-motion: reduce) {
		.peek {
			animation: none;
		}
	}
</style>
