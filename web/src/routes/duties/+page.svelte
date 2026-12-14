<script lang="ts">
	// 一些事儿：老师课上说的考试、作业截止、调课，跨课列在一起（GET /v1/web/duties）。
	// 顶上一张卡是还没决定的（decision=undecided）：记下 / 不用记；下面是记下的，按这周 / 以后 / 没说哪天分组。
	// 右栏月历只标日子；每条能下载 .ics 加进手机日历（lib/duties/ics.ts）。版式照 docs/design/redesign-20261208/a3-duties.png。
	import { onDestroy, onMount } from 'svelte';
	import { pageTracker } from '#lib/telemetry/page-track.ts';
	import SiteHeader from '#lib/ui/SiteHeader.svelte';
	import SiteFooter from '#lib/ui/SiteFooter.svelte';
	import { listDuties, putDutyDecision, type DutyAction, type DutyRow } from '#lib/api/web-duties.ts';
	import { dayLabel, groupDuties, monthGrid, weekdayName } from '#lib/duties/duties.ts';
	import { todayIso } from '#lib/time.ts';
	import { icsFor } from '#lib/duties/ics.ts';
	import { saveFile } from '#lib/after/export.ts';

	const today = todayIso();
	let kept = $state<DutyRow[] | null>(null);
	let pending = $state<DutyRow[]>([]);
	let err = $state(false);

	// 遥测（12-10 owen-60 D）：只带计数和动作，不带标题、原话、课名（page-track 再过一遍）
	const tel = pageTracker();
	onDestroy(() => tel.stop());

	async function load() {
		err = false;
		try {
			const [k, u] = await Promise.all([listDuties('keep'), listDuties('undecided').catch(() => [])]);
			kept = k;
			pending = u;
		} catch {
			kept = [];
			err = true;
		}
		tel.track('duties_view', { kept: kept.length, undecided: pending.length, err });
	}
	onMount(() => void load());

	const groups = $derived(groupDuties(kept ?? [], today));
	const sections = $derived(
		[
			{ key: 'week', title: '这周', rows: groups.week },
			{ key: 'later', title: '以后', rows: groups.later },
			{ key: 'undated', title: '没说哪天', rows: groups.undated },
			{ key: 'past', title: '已经过了', rows: groups.past }
		].filter((s) => s.rows.length)
	);

	// ---- 待确认的那张卡：一次只给一条 ----
	const ask = $derived(pending[0] ?? null);
	let deciding = $state<'' | 'busy' | 'err'>('');
	// 原话日期有两种读法时（「next Friday」= 这周五还是下周五），服务器给 alt_date，卡上多一个「改成 X」
	const dutyKey = (d: DutyRow) => `${d.session_id}:${d.id}`;
	const altOf = (d: DutyRow) => (d.alt_date && d.alt_date !== d.date && !d.undecided ? d.alt_date : '');
	async function decide(d: DutyRow, action: DutyAction, date?: string) {
		deciding = 'busy';
		// alt = 点的是「改成 X」（改了日期）
		const ev = { action, alt: !!date && date !== d.date, left: pending.length - 1 };
		try {
			await putDutyDecision(d.session_id, d.id, action, date);
			// id 只在一节课里唯一（d1/d2…），跨课列表要连 session_id 一起比
			pending = pending.filter((x) => dutyKey(x) !== dutyKey(d));
			if (action === 'keep')
				kept = await listDuties('keep').catch(() => [...(kept ?? []), { ...d, undecided: false, date: date ?? d.date }]);
			deciding = '';
			tel.track('duty_decide', { ...ev, ok: true });
		} catch {
			deciding = 'err';
			tel.track('duty_decide', { ...ev, ok: false });
		}
	}

	// ---- 月历：今天画圈，有事儿的日子画下划线 ----
	const month = monthGrid(today);
	const byDay = $derived.by(() => {
		const m = new Map<string, string[]>();
		for (const r of kept ?? []) if (!r.undecided && r.date) m.set(r.date, [...(m.get(r.date) ?? []), r.title]);
		return m;
	});

	function addToCalendar(d: DutyRow) {
		const text = icsFor(
			{ id: d.id, type: d.type, title: d.title, quote: d.quote, quote_kind: '', date: d.date, time: '', inferred: false, phrase: '', undecided: false },
			{ course: d.course }
		);
		if (text) saveFile(`${d.title.slice(0, 40) || '一些事儿'}.ics`, text, 'text/calendar;charset=utf-8');
		tel.track('duty_ics', { ok: !!text });
	}

	const from = (d: DutyRow) => `${d.course || '还没归课'}，${dayLabel(d.session_date, today) || '那节'}课上说的`;
	const href = (d: DutyRow) => `/after?session=${encodeURIComponent(d.session_id)}`;
