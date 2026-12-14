<script lang="ts">
	// 开课台（存了通行码的人打开首页看到的）：左边是上节停在哪（要点先自测、点开看解释）+ 开课胶囊，
	// 右边是接下来的事儿和最近的笔记。数据只读：listSessions + getRecap；拿不到就各自显示空态 / 出错，不挡开课。
	// 规则（猜课、小字、过滤）全在 desk.ts，这里只排版。版式照 docs/design/redesign-20261208/a3-desk.png。
	import { onMount, untrack, type Snippet } from 'svelte';
	import { quintOut } from 'svelte/easing';
	import { prefersReducedMotion } from 'svelte/motion';
	import { api } from '#lib/api/index.ts';
	import { getRecap, type RecapData } from '#lib/api/web-duties.ts';
	import { card as recapCard } from '#lib/recap/card.ts';
	import {
		dayLabel,
		deskDuties,
		guessCourse,
		recapCourse,
		recapLabel,
		recentNotes,
		type DeskSession,
		type Guess
	} from './desk.ts';
	import { greet } from './greet.ts';
	import { cachedNick, getNick } from '#lib/api/web-me.ts';
	import { courseKey } from '#lib/env.ts';
	import { todayIso } from '#lib/time.ts';

	let {
		course = '',
		onguess,
		children
	}: { course?: string; onguess?: (g: Guess | null) => void; children: Snippet } = $props();

	let guess = $state<Guess | null>(null);

	// 数据到了的那一块从下面 10px、略糊处浮上来落定（骨架 → 成品不硬切）。用 Svelte 的 in: 而不是 CSS 关键帧：
	// 只在这一块后来出现时放，开课台刚挂上时已经在的东西不放 —— 换页过来时不会和换页过渡叠两层
	// 不是一刀切：主角（大标题）走得最远，配角少走一点，小字只淡入；间隔越往后越短（像一道波，不像节拍器）
	function rise(_node: Element, { delay = 0, y = 6 } = {}) {
		return {
			delay,
			duration: prefersReducedMotion.current ? 0 : 360,
			easing: quintOut,
			css: (t: number, u: number) => `opacity:${t};transform:translateY(${u * y}px);filter:blur(${u * 3}px)`
		};
	}

	let sessions = $state<DeskSession[] | null>(null);
	let listErr = $state(false);
	const today = todayIso();
	const PAGE = 50;
	// 问候语里的称呼：先用本机缓存立刻画出来，服务端那份到了再对齐（没设过 = 只问好）
	let nick = $state(cachedNick());
	const now = Date.now();

	onMount(() => {
		getNick()
			.then((n) => (nick = n))
			.catch(() => {}); // 拿不到就用缓存那份，不挡开课台
		api
			.listSessions({ limit: PAGE })
			.then((r) => {
				sessions = r.sessions;
				guess = guessCourse(r.sessions, Date.now());
				onguess?.(guess);
			})
			.catch(() => {
				listErr = true;
				sessions = [];
			});
	});

	// 只有敲的是上过的课名才换回顾（边敲边换会一直闪）；敲了新课名就留着猜到的那门
	const known = $derived(new Map((sessions ?? []).map((s) => [courseKey(s.course), s.course.trim()])));
	const chosen = $derived(known.get(courseKey(course)) ?? '');
	const target = $derived(sessions ? recapCourse(chosen, guess, sessions) : null);
	const sure = $derived(!!chosen || (!!guess && target === guess.course));

	// 每门课只拿一次：undefined = 还没要，'loading' = 在拿，'none' = 这门还没有回顾
	type Hit = { data: RecapData; date: string } | 'loading' | 'none' | 'error';
	let hits = $state<Record<string, Hit>>({});
	$effect(() => {
		const c = target;
		if (!c || untrack(() => hits[c])) return;
		hits[c] = 'loading';
		getRecap(c)
			.then((h) => (hits[c] = h ? { data: h.recap, date: h.date } : 'none'))
			.catch(() => (hits[c] = 'error'));
	});
	const hit = $derived(target ? hits[target] : undefined);
	const loading = $derived(sessions === null || hit === 'loading' || (!!target && hit === undefined));
	const got = $derived(hit && typeof hit === 'object' ? hit : null);

	// 只有日期的串按 UTC 零点解析，西半球会退一天：取当天正午（与 deskDuties 同口径）
	const dayMs = (s: string) => Date.parse(/^\d{4}-\d{2}-\d{2}$/.test(s) ? `${s}T12:00:00Z` : s);
	const rc = $derived(got ? recapCard(got.data, { day: today }) : null);
	// title：后端加上之前没有（owen-60 12-09 在加）；没有就拿课名当大标题
	const title = $derived(got ? String(got.data.title ?? '').trim() : '');
	const when = $derived(got ? dayLabel(dayMs(String(got.date || got.data.date || ''))) : '');
	const duties = $derived(got ? deskDuties(got.data.duties, today) : []);
	const notes = $derived(recentNotes(sessions ?? []));
	// 顶上那句问候：规则全在 greet.ts；回顾还在拿的时候先不算截止（免得先说一句、回顾到了又换一句）
	const g = $derived(greet({ now, nick, sessions: loading ? null : sessions, guess, duties, pageLimit: PAGE }));
	// 键带课名：换一门课时同位置的要点不继承上一门的「已展开」
	let shown = $state<Record<string, boolean>>({});
