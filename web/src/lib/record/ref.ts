// lib/record/ref.ts —— 「这句话出自哪里」的唯一写法（课记录地基 F0，docs/PLAN-record-foundation-20261214.md §3）。
// 对外：Ref 类型；formatRef / parseRef（链接形 `cl:session/<sid>#seq=a-b`）；asSessionRef（JSON 形收窄）；quoteFor（造引文）；resolveRef（找回原句）。
// 为什么这样定：位置（seq）快但改了会静默指错，引文（quote）慢但改了会大声失败 —— 两样都存，先按位置找、
// 再用引文核，核不上就在全节里找原话（照 Hypothesis 的锚定顺序，W3C Web Annotation 的 TextQuoteSelector 形状）。
// Python 同一份在根目录 record_ref.py；两边都跑 contracts/record-ref.cases.json，结果必须一样。

export interface Quote {
	/** 被引的原文（规整空白后）；核对时不分大小写、不计空白差异 */
	exact: string;
	/** 前文末尾 ≤32 字、后文开头 ≤32 字：同一句话出现多次时用来挑 */
	prefix?: string;
	suffix?: string;
}

export type Ref =
	| {
			kind: 'session';
			/** 服务端 `s_…` 或本机 `web-…` 会话号；两者互认交给 library.resolveSession，这里不管 */
			sid: string;
			/** 闭区间；只认这一节里**真有的**句号，中间缺号不算错 */
			seq: [number, number];
			/** 课内秒数（可选，给播放跳转） */
			t?: [number, number];
			quote?: Quote;
	  }
	| { kind: 'doc'; doc: string; page: number; block?: number; quote?: Quote };

export type SessionRef = Extract<Ref, { kind: 'session' }>;

export type ResolveStatus = 'verified' | 'unverified' | 'moved' | 'changed' | 'missing';

export interface ResolveLine {
	seq: number;
	en: string;
}

const ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/;
const POS_INT = /^[1-9]\d*$/;
const NUM = /^\d+(\.\d+)?$/;
const CONTEXT = 32;
const EXACT_MAX = 300;
/** 找挪走的原话时，一段引文最多跨几句 */
const SPAN_MAX = 8;

const fmtNum = (n: number) => String(n);
const isPos = (n: unknown): n is number => Number.isInteger(n) && (n as number) >= 1;

function validRef(r: Ref): boolean {
	if (r.kind === 'session') {
		const [a, b] = r.seq;
		if (!ID.test(r.sid) || !isPos(a) || !isPos(b) || a > b) return false;
		if (r.t && !(r.t[0] >= 0 && r.t[1] >= r.t[0])) return false;
		return true;
	}
	return ID.test(r.doc) && isPos(r.page) && (r.block === undefined || isPos(r.block));
}

/** 链接形（能放进 Markdown 链接、URL 片段）；引文不进链接（太长），要核对就存 JSON 形 */
export function formatRef(r: Ref): string {
	if (!validRef(r)) throw new Error(`坏的 Ref：${JSON.stringify(r)}`);
	if (r.kind === 'doc') return `cl:doc/${r.doc}#page=${r.page}${r.block ? `&block=${r.block}` : ''}`;
	const [a, b] = r.seq;
	const seq = a === b ? `${a}` : `${a}-${b}`;
	const t = r.t ? `&t=${fmtNum(r.t[0])},${fmtNum(r.t[1])}` : '';
	return `cl:session/${r.sid}#seq=${seq}${t}`;
}

