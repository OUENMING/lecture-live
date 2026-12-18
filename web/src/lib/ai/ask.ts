// lib/ai/ask.ts —— 课后 AI 中心「问一节课」的客户端（POST /v1/ai/ask，docs/PLAN-ai-hub-v0-slice-20261216.md §3 / §8）。
// 对外：askSession(input, opts) → AskResult（不抛）；parseSse(text) → AskEvent[]（纯函数，测试用）。
// 回包是 SSE（start → (text cite)* → data-meta → done，或 start → error → …）；v0 服务端整段算完一次吐出，
// 所以这里读完整个 body 再解析 —— 以后换流式，事件形状不变，只把读法换成边读边发。
// 失败一律归成 AskError.code（界面按它出一句话），不往外漏 HTTP 细节。

import { request, ApiError, type FetchLike } from '../api/http';
import { asSessionRef, type SessionRef } from '../record/ref';

/** 一条引文：标准 Ref + 服务端核对结果（verified 原位 / moved 改指过） */
export type AskRef = SessionRef & { status: 'verified' | 'moved' };

/** 回答的一段：文字 + 支撑它的引文；verified=false = 引文全被服务端核掉了，界面灰显「未核实」 */
export interface AskSegment {
	text: string;
	verified: boolean;
	refs: AskRef[];
}

export interface AskMeta {
	found: boolean;
	cites_total: number;
	cites_dropped: number;
	cites_moved: number;
	upstream: string;
	tokens_in: number;
	tokens_out: number;
	cache_hit: number;
	ms: number;
	/** cc 慢时并发了 OpenRouter（服务端对冲）；winner = 用了哪家的回答 */
	hedged?: boolean;
	/** 服务端乱字检查命中的英文碎片数（命中的段已标 verified:false） */
	garble_hits?: number;
	winner?: 'cc' | 'or' | '';
}

export type AskErrorCode =
	| 'wallet_empty'
	| 'rate_limited'
	| 'session_not_found'
	| 'session_deleted'
	| 'too_long'
	| 'upstream'
	| 'timeout'
	| 'network'
	| 'passcode'
	| 'bad_request';

export type AskResult =
	| { ok: true; id: string; found: boolean; segments: AskSegment[]; meta: AskMeta | null; ms: number }
	| { ok: false; code: AskErrorCode; ms: number };

export interface AskEvent {
	type: string;
	[k: string]: unknown;
}

/** 从哪一页问：上课页 / 课后页。只进服务端遥测（AE blob17），不改回答 */
export type AskSurface = 'class' | 'after';

export interface AskInput {
	/** 服务端会话号 `s_…` */
	sessionId: string;
	surface: AskSurface;
	q: string;
	/** 最近几条问答（最多 4 条，旧的在前）；助手那条只给文字 */
	history?: { role: 'user' | 'assistant'; text: string }[];
}

/** 前端判超时的墙钟（v0-d，总筹 12-16）：每节第一问要现读整节、模型没缓存，实测 9–23 s → 45 s；
 *  之后同一节缓存热了 → 25 s。服务端总截止 40 s（ai-ask.js ASK_DEADLINE_MS）。到点给可重试的错。 */
export const ASK_FIRST_TIMEOUT_MS = 45_000;
export const ASK_TIMEOUT_MS = 25_000;
/** 等过这么久还没回来，加载文案换成「这节课比较长，正在读…」 */
export const ASK_SLOW_MS = 8_000;
export const ASK_Q_MAX = 500;
export const ASK_HISTORY_MAX = 4;

export function parseSse(text: string): AskEvent[] {
	const out: AskEvent[] = [];
	for (const block of text.split(/\n\n+/)) {
		const line = block.split('\n').find((l) => l.startsWith('data:'));
		if (!line) continue;
		try {
			const ev = JSON.parse(line.slice(5).trim()) as AskEvent;
			if (ev && typeof ev.type === 'string') out.push(ev);
		} catch {
			// 坏的一块跳过：不认识的事件只当没有（R3：未知 type 只显示文字）
		}
	}
	return out;
}

function toRefs(v: unknown): AskRef[] {
	if (!Array.isArray(v)) return [];
	const out: AskRef[] = [];
	for (const x of v) {
		const r = asSessionRef(x);
		const st = (x as { status?: unknown })?.status;
		if (r) out.push({ ...r, status: st === 'moved' ? 'moved' : 'verified' });
	}
	return out;
}

