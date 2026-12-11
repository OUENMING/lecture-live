// lib/ui/grow.ts —— 正在长的那句话怎么分段上屏（纯函数，Grow.svelte 用）。
//
// 三种变化，三种待遇（2026-12-09，照桌面 text_diff.diff_runs 搬过来）：
//   · 末尾追加（"长出来"）→ 旧的一字不动，新冒出来的从模糊里浮出（原来的做法，Owen 认可的手感）；
//   · 改了前面已显示的词（识别回改 / 草稿译文重译）→ 按词对齐，只有变了的那一段淡入，
//     前后没变的词一个都不动。原来是「从改动处往后整段重新模糊」，一个词的回改会让后半句全闪一遍；
//   · 什么都没变 → 不动。
// 依据：Liu 等 CHI EA 2023「Modeling and Improving Text Stability in Live Captions」（N=123）：
// 已显示的文字被改与疲劳 / 分心正相关；稳定化 = 按词对齐 + 只给变化段做平滑过渡。
// 只裁公共的词前缀 / 后缀：改动不连续时多算几个词进变化段（宁可多淡几个词，不漏）。

export type Run = { text: string; kind: 'same' | 'new' | 'changed' };

const CJK = /[㐀-鿿豈-﫿]/;
let seg: Intl.Segmenter | null | undefined;

/** 保形分词：拼回去逐字等于原文。英文按「词 + 尾随空白」，中文按词（Intl.Segmenter，没有就逐字） */
export function tokens(text: string): string[] {
	if (!text) return [];
	if (!CJK.test(text)) return text.match(/[^\s]+\s*|\s+/g) ?? [];
	if (seg === undefined) seg = typeof Intl.Segmenter === 'function' ? new Intl.Segmenter('zh', { granularity: 'word' }) : null;
	return seg ? Array.from(seg.segment(text), (s) => s.segment) : Array.from(text);
}

export function growRuns(prev: string, text: string): Run[] {
	if (!text) return [];
	if (!prev || text === prev) return [{ text, kind: prev ? 'same' : 'new' }];
	if (text.startsWith(prev)) return [{ text: prev, kind: 'same' }, { text: text.slice(prev.length), kind: 'new' }];
	const to = tokens(prev);
	const tn = tokens(text);
	let p = 0;
	while (p < to.length && p < tn.length && to[p] === tn[p]) p++;
	let s = 0;
	while (s < to.length - p && s < tn.length - p && to[to.length - 1 - s] === tn[tn.length - 1 - s]) s++;
	const head = tn.slice(0, p).join('');
	const tail = s ? tn.slice(tn.length - s).join('') : '';
	const mid = text.slice(head.length, text.length - tail.length);
	// 只是删掉了几个词（mid 为空）：剩下的都是旧的，直接换，不做动画
	if (!mid) return [{ text, kind: 'same' }];
	const out: Run[] = [];
	if (head) out.push({ text: head, kind: 'same' });
	out.push({ text: mid, kind: 'changed' });
	if (tail) out.push({ text: tail, kind: 'same' });
	return out;
}

/**
 * 整句几乎换了一遍（没变的字不到一半）：不按词淡入，整句交叉淡变 —— 旧句盖在上面淡出、新句同时淡入。
 * 按词淡入时变化段从透明起步，一大段一起起步看着就是「先清空、再打出来」（2026-12-11 Owen）。
 * 典型：定稿译文顶掉草稿译文（首页示例回放里两者字面相似度中位 0.22，七成 < 0.5）。
 */
export function isRewrite(prev: string, text: string, runs: Run[]): boolean {
	// 追加 / 纯删减（识别把句尾删掉一段）都不是重写：直接换，和 growRuns 的口径一致
	if (!prev || !text || text.startsWith(prev) || prev.startsWith(text)) return false;
	const same = runs.reduce((n, r) => n + (r.kind === 'same' ? r.text.length : 0), 0);
	return same < 0.5 * Math.max(prev.length, text.length);
}