</script>

<div class="desk">
	<section class="main" aria-label="上一节">
		<h1 class="hi">{g.hello}</h1>
		<!-- 一句有数据撑着的话；还没算出来时占住一行高度，到了再淡入，不推动下面的东西 -->
		<p class="say">{#key g.line}<span in:rise={{ y: 0 }}>{g.line}</span>{/key}</p>
		{#if loading}
			<div class="sk" aria-hidden="true"><i class="l1"></i><i class="l2"></i><i class="l3"></i><i class="l3 s"></i></div>
		{:else if hit === 'error' || (listErr && !target)}
			<p class="lab" in:rise={{ y: 0 }}>没拿到上一节的回顾，网络好了刷新一下。笔记都还在，开课不受影响。</p>
		{:else if target && rc && (rc.points.length || rc.open.length || title)}
			<p class="lab" in:rise={{ y: 0 }}>{recapLabel(title ? target : '', when, sure)}</p>
			<h2 class="last" in:rise={{ delay: 40, y: 12 }}>{title || target}</h2>
			{#if rc.points.length}
				<ul class="pts" in:rise={{ delay: 90, y: 8 }}>
					{#each rc.points.slice(0, 3) as pt, i (i)}
						<li>
							<button type="button" class="pt" aria-expanded={!!shown[`${target}#${i}`]} disabled={!pt.explain} onclick={() => (shown[`${target}#${i}`] = !shown[`${target}#${i}`])}
								>{pt.name}</button
							>
							{#if shown[`${target}#${i}`] && pt.explain}<p class="ex">{pt.explain}</p>{/if}
						</li>
					{/each}
				</ul>
				<p class="tip" in:rise={{ delay: 120, y: 0 }}>先想想每个是什么意思，再点开对答案。</p>
			{/if}
			{#if rc.open.length}
				<p class="open" in:rise={{ delay: 140 }}>你标了 {rc.open.length} 处没听懂：{rc.open.join('；')}</p>
			{/if}
		{:else}
			<p class="lab" in:rise={{ y: 0 }}>下课后，这里会放上一节的要点</p>
		{/if}
		<div class="go">{@render children()}</div>
	</section>

	<aside class="side">
		<h2>接下来的事儿</h2>
		{#if loading}
			<div class="sk side-sk" aria-hidden="true"><i></i><i></i></div>
		{:else if hit === 'error'}
			<p class="empty" in:rise={{ delay: 60 }}>没拿到，网络好了刷新一下。</p>
		{:else if duties.length}
			<ul class="duties" in:rise={{ delay: 60 }}>
				{#each duties as d, i (i)}
					<li>
						<span class="d" class:none={!d.num}>{#if d.num}<b class="num">{d.num}</b>{/if}{d.sub}</span>
						<p class="h">{d.title}</p>
						{#if when}<p class="s">{when}课上说的</p>{/if}
					</li>
				{/each}
			</ul>
		{:else}
			<p class="empty" in:rise={{ delay: 60 }}>老师在课上说到截止、考试、换教室，会记在这里。</p>
		{/if}

		<h2 class="h-notes">最近的笔记<a href="/library">笔记库</a></h2>
		{#if sessions === null}
			<div class="sk side-sk" aria-hidden="true"><i></i><i></i><i></i></div>
		{:else if listErr}
			<p class="empty" in:rise={{ delay: 100 }}>没拿到笔记列表，网络好了刷新一下。</p>
		{:else if notes.length}
			<ul class="notes" in:rise={{ delay: 100 }}>
				{#each notes as n (n.id)}
					<li>
						<a href={`/after?session=${encodeURIComponent(n.id)}`}
							><span class="nm">{n.course}{#if n.title}<span class="nt">{n.title}</span>{/if}</span><span class="dt num">{n.day}</span></a
						>
					</li>
				{/each}
			</ul>
		{:else}
			<p class="empty" in:rise={{ delay: 100 }}>上完第一节课，笔记会出现在这里。</p>
		{/if}
	</aside>
</div>

<style>
	/* 两栏收成一块放在首屏视觉中线上（12-10 Owen：原来左栏标题顶天、开课胶囊沉底，中间一大片空）。
	   宽屏不再拉满：内容块居中、最宽 1200，两栏顶边对齐；左栏 = 标题 + 要点 + 开课胶囊连成一组，不再用 auto 把胶囊推到底 */
	.desk {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(280px, 380px);
		align-content: center;
		align-items: start;
		gap: 48px clamp(48px, 7vw, 120px);
		width: 100%;
		max-width: calc(1200px + 2 * clamp(16px, 4vw, 56px)); /* 内容最宽 1200；窄于此时左边和顶栏的 logo 对齐 */
		min-height: calc(100dvh - 72px);
		margin: 0 auto;
		padding: clamp(24px, 4vh, 48px) clamp(16px, 4vw, 56px) clamp(48px, 10vh, 120px); /* 下边多留一点：视觉中线比几何中线略高 */
		box-sizing: border-box;
	}
	.main {
		display: flex;
		flex-direction: column;
		min-width: 0;
	}
	/* 问候（12-14）：开课台最大的一行；下面那句数据话是次级。上节回顾退成第二层（标题从 display 降到 xl） */
	.hi {
		margin: 0;
		font-size: var(--fs-display);
		font-weight: 700;
		line-height: var(--lh-tight);
		letter-spacing: -0.02em;
		text-wrap: balance;
	}
	.say {
		min-height: calc(var(--fs-l) * 1.5); /* 话还没算出来时先占住，到了不推动下面 */
		margin: 10px 0 44px; /* 和下面的上节回顾隔开：问候是一组，回顾是另一组 */
		max-width: 32em;
		font-size: var(--fs-l);
		line-height: 1.5;
		color: var(--t2);
		text-wrap: pretty;
	}
	.lab {
		margin: 0;
		font-size: var(--fs-s);
		color: var(--t3);
		font-variant-numeric: tabular-nums;
	}
	.last {
		margin: 10px 0 0;
		max-width: 18em;
		font-size: var(--fs-xl);
		font-weight: 700;
		line-height: var(--lh-tight);
		letter-spacing: -0.02em;
		text-wrap: balance;
	}
	.pts {
		display: grid;
		gap: 4px;
		margin: 28px 0 0;
		padding: 0;
		list-style: none;
		max-width: 40em;
	}
	.pt {
		padding: 6px 0;
		border: 0;
		background: none;
		color: var(--t1);
		font: inherit;
		font-size: var(--fs-l);
		font-weight: 500;
		text-align: left;
		text-decoration: underline;
		text-decoration-color: var(--line-2);
		text-underline-offset: 6px;
		cursor: pointer;
	}
	.pt[aria-expanded='true'],
	.pt:disabled {
		text-decoration: none;
		cursor: default;
	}
	.pt:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 3px;
		border-radius: 4px;
	}
	.ex {
		margin: 2px 0 10px;
		font-size: var(--fs-m);
		line-height: var(--lh-body);
		color: var(--t2);
		text-wrap: pretty;
		animation: show var(--move) var(--ease) backwards;
	}
	@keyframes show {
		from {
			opacity: 0;
		}
	}
	.tip,
	.open {
		margin: 14px 0 0;
		max-width: 40em;
		font-size: var(--fs-s);
		line-height: var(--lh-body);
		color: var(--t3);
	}
	.open {
		margin-top: 20px;
		font-size: var(--fs-m);
		color: var(--t2);
	}
	.go {
		margin-top: 40px;
		max-width: 640px;
	}

	.side h2 {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		margin: 0 0 6px;
		font-size: var(--fs-s);
		font-weight: 500;
		color: var(--t2);
	}
	.side .h-notes {
		margin-top: 40px;
	}
	.side h2 a {
		transition: color var(--fast) var(--ease);
		color: var(--t3);
		font-weight: 400;
		text-decoration: none;
	}
	.side h2 a:hover {
		color: var(--t1);
	}
	.side ul {
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.duties li {
		display: grid;
		grid-template-columns: 56px minmax(0, 1fr);
		gap: 2px 14px;
		padding: 14px 0;
	}
	.duties li + li {
		border-top: 1px solid var(--line);
	}
	.d {
		grid-row: span 2;
		font-size: var(--fs-xs);
		line-height: 1.5;
		color: var(--t3);
	}
	.d b {
		display: block;
		font-size: 24px;
		font-weight: 500;
		line-height: 1.2;
		color: var(--t1);
	}
	.d.none {
		padding-top: 4px;
	}
	.h {
		margin: 0;
		font-size: var(--fs-m);
		font-weight: 500;
	}
	.s {
		margin: 0;
		font-size: var(--fs-s);
		color: var(--t3);
	}
	.notes a {
		transition: color var(--fast) var(--ease);
		display: flex;
		justify-content: space-between;
		gap: 16px;
		padding: 10px 0;
		color: var(--t2);
		text-decoration: none;
		font-size: var(--fs-m);
	}
	.notes a:hover {
		color: var(--t1);
	}
	.notes a:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 2px;
		border-radius: 4px;
	}
	.nm {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.nt {
		margin-left: 8px;
	}
	.dt {
		flex: none;
		color: var(--t3);
		font-size: var(--fs-s);
	}
	.empty {
		margin: 8px 0 0;
		font-size: var(--fs-s);
		line-height: var(--lh-body);
		color: var(--t3);
	}

	/* 入场（12-10 Owen：动效要有、要适量、要连成一串）：只在直接打开首页时放——
	   骨架、开课胶囊、右栏两个小标题一组一组从下面略糊处浮上来（间隔 30–60ms、越往后越短，整组 ≈ 450ms 内落定），
	   数据到了再由 rise()（脚本里）接着浮上来，前后是同一种动作。
	   站内换页进来时（layout 打了 data-nav）整页已经有换页过渡，这里不再放 */
	.hi,
	.main > .sk,
	.go,
	.side > h2,
	.side > .sk {
		animation: enter 360ms var(--ease) both;
	}
	.main > .sk {
		animation-delay: 40ms;
	}
	.go {
		animation-delay: 90ms;
	}
	.side > :first-child,
	.side > .sk {
		animation-delay: 60ms;
	}
	.side > .h-notes,
	.side > .h-notes + .sk {
		animation-delay: 110ms;
	}
	:global(:root[data-nav]) :is(.hi, .main > .sk, .go, .side > h2, .side > .sk) {
		animation: none;
	}
	@keyframes enter {
		from {
			opacity: 0;
			transform: translateY(6px);
			filter: blur(3px);
		}
	}

	/* 骨架：和成品同形（小字一行、回顾标题一行、两行要点；问候那两行不走骨架，一开始就在） */
	.sk {
		display: grid;
		gap: 14px;
	}
	.sk i { /* unslop-anything-ignore decorative-pulse：这是骨架屏 */
		display: block;
		height: 14px;
		border-radius: 6px;
		background: var(--bg-3);
		animation: pulse 1.6s var(--ease) infinite alternate;
	}
	.sk .l1 {
		width: 220px;
	}
	.sk .l2 {
		width: min(520px, 80%);
		height: calc(var(--fs-xl) * 1.15);
		margin-bottom: 14px;
	}
	.sk .l3 {
		width: min(420px, 70%);
		height: 20px;
	}
	.sk .l3.s {
		width: min(320px, 55%);
	}
	.side-sk {
		margin-top: 14px;
	}
	.side-sk i {
		height: 18px;
	}
	@keyframes pulse {
		to {
			opacity: 0.5;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.sk i,
		.ex,
		.main > .sk,
		.go,
		.side > h2,
		.side > .sk {
			animation: none;
		}
	}

	@media (max-width: 900px) {
		.desk {
			grid-template-columns: minmax(0, 1fr);
			min-height: 0;
		}
		.go {
			margin-top: 32px;
		}
	}
</style>