/** 事件 → 段落：每个 text 后面紧跟的 cite 归它 */
export function segmentsOf(events: AskEvent[]): AskSegment[] {
	const segs: AskSegment[] = [];
	for (const ev of events) {
		if (ev.type === 'text' && typeof ev.text === 'string') {
			segs.push({ text: ev.text, verified: ev.verified !== false, refs: [] });
		} else if (ev.type === 'cite' && segs.length) {
			segs[segs.length - 1].refs.push(...toRefs(ev.refs));
		}
	}
	return segs;
}

const CODE_BY_REASON: Record<string, AskErrorCode> = {
	wallet_empty: 'wallet_empty',
	rate_limited: 'rate_limited',
	session_not_found: 'session_not_found',
	session_deleted: 'session_deleted',
	too_long: 'too_long',
	upstream: 'upstream',
	bad_body: 'bad_request'
};

function codeOf(e: unknown): AskErrorCode {
	if (!(e instanceof ApiError)) return 'network';
	if (CODE_BY_REASON[e.reason]) return CODE_BY_REASON[e.reason];
	if (e.reason === 'deadline') return 'timeout';
	if (e.kind === 'network') return 'network';
	if (e.kind === 'passcode') return 'passcode';
	if (e.status === 429) return 'rate_limited';
	if (e.status === 402) return 'wallet_empty';
	if (e.status === 404) return 'session_not_found';
	if (e.status === 410) return 'session_deleted';
	return 'upstream';
}

export async function askSession(
	input: AskInput,
	opts: { fetch?: FetchLike; code?: string; timeoutMs?: number; now?: () => number } = {}
): Promise<AskResult> {
	const now = opts.now ?? Date.now;
	const t0 = now();
	const body = {
		v: 1,
		scope: { kind: 'session', session_id: input.sessionId },
		q: input.q.trim().slice(0, ASK_Q_MAX),
		history: (input.history ?? []).slice(-ASK_HISTORY_MAX),
		surface: input.surface
	};
	let text: string;
	try {
		text = await request<string>('/v1/ai/ask', body, {
			raw: true,
			call: 'ask',
			deadlineMs: opts.timeoutMs ?? ASK_TIMEOUT_MS,
			fetch: opts.fetch,
			code: opts.code
		});
	} catch (e) {
		return { ok: false, code: codeOf(e), ms: now() - t0 };
	}
	const events = parseSse(text);
	const err = events.find((e) => e.type === 'error');
	if (err) return { ok: false, code: CODE_BY_REASON[String(err.code)] ?? 'upstream', ms: now() - t0 };
	const segments = segmentsOf(events);
	const meta = (events.find((e) => e.type === 'data-meta') as unknown as AskMeta | undefined) ?? null;
	if (!segments.length) return { ok: false, code: 'upstream', ms: now() - t0 };
	const start = events.find((e) => e.type === 'start');
	return {
		ok: true,
		id: typeof start?.id === 'string' ? start.id : '',
		found: meta ? meta.found !== false : true,
		segments,
		meta,
		ms: now() - t0
	};
}

/** 同一节多久内只预热一次（服务端也去重，这里先挡住不发） */
export const WARM_TTL_MS = 5 * 60_000;
const warmedAt = new Map<string, number>();
export function _resetWarm(): void {
	warmedAt.clear();
}

/**
 * 首问预热（v0-d）：光标放进「问」框时调。服务端用同一份 system 让 cc 先读一遍整节（max_tokens 1），
 * 之后真问吃前缀缓存（12-16 实测冷题 4–23 s → 预热后 1.8–2.0 s）。不等结果、不抛错；发出去了回 true。
 */
export async function warmSession(
	sessionId: string,
	opts: { fetch?: FetchLike; code?: string; now?: () => number } = {}
): Promise<boolean> {
	const now = (opts.now ?? Date.now)();
	const last = warmedAt.get(sessionId);
	if (last !== undefined && now - last < WARM_TTL_MS) return false;
	warmedAt.set(sessionId, now);
	try {
		await request('/v1/ai/ask', { v: 1, scope: { kind: 'session', session_id: sessionId }, warm: true }, {
			call: 'ask_warm',
			deadlineMs: 10_000,
			fetch: opts.fetch,
			code: opts.code
		});
		return true;
	} catch {
		return false;
	}
}
