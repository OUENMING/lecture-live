// 首页幕布：只放完整的句子（Owen 12-08：草稿流放出来太快、对不上，短句删掉，用完整句子）。
// 从回放里挑定稿：中文 10–46 字（三行以内）、英文至少 6 个词且两行放得下；
// 每句先出英文、过一会儿中文跟上，全出完停够读完的时间再换下一句。纯函数，测试在 tests/misc/showcase.test.ts。

export type Pair = { en: string; zh: string };
type Ev = [number, string, string, string?];

export const PICK = { zhMin: 10, zhMax: 46, enWords: 6, enMax: 130 } as const;

export function pickSentences(evs: Ev[], from: number, to: number): Pair[] {
	const out: Pair[] = [];
	for (const [t, kind, en, zh] of evs) {
		if (kind !== 'f' || t < from || t > to || !zh) continue;
		const e = en.trim();
		const z = zh.trim();
		if (z.length < PICK.zhMin || z.length > PICK.zhMax) continue;
		if (e.length > PICK.enMax || e.split(/\s+/).length < PICK.enWords) continue;
		out.push({ en: e, zh: z });
	}
	return out;
}

/** 节奏（毫秒）：英文一个词 / 中文一个字多久出来；中文在英文出到多少时跟上；出完停多久 */
export const PACE = { word: 150, char: 85, zhAfter: 0.35, holdBase: 1000, holdPerChar: 55 } as const;

export type Frame = { words: number; chars: number; typing: boolean };

/** 这句开始后第 t 毫秒，屏上出到第几个词、第几个字 */
export function frameAt(p: Pair, t: number): Frame {
	const n = p.en.split(/\s+/).length;
	const m = p.zh.length;
	const words = Math.min(n, Math.floor(t / PACE.word) + 1);
	const zhStart = Math.ceil(n * PACE.zhAfter) * PACE.word;
	const chars = t < zhStart ? 0 : Math.min(m, Math.floor((t - zhStart) / PACE.char) + 1);
	return { words, chars, typing: words < n || chars < m };
}

/** 这句一共占多久：出完 + 停读 */
export function lengthOf(p: Pair): number {
	const n = p.en.split(/\s+/).length;
	const typed = Math.max((n - 1) * PACE.word, Math.ceil(n * PACE.zhAfter) * PACE.word + (p.zh.length - 1) * PACE.char);
	return typed + PACE.holdBase + PACE.holdPerChar * p.zh.length;
}
