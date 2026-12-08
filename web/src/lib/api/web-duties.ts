// lib/api/web-duties.ts —— 一些事儿 / 课前回顾的两个网页接口（docs/PLAN-web-recap-duties-20261208.md）。
// 对外：putDutyDecision(sessionId, id, action) —— 「记下 / 忽略」写服务端 duties.json（204）；
//       getRecap(course) —— 同课上一节的回顾；还没有（404 not_ready）回 null，不抛。
// 一律经 `lib/api/http.request` + `identity.headers('web')`（鉴权那套在 http.ts / Worker 侧），
// 失败抛 ApiError —— 要不要吞由界面定。action 只有 keep / ignore 两个值。
import { ApiError, request, type FetchLike } from './http';

export interface DutyDecisionOptions {
	fetch?: FetchLike;
	deadlineMs?: number;
}

export type DutyAction = 'keep' | 'ignore';

/** PUT /v1/web/session/:id/duties —— id 不在本节 summary 的 duties 里时服务端回 404。 */
export async function putDutyDecision(
	sessionId: string,
	id: string,
	action: DutyAction,
	opts: DutyDecisionOptions = {}
): Promise<void> {
	if (action !== 'keep' && action !== 'ignore') {
		throw new Error(`action 只认 keep / ignore：${action}`);
	}
	await request(`/v1/web/session/${encodeURIComponent(sessionId)}/duties`,
		{ id, action }, { call: 'web_recap', ...opts, method: 'PUT' });
}

/** recap.json 那份回顾数据（服务端怎么存就怎么给；`card()` 负责过滤坏形状） */
export interface RecapData {
	course: string;
	date: string;
	points: { name: string; explain: string }[];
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
