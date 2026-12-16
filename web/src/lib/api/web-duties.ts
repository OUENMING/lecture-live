// lib/api/web-duties.ts —— 一些事儿 / 课前回顾的网页接口（docs/PLAN-web-recap-duties-20261208.md）。
// 对外：putDutyDecision(sessionId, id, action, date?) —— 「记下 / 忽略 / 改成 <备选日期>」写服务端
//       duties.json（204）；date 只有传了才进 body（keep 专用，2026-12-10）；
//       getRecap(course) —— 同课上一节的回顾；还没有（404 not_ready）回 null，不抛。
//       listDuties(decision?) —— 跨课「一些事儿」列表（开课台，2026-12-09）。
// 一律经 `lib/api/http.request` + `identity.headers('web')`（鉴权那套在 http.ts / Worker 侧），
// 失败抛 ApiError —— 要不要吞由界面定。action 只有 keep / ignore 两个值。
import { ApiError, request, type FetchLike } from './http';

export interface DutyDecisionOptions {
	fetch?: FetchLike;
	deadlineMs?: number;
}

export type DutyAction = 'keep' | 'ignore';

/** PUT /v1/web/session/:id/duties —— id 不在本节 summary 的 duties 里时服务端回 404。
 * 可选 date（"YYYY-MM-DD"，只有 keep 能带）：「改成 <备选日期>」按钮的写入口；
 * 只有传了才放进 body（空串 / undefined 都当没带），格式与日历合法性由服务端校验。 */
export async function putDutyDecision(
	sessionId: string,
	id: string,
	action: DutyAction,
	date?: string,
	opts: DutyDecisionOptions = {}
): Promise<void> {
	if (action !== 'keep' && action !== 'ignore') {
		throw new Error(`action 只认 keep / ignore：${action}`);
	}
	const body: { id: string; action: DutyAction; date?: string } = { id, action };
	if (date) body.date = date;
	await request(`/v1/web/session/${encodeURIComponent(sessionId)}/duties`,
		body, { call: 'web_recap', ...opts, method: 'PUT' });
}

/** recap.json 那份回顾数据（服务端怎么存就怎么给；`card()` 负责过滤坏形状） */
export interface RecapData {
	course: string;
	date: string;
	/** 第一章中文标题（Worker 2026-12-09 起；老 recap 没有这个字段） */
	title?: string;
	/** seqs / refs：本节讲这个要点的 0–3 句（runner 12-16 起；老 recap 没有，card() 收窄成第一条 Ref） */
	points: { name: string; explain: string; seqs?: number[]; refs?: unknown[] }[];
	stars: string[];
	open: string[];
	duties: { type: string; title: string; when: string; date?: string; carry?: number }[];
	today?: string[];
	tail?: string;
	[key: string]: unknown;
}

export interface RecapHit {
	session_id: string;
	/** 上一节是哪天（显示用） */
	date: string;
	recap: RecapData;
}

const asRecap = (raw: unknown): RecapData | null =>
	raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as RecapData) : null;

/** GET /v1/web/recap?course= —— 同课最近一节的回顾；还没有 / 不弹（404 not_ready）回 null。 */
export async function getRecap(
	course: string,
	opts: DutyDecisionOptions = {}
): Promise<RecapHit | null> {
	const q = new URLSearchParams({ course });
	try {
		const res = await request<unknown>(`/v1/web/recap?${q.toString()}`, undefined,
			{ call: 'web_recap', ...opts, method: 'GET' });
		if (!res || typeof res !== 'object') return null;
		const r = res as Record<string, unknown>;
		const recap = asRecap(r.recap);
		if (!recap || typeof r.session_id !== 'string') return null;
		return { session_id: r.session_id, date: String(r.date ?? ''), recap };
	} catch (e) {
		if (e instanceof ApiError && e.status === 404) return null;   // not_ready = 正常状态
		throw e;
	}
}

/** `GET /v1/web/duties?decision=` 的一行：跨课的「一些事儿」，字段名服务端定（不许改） */
export interface DutyRow {
	id: string;
	type: string;
	title: string;
	quote: string;
	/** "YYYY-MM-DD"；没算出日期的（undecided / 空）是 ""，排序时垫底（服务端已排好） */
	date: string;
	/** 备选日期 "YYYY-MM-DD"：原话另一种合理读法（runner 算，网页不自己猜）；
	 * 没歧义 / 老 summary 没有这个字段都是 ""（2026-12-10） */
	alt_date: string;
	/** 推算依据：原话里命中的那一段（date / alt_date 都从它来）；没算出是 ""（2026-12-10） */
	phrase: string;
	undecided: boolean;
	/** 会话账本当前课名（改过名用新名） */
	course: string;
	session_id: string;
	/** 开课日（会话时区），"YYYY-MM-DD" */
	session_date: string;
}

export type DutyDecision = 'keep' | 'ignore' | 'undecided';

/** GET /v1/web/duties —— 跨课「一些事儿」列表（开课台），按决定过滤；缺省 keep。
 * 服务端按 date 升序、没日期垫底、同日按 session_date 排好，这里不重排。 */
export async function listDuties(
	decision: DutyDecision = 'keep',
	opts: DutyDecisionOptions = {}
): Promise<DutyRow[]> {
	if (decision !== 'keep' && decision !== 'ignore' && decision !== 'undecided') {
		throw new Error(`decision 只认 keep / ignore / undecided：${decision}`);
	}
	const q = new URLSearchParams({ decision });
	const res = await request<Partial<{ duties: DutyRow[] }>>(`/v1/web/duties?${q.toString()}`, undefined,
		{ call: 'web_recap', ...opts, method: 'GET' });
	return Array.isArray(res.duties) ? res.duties : [];
}
