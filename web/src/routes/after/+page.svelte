<script lang="ts">
	import { mmss } from '#lib/time.ts';
	import Segmented, { type SegItem } from '#lib/ui/Segmented.svelte';
	// 课后页：这节课的双语字幕（从本机 IndexedDB 读）+ 下载 + 起名。`?session=` 指定一节；不给就列出本机存着的课。
	// 默认深色（和上课页同一个面，Owen 2026-11-19），可切亮色。课名可以下课再起：起名时把这节用过的术语并进那门课。
	// 课后 AI 笔记由服务端 runner 跑：下课后轮询会话状态，出了就在「笔记」页里读（sandbox iframe）；
	// 没出之前先给这节课的实时总结（服务端每 20 s 写的那份章节）垫着。服务端会话号存在 `cl.srv.<本机会话 id>`。
	import { onDestroy, onMount, tick } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { resolveSession } from '#lib/library/library.ts';
	import { fetchRemote } from '#lib/library/remote.ts';
	import SiteHeader from '#lib/ui/SiteHeader.svelte';
	import { openStore, type Line, type LineStore, type SessionMeta } from '#lib/store/index.ts';
	import { marksOf, clearLocalMarks, courseLabel, serverIdOf } from '#lib/env.ts';
	import * as storage from '#lib/store/local.ts';
	import { api } from '#lib/api/index.ts';
	import { needsBackfill } from '#lib/after/backfill.ts';
	import { backfillSession } from '#lib/after/backfill-session.ts';
	import { renameCourse, retryPendingRenames, COURSE_MAX } from '#lib/after/rename.ts';
	import { downloadMarkdown, downloadNoteHtml as saveNoteHtml, noteTitle } from '#lib/after/export.ts';
	import { createTelemetry, type Telemetry } from '#lib/telemetry/index.ts';
	import { ApiError, isServerSessionId, type LiveSummary } from '#lib/api/index.ts';
	import { watchNote, type NoteStatus } from '#lib/after/note-watch.ts';
	import ChapterList from '#lib/ui/ChapterList.svelte';
	import NameAsk from '#lib/after/NameAsk.svelte';
	import { matchSession, rejectCourse, saveCourseMeta, type EndMatch } from '#lib/course/end-match.ts';
	import NoteFrame from '#lib/ui/NoteFrame.svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import Orb from '#lib/companion/Orb.svelte';
	import Panel from '#lib/companion/Panel.svelte';
	import Thread from '#lib/companion/Thread.svelte';
	import Composer from '#lib/companion/Composer.svelte';
	import { AskThread } from '#lib/companion/ask-thread.svelte.ts';
	import { END_LINE, PEEK_MODE_KEY, parsePeekMode } from '#lib/companion/orb.ts';
	import { askEnabled } from '#lib/ai/flag.ts';
	import { seqFromHash } from '#lib/record/jump.ts';

	let store = $state<LineStore | null>(null);
	let sessions = $state<SessionMeta[]>([]);
	let lines = $state<Line[]>([]);
	let meta = $state<SessionMeta | null>(null);
	let loaded = $state(false);
	let slow = $state(false);
	/** 这节只在服务器上（换了电脑 / 清过浏览器）：字幕从服务器读，只读，不补译、不在这台电脑上改名 */
	let remote = $state(false);
	/** 本机没有、服务器也没拿到 */
	let remoteErr = $state(false);
	const sid = $derived(page.url.searchParams.get('session') ?? '');
	// 标记按本机会话 id 存；地址里可能是服务器 id，所以优先用反查出的本机 id
	const marked = $derived.by(() => {
		const id = meta && !remote ? meta.session_id : sid;
		return new Set(id ? marksOf(id) : []);
	});
	const markedLines = $derived(lines.filter((l) => marked.has(l.seq)));

	let theme = $state<'dark' | 'light'>('dark');
	function toggleTheme() {
		theme = theme === 'dark' ? 'light' : 'dark';
		storage.set('cl.afterTheme', theme);
	}

	const day = (ms: number) =>
		new Date(ms).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
	const minutes = (m: SessionMeta) => (m.ended_at ? Math.max(1, Math.round((m.ended_at - m.started_at) / 60000)) : null);
	/** 「11/18 04:43 · 52 分钟」—— 拼成一串，免得模板里块边界吃掉空格 */
	const when = (m: SessionMeta) => [day(m.started_at), minutes(m) ? `${minutes(m)} 分钟` : ''].filter(Boolean).join(' · ');

	/** 第几次读：列表里 A → B 连点时，A 那次晚回来的结果不许盖掉 B（2026-12-02 审查） */
	let loadGen = 0;
	async function load(id: string) {
		if (!store) return;
		const my = ++loadGen;
		// 换课先清：不然新课读完之前还显示上一节的标题和字幕，这时点「下载」拿到的是上一节
		loaded = false;
		meta = null;
		lines = [];
		remote = false;
		remoteErr = false;
		match = null; // 上一节的认课结果不许带到这一节
		let all: SessionMeta[] = [];
		try {
			all = await store.listSessions();
		} catch {
			// 本机库读不出（被清 / 关了）：当本机什么都没有，下面照样去服务器找
		}
		if (my !== loadGen) return;
		sessions = all;
		// 地址里的可能是服务器 id（首页「最近的笔记」、笔记库里只在服务器的课）：先反查本机那份
		const r = id ? resolveSession(id, all, serverIdOf) : { local: null, server: null };
		try {
			if (r.local) {
				const m = all.find((s) => s.session_id === r.local) ?? null;
				const ls = m ? await store.linesOf(m.session_id) : [];
				if (my !== loadGen) return;
				meta = m;
				lines = ls;
			} else if (isServerSessionId(r.server)) {
				const got = await fetchRemote(api, r.server);
				if (my !== loadGen) return;
				meta = got.meta;
				lines = got.lines;
				remote = true;
			}
		} catch {
			if (my !== loadGen) return;
			remoteErr = !r.local;
		}
		loaded = true;
	}

	onMount(() => {
		jumpSeq = seqFromHash(location.hash);
		if (jumpSeq !== null) pickView('lines'); // 带句号进来 = 要看字幕；笔记好了也别替他切回去
		const t = storage.get('cl.afterTheme');
		if (t === 'light' || t === 'dark') theme = t;
		// 读本机一般几十毫秒；5 秒还没好多半是浏览器存储卡住了，说一声
		const slowTimer = setTimeout(() => (slow = true), 5000);
		openStore()
			.then((s) => {
				store = s; // 读数据由下面的 $effect 接手（store / sid 变了都重读）
			})
			.catch(() => {
				// openStore 自己会退回内存实现；真走到这里只当「本机什么都没有」
				loaded = true;
			})
			.finally(() => clearTimeout(slowTimer));
		// 上次没改成的服务端课名：网络回来了就补上，不打扰
		void retryPendingRenames(api).catch(() => {});
		return () => clearTimeout(slowTimer);
	});

	$effect(() => {
		// 不带 ?session= 的老链接（以前这里列本机的课）：课都在笔记库了
		if (!sid) {
			void goto('/library', { replaceState: true });
			return;
		}
		void load(sid);
	});

	// ⭐ 2026-11-30 课后补译（lib/after/backfill.ts 文件头）：课上没来得及译 / 译失败的句子，到这里再译。
	// 只补已下课的课（还在上的那节由上课页自己译）；每个会话每次打开页面只跑一轮。
	let fillNote = $state('');
	let filling = $state(false);
	let filledFor = '';
	$effect(() => {
		const s = store;
		const m = meta;
		if (!s || !m || remote || !m.ended_at || filledFor === m.session_id) return;
		if (!needsBackfill(lines).length) return;
		filledFor = m.session_id;
		void runBackfill(s, m, lines.slice());
	});

	async function runBackfill(s: LineStore, m: SessionMeta, snap: Line[]) {
		filling = true;
		fillNote = `有 ${needsBackfill(snap).length} 句课上没来得及译，正在补译…`;
		try {
			const r = await backfillSession({
				store: s,
				meta: m,
				lines: snap,
				onSaved: (seq, zh) => {
					if (meta?.session_id === m.session_id) lines = lines.map((l) => (l.seq === seq && !l.zh ? { ...l, zh } : l));
				},
				onProgress: (done, all) => (fillNote = `正在补译课上没来得及译的句子：${done} / ${all}`)
			});
			fillNote = r.failed
				? `补上了 ${r.filled} 句，还有 ${r.failed} 句没译出（多半是网络问题，下次打开这页会再试）。`
				: `课上没来得及译的 ${r.filled} 句已经补上了。`;
		} catch {
			fillNote = '补译没成功，下次打开这页会再试。';
		} finally {
			filling = false;
		}
	}

	// 起名：没起过名的课标题处直接是输入框；起过的点「改名」才出来
	let naming = $state(false);
	let nameDraft = $state('');
	let nameBusy = $state(false);
	let nameNote = $state('');
	const unnamed = $derived(!!meta && !remote && !meta.course.trim());
	function startNaming() {
		nameDraft = meta?.course.trim() ?? '';
		nameNote = '';
		naming = true;
	}
	// 下课认课（NameAsk）：按内容比对的结果。null = 还没算 / 没算成，就只给名字框。
	// 比对在浏览器算（lib/course/end-match.ts），只对已传上服务器、还没起名、这台电脑没跳过的节算一次。
	let match = $state<EndMatch | null>(null);
	let matchedFor = '';
	// 「先不起名」：这台电脑上这节不再问（不自动归课，Owen 12-09）；标题处留「改名」能再起
	let skipped = $state<Record<string, true>>({});
	onMount(() => {
		skipped = storage.getJSON<Record<string, true>>('cl.nameskip', {});
	});
	function skipName() {
		if (!meta) return;
		// 跳过不归课，只把候选存下（Owen 12-09）：以后笔记库能拿来建议
		const cands = match && match.tier !== 'none' ? match.candidates.map((c) => c.course) : [];
		if (serverId && cands.length) void saveCourseMeta(serverId, { course_suggest: cands }).catch(() => {});
		skipped = { ...skipped, [meta.session_id]: true };
		storage.setJSON('cl.nameskip', skipped); // 存不了就只这一次不问
	}
	const askName = $derived(!!meta && unnamed && !naming && !skipped[meta.session_id]);
	async function nameAs(course: string, lecture: string | null) {
		if (!store || !meta) return;
		nameDraft = course;
		try {
			await doRename();
			// 讲次（L10.1 / 第3讲）记成这节的副标题；记不上不挡起名
			if (lecture && serverId) void saveCourseMeta(serverId, { lecture }).catch(() => {});
		} catch (e) {
			nameNote = ''; // NameAsk 自己在框下面显示这条错
			throw e;
		}
	}
	async function submitName(e: SubmitEvent) {
		e.preventDefault();
		await doRename().catch(() => {});
	}
	async function doRename() {
		if (!store || !meta || nameBusy) return;
		nameBusy = true;
		nameNote = '';
		try {
			const r = await renameCourse({ store, api, local_session_id: meta.session_id, course: nameDraft });
			naming = false;
			await load(sid);
			nameNote = [
				r.addedTerms ? `${r.addedTerms} 个术语已存进这门课。` : '',
				r.serverQueued ? '服务器那边这次没改成，联网后会自动补上。' : ''
			]
				.filter(Boolean)
				.join('');
		} catch (err) {
			nameNote = err instanceof Error ? err.message : String(err);
			throw err;
		} finally {
			nameBusy = false;
		}
	}


	// 下载只两样（Owen 12-09）：字幕和翻译 = Markdown，笔记 = HTML。每次下载记一条遥测，看大家下不下、下哪样
	let tel: Telemetry | null = null;
	// 离开课后页就停：不停的话 30 s 定时器和 pagehide 监听一直挂着，每进一次课后页叠一份
	onDestroy(() => tel?.stop());
	function track(type: string, data: Record<string, unknown>) {
		try {
			tel ??= createTelemetry({ sessionId: serverId ?? undefined });
			tel.track(type, { session_id: serverId ?? meta?.session_id ?? '', source: remote ? 'server' : 'local', ...data });
			void tel.flush();
		} catch {
			/* 遥测出错不挡界面 */
		}
	}
	const trackDownload = (kind: 'lines' | 'note', fmt: 'md' | 'html') => track('download', { kind, fmt });
	// 打开课后页记一次（Owen 12-10 ③）：等笔记状态定下来（不再是 loading）再发，has_note 才准；每节只记一次
	let viewedFor = '';
	$effect(() => {
		if (!meta || noteStatus === 'loading' || viewedFor === meta.session_id) return;
		viewedFor = meta.session_id;
		track('after_view', { has_note: noteStatus === 'done' });
	});

	function downloadLines() {
		downloadMarkdown(meta, lines, marked);
		trackDownload('lines', 'md');
	}

	// ---- 课后笔记（状态机在 lib/after/note-watch.ts，这里只把它接到界面上）----
	const serverId = $derived(meta ? (remote ? meta.session_id : serverIdOf(meta.session_id)) : null);
	$effect(() => {
		const id = serverId;
		if (!askName || !id || !lines.length || matchedFor === id) return;
		matchedFor = id;
		const en = lines.map((l) => l.en);
		const chapters = noteSummary?.chapters.map((c) => c.title) ?? [];
		void matchSession({ serverId: id, lines: en, chapters }).then((m) => {
			if (matchedFor === id) match = m;
		});
	});
	function rejectMatch(course: string) {
		if (serverId) void rejectCourse(serverId, course).catch(() => {});
	}
	const hasMeta = $derived(!!meta);
	let noteStatus = $state<NoteStatus>('loading');
	let noteHtml = $state('');
	let noteSummary = $state<LiveSummary | null>(null);
	let noteError = $state('');
	/** failed 时「再试一次」还能点几次（服务端给，P2a） */
	let noteRetriesLeft = $state(0);
	/** 任务排上的时刻（毫秒）：写笔记那几分钟显示「已等 N 分钟」 */
	let noteQueuedAt = $state<number | null>(null);
	type View = 'note' | 'lines';
	let view = $state<View>('note');
	/** 用户自己点过「字幕」就别再替他切回来 */
	let viewPicked = false;
	function pickView(v: View) {
		view = v;
		viewPicked = true;
	}
	// ⭐ 从别处带 `#l<句号>` 进来（课前回顾「上节原话」，lib/record/jump.ts）：字幕是异步读的，浏览器自己的锚点
	//   跳转那时还没有那一行 —— 进页就切到「字幕」（onMount），读完再滚到那句、底色标出来。每节每个句号只跳一次。
	let jumpSeq = $state<number | null>(null);
	let jumpedFor = '';
	$effect(() => {
		const n = jumpSeq;
		if (n === null || !loaded || !lines.length || jumpedFor === `${sid}#${n}`) return;
		jumpedFor = `${sid}#${n}`;
		if (!lines.some((l) => l.seq === n)) return;
		void tick().then(() => document.getElementById(`l${n}`)?.scrollIntoView({ block: 'center' }));
	});
	/** 问答默认关（lib/ai/flag.ts）：`?ask=1` 打开并记住。关着时面板里只有章节和标记 */
	const askOn = $derived(askEnabled(page.url.searchParams));
	const viewItems: SegItem<View>[] = [
		{ value: 'note', id: 'tab-note', controls: 'panel-note' },
		{ value: 'lines', id: 'tab-lines', controls: 'panel-lines' }
	];
	/** 问不了的原因（null = 能问）。只认服务器上有逐句的课（v0 第一刀） */
	const askBlocked = $derived(
		!serverId
			? '这节没传到服务器，字幕只在这台电脑上，暂时不能问。'
			: noteStatus === 'gone'
				? '这节课在服务器上已经删除，问不了。字幕还在这台电脑上。'
				: noteStatus === 'missing'
					? '服务器上找不到这节课（多半是换过通行码），问不了。'
					: null
	);
	/** 面板里点出处 / 章节 / 标记：切到字幕、滚到那句并标出来（同 #l<句号> 进来那条路）；窄屏先收起抽屉 */
	function jumpTo(seq: number) {
		if (!wide.current) panel = false;
		jumpedFor = '';
		jumpSeq = seq;
		pickView('lines');
	}

	// ---- 伴学面板（lib/companion/Panel.svelte，同上课页那个）：章节 → 你的问答；筛「我的标记」。右下角的团子点开 ----
	// 宽屏贴右边一列（页面让出 --rail-w），窄屏底部抽屉。面板开着时团子收起，标题里那只顶替它
	const wide = new MediaQuery('min-width: 861px');
	let panel = $state(false);
	type PanelTab = 'all' | 'marks';
	let panelTab = $state<PanelTab>('all');
	const panelTabs: SegItem<PanelTab>[] = [{ value: 'all' }, { value: 'marks' }];
	const thread = new AskThread({ surface: 'after', track });
	let composer = $state<ReturnType<typeof Composer>>();
	let draft = $state('');
	/** 面板第一次打开才读本机问答（IndexedDB）；之后跟着这节课换 */
	let threadOn = $state(false);
	$effect(() => {
		if (!threadOn || !askOn) return;
		void thread.use(askBlocked ? null : serverId);
	});
	// 下课冒泡（§3 第三个开口点，接 P2a「笔记点了才生成」）：从上课页下课过来（?from=class）、这节还没要笔记 → 团子说一次。
	// 冒不冒照小球的设置（「更多」里那三档，记在本机）；走同一个 peekPolicy
	let orb = $state<ReturnType<typeof Orb>>();
	const peekMode = parsePeekMode(storage.get(PEEK_MODE_KEY));
	let endSaid = false;
	$effect(() => {
		if (endSaid || !orb || noteStatus !== 'skipped' || page.url.searchParams.get('from') !== 'class') return;
		endSaid = true;
		orb.say('end', END_LINE);
	});
	function openPanel() {
		panel = true;
		panelTab = 'all';
		if (!threadOn) track('hub_open', { surface: 'after' });
		threadOn = true;
	}
	function closePanel() {
		panel = false;
		void tick().then(() => document.querySelector<HTMLElement>('.orb-slot .me button')?.focus());
	}

	/** 笔记点了才生成（Owen 12-17 P2a）：下课只收尾，这里要笔记 = 再下课一次（level std）。
	 *  服务端只在还没有任务、或上一条失败且还能重试时建一条；钱包空了回 402（照常显示生成卡 + 一句原因），再从头轮询 */
	let askAgain = $state(0);
	let asking = $state(false);
	async function wantNote() {
		if (!serverId || asking) return;
		asking = true;
		noteError = '';
		try {
			await api.endSession(serverId, { ended_at: Date.now(), lines_total: lines.length, level: 'std', marks: [...marked] });
			askAgain += 1;
		} catch (e) {
			noteError = e instanceof ApiError && e.reason === 'wallet_empty' ? e.message : '没连上服务器，等会儿再点一次';
		} finally {
			asking = false;
		}
	}
	$effect(() => {
		const id = serverId;
		void askAgain;
		noteHtml = '';
		noteSummary = null;
		noteError = '';
		if (!hasMeta) return;
		if (!id) {
			noteStatus = 'none';
			if (!viewPicked) view = 'lines';
			return;
		}
		noteStatus = 'loading';
		const w = watchNote(api, id, (st) => {
			noteError = st.error;
			const v = st.value;
			// 一次都没拿到就失败（断网）：别一直转圈，按「还没出」说，底下再挂一句连不上
			if (!v) {
				if (st.error && noteStatus === 'loading') noteStatus = 'waiting';
				return;
			}
			noteStatus = v.status;
			noteRetriesLeft = v.retriesLeft ?? 0;
			noteQueuedAt = v.queuedAt ?? null;
			if (v.html) noteHtml = v.html;
			if (v.summary) noteSummary = v.summary;
		});
		return () => w.stop();
	});
	// 写笔记时「已等 N 分钟」：30 s 走一格，不写了就停
	let nowMs = $state(Date.now());
	$effect(() => {
		if (!noteQueuedAt) return;
		nowMs = Date.now();
		const t = setInterval(() => (nowMs = Date.now()), 30_000);
		return () => clearInterval(t);
	});
	const waitedMin = $derived(noteQueuedAt ? Math.max(0, Math.floor((nowMs - noteQueuedAt) / 60_000)) : null);
	// 笔记真出现在屏幕上记一次（P2a 量具）：after_view 只在进页时记，人在页上等到笔记出来它不会再记
	let shownFor = '';
	$effect(() => {
		if (!meta || noteStatus !== 'done' || !noteHtml || view !== 'note' || shownFor === meta.session_id) return;
		shownFor = meta.session_id;
		track('note_shown', {});
	});
	function downloadNoteHtml() {
		if (!noteHtml) return;
		saveNoteHtml(meta, noteHtml);
		trackDownload('note', 'html');
	}
	const noteWorking = $derived(noteStatus === 'loading' || noteStatus === 'waiting' || noteStatus === 'writing');
