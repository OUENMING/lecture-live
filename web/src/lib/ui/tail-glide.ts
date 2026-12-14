// 字幕定稿版（Stream `final`）：最底几格逐格 FLIP。
//
// 整列 FLIP 只认一个锚，管不到「同一句换了个元素」：草稿行 → 「上一句」行 → 定稿行是三个不同的元素，
// 大小、位置各按各的 CSS 来，原来接手那一帧直接跳过去（12-13 逐帧量：桌面 40 s 里 9 次缩放一帧跳完、最大一帧 136 px）。
// 做法：DOM 更新前 `remember()` 记下最底几格「眼睛看的那行字」的屏上位置、缩放、透明度；更新后（整列已反转好）
// `take()` 取走这份、`apply()` 把同一个元素、或接手它的新元素（英文开头对得上）摆回原样 —— 返回摆过的元素，
// 由调用方和整列同拍放开（清 inline transform / opacity 并开过渡）。

/** 屏上一格的样子 */
type Seen = { el: HTMLElement; en: string; top: number; s: number; op: number };
export type Snapshot = readonly Seen[];

/** 最底几格参与 */
const TAIL = 4;
/** 同一拍：remember 后这么多毫秒内的才算这次 DOM 更新的「更新前」 */
const FRESH_MS = 8;

/**
 * 接手的是不是同一句：字母数字的公共前缀长度，够 12 个（短的看全长）才算，不够返回 0。
 * 6 个不够 —— "What are the inputs?" / "What are the outputs?" 会认成一句；
 * 有好几个候选时取最长的那个 —— 新草稿刚冒出个 "So"，上一句是 "So those are…"，两个都「对得上」
 */
export function sameLine(a: string, b: string): number {
	const k = (t: string) => t.toLowerCase().replace(/[^a-z0-9]/g, '');
	const x = k(a);
	const y = k(b);
	let i = 0;
	while (i < x.length && i < y.length && x[i] === y[i]) i++;
	return i > 0 && i >= Math.min(12, x.length, y.length) ? i : 0;
}

const enOf = (el: HTMLElement) => el.querySelector('.en')?.textContent ?? '';

export function createTailGlide(dom: {
	/** 这列字幕所在的窗口（小窗是另一个 document） */
	win: () => Window & typeof globalThis;
	track: () => HTMLElement;
	/** 量预留槽的探针格：不参与 */
	probe: () => HTMLElement | undefined;
	/** 「眼睛看的那行」（中文；只英时英文） */
	lineOf: (el: HTMLElement) => HTMLElement | null;
}) {
	let before: Snapshot | null = null;
	let beforeAt = 0;

	function tailEls(): HTMLElement[] {
		const out: HTMLElement[] = [];
		const probe = dom.probe();
		for (let el = dom.track().lastElementChild as HTMLElement | null; el && el !== probe && out.length < TAIL; el = el.previousElementSibling as HTMLElement | null)
			out.push(el);
		return out;
	}

	function look(): Snapshot {
		const win = dom.win();
		return tailEls().flatMap((el) => {
			const line = dom.lineOf(el);
			if (!line) return [];
			const cs = win.getComputedStyle(el);
			const s = cs.transform === 'none' ? 1 : new win.DOMMatrixReadOnly(cs.transform).a;
			return [{ el, en: enOf(el), top: line.getBoundingClientRect().top, s, op: +cs.opacity }];
		});
	}

	return {
		/**
		 * DOM 更新前叫。一拍里可能先后被叫好几次（状态机写状态会让 $effect.pre 再跑），那时 DOM 可能已经换了一半 ——
		 * 同一拍只留第一份。「同一拍」按时间认：状态机到点空跑一次、什么都没变时，这份没人用，不能留到下次真变的时候
		 */
		remember() {
			const now = performance.now();
			if (before && now - beforeAt < FRESH_MS) return;
			before = look();
			beforeAt = now;
		},
		/** 取走「更新前」那份（过期的给 null）；不管用不用都要取，取完就清 */
		take(): Snapshot | null {
			const snap = before && performance.now() - beforeAt < FRESH_MS ? before : null;
			before = null;
			return snap;
		},
		/**
		 * 把最底几格摆回 seen 里的样子（inline transform / opacity，过渡关着）；返回摆过的元素。
		 * 按字认人，不按元素：定稿行 / 「上一句」行常常先插到草稿行上面、草稿行过一两帧才换成下一句（同一个 seq）——
		 * 这时两格都是这句话，字跟着新来的那格走。所以先给新来的非草稿行认，再认原来的元素（字变了也认：
		 * 草稿行换成下一句时从原来的位置滑到停靠点，不跳），最后认新草稿行
		 */
		apply(seen: Snapshot): HTMLElement[] {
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
				const line = dom.lineOf(el);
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
	};
}
