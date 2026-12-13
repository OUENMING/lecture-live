<script lang="ts">
	// 字幕流（门面、上课页、小窗共用）：最新一句贴底，旧句往上走、逐级变淡。
	//
	// 顺滑：不给每一行做动画，只给整列做一次 FLIP。以「上一句定稿」为锚，量它离列底的距离；
	// 新句定稿 / 草稿换行让锚往上挪了 d，就先把整列瞬间下移 d、再用一个 transform 过渡滑回 0。只动 transform。
	// 顶上的旧行被删掉不会动锚，所以不会跳。
	//
	// 回看（上课页）：往上滚就停止跟随，旧句全部恢复不透明、可以点；底部出「回到最新」。
	// 滚回底部、点按钮或调 follow() 恢复跟随。门面和小窗不开回看（reviewable=false）。
	import { onMount, tick } from 'svelte';
	import type { CapRow } from '#lib/demo/player.svelte.ts';
	import Grow from './Grow.svelte';
	import { createDraftHold } from './draft-hold.ts';
	import { isBackchannel, isBackchannelDraft } from '#lib/translate/filler.ts';

	type Mode = 'both' | 'zh' | 'en';
	let {
		rows: allRows,
		draftEn: rawDraftEn = '',
		draftZh = '',
		mode = 'both',
		marked = new Set<number>(),
		onmark,
		reviewable = false,
		announce = false,
		focus = false,
		final = false,
		bridge = true,
		following = $bindable(true)
	}: {
		rows: CapRow[];
		draftEn?: string;
		draftZh?: string;
		mode?: Mode;
		marked?: ReadonlySet<number>;
		onmark?: (row: CapRow) => void;
		reviewable?: boolean;
		/** 读屏：把最新一句定稿念出来（上课页开，门面 / 小窗不开） */
		announce?: boolean;
		/**
		 * 焦点跟着正在说的那句（2026-12-11 试验，上课页 `?cap=focus`）：草稿 / 还在译的那句不再是灰的，
		 * 只比定稿暗一点点；它一出现，上一句立刻退一档。最新一句原地换字（草稿 → 定稿只淡变了的词），不整句重排。
		 * 原来的问题：最亮的是刚定稿的上一句，眼睛被它吸住，新的一句定稿往上一推焦点就跳（Owen 12-11）。
		 */
		focus?: boolean;
		/**
		 * 字幕层次定稿版（2026-12-13 Owen 定，上课页 `?cap=final`；含 focus 的全部行为）：
		 * 当前句停在视口约 0.8 高（不再贴底）、比历史句大一档；退场的句子同一拍缩到 0.8、暗到 0.5（只动 transform / opacity）；
		 * 当前句中文预留 2 行、往下长，中文第一行每句同一个位置；长句吃完底部留白才把整列往上推，不截断。
		 * 草稿行 → 上一句 → 定稿行接手时逐格 FLIP（glideTail），当前句英文折行时原地按住，都不跳。
		 * 依据与量数：docs/RESEARCH-caption-attention-20261213.md §6–§9，原型 ~/classlive-proto/caption-final-20261213/。
		 */
		final?: boolean;
		/** 草稿清空到定稿到之间的空档不收草稿行（见 draft-hold.ts）；只给对照页关（`?bridge=0`） */
		bridge?: boolean;
		following?: boolean;
	} = $props();

	// 整句只是附和词（"Mm-hm." / "Yeah." / "Okay?"）不上屏：Soniox 会在句间停顿里自己补，老师没说
	// （2026-12-02，见 lib/translate/filler.ts `isBackchannel`）。只管显示，记录 / 下载 / 笔记照留。
	const rows = $derived(allRows.filter((r) => !isBackchannel(r.en)));
	const liveEn = $derived(isBackchannelDraft(rawDraftEn) ? '' : rawDraftEn);
	// 草稿一空就收 → 整列掉一行、0.3 s 后定稿来了再滑上去，每句一次上下弹（2026-12-11 Owen「太跳跃」）。
	// 空档里把上一版定住，定稿一到就让位（同一格原地换成定稿行）。
	const bridgeHold = createDraftHold();
	/** 最新定稿行接手时屏上原来的字（上一句或最后一版草稿）：定稿行从它长过来（Grow from），不整句换 */
	let handoff = $state.raw({ en: '', zh: '' });
	let heldEn = $state('');
	let heldZh = $state('');
	/** 上一句：草稿先走了、定稿还在路上（见 draft-hold.ts）—— 留在草稿行上面，定稿到了原地换掉 */
	let orphan = $state.raw<{ en: string; zh: string } | null>(null);
	let draftSeq = $state(0);
	// 这两个在草稿状态机第一次跑（初始化时就跑）之前就得有：它会叫 remember()
	let mounted = false;
	let before: Seen[] | null = null;
	let beforeAt = 0;
	let bridgeTimer: ReturnType<typeof setTimeout> | undefined;
	$effect.pre(() => {
		// 对照页 ?bridge=0：状态机不跑，草稿行不按 seq 重挂 —— 回到旧行为
		if (!bridge) {
			heldEn = heldZh = '';
			orphan = null;
			return;
		}
		const en = liveEn;
		const zh = draftZh;
		const n = rows.at(-1)?.id;
		const lastEn = rows.at(-1)?.en ?? '';
		const run = (e: string, z: string, count: number | undefined) => {
			const r = bridgeHold.step(e, z, count, performance.now(), lastEn);
			// 草稿状态机到点（计时器）自己换行时不经过下面那个 $effect.pre：在这里先记下屏上的样子
			remember();
			heldEn = r.en;
			heldZh = r.zh;
			orphan = r.prev;
			draftSeq = r.seq;
			handoff = r.handoff;
			clearTimeout(bridgeTimer);
			if (r.wake !== null) bridgeTimer = setTimeout(() => run(e, z, count), r.wake - performance.now());
		};
		run(en, zh, n);
		return () => clearTimeout(bridgeTimer);
	});
	/** 定稿版带着焦点模式的全部行为（草稿不变灰、最新一句原地换字） */
	const fx = $derived(focus || final);
	const draftEn = $derived(bridge ? heldEn : liveEn);
	const prevLine = $derived(bridge ? orphan : null);
	const shownDraftZh = $derived(bridge ? heldZh : draftZh);

	// 读屏只念最新定稿；Tab 只停一句（最新那句），上下方向键在句子之间走，不用按几百次 Tab 才到侧栏
	const latest = $derived(rows.at(-1));
	function rowKey(e: KeyboardEvent, row: CapRow) {
		if (e.key === 'Enter' || e.key === ' ') {
			e.preventDefault();
			onmark?.(row);
			return;
		}
		if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
		const el = e.currentTarget as HTMLElement;
		const next = (e.key === 'ArrowUp' ? el.previousElementSibling : el.nextElementSibling) as HTMLElement | null;
		if (!next?.dataset.id) return;
		e.preventDefault();
		review();
		next.focus();
	}

	let vp: HTMLDivElement;
	let col: HTMLDivElement;
	let track: HTMLDivElement;
	const DUR = 420;

	/**
	 * 上一句译完才让位（桌面 `caption_flow` ② 的同一条，HOLD_MAX_S=2.5）：刚封口、定稿译文还在来的那句
	 * 留在最底下那格原地升级；下一句的草稿先不上屏。不挡的话每句都「译到一半就被顶上去」，
	 * 眼睛一边看下一句、一边被上面还在改字的那句拽回去（2026-11-20 Owen：焦点反复跳、上一句仍在改）。
	 */
	const HOLD_MS = 2500;
	/**
	 * 亮度档封顶（2026-11-30 长课卡顿）：第 3 档起已经落到 --age-floor（1 − 3×0.22 < 0.5），再往上数也是同一个亮度。
	 * 不封顶的话每来一句 / 草稿行一出一收，**每一行**的 --age 都变 → 整列重算样式，2000 行时 4× 降频下每句卡 ~280 ms。
	 */
	const AGE_MAX = 3;
	/**
	 * 只渲染最后 WINDOW 行（2026-12-02）：12-01 一节课刷到 2947 行，整列都在 DOM 里，每来一句都要
	 * 量整列（ResizeObserver / offsetTop），后段每分钟 30–48 个 200–600 ms 的长任务，连带 Soniox 续接帧发晚。
	 * 业界长聊天列表的通行做法：贴底只挂最近一段，往上翻到顶再一段段补（补的时候按高度差把滚动位置补回去）。
	 * 回到跟随就收回到 WINDOW。
	 */
	const WINDOW = 200;
	const STEP = 200;
	/** 回看时挂多少行；跟随时一律 WINDOW（进回看那一下重置，见 `review()`） */
	let limit = $state(WINDOW);
	const from = $derived(Math.max(0, rows.length - (following ? WINDOW : limit)));
	const shown = $derived(from > 0 ? rows.slice(from) : rows);
	/** 从跟随进入回看：窗口从 WINDOW 起算 */
	function review() {
		if (following) limit = WINDOW;
		following = false;
	}
	// 「还在挡」同步算出来（2026-12-11）：原来在 $effect 里置位，比 DOM 更新晚一步 —— 新定稿行先按
	// 「下一句草稿在」排一帧（--age=1，0.7），再亮回 1，最新一句定稿那一下一暗一亮。现在只有「到点放行」走计时器。
	let releasedId = $state<number | null>(null);
	let holdSeen = -1;
	let holdTimer: ReturnType<typeof setTimeout> | undefined;
	$effect(() => {
		const l = rows.at(-1);
		if (!l?.pending || l.id === holdSeen) return;
		holdSeen = l.id;
		clearTimeout(holdTimer);
		holdTimer = setTimeout(() => (releasedId = l.id), HOLD_MS);
	});
	const holding = $derived(!!latest?.pending && latest.id !== releasedId);
	/** 草稿行在不在：没英文（只剩上一句的中文）/ 上一句还没译完 → 不占行，最新那句贴底 */
	// 焦点模式不挡：焦点本来就在正在说的那句，挡了它会「正说着的那行先没了、上一句译完再冒出来」（12-11 逐帧看到）
	const showDraft = $derived(!!draftEn && (fx || !holding));

	/** 跳到某一句（侧栏里点标记 / 时间轴用） */
	export async function jumpTo(id: number) {
		const idx = rows.findIndex((r) => r.id === id);
		// 跳转途中（补行 + 平滑滚）别被「人在底部 → 恢复跟随」抢回去
		pinUntil = performance.now() + 1200;
		if (idx >= 0 && idx < from) {
			following = false;
			limit = rows.length - idx + 20; // 把要跳的那句挂进来（多带 20 句上文）
			await tick();
		}
		const el = col.querySelector<HTMLElement>(`[data-id="${id}"]`);
		if (!el) return;
		review();
		el.scrollIntoView({ block: 'center', behavior: winOf().matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
		el.classList.remove('flash');
		void el.offsetWidth;
		el.classList.add('flash');
	}
	export function follow() {
		following = true;
		vp.scrollTop = vp.scrollHeight;
	}

	/**
	 * 这列字幕所在的窗口。⚠️ 置顶小窗（Document PiP）是另一个 document：ResizeObserver / matchMedia /
	 * getComputedStyle 必须用**小窗自己的** window 造 —— 用主页面的 ResizeObserver 观察小窗里的元素，
	 * 回调只在主页面渲染时才派发；主页面在后台（学生正盯着小窗）时就不派发，字幕不跟到底、卡住，
	 * 等主页面偶尔渲染一次才一下跳到最新（2026-11-20 Owen 实测「卡 7–8 秒再跳」）。
	 */
	function winOf(): Window & typeof globalThis {
		return (vp?.ownerDocument?.defaultView ?? window) as Window & typeof globalThis;
	}

	let probe: HTMLDivElement | undefined = $state();
	/** 定稿版：当前句预留槽的中心停在视口这个高度（0 = 顶，1 = 底；Owen 12-13 在原型里试了 0.65–0.85，定 0.8） */
	const REST = 0.8;
	let padB = 0;
	/**
	 * 定稿版的底部留白：让当前句停在 REST。当前句长过预留槽 → 多出来的往下长、吃留白（当前句第一行不动），
	 * 留白吃完（最少 8 px）才轮到整列上推。返回留白变了多少（并进 FLIP 的位移，不然整列会瞬移）。
	 */
	function restPad(): number {
		if (!final || !probe) {
			const was = padB;
			if (was) col.style.paddingBottom = '';
			padB = 0;
			return -was;
		}
		const cur = track.lastElementChild as HTMLElement | null;
		const slot = probe.offsetHeight;
		// 只有「眼睛看的那行」（中文；只英时英文）超出预留才往下长、吃留白：那一行的第一行字因此不动。
		// 英文折行不吃留白 —— 它往上长、推走上面的句子，当前句由 reflow 原地按住（pinEl）
		const grow = (el: HTMLElement) => lineOf(el)?.offsetHeight ?? 0;
		const over = cur && cur !== probe ? Math.max(0, grow(cur) - grow(probe)) : 0;
		const next = Math.round(Math.max(8, vp.clientHeight * (1 - REST) - slot / 2 - over));
		const delta = next - padB;
		if (delta) col.style.paddingBottom = `${next}px`;
		padB = next;
		return delta;
	}

	let anchor: HTMLElement | null = null;
	let anchorDist = 0;
	const dist = (el: HTMLElement) => track.offsetHeight - el.offsetTop;
	function pickAnchor() {
		const rowsEls = track.querySelectorAll<HTMLElement>('.row[data-id]');
		anchor = rowsEls[rowsEls.length - 1] ?? null;
		anchorDist = anchor ? dist(anchor) : 0;
	}
	/**
	 * 量锚、贴底、FLIP。两处调：DOM 一更新就同步调一次（下面的 $effect，和这一帧的绘制同拍），
	 * ResizeObserver 再兜字号 / 窗口变了这类不经过字幕数据的变化。量过一次锚就归位，第二次调 d = 0、什么都不做。
	 * 原来只靠 ResizeObserver（2026-12-11 逐帧量）：草稿行一收一加同一帧、列高不变时它根本不派发，整列硬跳 100+ px。
	 */
	function reflow() {
		if (!mounted) return;
		if (!following) {
			before = null;
			pickAnchor();
			return;
		}
		const win = winOf();
		// 底部留白变了，整列跟着上 / 下挪同样的量：和锚的位移一起滑，不瞬移
		const d = (anchor && anchor.isConnected ? dist(anchor) - anchorDist : 0) + restPad();
		vp.scrollTop = vp.scrollHeight;
		pickAnchor();
		const snap = before && performance.now() - beforeAt < 8 ? before : null;
		before = null;
		if (win.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
		if (d) {
			// 还在滑的话，从此刻的位置接着滑，不会顿一下
			const now = new win.DOMMatrixReadOnly(win.getComputedStyle(track).transform).m42;
			track.style.transition = 'none';
			track.style.transform = `translate3d(0, ${now + d}px, 0)`;
		}
		const tail = snap ? glideTail(snap) : [];
		if (final) {
			const cur = track.lastElementChild as HTMLElement;
			const drift = cur === pinEl ? layoutY(cur) - pinY : Infinity;
			// 当前句自己没挪（offsetTop 是整数，差 1 px 以内算没挪），只是上面的句子被它的英文折行 / 留白变化推走了：
			// 整列反转了 d，它反着抵掉，整列滑的时候它不动
			if (d && cur !== probe && !tail.includes(cur) && Math.abs(drift) < 2) {
				const cs = win.getComputedStyle(cur).transform;
				cur.style.transition = 'none';
				cur.style.transform = `translateY(${-d - drift}px) ${cs === 'none' ? '' : cs}`;
				tail.push(cur);
			}
			pinEl = cur;
			pinY = layoutY(cur);
		}
		if (!d && !tail.length) return;
		void track.offsetHeight;
		if (d) {
			track.style.transition = `transform ${DUR}ms var(--ease)`;
			track.style.transform = 'translate3d(0, 0, 0)';
		}
		for (const el of tail) {
			el.style.transition = `transform ${DUR}ms var(--ease), opacity ${DUR}ms var(--ease)`;
			el.style.transform = '';
			el.style.opacity = '';
			// 滑完把 inline 过渡也撤掉，之后照 CSS 走（回看、退场缩小各有各的过渡）
			el.addEventListener('transitionend', () => !el.style.transform && (el.style.transition = ''), { once: true });
		}
	}

	/**
	 * 定稿版：最底几格逐格 FLIP（整列 FLIP 只认一个锚，管不到这几种「同一句换了个元素 / 自己长高」）——
	 * 草稿行 → 「上一句」行 → 定稿行是三个不同的元素，大小、位置各按各的 CSS 来，原来接手那一帧直接跳过去
	 * （12-13 逐帧量：桌面 40 s 里 12 次缩放一帧跳完、最大一帧 136 px）；当前句英文折行往上长，整列滑、它也被带着下沉一下。
	 * 做法：DOM 更新前记下最底几格「眼睛看的那行字」的屏上位置、缩放、透明度（$effect.pre → before）；
	 * 更新后（整列已反转好）同一个元素、或接手它的新元素（英文开头对得上）先摆回原样，再和整列同拍滑到 CSS 的位置。
	 */
	type Seen = { el: HTMLElement; en: string; top: number; s: number; op: number };
	/**
	 * 接手的是不是同一句：字母数字的公共前缀长度，够 12 个（短的看全长）才算，不够返回 0。
	 * 6 个不够 —— "What are the inputs?" / "What are the outputs?" 会认成一句；
	 * 有好几个候选时取最长的那个 —— 新草稿刚冒出个 "So"，上一句是 "So those are…"，两个都「对得上」
	 */
	function sameLine(a: string, b: string): number {
		const k = (t: string) => t.toLowerCase().replace(/[^a-z0-9]/g, '');
		const x = k(a);
		const y = k(b);
		let i = 0;
		while (i < x.length && i < y.length && x[i] === y[i]) i++;
		return i > 0 && i >= Math.min(12, x.length, y.length) ? i : 0;
	}
	const TAIL = 4;
	/**
	 * 一拍里可能先后被叫好几次（状态机写状态会让 $effect.pre 再跑），那时 DOM 可能已经换了一半 —— 同一拍只留第一份。
	 * 「同一拍」按时间认（8 ms 内）：状态机到点空跑一次、什么都没变时，这份没人用，不能留到下次真变的时候
	 */
	function remember() {
		if (!final || !mounted || !following) return;
		const now = performance.now();
		if (before && now - beforeAt < 8) return;
		before = look();
		beforeAt = now;
	}
	/** 当前句「眼睛看的那行」在视口里的排版位置（不算任何 transform）；上一次 reflow 时记下的值 */
	let pinEl: HTMLElement | null = null;
	let pinY = 0;
	function layoutY(el: HTMLElement): number {
		return track.offsetTop + el.offsetTop + (lineOf(el)?.offsetTop ?? 0) - vp.scrollTop;
	}
	const lineOf = (el: HTMLElement) => el.querySelector<HTMLElement>(mode === 'en' ? '.en' : '.zh');
	function tailEls(): HTMLElement[] {
		const out: HTMLElement[] = [];
		for (let el = track.lastElementChild as HTMLElement | null; el && el !== probe && out.length < TAIL; el = el.previousElementSibling as HTMLElement | null)
			out.push(el);
		return out;
	}
	function look(): Seen[] {
		const win = winOf();
		return tailEls().flatMap((el) => {
			const line = lineOf(el);
			if (!line) return [];
			const cs = win.getComputedStyle(el);
			const s = cs.transform === 'none' ? 1 : new win.DOMMatrixReadOnly(cs.transform).a;
			return [{ el, en: el.querySelector('.en')?.textContent ?? '', top: line.getBoundingClientRect().top, s, op: +cs.opacity }];
		});
	}
	/**
	 * 把最底几格摆回 seen 里的样子（inline transform / opacity，过渡关着）；返回摆过的元素，由 reflow 和整列一起放。
	 * 按字认人，不按元素：定稿行 / 「上一句」行常常先插到草稿行上面、草稿行过一两帧才换成下一句（同一个 seq）——
	 * 这时两格都是这句话，字跟着新来的那格走。所以先给新来的非草稿行认，再认原来的元素（字变了也认：
	 * 草稿行换成下一句时从原来的位置滑到停靠点，不跳），最后认新草稿行
	 */
	function glideTail(seen: Seen[]): HTMLElement[] {
		const enOf = (el: HTMLElement) => el.querySelector('.en')?.textContent ?? '';
		const els = tailEls();
		const pair = new Map<HTMLElement, Seen>();
		const free = new Set(seen);
		const old = new Set(seen.map((x) => x.el));
		const claim = (el: HTMLElement, ok: (x: Seen) => boolean, text = true) => {
			if (pair.has(el)) return;
			let best: Seen | null = null;
			let score = 0;
			for (const x of free) {
				const n = !ok(x) ? 0 : text ? sameLine(x.en, enOf(el)) : 1;
				if (n > score) (best = x), (score = n);
			}
			if (best) (pair.set(el, best), free.delete(best));
		};
		for (const el of els) if (!el.classList.contains('draft') && !old.has(el)) claim(el, () => true);
		for (const el of els) claim(el, (x) => x.el === el, false);
		for (const el of els) if (!old.has(el)) claim(el, () => true);
		const moved: HTMLElement[] = [];
		for (const [el, p] of pair) {
			const line = lineOf(el);
			if (!line) continue;
			const same = p.el === el;
			if (same && Math.abs(line.getBoundingClientRect().top - p.top) < 0.5) continue;
			// 缩放原点在左下：底边不随缩放动。按 p 的缩放摆，这行字的上沿落回 p.top
			const bottom = el.getBoundingClientRect().bottom;
			const below = el.offsetHeight - line.offsetTop;
			el.style.transition = 'none';
			el.style.transform = `translateY(${p.top - bottom + below * p.s}px) scale(${p.s})`;
			if (!same) el.style.opacity = String(p.op);
			moved.push(el);
		}
		return moved;
	}

	/** 屏上字幕的依赖：变了就要重排一次 */
	function watch() {
		void shown;
		void rows.at(-1)?.zh;
		void draftEn;
		void shownDraftZh;
		void showDraft;
		// 上一句到点被收掉时别的依赖都不变：不跟它，收行那一下整列会硬跳
		void prevLine;
		// 定稿版的预留槽跟着显示模式变（restPad 要重算）；默认路径不跟，切模式照旧只靠 ResizeObserver
		if (final) void mode;
	}
	// 定稿版：DOM 更新前记下最底几格的样子（glideTail 用）
	$effect.pre(() => {
		watch();
		remember();
	});
	// 每次字幕变了都在 DOM 更新后同步走一遍（也是贴底兜底：小窗 / 后台 ResizeObserver 不派发时照样成立）
	$effect(() => {
		watch();
		if (vp) reflow();
	});

	onMount(() => {
		const win = winOf();
		mounted = true;
		pickAnchor();
		vp.scrollTop = vp.scrollHeight;

		const ro = new win.ResizeObserver(() => reflow());
		ro.observe(track);
		return () => {
			ro.disconnect();
			clearTimeout(holdTimer);
		};
	});

	// 只有用户往上的意图才停止跟随；滚到底自动恢复
	function onwheel(e: WheelEvent) {
		if (reviewable && e.deltaY < 0 && vp.scrollHeight > vp.clientHeight) review();
	}
	let touchY = 0;
	function ontouchstart(e: TouchEvent) {
		touchY = e.touches[0].clientY;
	}
	function ontouchmove(e: TouchEvent) {
		if (reviewable && e.touches[0].clientY - touchY > 8) review();
	}
	let growing = false;
	let pinUntil = 0;
	async function onscroll() {
		if (!following && performance.now() > pinUntil && vp.scrollHeight - vp.scrollTop - vp.clientHeight < 4) following = true;
		// 回看翻到顶附近：往上补一段。按「原来最上面那行」的屏幕位置补回去 ——
		// 不按 scrollHeight 差：Chrome 自带 scroll anchoring 已经补过一次，再加就翻倍、直接甩到底（2026-12-02 量具抓到）
		if (!following && !growing && from > 0 && vp.scrollTop < 200) {
			growing = true;
			const el = track.querySelector<HTMLElement>('.row[data-id]');
			const before = el?.getBoundingClientRect().top ?? 0;
			limit += STEP;
			await tick();
			if (el?.isConnected) vp.scrollTop += el.getBoundingClientRect().top - before;
			growing = false;
		}
	}
</script>

<div class="wrap" data-mode={mode} class:reviewing={!following} class:focus={fx} class:final style:--slide={final ? `${DUR}ms` : undefined}>
	<div
		class="viewport"
		role="log"
		aria-live="off"
		aria-label="字幕"
		class:locked={!reviewable}
		bind:this={vp}
		{onwheel}
		{ontouchstart}
		{ontouchmove}
		{onscroll}
	>
		<!-- 位移只做在 .track 上、.col 把它剪掉：transform 会撑大滚动区，贴底代码一追 scrollTop，
		     FLIP 就被抵消成「先错位一帧、再一下跳到位」（2026-11-20 逐帧量：切句 88 次单帧跳 >20px） -->
		<div class="col" bind:this={col}>
			<div class="track" bind:this={track}>
			{#if final}
				<!-- 量「当前句预留槽」多高（2 行英文 + 2 行中文，跟着字号 / 显示模式变）：不占位、不可见、读屏跳过 -->
				<div class="row probe" aria-hidden="true" bind:this={probe}><p class="en"></p><p class="zh"></p></div>
			{/if}
			{#each shown as row, i (row.id)}
				<!-- svelte-ignore a11y_no_noninteractive_tabindex -- 只有传了 onmark 时才有 role=button 和 tabindex -->
				<!-- unslop-anything-ignore clickable-div（能点时有 role=button + tabindex + 键盘处理） -->
				<div
					class="row"
					class:marked={marked.has(row.id)}
					class:pending={row.pending}
					class:mt={row.mt && !!row.zh}
					class:markable={!!onmark}
					data-id={row.id}
					style:--age={Math.min(AGE_MAX, shown.length - 1 - i + (showDraft ? 1 : 0) + (prevLine ? 1 : 0))}
					role={onmark ? 'button' : undefined}
					tabindex={onmark ? (i === shown.length - 1 ? 0 : -1) : undefined}
					aria-pressed={onmark ? marked.has(row.id) : undefined}
					aria-label={onmark ? `${marked.has(row.id) ? '取消标记' : '标记没听懂'}：${row.mt && row.zh ? '机翻，' : ''}${row.zh || row.en}` : undefined}
					onclick={onmark ? () => onmark(row) : undefined}
					onkeydown={onmark ? (e) => rowKey(e, row) : undefined}
				>
					<!-- 说话人：主讲不标，别人在这一行最上面那行字的行首挂「说话人 B」（桌面 transcript_view 同口径）；
					     两行各放一份，只显示看得见的那行里的（双语 / 只英 → 英文行，只中 → 中文行） -->
					<p class="en" lang="en">{#if row.spk}<span class="spk" lang="zh-CN">说话人 {row.spk}</span>{/if}{#if fx && i >= shown.length - 2}<Grow from={i === shown.length - 1 ? handoff.en : row.en} text={row.en} />{:else}{row.en}{/if}</p>
					<!-- 英文顶替中文只给「翻译失败」的句子；还在译的留空行（高度已预留），不闪英文 -->
					<p class="zh" lang="zh-CN">{#if row.spk}<span class="spk zh-spk" aria-hidden="true">说话人 {row.spk}</span>{/if}{#if row.mt && row.zh}<span class="spk mt-tag" title="云端翻译这句没译出来，这是机器翻译，可能不准">机翻</span>{/if}{#if fx && i >= shown.length - 2}<Grow from={i === shown.length - 1 ? handoff.zh : row.zh || (row.pending ? '' : row.en)} text={row.zh || (row.pending ? '' : row.en)} />{:else}{row.zh || (row.pending ? '' : row.en)}{/if}</p>
				</div>
			{/each}
			{#if prevLine}
				<!-- 上一句的定稿还在路上：先按「还在定」的样子留在原位，定稿行到了在同一格接手 -->
				<div class="row pending orphan" style:--age={showDraft ? 1 : 0}>
					<p class="en" lang="en">{prevLine.en}</p>
					<p class="zh" lang="zh-CN">{prevLine.zh}</p>
				</div>
			{/if}
			{#if showDraft}
				<!-- 每来一句定稿，草稿行换一个新的：不然新一句的草稿会从上一句的字「改」过来（旧句的字在草稿行上闪一下，跟刚定稿的那行重复） -->
				{#key draftSeq}
					<div class="row draft">
						<p class="en" lang="en"><Grow text={draftEn} /></p>
						<p class="zh" lang="zh-CN"><Grow text={shownDraftZh} /></p>
					</div>
				{/key}
			{/if}
			</div>
		</div>
	</div>
	{#if announce}
		<p class="sr" aria-live="polite">{latest ? (latest.mt && latest.zh ? `机翻：${latest.zh}` : latest.zh || latest.en) : ''}</p>
	{/if}
	{#if reviewable && !following}
		<button class="latest" type="button" onclick={follow}>
			<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M8 3v10M3.5 8.5 8 13l4.5-4.5" /></svg>
			回到最新
		</button>
	{/if}
</div>

<style>
	.wrap {
		position: relative;
		height: 100%;
		/* 字号在这里按 --cap-scale 现算：:root 上的 --cap-zh 已经在根上算死了，子元素改 --cap-scale 不会传上去 */
		--z: calc(var(--cap-base, 18px) * var(--cap-scale, 1));
	}
	.viewport {
		height: 100%;
		overflow-y: auto;
		overscroll-behavior: contain;
		scrollbar-width: none;
		/* 顶部淡出：旧句子慢慢退场，而不是被一刀切 */
		mask-image: linear-gradient(to bottom, transparent 0, #000 32%);
		transition: mask-image var(--move);
	}
	.viewport::-webkit-scrollbar {
		display: none;
	}
	.viewport.locked {
		overflow: hidden;
	}
	.reviewing .viewport {
		mask-image: linear-gradient(to bottom, transparent 0, #000 10%, #000 88%, transparent);
	}
	.col {
		min-height: 100%;
		display: flex;
		flex-direction: column;
		justify-content: flex-end;
		/* 左右留出悬停底色和标记竖线的位置，不然会被滚动容器切掉 */
		padding: 0 calc(var(--z) * 0.75) 2px;
		overflow: clip;
	}
	.track {
		position: relative;
		display: flex;
		flex-direction: column;
		gap: calc(var(--z) * 0.9);
		will-change: transform;
	}
	.row {
		position: relative;
		max-width: 34em;
		font-size: var(--z);
		/* 越旧越淡：最底那句（草稿或刚封口的）1，往上每行降一档（桌面 AGE_DIM 1/.78/.56），最淡 --age-floor；回看时全部恢复 */
		opacity: max(var(--age-floor, 0.5), calc(1 - var(--age) * 0.22));
		transition: opacity var(--move) var(--ease);
		/* 看不见的旧行不排版不绘制（长课 2000 行时布局是大头）；auto 记住上次真实高度，回看时滚动条不乱 */
	}
	.reviewing .row {
		opacity: 0.86;
	}
	p {
		margin: 0;
		text-wrap: pretty;
		overflow-wrap: anywhere;
	}
	.en {
		font-size: calc(var(--z) * var(--en-ratio, 0.58));
		line-height: 1.45;
		letter-spacing: 0.003em;
		color: var(--on-glass-2);
		/* 字幕英文（Allo，全站同栈）另开两个特性：ss02 = I / l / 1 / 0 可区分；关 clig = ASR 原文里的 -> 不许变成箭头。
		   理由见 docs/RESEARCH-caption-attention-20261213.md §9 */
		font-feature-settings:
			'ss02' 1,
			'clig' 0;
	}
	.zh {
		margin-top: 0.18em;
		font-size: var(--z);
		line-height: 1.42;
		font-weight: 500;
		letter-spacing: 0.012em;
		color: var(--on-glass);
		font-feature-settings: 'palt';
		/* 空着也占一行：草稿译文来 / 走、定稿译文到之前，行高都不变 —— 行高一变，整列就跳一行 */
		min-height: calc(1em * 1.42);
		transition: color var(--move) var(--ease);
	}
	[data-mode='zh'] .en,
	[data-mode='en'] .zh {
		display: none;
	}
	[data-mode='en'] .en {
		font-size: calc(var(--z) * 0.86);
		line-height: 1.42;
		color: var(--on-glass);
	}
	[data-mode='zh'] .zh {
		margin-top: 0;
	}
	/* 说话人标注：英文小字同字号、半粗、同色（桌面 SPEAKER_WEIGHT / font_en），与正文隔 0.5em */
	.spk {
		display: inline-block;
		margin-right: 0.5em;
		font-size: calc(var(--z) * var(--en-ratio, 0.58));
		font-weight: 600;
		letter-spacing: 0.02em;
		color: var(--on-glass-2);
		vertical-align: baseline;
	}
	.zh-spk {
		display: none;
	}
	[data-mode='zh'] .zh-spk {
		display: inline-block;
	}
	.draft {
		opacity: 1;
	}
	.draft .en {
		color: var(--on-glass-2);
	}
	.draft .zh {
		color: var(--draft-zh);
		font-weight: 400;
	}
	/* 占位只换颜色、不换字重：字重一变宽度就变，换行跟着变，行高又跳 */
	/* ── 焦点跟着正在说的那句（focus）── */
	.focus .row {
		/* 上一句退得更快：草稿 / 还在译的那句一出现，上一句就从 1 → 0.7（原来 0.78），往上照旧到底 */
		opacity: max(var(--age-floor, 0.5), calc(1 - var(--age) * 0.3));
	}
	.focus .draft {
		opacity: 1;
	}
	.focus .draft .zh,
	.focus .pending .zh {
		/* 没定的字只比定稿暗一点（原来是 --draft-zh 灰、细体，比上一句还暗） */
		color: color-mix(in oklch, var(--on-glass) 80%, transparent);
		font-weight: 500;
	}
	.row p {
		/* Grow 整句重写时旧句的定位参照 */
		position: relative;
	}
	/* 定稿行接手（新挂上的最后一行）：从草稿的亮度和字色起步、过渡到定稿，不一下变亮 */
	@starting-style {
		/* 新一句的草稿行：边随整列上滑边淡入，不是一下冒出来 */
		.focus .row.draft {
			opacity: 0;
		}
		.focus .row:last-child .zh {
			color: color-mix(in oklch, var(--on-glass) 80%, transparent);
		}
	}
	.focus.reviewing .row {
		opacity: 0.86;
	}
	/* ── 定稿版（final）：层次靠 transform / opacity，不改字号 = 不重排 ── */
	.final {
		/* 统一按 1.25 倍排版，历史句再缩到 0.8 = 原来的字号；当前句因此大一档 */
		--z: calc(var(--cap-base, 18px) * var(--cap-scale, 1) * 1.25);
	}
	.final .track {
		/* 历史句缩到 0.8 后布局高度不变，原来的行距看着太空：收到 0.6 */
		gap: calc(var(--z) * 0.6);
	}
	.final .row {
		/* 行宽上限：中文 ≤ 28 字（屏读中文中等行长约 36 字 / 行），英文另见下面 68ch */
		max-width: 28em;
		transform: scale(0.8);
		transform-origin: left bottom;
		opacity: 0.5;
		/* 和整列的滑动同一个时长（--slide = 脚本里的 DUR）：退场缩小和往上走是同一个动作 */
		transition:
			transform var(--slide) var(--ease),
			opacity var(--slide) var(--ease);
	}
	.final .row:last-child {
		transform: none;
		opacity: 1;
	}
	.final .en {
		/* 英文 55–70 字符 / 行理解最好（Dyson & Haselgrove 2001） */
		max-width: 68ch;
	}
	/* 当前句的预留槽：中文 2 行往下长（中文第一行每句都在同一个位置）。英文折行不预留：
	   它往上长、把上面的句子推走，当前句由 reflow 原地按住（脚本里的 pinEl） */
	.final .probe .en {
		min-height: calc(1em * 1.45 * 2);
	}
	.final .row:last-child .zh,
	.final .probe .zh {
		min-height: calc(1em * 1.42 * 2);
	}
	[data-mode='en'].final .row:last-child .en,
	[data-mode='en'].final .probe .en {
		min-height: calc(1em * 1.42 * 2);
	}
	.final .probe {
		position: absolute;
		inset: 0 0 auto 0;
		visibility: hidden;
		pointer-events: none;
		transform: none;
	}
	.final.reviewing .row {
		/* 回看：全部恢复原大、可读 */
		transform: none;
		opacity: 0.86;
	}
	.final .marked {
		opacity: 1;
	}
	.pending .zh {
		color: var(--draft-zh);
	}
	/* 本机机翻：断网时整段都是它、要一直读，所以用次一级的字色（比定稿暗、比草稿亮），
	   不用草稿的三级色 —— 那是给一闪而过的字的，整屏都用会像页面坏了。行首挂「机翻」，标签再退一级 */
	.mt .zh {
		color: var(--on-glass-2);
	}
	.mt-tag {
		font-weight: 500;
		color: var(--draft-zh);
	}
	.en {
		min-height: calc(1em * 1.45);
	}
	.draft p:empty::before {
		content: '\200b';
	}

	/* 可标记：悬停露出一圈底色；标记过的句子左边一根竖线（不用彩色：强调 = 更亮 + 线） */
	.markable {
		cursor: pointer;
		border-radius: var(--radius-s);
	}
	.markable::after {
		content: '';
		position: absolute;
		inset: -0.25em -0.5em;
		border-radius: inherit;
		background: var(--glass-hover);
		opacity: 0;
		transition: opacity var(--fast);
		pointer-events: none;
	}
	.markable:hover::after,
	.markable:focus-visible::after {
		opacity: 1;
	}
	.markable:focus-visible {
		outline: none;
	}
	.marked {
		opacity: 1;
	}
	.marked::before {
		content: '';
		position: absolute;
		left: -0.75em;
		top: 0.2em;
		bottom: 0.2em;
		width: 3px;
		border-radius: var(--radius-pill);
		background: var(--on-glass);
	}
	.row:global(.flash)::after {
		/* 跳回某句时那一下高亮：要停够久让眼睛找到，是唯一超过 --stage 的时长 */
		animation: flash 1400ms ease-out;
	}
	@keyframes flash {
		0%,
		30% {
			opacity: 1;
		}
		100% {
			opacity: 0;
		}
	}

	.latest {
		position: absolute;
		left: 50%;
		bottom: 8px;
		transform: translateX(-50%);
		display: inline-flex;
		align-items: center;
		gap: 6px;
		height: 36px;
		padding: 0 16px 0 12px;
		border: 0;
		border-radius: var(--radius-pill);
		background: var(--on-glass);
		color: var(--glass-ground);
		font: 600 var(--fs-s) / 1 var(--cl-font);
		cursor: pointer;
		box-shadow: 0 10px 30px -10px oklch(0 0 0 / 0.5);
		animation: pop var(--move) var(--ease) both;
	}
	.latest:active {
		transform: translateX(-50%) scale(0.97);
	}
	.latest svg {
		width: 15px;
		height: 15px;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.6;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
	.sr {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}
	@keyframes pop {
		from {
			opacity: 0;
			transform: translate(-50%, 8px);
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.latest {
			animation: none;
		}
	}
</style>