</script>

<svelte:head><title>{meta ? `${courseLabel(meta.course)} · 课后` : '我的课'} · ClassLive</title></svelte:head>

<div class={['page', { 'with-panel': panel && wide.current }]} data-surface={theme === 'light' ? 'light' : undefined}>
	<div class="head-row">
		<SiteHeader current="library" />
		<button
			class="theme"
			type="button"
			onclick={toggleTheme}
			aria-label={theme === 'dark' ? '换成亮色' : '换成深色'}
			title={theme === 'dark' ? '换成亮色' : '换成深色'}
		>
			{#if theme === 'dark'}
				<svg viewBox="0 0 16 16" aria-hidden="true"
					><circle cx="8" cy="8" r="3" /><path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1" /></svg
				>
			{:else}
				<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M13 9.6A5.5 5.5 0 0 1 6.4 3a5.5 5.5 0 1 0 6.6 6.6Z" /></svg>
			{/if}
		</button>
	</div>

	<main class="wrap">
		{#if store && !store.persistent}
			<p class="notice" role="status">这个浏览器不让网页存东西，关掉标签页字幕就没了。先下载一份。</p>
		{/if}

		{#if !loaded}
			<p class="muted" role="status">{slow ? '读本机记录比平时慢，刷新一下试试。' : '正在读本机记录…'}</p>
		{:else if sid && !meta}
			<header class="head">
				{#if remoteErr}
					<h1 class="serif">这节课没读到</h1>
					<p class="muted">这台电脑上没有这节，去服务器取也没成功。网络好了刷新一下；课都还在。</p>
				{:else}
					<h1 class="serif">找不到这节课</h1>
					<p class="muted">这台电脑上没有，服务器上也没有。可能换过通行码，或者已经删掉了。</p>
				{/if}
				<div class="actions"><a class="btn" href="/library">回笔记库</a></div>
			</header>
		{:else if sid && meta}
			<header class="head">
				{#if askName}
					<NameAsk {match} maxlength={COURSE_MAX} onname={nameAs} onreject={rejectMatch} onskip={skipName} />
				{:else if naming}
					<form class="name" onsubmit={submitName}>
						<label for="course-name">{unnamed ? '给这节课起个名' : '改课名'}</label>
						<div class="name-row">
							<!-- svelte-ignore a11y_autofocus -->
							<input
								id="course-name"
								autocomplete="off"
								spellcheck="false"
								maxlength={COURSE_MAX}
								placeholder="如 ECON10770"
								bind:value={nameDraft}
								autofocus={naming}
							/>
							<button class="btn primary" type="submit" disabled={nameBusy || !nameDraft.trim()}>{nameBusy ? '正在存…' : '存'}</button>
							{#if naming}<button class="btn quiet" type="button" onclick={() => (naming = false)}>取消</button>{/if}
						</div>
						<p class="hint">这节用过的术语会一起存进这门课。</p>
					</form>
				{:else}
					<h1>{courseLabel(meta.course)}</h1>
				{/if}
				<p class="muted meta-line">
					{when(meta)} · {lines.length} 句
					{#if !askName && !naming && !remote}· <button class="link" type="button" onclick={startNaming}>{unnamed ? '起名' : '改名'}</button>{/if}
				</p>
				{#if nameNote}<p class="hint" role="status">{nameNote}</p>{/if}
				{#if fillNote}<p class="hint" role="status">{fillNote}</p>{/if}
				<p class="hint">
					{serverId
						? '测试期间字幕、翻译、笔记和录音都存在服务器上，测试结束后统一删除；需要的话可以随时下载，也可以申请删除所有数据。'
						: '这节没传到服务器，字幕只在这台电脑的浏览器里；需要的话可以随时下载。'}
				</p>
			</header>

			<div class="viewbar">
				<Segmented role="tablist" label="看哪一样" items={viewItems} value={view} onchange={pickView}>
					{#snippet item(it)}
						{#if it.value === 'note'}笔记{#if noteWorking && serverId}<span class="busy" aria-label="正在写"></span>{/if}
						{:else}字幕<span class="n">{lines.length}</span>{/if}
					{/snippet}
				</Segmented>
				<div class="actions">
					<button class="btn" type="button" onclick={downloadLines} disabled={lines.length === 0}>下载字幕和翻译</button>
					<button class="btn" type="button" onclick={downloadNoteHtml} disabled={noteStatus !== 'done' || !noteHtml}>下载笔记</button>
					<a class="btn quiet" href="/">再上一节</a>
				</div>
			</div>

			<div class="panel-note" id="panel-note" role="tabpanel" aria-labelledby="tab-note" hidden={view !== 'note'}>
				{#if noteStatus === 'done' && noteHtml}
					<NoteFrame html={noteHtml} dark={theme === 'dark'} title={noteTitle(meta)} />
				{:else if noteStatus === 'none' || noteStatus === 'missing' || noteStatus === 'gone'}
					<div class="state">
						<h2>{noteStatus === 'gone' ? '这节课在服务器上已经删除' : '这节课没有笔记'}</h2>
						<p class="muted">
							{noteStatus === 'gone'
								? '笔记跟着服务器上的数据一起删了。字幕还在这台电脑上。'
								: noteStatus === 'missing'
									? '服务器上找不到这节课，多半是换过通行码。字幕还在这台电脑上，可以下载。'
									: '笔记要服务器整理，这节课没传上去（开课时网络不通，或这个浏览器不让存）。字幕都在这台电脑上，可以下载。'}
						</p>
						<div class="state-actions"><button class="btn" type="button" onclick={() => pickView('lines')}>看字幕</button></div>
					</div>
				{:else if noteStatus === 'skipped'}
					<div class="state">
						<h2>这节还没有笔记</h2>
						<p class="muted">点一下，服务器把整节课整理成速览、知识点、例题、自测。一般 5–15 分钟，可以先关掉页面，好了再回来看。</p>
						<div class="state-actions">
							<button class="btn primary" type="button" onclick={wantNote} disabled={asking}>{asking ? '正在排队…' : '生成笔记'}</button>
							<button class="btn quiet" type="button" onclick={() => pickView('lines')}>看字幕</button>
						</div>
						{#if noteError}<p class="hint" role="alert">{noteError}</p>{/if}
					</div>
				{:else if noteStatus === 'failed'}
					<div class="state">
						<h2>笔记没写成</h2>
						<p class="muted">
							服务器整理笔记那一步没跑完。{noteRetriesLeft > 0 ? '可以再试一次；' : ''}字幕都在，可以下载{noteSummary?.chapters.length ? '，下面是课上的实时总结' : ''}。
						</p>
						<div class="state-actions">
							{#if noteRetriesLeft > 0}
								<button class="btn primary" type="button" onclick={wantNote} disabled={asking}>{asking ? '正在排队…' : '再试一次'}</button>
							{/if}
							<button class="btn quiet" type="button" onclick={() => pickView('lines')}>看字幕</button>
						</div>
						{#if noteError}<p class="hint" role="alert">{noteError}</p>{/if}
					</div>
				{:else}
					<div class="state writing" aria-live="polite">
						<div class="track" aria-hidden="true"><span></span></div>
						<h2>{noteStatus === 'writing' ? '笔记正在写' : noteStatus === 'loading' ? '正在问服务器…' : '笔记排上队了'}</h2>
						<p class="muted">
							服务器把整节课的字幕整理成笔记：速览、知识点、例题、自测。{waitedMin !== null ? `已等 ${waitedMin} 分钟，` : ''}一般 5–15 分钟，好了这里自动出来，不用刷新，也可以先关掉页面晚点再来。
						</p>
						{#if noteError}<p class="hint">这会儿连不上服务器，稍后自动再试。</p>{/if}
					</div>
				{/if}

				{#if noteStatus !== 'done' && noteSummary?.chapters.length}
					<div class="interim">
						<h2>课上的实时总结 <span class="muted">· {noteSummary.chapters.length} 章</span></h2>
						<ChapterList chapters={noteSummary.chapters} ended />
					</div>
				{/if}
			</div>

			<div class="body" id="panel-lines" role="tabpanel" aria-labelledby="tab-lines" hidden={view !== 'lines'} class:has-marks={markedLines.length > 0}>
				{#if markedLines.length}
					<aside class="marked" aria-label="没听懂的地方">
						<h2>没听懂的地方 · {markedLines.length}</h2>
						<ol>
							{#each markedLines as l (l.seq)}
								<li><a href={`#l${l.seq}`}><span class="t">{mmss(l.t_s)}</span><span>{l.zh || l.en}</span></a></li>
							{/each}
						</ol>
					</aside>
				{/if}

				{#if lines.length === 0}
					<p class="muted">这节课没有存下字幕（可能开课后老师还没开口就下课了）。</p>
				{:else}
					<ol class="lines">
						{#each lines as l (l.seq)}
							<li id={`l${l.seq}`} class:flag={marked.has(l.seq)} class:jump={jumpSeq === l.seq}>
								<span class="t">{mmss(l.t_s)}</span>
								<div>
									<p class="en">{l.en}</p>
									<p class="zh">{l.zh || (filling ? '（正在补译…）' : '（这句没译出）')}</p>
								</div>
							</li>
						{/each}
					</ol>
				{/if}
			</div>
		{/if}
	</main>

	{#if meta}
		{#if panel}
			<Panel
				label="这节课"
				face={thread.busy ? 'searching' : 'listening'}
				active={thread.busy}
				filter={{ items: panelTabs, value: panelTab, onchange: (v) => (panelTab = v), item: panelTabLabel }}
				onclose={closePanel}
			>
				{#snippet body()}
					<div class="tl">
						{#if panelTab === 'marks'}
							{#if markedLines.length}
								<ol class="tl-marks">
									{#each markedLines as l (l.seq)}
										<li>
											<button type="button" onclick={() => jumpTo(l.seq)}><span class="t">{mmss(l.t_s)}</span><span>{l.zh || l.en}</span></button>
										</li>
									{/each}
								</ol>
							{:else}
								<p class="tl-hint">这节课上没有标记。上课时点一下哪句字幕（或按 M），会列在这里。</p>
							{/if}
						{:else}
							<section class="tl-sec" aria-label="章节">
								<h3>章节{#if noteSummary?.chapters.length}<span class="n">{noteSummary.chapters.length}</span>{/if}</h3>
								{#if noteSummary?.chapters.length}
									<ChapterList
										chapters={noteSummary.chapters}
										ended
										timeOf={(seq) => {
											const l = lines.find((x) => x.seq === seq);
											return l ? mmss(l.t_s) : null;
										}}
										canJump={(seq) => lines.some((x) => x.seq === seq)}
										onjump={jumpTo}
									/>
								{:else}
									<p class="tl-hint">这节课没有实时总结。</p>
								{/if}
							</section>
							{#if askOn}
								<Thread {thread} blocked={askBlocked} {lines} onjump={jumpTo} onexample={(q) => ((draft = q), composer?.focus())} {track} />
							{/if}
						{/if}
					</div>
				{/snippet}
				{#snippet foot()}
					{#if askOn && panelTab === 'all'}
						<Composer bind:this={composer} bind:q={draft} {thread} canAsk={!askBlocked} {lines} onjump={jumpTo} {track} />
					{/if}
				{/snippet}
			</Panel>
		{:else}
			<div class="orb-slot">
				<Orb bind:this={orb} chapters={null} mode={peekMode} busy={false} status={undefined} {track} onopen={openPanel} />
			</div>
		{/if}
	{/if}
</div>

{#snippet panelTabLabel(it: SegItem<PanelTab>)}
	{#if it.value === 'all'}全部{:else}我的标记{#if markedLines.length}<span class="n">{markedLines.length}</span>{/if}{/if}
{/snippet}

<style>
	.page {
		min-height: 100dvh;
		background: var(--paper);
		color: var(--ink);
		font-family: var(--cl-font);
		-webkit-font-smoothing: antialiased;
		transition:
			background-color var(--move) var(--ease),
			color var(--move) var(--ease);
		--gutter: clamp(16px, 4vw, 56px);
		--rail-w: clamp(320px, 28vw, 400px);
	}
	/* 宽屏面板开着：整页让出右边一列（推开，不盖住笔记） */
	.page.with-panel {
		padding-right: var(--rail-w);
	}
	/* 团子：右下角，点开面板 */
	.orb-slot {
		position: fixed;
		right: max(20px, env(safe-area-inset-right));
		bottom: max(20px, env(safe-area-inset-bottom));
		z-index: 4;
	}
	/* 面板里的时间线：章节 → 你的问答，一条往下滚 */
	.tl {
		flex: 1;
		min-height: 0;
		margin: 0 -8px;
		padding: 0 8px 8px;
		display: flex;
		flex-direction: column;
		gap: 28px;
		overflow-y: auto;
		overscroll-behavior: contain;
		scrollbar-width: thin;
		scrollbar-color: var(--glass-raise) transparent;
		--cl-sum-1: var(--ink);
		--cl-sum-2: var(--ink-2);
		--cl-sum-3: var(--ink-3);
		--cl-sum-line: var(--rule);
		--cl-sum-hover: var(--paper-2);
	}
	.tl-sec h3 {
		margin: 0 0 12px;
		font-size: var(--fs-xs);
		font-weight: 600;
		letter-spacing: 0.04em;
		color: var(--ink-3);
	}
	.tl-sec h3 .n,
	:global(.panel .seg) .n {
		margin-left: 6px;
		font-weight: 500;
		font-variant-numeric: tabular-nums;
	}
	.tl-hint {
		margin: 0;
		font-size: var(--fs-s);
		line-height: 1.7;
		color: var(--ink-3);
	}
	.tl-marks {
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.tl-marks button {
		width: 100%;
		display: grid;
		grid-template-columns: auto 1fr;
		gap: 10px;
		padding: 8px;
		border: 0;
		border-radius: var(--radius-s);
		background: none;
		color: var(--ink);
		font: 400 var(--fs-s) / 1.55 var(--cl-font);
		text-align: left;
		cursor: pointer;
		transition: background-color var(--fast) var(--ease);
	}
	.tl-marks button:hover {
		background: var(--paper-2);
	}
	.tl-marks button:focus-visible {
		outline: 2px solid var(--ink);
		outline-offset: -2px;
	}
	.tl-marks .t {
		color: var(--ink-3);
		font-variant-numeric: tabular-nums;
	}
	.head-row {
		position: relative;
	}
	/* 主题按钮挂在导航右边，不挤进 SiteHeader 的结构 */
	.theme {
		position: absolute;
		top: 50%;
		right: calc(var(--gutter) - 8px);
		transform: translateY(-50%);
		width: 34px;
		height: 34px;
		display: grid;
		place-items: center;
		padding: 0;
		border: 0;
		border-radius: var(--radius-s);
		background: none;
		color: var(--ink-2);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease);
	}
	.head-row :global(.top) {
		padding-right: calc(var(--gutter) + 40px);
	}
	.theme:hover {
		background: var(--paper-2);
		color: var(--ink);
	}
	.theme:focus-visible {
		outline: 2px solid var(--ink);
		outline-offset: 2px;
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

	/* 内容左缘和 logo 对齐（同一个 --gutter），不居中漂在中间 */
	.wrap {
		padding: clamp(16px, 4vh, 40px) var(--gutter) 96px;
	}
	.head {
		max-width: 720px;
		padding-bottom: 24px;
	}
	/* 会话页里 head 下面紧跟 viewbar（自带分隔线）；列表页的 head 仍要自己那条线 */
	.head:not(:has(+ .viewbar)) {
		padding-bottom: 28px;
		border-bottom: 1px solid var(--rule);
	}

	/* 笔记 / 字幕：滑块分段（同上课页工具条），往下读时吸在顶上，下载跟着当前那一页走 */
	.viewbar {
		position: sticky;
		top: 0;
		z-index: 2;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 10px 16px;
		margin: 0 calc(var(--gutter) * -1);
		padding: 10px var(--gutter);
		background: oklch(from var(--paper) l c h / 0.86);
		-webkit-backdrop-filter: blur(16px) saturate(1.2); /* 先 -webkit- 后标准：压缩只留后写的那条（12-01） */
		backdrop-filter: blur(16px) saturate(1.2);
		border-bottom: 1px solid var(--rule);
	}
	/* 系统「降低透明度」/「增强对比度」：吸顶条压成实心，底下滚过去的字不再透上来 */
	@media (prefers-reduced-transparency: reduce), (prefers-contrast: more) {
		.viewbar {
			background: var(--paper);
			-webkit-backdrop-filter: none;
			backdrop-filter: none;
		}
	}
	/* 笔记 / 字幕：滑块分段（控件在 lib/ui/Segmented） */
	.viewbar > :global(.seg) {
		--seg-line: var(--field-line);
		--seg-thumb: var(--paper-2);
		--seg-fg: var(--ink-2);
		--seg-fg-on: var(--ink);
		--seg-h: 32px;
		--seg-px: 16px;
		--seg-gap: 7px;
		--seg-min-w: 88px;
		--seg-fs: var(--fs-s);
		--seg-weight: 500;
		--seg-weight-on: 600;
		--seg-lh: 1;
	}
	.n {
		font-size: var(--fs-xs);
		font-weight: 400;
		color: var(--ink-3);
		font-variant-numeric: tabular-nums;
	}
	/* 笔记还在写：标签旁一个慢慢呼吸的点（不用颜色，只用明暗） */
	.busy {
		width: 6px;
		height: 6px;
		border-radius: var(--radius-pill);
		background: var(--ink);
		animation: busy 1.6s ease-in-out infinite;
	}
	@keyframes busy {
		50% {
			opacity: 0.25;
		}
	}
	.viewbar .actions {
		margin: 0;
	}
	.viewbar .btn {
		height: 36px;
	}

	.panel-note,
	.body {
		padding-top: 28px;
	}
	.panel-note {
		max-width: 920px;
		--cl-sum-1: var(--ink);
		--cl-sum-2: var(--ink-2);
		--cl-sum-3: var(--ink-3);
		--cl-sum-line: var(--rule);
		--cl-sum-hover: var(--paper-2);
		--cl-sum-ground: var(--paper);
	}
	.panel-note[hidden],
	.body[hidden] {
		display: none;
	}
	.state {
		max-width: 620px;
		padding: 8px 0 8px;
	}
	.state h2,
	.interim h2 {
		margin: 0 0 8px;
		font-size: var(--fs-l);
		font-weight: 600;
		line-height: 1.35;
	}
	.state-actions {
		margin-top: 18px;
	}
	/* 正在写：一条细线上一段亮光来回走；减弱动效时只留静止的半截 */
	.track {
		position: relative;
		width: 160px;
		height: 2px;
		margin-bottom: 22px;
		overflow: hidden;
		border-radius: var(--radius-pill);
		background: var(--rule);
	}
	.track span {
		position: absolute;
		inset: 0 auto 0 0;
		width: 40%;
		border-radius: inherit;
		background: var(--ink);
		animation: sweep 1.8s var(--ease) infinite;
	}
	@keyframes sweep {
		from {
			transform: translateX(-100%);
		}
		to {
			transform: translateX(250%);
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.track span,
		.busy {
			animation: none;
		}
	}
	.interim {
		max-width: 680px;
		margin-top: 40px;
		padding-top: 28px;
		border-top: 1px solid var(--rule);
	}
	.interim h2 {
		margin-bottom: 18px;
	}
	.interim h2 .muted {
		font-size: var(--fs-s);
		font-weight: 400;
	}
	h1 {
		margin: 0 0 8px;
		font-size: var(--fs-xl);
		font-weight: 600;
		line-height: var(--lh-tight);
		letter-spacing: -0.01em;
		overflow-wrap: anywhere;
	}
	h1.serif {
		font-family: var(--cl-serif);
	}
	.muted {
		margin: 0;
		font-size: var(--fs-m);
		line-height: var(--lh-body);
		color: var(--ink-3);
	}
	.meta-line {
		font-size: var(--fs-s);
	}
	.hint {
		margin: 8px 0 0;
		font-size: var(--fs-s);
		line-height: 1.6;
		color: var(--ink-3);
	}
	.notice {
		max-width: 720px;
		margin: 0 0 24px;
		padding: 12px 16px;
		border-radius: var(--radius-s);
		box-shadow: inset 0 0 0 1px var(--field-line);
		font-size: var(--fs-s);
		font-weight: 600;
		line-height: 1.6;
	}

	.name {
		display: grid;
		gap: 8px;
		margin-bottom: 8px;
	}
	.name label {
		font-size: var(--fs-s);
		font-weight: 500;
		color: var(--ink-2);
	}
	.name-row {
		display: flex;
		gap: 8px;
		flex-wrap: wrap;
	}
	.name input {
		flex: 1 1 240px;
		height: 48px;
		padding: 0 14px;
		border-radius: var(--radius-s);
		border: 1px solid var(--field-line);
		background: var(--paper-2);
		color: var(--ink);
		caret-color: var(--ink);
		font: 600 var(--fs-l) / 1 var(--cl-font);
		transition:
			border-color var(--fast) var(--ease),
			box-shadow var(--fast) var(--ease);
	}
	.name input::placeholder {
		color: var(--ink-3);
		font-weight: 400;
	}
	.name input:hover {
		border-color: var(--field-line-hover);
	}
	.name input:focus-visible {
		outline: none;
		border-color: var(--ink);
		box-shadow: 0 0 0 3px var(--focus-ring);
	}
	.name .btn {
		height: 48px;
	}

	.actions {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin: 22px 0 6px;
	}
	.btn {
		display: inline-flex;
		align-items: center;
		height: 40px;
		padding: 0 16px;
		border-radius: var(--radius-s);
		border: 1px solid var(--field-line);
		background: none;
		color: var(--ink);
		font: 500 var(--fs-s) / 1 var(--cl-font);
		text-decoration: none;
		white-space: nowrap;
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			border-color var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.btn:hover:not(:disabled) {
		background: var(--paper-2);
		border-color: var(--field-line-hover);
	}
	.btn:active:not(:disabled) {
		transform: scale(0.98);
	}
	.btn:focus-visible,
	.link:focus-visible,
	.marked a:focus-visible {
		outline: 2px solid var(--ink);
		outline-offset: 2px;
	}
	.btn.primary {
		background: var(--ink);
		border-color: var(--ink);
		color: var(--paper);
		font-weight: 600;
	}
	.btn.primary:hover:not(:disabled) {
		background: var(--ink-2);
		border-color: var(--ink-2);
	}
	.btn.quiet {
		border-color: transparent;
		color: var(--ink-2);
	}
	.btn:disabled {
		opacity: 0.4;
		cursor: default;
	}
	.link {
		padding: 0;
		border: 0;
		background: none;
		color: var(--ink-2);
		font: inherit;
		text-decoration: underline;
		text-underline-offset: 3px;
		cursor: pointer;
	}
	.link:hover {
		color: var(--ink);
	}

	/* 正文：字幕一列；有标记时宽屏右边多一列「没听懂的地方」，跟着滚 */
	.body {
		display: grid;
		grid-template-columns: minmax(0, 720px);
		column-gap: clamp(32px, 5vw, 80px);
	}
	@media (min-width: 1100px) {
		.body.has-marks {
			grid-template-columns: minmax(0, 720px) minmax(220px, 300px);
		}
		.body.has-marks .marked {
			grid-column: 2;
			grid-row: 1;
			align-self: start;
			position: sticky;
			top: 24px;
			border-bottom: 0;
		}
	}
	.lines,
	.marked ol {
		list-style: none;
		margin: 0;
		padding: 0;
	}
	.lines li {
		display: grid;
		grid-template-columns: 48px 1fr;
		gap: 12px;
		padding: 16px 0;
		border-bottom: 1px solid var(--rule);
		scroll-margin-top: 24px;
	}
	.t {
		font-family: var(--cl-mono);
		font-size: var(--fs-xs);
		color: var(--ink-3);
		padding-top: 2px;
		font-variant-numeric: tabular-nums;
	}
	/* 英文在上、中文在下，和上课时一样 */
	.en {
		margin: 0 0 4px;
		font-size: var(--fs-s);
		line-height: 1.55;
		color: var(--ink-2);
	}
	.zh {
		margin: 0;
		font-size: var(--fs-m);
		line-height: var(--lh-body);
	}
	.lines li.flag {
		margin: 0 -12px;
		padding-left: 12px;
		padding-right: 12px;
		border-radius: var(--radius-s);
		background: var(--paper-2);
	}
	/* 从「上节原话」跳进来的那句：和「没听懂」同一种底色，再加一圈细边区分 */
	.lines li.jump {
		margin: 0 -12px;
		padding-left: 12px;
		padding-right: 12px;
		border-radius: var(--radius-s);
		background: var(--paper-2);
		box-shadow: inset 0 0 0 1px var(--ink-3);
	}
	.lines li:target {
		outline: 2px solid var(--ink);
		outline-offset: -2px;
		border-radius: var(--radius-s);
	}
	.marked {
		padding: 20px 0 12px;
		border-bottom: 1px solid var(--rule);
	}
	.marked h2 {
		margin: 0 0 10px;
		font-size: var(--fs-s);
		font-weight: 600;
	}
	.marked ol {
		display: grid;
		gap: 2px;
	}
	.marked a {
		display: grid;
		grid-template-columns: 48px 1fr;
		gap: 12px;
		padding: 6px 0;
		color: var(--ink);
		text-decoration: none;
		font-size: var(--fs-s);
		line-height: 1.55;
		border-radius: var(--radius-xs);
	}
	.marked a:hover span:last-child {
		text-decoration: underline;
		text-underline-offset: 3px;
	}

</style>
