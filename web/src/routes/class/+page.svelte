<script lang="ts">
	// 上课界面：整屏都是字幕。桌面版同款深色 + 白字，可切亮色。
	// 整个房间就是门面那扇窗放大来的（view-transition-name: stage）。
	// 工具条鼠标不动 2.5 秒就隐去，动一下 / 键盘聚焦就回来——屏幕留给字幕。
	// 默认开真课（麦克风 → Soniox → Python 核心 → 翻译 → 本机落盘，`lib/live/connect.ts`）；
	// `?demo=1` 播放示例回放；`?state=listening|nomic|reconnect` 只给设计稿预览空状态与出错状态。
	import { onMount, mount, unmount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import Stream from '#lib/ui/Stream.svelte';
	import PipCaptions from '#lib/ui/PipCaptions.svelte';
	import EndDialog, { defaultNote } from '#lib/ui/EndDialog.svelte';
	import MicMenu from '#lib/ui/MicMenu.svelte';
	import LevelBars from '#lib/ui/LevelBars.svelte';
	import { demo, startDemo, type CapRow } from '#lib/demo/player.svelte.ts';
	import { connectLive, type EndReason, type LiveHandle } from '#lib/live/connect.ts';
	import { ApiError } from '#lib/api/index.ts';
	import { marksOf, saveMarks, mergeTermsInto, termsText } from '#lib/env.ts';
	import { pushTerms } from '#lib/terms/cloud.ts';
	import { holdWakeLock, watchHidden, type WakeDeps, type WakeLockHandle } from '#lib/live/wake.ts';
	import { createAutoEnd, type AutoEnd } from '#lib/live/autoend.ts';
	import { createBackAsk } from '#lib/live/back-ask.ts';
	import { LEAVE_HINT, createLeaveHint, pipCap, registerAutoPip, type PipCap } from '#lib/live/auto-pip.ts';
	import ChapterList from '#lib/ui/ChapterList.svelte';
	import { api, type LiveSummary, type SummaryDuty } from '#lib/api/index.ts';
	import { pollEvery } from '#lib/summary/poll.ts';
	import { getRecap, putDutyDecision, type DutyAction } from '#lib/api/web-duties.ts';
	import { card as recapCard, type RecapCard } from '#lib/recap/card.ts';
	import { confidentCourse, scheduleMatches } from '#lib/course/schedule.ts';
	import { dutyWhen } from '#lib/duties/when.ts';

	type Phase = 'live' | 'demo' | 'listening' | 'nomic' | 'reconnect';
	const SCALES = [1.15, 1.35, 1.6, 1.9, 2.25];

	// 课名可以不填（Owen 2026-11-19）：空串照样开课，界面上显示「未命名的课」，下课在课后页起名
	const courseRaw = $derived((page.url.searchParams.get('course') ?? '').trim());
	const course = $derived(courseRaw || '未命名的课');
	const phase = $derived<Phase>(
		page.url.searchParams.get('demo') === '1' ? 'demo' : ((page.url.searchParams.get('state') as Phase) || 'live')
	);

	// 真会话：开课前领 key 失败（码 / 额度 / 网络）落在 liveError，开课后的状态全读 session
	let live = $state<LiveHandle | null>(null);
	let liveError = $state('');
	let ending = $state(false);
	let micNote = $state('');
	let micNoteTimer: ReturnType<typeof setTimeout> | undefined;
	/**
	 * 一次性提示（已接回 / 麦克风断开）10 s 后自己收起。
	 * 2026-12-02：原来一直挂着，而横幅一次只显示一条、它排在「网断了 / 额度用完 / 6 秒没声音」前面 ——
	 * 刷新接回之后整节课都看不到这些状态提示。
	 */
	function showMicNote(msg: string) {
		micNote = msg;
		clearTimeout(micNoteTimer);
		micNoteTimer = setTimeout(() => {
			if (micNote === msg) micNote = '';
		}, 10_000);
	}
	// ⭐ 2026-11-26：合盖 / 长时间切走回来后的确认弹窗 + 忘关网页的自动下课
	let backAsk = $state<{ awayS: number; leftS: number } | null>(null);
	let autoNote = $state('');
	/** 小窗没开成的提示（几秒后自己消失）；浏览器偶尔拒开（12-01 线上 3 次 "no window"），字幕本身不受影响 */
	let pipFail = $state('');
	let pipFailTimer: ReturnType<typeof setTimeout> | undefined;
	let autoEnd: AutoEnd | null = null;
	let backAskTimer: ReturnType<typeof setTimeout> | null = null;
	/** 离开回来该不该问（帧节拍喂、visibilitychange 结账） */
	const backJudge = createBackAsk();
	async function pickMic(id: string): Promise<boolean> {
		const a = live?.audio;
		if (!a?.switchDevice) return false;
		const ok = await a.switchDevice(id);
		if (ok) {
			micNote = '';
			micCur = id;
		}
		return ok;
	}
	/**
	 * 说话人分离（2026-12-02 Owen：做成开关、默认关）。同一段嘈杂教室录音，开着多出 50 句老师没说的
	 * 「Okay / Yeah」（模型把底噪当第二个人）；安静时两者一样。记在 cl.diarize，下节课沿用。
	 */
	let diarize = $state(false);
	function savedDiarize(): boolean {
		try {
			return localStorage.getItem('cl.diarize') === '1';
		} catch {
			return false;
		}
	}
	function toggleDiarize() {
		const on = !diarize;
		diarize = on;
		persist('cl.diarize', on ? '1' : '0');
		live?.setDiarize(on);
	}
	// ---- 课上传课件（Owen 12-10 按推荐定）：挑出的术语这节翻译下一句就用上（识别等下一条流），也并进这门课的术语表 ----
	const SLIDE_EXT = /\.(pdf|pptx|docx)$/i;
	let slideBusy = $state(false);
	let slideNote = $state('');
	let slideInput = $state<HTMLInputElement>();
	let slideDrag = $state(false);
	let slideDepth = 0;
	async function addSlides(all: File[]) {
		const files = all.filter((f) => SLIDE_EXT.test(f.name));
		if (!files.length) {
			slideNote = '只认 PDF、PPTX、DOCX。';
			return;
		}
		const h = live;
		if (slideBusy || !h) return;
		slideBusy = true;
		slideNote = '正在读课件…';
		try {
			const { termsFromFiles } = await import('#lib/prep/browser.ts');
			const r = await termsFromFiles(files, courseRaw || '这节课', (p) => (slideNote = `正在从课件里挑术语（${p.done}/${p.total}）…`));
			const n = h.addTerms(r.terms);
			if (courseRaw && r.terms.length && mergeTermsInto(courseRaw, r.terms.join('\n'))) void pushTerms(api, courseRaw, termsText(courseRaw)).catch(() => {});
			const bad = r.failed.map((f) => `${f.name}：${f.reason}`).join('；');
			slideNote =
				(r.terms.length ? `挑出 ${r.terms.length} 个术语，${n ? `${n} 个新的从下一句翻译起用上` : '都已经在用了'}。` : '没挑出术语。') +
				(bad ? ` 没读成：${bad}` : '');
		} catch (err) {
			slideNote = err instanceof ApiError ? err.message : `没读成：${err instanceof Error ? err.message : String(err)}`;
		} finally {
			slideBusy = false;
		}
	}
	function pickSlides(e: Event) {
		const input = e.currentTarget as HTMLInputElement;
		const files = [...(input.files ?? [])];
		input.value = '';
		void addSlides(files);
	}
	const dragHasFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes('Files') && phase === 'live' && !!live;
	/** 现在用的麦克风（空 = 系统默认）：上次在「换麦克风」里选的那只记在 cl.mic，开课后换过去 */
	let micCur = $state('');
	async function useSavedMic(h: LiveHandle) {
		let want = '';
		try {
			want = localStorage.getItem('cl.mic') ?? '';
		} catch {
			return;
		}
		// 拔掉了 / 换了电脑：换不成就留在系统默认，不提示（开课本身已经好了）
		if (want && h.audio.switchDevice && (await h.audio.switchDevice(want).catch(() => false))) micCur = want;
	}

	const src = $derived(live?.session ?? demo);
	/** 接回的课：刷新前那页的字幕（从本机读回，Owen 2026-12-02：刷新后屏幕别清空）。
	 *  句号用「服务端序号 − seq_base」（≤ 0），本页新句是 1、2、3…，加上 seq_base 都是服务端序号 —— 标记的换算两边一样。 */
	let prior = $state.raw<CapRow[]>([]);
	const rows = $derived(prior.length ? prior.concat(src.rows) : src.rows);
	/** 给小窗的字幕源：同主页面（含刷新前的） */
	const shown = {
		get rows() {
			return rows;
		},
		get draftEn() {
			return src.draftEn;
		},
		get draftZh() {
			return src.draftZh;
		}
	};
	const sess = $derived(live?.session ?? null);
	/** 本机机翻那条提示点了「不用」：这节课不再提 */
	let mtNo = $state(false);
	const STATUS_TEXT: Record<string, string> = {
		starting: '正在连接',
		listening: '在听',
		silent: '没听到声音',
		reconnecting: '重连中',
		ended: '已下课',
		error: '连接断了'
	};
	const statusText = $derived(
		phase === 'live'
			? liveError
				? '没开成'
				: sess
					? STATUS_TEXT[sess.status]
					: '正在连接'
			: phase === 'reconnect'
				? '重连中'
				: phase === 'nomic'
					? '没听到声音'
					: phase === 'demo'
						? '回放中'
						: '在听'
	);
	const statusOk = $derived(
		phase === 'live' ? !liveError && (sess?.status === 'listening' || sess?.status === 'starting' || !sess) : phase === 'demo' || phase === 'listening'
	);

	let theme = $state<'dark' | 'light'>('dark');
	let scaleIdx = $state(2);
	let elapsed = $state(0);
	// 同步状态是普通 getter（不是响应式）：跟着每秒的计时数字一起重读
	const syncView = $derived.by(() => {
		void elapsed;
		return live?.sync ?? null;
	});
	let pipWin = $state<Window | null>(null);
	/** 这次小窗是切走时自动开的（回来就自动收）；pip_close 带上 */
	let pipAuto = false;
	let pipOpenedAt = 0;
	/** 小窗能力：auto 能自动开 / manual 只能手动 / none 没有；自动开失败一次就降成 manual（不重试） */
	let pipCapNow: PipCap = 'none';
	let unAutoPip: (() => void) | null = null;
	/** 离开期间小窗开过（离开提示据此不提示） */
	let pipDuringAway = false;
	const leaveHint = createLeaveHint();
	/** 开不了小窗的浏览器回来时那一句（每节最多一次；和「还在上课吗」同一条横幅） */
	let leaveNote = $state('');
	let leaveTimer: ReturnType<typeof setTimeout> | undefined;
	/** 下课弹窗开着（点「下课」先问要不要笔记，见 EndDialog） */
	let endAsk = $state(false);
	/** 整节课上了多少秒：接回的课把之前那页也算上 */
	const classS = () => elapsed + (live?.t_base ?? 0);
	let idle = $state(false);
	let full = $state(false);
	type Mode = 'both' | 'zh' | 'en';
	const MODES: { id: Mode; label: string }[] = [
		{ id: 'both', label: '双语' },
		{ id: 'zh', label: '中文' },
		{ id: 'en', label: '英文' }
	];
	let mode = $state<Mode>('both');
	let rail = $state(true);
	/** 「更多」面板开着（麦克风 / 说话人 / 字号 / 底色 / 全屏 / 侧栏） */
	let more = $state(false);
	function segKey(e: KeyboardEvent) {
		if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
		e.preventDefault();
		const i = MODES.findIndex((m) => m.id === mode);
		const next = MODES[(i + (e.key === 'ArrowRight' ? 1 : MODES.length - 1)) % MODES.length];
		setMode(next.id);
		(e.currentTarget as HTMLElement).querySelector<HTMLElement>(`[data-mode="${next.id}"]`)?.focus();
	}
	let following = $state(true);
	let stream = $state<ReturnType<typeof Stream>>();
	/** 标记过的句子存副本：播放器只留最近若干句，标记不能跟着滚掉 */
	let marks = $state<CapRow[]>([]);
	const markedIds = $derived(new Set(marks.map((m) => m.id)));
	/** 每句是开课后第几秒出来的（上课页自己的钟；进页面之前就有的句子记 0） */
	const arrived = new Map<number, number>();
	const at = (id: number) => arrived.get(id) ?? 0;
	$effect.pre(() => {
		// 时刻按整节课算（接回的课加上之前那页），和刷新前那页读回来的句子同一把尺
		for (const r of src.rows) if (!arrived.has(r.id)) arrived.set(r.id, live ? r.t + live.t_base : elapsed);
	});
	const fmt = (t: number) => `${String(Math.floor(t / 60)).padStart(2, '0')}:${String(Math.floor(t % 60)).padStart(2, '0')}`;

	/** 接回后把刷新前那页的字幕和标记放回屏幕（读不到就算了：课后页照样有全部） */
	async function restorePrior(h: LiveHandle) {
		const base = h.seq_base;
		if (!base || !h.store) return;
		try {
			const lines = (await h.store.linesOf(h.session_id)).filter((l) => l.seq <= base).sort((a, b) => a.seq - b.seq);
			const back = lines.map((l): CapRow => ({ id: l.seq - base, en: l.en, zh: l.zh, t: l.t_s }));
			for (const r of back) arrived.set(r.id, r.t);
			const ids = new Set(back.map((r) => r.id));
			const old = marksOf(h.session_id).filter((x) => x <= base && ids.has(x - base));
			const oldRows = back.filter((r) => old.includes(r.id + base));
			if (oldRows.length) marks = [...oldRows, ...marks].sort((a, b) => a.id - b.id);
			prior = back;
		} catch {
			/* 本机读不出来：屏幕从接回那刻起，课后页仍有全部 */
		}
	}

	function toggleMark(row: CapRow) {
		marks = markedIds.has(row.id) ? marks.filter((m) => m.id !== row.id) : [...marks, row].sort((a, b) => a.id - b.id);
		if (live) {
			// 接回过的课：页内句号 + seq_base 才是服务端 / 课后页认的序号；接回前标的（≤ seq_base）原样保留
			const base = live.seq_base;
			// 屏幕上有的（刷新前读回来的那些）以 marks 为准，没读回来的旧标记照留
			const kept = base ? marksOf(live.session_id).filter((x) => x <= base && !rowOnScreen(x - base)) : [];
			saveMarks(live.session_id, [...kept, ...marks.map((m) => m.id + base)]);
		}
	}
	function markLatest() {
		const last = rows.at(-1);
		if (last && !markedIds.has(last.id)) toggleMark(last);
	}
	function jump(id: number) {
		if (rows.some((r) => r.id === id)) stream?.jumpTo(id);
	}

	// 实时总结：服务器（VPS runner）每 20 s 看一眼这节课、写一版章节；这里同节奏去读。
	// 要等同步开成、拿到服务端会话号才有得读；读失败不清掉旧的，只在底下说一句。
	type RailTab = 'sum' | 'marks';
	let railTab = $state<RailTab>('sum');
	let summary = $state<LiveSummary | null>(null);
	let sumLoaded = $state(false);
	let sumError = $state('');
	let sumAt = $state(0);
	// 只在 dev：`?demo=1&srv=s_…` 让示例回放也去读某节课的总结，给设计稿 / 截图看侧栏
	const devSrv = import.meta.env.DEV ? page.url.searchParams.get('srv') : null;
	/** 中文草稿用 Soniox 自带翻译（2026-12-09 Owen 定默认开）：`?sxzh=0` 关、`?sxzh=1` 开，记在本机 */
	function sonioxZhOn(): boolean {
		try {
			const q = page.url.searchParams.get('sxzh');
			if (q === '1' || q === '0') localStorage.setItem('cl.sxzh', q);
			return localStorage.getItem('cl.sxzh') !== '0';
		} catch {
			return true;
		}
	}
	const serverId = $derived(devSrv ?? syncView?.server_id ?? null);
	const sumOn = $derived(phase === 'live' || !!devSrv);
	$effect(() => {
		const id = serverId;
		if (!sumOn || !id) return;
		const p = pollEvery({
			load: async () => ({ value: await api.getSummary(id) }),
			everyMs: 20_000,
			onchange: (st) => {
				summary = st.value;
				sumLoaded = st.loaded;
				sumError = st.error;
				if (st.at) sumAt = st.at;
			}
		});
		return () => p.stop();
	});
	const chapters = $derived(summary?.chapters ?? []);

	// 一些事儿（老师说到的截止 / 考试 / 作业）：课上只亮一个计数，不弹、不闪；点开才处理，不理也行，
	// 课后页再问一次（docs/design/redesign-20261208/RESEARCH-reminders-20261209.md：打断放到粗断点 = 下课）。
	// 决定写服务端 duties.json；本机按服务端会话号记一份，刷新 / 课后页不再问已经点过的。
	let dutyOpen = $state(false);
	let dutyErr = $state('');
	let dutyDone = $state<Record<string, DutyAction>>({});
	const dutyKey = (sid: string) => `cl.duty.${sid}`;
	$effect(() => {
		const id = serverId;
		if (!id) return;
		try {
			const raw = JSON.parse(localStorage.getItem(dutyKey(id)) ?? '{}');
			dutyDone = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
		} catch {
			dutyDone = {};
		}
	});
	const duties = $derived((summary?.duties ?? []).filter((d) => !dutyDone[d.id]));
	/** 全处理完了，浮层自己收起（不用 effect 去改 dutyOpen） */
	const dutyShow = $derived(dutyOpen && duties.length > 0);
	async function decideDuty(d: SummaryDuty, action: DutyAction) {
		const id = serverId;
		if (!id) return;
		dutyDone = { ...dutyDone, [d.id]: action };
		// 处理完最后一条就收起；之后新来的只亮计数，不会自己弹开
		if (duties.length === 0) dutyOpen = false;
		try {
			await putDutyDecision(id, d.id, action);
			dutyErr = '';
			try {
				localStorage.setItem(dutyKey(id), JSON.stringify(dutyDone));
			} catch {
				/* 本机记不住也行：服务端已经存了 */
			}
		} catch {
			const rest = { ...dutyDone };
			delete rest[d.id];
			dutyDone = rest;
			// 本机那份也回写：别的在飞的决定成功时可能已把这条一起存进去了
			try {
				localStorage.setItem(dutyKey(id), JSON.stringify(rest));
			} catch {
				/* 记不住就算了 */
			}
			dutyErr = '没存上，网络好了再点一次';
			dutyOpen = true; // 刚点的那条回来了，浮层留着让人看见为什么
		}
	}

	// 课前回顾：有课名按课名找上一节；没课名按上课时间猜（同星期几、同时段、这门课已上过 ≥2 节），
	// 猜不出就不显示 —— 猜错比不猜更伤（RESEARCH-reminders-20261209 #7）。只在字幕出来前占舞台，
	// 第一句出来就让位（整块换成字幕，不做淡出，免得和字幕的 FLIP 叠在一起），之后在侧栏「实时总结」顶上能再打开。
	let recap = $state<{ card: RecapCard; date: string; guessed: boolean } | null>(null);
	let recapNo = $state(false);
	let recapShown = $state<Record<number, boolean>>({});
	let recapTried = false;
	$effect(() => {
		if ((phase !== 'live' && !devSrv) || recapTried) return;
		recapTried = true;
		void loadRecap();
	});
	async function loadRecap() {
		try {
			let name = courseRaw;
			let guessed = false;
			if (!name) {
				const { sessions } = await api.listSessions({ limit: 50 });
				const past = sessions.map((x) => ({ course: x.course, started_at: Date.parse(x.created_at) }));
				name = confidentCourse(scheduleMatches(past, Date.now())) ?? '';
				guessed = true;
			}
			if (!name) return;
			const hit = await getRecap(name);
			if (!hit) return;
			const c = recapCard(hit.recap, { day: new Date().toLocaleDateString('sv-SE') });
			if (!c.points.length && !c.duties.length && !c.open.length) return;
			recap = { card: { ...c, course: name }, date: hit.date || c.date, guessed };
		} catch {
			/* 回顾是加分项：拿不到就不显示，字幕不受影响 */
		}
	}
	/** 「刚刚更新 / 3 分钟前更新」—— 跟着每秒的计时一起重算 */
	const sumAge = $derived.by(() => {
		void elapsed;
		if (!sumAt) return '';
		const m = Math.floor((Date.now() - sumAt) / 60_000);
		return m < 1 ? '刚刚更新' : `${m} 分钟前更新`;
	});
	const syncTrouble = $derived(
		live?.store?.persistent === false
			? '这个浏览器不让存，关掉标签页字幕就没了'
			: syncView?.phase === 'offline'
				? '服务器暂时连不上：字幕已存本机，连上后自动补传'
				: syncView?.phase === 'error'
					? '同步到服务器失败：字幕已存本机，连上后会补传，下课后也能在课后页下载'
					: ''
	);
	const rowTime = (seq: number) => (arrived.has(seq) ? fmt(arrived.get(seq) ?? 0) : null);
	const rowOnScreen = (seq: number) => rows.some((r) => r.id === seq);
	function setRailTab(t: RailTab) {
		railTab = t;
	}
	function tabKey(e: KeyboardEvent) {
		if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
		e.preventDefault();
		const next: RailTab = railTab === 'sum' ? 'marks' : 'sum';
		setRailTab(next);
		(e.currentTarget as HTMLElement).querySelector<HTMLElement>(`[data-tab="${next}"]`)?.focus();
	}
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

	const pipSupported = typeof globalThis !== 'undefined' && 'documentPictureInPicture' in globalThis;
	const clock = $derived(
		`${String(Math.floor(classS() / 60)).padStart(2, '0')}:${String(classS() % 60).padStart(2, '0')}`
	);

	let idleTimer: ReturnType<typeof setTimeout> | undefined;
	function wake() {
		idle = false;
		clearTimeout(idleTimer);
		idleTimer = setTimeout(() => {
			// 有东西聚焦在工具条里（键盘用户）、浮层开着、或状态不对（断线 / 没声音，要让人看见）就不藏
			if (more || dutyShow || !statusOk || document.querySelector('.dock-in :focus-visible')) return;
			idle = true;
		}, 2500);
	}

	onMount(() => {
		try {
			const t = localStorage.getItem('cl.capTheme');
			if (t === 'light' || t === 'dark') theme = t;
			const raw = localStorage.getItem('cl.capScale');
			const s = raw === null ? NaN : Number(raw);
			if (Number.isInteger(s) && s >= 0 && s < SCALES.length) scaleIdx = s;
			const m = localStorage.getItem('cl.capMode');
			if (m === 'both' || m === 'zh' || m === 'en') mode = m;
			const r = localStorage.getItem('cl.rail');
			rail = r === null ? innerWidth >= 1100 : r === '1';
		} catch {
			/* 不记也行 */
		}
		if (phase === 'demo') startDemo(9);
		else demo.pause();
		let gone = false;
		const frameUnsubs: Array<() => void> = [];
		// 上课期间别让屏幕睡（桌面版 power.py 的网页对应物；挡不住合盖）
		let screenLock: WakeLockHandle | null = null;
		let unHidden = () => {};
		if (phase === 'live') {
			screenLock = holdWakeLock();
			// 后台标签页：只记下来（A11 要量后台 5 分钟是否断流），不打扰
			unHidden = watchHidden((span) => {
				if (import.meta.env.DEV) console.info('[class] hidden', Math.round((span.shownAt - span.hiddenAt) / 1000), 's');
			});
			// ⭐ 2026-11-26 离开回来问「还在上课吗」，60 s 不答自动下课。
			// ⭐ 2026-11-30 改：只在**睡过（音频帧断档）或离开期间一个字没出**时才问（back-ask.ts 文件头）——
			// 切窗口看课件时字幕一直在出，不该打扰（boluo 第 1 节就这样在 32 min 被收掉）；
			// 60 s 只在页面**看得见**时计：弹窗开着又切走 → 暂停，回来重新给满 60 s。
			const onVis = () => {
				if (phase !== 'live' || !live || ending) return;
				if (document.visibilityState === 'hidden') {
					backJudge.hidden();
					leaveHint.hidden();
					pipDuringAway = !!pipWin;
					if (backAskTimer) clearTimeout(backAskTimer);
					backAskTimer = null;
					return;
				}
				// 回来了：自动开的小窗自动收（Chrome 一般自己会收，这里兜底）
				if (pipWin && pipAuto) pipWin.close();
				const hint = leaveHint.shown(pipCapNow, pipDuringAway);
				// 自动小窗没弹：不提示（Owen 12-10），只记一笔（不带正文），看多少人的浏览器其实没调我们
				if (hint === LEAVE_HINT.auto) live.track('pip_auto_miss', { ua: navigator.userAgent.slice(0, 200) });
				else if (hint) {
					leaveNote = hint;
					clearTimeout(leaveTimer);
					leaveTimer = setTimeout(() => (leaveNote = ''), 15_000);
				}
				if (backAsk) {
					armBackAsk();
					return;
				}
				const v = backJudge.shown();
				const st = live.session?.status;
				if (v.ask && st !== 'error' && st !== 'ended') {
					backAsk = { awayS: v.awayS, leftS: 60 };
					armBackAsk();
				}
			};
			document.addEventListener('visibilitychange', onVis);
			frameUnsubs.push(() => document.removeEventListener('visibilitychange', onVis));
		}
		if (phase === 'live') {
			diarize = savedDiarize();
			connectLive(courseRaw, { diarize, sonioxZh: sonioxZhOn() })
				.then((h) => {
					if (gone) {
						// 还没连上就离开了：一句都没上过，不排笔记（原来不带 note → 默认生成，2026-12-02 e2e 抓到）
						void h.end('leave', { note: false });
						return;
					}
					live = h;
					// ① 切走自动开小窗：页面在用麦克风时 Chrome 120+ 会调这个动作；注册不了就降成手动
					pipCapNow = pipCap(globalThis as never);
					if (pipCapNow === 'auto') {
						unAutoPip = registerAutoPip(navigator.mediaSession as never, () => {
							console.info('[pip] 浏览器调了自动小窗');
							void openPip(true);
						});
						if (!unAutoPip) pipCapNow = 'manual';
					}
					// 自动小窗的分母：每节记一次能力（Chrome 没真机测过、Edge 158 切走不调 = 已知问题，靠遥测跟踪：
					// 命中看 pip_open {auto:true}，没弹看 pip_auto_miss，按 env 的 UA 分浏览器）
					h.track('pip_cap', { cap: pipCapNow });
					if (h.resumed) {
						showMicNote('已接回刚才这节课，接着上。');
						void restorePrior(h);
					}
					h.audio.onDeviceLost?.(() => {
						showMicNote('刚才的麦克风断开了，已换回系统默认麦克风');
						micCur = '';
					});
					void useSavedMic(h);
					// ⭐ 2026-11-26：接线孤儿 autoend —— tick 挂音频帧节拍（仓库规矩：逻辑不靠 setInterval 推时钟；
					// 页签隐藏时 AudioWorklet 不受 timer 节流，判据又是墙钟差，tick 稀一点不影响正确性）
					autoEnd = createAutoEnd();
					const unFrame = h.session.onFrame(() => {
						const text = h.session.rows.length + h.session.draftEn.length;
						backJudge.frame(text, !!pipWin);
						if (!autoEnd) return;
						// 断网重连中没出字是**我们的**网络问题，不是人走了 / 下课了：不让它攒成「太久没新内容」自动下课（2026-12-02）
						if (h.session.status === 'reconnecting') {
							autoEnd.cancel();
							if (autoNote && !autoNote.startsWith('今天的网页额度')) autoNote = '';
							return;
						}
					const st = autoEnd.tick({
							text,
							// 置顶小窗开着 = 学生在盯小窗，主页面藏起来不算「人走了」（2026-11-30）
							hidden: document.visibilityState === 'hidden' && !pipWin,
							// ⭐ 2026-11-30：剩余额度接上（原来没传，quota-low 是死代码）
							quotaLeftS: h.quotaEndsAt === null ? null : (h.quotaEndsAt - Date.now()) / 1000
						});
					if (st.kind === 'countdown') {
							const why = st.reason === 'hidden' ? '后台太久了' : st.reason === 'no-speech' ? '一直没听到声音' : '太久没有新内容';
							autoNote = `${why}，${st.leftS} 秒后自动下课（动一下鼠标 / 有声音就不下了）`;
						} else if (st.kind === 'end') {
							autoNote = '';
							void endClass(true, `auto-${st.reason}` as EndReason);
						} else if (st.kind === 'quota-low') {
							autoNote = `今天的网页额度还剩约 ${Math.max(1, Math.round(st.leftS / 60))} 分钟，用完识别会停`;
						} else if (autoNote && st.kind === 'ok') {
							autoNote = '';
						}
					});
					frameUnsubs.push(unFrame);
					// 只在 dev：给 scripts/e2e-live.mjs 读延迟（`__clLive.session.latency()`）
					if (import.meta.env.DEV) (globalThis as unknown as { __clLive?: LiveHandle }).__clLive = h;
					return h.session.start();
				})
				.catch((err) => {
					liveError = err instanceof ApiError ? err.message : `开课失败：${err instanceof Error ? err.message : String(err)}`;
				});
		}
		const t0 = performance.now();
		// 只是界面上的计时数字，不推任何逻辑时钟
		const id = setInterval(() => (elapsed = Math.floor((performance.now() - t0) / 1000)), 1000);
		const onFs = () => (full = !!document.fullscreenElement);
		document.addEventListener('fullscreenchange', onFs);
		wake();
		return () => {
			clearInterval(id);
			clearTimeout(idleTimer);
			if (backAskTimer) clearTimeout(backAskTimer);
			for (const un of frameUnsubs) un();
			document.removeEventListener('fullscreenchange', onFs);
			demo.pause();
			unAutoPip?.();
			clearTimeout(leaveTimer);
			clearTimeout(fontTimer);
			pipWin?.close();
			gone = true;
			screenLock?.release();
			unHidden();
			// 离开上课页 = 下课；要不要笔记按整节时长（同自动下课，≥10 分钟才生成）。原来不带 note → 默认生成，
			// 坐了半分钟走开也排一份笔记（2026-12-02）
			void live?.end('leave', { note: defaultNote(classS()) });
		};
	});

	function backAnswer(stay: boolean) {
		if (backAskTimer) clearTimeout(backAskTimer);
		backAskTimer = null;
		const ask = backAsk;
		backAsk = null;
		leaveNote = ''; // 和「还在上课吗」合在一条里的那句一起收
		if (!ask) return;
		if (stay) autoEnd?.cancel(); // 人回来了：后台那条倒计时一并作废
		else void endClass(true, 'back-answer');
	}

	function userActive() {
		autoEnd?.cancel();
		autoNote = '';
	}

	function persist(key: string, v: string) {
		try {
			localStorage.setItem(key, v);
		} catch {
			/* 不记也行 */
		}
	}
	function setTheme(t: 'dark' | 'light') {
		theme = t;
		persist('cl.capTheme', t);
	}
	// 字号连按只记最后一次（停 1 秒才发）
	let fontTimer: ReturnType<typeof setTimeout> | undefined;
	function setScale(i: number) {
		const next = Math.max(0, Math.min(SCALES.length - 1, i));
		if (next === scaleIdx) return;
		scaleIdx = next;
		persist('cl.capScale', String(scaleIdx));
		clearTimeout(fontTimer);
		fontTimer = setTimeout(() => live?.track('font_size', { size: SCALES[scaleIdx] }), 1000);
	}
	function setMode(m: Mode) {
		if (m === mode) return;
		mode = m;
		persist('cl.capMode', m);
		live?.track('caption_mode', { mode: m });
	}
	function toggleRail() {
		rail = !rail;
		persist('cl.rail', rail ? '1' : '0');
		live?.track('sidebar', { open: rail });
	}
	function toggleFull() {
		if (document.fullscreenElement) document.exitFullscreen();
		else document.documentElement.requestFullscreen().catch(() => {});
	}

	function onKey(e: KeyboardEvent) {
		if (e.metaKey || e.ctrlKey || e.altKey) return;
		if ((e.target as HTMLElement | null)?.closest?.('input, textarea')) return;
		userActive(); // 键盘也算「人在」：autoend 的倒计时一并解除（审计补漏：原来只挂了 pointerdown）
		if (e.key === 'f' || e.key === 'F') toggleFull();
		else if (e.key === '=' || e.key === '+') setScale(scaleIdx + 1);
		else if (e.key === '-') setScale(scaleIdx - 1);
		else if (e.key === 'm' || e.key === 'M') markLatest();
		else if (e.key === 's' || e.key === 'S') toggleRail();
		else if ((e.key === 'p' || e.key === 'P') && pipSupported) void togglePip();
		else if (e.key === 'Escape' && (more || dutyOpen)) more = dutyOpen = false;
		else if (e.key === 'Escape' && !following) stream?.follow();
		else return;
		e.preventDefault();
	}

	function copyStyles(to: Document) {
		for (const sheet of Array.from(document.styleSheets)) {
			try {
				const s = to.createElement('style');
				s.textContent = Array.from(sheet.cssRules, (r) => r.cssText).join('\n');
				to.head.append(s);
			} catch {
				if (sheet.href) {
					const l = to.createElement('link');
					l.rel = 'stylesheet';
					l.href = sheet.href;
					to.head.append(l);
				}
			}
		}
	}

	async function togglePip() {
		if (pipWin) {
			pipWin.close();
			return;
		}
		await openPip(false);
	}

	let pipOpening = false; // 双击 / 连按 P：第二次别再 requestWindow
	async function openPip(auto: boolean) {
		if (pipWin || pipOpening) return;
		pipOpening = true;
		try {
			await openPipInner(auto);
		} finally {
			pipOpening = false;
		}
	}
	async function openPipInner(auto: boolean) {
		const dpip = (globalThis as unknown as { documentPictureInPicture: { requestWindow(o: object): Promise<Window> } })
			.documentPictureInPicture;
		// 小窗尺寸记住：每个人摆课件的方式不同，上次拖成什么样这次就还是什么样
		let size = { width: 560, height: 200 };
		try {
			const raw = JSON.parse(localStorage.getItem('cl.pipSize') ?? 'null');
			if (raw && raw.width >= 240 && raw.height >= 80) size = { width: raw.width, height: raw.height };
		} catch {
			/* 用默认 */
		}
		let w: Window;
		try {
			w = await dpip.requestWindow(size);
		} catch (e) {
			// 浏览器拒开小窗：主页面字幕照常，告诉学生怎么办。
			// 12-01 线上 3 次全是 "Internal error: no window"，UA 报 Chrome 132（正版 Chrome 早自动升到 15x）
			// → 多半是带 Chromium 内核的国产 / 套壳浏览器：API 露出来了，但宿主没实现小窗（Electron / CEF / Tauri
			// 社区同一报错，见 tauri#14411、cef#3685）。这种情况点几次都开不了，直接说换浏览器。
			const msg = e instanceof Error ? e.message : String(e);
			const host = /no window/i.test(msg);
			if (auto) {
				// 自动开失败：记一次、注销、降成手动，不重试，也不在主页面弹（学生此刻看不见主页面）
				live?.track('pip_fail', { auto: true, err: msg.slice(0, 200), ua: navigator.userAgent.slice(0, 200) });
				unAutoPip?.();
				unAutoPip = null;
				pipCapNow = host ? 'none' : 'manual';
				return;
			}
			if (host) pipCapNow = 'none';
			pipFail = host
				? '这个浏览器开不了小窗（字幕在这页照常出）。想用小窗请换 Chrome 或 Edge 打开'
				: '小窗这次没打开，再点一次试试（字幕在这页照常出）';
			live?.track('pip_fail', { auto: false, err: msg.slice(0, 200), ua: navigator.userAgent.slice(0, 200) });
			clearTimeout(pipFailTimer);
			pipFailTimer = setTimeout(() => (pipFail = ''), 6000);
			console.warn('pip requestWindow failed', e);
			return;
		}
		live?.track('pip_open', { auto });
		pipAuto = auto;
		pipOpenedAt = Date.now();
		if (document.visibilityState === 'hidden') pipDuringAway = true;
		copyStyles(w.document);
		w.document.title = `ClassLive · ${course}`;
		// 焦点在小窗里时按键也要管用（M 标记、+/− 字号、P 收回）
		w.addEventListener('keydown', onKey);
		const app = mount(PipCaptions, {
			target: w.document.body,
			props: {
				player: shown,
				theme: () => theme,
				// 小窗是学生真正盯着的那块：状态出岔子要在这里也看得见，字号 / 模式跟主页面走
				view: () => ({ status: statusText, ok: statusOk, scale: SCALES[scaleIdx], mode, marked: markedIds, note: pipNote() }),
				onmark: toggleMark,
				onmarkLatest: markLatest,
				onscale: (d: number) => setScale(scaleIdx + d),
				onback: () => {
					window.focus();
					w.close();
				}
			}
		});
		pipWin = w;
		// 学生盯的是小窗：在小窗里点一下也算「人在」（自动下课倒计时作废）
		w.addEventListener('pointerdown', userActive);
		// 主页面藏起来时它那把屏幕唤醒锁会被浏览器收走（规范：只有看得见的文档能持有）；
		// 小窗自己是看得见的文档 → 由小窗再持一把，盯小窗时屏幕不熄。拿不到就静默降级。
		const pipLock = holdWakeLock({
			wakeLock: (w.navigator as unknown as { wakeLock?: NonNullable<WakeDeps['wakeLock']> }).wakeLock ?? null,
			doc: w.document as unknown as WakeDeps['doc']
		});
		w.addEventListener('pagehide', () => {
			pipLock.release();
			persist('cl.pipSize', JSON.stringify({ width: w.innerWidth, height: w.innerHeight }));
			unmount(app);
			pipWin = null;
			live?.track('pip_close', { ms: Date.now() - pipOpenedAt, auto: pipAuto });
			pipAuto = false;
		});
	}

	/** 小窗顶上那条：自动下课倒计时 / 额度提示 / 额度用完 —— 主页面横幅里会让人「错过就下课」的几条 */
	function pipNote(): string {
		if (autoNote) return autoNote.replace('动一下鼠标', '点一下小窗');
		const st = sess?.status;
		if ((st === 'reconnecting' || st === 'error') && quotaOut()) return '今天的网页额度用完了，识别已经停了';
		// 本机翻译的提示只挂在主页面，小窗里得说一声（下载要在看得见的页面里点，OCR 12-10）
		if (!mtNo && mode !== 'en' && sess?.mtState === 'offer') return '有几句云端没译出来，回主页面可开本机翻译';
		return '';
	}

	/** 「不用」/「先看英文」：横幅收起，这节课也别再去试本机翻译 */
	function declineMt() {
		mtNo = true;
		sess?.declineMt();
	}

	/** 今天的网页额度是不是已经用完（Soniox 到点结束流后的重连 / 报错不该说成「网断了」） */
	function quotaOut(): boolean {
		const at = live?.quotaEndsAt ?? null;
		return at !== null && Date.now() >= at - 5000;
	}

	/** 弹窗的 60 s：只在看得见时计（切走就由 onVis 停掉） */
	function armBackAsk() {
		if (backAskTimer) clearTimeout(backAskTimer);
		backAskTimer = setTimeout(() => {
			if (backAsk) void endClass(true, 'back-timeout');
		}, 60_000);
	}

	/**
	 * 下课。`force=false`（点「下课」）→ 先弹卡问要不要笔记，选了再带着 `note` 回来；
	 * 自动下课 / 离开回来答「下课了」不弹卡，按整节课时长定（`defaultNote`：≥10 分钟生成）。
	 */
	async function endClass(force = false, reason: EndReason = 'user', note?: boolean) {
		if (!force && live) {
			if (!ending) endAsk = true;
			return;
		}
		endAsk = false;
		demo.pause();
		if (document.fullscreenElement) await document.exitFullscreen().catch(() => {});
		if (live) {
			if (ending) return; // 确认后连点：只收一次尾
			ending = true;
			const h = live;
			// OCR C：end 抛了（断网 / 写盘失败）也要接着进课后页，别卡在「正在收尾…」
			await h.end(reason, { note: note ?? defaultNote(classS()) }).catch((e: unknown) => console.warn('下课收尾出错', e));
			// 下课不再自动下载（Owen 12-09）：字幕都在服务器和这台电脑上，课后页随时能下
			await goto(`/after?session=${encodeURIComponent(h.session_id)}`);
			return;
		}
		await goto('/');
	}
</script>

<svelte:head><title>{course} · ClassLive</title></svelte:head>

{#snippet recapBody(big: boolean)}
	{#if recap}
		<header class="rc-head">
			<p class="rc-title">
				{recap.guessed ? `像是「${recap.card.course}」的下一节` : `「${recap.card.course}」上一节`}{#if big && recap.date}<span class="d">{recap.date}</span>{/if}
			</p>
			<button class="pill-btn" type="button" onclick={() => (recapNo = true)}>{recap.guessed ? '不是这门' : '收起'}</button>
		</header>
		{#if recap.card.points.length}
			<p class="rc-hint">先想想这几个是什么，再点开对一下</p>
			<ul class="rc-points">
				{#each recap.card.points.slice(0, big ? 3 : 6) as pt, i (i)}
					<li>
						<button
							type="button"
							class="rc-pt"
							aria-expanded={!!recapShown[i]}
							onclick={() => (recapShown = { ...recapShown, [i]: !recapShown[i] })}>{pt.name}</button
						>
						{#if recapShown[i] && pt.explain}<p class="rc-ex">{pt.explain}</p>{/if}
					</li>
				{/each}
			</ul>
		{/if}
		{#if recap.card.duties.length}
			<p class="rc-sub">快到了</p>
			<ul class="rc-list">
				{#each recap.card.duties as x, i (i)}
					<li>{x.title}{#if x.when}<span class="d">{x.when}</span>{/if}</li>
				{/each}
			</ul>
		{/if}
		{#if recap.card.open.length}
			<p class="rc-sub">上节没弄懂</p>
			<ul class="rc-list">
				{#each recap.card.open as x, i (i)}<li>{x}</li>{/each}
			</ul>
		{/if}
	{/if}
{/snippet}
<svelte:window
	onkeydown={onKey}
	onpointerdown={(e) => {
		userActive();
		// 「更多」/「一些事儿」开着时点外面就收起
		if ((more || dutyOpen) && !(e.target as HTMLElement | null)?.closest?.('.dock-in')) more = dutyOpen = false;
	}}
	ondragenter={(e) => {
		if (!dragHasFiles(e)) return;
		e.preventDefault();
		slideDepth++;
		slideDrag = true;
	}}
	ondragover={(e) => {
		if (!dragHasFiles(e)) return;
		e.preventDefault();
		if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
	}}
	ondragleave={(e) => {
		slideDepth = Math.max(0, slideDepth - 1);
		// relatedTarget 为空 = 拖出窗口或 Esc 取消：计数可能没配平，直接复位，别让遮罩一直盖着
		if (!slideDepth || !e.relatedTarget) {
			slideDepth = 0;
			slideDrag = false;
		}
	}}
	ondrop={(e) => {
		if (!dragHasFiles(e)) return;
		e.preventDefault();
		slideDepth = 0;
		slideDrag = false;
		more = true;
		void addSlides([...(e.dataTransfer?.files ?? [])]);
	}}
	onbeforeunload={(e) => {
		// 上课中关标签页 / 刷新：浏览器弹一句确认。字幕已逐句存好，拦的是「不小心关掉、这节课就断了」
		// 点了顶上「网页有新版本 → 刷新」的不拦：那是有意的，刷新后会接回这节课（UpdateBar 置的标记）
		if (live && !ending && sess?.status !== 'ended' && !(globalThis as { __clReload?: boolean }).__clReload) e.preventDefault();
	}}
/>

<div
	class="room"
	class:idle
	class:with-rail={rail}
	data-cap={theme}
	style:--cap-scale={SCALES[scaleIdx]}
	onpointermove={wake}
	onpointerdown={wake}
	onfocusin={wake}
	role="presentation"
>
	{#if slideDrag}
		<!-- 课上把课件拖进来：整页一层薄罩 + 一句话，松手就读 -->
		<div class="slide-drop" aria-hidden="true"><p>松手读课件，挑出的术语这节就用上</p></div>
	{/if}
	<!-- 控制条在底部正中（开课胶囊原地变成它，view-transition-name: dock）：电平条 + 计时 | 字幕 | 小窗 | 更多 | 下课。
	     不常用的（麦克风、说话人、字号、底色、全屏、侧栏）收进「更多」，从控制条上方弹出 -->
	<div class="dock-wrap">
		<div class="dock-in">
			{#if duties.length}
				<div class="duty">
				<button
					class="duty-chip"
					type="button"
					onclick={() => {
						dutyOpen = !dutyShow;
						more = false;
					}}
					aria-expanded={dutyShow}
					aria-controls="duty-panel"
					title="老师说到的截止和安排"
				>
					一些事儿<span class="n">{duties.length}</span>
				</button>
			{#if dutyShow}
				<div class="more-panel duty-panel" id="duty-panel" role="group" aria-label="一些事儿">
					<p class="mp-course">老师说到的截止和安排。是听出来的，记下前看一眼原话</p>
					<ul class="duty-list">
						{#each duties as d (d.id)}
							{@const when = dutyWhen(d)}
							<li>
								<p class="d-title">{#if d.type}<span class="d-type">{d.type}</span>{/if}{d.title || d.quote}</p>
								{#if when}<p class="d-when">{when}</p>{/if}
								{#if d.quote && d.title}<p class="d-quote" lang="en">{d.quote}</p>{/if}
								<span class="d-act">
									<button class="pill-btn" type="button" onclick={() => void decideDuty(d, 'ignore')}>忽略</button>
									<button class="pill-btn keep" type="button" onclick={() => void decideDuty(d, 'keep')}>记下</button>
								</span>
							</li>
						{/each}
					</ul>
					{#if dutyErr}<p class="d-err" role="status">{dutyErr}</p>{/if}
				</div>
			{/if}
				</div>
			{/if}
			{#if more}
				<div class="more-panel" id="more-panel" role="group" aria-label="更多设置">
					<p class="mp-course" title={course}>{course}</p>
					{#if phase === 'live' && live}
						<div class="mp-row">
							<span>麦克风</span>
							<MicMenu onpick={pickMic} current={micCur} compact={false} />
						</div>
						<div class="mp-row">
							<span>区分说话人<small>换人说话时标出 A / B。偶尔会多出几个词，平时建议关；切换时识别重连约 1 秒。</small></span>
							<button class="pill-btn" type="button" role="switch" aria-checked={diarize} onclick={toggleDiarize}>{diarize ? '开着' : '关着'}</button>
						</div>
						<div class="mp-row slides">
							<span>课件<small>{slideNote || '挑出里面的术语，这节翻译马上用上。也可以直接拖进这页。'}</small></span>
							<button class="pill-btn" type="button" disabled={slideBusy} onclick={() => slideInput?.click()}>{slideBusy ? '在读…' : '传课件'}</button>
							<input bind:this={slideInput} type="file" accept=".pdf,.pptx,.docx" multiple hidden onchange={pickSlides} />
						</div>
					{/if}
					<div class="mp-row">
						<span>字号</span>
						<span class="group">
							<button class="tool" type="button" onclick={() => setScale(scaleIdx - 1)} disabled={scaleIdx === 0} aria-label="字小一点" title="字小一点（−）">
								<span class="a sm">A</span>
							</button>
							<button
								class="tool"
								type="button"
								onclick={() => setScale(scaleIdx + 1)}
								disabled={scaleIdx === SCALES.length - 1}
								aria-label="字大一点"
								title="字大一点（+）"
							>
								<span class="a">A</span>
							</button>
						</span>
					</div>
					<div class="mp-row">
						<span>字幕底色</span>
						<button class="pill-btn" type="button" onclick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>{theme === 'dark' ? '深色' : '亮色'}</button>
					</div>
					<div class="mp-row">
						<span>全屏<small>快捷键 F</small></span>
						<button class="pill-btn" type="button" role="switch" aria-checked={full} onclick={toggleFull}>{full ? '开着' : '关着'}</button>
					</div>
					<div class="mp-row rail-row">
						<span>侧栏<small>实时总结和没听懂</small></span>
						<button class="pill-btn" type="button" role="switch" aria-checked={rail} onclick={toggleRail}>{rail ? '开着' : '关着'}</button>
					</div>
				</div>
			{/if}

			<div class="bar dock" role="toolbar" aria-label="上课控制">
				<span class="meter" class:warn={!statusOk} title={statusText}>
					<LevelBars level={phase === 'live' && sess ? sess.level : null} />
					{#if !statusOk}<span class="status">{statusText}</span>{/if}
					<span class="clock">{clock}</span>
					<span class="sr" role="status">{statusText}</span>
				</span>
				<span class="sep" aria-hidden="true"></span>
				<div
					class="seg"
					role="radiogroup"
					aria-label="显示哪种字幕"
					tabindex="-1"
					style:--i={MODES.findIndex((m) => m.id === mode)}
					onkeydown={segKey}
				>
					<span class="seg-thumb" aria-hidden="true"></span>
					{#each MODES as m (m.id)}
						<button
							type="button"
							role="radio"
							data-mode={m.id}
							aria-checked={mode === m.id}
							tabindex={mode === m.id ? 0 : -1}
							onclick={() => setMode(m.id)}>{m.label}</button
						>
					{/each}
				</div>
				<span class="sep" aria-hidden="true"></span>
				{#if pipSupported}
					<button class="tool wide" type="button" onclick={togglePip} aria-pressed={!!pipWin} title="置顶小窗（P）">
						<span><span class="pip-verb">{pipWin ? '收回' : '置顶'}</span>小窗</span>
					</button>
				{/if}
				<button
					class="tool wide"
					type="button"
					onclick={() => {
						more = !more;
						dutyOpen = false;
					}}
					aria-expanded={more}
					aria-controls="more-panel"
				>
					<span>更多</span>
				</button>
				<button class="end" type="button" onclick={() => void endClass()}>
					{ending ? '正在收尾…' : '下课'}
				</button>
			</div>
		</div>
	</div>

	<!-- 下课问要不要笔记：挂在 .stage 外面（.stage > * 的 margin / max-width 会把居中的弹窗顶到左上） -->
	{#if endAsk}
		<EndDialog classS={classS()} {theme} onchoose={(note) => void endClass(true, 'user', note)} oncancel={() => (endAsk = false)} />
	{/if}

	<main class="stage">
		{#if phase === 'live' && (liveError || (sess?.status === 'error' && rows.length === 0))}
			<div class="empty">
				<p class="big">{liveError ? '这节课没开成' : '这节课断了'}</p>
				<p class="small">{liveError || sess?.message}</p>
				<button class="soft" type="button" onclick={() => goto('/')}>回开课页（可换通行码）</button>
			</div>
		{:else if phase === 'live' && rows.length === 0 && !src.draftEn}
			<div class="empty">
				{#if sess?.status === 'silent'}
					<p class="big">6 秒没听到声音</p>
					<p class="small">检查麦克风有没有选对、被静音。</p>
					<div><MicMenu onpick={pickMic} current={micCur} compact={false} /></div>
				{:else if sess?.status === 'reconnecting'}
					<p class="big">网断了，正在重连</p>
					<p class="small">连上后接着出。</p>
				{:else if sess?.status === 'listening'}
					<p class="big">正在听，等老师开口…</p>
					<p class="small">说完一句稍等一下。</p>
				{:else if sess?.step === 'mic' || !sess}
					<p class="big">正在接麦克风…</p>
					<p class="small">浏览器问麦克风时点允许。</p>
				{:else if sess.step === 'asr'}
					<p class="big">正在连识别…</p>
					<p class="small">一般两三秒。</p>
				{:else}
					<p class="big">正在准备识别核心…</p>
					<p class="small">第一次要下载约 13 MB，之后浏览器会记住。</p>
				{/if}
				{#if recap && !recapNo}
					<section class="recap" aria-label="上节回顾">{@render recapBody(true)}</section>
				{/if}
			</div>
		{:else if phase === 'demo' || phase === 'live'}
			{#if backAsk}
				<!-- ⭐ 2026-11-26：离开 ≥90 s 回来先问一声(合盖大概率是下课了);60 s 不答自动下课 -->
				<div class="banner backask" role="alertdialog" aria-label="还在上课吗">
					<span
						>刚才离开了 {backAsk.awayS >= 60 ? `${Math.round(backAsk.awayS / 60)} 分钟` : `${backAsk.awayS} 秒`} —— 还在上课吗?{#if leaveNote}<small
								class="leave">{leaveNote}</small
							>{/if}</span
					>
					<span class="backask-buttons">
						<button class="soft" type="button" onclick={() => backAnswer(true)}>还在上,继续</button>
						<button class="end" type="button" onclick={() => backAnswer(false)}>下课了</button>
					</span>
				</div>
			{:else if autoNote}
				<p class="banner" role="status">{autoNote}</p>
			{:else if leaveNote}
				<p class="banner leave-banner" role="status">
					<span>{leaveNote}</span>
					<button class="soft" type="button" onclick={() => (leaveNote = '')}>知道了</button>
				</p>
			{:else if pipFail}
				<p class="banner" role="status">{pipFail}</p>
			{:else if micNote}
				<p class="banner" role="status">{micNote}</p>
			{:else if phase === 'live' && sess && sess.status !== 'listening' && sess.status !== 'starting' && sess.status !== 'ended'}
				<p class="banner" role="status">
					{#if (sess.status === 'reconnecting' || sess.status === 'error') && quotaOut()}
						今天的网页额度用完了，识别已经停了。已经出来的字幕都存着，可以直接下课。
					{:else}
						{sess.status === 'silent' ? '6 秒没听到声音，检查一下麦克风' : sess.status === 'reconnecting' ? '网断了，正在自动重连（字幕恢复后接着出，不用重开课）' : sess.message}
					{/if}
				</p>
			{:else if sess && !mtNo && mode !== 'en' && (sess.mtState === 'offer' || sess.mtState === 'downloading' || sess.mtState === 'failed')}
				<!-- 云端翻译放弃了几句：浏览器自带的本机翻译能顶上，但语言包第一次下载必须由用户点（Translator API 的规矩） -->
				<p class="banner mt-banner" role="status">
					{#if sess.mtState === 'downloading'}
						<span>正在下载本机翻译（第一次要等十来秒）…</span>
						<span class="mt-buttons">
							<button class="soft" type="button" onclick={declineMt}>先看英文</button>
						</span>
					{:else if sess.mtState === 'failed'}
						<span>本机翻译这次没装上，没译出来的几句先看英文。</span>
						<span class="mt-buttons">
							<button class="soft" type="button" onclick={() => (mtNo = true)}>知道了</button>
						</span>
					{:else}
						<span>云端翻译暂时连不上，有几句只有英文。可以先用浏览器自带的本机翻译顶上：第一次要下载约 80 MB，译得没那么准。</span>
						<span class="mt-buttons">
							<button class="soft" type="button" onclick={declineMt}>不用</button>
							<button class="end" type="button" onclick={() => void sess.enableMt()}>用本机翻译</button>
						</span>
					{/if}
				</p>
			{/if}
			<Stream
				bind:this={stream}
				bind:following
				{rows}
				draftEn={src.draftEn}
				draftZh={src.draftZh}
				{mode}
				marked={markedIds}
				onmark={toggleMark}
				reviewable
				announce={phase === 'live'}
			/>
		{:else}
			<div class="empty">
				{#if phase === 'listening'}
					<p class="big">正在听，等老师开口…</p>
					<p class="small">说完一句稍等一下。</p>
					<!-- 设计稿预览（?state=listening&srv=…，只在 dev）：课前回顾长什么样 -->
					{#if recap && !recapNo}
						<section class="recap" aria-label="上节回顾">{@render recapBody(true)}</section>
					{/if}
				{:else if phase === 'nomic'}
					<p class="big">6 秒没听到声音</p>
					<p class="small">检查麦克风有没有选对、被静音。</p>
					<div><MicMenu onpick={async () => false} compact={false} /></div>
				{:else}
					<p class="big">网断了，正在重连</p>
					<p class="small">第 2 次尝试。这段时间的声音先存在本机，连上后把字幕补上。</p>
				{/if}
			</div>
		{/if}
	</main>

	{#if phase === 'demo' || phase === 'live'}
		<!-- 侧栏开关：右上角常驻（Owen 12-10：不要再进「更多」找）；开着时贴在侧栏左边，关着时贴屏幕右边 -->
		<button
			class="rail-toggle"
			type="button"
			aria-pressed={rail}
			aria-label={rail ? '收起侧栏' : '展开侧栏'}
			title={rail ? '收起侧栏（S）' : '展开侧栏：实时总结和没听懂（S）'}
			onclick={toggleRail}
		>
			<svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
				<rect x="2.75" y="3.75" width="14.5" height="12.5" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.5" />
				<path d="M12.5 4v12" stroke="currentColor" stroke-width="1.5" />
				<rect class="pane" x="12.5" y="4.5" width="4" height="11" rx="1" fill="currentColor" />
			</svg>
		</button>
	{/if}
	{#if rail && (phase === 'demo' || phase === 'live')}
		<aside class="rail" aria-label="这节课">
			<div
				class="tabs"
				role="tablist"
				aria-label="侧栏内容"
				tabindex="-1"
				style:--i={railTab === 'sum' ? 0 : 1}
				onkeydown={tabKey}
			>
				<span class="seg-thumb" aria-hidden="true"></span>
				<button
					type="button"
					role="tab"
					id="tab-sum"
					data-tab="sum"
					aria-controls="rail-sum"
					aria-selected={railTab === 'sum'}
					tabindex={railTab === 'sum' ? 0 : -1}
					onclick={() => setRailTab('sum')}>实时总结{#if chapters.length}<span class="n">{chapters.length}</span>{/if}</button
				>
				<button
					type="button"
					role="tab"
					id="tab-marks"
					data-tab="marks"
					aria-controls="rail-marks"
					aria-selected={railTab === 'marks'}
					tabindex={railTab === 'marks' ? 0 : -1}
					onclick={() => setRailTab('marks')}>没听懂{#if marks.length}<span class="n">{marks.length}</span>{/if}</button
				>
			</div>

			<div class="summary" id="rail-sum" role="tabpanel" aria-labelledby="tab-sum" hidden={railTab !== 'sum'}>
				{#if recap && !recapNo && (rows.length > 0 || src.draftEn)}
					<details class="recap-mini">
						<summary>上节回顾{#if recap.date}<span class="d">{recap.date}</span>{/if}</summary>
						{@render recapBody(false)}
					</details>
				{/if}
				{#if !sumOn}
					<p class="hint">示例回放没有实时总结。真上课时，这里每讲完一个话题就多一章：标题、这一章讲了什么、要点。</p>
				{:else if chapters.length === 0}
					<div class="sum-empty">
						<p class="lead">{sumError && sumLoaded ? '总结暂时取不到' : '讲一会儿就有第一章'}</p>
						<p class="hint">
							{sumError && sumLoaded
								? '字幕不受影响，稍后自动再试。'
								: '服务器每 20 秒读一次这节课的字幕，话题一收口就把这一章写出来：标题、讲了什么、要点。'}
						</p>
					</div>
				{:else}
					<div class="sum-scroll" bind:this={sumBox} onscroll={onSumScroll}>
						<ChapterList {chapters} timeOf={rowTime} onjump={jump} canJump={rowOnScreen} />
					</div>
					<p class="sum-foot" role="status">
						{sumError ? '这会儿连不上服务器，显示的是上一版' : sumAge}
					</p>
				{/if}
			</div>

			<div class="marks" id="rail-marks" role="tabpanel" aria-labelledby="tab-marks" hidden={railTab !== 'marks'}>
				{#if marks.length === 0}
					<p class="hint">点一下哪句字幕，或按 <kbd>M</kbd> 标记最新一句。标记会列在这里，点它就跳回那句。</p>
				{:else}
					<ol>
						{#each marks as m (m.id)}
							<li>
								<button type="button" class="mark" onclick={() => jump(m.id)}>
									<span class="t">{fmt(at(m.id))}</span>
									<span class="txt">{m.zh || m.en}</span>
								</button>
								<button type="button" class="x" onclick={() => toggleMark(m)} aria-label="取消这个标记">
									<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" /></svg>
								</button>
							</li>
						{/each}
					</ol>
				{/if}
			</div>

			<!-- 同步正常就不占地方；只有出岔子（存不住 / 连不上 / 出错）才说，失败不许静默 -->
			{#if phase === 'live' && syncTrouble}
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
	{/if}
</div>

<style>
	.room {
		view-transition-name: stage;
		position: relative;
		height: 100dvh;
		overflow: hidden;
		background: var(--glass-ground);
		color: var(--on-glass);
		font-family: var(--cl-font);
		-webkit-font-smoothing: antialiased;
		/* 整屏字幕的基准字号随屏幕宽度走：1440 宽约 19px，2560 宽约 25px，再乘 A−/A+ 的倍数 */
		--cap-base: clamp(16px, 0.55vw + 11px, 26px);
		--z: calc(var(--cap-base) * var(--cap-scale));
		transition:
			background-color var(--move) var(--ease),
			color var(--move) var(--ease);
	}
	.room.idle {
		cursor: none;
	}
	.room :global(::selection) {
		background: oklch(1 0 0 / 0.2);
	}
	.room[data-cap='light'] :global(::selection) {
		background: oklch(0.2 0.01 60 / 0.14);
	}

	/* 控制条：底部正中的一条胶囊，浮在字幕上面；人不动 2.5 秒就淡出，动一下回来 */
	.dock-wrap {
		position: absolute;
		left: 0;
		right: 0;
		bottom: clamp(16px, 3.2vh, 32px);
		z-index: 2;
		display: flex;
		justify-content: center;
		padding: 0 16px;
		pointer-events: none;
		/* 开侧栏时整条往左挪半个侧栏宽 = 在剩下的区域里居中；用 transform，不让浏览器每帧重排 */
		transition: transform var(--move) var(--ease);
	}
	.with-rail .dock-wrap {
		transform: translateX(calc(var(--rail-w) / -2));
	}
	/* 隐去的是控制条本身；「一些事儿」有没处理的就留在原位、变淡（像播放器的锁：有事就常驻） */
	.idle .dock {
		opacity: 0;
		transform: translateY(6px);
	}
	.idle .dock,
	.idle .dock * {
		pointer-events: none;
	}
	.idle .duty-chip {
		opacity: 0.55;
	}
	.room {
		--dock-shadow: 0 12px 40px oklch(0 0 0 / 0.35);
	}
	.room[data-cap='light'] {
		--dock-shadow: 0 10px 30px oklch(0.3 0.01 60 / 0.12);
	}
	.dock-in {
		position: relative;
		max-width: 100%;
		pointer-events: auto;
	}
	.dock {
		view-transition-name: dock;
		display: flex;
		align-items: center;
		gap: 4px;
		height: 56px;
		box-sizing: border-box;
		padding: 0 7px 0 18px;
		border-radius: var(--radius-pill);
		border: 1px solid var(--glass-line);
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 5%);
		box-shadow: var(--dock-shadow);
		font-size: var(--fs-s);
		white-space: nowrap;
		transition:
			opacity var(--move) var(--ease),
			transform var(--move) var(--ease);
	}
	.meter {
		display: inline-flex;
		align-items: center;
		gap: 10px;
		padding-right: 4px;
		color: var(--on-glass);
	}
	.meter.warn :global(.bars) {
		color: var(--on-glass-3);
	}
	.status {
		color: var(--on-glass);
		font-weight: 600;
	}
	.clock {
		color: var(--on-glass-2);
		font-variant-numeric: tabular-nums;
	}
	.sr {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}
	.sep {
		flex: none;
		width: 1px;
		height: 22px;
		margin: 0 6px;
		background: var(--glass-line);
	}

	/* 「更多」：从控制条右上方弹出的一张卡，一行一项 */
	.more-panel {
		position: absolute;
		right: 0;
		bottom: calc(100% + 10px);
		width: min(340px, calc(100vw - 32px));
		box-sizing: border-box;
		display: grid;
		padding: 8px 16px;
		border-radius: var(--radius-m, 16px);
		border: 1px solid var(--glass-line);
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 6%);
		box-shadow: var(--dock-shadow);
		font-size: var(--fs-s);
		transform-origin: 100% 100%;
		animation: panel-in var(--spring-open-dur) var(--spring-open) both;
	}
	@keyframes panel-in {
		from {
			opacity: 0;
			transform: translateY(8px) scale(0.97);
		}
	}

	/* 一些事儿：控制条左边一颗小胶囊，只报数。出现时慢慢淡入，不位移、不闪（外围提示，不抢字幕的眼睛） */
	/* 胶囊和它的浮层一起挂在控制条左边：浮层从胶囊正上方长出来 */
	.duty {
		position: absolute;
		right: calc(100% + 10px);
		bottom: 8px;
	}
	.duty-chip {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		height: 40px;
		padding: 0 8px 0 16px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 5%);
		box-shadow: var(--dock-shadow);
		color: var(--on-glass);
		font-size: var(--fs-s);
		white-space: nowrap;
		cursor: pointer;
		animation: chip-in 400ms ease-out both;
		transition:
			opacity var(--move) var(--ease),
			background-color var(--fast) var(--ease);
	}
	.duty-chip:hover,
	.duty-chip[aria-expanded='true'] {
		background: color-mix(in oklch, var(--glass-ground), var(--on-glass) 10%);
		opacity: 1;
	}
	.duty-chip:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
	}
	.duty-chip .n {
		min-width: 24px;
		height: 24px;
		border-radius: var(--radius-pill);
		background: var(--glass-raise);
		font-size: var(--fs-xs);
		line-height: 24px;
		text-align: center;
		font-variant-numeric: tabular-nums;
	}
	@keyframes chip-in {
		from {
			opacity: 0;
		}
	}
	.duty-panel {
		right: auto;
		left: 0;
		width: min(380px, calc(100vw - 32px));
		max-height: min(60vh, 520px);
		overflow-y: auto;
		overscroll-behavior: contain;
		transform-origin: 0 100%;
	}
	.duty-list {
		margin: 0;
		padding: 0;
		list-style: none;
	}
	.duty-list li {
		display: grid;
		gap: 4px;
		padding: 12px 0;
		border-top: 1px solid var(--glass-line);
	}
	.d-title {
		margin: 0;
		color: var(--on-glass);
		line-height: 1.5;
	}
	.d-type {
		margin-right: 8px;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
	}
	.d-when,
	.d-quote,
	.d-err {
		margin: 0;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		line-height: 1.5;
	}
	.d-quote {
		color: var(--on-glass-3);
	}
	.d-err {
		padding: 8px 0 4px;
		color: var(--on-glass);
	}
	.d-act {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		margin-top: 6px;
	}
	.pill-btn.keep {
		border-color: transparent;
		background: var(--on-glass);
		color: var(--glass-ground);
	}
	.pill-btn.keep:hover {
		background: var(--on-glass-2);
		color: var(--glass-ground);
	}

	/* 课前回顾：字幕出来前占舞台顶上（状态那行留在底部、第一句字幕出现的位置不变） */
	.recap {
		order: -1;
		margin-bottom: auto;
		max-width: 34em;
		padding-top: 4px;
		font-size: var(--fs-s);
		color: var(--on-glass);
	}
	.rc-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 16px;
	}
	.rc-title {
		margin: 0;
		font-size: var(--fs-m);
		font-weight: 600;
		line-height: 1.4;
	}
	.rc-title .d,
	.rc-list .d,
	.recap-mini summary .d {
		margin-left: 10px;
		color: var(--on-glass-3);
		font-size: var(--fs-xs);
		font-weight: 400;
		font-variant-numeric: tabular-nums;
	}
	.rc-hint,
	.rc-sub {
		margin: 16px 0 6px;
		color: var(--on-glass-3);
		font-size: var(--fs-xs);
	}
	.rc-points,
	.rc-list {
		margin: 0;
		padding: 0;
		list-style: none;
		display: grid;
		gap: 4px;
	}
	.rc-pt {
		padding: 6px 0;
		border: 0;
		background: none;
		color: var(--on-glass);
		font: inherit;
		text-align: left;
		text-decoration: underline dotted var(--on-glass-3);
		text-underline-offset: 4px;
		cursor: pointer;
	}
	.rc-pt[aria-expanded='true'] {
		text-decoration: none;
	}
	.rc-pt:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
		border-radius: 4px;
	}
	.rc-ex {
		margin: 0 0 6px;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		line-height: 1.6;
	}
	.rc-list li {
		color: var(--on-glass-2);
		line-height: 1.5;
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
	.recap-mini .rc-head {
		margin-top: 10px;
	}
	.recap-mini .rc-title {
		font-size: var(--fs-s);
	}
	.mp-course {
		margin: 6px 0 4px;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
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
	.pill-btn {
		flex: none;
		min-width: 56px;
		height: 32px;
		padding: 0 12px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		background: transparent;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease);
	}
	.pill-btn:hover,
	.pill-btn[aria-checked='true'] {
		background: var(--glass-hover);
		color: var(--on-glass);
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
	.pill-btn:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
	}
	.pill-btn:disabled {
		cursor: default;
		opacity: 0.6;
	}
	.slide-drop {
		position: fixed;
		inset: 12px;
		z-index: 30;
		display: grid;
		place-items: center;
		border: 1.5px dashed var(--glass-line);
		border-radius: var(--radius, 16px);
		background: color-mix(in oklch, var(--glass-ground), transparent 25%);
		pointer-events: none;
		animation: slide-drop-in var(--fast) ease-out both;
	}
	.slide-drop p {
		margin: 0;
		color: var(--on-glass);
		font-size: var(--fs-l);
	}
	@keyframes slide-drop-in {
		from {
			opacity: 0;
		}
	}

	.group {
		display: flex;
	}
	button {
		font-family: inherit;
		color: inherit;
	}
	.tool {
		height: 34px;
		min-width: 34px;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 7px;
		padding: 0 8px;
		border: 0;
		border-radius: var(--radius-pill);
		background: transparent;
		color: var(--on-glass-2);
		font-size: var(--fs-s);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.tool.wide {
		height: 42px;
		padding: 0 14px;
	}
	.tool:hover:not(:disabled) {
		background: var(--glass-hover);
		color: var(--on-glass);
	}
	.tool:active:not(:disabled) {
		transform: scale(0.95);
	}
	.tool:disabled {
		color: var(--on-glass-3);
		opacity: 0.5;
		cursor: default;
	}
	.tool[aria-pressed='true'] {
		color: var(--on-glass);
		background: var(--glass-hover);
	}
	.tool:focus-visible,
	.end:focus-visible,
	.soft:focus-visible {
		outline: 2px solid var(--on-glass);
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
	.a {
		font: 600 var(--fs-m) / 1 var(--cl-font);
	}
	.a.sm {
		font-size: var(--fs-xs);
	}
	.end {
		margin-left: 6px;
		height: 42px;
		padding: 0 22px;
		border: 0;
		border-radius: var(--radius-pill);
		background: var(--on-glass);
		color: var(--glass-ground);
		font-size: var(--fs-s);
		font-weight: 600;
		white-space: nowrap;
		cursor: pointer;
		transition:
			opacity var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.end:hover {
		opacity: 0.88;
	}
	.end:active {
		transform: scale(0.97);
	}

	/* 字幕占满整屏：上缘留出工具条的位置，往上的旧句在 Stream 里自己淡出 */
	.stage {
		position: absolute;
		inset: 0;
		/* 字幕区变窄要重新折行，换成 transform 会把字压扁；开关侧栏是偶尔一次的 200 ms，留着 */
		transition: right var(--move) var(--ease); /* unslop-anything-ignore animate-layout：宽度变了字要重新折行 */
		box-sizing: border-box;
		padding: clamp(40px, 6vh, 72px) clamp(20px, 7vw, 140px) clamp(104px, 15vh, 144px);
	}
	.stage > :global(*) {
		max-width: min(1320px, calc(var(--z) * 34));
		margin: 0 auto;
	}

	.with-rail .stage {
		right: var(--rail-w);
	}

	/* 模式切换：三段，底下一块滑块跟着走 */
	.seg {
		position: relative;
		display: grid;
		grid-template-columns: repeat(3, 1fr);
		padding: 3px;
		border-radius: var(--radius-pill);
		box-shadow: inset 0 0 0 1px var(--glass-line);
	}
	.seg button {
		position: relative;
		z-index: 1;
		height: 34px;
		padding: 0 14px;
		border: 0;
		background: none;
		color: var(--on-glass-2);
		font-size: var(--fs-s);
		cursor: pointer;
		transition: color var(--fast) var(--ease);
	}
	.seg button[aria-checked='true'] {
		color: var(--on-glass);
	}
	.seg button:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: -2px;
		border-radius: var(--radius-pill);
	}
	.seg-thumb {
		position: absolute;
		top: 3px;
		bottom: 3px;
		left: 3px;
		width: calc((100% - 6px) / 3);
		border-radius: var(--radius-pill);
		background: var(--glass-hover);
		box-shadow: inset 0 0 0 1px var(--glass-line);
		transform: translateX(calc(var(--i) * 100%));
		transition: transform var(--move) var(--ease);
	}

	/* 侧栏：这节课的时间轴 + 标记。工具条隐去时它只变淡，不消失 */
	.rail {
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
	.idle .rail {
		opacity: 0.8;
	}
	.room {
		--rail-w: clamp(260px, 22vw, 340px);
	}
	/* 侧栏开关：右上角一个安静的图标钮；开着时跟侧栏一起往左让出侧栏宽（transform，不重排） */
	.rail-toggle {
		position: absolute;
		top: 31px; /* 和侧栏顶上「实时总结 / 没听懂」那条分段同一水平中线 */
		right: 14px;
		z-index: 6;
		width: 34px;
		height: 34px;
		display: grid;
		place-items: center;
		padding: 0;
		border: 0;
		border-radius: var(--radius-pill);
		background: transparent;
		color: var(--on-glass-2);
		cursor: pointer;
		transition:
			transform var(--move) var(--ease),
			opacity var(--move) var(--ease),
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease);
	}
	.with-rail .rail-toggle {
		transform: translateX(calc(var(--rail-w) * -1));
	}
	.rail-toggle .pane {
		opacity: 0;
		transition: opacity var(--fast) var(--ease);
	}
	.rail-toggle[aria-pressed='true'] .pane {
		opacity: 0.55;
	}
	.rail-toggle:hover {
		background: var(--glass-hover);
		color: var(--on-glass);
	}
	.rail-toggle:focus-visible {
		outline: 2px solid var(--on-glass-2);
		outline-offset: 2px;
	}
	.idle .rail-toggle {
		opacity: 0;
	}
	.rail {
		--rail-bg: oklch(from var(--glass-ground) calc(l + 0.015) c h);
		--cl-sum-ground: var(--rail-bg);
	}
	/* 侧栏下半：实时总结 / 没听懂 两页，同工具条那种滑块分段 */
	.tabs {
		position: relative;
		flex: none;
		display: grid;
		grid-template-columns: 1fr 1fr;
		margin-bottom: -12px;
		padding: 3px;
		border-radius: var(--radius-pill);
		box-shadow: inset 0 0 0 1px var(--glass-line);
	}
	.tabs .seg-thumb {
		width: calc((100% - 6px) / 2);
	}
	.tabs button {
		position: relative;
		z-index: 1;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 6px;
		height: 28px;
		padding: 0 10px;
		border: 0;
		background: none;
		color: var(--on-glass-2);
		font: 500 var(--fs-xs) / 1 var(--cl-font);
		cursor: pointer;
		transition: color var(--fast) var(--ease);
	}
	.tabs button[aria-selected='true'] {
		color: var(--on-glass);
	}
	.tabs button:hover {
		color: var(--on-glass);
	}
	.tabs button:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: -2px;
		border-radius: var(--radius-pill);
	}
	.tabs .n {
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

	/* 字幕已经在出、状态出了岔子：不清屏，只在字幕上方挂一条 */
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
	.banner.leave-banner .soft {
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
	.saved {
		flex: none;
		margin: -12px 0 0;
		font-size: var(--fs-xs);
		line-height: 1.6;
		font-weight: 600;
		color: var(--on-glass-2);
	}
	.empty {
		height: 100%;
		display: flex;
		flex-direction: column;
		justify-content: flex-end;
		gap: 10px;
		padding-bottom: 8px;
	}
	.big {
		margin: 0;
		font-size: var(--z);
		font-weight: 500;
		line-height: 1.35;
	}
	.small {
		margin: 0;
		max-width: 36em;
		font-size: calc(var(--z) * 0.58);
		line-height: 1.6;
		color: var(--on-glass-2);
	}
	.soft {
		align-self: flex-start;
		margin-top: 8px;
		height: 38px;
		padding: 0 16px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		background: var(--glass-hover);
		font-size: var(--fs-s);
		cursor: pointer;
	}
	@media (max-width: 860px) {
		.with-rail .stage {
			right: 0;
		}
		.with-rail .dock-wrap {
			transform: none;
		}
		.rail,
		.rail-row,
		.rail-toggle {
			display: none;
		}
	}
	/* 窄窗口（和课件并排时）：控制条铺满底部，计时和分隔线让位 */
	@media (max-width: 620px) {
		.dock-wrap {
			padding: 0 10px;
		}
		/* 控制条铺满了：胶囊挪到屏幕右上角（那里是淡出去的旧字幕，不挡最新一句）；浮层往下开 */
		.duty {
			position: fixed;
			top: max(12px, env(safe-area-inset-top));
			right: 12px;
			bottom: auto;
		}
		.duty .duty-panel {
			top: calc(100% + 10px);
			bottom: auto;
			left: auto;
			right: 0;
			transform-origin: 100% 0;
		}
		.room:has(.duty) .recap {
			padding-top: 48px;
		}
		.clock,
		.sep {
			display: none;
		}
		.seg button {
			padding: 0 9px;
		}
		.tool.wide {
			padding: 0 10px;
		}
		.end {
			padding: 0 16px;
		}
	}
	/* 375 宽的窄窗口：「下课」不能被挤出去 —— 动词先让位（「小窗」照样认得出），按钮再收紧一点 */
	@media (max-width: 440px) {
		.pip-verb,
		.meter .status {
			display: none; /* 状态字让位：电平条照样变色，出错时正文区那段大字已经说清楚了 */
		}
		.seg button {
			padding: 0 7px;
		}
		.tool.wide {
			padding: 0 8px;
		}
		.end {
			padding: 0 14px;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.more-panel,
		.duty-chip {
			animation: none;
		}
	}
</style>
