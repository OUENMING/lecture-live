<script lang="ts">
	import { mmss } from '#lib/time.ts';
	// 上课界面：整屏都是字幕。桌面版同款深色 + 白字，可切亮色。
	// 整个房间就是门面那扇窗放大来的（view-transition-name: stage）。
	// 工具条鼠标不动 2.5 秒就隐去，动一下 / 键盘聚焦就回来——屏幕留给字幕。
	// 默认开真课（麦克风 → Soniox → Python 核心 → 翻译 → 本机落盘，`lib/live/connect.ts`）；
	// `?demo=1` 播放示例回放；`?state=listening|nomic|reconnect` 只给设计稿预览空状态与出错状态。
	// 这一页只管接线（开课 / 离开回来 / 自动下课 / 下课）和布局；各块的状态与长相在 `lib/class/`。
	import { onMount, mount, unmount, tick } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import Stream from '#lib/ui/Stream.svelte';
	import PipCaptions from '#lib/ui/PipCaptions.svelte';
	import EndDialog from '#lib/ui/EndDialog.svelte';
	import Segmented from '#lib/ui/Segmented.svelte';
	import MicMenu from '#lib/ui/MicMenu.svelte';
	import LevelBars from '#lib/ui/LevelBars.svelte';
	import { demo, startDemo, type CapRow } from '#lib/demo/player.svelte.ts';
	import { connectLive, type EndReason, type LiveHandle } from '#lib/live/connect.ts';
	import { ApiError, api, type LiveSummary } from '#lib/api/index.ts';
	import { courseLabel, marksOf, saveMarks } from '#lib/env.ts';
	import { holdWakeLock, watchHidden, type WakeLockHandle } from '#lib/live/wake.ts';
	import { createAutoEnd, type AutoEnd } from '#lib/live/autoend.ts';
	import { createBackAsk } from '#lib/live/back-ask.ts';
	import { LEAVE_HINT, createLeaveHint } from '#lib/live/auto-pip.ts';
	import { pollEvery } from '#lib/summary/poll.ts';
	import Btn from '#lib/class/Btn.svelte';
	import ClassBanner from '#lib/class/ClassBanner.svelte';
	import DutyTray from '#lib/class/DutyTray.svelte';
	import MorePanel from '#lib/class/MorePanel.svelte';
	import Rail, { type RailTab } from '#lib/class/Rail.svelte';
	import RecapCard from '#lib/class/RecapCard.svelte';
	import { DutyDesk } from '#lib/class/duties.svelte.ts';
	import { PipWindow, pipSupported } from '#lib/class/pip.svelte.ts';
	import { CaptionPrefs, MODES } from '#lib/class/prefs.svelte.ts';
	import * as storage from '#lib/store/local.ts';
	import { Recap } from '#lib/class/recap.svelte.ts';
	import { SlideDrop } from '#lib/class/slides.svelte.ts';
	import { mergeMarks, priorMarks } from '#lib/class/marks.ts';
	import { locateRow } from '#lib/record/locate.ts';
	import type { SessionRef } from '#lib/record/ref.ts';
	import { classStatus, syncTrouble, type Phase } from '#lib/class/status.ts';
	import { TimedNote } from '#lib/class/timed-note.svelte.ts';
	import Orb from '#lib/companion/Orb.svelte';
	import { orbFace } from '#lib/companion/orb.ts';
	import Thread from '#lib/companion/Thread.svelte';
	import Composer from '#lib/companion/Composer.svelte';
	import { AskThread } from '#lib/companion/ask-thread.svelte.ts';
	import { askEnabled } from '#lib/ai/flag.ts';
	import type { SearchLine } from '#lib/ai/search.ts';
	import { MediaQuery } from 'svelte/reactivity';

	// 课名可以不填（Owen 2026-11-19）：空串照样开课，界面上显示「未命名的课」，下课在课后页起名
	// 字幕层次定稿版是默认（12-13 Owen 定，12-14 真课录音验过；docs/RESEARCH-caption-attention-20261213.md）。
	// 对照用：`?cap=classic` 回到旧的贴底版，`?cap=focus` 是 12-11 的焦点试验；`?bridge=0` 关掉草稿空档桥接；
	// `?demo=1&lag=900` 让示例回放照真课那样定稿译文晚到（0–5000 ms）
	const cap = $derived(page.url.searchParams.get('cap'));
	const capLayout = $derived(cap === 'classic' || cap === 'focus' ? cap : 'final');
	const capBridge = $derived(page.url.searchParams.get('bridge') !== '0');
	const courseRaw = $derived((page.url.searchParams.get('course') ?? '').trim());
	const course = $derived(courseLabel(courseRaw));
	const phase = $derived<Phase>(
		page.url.searchParams.get('demo') === '1' ? 'demo' : ((page.url.searchParams.get('state') as Phase) || 'live')
	);
	/** 有字幕流的两种（真课 / 示例回放）；其余是设计稿预览的空状态 */
	const streaming = $derived(phase === 'demo' || phase === 'live');

	// 真会话：开课前领 key 失败（码 / 额度 / 网络）落在 liveError，开课后的状态全读 session
	let live = $state<LiveHandle | null>(null);
	let liveError = $state('');
	let ending = $state(false);
	const track = () => live?.track.bind(live);
	const prefs = new CaptionPrefs(track);
	/** 一次性提示（已接回 / 麦克风断开）10 s 后自己收起 */
	const micNote = new TimedNote();
	/** 开不了小窗的浏览器回来时那一句（每节最多一次；和「还在上课吗」同一条横幅） */
	const leaveNote = new TimedNote();
	// ⭐ 2026-11-26：合盖 / 长时间切走回来后的确认弹窗 + 忘关网页的自动下课
	let backAsk = $state<{ awayS: number; leftS: number } | null>(null);
	let autoNote = $state('');
	let autoEnd: AutoEnd | null = null;
	let backAskTimer: ReturnType<typeof setTimeout> | null = null;
	/** 离开回来该不该问（帧节拍喂、visibilitychange 结账） */
	const backJudge = createBackAsk();
	const leaveHint = createLeaveHint();

	/** 现在用的麦克风（空 = 系统默认）：上次在「换麦克风」里选的那只记在 cl.mic，开课后换过去 */
	let micCur = $state('');
	async function pickMic(id: string): Promise<boolean> {
		const a = live?.audio;
		if (!a?.switchDevice) return false;
		const ok = await a.switchDevice(id);
		if (ok) {
			micNote.clear();
			micCur = id;
			storage.set('cl.mic', id); // 下节课开课时按它换回来（useSavedMic）
		}
		return ok;
	}
	async function useSavedMic(h: LiveHandle) {
		const want = storage.get('cl.mic') ?? '';
		// 拔掉了 / 换了电脑：换不成就留在系统默认，不提示（开课本身已经好了）
		if (want && h.audio.switchDevice && (await h.audio.switchDevice(want).catch(() => false))) micCur = want;
	}
	/**
	 * 说话人分离（2026-12-02 Owen：做成开关、默认关）。同一段嘈杂教室录音，开着多出 50 句老师没说的
	 * 「Okay / Yeah」（模型把底噪当第二个人）；安静时两者一样。记在 cl.diarize，下节课沿用。
	 */
	let diarize = $state(false);
	function toggleDiarize() {
		const on = !diarize;
		diarize = on;
		storage.set('cl.diarize', on ? '1' : '0');
		live?.setDiarize(on);
	}
	const slides = new SlideDrop({
		course: () => courseRaw,
		addTerms: () => (phase === 'live' && live ? (t) => live!.addTerms(t) : null)
	});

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
	const status = $derived(classStatus(phase, liveError, sess?.status));

	let elapsed = $state(0);
	/** 暂停累计（毫秒）与这次暂停的起点：计时数字扣掉暂停的那段 */
	let pausedMs = 0;
	let pausedAt: number | null = null;
	/** 暂停 / 继续按钮正在切换（收口要约 1–2 s）：防连点 */
	let pauseBusy = $state(false);
	const paused = $derived(phase === 'live' && !!sess?.paused);
	/**
	 * 暂停整条链路 / 续上（2026-12-11 Owen）。暂停 = 关麦克风 + 识别流收口结束（Soniox 按流时长计费，
	 * 挂着连接也收钱，所以真关）；继续 = 新开识别流、重开麦克风，字幕接着往下。字幕和笔记里不标暂停段（Owen 定）。
	 */
	async function togglePause() {
		const s = live?.session;
		if (!s || pauseBusy || ending) return;
		pauseBusy = true;
		try {
			if (s.paused) {
				await s.resume();
				// 麦克风没起来（留在暂停态、横幅提示）：计时继续停着
				if (s.paused) return;
				const segMs = pausedAt !== null ? performance.now() - pausedAt : 0;
				pausedMs += segMs;
				pausedAt = null;
				// 暂停那段没出字不算「太久没新内容」：续上时自动下课的计时从现在重新算
				autoEnd?.cancel();
				autoNote = autoNote.startsWith('今天的网页额度') ? autoNote : '';
				live?.track('resume', { paused_s: Math.round(segMs / 1000) });
			} else {
				pausedAt = performance.now();
				// 「还在上课吗」正弹着：它的 60 s 倒计时不挂帧，暂停后照走会把课收掉 —— 点暂停 = 人在
				if (backAsk) backAnswer(true);
				live?.track('pause', { at_s: classS() });
				await s.pause();
			}
		} finally {
			pauseBusy = false;
		}
	}
	// 同步状态是普通 getter（不是响应式）：跟着每秒的计时数字一起重读
	const syncView = $derived.by(() => {
		void elapsed;
		return live?.sync ?? null;
	});
	/** 下课确认弹窗开着（点「下课」先确认一下，见 EndDialog） */
	let endAsk = $state(false);
	/** 整节课上了多少秒：接回的课把之前那页也算上 */
	const classS = () => elapsed + (live?.t_base ?? 0);
	let idle = $state(false);
	let full = $state(false);
	/** 「更多」面板开着（麦克风 / 说话人 / 课件 / 字号 / 底色 / 全屏 / 侧栏） */
	let more = $state(false);
	const modeItems = MODES.map((m) => ({ value: m.id, label: m.label }));
	let following = $state(true);
	let stream = $state<ReturnType<typeof Stream>>();

	// ---- 标记（没听懂）----
	/** 标记过的句子存副本：播放器只留最近若干句，标记不能跟着滚掉 */
	let marks = $state<CapRow[]>([]);
	const markedIds = $derived(new Set(marks.map((m) => m.id)));
	/** 每句是开课后第几秒出来的（上课页自己的钟；进页面之前就有的句子记 0）。
	 *  有意不用 SvelteMap：只在渲染时顺带读，写它不该触发重画 */
	const arrived = new Map<number, number>();
	$effect.pre(() => {
		// 时刻按整节课算（接回的课加上之前那页），和刷新前那页读回来的句子同一把尺
		for (const r of src.rows) if (!arrived.has(r.id)) arrived.set(r.id, live ? r.t + live.t_base : elapsed);
	});
	const rowTime = (seq: number) => (arrived.has(seq) ? mmss(arrived.get(seq) ?? 0) : null);
	const rowOnScreen = (seq: number) => rows.some((r) => r.id === seq);
	/** 实时总结用服务端句号；本页行号 = 它 − seq_base（接回的课；原来没减，接回后章节时间 / 跳转都错位） */
	const seqBase = $derived(live?.seq_base ?? 0);
	const toRow = (seq: number) => seq - seqBase;
	const locate = (ref: SessionRef) => locateRow(ref, rows, seqBase);

	/** 接回后把刷新前那页的字幕和标记放回屏幕（读不到就算了：课后页照样有全部） */
	async function restorePrior(h: LiveHandle) {
		const base = h.seq_base;
		if (!base || !h.store) return;
		try {
			const lines = (await h.store.linesOf(h.session_id)).filter((l) => l.seq <= base).sort((a, b) => a.seq - b.seq);
			const back = lines.map((l): CapRow => ({ id: l.seq - base, en: l.en, zh: l.zh, t: l.t_s }));
			for (const r of back) arrived.set(r.id, r.t);
			const old = new Set(priorMarks(marksOf(h.session_id), base, new Set(back.map((r) => r.id))));
			const oldRows = back.filter((r) => old.has(r.id));
			if (oldRows.length) marks = [...oldRows, ...marks].sort((a, b) => a.id - b.id);
			prior = back;
		} catch {
			/* 本机读不出来：屏幕从接回那刻起，课后页仍有全部 */
		}
	}
	function toggleMark(row: CapRow) {
		marks = markedIds.has(row.id) ? marks.filter((m) => m.id !== row.id) : [...marks, row].sort((a, b) => a.id - b.id);
		if (live) {
			// 页内句号 ↔ 整节序号的换算规则在 lib/class/marks.ts
			const sid = live.session_id;
			saveMarks(sid, mergeMarks(marksOf(sid), live.seq_base, rowOnScreen, marks.map((m) => m.id)));
			live.marksChanged();
		}
	}
	function markLatest() {
		const last = rows.at(-1);
		if (last && !markedIds.has(last.id)) toggleMark(last);
	}
	function jump(id: number) {
		if (rowOnScreen(id)) stream?.jumpTo(id);
	}

	// ---- 实时总结：服务器（VPS runner）每 20 s 看一眼这节课、写一版章节；这里同节奏去读 ----
	// 要等同步开成、拿到服务端会话号才有得读；读失败不清掉旧的，只在底下说一句。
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
	// ---- 小球（团子）：一章讲完冒一行（lib/companion/Orb.svelte）；点它打开伴学面板 ----
	// 宽屏面板 = 侧栏（开关记在 prefs.rail）；窄屏 = 底部抽屉（只这一次打开，不记）。面板开着时小球收起，标题里的团子顶替它（一页只动一只）
	const wide = new MediaQuery('min-width: 861px');
	let drawer = $state(false);
	const panelOpen = $derived(wide.current ? prefs.rail : drawer);
	/** 控制条多宽：小球在它右边，冒出来的那行不许伸到控制条上 */
	let dockW = $state(0);
	let typing = $state(false);
	function openRail() {
		railTab = 'sum';
		if (!wide.current) drawer = true;
		else if (!prefs.rail) prefs.toggleRail();
	}

	// ---- 课上问（PLAN-ai-companion §4）：同课后页那套 AskThread，surface='class'。问答默认关（?ask=1 打开并记住，lib/ai/flag.ts）。
	// 服务端只看得到已上传的句子（10 句一批）→ 输入框上方写「参考到 mm:ss」，不假装全知道
	const askOn = $derived(askEnabled(page.url.searchParams));
	const thread = new AskThread({ surface: 'class', track: (type, data) => live?.track(type, data) });
	/** 面板第一次打开才读本机问答（IndexedDB）；之后跟着服务端会话号 */
	let threadOn = $state(false);
	$effect(() => {
		if (!threadOn || !askOn) return;
		void thread.use(serverId);
	});
	$effect(() => {
		if (panelOpen && askOn && !threadOn) {
			threadOn = true;
			live?.track('hub_open', { surface: 'class' });
		}
	});
	/** 问答里的句号是服务端序号；本页行号 = 它 − seq_base */
	const askLines = $derived<SearchLine[]>(rows.map((r) => ({ seq: r.id + seqBase, en: r.en, zh: r.zh, t_s: arrived.get(r.id) })));
	/** 服务器已收到的最后一句是开课后几分几秒。dev 的 `?demo=1&srv=` 截图模式把整段回放当成已上传 */
	const askUpTo = $derived.by(() => {
		const row = devSrv ? rows.at(-1)?.id : syncView?.acked ? toRow(syncView.acked) : undefined;
		return row === undefined ? null : rowTime(row);
	});
	let askDraft = $state('');
	let composer = $state<ReturnType<typeof Composer>>();
	const askJump = (seq: number) => {
		if (!wide.current) drawer = false;
		jump(toRow(seq));
	};

	function closePanel() {
		if (wide.current) {
			if (prefs.rail) prefs.toggleRail();
			return;
		}
		drawer = false;
		// 抽屉收起后焦点还给小球（它在抽屉开着时不在页面上）
		void tick().then(() => document.querySelector<HTMLElement>('.orb-slot .me button')?.focus());
	}
	/** 「刚刚更新 / 3 分钟前更新」—— 跟着每秒的计时一起重算 */
	const sumAge = $derived.by(() => {
		void elapsed;
		if (!sumAt) return '';
		const m = Math.floor((Date.now() - sumAt) / 60_000);
		return m < 1 ? '刚刚更新' : `${m} 分钟前更新`;
	});
	const trouble = $derived(syncTrouble(phase, live?.store?.persistent, syncView?.phase));

	const duties = new DutyDesk(
		() => serverId,
		() => summary?.duties ?? []
	);
	const recap = new Recap();
	$effect(() => {
		if (phase === 'live' || devSrv) recap.load(courseRaw);
	});

	/** 中文草稿用 Soniox 自带翻译（2026-12-09 Owen 定默认开）：`?sxzh=0` 关、`?sxzh=1` 开，记在本机 */
	function sonioxZhOn(): boolean {
		const q = page.url.searchParams.get('sxzh');
		if (q === '1' || q === '0') storage.set('cl.sxzh', q);
		return storage.get('cl.sxzh') !== '0';
	}

	const pip = new PipWindow({
		track,
		title: () => `ClassLive · ${course}`,
		onkey: onKey,
		onactive: userActive,
		render: (w) => {
			const app = mount(PipCaptions, {
				target: w.document.body,
				props: {
					player: shown,
					theme: () => prefs.theme,
					layout: capLayout === 'final' ? 'compact' : 'classic',
					// 小窗是学生真正盯着的那块：状态出岔子要在这里也看得见，字号 / 模式跟主页面走
					view: () => ({ status: status.text, ok: status.ok, scale: prefs.scale, mode: prefs.mode, marked: markedIds, note: pipNote() }),
					onmark: toggleMark,
					onmarkLatest: markLatest,
					onscale: (d: number) => prefs.setScale(prefs.scaleIdx + d),
					onback: () => {
						window.focus();
						w.close();
					}
				}
			});
			return () => unmount(app);
		}
	});

	const clock = $derived(mmss(classS()));

	let idleTimer: ReturnType<typeof setTimeout> | undefined;
	function wake() {
		idle = false;
		clearTimeout(idleTimer);
		idleTimer = setTimeout(() => {
			// 有东西聚焦在工具条里（键盘用户）、浮层开着、或状态不对（断线 / 没声音，要让人看见）就不藏
			if (more || duties.show || !status.ok || document.querySelector('.dock-in :focus-visible')) return;
			idle = true;
		}, 2500);
	}

	// ⭐ 2026-11-26 离开回来问「还在上课吗」，60 s 不答自动下课。
	// ⭐ 2026-11-30 改：只在**睡过（音频帧断档）或离开期间一个字没出**时才问（back-ask.ts 文件头）——
	// 切窗口看课件时字幕一直在出，不该打扰（boluo 第 1 节就这样在 32 min 被收掉）；
	// 60 s 只在页面**看得见**时计：弹窗开着又切走 → 暂停，回来重新给满 60 s。
	// 自动小窗没弹时分清「切标签」还是「切到别的程序」（2026-12-16 任务 D）：Chrome 自动小窗只在**切标签**时调，
	// 切到别的 App 盖住窗口那条（kAutoPictureInPictureOnWindowOccluded）默认关。切标签 blur 与 hidden 几乎同时；
	// 切 App 是先 blur、等系统算完遮挡才 hidden（或根本不 hidden）。只记数，不改行为。
	let blurAt = 0;
	let hiddenAt = 0;
	let blurGapMs: number | null = null;
	function onVisibility() {
		if (phase !== 'live' || !live || ending) return;
		if (document.visibilityState === 'hidden') {
			hiddenAt = Date.now();
			blurGapMs = blurAt ? hiddenAt - blurAt : null;
			backJudge.hidden();
			leaveHint.hidden();
			pip.hidden();
			if (backAskTimer) clearTimeout(backAskTimer);
			backAskTimer = null;
			return;
		}
		pip.shown();
		const hint = leaveHint.shown(pip.cap, pip.duringAway);
		// 自动小窗没弹：不提示（Owen 12-10、12-16 再定：用户想要会自己点），只记一笔（不带正文）
		if (hint === LEAVE_HINT.auto)
			live.track('pip_auto_miss', {
				ua: navigator.userAgent.slice(0, 200),
				away_s: hiddenAt ? Math.round((Date.now() - hiddenAt) / 1000) : null,
				blur_gap_ms: blurGapMs
			});
		else if (hint) leaveNote.show(hint, 15_000);
		if (backAsk) {
			armBackAsk();
			return;
		}
		const v = backJudge.shown();
		// 暂停着：帧本来就停了（会被当成「睡过」），人也是自己点的暂停 —— 不问「还在上课吗」
		if (live.session?.paused) return;
		const st = live.session?.status;
		if (v.ask && st !== 'error' && st !== 'ended') {
			backAsk = { awayS: v.awayS, leftS: 60 };
			armBackAsk();
		}
	}

	/** 开课成功后的接线：小窗、接回、换麦、自动下课 */
	function wire(h: LiveHandle): () => void {
		// 自动小窗的分母：每节记一次能力（Chrome 没真机测过、Edge 158 切走不调 = 已知问题，靠遥测跟踪：
		// 命中看 pip_open {auto:true}，没弹看 pip_auto_miss，按 env 的 UA 分浏览器）
		h.track('pip_cap', { cap: pip.arm() });
		if (h.resumed) {
			micNote.show('已接回刚才这节课，接着上。', 10_000);
			void restorePrior(h);
		}
		h.audio.onDeviceLost?.(() => {
			micNote.show('刚才的麦克风断开了，已换回系统默认麦克风', 10_000);
			micCur = '';
		});
		void useSavedMic(h);
		// ⭐ 2026-11-26：接线孤儿 autoend —— tick 挂音频帧节拍（仓库规矩：逻辑不靠 setInterval 推时钟；
		// 页签隐藏时 AudioWorklet 不受 timer 节流，判据又是墙钟差，tick 稀一点不影响正确性）
		autoEnd = createAutoEnd();
		return h.session.onFrame(() => {
			const text = h.session.rows.length + h.session.draftEn.length;
			backJudge.frame(text, !!pip.win);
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
				hidden: document.visibilityState === 'hidden' && !pip.win,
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
	}

	onMount(() => {
		prefs.load(innerWidth);
		if (phase === 'demo') {
			// 只给示例回放（设计稿对照）用：夹在 0–5 s，免得调试参数把行永久挂成 pending
			demo.lag = Math.min(5000, Math.max(0, Number(page.url.searchParams.get('lag')) || 0));
			startDemo(9);
		} else {
			demo.lag = 0;
			demo.pause();
		}
		let gone = false;
		let unFrame = () => {};
		// 上课期间别让屏幕睡（桌面版 power.py 的网页对应物；挡不住合盖）
		let screenLock: WakeLockHandle | null = null;
		let unHidden = () => {};
		if (phase === 'live') {
			screenLock = holdWakeLock();
			// 后台标签页：只记下来（A11 要量后台 5 分钟是否断流），不打扰
			unHidden = watchHidden((span) => {
				if (import.meta.env.DEV) console.info('[class] hidden', Math.round((span.shownAt - span.hiddenAt) / 1000), 's');
			});
			diarize = storage.get('cl.diarize') === '1';
			connectLive(courseRaw, { diarize, sonioxZh: sonioxZhOn() })
				.then((h) => {
					if (gone) {
						// 还没连上就离开了：一句都没上过，不排笔记（原来不带 note → 默认生成，2026-12-02 e2e 抓到）
						void h.end('leave');
						return;
					}
					live = h;
					unFrame = wire(h);
					// 只在 dev：给 scripts/e2e-live.mjs 读延迟（`__clLive.session.latency()`）
					if (import.meta.env.DEV) (globalThis as unknown as { __clLive?: LiveHandle }).__clLive = h;
					return h.session.start();
				})
				.catch((err) => {
					liveError = err instanceof ApiError ? err.message : `开课失败：${err instanceof Error ? err.message : String(err)}`;
				});
		}
		const t0 = performance.now();
		// 只是界面上的计时数字，不推任何逻辑时钟；暂停的那段不算（和识别、额度一样停）
		const id = setInterval(() => {
			const now = performance.now();
			const off = pausedMs + (pausedAt !== null ? now - pausedAt : 0);
			elapsed = Math.floor((now - t0 - off) / 1000);
		}, 1000);
		wake();
		return () => {
			clearInterval(id);
			clearTimeout(idleTimer);
			if (backAskTimer) clearTimeout(backAskTimer);
			unFrame();
			demo.pause();
			leaveNote.dispose();
			prefs.dispose();
			pip.dispose();
			gone = true;
			screenLock?.release();
			unHidden();
			// 离开上课页 = 下课（只收尾；笔记在课后页点了才生成，Owen 12-17 P2a）
			void live?.end('leave');
		};
	});

	function backAnswer(stay: boolean) {
		if (backAskTimer) clearTimeout(backAskTimer);
		backAskTimer = null;
		const ask = backAsk;
		backAsk = null;
		leaveNote.clear(); // 和「还在上课吗」合在一条里的那句一起收
		if (!ask) return;
		if (stay) autoEnd?.cancel(); // 人回来了：后台那条倒计时一并作废
		else void endClass(true, 'back-answer');
	}

	function userActive() {
		autoEnd?.cancel();
		autoNote = '';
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
		else if (e.key === '=' || e.key === '+') prefs.setScale(prefs.scaleIdx + 1);
		else if (e.key === '-') prefs.setScale(prefs.scaleIdx - 1);
		else if (e.key === 'm' || e.key === 'M') markLatest();
		else if (e.key === 's' || e.key === 'S') prefs.toggleRail();
		else if ((e.key === 'p' || e.key === 'P') && pipSupported) void pip.toggle();
		else if (e.key === 'Escape' && (more || duties.open)) more = duties.open = false;
		else if (e.key === 'Escape' && !following) stream?.follow();
		else return;
		e.preventDefault();
	}

	/** 小窗顶上那条：自动下课倒计时 / 额度提示 / 额度用完 —— 主页面横幅里会让人「错过就下课」的几条 */
	function pipNote(): string {
		if (autoNote) return autoNote.replace('动一下鼠标', '点一下小窗');
		const st = sess?.status;
		if ((st === 'reconnecting' || st === 'error') && quotaOut()) return '今天的网页额度用完了，识别已经停了';
		// 本机翻译的提示只挂在主页面，小窗里得说一声（下载要在看得见的页面里点，OCR 12-10）
		if (!mtNo && prefs.mode !== 'en' && sess?.mtState === 'offer') return '有几句云端没译出来，回主页面可开本机翻译';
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

	/** 弹窗的 60 s：只在看得见时计（切走就由 onVisibility 停掉） */
	function armBackAsk() {
		if (backAskTimer) clearTimeout(backAskTimer);
		backAskTimer = setTimeout(() => {
			if (backAsk) void endClass(true, 'back-timeout');
		}, 60_000);
	}

	/**
	 * 下课。`force=false`（点「下课」）→ 先弹卡确认；自动下课 / 离开回来答「下课了」不弹卡。
	 * 下课都不排笔记：课后页点「生成笔记」才生成（Owen 12-17 P2a）。
	 */
	async function endClass(force = false, reason: EndReason = 'user') {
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
			await h.end(reason).catch((e: unknown) => console.warn('下课收尾出错', e));
			// 下课不再自动下载（Owen 12-09）：字幕都在服务器和这台电脑上，课后页随时能下
			// from=class：课后页据此冒一次「下课了，要笔记就点生成笔记」（§3 第三个开口点）
			await goto(`/after?session=${encodeURIComponent(h.session_id)}&from=class`);
			return;
		}
		await goto('/');
	}
</script>

<svelte:head><title>{course} · ClassLive</title></svelte:head>

<svelte:document onvisibilitychange={onVisibility} onfullscreenchange={() => (full = !!document.fullscreenElement)} />
<svelte:window
	onkeydown={onKey}
	onblur={() => (blurAt = Date.now())}
	onfocus={() => (blurAt = 0)}
	onpointerdown={(e) => {
		userActive();
		// 「更多」/「一些事儿」开着时点外面就收起
		if ((more || duties.open) && !(e.target as HTMLElement | null)?.closest?.('.dock-in')) more = duties.open = false;
	}}
	ondragenter={slides.dragenter}
	ondragover={slides.dragover}
	ondragleave={slides.dragleave}
	ondrop={(e) => {
		if (slides.drop(e)) more = true;
	}}
	onbeforeunload={(e) => {
		// 上课中关标签页 / 刷新：浏览器弹一句确认。字幕已逐句存好，拦的是「不小心关掉、这节课就断了」
		// 点了顶上「网页有新版本 → 刷新」的不拦：那是有意的，刷新后会接回这节课（UpdateBar 置的标记）
		if (live && !ending && sess?.status !== 'ended' && !(globalThis as { __clReload?: boolean }).__clReload) e.preventDefault();
	}}
/>

<div
	class={['room', { idle, 'with-rail': prefs.rail && wide.current }]}
	data-cap={prefs.theme}
	style:--cap-scale={prefs.scale}
	style:--dock-w="{dockW}px"
	onpointermove={wake}
	onpointerdown={wake}
	onfocusin={(e) => {
		wake();
		typing = !!(e.target as HTMLElement | null)?.closest?.('input, textarea, [contenteditable]');
	}}
	onfocusout={() => (typing = false)}
	role="presentation"
>
	{#if slides.dragging}
		<!-- 课上把课件拖进来：整页一层薄罩 + 一句话，松手就读 -->
		<div class="slide-drop" aria-hidden="true"><p>松手读课件，挑出的术语这节就用上</p></div>
	{/if}
	<!-- 控制条在底部正中（开课胶囊原地变成它，view-transition-name: dock）：电平条 + 计时 | 字幕 | 小窗 | 更多 | 下课。
	     不常用的（麦克风、说话人、字号、底色、全屏、侧栏）收进「更多」，从控制条上方弹出 -->
	<div class="dock-wrap">
		<div class="dock-in">
			<DutyTray desk={duties} ontoggle={() => (more = false)} />
			{#if more}
				<MorePanel
					{course}
					{prefs}
					live={phase === 'live' && !!live}
					mic={micCur}
					onpickmic={pickMic}
					{diarize}
					ontogglediarize={toggleDiarize}
					{slides}
					{full}
					ontogglefull={toggleFull}
				/>
			{/if}

			<div class="bar dock" role="toolbar" aria-label="上课控制" bind:clientWidth={dockW}>
				<span class={['meter', { warn: !status.ok }]} title={status.text}>
					<LevelBars level={phase === 'live' && sess && !sess.paused ? sess.level : null} levels={phase === 'live' && sess && !sess.paused ? sess.levels : null} />
					{#if !status.ok}<span class="status">{status.text}</span>{/if}
					<span class="clock">{clock}</span>
					<span class="sr" role="status">{status.text}</span>
				</span>
				<span class="sep" aria-hidden="true"></span>
				<Segmented
					role="radiogroup"
					label="显示哪种字幕"
					items={modeItems}
					value={prefs.mode}
					onchange={(v) => prefs.setMode(v)}
				/>
				<span class="sep" aria-hidden="true"></span>
				{#if pipSupported}
					<Btn
						variant="tool"
						class="wide ico"
						onclick={() => void pip.toggle()}
						aria-pressed={!!pip.win}
						aria-label={pip.win ? '收回小窗' : '置顶小窗'}
						title={pip.win ? '收回小窗（P）' : '置顶小窗：切到别的窗口也看得到字幕（P）'}
					>
						<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="1.5" y="2.5" width="13" height="11" rx="2" /><rect class="fill" x="8" y="8" width="4.5" height="3.5" rx="0.8" /></svg>
					</Btn>
				{/if}
				<Btn
					variant="tool"
					class="wide ico"
					onclick={() => {
						more = !more;
						duties.open = false;
					}}
					aria-expanded={more}
					aria-controls="more-panel"
					aria-label="更多"
					title="更多：麦克风、说话人、课件、字号、底色"
				>
					<svg viewBox="0 0 16 16" aria-hidden="true"><circle class="fill" cx="3.5" cy="8" r="1.4" /><circle class="fill" cx="8" cy="8" r="1.4" /><circle class="fill" cx="12.5" cy="8" r="1.4" /></svg>
				</Btn>
				{#if phase === 'live'}
					<Btn
						variant="tool"
						class={['wide', 'ico', 'pause', { busy: pauseBusy }]}
						onclick={() => void togglePause()}
						disabled={!sess || pauseBusy || ending || (sess.status !== 'listening' && sess.status !== 'silent' && sess.status !== 'paused')}
						aria-pressed={paused}
						aria-label={pauseBusy ? (paused ? '正在暂停' : '正在继续') : paused ? '继续' : '暂停'}
						title={paused ? '继续上课：重新开麦克风，字幕接着往下' : '暂停：先关麦克风、停止识别，不计时不计费；再点继续'}
					>
						{#if paused}
							<svg viewBox="0 0 16 16" aria-hidden="true"><path class="fill" d="M5 3.6v8.8c0 .5.5.8.9.5l6.6-4.4a.6.6 0 0 0 0-1L5.9 3.1c-.4-.3-.9 0-.9.5Z" /></svg>
						{:else}
							<svg viewBox="0 0 16 16" aria-hidden="true"><rect class="fill" x="4.2" y="3" width="2.6" height="10" rx="1" /><rect class="fill" x="9.2" y="3" width="2.6" height="10" rx="1" /></svg>
						{/if}
					</Btn>
				{/if}
				<Btn variant="end" onclick={() => void endClass()}>
					{ending ? '正在收尾…' : '下课'}
				</Btn>
			</div>
		</div>
	</div>

	<!-- 下课确认：挂在 .stage 外面（.stage > * 的 margin / max-width 会把居中的弹窗顶到左上） -->
	{#if endAsk}
		<EndDialog classS={classS()} theme={prefs.theme} onend={() => void endClass(true, 'user')} oncancel={() => (endAsk = false)} />
	{/if}

	<main class="stage">
		{#if phase === 'live' && (liveError || (sess?.status === 'error' && rows.length === 0))}
			<div class="empty">
				<p class="big">{liveError ? '这节课没开成' : '这节课断了'}</p>
				<p class="small">{liveError || sess?.message}</p>
				<Btn variant="soft" onclick={() => goto('/')}>回开课页（可换通行码）</Btn>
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
				{:else if sess?.status === 'paused'}
					<p class="big">已暂停</p>
					<p class="small">点「继续」接着听。</p>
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
				{#if recap.visible}
					<section class="recap" aria-label="上节回顾"><RecapCard {recap} big /></section>
				{/if}
			</div>
		{:else if streaming}
			<ClassBanner
				{backAsk}
				onbackanswer={backAnswer}
				{autoNote}
				leaveNote={leaveNote.text}
				ondismissleave={() => leaveNote.clear()}
				pipFail={pip.fail.text}
				micNote={micNote.text}
				sess={phase === 'live' ? sess : null}
				{quotaOut}
				mtQuiet={mtNo || prefs.mode === 'en'}
				ondeclinemt={declineMt}
				onmtok={() => (mtNo = true)}
			/>
			<Stream
				bind:this={stream}
				bind:following
				{rows}
				draftEn={src.draftEn}
				draftZh={src.draftZh}
				mode={prefs.mode}
				marked={markedIds}
				onmark={toggleMark}
				reviewable
				announce={phase === 'live'}
				layout={capLayout}
				bridge={capBridge}
			/>
		{:else}
			<div class="empty">
				{#if phase === 'listening'}
					<p class="big">正在听，等老师开口…</p>
					<p class="small">说完一句稍等一下。</p>
					<!-- 设计稿预览（?state=listening&srv=…，只在 dev）：课前回顾长什么样 -->
					{#if recap.visible}
						<section class="recap" aria-label="上节回顾"><RecapCard {recap} big /></section>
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

	{#if streaming}
		<!-- 侧栏开关：右上角常驻（Owen 12-10：不要再进「更多」找）；开着时贴在侧栏左边，关着时贴屏幕右边 -->
		<button
			class="rail-toggle"
			type="button"
			aria-pressed={prefs.rail}
			aria-label={prefs.rail ? '收起侧栏' : '展开侧栏'}
			title={prefs.rail ? '收起侧栏（S）' : '展开侧栏：实时总结和没听懂（S）'}
			onclick={() => prefs.toggleRail()}
		>
			<svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">
				<rect x="2.75" y="3.75" width="14.5" height="12.5" rx="2.5" fill="none" stroke="currentColor" stroke-width="1.4" />
				<path d="M12.5 4v12" stroke="currentColor" stroke-width="1.4" />
				<rect class="pane" x="12.5" y="4.5" width="4" height="11" rx="1" fill="currentColor" />
			</svg>
		</button>
		{#if !panelOpen}
			<div class="orb-slot">
				<Orb
					chapters={sumLoaded ? chapters : null}
					mode={prefs.peek}
					busy={typing || more || duties.open || endAsk || !!backAsk || slides.dragging}
					status={sess?.status}
					track={(type, data) => live?.track(type, data)}
					onopen={openRail}
				/>
			</div>
		{:else}
			<Rail
				bind:tab={railTab}
				{recap}
				showRecap={recap.visible && (rows.length > 0 || !!src.draftEn)}
				{sumOn}
				{chapters}
				{sumError}
				{sumLoaded}
				{sumAge}
				{marks}
				markTime={(id) => mmss(arrived.get(id) ?? 0)}
				{rowTime}
				canJump={rowOnScreen}
				onjump={jump}
				{toRow}
				{locate}
				onunmark={toggleMark}
				syncTrouble={trouble}
				{pipSupported}
				face={thread.busy ? 'searching' : orbFace({ status: sess?.status, peeking: false, unread: false }).face}
				active={thread.busy}
				ask={askOn ? askPart : undefined}
				compose={askOn ? composePart : undefined}
				onclose={closePanel}
			/>
		{/if}
	{/if}
</div>

{#snippet askPart()}
	<Thread
		{thread}
		blocked={serverId ? null : '这节还没传上服务器（刚开课或网络不通），传上去就能问。'}
		lines={askLines}
		onjump={askJump}
		onexample={(q) => ((askDraft = q), composer?.focus())}
		track={(type, data) => live?.track(type, data)}
	/>
{/snippet}
{#snippet composePart()}
	<Composer
		bind:this={composer}
		bind:q={askDraft}
		{thread}
		canAsk={!!serverId}
		lines={askLines}
		onjump={askJump}
		track={(type, data) => live?.track(type, data)}
		upTo={askUpTo}
	/>
{/snippet}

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
		--dock-shadow: 0 12px 40px oklch(0 0 0 / 0.35);
		--rail-w: clamp(260px, 22vw, 340px);
		transition:
			background-color var(--move) var(--ease),
			color var(--move) var(--ease);
	}
	.room[data-cap='light'] {
		--dock-shadow: 0 10px 30px oklch(0.3 0.01 60 / 0.12);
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
	button {
		font-family: inherit;
		color: inherit;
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
	/* 隐去的是控制条本身；「一些事儿」有没处理的就留在原位、变淡（DutyTray） */
	.idle .dock {
		opacity: 0;
		transform: translateY(6px);
	}
	.idle .dock,
	.idle .dock :global(*) {
		pointer-events: none;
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

	/* 模式切换：三段，底下一块滑块跟着走（控件本身在 lib/ui/Segmented） */
	.bar :global(.seg) {
		--seg-line: var(--glass-line);
		--seg-thumb: var(--glass-hover);
		--seg-fg: var(--on-glass-2);
		--seg-fg-on: var(--on-glass);
		--seg-h: 34px;
		--seg-px: 14px;
		--seg-fs: var(--fs-s);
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
	/* 课前回顾：字幕出来前占舞台顶上（状态那行留在底部、第一句字幕出现的位置不变） */
	.recap {
		order: -1;
		margin-bottom: auto;
		max-width: 34em;
		padding-top: 4px;
		font-size: var(--fs-s);
		color: var(--on-glass);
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
	.rail-toggle svg {
		width: 16px;
		height: 16px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.4;
		stroke-linecap: round;
		stroke-linejoin: round;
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

	/* 小球：宽屏贴在控制条右边、和控制条同一条中线（那一带是字幕下沿的留白，不挡字）；冒出来的那行往左长，
	   最宽到控制条右缘（--dock-w 是量出来的控制条宽）。面板开着时小球不在（标题里的团子顶替） */
	.orb-slot {
		position: absolute;
		right: 20px;
		bottom: calc(clamp(16px, 3.2vh, 32px) + 6px);
		z-index: 3;
		--peek-max: min(320px, calc((100vw - var(--dock-w)) / 2 - 20px - 44px - 10px - 16px));
	}
	/* 窄一点（控制条右边放不下）：挪到左上角 —— 那里是淡出去的旧字幕，不挡最新一句（「一些事儿」胶囊同理在右上角）；那行往右长 */
	@media (max-width: 999px) {
		.orb-slot {
			top: max(10px, env(safe-area-inset-top));
			left: 12px;
			right: auto;
			bottom: auto;
			--peek-max: min(320px, calc(100vw - 12px - 36px - 10px - 64px));
		}
		.orb-slot :global(.orb) {
			--orb-size: 36px;
			flex-direction: row-reverse;
		}
	}
	/* 窄屏右上角有「一些事儿」胶囊时，那行别伸过去 */
	@media (max-width: 620px) {
		.room:has(:global(.duty)) .orb-slot {
			--peek-max: min(320px, calc(100vw - 12px - 36px - 10px - 150px));
		}
	}

	@media (max-width: 860px) {
		.with-rail .stage {
			right: 0;
		}
		.with-rail .dock-wrap {
			transform: none;
		}
		.rail-toggle {
			display: none;
		}
	}
	/* 控制条上的图标钮（小窗 / 更多 / 暂停）：方形 42，图标 20 px（描边 1.2 → 屏上约 1.5 px，和旁边 14 px 字的笔画一样粗） */
	.dock :global(.ico) {
		width: 42px;
		padding: 0;
	}
	.dock :global(.ico svg) {
		width: 20px;
		height: 20px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.2;
		stroke-linejoin: round;
	}
	.dock :global(.ico svg .fill) {
		fill: currentColor;
		stroke: none;
	}
	.dock :global(.ico.busy svg) {
		animation: dock-pulse 0.9s var(--ease) infinite alternate;
	}
	@keyframes dock-pulse {
		to {
			opacity: 0.35;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.dock :global(.ico.busy svg) {
			animation: none;
		}
	}
	/* 窄窗口（和课件并排时）：控制条铺满底部，计时和分隔线让位 */
	@media (max-width: 620px) {
		.dock-wrap {
			padding: 0 10px;
		}
		.room:has(:global(.duty)) .recap {
			padding-top: 48px;
		}
		.clock,
		.sep {
			display: none;
		}
		.bar :global(.seg) {
			--seg-px: 9px;
		}
	}
	/* 375 宽的窄窗口：「下课」不能被挤出去 —— 动词先让位（「小窗」照样认得出），按钮再收紧一点 */
	@media (max-width: 440px) {
		.meter .status {
			display: none; /* 状态字让位：电平条照样变色，出错时正文区那段大字已经说清楚了 */
		}
		.bar :global(.seg) {
			--seg-px: 7px;
		}
	}
</style>
