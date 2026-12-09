<script lang="ts">
	// 笔记库：服务器列表为准、并上这台电脑还没传完的课，按课名分组（规则在 lib/library/library.ts）。
	// 左栏是课（最后一组「还没归课」），右边是这门课的每一节；没归课的那几节每行能直接归到一门课。
	// 搜索只搜这台电脑上的字幕和全部标题，不上传。版式照 docs/design/redesign-20261208/a3-library.png。
	import { onMount, tick } from 'svelte';
	import SiteHeader from '#lib/ui/SiteHeader.svelte';
	import { api } from '#lib/api/index.ts';
	import { marksOf } from '#lib/env.ts';
	import { openStore, type LineStore } from '#lib/store/index.ts';
	import { renameCourse } from '#lib/after/rename.ts';
	import {
		dayParts,
		libraryOf,
		searchLibrary,
		type LibGroup,
		type LibItem,
		type LocalRow,
		type SearchLine,
		type ServerRow
	} from '#lib/library/library.ts';

	let store = $state<LineStore | null>(null);
	let local = $state<LocalRow[] | null>(null);
	let server = $state<ServerRow[] | null>(null);
	let serverErr = $state(false);
	let localErr = $state(false);

	const srvOf = (l: string): string | null => {
		try {
			const v = localStorage.getItem(`cl.srv.${l}`);
			return v && /^s_[0-9a-f]{12}$/.test(v) ? v : null;
		} catch {
			return null;
		}
	};

	async function loadServer() {
		const all: ServerRow[] = [];
		let before: string | undefined;
		// 一页 100 节，最多翻 5 页：够一个学期了
		for (let i = 0; i < 5; i++) {
			const r = await api.listSessions({ limit: 100, before });
			all.push(...r.sessions);
			if (!r.next_before || r.next_before === before) break;
			before = r.next_before;
		}
		return all;
	}
	async function loadLocal(s: LineStore) {
		const ms = await s.listSessions();
		return ms.map((m) => ({ session_id: m.session_id, course: m.course, started_at: m.started_at, ended_at: m.ended_at }));
	}
	async function reload() {
		const s = store;
		await Promise.all([
			loadServer()
				.then((r) => ((server = r), (serverErr = false)))
				.catch(() => ((server = []), (serverErr = true))),
			s
				? loadLocal(s)
						.then((r) => ((local = r), (localErr = false)))
						.catch(() => ((local = []), (localErr = true)))
				: Promise.resolve((local = []))
		]);
	}

	onMount(() => {
		openStore()
			.then((s) => (store = s))
			.catch(() => (store = null))
			.finally(() => void reload());
	});

	const ready = $derived(local !== null && server !== null);
	const groups = $derived<LibGroup[]>(ready ? libraryOf(server!, local!, srvOf) : []);
	const named = $derived(groups.filter((g) => g.course !== ''));
	const loose = $derived(groups.find((g) => g.course === '') ?? null);
	const everything = $derived(groups.flatMap((g) => g.items).sort((a, b) => b.at - a.at));
	const courseNames = $derived(named.map((g) => g.course));

	let mode = $state<'course' | 'time'>('course');
	/** 选中的课；'' = 还没归课。null = 跟着默认走（第一门课） */
	let picked = $state<string | null>(null);
	const selected = $derived(
		picked !== null && groups.some((g) => g.course === picked) ? picked : (named[0]?.course ?? (loose ? '' : null))
	);
	const group = $derived(groups.find((g) => g.course === selected) ?? null);
	const rows = $derived(mode === 'time' ? everything : (group?.items ?? []));

	function pick(c: string) {
		picked = c;
		mode = 'course';
		query = '';
	}

	// ---- 侧栏选中块：一块底色滑到选中的那门课（--move），不是每行各自变色 ----
	let listEl = $state<HTMLElement | null>(null);
	let sel = $state<{ y: number; h: number } | null>(null);
	$effect(() => {
		void selected;
		void mode;
		void groups.length;
		void tick().then(() => {
			const b = listEl?.querySelector<HTMLElement>('[aria-current="true"]');
			sel = b ? { y: b.offsetTop, h: b.offsetHeight } : null;
		});
	});

	// ---- 搜索：第一次敲字才去读这台电脑上的字幕 ----
	let query = $state('');
	let linesBy = $state<Record<string, SearchLine[]>>({});
	let indexing = $state(false);
	let indexed = false;
	$effect(() => {
		if (!query.trim() || indexed || !store || !local) return;
		indexed = true;
		indexing = true;
		const s = store;
		void Promise.all(
			local.map((l) =>
				s
					.linesOf(l.session_id)
					.then((ls) => [l.session_id, ls.map((x) => ({ seq: x.seq, en: x.en, zh: x.zh }))] as const)
					.catch(() => [l.session_id, []] as const)
			)
		).then((pairs) => {
			linesBy = Object.fromEntries(pairs);
			indexing = false;
		});
	});
	const hits = $derived(query.trim() ? searchLibrary(everything, (l) => linesBy[l], query) : []);

	// ---- 还没归课的一节：直接归到一门课 ----
	let filing = $state<Record<string, 'busy' | 'err'>>({});
	async function fileTo(it: LibItem, course: string) {
		if (!course || filing[it.id] === 'busy') return;
		filing[it.id] = 'busy';
		try {
			if (it.local && store) await renameCourse({ store, api, local_session_id: it.local, course });
			else if (it.server) await api.renameSession(it.server, course);
			delete filing[it.id];
			await reload();
		} catch {
			filing[it.id] = 'err';
		}
	}

	const marks = (it: LibItem) => (it.local ? marksOf(it.local).length : 0);
	const href = (it: LibItem, seq?: number) =>
		`/after?session=${encodeURIComponent(it.id)}${seq !== undefined ? `#l${seq}` : ''}`;
	const headline = $derived(
		group
			? `${group.items.length} 节，最近一节 ${dayParts(group.items[0].at, null).day}`
			: ''
	);
