// 草稿行别一空就收、上一句别先消失（2026-12-11 Owen：「太跳跃」「往上移的同时被清空、又打出来」）。
//
// 识别引擎在一句话说完时，常常先把草稿清空，过 0.2–1 s 才把这句的定稿送来（首页那节真课回放里
// 10 分钟有 90 次，清空到定稿中位 0.3 s、最长 1.01 s）。其中 35 次更糟：清空 0.2 s 后下一句的草稿
// 先来了，上一句的定稿还在路上。
//
// 原来：草稿一空就收 → 整列往下掉一行、定稿到了再滑上去；下一句草稿先到时，上一句的字直接被新句
// 顶掉，过一会儿定稿才插回上面 —— 看着就是「上一句被清空、又重新打出来」。
//
// 现在：
//   · 草稿变空：先把上一版定住（最多 GRACE_MS）；定稿到了（最新定稿行换了）就让位，定稿行原地接上。
//   · 定住期间下一句草稿先来了：上一版挪成「上一句」（prev）留在新草稿上面，等它的定稿到了原地换掉；
//     最多 ORPHAN_MS（定稿可能被当附和词滤掉，永远不来）。
//   · handoff：最新那行定稿该从哪段字长过来（Grow from）—— 有上一句就是它，没有就是最后一版草稿。

export const GRACE_MS = 1200;
export const ORPHAN_MS = 2500;

export interface DraftShown {
	en: string;
	zh: string;
}

export interface DraftView extends DraftShown {
	/** 上一句：草稿先走了、定稿还没到 —— 显示在草稿行上面，像一行还没定稿的字幕 */
	prev: DraftShown | null;
	/** 最新定稿行接手时屏上原来的字 */
	handoff: DraftShown;
	/** 到点要再喂一次的时刻（null = 不用） */
	wake: number | null;
	/** 新一句开始就 +1（挪出上一句 / 草稿从空到有 / 定稿同拍切到新句）：草稿行按它换新的，同一句内不变 */
	seq: number;
}

export interface DraftHold {
	/**
	 * 喂当前的草稿与最新定稿行的 id，返回该显示什么。
	 * 用 id 不用行数：示例回放只留最近 80 行，满了以后行数不再涨。
	 * `lastEn` = 最新定稿行的英文：定稿到了时用它认是「上一句」的还是正在显示这版的。
	 */
	step(draftEn: string, draftZh: string, lastId: number | undefined, now: number, lastEn?: string): DraftView;
}

const EMPTY: DraftShown = { en: '', zh: '' };

const norm = (s: string) => s.trim().toLowerCase();
function sameStart(next: string, held: string): boolean {
	// 只认「新的把旧的整段接着往后说」；反过来不算 —— 新一句刚冒出个 "So"，旧句也以 "So" 开头（回放里真有）
	return norm(next).startsWith(norm(held));
}

/**
 * 草稿从 held 直接变成 next，是不是「上一句说完、下一句开头」：held 里有句末标点，标点后的尾巴和 next 的开头对得上
 * （尾巴可以是空、半个词，或者 next 才刚冒出尾巴的前几个字母）。是的话返回句末标点前那段，否则 null。
 * 识别回改（"Right? Just as" → "Just as we"）也会命中、得到 "Right?" —— 那正好是它会单独定稿的那一句。
 */
export function splitHead(held: string, next: string): string | null {
	const h = held.trim();
	const n = norm(next);
	if (!n || n.startsWith(norm(h))) return null;
	// 句末标点后面得是空白或结尾：小数点（$3.50）、e.g.x 这类不算
	const m = /^(.*[.?!。？！](?=\s|$))\s*(.*)$/s.exec(h);
	if (!m) return null;
	const tail = m[2].toLowerCase();
	if (tail && !n.startsWith(tail) && !tail.startsWith(n)) return null;
	return m[1];
}

/** 两句开头是不是同一句：定稿和草稿常有个别词不同（"Mars" → "Marr's"），所以只要求字母数字的公共前缀 ≥ 6 个（短句看全长） */
function startsAlike(a: string, b: string): boolean {
	const k = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, '');
	const x = k(a);
	const y = k(b);
	const need = Math.min(6, x.length, y.length);
	if (need === 0) return false;
	let i = 0;
	while (i < need && x[i] === y[i]) i++;
	return i >= need;
}

export function createDraftHold(grace = GRACE_MS, orphanMs = ORPHAN_MS): DraftHold {
	let shown: DraftShown = EMPTY;
	let prev: DraftShown | null = null;
	let prevSince = 0;
	let handoff: DraftShown = EMPTY;
	let last: number | undefined;
	let started = false;
	let emptySince: number | null = null;
	let seq = 0;

	return {
		step(draftEn, draftZh, lastId, now, lastEn = '') {
			const grew = started && lastId !== last;
			last = lastId;
			started = true;

			/** 这一拍到的定稿就是正在显示的这版（shown 已被消费，不能再拿它切出「上一句」） */
			let consumed = false;
			if (grew) {
				// 到的这行定稿是谁的：有「上一句」且新行英文开头对得上（没给英文就默认对得上）→ 上一句；
				// 否则是正在显示的这版（上一句的定稿可能被当附和词滤掉了，留给超时收）
				if (prev && (!lastEn || startsAlike(lastEn, prev.en))) {
					handoff = prev;
					prev = null;
				} else {
					handoff = shown;
					consumed = true;
				}
				emptySince = null;
			}
			if (prev && now - prevSince >= orphanMs) prev = null;

			if (draftEn) {
				if (consumed) {
					// 定稿和下一句草稿同一拍到：草稿是新一句就换草稿行，不切「上一句」（那句刚定稿上屏）
					if (!sameStart(draftEn, shown.en)) seq++;
				} else if (emptySince !== null && shown.en && !sameStart(draftEn, shown.en)) {
					// 定住的上一版还在、新一句草稿先来了 → 上一版挪成「上一句」
					// （新草稿是从上一版接着说的 = 同一句重来，不算；回放里 35 次全是新一句，这条是保险）
					prev = shown;
					prevSince = now;
					seq++;
				} else if (emptySince === null && shown.en) {
					// 没清空、草稿直接切到下一句（识别把句尾那半个词划给了新句：
					// "…in humans? Wh" → "What comp"，0.4 s 后上一句定稿才到）：句号前那段留作上一句
					const head = splitHead(shown.en, draftEn);
					if (head) {
						prev = { en: head, zh: shown.zh };
						prevSince = now;
						seq++;
					}
				} else if (!shown.en) {
					seq++; // 草稿行从空到有：新一句
				}
				shown = { en: draftEn, zh: draftZh };
				emptySince = null;
			} else if (consumed) {
				shown = EMPTY;
			} else if (shown.en) {
				emptySince ??= now;
				if (now - emptySince >= grace) {
					shown = EMPTY;
					emptySince = null;
				}
			}

			const wakes = [emptySince !== null ? emptySince + grace : null, prev ? prevSince + orphanMs : null].filter(
				(w): w is number => w !== null
			);
			return { ...shown, prev, handoff, wake: wakes.length ? Math.min(...wakes) : null, seq };
		},
	};
}
