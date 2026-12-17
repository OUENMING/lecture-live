// lib/api/web-session.ts —— 网页会话账本的六个接口（docs/API-web-v0-20261117.md §3）。
// 对外：startSession / putLines / putMarks / endSession / getSession / listSessions / getLines / deleteAll。
// 一律经 `lib/api/http.request`（唯一网络出口）+ `identity.headers('web')`，不自己 fetch；
// 失败只抛 `ApiError`，kind 里带「这节课怎么了」（not_found / gone / too_large）由调用方决定退不退。
// 时间在对外接口上是 epoch 毫秒（与本机 store 一致），在这里转服务端要的 ISO 字符串。

import { request, type FetchLike, sessionPath } from './http';

/** 调用方可以不传网络选项：测试注入假 fetch，生产走默认 */
export interface WebSessionOptions {
	fetch?: FetchLike;
	/** 总墙钟；推送一批句子 / 下课比领 key 长，默认仍交给 http.ts（10 s） */
	deadlineMs?: number;
}

/** 一批里的一句（`seq` 由 `lib/store` 发号，从 1 起连续） */
export interface WireLine {
	seq: number;
	t: number;
	en: string;
	zh: string;
	state?: 'final' | 'draft';
	src?: string;
}

export interface StartResult {
	session_id: string;
	server_time: string;
	limits?: { max_session_s: number; lines_batch: number; body_bytes: number };
}

export interface PutResult {
	confirmed_seq: number;
	high_water: number;
	received: number;
	ignored: number;
}

export interface EndResult {
	job_id: string;
	status: string;
	dedupe: boolean;
}

/** `GET /v1/web/session/:id` 的回包（只列界面用得上的字段；服务端多给的不清掉） */
export interface SessionView {
	session_id: string;
	course: string;
	state: string;
	created_at: string;
	ended_at: string | null;
	lines_confirmed: number;
	note: {
		job_id: string;
		state: 'queued' | 'running' | 'done' | 'failed';
		attempt: number;
		note_md: string | null;
		note_html: string | null;
		expires_at: string | null;
		/** 课后页「再试一次」还能点几次（Worker 12-17 P2a 起才有；老 Worker 不给 = undefined） */
		retries_left?: number;
		/** 这条任务什么时候排上的（ISO；同上，老 Worker 不给） */
		queued_at?: string | null;
	} | null;
	/** 下课时选了「只要字幕」、后来也没补要（Worker 12-02 起才有；老 Worker 不给 = undefined） */
	note_skipped?: boolean;
	tombstone: unknown;
}

export interface SessionSummary {
	session_id: string;
	course: string;
	state: string;
	created_at: string;
	lines_confirmed: number;
	note: { job_id: string; state: string } | null;
	/** 该节 summary 第一章标题（Worker 2026-12-09 起；老 Worker / 没出笔记 = 空串或 undefined） */
	title?: string;
	/** 跳过起名时存的候选课（≤3，Worker 2026-12-10 起；老 Worker = undefined）—— 笔记库「一键归到 X」 */
	course_suggest?: string[];
	/** 第几讲（course-meta 存的；没有 = 空串或 undefined） */
	lecture?: string;
	/** 开课那台浏览器的本机会话号（Worker F2 起；老课 / 老 Worker = 空串或 undefined）—— 换浏览器也能和本机记录对上 */
	client_sid?: string;
}

export interface ListResult {
	sessions: SessionSummary[];
	next_before: string | null;
}

/** `GET /v1/web/session/:id/lines` 的一句：只回已确认的（final），按 seq 升序 */
export interface SessionLine {
	seq: number;
	en: string;
	zh: string;
	/** 课内毫秒（服务端存的 t 是秒；没存就不给） */
	t_ms?: number;
	/** 说话人（现在还没人写，字段预留） */
	speaker?: string;
}

export interface LinesPage {
	lines: SessionLine[];
	/** 还有下一页才给（= 本页最后一条的 seq）；拿它作下一页的 after */
	next_after?: number;
}


/** epoch 毫秒 → 服务端要的 ISO（UTC，秒精度）；非法值退回现在 */
const iso = (ms: number | undefined): string => {
	const d = typeof ms === 'number' && Number.isFinite(ms) ? new Date(ms) : new Date();
	return Number.isNaN(d.getTime()) ? new Date().toISOString() : d.toISOString();
};

const base = (opts: WebSessionOptions) => ({ call: 'web_session', ...opts });

/**
 * 开课。带 `Idempotency-Key`（本机会话 id）时 24 h 内重复提交回同一个 `session_id`（200），
 * 所以「断网没收到回包 → 重试」不会在服务器上开出第二节课。
 */
export async function startSession(
	course: string,
	started_at: number,
	idemKey: string,
	opts: WebSessionOptions = {}
): Promise<StartResult> {
	const res = await request<Partial<StartResult>>(
		'/v1/web/session',
		{ course, started_at: iso(started_at) },
		{ ...base(opts), headers: { 'Idempotency-Key': idemKey } }
	);
	if (!res.session_id) throw new Error('开课回包里没有 session_id'); // 契约破了就抛，不装成功
	return { session_id: res.session_id, server_time: res.server_time ?? '', limits: res.limits };
}

