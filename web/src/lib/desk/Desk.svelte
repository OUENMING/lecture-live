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
	import Nick from './Nick.svelte';
	import Mascot from '#lib/companion/Mascot.svelte';
	import { deskFace } from '#lib/companion/mascot.ts';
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
	const now = Date.now();

	onMount(() => {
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
	// 顶上那句问候：规则全在 greet.ts；回顾还在拿的时候先不算截止（免得先说一句、回顾到了又换一句）。
	// 列表没拿到（listErr）也当「还没有」：只说「晚上好」，不能把空列表当成「第一次来」
	const g = $derived(greet({ now, sessions: loading || listErr ? null : sessions, guess, duties, pageLimit: PAGE }));
	// 键带课名：换一门课时同位置的要点不继承上一门的「已展开」
	let shown = $state<Record<string, boolean>>({});
</script>

<div class="desk">
	<section class="main" aria-label="开课">
		<!-- 问候三件套：团子在左、跨两行（大字问候 + 一句话），表情跟着那句话走（companion/mascot.ts）；点一下逗逗它 -->
		<div class="intro">
			<Mascot face={deskFace(g.why)} label="团子（点一下逗逗它）" size="var(--mascot)" />
			<h1 class="hi">{g.hello}<Nick /></h1>
			<!-- 一句有数据撑着的话；还没算出来时占住一行高度，到了再淡入，不推动下面的东西 -->
			<p class="say">{#key g.line}<span in:rise={{ y: 0 }}>{g.line}</span>{/key}</p>
		</div>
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
		<!-- 上节回顾（12-14 Owen：左栏太挤，自测挪到右下角）：只在有那门课的回顾时出现，没有就整块不画 -->
		{#if target && (loading || hit === 'error' || (rc && (rc.points.length || rc.open.length || title)))}
			<h2 class="h-recap">上节回顾</h2>
			{#if loading}
				<div class="sk side-sk" aria-hidden="true"><i></i><i></i></div>
			{:else if hit === 'error'}
				<p class="empty" in:rise={{ delay: 140 }}>没拿到，网络好了刷新一下。笔记都还在，开课不受影响。</p>
			{:else if rc}
				<div class="recap" in:rise={{ delay: 140 }}>
					<p class="rl">{recapLabel(title ? target : '', when, sure)}</p>
					<p class="rt">{title || target}</p>
					{#if rc.points.length}
						<ul class="pts">
							{#each rc.points.slice(0, 3) as pt, i (i)}
								<li>
									<button type="button" class="pt" aria-expanded={!!shown[`${target}#${i}`]} disabled={!pt.explain} onclick={() => (shown[`${target}#${i}`] = !shown[`${target}#${i}`])}
										>{pt.name}</button
									>
									{#if shown[`${target}#${i}`] && pt.explain}<p class="ex">{pt.explain}</p>{/if}
								</li>
							{/each}
						</ul>
						<p class="tip">先想想是什么意思，再点开对答案。</p>
					{/if}
					{#if rc.open.length}
						<p class="open">你标了 {rc.open.length} 处没听懂：{rc.open.join('；')}</p>
					{/if}
				</div>
			{/if}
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
		align-self: center; /* 左栏只剩问候 + 胶囊，比右栏矮：放在右栏的竖向中间，两边重量对得上 */
		min-width: 0;
	}
	/* 问候（12-14）：左栏只放一件事 —— 问候 + 一句话 + 开课胶囊（像 Claude 首页：问好在上、输入在下）。
	   上节回顾和自测挪到右栏最下（Owen 12-14：左栏挤）；一屏一个焦点，其余退到右栏当次要内容 */
	/* 团子 + 问候（Owen 12-17：团子当这一屏的视觉焦点，可以大一点，但别突兀）。
	   团子的高 = 右边两行字（大字问候 + 一句话）叠起来的高：上沿齐问候、下沿齐那句话，像头像和名字的组合，
	   大小由字号推出来，不另拍数；桌面约 100px，落在社区说的界面插画常用 80–150px 里。
	   引擎画布四周给特效留了空（身体约占画布 3/4），所以列间距给小一点，身体到字的实际距离约 16px */
	.intro {
		--gap: 14px;
		--mascot: calc(var(--fs-display) * var(--lh-tight) + var(--gap) + var(--fs-m) * 1.6);
		display: grid;
		grid-template-columns: var(--mascot) minmax(0, 1fr);
		column-gap: 0;
		align-items: center;
	}
	.intro > :global(.mascot) {
		grid-row: 1 / 3;
		margin-left: calc(var(--mascot) * -0.1); /* 身体左沿对齐整列左沿（画布左边那圈空吃掉） */
	}
	.hi {
		align-self: end;
		margin: 0;
		font-size: var(--fs-display);
		font-weight: 700;
		line-height: var(--lh-tight);
		letter-spacing: -0.02em;
		text-wrap: balance;
	}
	.say {
		align-self: start;
		min-height: calc(var(--fs-m) * 1.6); /* 话还没算出来时先占住，到了不推动下面 */
		margin: var(--gap) 0 0;
		max-width: 36em;
		font-size: var(--fs-m);
		line-height: 1.6;
		color: var(--t2);
		text-wrap: pretty;
	}
	.go {
		margin-top: 40px;
		max-width: 640px;
	}

	/* 右栏最下：上节回顾（小字标签 + 标题 + ≤3 个自测要点）。字号压到和右栏其它条目同一档，不和问候抢 */
	.side .h-recap {
		margin-top: 40px;
	}
	.rl {
		margin: 10px 0 0;
		font-size: var(--fs-s);
		color: var(--t3);
		font-variant-numeric: tabular-nums;
	}
	.rt {
		margin: 4px 0 0;
		font-size: var(--fs-m);
		font-weight: 600;
		line-height: var(--lh-body);
		color: var(--t1);
		text-wrap: pretty;
	}
	.side .pts {
		display: grid;
		gap: 2px;
		margin: 10px 0 0;
		padding: 0;
		list-style: none;
	}
	.pt {
		padding: 4px 0;
		border: 0;
		background: none;
		color: var(--t1);
		font: inherit;
		font-size: var(--fs-m);
		font-weight: 400;
		text-align: left;
		text-decoration: underline;
		text-decoration-color: var(--line-2);
		text-underline-offset: 5px;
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
		margin: 0 0 8px;
		font-size: var(--fs-s);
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
		margin: 8px 0 0;
		font-size: var(--fs-s);
		line-height: var(--lh-body);
		color: var(--t3);
	}
	.open {
		color: var(--t2);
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
	.intro,
	.go,
	.side > h2,
	.side > .sk {
		animation: enter 360ms var(--ease) both;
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
	:global(:root[data-nav]) :is(.intro, .go, .side > h2, .side > .sk) {
		animation: none;
	}
	@keyframes enter {
		from {
			opacity: 0;
			transform: translateY(6px);
			filter: blur(3px);
		}
	}

	/* 骨架：右栏各块的几行（问候那两行不走骨架，一开始就在） */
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
		.intro,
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
