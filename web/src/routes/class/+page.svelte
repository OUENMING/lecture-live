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
	import { demo, startDemo, type CapRow } from '#lib/demo/player.svelte.ts';
	import { connectLive, type EndReason, type LiveHandle } from '#lib/live/connect.ts';
	import { ApiError } from '#lib/api/index.ts';
	import { marksOf, saveMarks } from '#lib/env.ts';
	import { holdWakeLock, watchHidden, type WakeDeps, type WakeLockHandle } from '#lib/live/wake.ts';
	import { createAutoEnd, type AutoEnd } from '#lib/live/autoend.ts';
	import { createBackAsk } from '#lib/live/back-ask.ts';
	import { downloadMarkdown } from '#lib/after/export.ts';
	import ChapterList from '#lib/ui/ChapterList.svelte';
	import { api, type LiveSummary } from '#lib/api/index.ts';
	import { pollEvery } from '#lib/summary/poll.ts';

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
	const STATUS_TEXT: Record<string, string> = {
		starting: '正在连接',
		listening: '在听',
		silent: '没听到声音',
		reconnecting: '重连中',
		ended: '已下课',
		error: '出错了'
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
		{ id: 'en', label: 'English' }
	];
	let mode = $state<Mode>('both');
	let rail = $state(true);
	/** 窄窗口（和课件并排时）工具条只留状态 / 小窗 / 下课，其余收进「更多」 */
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
					? '同步到服务器出错了：字幕已存本机，下课会自动下载一份'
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
			// 有东西聚焦在工具条里（键盘用户）就不藏
			if (!document.querySelector('.bar :focus-visible')) idle = true;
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
					if (backAskTimer) clearTimeout(backAskTimer);
					backAskTimer = null;
					return;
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
			connectLive(courseRaw, { diarize })
				.then((h) => {
					if (gone) {
						// 还没连上就离开了：一句都没上过，不排笔记（原来不带 note → 默认生成，2026-12-02 e2e 抓到）
						void h.end('leave', { note: false });
						return;
					}
					live = h;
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
	function setScale(i: number) {
		scaleIdx = Math.max(0, Math.min(SCALES.length - 1, i));
		persist('cl.capScale', String(scaleIdx));
	}
	function setMode(m: Mode) {
		mode = m;
		persist('cl.capMode', m);
	}
	function toggleRail() {
		rail = !rail;
		persist('cl.rail', rail ? '1' : '0');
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
		else if ((e.key === 'p' || e.key === 'P') && pipSupported) void togglePip();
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
			pipFail = host
				? '这个浏览器开不了小窗（字幕在这页照常出）。想用小窗请换 Chrome 或 Edge 打开'
				: '小窗这次没打开，再点一次试试（字幕在这页照常出）';
			live?.track('pip_fail', { err: msg.slice(0, 200), ua: navigator.userAgent.slice(0, 200) });
			clearTimeout(pipFailTimer);
			pipFailTimer = setTimeout(() => (pipFail = ''), 6000);
			console.warn('pip requestWindow failed', e);
			return;
		}
		live?.track('pip_open', {});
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
		});
	}

	/** 小窗顶上那条：自动下课倒计时 / 额度提示 / 额度用完 —— 主页面横幅里会让人「错过就下课」的几条 */
	function pipNote(): string {
		if (autoNote) return autoNote.replace('动一下鼠标', '点一下小窗');
		const st = sess?.status;
		if ((st === 'reconnecting' || st === 'error') && quotaOut()) return '今天的网页额度用完了，识别已经停了';
		return '';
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
			// OCR C：end 抛了（断网 / 写盘失败）也要接着下载 + 进课后页，别卡在「正在收尾…」
			await h.end(reason, { note: note ?? defaultNote(classS()) }).catch((e: unknown) => console.warn('下课收尾出错', e));
			// 下课自动下载一份 Markdown（Owen 2026-11-19）：本机和服务器之外，用户手里再有一份，换电脑、清浏览器都不怕
			let saved = false;
			try {
				if (h.store) {
					const lines = await h.store.linesOf(h.session_id);
					const meta = (await h.store.listSessions()).find((m) => m.session_id === h.session_id) ?? null;
					if (lines.length) {
						downloadMarkdown(meta, lines, markedIds);
						saved = true;
					}
				}
			} catch {
				/* 下载不成也照常进课后页，那里还有下载按钮 */
			}
			await goto(`/after?session=${encodeURIComponent(h.session_id)}${saved ? '&saved=1' : ''}`);
			return;
		}
		await goto('/');
	}
