// lib/api/web-artifacts.ts —— 服务端 runner 写出来、浏览器只读的两样产物（CONTRACT-runner-20261120 §4 / §5）。
// 对外：getSummary(id) → LiveSummary | null，getNote(id, fmt) → string | null。
// 「还没出」（404 not_ready）是正常状态，回 null，不抛；其余失败照常抛 ApiError，由界面决定怎么说。

import { ApiError, request, type FetchLike, sessionPath } from './http';
import { asSessionRef, type SessionRef } from '../record/ref';

export interface ArtifactOptions {
	fetch?: FetchLike;
	deadlineMs?: number;
}

/** 一条要点（v2，只追加：同一章后一版只在后面加，已有的不改）；ref = 出自哪几句原话，认不出 = null */
export interface SummaryBullet {
	id: string;
	text: string;
	ref: SessionRef | null;
}

/** summary.json 里的一章（§5：字段名就这几个） */
export interface SummaryChapter {
	idx: number;
	title: string;
	start_seq: number;
	end_seq: number;
	/** false = 正在讲的那一章（只有开章首段） */
	closed: boolean;
	summary: string;
	points: string[];
	/** v2 起有；老版 runner 写的 = [] */
	bullets: SummaryBullet[];
}

/** summary.json 里的一项「要办的事」（§5：id = sha1(quote) 前 12 位） */
export interface SummaryDuty {
	id: string;
	type: string;
	title: string; // 中文摘要
	quote: string; // 原话或转述
	quote_kind: 'verbatim' | 'paraphrase';
	date: string; // YYYY-MM-DD，拿不到 = ''
	time: string; // HH:MM，拿不到 = ''
	inferred: boolean; // 日期是从短语推的
	phrase: string; // 推日期用的原短语（如 "next Friday"）
	undecided: boolean; // 服务端也没定下日期
}

export interface LiveSummary {
	session_id: string;
	updated_at: string;
	/** true = 下课后的最后一版 */
	final: boolean;
	chapters: SummaryChapter[];
	duties: SummaryDuty[];
}


const notReady = (e: unknown) => e instanceof ApiError && e.status === 404;

const str = (v: unknown) => (typeof v === 'string' ? v : '');
const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : 0);
const DUTY_ID_RE = /^[0-9a-f]{12}$/;
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const TIME_RE = /^\d{2}:\d{2}$/;

/** duties 逐条收窄：形状不对 / id 不合 / title 和 quote 都空 → 整条丢；同 id 只留第一条 */
function normDuties(raw: unknown): SummaryDuty[] {
	if (!Array.isArray(raw)) return [];
	const seen = new Set<string>();
	const out: SummaryDuty[] = [];
	for (const d of raw) {
		if (!d || typeof d !== 'object') continue;
		const r = d as Record<string, unknown>;
		const id = str(r.id).trim();
		if (!DUTY_ID_RE.test(id)) continue;
		const title = str(r.title).trim();
		const quote = str(r.quote).trim();
		if (!title && !quote) continue;
		if (seen.has(id)) continue;
		seen.add(id);
		const date = str(r.date).trim();
		const time = str(r.time).trim();
		out.push({
			id,
			type: str(r.type).trim(),
			title,
			quote,
			quote_kind: r.quote_kind === 'verbatim' ? 'verbatim' : 'paraphrase',
			date: DATE_RE.test(date) ? date : '',
			time: TIME_RE.test(time) ? time : '',
			inferred: r.inferred === true,
			phrase: str(r.phrase).trim(),
			undecided: r.undecided === true
		});
	}
	return out;
}

function normBullets(v: unknown): SummaryBullet[] {
	if (!Array.isArray(v)) return [];
	const out: SummaryBullet[] = [];
	for (const b of v) {
		if (!b || typeof b !== 'object') continue;
		const o = b as Record<string, unknown>;
		const text = str(o.text).trim();
		if (!text) continue;
		const refs = Array.isArray(o.refs) ? o.refs : [];
		out.push({ id: str(o.id) || `b${out.length + 1}`, text, ref: asSessionRef(refs[0]) });
	}
	return out;
}

/** 服务端多给 / 少给字段都不让界面崩：逐字段收窄，章节按 idx 排 */
function normalize(raw: unknown): LiveSummary | null {
	if (!raw || typeof raw !== 'object') return null;
	const r = raw as Record<string, unknown>;
	const chapters = (Array.isArray(r.chapters) ? r.chapters : [])
		.filter((c): c is Record<string, unknown> => !!c && typeof c === 'object')
		.map((c) => ({
			idx: num(c.idx),
			title: str(c.title).trim(),
			start_seq: num(c.start_seq),
			end_seq: num(c.end_seq),
			closed: c.closed !== false,
			summary: str(c.summary).trim(),
			points: (Array.isArray(c.points) ? c.points : []).map(str).map((p) => p.trim()).filter(Boolean),
			bullets: normBullets(c.bullets)
		}))
		.filter((c) => c.title || c.summary)
		.sort((a, b) => a.idx - b.idx);
	return {
		session_id: str(r.session_id),
		updated_at: str(r.updated_at),
		final: r.final === true,
		chapters,
		duties: normDuties(r.duties)
	};
}

/** GET /v1/web/session/:id/summary —— 正在上的课每 20 s 左右更新一次；没出回 null */
export async function getSummary(id: string, opts: ArtifactOptions = {}): Promise<LiveSummary | null> {
	try {
		const res = await request<unknown>(`${sessionPath(id)}/summary`, undefined, { call: 'web_session', ...opts, method: 'GET' });
		return normalize(res);
	} catch (e) {
		if (notReady(e)) return null;
		throw e;
	}
}

/** GET /v1/web/session/:id/note?fmt=html|md —— 课后笔记原文；没出回 null */
export async function getNote(id: string, fmt: 'html' | 'md' = 'html', opts: ArtifactOptions = {}): Promise<string | null> {
	try {
		const text = await request<string>(`${sessionPath(id)}/note?fmt=${fmt}`, undefined, {
			call: 'web_session',
			deadlineMs: 20_000, // 一份笔记几百 KB，比领 key 慢
			...opts,
			method: 'GET',
			raw: true
		});
		return text.trim() ? text : null;
	} catch (e) {
		if (notReady(e)) return null;
		throw e;
	}
}