</script>

<svelte:head><title>笔记库 · ClassLive</title></svelte:head>

<div class="page">
	<SiteHeader current="library" />

	<main class="lib">
		<aside class="side" aria-label="课">
			<label class="search">
				<span class="vh">搜索笔记和字幕</span>
				<input
					type="search"
					placeholder="搜索笔记和字幕"
					bind:value={query}
					autocomplete="off"
					spellcheck="false"
					onkeydown={(e) => e.key === 'Escape' && (query = '')}
				/>
			</label>

			{#if !ready}
				<div class="sk side-sk" aria-hidden="true"><i></i><i></i><i></i></div>
			{:else if groups.length}
				<nav class="courses" bind:this={listEl}>
					{#if sel && mode === 'course' && !query.trim()}
						<span class="sel" style:transform={`translateY(${sel.y}px)`} style:height={`${sel.h}px`} aria-hidden="true"></span>
					{/if}
					{#each named as g (g.course)}
						<button
							type="button"
							class="course"
							aria-current={mode === 'course' && !query.trim() && selected === g.course ? 'true' : undefined}
							onclick={() => pick(g.course)}
						>
							<span class="name">{g.course}</span><span class="n">{g.items.length}</span>
						</button>
					{/each}
					{#if loose}
						<button
							type="button"
							class="course loose"
							aria-current={mode === 'course' && !query.trim() && selected === '' ? 'true' : undefined}
							onclick={() => pick('')}
						>
							<span class="name">还没归课</span><span class="n">{loose.items.length}</span>
						</button>
					{/if}
				</nav>
			{/if}
		</aside>

		<section class="body" aria-live="polite">
			{#if !ready}
				<div class="sk" aria-hidden="true"><i class="t"></i><i class="r"></i><i class="r"></i><i class="r"></i></div>
			{:else if query.trim()}
				<header class="head">
					<h1 class="q">搜「{query.trim()}」</h1>
					<p class="meta">
						{indexing ? '正在读这台电脑上的字幕…' : `${hits.length} 节`}
					</p>
				</header>
				<p class="scope">搜的是全部标题和这台电脑上的字幕；只在服务器上的课只搜标题。</p>
				{#if hits.length}
					<ol class="rows">
						{#each hits as h (h.item.id)}
							{@const d = dayParts(h.item.at, h.item.minutes)}
							<li class="row">
								<a class="when" href={href(h.item)}><b>{d.day}</b><span>{h.item.course || '还没归课'}</span></a>
								<a class="what" href={href(h.item, h.snip?.seq)}>
									<span class="title" class:none={!h.item.title}>{h.item.title || '这节还没有标题'}</span>
									{#if h.snip}
										<span class="snip">{h.snip.before}<mark>{h.snip.match}</mark>{h.snip.after}</span>
									{/if}
								</a>
								{#if h.count > 1}<span class="side-note">{h.count} 句提到</span>{/if}
							</li>
						{/each}
					</ol>
				{:else if !indexing}
					<p class="empty">没搜到。换个词试试，英文中文都行。</p>
				{/if}
			{:else if !groups.length}
				{#if serverErr}
					<h1 class="quiet">没读到你的课</h1>
					<p class="empty">
						服务器没连上{localErr ? '，这台电脑的记录也没读出来' : '，这台电脑上也没有存着的课'}。网络好了刷新一下；课都还在服务器上。
					</p>
				{:else}
					<h1 class="quiet">还没有课</h1>
					<p class="empty">上完第一节，字幕和笔记会按课放在这里。</p>
					<a class="btn" href="/">开始上课</a>
				{/if}
			{:else}
				<header class="head">
					{#if mode === 'time'}
						<h1>全部</h1>
						<p class="meta">{everything.length} 节</p>
					{:else if selected === ''}
						<h1>还没归课</h1>
						<p class="meta">{loose?.items.length ?? 0} 节，归到一门课后会一起出现在那门课里</p>
					{:else}
						<h1>{selected}</h1>
						<p class="meta">{headline}</p>
					{/if}
					<div class="seg" role="group" aria-label="排列方式">
						<button type="button" aria-pressed={mode === 'course'} onclick={() => (mode = 'course')}>按课</button>
						<button type="button" aria-pressed={mode === 'time'} onclick={() => (mode = 'time')}>按时间</button>
					</div>
				</header>

				{#if serverErr}
					<p class="notice" role="status">服务器没连上：下面只有这台电脑上的课，别的电脑上的课网络好了刷新就会出来。</p>
				{/if}

				{#key `${mode}:${selected}`}
					<ol class="rows">
						{#each rows as it, i (it.id)}
							{@const d = dayParts(it.at, it.minutes)}
							{@const m = marks(it)}
							<li class="row" style:--i={Math.min(i, 5)}>
								<a class="when" href={href(it)}><b>{d.day}</b><span>{d.sub}</span></a>
								<a class="what" href={href(it)}>
									<span class="title" class:none={!it.title}>{it.title || '这节还没有标题'}</span>
									{#if mode === 'time'}<span class="sub">{it.course || '还没归课'}</span>{/if}
								</a>
								<div class="state">
									{#if !it.course && courseNames.length}
										<label class="file">
											<span class="vh">把这节归到哪门课</span>
											<select
												disabled={filing[it.id] === 'busy'}
												onchange={(e) => fileTo(it, (e.currentTarget as HTMLSelectElement).value)}
											>
												<option value="" selected>归到…</option>
												{#each courseNames as c (c)}<option value={c}>{c}</option>{/each}
											</select>
										</label>
										{#if filing[it.id] === 'err'}<span class="err">没归上，再选一次</span>{/if}
									{:else if !it.course}
										<a class="side-note" href={href(it)}>去起名</a>
									{/if}
									{#if m}<span class="side-note">标了 {m} 处没听懂</span>{/if}
								</div>
							</li>
						{/each}
					</ol>
				{/key}
			{/if}
		</section>
	</main>
</div>

<style>
	.page {
		min-height: 100dvh;
		background: var(--bg);
		color: var(--t1);
		font-family: var(--cl-font);
	}
	.lib {
		--gutter: clamp(16px, 4vw, 56px);
		display: grid;
		grid-template-columns: 260px minmax(0, 1fr);
		gap: clamp(32px, 5vw, 80px);
		padding: clamp(24px, 6vh, 64px) var(--gutter) 64px;
		box-sizing: border-box;
	}

	/* ---- 侧栏 ---- */
	.side {
		position: sticky;
		top: 24px;
		align-self: start;
	}
	.search input {
		width: 100%;
		box-sizing: border-box;
		height: 44px;
		padding: 0 18px;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-pill);
		background: transparent;
		color: var(--t1);
		font: inherit;
		font-size: var(--fs-m);
		transition: border-color var(--fast) var(--ease);
	}
	/* 浏览器自带的清除叉是一颗粗白叉，和这页不搭；按 Esc 清空 */
	.search input::-webkit-search-cancel-button {
		appearance: none;
	}
	.search input::placeholder {
		color: var(--t3);
	}
	.search input:hover {
		border-color: var(--field-line-hover, var(--t3));
	}
	.search input:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 2px;
	}
	.courses {
		position: relative;
		display: flex;
		flex-direction: column;
		margin-top: 28px;
	}
	.sel {
		position: absolute;
		inset: 0 0 auto;
		border-radius: var(--radius-s);
		background: var(--bg-3);
		transition:
			transform var(--move) var(--ease),
			height var(--move) var(--ease);
	}
	.course {
		position: relative;
		display: flex;
		justify-content: space-between;
		align-items: baseline;
		gap: 12px;
		padding: 11px 16px;
		border: 0;
		border-radius: var(--radius-s);
		background: none;
		color: var(--t2);
		font: inherit;
		font-size: var(--fs-m);
		text-align: left;
		cursor: pointer;
		transition: color var(--fast) var(--ease);
	}
	.course:hover,
	.course[aria-current='true'] {
		color: var(--t1);
	}
	.course:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: -2px;
	}
	.course .name {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.course .n {
		color: var(--t3);
		font-size: var(--fs-s);
		font-variant-numeric: tabular-nums;
	}
	.course.loose {
		margin-top: 28px;
	}

	/* ---- 右边 ---- */
	.body {
		min-width: 0;
	}
	.head {
		display: flex;
		align-items: baseline;
		flex-wrap: wrap;
		gap: 8px 20px;
		margin-bottom: 20px;
	}
	.head h1 {
		margin: 0;
		font-size: var(--fs-display);
		font-weight: 700;
		line-height: var(--lh-tight);
		letter-spacing: -0.02em;
		overflow-wrap: anywhere;
	}
	.head h1.q {
		font-size: var(--fs-xl);
		font-weight: 500;
	}
	.meta {
		margin: 0;
		color: var(--t3);
		font-size: var(--fs-m);
		font-variant-numeric: tabular-nums;
	}
	.seg {
		display: inline-flex;
		margin-left: auto;
		padding: 4px;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-pill);
		align-self: center;
	}
	.seg button {
		padding: 7px 18px;
		border: 0;
		border-radius: var(--radius-pill);
		background: none;
		color: var(--t3);
		font: inherit;
		font-size: var(--fs-s);
		cursor: pointer;
		transition:
			color var(--fast) var(--ease),
			background-color var(--fast) var(--ease);
	}
	.seg button[aria-pressed='true'] {
		background: var(--bg-3);
		color: var(--t1);
	}
	.seg button:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 2px;
	}
	.seg button:active,
	.course:active,
	.btn:active {
		transform: scale(0.97);
	}
	.quiet {
		margin: 0;
		font-size: var(--fs-xl);
		font-weight: 500;
		color: var(--t2);
	}
	.empty,
	.scope,
	.notice {
		margin: 12px 0 0;
		max-width: 40em;
		color: var(--t3);
		font-size: var(--fs-m);
		line-height: var(--lh-body);
	}
	.scope {
		margin: -8px 0 8px;
		font-size: var(--fs-s);
	}
	.notice {
		margin: 0 0 8px;
		color: var(--t2);
	}
	.btn {
		display: inline-flex;
		margin-top: 24px;
		padding: 12px 24px;
		border-radius: var(--radius-pill);
		background: var(--t1);
		color: var(--bg);
		font-weight: 500;
		text-decoration: none;
		transition: transform var(--fast) var(--ease);
	}
	.btn:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 3px;
	}

	.rows {
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.row {
		display: grid;
		grid-template-columns: 9.5em minmax(0, 1fr) auto;
		gap: 4px clamp(16px, 3vw, 40px);
		align-items: start;
		padding: 26px 0;
		animation: rowin var(--move) var(--ease) backwards;
		animation-delay: calc(var(--i, 0) * 40ms);
	}
	.row + .row {
		border-top: 1px solid var(--line);
	}
	@keyframes rowin {
		from {
			opacity: 0;
		}
	}
	.row a {
		color: inherit;
		text-decoration: none;
	}
	.when {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-variant-numeric: tabular-nums;
	}
	.when b {
		font-size: var(--fs-m);
		font-weight: 500;
		color: var(--t2);
	}
	.when span {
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
		transition: color var(--fast) var(--ease);
	}
	.title.none {
		font-weight: 500;
		color: var(--t3);
	}
	.row:hover .title {
		color: var(--t1);
	}
	.what:hover .title.none {
		color: var(--t2);
	}
	.what:focus-visible,
	.when:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 4px;
		border-radius: var(--radius-xs);
	}
	.sub,
	.snip {
		color: var(--t3);
		font-size: var(--fs-m);
		line-height: var(--lh-body);
	}
	.snip mark {
		background: none;
		color: var(--t1);
		font-weight: 500;
	}
	.state {
		display: flex;
		flex-direction: column;
		align-items: flex-end;
		gap: 6px;
		text-align: right;
	}
	.side-note {
		color: var(--t3);
		font-size: var(--fs-s);
		font-variant-numeric: tabular-nums;
		white-space: nowrap;
	}
	a.side-note:hover {
		color: var(--t1);
	}
	.err {
		color: var(--t2);
		font-size: var(--fs-s);
	}
	.file {
		position: relative;
		display: inline-flex;
	}
	/* 收起箭头自己画：系统那颗在深色底上是另一种灰 */
	.file::after {
		content: '';
		position: absolute;
		right: 14px;
		top: 50%;
		width: 6px;
		height: 6px;
		border-right: 1.5px solid var(--t3);
		border-bottom: 1.5px solid var(--t3);
		transform: translateY(-70%) rotate(45deg);
		pointer-events: none;
	}
	.file select {
		appearance: none;
		height: 36px;
		padding: 0 34px 0 16px;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-pill);
		background: var(--bg);
		color: var(--t1);
		font: inherit;
		font-size: var(--fs-s);
		cursor: pointer;
	}
	.file select:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 2px;
	}
	.file select:disabled {
		color: var(--t3);
		cursor: progress;
	}

	/* ---- 骨架：形状和成品一样 ---- */
	.sk {
		display: grid;
		gap: 22px;
	}
	.sk i {
		display: block;
		height: 20px;
		border-radius: var(--radius-xs);
		background: var(--bg-3);
		animation: pulse 1.6s var(--ease) infinite alternate;
	}
	.sk .t {
		width: 40%;
		height: 56px;
		margin-bottom: 18px;
	}
	.sk .r {
		height: 64px;
	}
	.side-sk {
		margin-top: 28px;
		gap: 10px;
	}
	.side-sk i {
		height: 40px;
	}
	@keyframes pulse {
		to {
			opacity: 0.45;
		}
	}
	.vh {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}

	/* 窄屏：课变成上面一行横着滑的课名，每节一行变两行 */
	@media (max-width: 760px) {
		.lib {
			grid-template-columns: minmax(0, 1fr);
			gap: 24px;
		}
		.side {
			position: static;
		}
		.courses {
			flex-direction: row;
			overflow-x: auto;
			margin-top: 16px;
			scrollbar-width: none;
			/* 右边缘渐隐：告诉人还能往右滑 */
			mask-image: linear-gradient(to right, #000 calc(100% - 32px), transparent);
		}
		.sel {
			display: none;
		}
		.course {
			flex: none;
			padding: 8px 14px;
		}
		.course[aria-current='true'] {
			background: var(--bg-3);
		}
		.course.loose {
			margin: 0 0 0 12px;
		}
		.seg {
			margin-left: 0;
		}
		.row {
			grid-template-columns: minmax(0, 1fr);
			padding: 20px 0;
		}
		.when {
			flex-direction: row;
			gap: 10px;
		}
		.state {
			align-items: flex-start;
			text-align: left;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.sk i {
			animation: none;
		}
	}
</style>
