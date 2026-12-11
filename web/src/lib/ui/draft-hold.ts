// 草稿行别一空就收（2026-12-11 Owen：「太跳跃」）。
//
// 识别引擎在一句话说完时，常常先把草稿清空，过 0.2–1 s 才把这句的定稿送来（首页那节真课回放里
// 10 分钟有 90 次，清空到定稿中位 0.3 s、最长 1.01 s；其中 35 次是清空 0.2 s 后又来了新草稿）。
// 原来草稿一空，草稿行马上消失 → 整列往下掉一行；0.3 s 后定稿行出现 → 整列再滑上去。每句一次上下弹。
//
// 现在：草稿变空时先把上一版定住，最多 GRACE_MS；期间定稿来了（行数变多）就直接让位（定稿行原地接上），
// 新草稿来了就换成新的；都没来才收起。

export const GRACE_MS = 1200;

export interface DraftShown {
	en: string;
	zh: string;
}

export interface DraftHold {
	/**
	 * 喂当前的草稿与最新定稿行的 id，返回该显示的草稿；`wake` 是到点要再喂一次的时刻（null = 不用）。
	 * 用 id 不用行数：示例回放只留最近 80 行，满了以后行数不再涨。
	 */
	step(draftEn: string, draftZh: string, lastId: number | undefined, now: number): DraftShown & { wake: number | null };
}

export function createDraftHold(grace = GRACE_MS): DraftHold {
	let shown: DraftShown = { en: '', zh: '' };
	let last: number | undefined;
	let started = false;
	let emptySince: number | null = null;
	return {
		step(draftEn, draftZh, lastId, now) {
			const grew = started && lastId !== last;
			last = lastId;
			started = true;
			if (draftEn) {
				shown = { en: draftEn, zh: draftZh };
				emptySince = null;
				return { ...shown, wake: null };
			}
			// 草稿空了：定稿已经来了 → 让位；否则定住上一版，到点再收
			if (grew || !shown.en) {
				shown = { en: '', zh: '' };
				emptySince = null;
				return { ...shown, wake: null };
			}
			emptySince ??= now;
			if (now - emptySince >= grace) {
				shown = { en: '', zh: '' };
				emptySince = null;
				return { ...shown, wake: null };
			}
			return { ...shown, wake: emptySince + grace };
		},
	};
}
