// lib/course/signature.ts —— 按内容认课的「节签名」与两签名的相似度（纯函数，不碰网络 / 存储）。
//
// 口径 = P0 实测定案（docs/experiments/course-match-20261208/eval_sigs.py，2026-12-08）：
//   签名①（选定）：本节全文命中共享池词表的术语，按 idf 降序截前 80（平手按字典序）；
//   相似度 = idf 加权 Jaccard（交集 min / 并集 max）。45 节语料上：最像的节同课 37/44，
//   T_act=0.14 / M=0.03 高档 33 节零错，T_ask=0.14 中档候选含真课 8/10。
// 池（term → idf）由调用方注入——浏览器下课时从哪取池是页面层的事，这一层只管算。
// TS 与 P0 的 Python 在 tests/course 的 fixture 上逐数对过（两边同一组数）。

/** 签名 / 池：术语 → idf 权重（同一形状：池是全量，签名是截断后的前 80） */
export type Sig = Record<string, number>;
/** 池：全部术语的 idf（P0 里 = log(1 + 57 / df)，这里直接带值，不重算） */
export type Pool = Sig;

/** 签名上限：P0 的存储口径（≤ 80 条，约 2 KB） */
export const SIG_MAX = 80;

/** 词元：与 P0 的 `[a-z0-9']+` 同口径 */
const TOKEN = /[a-z0-9']+/g;
/** 词元的字符集之外一律反斜杠转义——Python `re.escape` 的等价行为，两边正则语义一致 */
const escapeTerm = (t: string): string => t.replace(/[^a-z0-9']/g, (ch) => '\\' + ch);

// 编译好的命中正则按术语缓存：一节课只对每个池术语编译一次。
const hitRx = new Map<string, RegExp>();

/** text 里是否出现术语 t（边界外不是字母数字；词尾容忍 s / es / ing） */
function matches(t: string, text: string): boolean {
	let rx = hitRx.get(t);
	if (!rx) {
		rx = new RegExp(`(?<![a-z0-9])${escapeTerm(t)}(?:s|es|ing)?(?![a-z0-9])`);
		hitRx.set(t, rx);
	}
	return rx.test(text);
}

/**
 * 本节全文命中的池术语（≤ SIG_MAX 条，按 idf 降序、平手字典序）。
 * lines = 这节的英文句（ASR / 定稿全文，顺序无关，拼接后统一小写）。
 * 预筛（词元裸形或 s / es / ing 变形得在文里）只是省正则的快路，与 P0 逐行为同——
 * 它可能漏掉（如 "lecture's"），但两边漏得一样，口径一致。
 */
export function signature(lines: readonly string[], pool: Pool): Sig {
	const text = lines.join(' ').toLowerCase();
	const words = new Set(text.match(TOKEN));
	const hits: string[] = [];
	for (const term of Object.keys(pool)) {
		const toks = term.match(TOKEN);
		if (!toks) continue;
		if (!toks.every((x) => words.has(x) || words.has(x + 's') || words.has(x + 'es') || words.has(x + 'ing'))) continue;
		if (matches(term, text)) hits.push(term);
	}
	hits.sort((a, b) => pool[b] - pool[a] || (a < b ? -1 : a > b ? 1 : 0));
	const out: Sig = {};
	for (const w of hits.slice(0, SIG_MAX)) out[w] = pool[w];
	return out;
}

/**
 * 两份签名的相似度：idf 加权 Jaccard = Σ交 min(w) / Σ并 max(w)；空签名对 → 0。
 * 权重就是 idf 本身（P0 同口径），不归一。
 */
export function similarity(a: Sig, b: Sig): number {
	let num = 0;
	let den = 0;
	for (const [w, wa] of Object.entries(a)) {
		const wb = b[w];
		if (wb === undefined) den += wa;
		else {
			num += Math.min(wa, wb);
			den += Math.max(wa, wb);
		}
	}
	for (const [w, wb] of Object.entries(b)) if (a[w] === undefined) den += wb;
	return den > 0 ? num / den : 0;
}

/** 双方共有的术语，按权重（取 a 侧的 idf）降序取前 n——高档「直接归课」的理由用 */
export function sharedTerms(a: Sig, b: Sig, n = 3): string[] {
	const shared = Object.keys(a).filter((w) => b[w] !== undefined);
	shared.sort((x, y) => a[y] - a[x] || (x < y ? -1 : x > y ? 1 : 0));
	return shared.slice(0, n);
}
