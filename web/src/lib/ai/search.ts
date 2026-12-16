// lib/ai/search.ts —— AI 中心唯一的检索入口（PLAN-ai-hub R2）：句子里找关键词。
// 对外：findLines(lines, q, {max, fuzzy}) → LineHit[]；snipOf(text, i, len) 截前后一段。
// 笔记库搜索（library.searchLibrary）和课后「问」格上方的即时命中都调这里，别处不再自己写匹配。
// 两档：① 子串（不分大小写，中英都行）；② 只给中文问句的 bigram 近似（fuzzy:true 才开）：问句的相邻两字
//   有 ≥60% 出现在这句里就算命中，分数 = 占比。笔记库只用 ①（保持老行为）；「问」格两档都开。

export interface SearchLine {
	seq: number;
	en: string;
	zh: string;
	t_s?: number;
}

export interface Snip {
	before: string;
	match: string;
	after: string;
}

export interface LineHit {
	seq: number;
	t_s?: number;
	/** 1 = 子串命中；<1 = bigram 占比 */
	score: number;
	/** 命中的那一侧原文截一段；bigram 命中时 match 为空、整段在 before */
	snip: Snip;
	lang: 'zh' | 'en';
}

const AROUND = 24;
const BIGRAM_MIN = 0.6;
const CJK = /[㐀-鿿]/;

export function snipOf(text: string, i: number, len: number, around = AROUND): Snip {
	const a = Math.max(0, i - around);
	const b = Math.min(text.length, i + len + around);
	return {
		before: (a > 0 ? '…' : '') + text.slice(a, i),
		match: text.slice(i, i + len),
		after: text.slice(i + len, b) + (b < text.length ? '…' : '')
	};
}

function bigrams(s: string): string[] {
	const t = [...s.replace(/[^㐀-鿿]/g, '')];
	const out = new Set<string>();
	for (let i = 0; i + 1 < t.length; i++) out.add(t[i] + t[i + 1]);
	return [...out];
}

/** 一句里找 q：先子串（中文那侧优先），返回命中或 null */
export function matchLine(l: SearchLine, q: string): { i: number; text: string; lang: 'zh' | 'en' } | null {
	for (const [text, lang] of [[l.zh, 'zh'], [l.en, 'en']] as const) {
		if (!text) continue;
		const i = text.toLowerCase().indexOf(q);
		if (i >= 0) return { i, text, lang };
	}
	return null;
}

export function findLines(
	lines: readonly SearchLine[],
	query: string,
	opts: { max?: number; fuzzy?: boolean } = {}
): LineHit[] {
	const q = query.trim().toLowerCase();
	if (!q) return [];
	const max = opts.max ?? 50;
	const grams = opts.fuzzy && CJK.test(q) ? bigrams(q) : [];
	const useGrams = grams.length >= 2;
	const out: LineHit[] = [];
	for (const l of lines) {
		const m = matchLine(l, q);
		if (m) {
			out.push({ seq: l.seq, t_s: l.t_s, score: 1, snip: snipOf(m.text, m.i, q.length), lang: m.lang });
			continue;
		}
		if (!useGrams || !l.zh) continue;
		const got = grams.filter((g) => l.zh.includes(g)).length / grams.length;
		if (got >= BIGRAM_MIN) {
			const cut = l.zh.length > AROUND * 2 ? l.zh.slice(0, AROUND * 2) + '…' : l.zh;
			out.push({ seq: l.seq, t_s: l.t_s, score: got, snip: { before: cut, match: '', after: '' }, lang: 'zh' });
		}
	}
	// 子串命中按句序；近似命中排在后面、分高的在前
	out.sort((a, b) => (a.score === 1 && b.score === 1 ? a.seq - b.seq : b.score - a.score || a.seq - b.seq));
	return out.slice(0, max);
}