/** 认不出就回 null（不抛）：链接来自笔记 / 模型输出，坏了只当普通文字 */
export function parseRef(s: string): Ref | null {
	const m = /^cl:(session|doc)\/([^#\s]+)#(.+)$/.exec(s);
	if (!m) return null;
	const [, kind, id, frag] = m;
	const params = new Map<string, string>();
	for (const kv of frag.split('&')) {
		const i = kv.indexOf('=');
		if (i <= 0) return null;
		const k = kv.slice(0, i);
		if (params.has(k)) return null;
		params.set(k, kv.slice(i + 1));
	}
	let r: Ref;
	if (kind === 'session') {
		if (![...params.keys()].every((k) => k === 'seq' || k === 't')) return null;
		const sm = /^(\d+)(?:-(\d+))?$/.exec(params.get('seq') ?? '');
		if (!sm || !POS_INT.test(sm[1]) || (sm[2] !== undefined && !POS_INT.test(sm[2]))) return null;
		const a = Number(sm[1]);
		r = { kind: 'session', sid: id, seq: [a, sm[2] === undefined ? a : Number(sm[2])] };
		const t = params.get('t');
		if (t !== undefined) {
			const parts = t.split(',');
			if (parts.length !== 2 || !parts.every((p) => NUM.test(p))) return null;
			r.t = [Number(parts[0]), Number(parts[1])];
		}
	} else {
		if (![...params.keys()].every((k) => k === 'page' || k === 'block')) return null;
		const page = params.get('page');
		const block = params.get('block');
		if (!page || !POS_INT.test(page) || (block !== undefined && !POS_INT.test(block))) return null;
		r = { kind: 'doc', doc: id, page: Number(page) };
		if (block !== undefined) r.block = Number(block);
	}
	return validRef(r) ? r : null;
}

const pair = (v: unknown): [number, number] | null =>
	Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === 'number' && Number.isFinite(x)) ? [v[0], v[1]] : null;
const optStr = (v: unknown, max: number): string | undefined =>
	typeof v === 'string' && v.length <= max ? v : undefined;

/** JSON 形（summary.json 的 `refs[]` 等服务端产物）→ 会话 Ref；形状不对回 null（不抛：产物坏了只当没引用） */
export function asSessionRef(v: unknown): SessionRef | null {
	if (!v || typeof v !== 'object') return null;
	const o = v as Record<string, unknown>;
	const seq = pair(o.seq);
	if (o.kind !== 'session' || typeof o.sid !== 'string' || !seq) return null;
	const r: SessionRef = { kind: 'session', sid: o.sid, seq };
	if (o.t !== undefined) {
		const t = pair(o.t);
		if (!t) return null;
		r.t = t;
	}
	if (o.quote && typeof o.quote === 'object') {
		const q = o.quote as Record<string, unknown>;
		const exact = optStr(q.exact, EXACT_MAX);
		if (exact) {
			r.quote = { exact };
			const prefix = optStr(q.prefix, CONTEXT);
			const suffix = optStr(q.suffix, CONTEXT);
			if (prefix) r.quote.prefix = prefix;
			if (suffix) r.quote.suffix = suffix;
		}
	}
	return validRef(r) ? r : null;
}

const squash = (s: string) => s.normalize('NFKC').replace(/\s+/g, ' ').trim();
const fold = (s: string) => squash(s).toLowerCase();

const joinEn = (ls: ResolveLine[]) => squash(ls.map((l) => l.en).join(' '));

/** 给 [a, b] 这几句造引文；lines 按 seq 升序。范围里一句都没有就回 null */
export function quoteFor(lines: ResolveLine[], a: number, b: number): Quote | null {
	const i = lines.findIndex((l) => l.seq >= a);
	if (i < 0 || lines[i].seq > b) return null;
	let j = i;
	while (j + 1 < lines.length && lines[j + 1].seq <= b) j++;
	const q: Quote = { exact: joinEn(lines.slice(i, j + 1)).slice(0, EXACT_MAX) };
	if (i > 0) q.prefix = squash(lines[i - 1].en).slice(-CONTEXT);
	if (j + 1 < lines.length) q.suffix = squash(lines[j + 1].en).slice(0, CONTEXT);
	return q;
}

/**
 * 找回 Ref 指的那几句（只认 session 形；doc 形由 BLDdoc 那边按页块找）。lines 按 seq 升序。
 * - verified：原位置上找到了引文；unverified：没带引文，只按位置给
 * - moved：原位置核不上，但在别处找到了原话（seq 是新位置）
 * - changed：带了引文但哪儿都找不到 —— 原文被改过，界面要明说「原文已变」，不能静默指过去
 * - missing：位置上一句都没有，也没有引文可找
 */
export function resolveRef(
	ref: SessionRef,
	lines: ResolveLine[]
): { status: ResolveStatus; seq: [number, number] } {
	const [a, b] = ref.seq;
	const here = lines.filter((l) => l.seq >= a && l.seq <= b);
	if (!ref.quote) return { status: here.length ? 'unverified' : 'missing', seq: [a, b] };
	const want = fold(ref.quote.exact);
	if (!want) return { status: here.length ? 'unverified' : 'missing', seq: [a, b] };
	if (here.length && fold(joinEn(here)).includes(want)) return { status: 'verified', seq: [a, b] };

	// shortcut: 只做精确子串（规整后），不做模糊匹配；ASR 重识别改了字就算 changed。
	// 真要模糊时照抄 hypothesis/client 的 match-quote.ts（BSD-2）+ approx-string-match（MIT）。
	const pre = ref.quote.prefix ? fold(ref.quote.prefix) : '';
	const suf = ref.quote.suffix ? fold(ref.quote.suffix) : '';
	let best: { i: number; j: number; score: number; dist: number } | null = null;
	for (let i = 0; i < lines.length; i++) {
		for (let j = i; j < Math.min(lines.length, i + SPAN_MAX); j++) {
			if (!fold(joinEn(lines.slice(i, j + 1))).includes(want)) continue;
			// 最短：去掉头一句还含着就不是最短
			if (j > i && fold(joinEn(lines.slice(i + 1, j + 1))).includes(want)) break;
			let score = 0;
			if (pre && i > 0 && fold(lines[i - 1].en).endsWith(pre)) score++;
			if (suf && j + 1 < lines.length && fold(lines[j + 1].en).startsWith(suf)) score++;
			const dist = Math.abs(lines[i].seq - a);
			if (!best || score > best.score || (score === best.score && dist < best.dist)) best = { i, j, score, dist };
			break;
		}
	}
	if (best) return { status: 'moved', seq: [lines[best.i].seq, lines[best.j].seq] };
	return { status: 'changed', seq: [a, b] };
}