/** 追加逐句。服务器按 (session_id, seq) 先到先得；回 `confirmed_seq`（从 1 起连续确认到哪）。 */
export async function putLines(
	id: string,
	lines: WireLine[],
	opts: WebSessionOptions = {}
): Promise<PutResult> {
	const res = await request<Partial<PutResult>>(`${sessionPath(id)}/lines`, { lines }, {
		...base(opts),
		method: 'PUT'
	});
	return {
		confirmed_seq: res.confirmed_seq ?? 0,
		high_water: res.high_water ?? 0,
		received: res.received ?? lines.length,
		ignored: res.ignored ?? 0
	};
}

/** 下课 → 笔记任务。重复调用回同一个 `job_id`（`dedupe=true`），不会出第二份笔记。 */
export async function endSession(
	id: string,
	info: { ended_at: number; lines_total: number; level?: 'std' | 'none'; marks?: number[] },
	opts: WebSessionOptions = {}
): Promise<EndResult> {
	// marks = 课上「没听懂」标记的服务端句号（2026-12-08）：服务端记进账本，runner 出笔记时写进 ❓ 那一节。没有就不带。
	const marks = (info.marks ?? []).filter((x) => Number.isInteger(x) && x > 0).slice(0, 500);
	const res = await request<Partial<EndResult>>(
		`${sessionPath(id)}/end`,
		{
			ended_at: iso(info.ended_at),
			lines_total: info.lines_total,
			level: info.level ?? 'std',
			...(marks.length ? { marks } : {})
		},
		base(opts)
	);
	return { job_id: res.job_id ?? '', status: res.status ?? 'queued', dedupe: res.dedupe ?? false };
}

/**
 * 课上标记（F2）：**全量**覆盖服务端那份（服务端句号）。同一份重放服务端不写（`dedupe`）；
 * 已下课回 409 session_ended（下课时 endSession 带的才是最终版）。防抖与重试在 live/sync.ts。
 */
export async function putMarks(
	id: string,
	marks: readonly number[],
	opts: WebSessionOptions = {}
): Promise<{ marks: number; dedupe: boolean }> {
	const clean = [...new Set(marks.filter((x) => Number.isInteger(x) && x > 0))].sort((a, b) => a - b).slice(0, 500);
	const res = await request<Partial<{ marks: number; dedupe: boolean }>>(`${sessionPath(id)}/marks`, { marks: clean }, {
		...base(opts),
		method: 'PUT'
	});
	return { marks: res.marks ?? clean.length, dedupe: res.dedupe ?? false };
}

/** 这节课的状态 / 笔记地址（只读）。 */
export async function getSession(id: string, opts: WebSessionOptions = {}): Promise<SessionView> {
	const res = await request<SessionView>(sessionPath(id), undefined, { ...base(opts), method: 'GET' });
	if (!res || typeof res.session_id !== 'string') throw new Error('会话回包形状不对');
	return res;
}

/** 修改课名（课名可下课后再填）。服务器回新值；404 就是「服务器上找不到这节课」。 */
export async function renameSession(
	id: string,
	course: string,
	opts: WebSessionOptions = {}
): Promise<{ session_id: string; course: string }> {
	const res = await request<Partial<{ session_id: string; course: string }>>(sessionPath(id), { course }, {
		...base(opts),
		method: 'PATCH'
	});
	return { session_id: res.session_id ?? id, course: res.course ?? course };
}

/** 这枚码的历史列表（只有元数据，不含逐句）。`title` = 该节第一章标题（可缺省，老 Worker 兼容）。 */
export async function listSessions(
	opts: WebSessionOptions & { limit?: number; before?: string } = {}
): Promise<ListResult> {
	const q = new URLSearchParams();
	if (opts.limit) q.set('limit', String(Math.min(50, opts.limit)));
	if (opts.before) q.set('before', opts.before);
	const qs = q.toString();
	const res = await request<Partial<ListResult>>(`/v1/web/sessions${qs ? `?${qs}` : ''}`, undefined, {
		...base(opts),
		method: 'GET'
	});
	return { sessions: res.sessions ?? [], next_before: res.next_before ?? null };
}

/** 网页读逐句（下载字幕和翻译时本机没有就从这取）；404 / 410 抛 ApiError（kind 在里面）。 */
export async function getLines(
	id: string,
	opts: WebSessionOptions & { after?: number; limit?: number } = {}
): Promise<LinesPage> {
	const q = new URLSearchParams();
	if (opts.after !== undefined) q.set('after', String(opts.after));
	if (opts.limit !== undefined) q.set('limit', String(Math.min(1000, opts.limit)));
	const qs = q.toString();
	const res = await request<Partial<LinesPage>>(`${sessionPath(id)}/lines${qs ? `?${qs}` : ''}`, undefined, {
		...base(opts),
		method: 'GET'
	});
	return { lines: res.lines ?? [], ...(res.next_after !== undefined ? { next_after: res.next_after } : {}) };
}

/** 删除这枚码名下的全部数据；之后 `GET` 回 410 `session_deleted`。 */
export async function deleteAll(opts: WebSessionOptions = {}): Promise<void> {
	await request('/v1/web/data', undefined, { ...base(opts), method: 'DELETE' });
}

/** 界面 / 同步层判断「要不要再试」只看 kind，不看状态码 */
export type { ApiErrorKind } from './http';