</script>

<svelte:head><title>一些事儿 · ClassLive</title></svelte:head>

<div class="page">
	<SiteHeader current="duties" />

	<main class="duties">
		<section class="list">
			<h1>一些事儿</h1>

			{#if kept === null}
				<div class="sk" aria-hidden="true"><i class="card"></i><i></i><i></i></div>
			{:else}
				{#if ask}
					<article class="ask" aria-label="等你确认的一件事">
						<header>
							<a href={href(ask)}>{from(ask)}</a>
							{#if pending.length > 1}<span>还有 {pending.length - 1} 条等你确认</span>{/if}
						</header>
						{#if ask.quote}<blockquote>“{ask.quote}”</blockquote>{/if}
						<h2>{ask.title}</h2>
						<p class="when">
							{#if ask.undecided || !ask.date}没说哪天{:else}{dayLabel(ask.date, today)}，{weekdayName(ask.date)}{/if}
						</p>
						{#if altOf(ask)}
							<p class="alt">
								{ask.phrase ? `「${ask.phrase}」` : '原话'}也可能是 {dayLabel(altOf(ask), today)}，{weekdayName(altOf(ask))}
							</p>
						{/if}
						<div class="do">
							<button type="button" class="pill solid" disabled={deciding === 'busy'} onclick={() => decide(ask, 'keep')}>
								{ask.date && !ask.undecided ? `记下 ${dayLabel(ask.date, today)}` : '记下'}
							</button>
							{#if altOf(ask)}
								<button type="button" class="pill" disabled={deciding === 'busy'} onclick={() => decide(ask, 'keep', altOf(ask))}>
									改成 {dayLabel(altOf(ask), today)}
								</button>
							{/if}
							<button type="button" class="pill quiet" disabled={deciding === 'busy'} onclick={() => decide(ask, 'ignore')}>不用记</button>
							{#if deciding === 'err'}<span class="err" role="status">没存上，再点一次</span>{/if}
						</div>
					</article>
				{/if}

				{#if err}
					<p class="empty">服务器没连上，记下的事儿读不出来。网络好了刷新一下；记下的都还在服务器上。</p>
				{:else if !sections.length && !ask}
					<p class="empty">还没有事儿。老师在课上说的考试、作业截止、调课，下课后会出现在这里。</p>
				{/if}

				{#each sections as s (s.key)}
					<section class="group" class:past={s.key === 'past'} aria-labelledby={`g-${s.key}`}>
						<h2 id={`g-${s.key}`}>{s.title}</h2>
						<ol>
							{#each s.rows as d (dutyKey(d))}
								{@const dated = !d.undecided && !!d.date}
								<li class="row">
									<div class="date">
										{#if dated}
											<b>{Number(d.date.slice(8))}</b>
											<span>{d.date.slice(0, 7) !== today.slice(0, 7) ? `${Number(d.date.slice(5, 7))} 月，` : ''}{weekdayName(d.date)}</span>
										{:else}
											<b class="none">—</b><span>没说哪天</span>
										{/if}
									</div>
									<div class="what">
										<span class="title">{d.title}</span>
										<a class="from" href={href(d)}>{from(d)}</a>
									</div>
									<div class="side">
										<span class="type">{d.type || '其他'}</span>
										{#if dated && s.key !== 'past'}
											<button type="button" class="link" onclick={() => addToCalendar(d)}>加进日历</button>
										{/if}
									</div>
								</li>
							{/each}
						</ol>
					</section>
				{/each}
			{/if}
		</section>

		<aside class="cal" aria-label="这个月">
			<h2>{month.title}</h2>
			<table>
				<thead>
					<tr>{#each ['一', '二', '三', '四', '五', '六', '日'] as w (w)}<th scope="col">{w}</th>{/each}</tr>
				</thead>
				<tbody>
					{#each month.weeks as w (w[0].iso)}
						<tr>
							{#each w as c (c.iso)}
								{@const hits = byDay.get(c.iso)}
								<td
									class:out={c.outside}
									class:today={c.iso === today}
									class:has={!!hits}
									title={hits?.join('；')}
								>
									<span>{c.day}</span>{#if hits}<span class="vh">：{hits.join('；')}</span>{/if}
								</td>
							{/each}
						</tr>
					{/each}
				</tbody>
			</table>
			<p class="note">点「加进日历」会下载一个日历文件，苹果、安卓和 Outlook 的日历都能打开。</p>
		</aside>
	</main>
	<SiteFooter />
</div>

<style>
	.page {
		min-height: 100dvh;
		display: grid;
		grid-template-rows: auto 1fr auto; /* 顶栏 / 正文 / 窄屏页脚（SiteFooter）贴底 */
		background: var(--bg);
		color: var(--t1);
		font-family: var(--cl-font);
	}
	.duties {
		--gutter: clamp(16px, 4vw, 56px);
		display: grid;
		grid-template-columns: minmax(0, 1fr) 300px;
		gap: clamp(32px, 6vw, 96px);
		padding: clamp(24px, 6vh, 64px) var(--gutter) 64px;
		box-sizing: border-box;
	}
	h1 {
		margin: 0 0 32px;
		font-size: var(--fs-display);
		font-weight: 700;
		line-height: var(--lh-tight);
		letter-spacing: -0.02em;
	}
	.vh {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}

	/* ---- 待确认卡：成块内容，16 圆角，不加阴影 ---- */
	.ask {
		display: grid;
		gap: 10px;
		margin-bottom: 40px;
		padding: 24px clamp(20px, 3vw, 32px);
		border-radius: var(--radius);
		background: var(--bg-2);
	}
	.ask header {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: 4px 16px;
		font-size: var(--fs-s);
		color: var(--t3);
	}
	.ask header a {
		color: inherit;
		text-decoration: none;
	}
	.ask header a:hover {
		color: var(--t1);
	}
	.ask blockquote {
		margin: 6px 0 0;
		font-size: var(--fs-l);
		line-height: var(--lh-body);
		color: var(--t2);
	}
	.ask h2 {
		margin: 0;
		font-size: var(--fs-xl);
		font-weight: 700;
		line-height: var(--lh-tight);
	}
	.ask .when {
		margin: 0;
		font-size: var(--fs-m);
		color: var(--t2);
	}
	.ask .alt {
		margin: 4px 0 0;
		font-size: var(--fs-s);
		color: var(--t3);
	}
	.do {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px;
		margin-top: 10px;
	}
	.pill {
		height: 40px;
		padding: 0 20px;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-pill);
		background: none;
		color: var(--t1);
		font: 500 var(--fs-m) / 1 var(--cl-font);
		white-space: nowrap;
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.pill.solid {
		border-color: var(--t1);
		background: var(--t1);
		color: var(--bg);
	}
	.pill.quiet {
		border-color: transparent;
		color: var(--t2);
	}
	.pill:hover:not(:disabled) {
		background: var(--bg-3);
	}
	.pill.solid:hover:not(:disabled) {
		background: var(--t2);
		border-color: var(--t2);
	}
	.pill:active:not(:disabled) {
		transform: scale(0.97);
	}
	.pill:disabled {
		opacity: 0.5;
		cursor: default;
	}
	.pill:focus-visible,
	.link:focus-visible,
	.row a:focus-visible,
	.ask a:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 3px;
		border-radius: var(--radius-xs);
	}
	.err {
		font-size: var(--fs-s);
		color: var(--t2);
	}

	/* ---- 分组列表 ---- */
	.group + .group {
		margin-top: 40px;
	}
	.group h2 {
		margin: 0 0 4px;
		font-size: var(--fs-m);
		font-weight: 500;
		color: var(--t2);
	}
	.group ol {
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.row {
		display: grid;
		grid-template-columns: 7em minmax(0, 1fr) auto;
		gap: 4px clamp(16px, 3vw, 40px);
		align-items: start;
		padding: 22px 0;
	}
	.row + .row {
		border-top: 1px solid var(--line);
	}
	.date {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-variant-numeric: tabular-nums;
	}
	.date b {
		font-size: var(--fs-xl);
		font-weight: 500;
		line-height: 1;
	}
	.date b.none {
		color: var(--t3);
	}
	.date span {
		font-size: var(--fs-s);
		color: var(--t3);
	}
	.what {
		display: flex;
		flex-direction: column;
		gap: 8px;
		min-width: 0;
	}
	.title {
		font-size: var(--fs-l);
		font-weight: 700;
		line-height: var(--lh-tight);
		text-wrap: balance;
	}
	.from {
		align-self: start;
		font-size: var(--fs-s);
		color: var(--t3);
		text-decoration: underline;
		text-decoration-color: var(--line-2);
		text-underline-offset: 0.3em;
		transition: color var(--fast) var(--ease);
	}
	.from:hover {
		color: var(--t1);
	}
	.side {
		display: flex;
		flex-direction: column;
		align-items: flex-end;
		gap: 8px;
		font-size: var(--fs-s);
		white-space: nowrap;
	}
	.type {
		color: var(--t3);
	}
	.link {
		padding: 0;
		border: 0;
		background: none;
		color: var(--t2);
		font: inherit;
		cursor: pointer;
		text-decoration: underline;
		text-decoration-color: var(--line-2);
		text-underline-offset: 0.3em;
	}
	.link:hover {
		color: var(--t1);
	}
	.past .title,
	.past .date b {
		color: var(--t3);
	}
	.empty {
		margin: 0;
		max-width: 36em;
		color: var(--t3);
		font-size: var(--fs-m);
		line-height: var(--lh-body);
	}

	/* ---- 月历 ---- */
	.cal {
		position: sticky;
		top: 24px;
		align-self: start;
		padding-top: 8px;
	}
	.cal h2 {
		margin: 0 0 16px;
		font-size: var(--fs-m);
		font-weight: 500;
	}
	.cal table {
		width: 100%;
		border-collapse: collapse;
		table-layout: fixed;
		font-variant-numeric: tabular-nums;
	}
	.cal th {
		padding-bottom: 10px;
		font-size: var(--fs-xs);
		font-weight: 400;
		color: var(--t3);
	}
	.cal td {
		height: 40px;
		text-align: center;
		font-size: var(--fs-s);
		color: var(--t2);
	}
	.cal td > span:first-child {
		display: inline-grid;
		place-items: center;
		width: 32px;
		height: 32px;
		border-radius: var(--radius-s);
	}
	.cal td.out {
		color: var(--t4);
		opacity: 0.45;
	}
	.cal td.today > span:first-child {
		background: var(--bg-3);
		color: var(--t1);
	}
	.cal td.has > span:first-child {
		color: var(--t1);
		text-decoration: underline;
		text-decoration-thickness: 1.5px;
		text-underline-offset: 0.35em;
	}
	.note {
		margin: 24px 0 0;
		font-size: var(--fs-s);
		line-height: var(--lh-body);
		color: var(--t3);
	}

	/* ---- 骨架 ---- */
	.sk {
		display: grid;
		gap: 22px;
	}
	.sk i { /* unslop-anything-ignore decorative-pulse：这是骨架屏 */
		display: block;
		height: 20px;
		border-radius: var(--radius-xs);
		background: var(--bg-3);
		animation: pulse 1.6s var(--ease) infinite alternate; /* unslop-anything-ignore reduced-motion：layout.css 全站兜底 */
	}
	.sk i.card {
		height: 180px;
		border-radius: var(--radius);
	}
	@keyframes pulse {
		to {
			opacity: 0.45;
		}
	}

	@media (max-width: 900px) {
		.duties {
			grid-template-columns: minmax(0, 1fr);
		}
		/* 窄屏月历放到列表下面 */
		.cal {
			position: static;
		}
	}
	@media (max-width: 560px) {
		.row {
			grid-template-columns: 4.5em minmax(0, 1fr);
		}
		.date span {
			white-space: nowrap;
		}
		.side {
			grid-column: 2;
			flex-direction: row;
			align-items: baseline;
			gap: 16px;
		}
	}
</style>