</script>

<svelte:head><title>{course} · ClassLive</title></svelte:head>
<svelte:window
	onkeydown={onKey}
	onpointerdown={userActive}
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
	<header class="bar" class:more-open={more}>
		<div class="state">
			<span class="dot" class:on={statusOk} class:warn={!statusOk}></span>
			<span class="status">{statusText}</span>
			<span class="course" title={course}>{course}</span>
			<span class="clock">{clock}</span>
		</div>

		<div class="tools" role="toolbar" aria-label="上课控制">
			<div
				class="seg opt"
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
			{#if phase === 'live' && live}
				<MicMenu onpick={pickMic} current={micCur} />
				<span class="tipped opt">
					<button
						class="tool"
						type="button"
						onclick={toggleDiarize}
						aria-pressed={diarize}
						aria-label="区分说话人"
						aria-describedby="diar-tip"
					>
						<svg viewBox="0 0 16 16" aria-hidden="true"
							><circle cx="5.5" cy="5.5" r="2.2" /><path d="M1.8 13.5a3.7 3.7 0 0 1 7.4 0" /><circle cx="11" cy="6" r="1.8" /><path
								d="M10.4 10.1a3.1 3.1 0 0 1 3.8 3.4"
							/></svg
						>
					</button>
					<span class="tip" id="diar-tip" role="tooltip">
						<b>区分说话人 · {diarize ? '开着' : '关着'}</b>
						<span>开了会在换人说话时标出 A / B。</span>
						<span>可能会随机生成一些词语，平时建议关闭，按需开启。</span>
						<span>点一下就切，识别会重连一下（约 1 秒）。</span>
					</span>
				</span>
			{/if}
			{#if pipSupported}
				<button class="tool wide" type="button" onclick={togglePip} aria-pressed={!!pipWin}>
					<svg viewBox="0 0 16 16" aria-hidden="true"
						><rect x="1.5" y="3" width="13" height="10" rx="2" /><rect x="8" y="8" width="5" height="3.5" rx="1" class="fill" /></svg
					>
					<span>{pipWin ? '收回小窗' : '置顶小窗'}</span>
				</button>
			{/if}
			<div class="group opt">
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
			</div>
			<button
				class="tool opt"
				type="button"
				onclick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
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
			<button class="tool opt" type="button" onclick={toggleFull} aria-pressed={full} aria-label={full ? '退出全屏' : '全屏'} title={full ? '退出全屏（F）' : '全屏（F）'}>
				{#if full}
					<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 2v4H2M10 2v4h4M6 14v-4H2M10 14v-4h4" /></svg>
				{:else}
					<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 6V2h4M14 6V2h-4M2 10v4h4M14 10v4h-4" /></svg>
				{/if}
			</button>
			<button class="tool opt rail-btn" type="button" onclick={toggleRail} aria-pressed={rail} aria-label={rail ? '收起侧栏' : '展开侧栏'} title={rail ? '收起侧栏' : '展开侧栏'}>
				<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="1.5" y="2.5" width="13" height="11" rx="2" /><path d="M10 2.5v11" /></svg>
			</button>
			<button class="tool more-btn" type="button" onclick={() => (more = !more)} aria-expanded={more} aria-label="更多设置" title="更多设置">
				<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="3.5" cy="8" r="0.6" /><circle cx="8" cy="8" r="0.6" /><circle cx="12.5" cy="8" r="0.6" /></svg>
			</button>
			<button class="end" type="button" onclick={() => void endClass()}>
				{ending ? '正在收尾…' : '下课'}
			</button>
		</div>
	</header>

	<!-- 下课问要不要笔记：挂在 .stage 外面（.stage > * 的 margin / max-width 会把居中的弹窗顶到左上） -->
	{#if endAsk}
		<EndDialog classS={classS()} {theme} onchoose={(note) => void endClass(true, 'user', note)} oncancel={() => (endAsk = false)} />
	{/if}

	<main class="stage">
		{#if phase === 'live' && (liveError || (sess?.status === 'error' && rows.length === 0))}
			<div class="empty">
				<p class="big">{liveError ? '这节课没开成' : '出错了'}</p>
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
			</div>
		{:else if phase === 'demo' || phase === 'live'}
			{#if backAsk}
				<!-- ⭐ 2026-11-26：离开 ≥90 s 回来先问一声(合盖大概率是下课了);60 s 不答自动下课 -->
				<div class="banner backask" role="alertdialog" aria-label="还在上课吗">
					<span>刚才离开了 {backAsk.awayS >= 60 ? `${Math.round(backAsk.awayS / 60)} 分钟` : `${backAsk.awayS} 秒`} —— 还在上课吗?</span>
					<span class="backask-buttons">
						<button class="soft" type="button" onclick={() => backAnswer(true)}>还在上,继续</button>
						<button class="end" type="button" onclick={() => backAnswer(false)}>下课了</button>
					</span>
				</div>
			{:else if autoNote}
				<p class="banner" role="status">{autoNote}</p>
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
		background:
			radial-gradient(120% 70% at 50% 115%, var(--room-glow), transparent 60%),
			var(--glass-ground);
		color: var(--on-glass);
		font-family: var(--cl-font);
		-webkit-font-smoothing: antialiased;
		--room-glow: oklch(0.28 0.012 60);
		/* 整屏字幕的基准字号随屏幕宽度走：1440 宽约 19px，2560 宽约 25px，再乘 A−/A+ 的倍数 */
		--cap-base: clamp(16px, 0.55vw + 11px, 26px);
		--z: calc(var(--cap-base) * var(--cap-scale));
		transition:
			background-color var(--move) var(--ease),
			color var(--move) var(--ease);
	}
	.room[data-cap='light'] {
		--room-glow: oklch(0.93 0.008 80);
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

	/* 工具条浮在字幕上方，不占字幕的高度 */
	.bar {
		position: absolute;
		inset: 0 0 auto;
		z-index: 1;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: 10px 16px;
		padding: 14px clamp(16px, 3vw, 32px) 28px;
		background: linear-gradient(to bottom, var(--glass-ground) 40%, transparent);
		transition:
			opacity var(--move) var(--ease),
			transform var(--move) var(--ease);
	}
	.idle .bar {
		opacity: 0;
		transform: translateY(-6px);
		pointer-events: none;
	}
	.state {
		display: flex;
		align-items: center;
		gap: 10px;
		min-width: 0;
		flex: 1 1 260px;
		font-size: var(--fs-s);
	}
	.dot {
		flex: none;
		width: 7px;
		height: 7px;
		border-radius: 50%;
		background: var(--on-glass-3);
	}
	.dot.on {
		background: var(--on-glass);
		animation: breathe 2.4s var(--ease) infinite;
	}
	.dot.warn {
		background: transparent;
		box-shadow: inset 0 0 0 1.5px var(--on-glass);
	}
	@keyframes breathe {
		50% {
			opacity: 0.4;
		}
	}
	.status {
		flex: none;
		color: var(--on-glass-2);
	}
	.course {
		min-width: 0;
		padding-left: 10px;
		border-left: 1px solid var(--glass-line);
		font-weight: 600;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.clock {
		flex: none;
		color: var(--on-glass-3);
		font-variant-numeric: tabular-nums;
	}

	.tools {
		display: flex;
		align-items: center;
		gap: 4px;
		flex: none;
		margin-left: auto;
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
		border-radius: var(--radius-s);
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
		padding: 0 12px;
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
	svg .fill {
		fill: currentColor;
		stroke: none;
	}
	.a {
		font: 600 var(--fs-m) / 1 var(--cl-font);
	}
	.a.sm {
		font-size: var(--fs-xs);
	}
	.end {
		margin-left: 8px;
		height: 34px;
		padding: 0 16px;
		border: 0;
		border-radius: var(--radius-s);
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
		transition: right var(--move) var(--ease);
		box-sizing: border-box;
		padding: clamp(72px, 10vh, 120px) clamp(20px, 7vw, 140px) clamp(28px, 9vh, 96px);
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
		margin-right: 6px;
		padding: 3px;
		border-radius: var(--radius-pill);
		box-shadow: inset 0 0 0 1px var(--glass-line);
	}
	.seg button {
		position: relative;
		z-index: 1;
		height: 28px;
		padding: 0 12px;
		border: 0;
		background: none;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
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
		padding: 76px 22px 22px;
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
		background: var(--glass-raise);
		box-shadow: inset 0 0 0 1px var(--glass-line);
		color: var(--on-glass);
		font-size: var(--fs-s);
		font-weight: 600;
		max-width: min(90vw, 640px);
	}
	/* 提醒不用颜色：空心圆点 + 字重 */
	.banner::before {
		content: '';
		flex: none;
		width: 7px;
		height: 7px;
		border-radius: 50%;
		box-shadow: inset 0 0 0 1.5px currentColor;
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
		border-radius: var(--radius-s);
		background: var(--glass-hover);
		font-size: var(--fs-s);
		cursor: pointer;
	}
	.more-btn {
		display: none;
	}
	/* 悬停 / 键盘聚焦时的说明卡（原生 title 要等一秒多、还写不下三行）：同工具条的毛玻璃 */
	.tipped {
		position: relative;
		display: inline-flex;
	}
	.tip {
		position: absolute;
		top: calc(100% + 10px);
		left: 50%;
		z-index: 30;
		width: max-content;
		max-width: 264px;
		padding: 10px 12px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-s);
		background: color-mix(in oklch, var(--glass-ground) 96%, transparent);
		-webkit-backdrop-filter: var(--glass-blur);
		backdrop-filter: var(--glass-blur);
		box-shadow: var(--glass-shadow);
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		line-height: 1.6;
		text-align: left;
		pointer-events: none;
		opacity: 0;
		visibility: hidden;
		transform: translate(-50%, -3px);
		transition:
			opacity var(--fast) var(--ease),
			transform var(--fast) var(--ease),
			visibility 0s linear var(--fast);
	}
	.tip b {
		display: block;
		margin-bottom: 4px;
		color: var(--on-glass);
		font-weight: 600;
	}
	.tip span {
		display: block;
	}
	.tipped:hover .tip,
	.tipped:has(:focus-visible) .tip {
		opacity: 1;
		visibility: visible;
		transform: translate(-50%, 0);
		transition-delay: 120ms, 120ms, 0s;
	}

	@media (max-width: 1100px) {
		.tool.wide span {
			display: none;
		}
	}
	@media (max-width: 860px) {
		.with-rail .stage {
			right: 0;
		}
		.rail,
		.rail-btn {
			display: none;
		}
		.seg button {
			padding: 0 9px;
		}
	}
	/* 窄窗口：一行放得下状态 / 小窗 / 下课；其余点「更多」才出来，出来时工具条换行 */
	@media (max-width: 720px) {
		.bar {
			padding-bottom: 18px;
		}
		.state {
			flex-basis: 0;
		}
		.course,
		.clock {
			display: none;
		}
		.opt {
			display: none;
		}
		.rail-btn {
			display: none !important;
		}
		.more-open .opt:not(.rail-btn) {
			display: flex;
		}
		.more-btn {
			display: inline-flex;
		}
		.more-open .tools {
			flex-wrap: wrap;
			justify-content: flex-end;
		}
		.stage {
			padding-top: 64px;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.dot.on {
			animation: none;
		}
		.tip {
			transition: none;
		}
	}
</style>
