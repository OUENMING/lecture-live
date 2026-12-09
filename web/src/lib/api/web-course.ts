// lib/api/web-course.ts —— 按内容认课的五个接口（契约 docs/API-web-v0-20261117.md §3.11，2026-12-08 起）。
// 对外：putSig / getSigs / putCourseMeta / putCourseNeg / getCoursePool；一律经 `lib/api/http.request`
// + `identity.headers('web')`，不自己 fetch，失败只抛 `ApiError`（要不要吞由 lib/course/end-match 定）。
// 三档判定本身不算在这里 —— 规则在 `lib/course/`（纯函数），这一层只搬运。
import { request, type FetchLike } from './http';

/** 调用方可以不传网络选项：测试注入假 fetch，生产走默认 */
export interface CourseMatchOptions {
	fetch?: FetchLike;
	/** 总墙钟；默认交给 http.ts（10 s） */
	deadlineMs?: number;
}

/** 一节的签名：术语 → idf。浏览器算好才发（≤ `SIG_MAX` 条），Worker 只存不算 */
export type CourseSig = Record<string, number>;

export interface SigEntry {
	session_id: string;
	/** 这节起的课名（没起名 = 空串 / 「未命名」，判定时不当候选） */
	course: string;
	sig: CourseSig;
}

/** `GET /v1/web/sigs`：有签名的最近 50 节 + 本码全部否定对（`negatives[本节]` 喂给 decide） */
export interface SigsResult {
	sigs: SigEntry[];
	negatives: Record<string, string[]>;
}

/** `GET /v1/web/course-pool`：认课词池。只给 df（出现份数）；idf 由浏览器算 log(1 + n_docs / df) */
export interface CoursePool {
	n_docs: number;
	df: Record<string, number>;
}

/** 服务端 session_id 的形状（路径里再校验一次，别把本地 id 拼进 URL） */
const SESSION_ID_RE = /^s_[0-9a-f]{12}$/;
const SEG = (id: string): string => {
	if (!SESSION_ID_RE.test(id)) throw new Error(`不是服务端的 session_id：${id.slice(0, 24)}`);
	return `/v1/web/session/${id}`;
};

const base = (opts: CourseMatchOptions) => ({ call: 'web_course', ...opts });

/** PUT /v1/web/session/:id/sig —— 存这节的签名（幂等覆盖，空签名也收） */
export async function putSig(id: string, sig: CourseSig, opts: CourseMatchOptions = {}): Promise<void> {
	await request(`${SEG(id)}/sig`, { sig }, { ...base(opts), method: 'PUT' });
}

/** GET /v1/web/sigs —— 有签名的最近 50 节 + 否定表。坏形状的行整行丢，不连累别节 */
export async function getSigs(opts: CourseMatchOptions = {}): Promise<SigsResult> {
	const res = await request<Partial<SigsResult>>('/v1/web/sigs', undefined, { ...base(opts), method: 'GET' });
	const sigs = (Array.isArray(res?.sigs) ? res.sigs : []).filter(
		(s): s is SigEntry =>
			!!s &&
			typeof s.session_id === 'string' &&
			typeof s.course === 'string' &&
			!!s.sig &&
			typeof s.sig === 'object' &&
			!Array.isArray(s.sig)
	);
	const raw = res?.negatives;
	const negatives: Record<string, string[]> = {};
	if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
		for (const [k, v] of Object.entries(raw)) {
			if (Array.isArray(v)) negatives[k] = v.filter((c): c is string => typeof c === 'string');
		}
	}
	return { sigs, negatives };
}

/** PUT /v1/web/session/:id/course-meta —— 课元数据（只改给出的字段，设过的不被后面的省略抹掉） */
export async function putCourseMeta(
	id: string,
	m: { course_suggest?: string[]; lecture?: string },
	opts: CourseMatchOptions = {}
): Promise<void> {
	await request(`${SEG(id)}/course-meta`, m, { ...base(opts), method: 'PUT' });
}

/** PUT /v1/web/course-neg —— 「这节不是这门课」追加（同对再发服务端去重） */
export async function putCourseNeg(id: string, course: string, opts: CourseMatchOptions = {}): Promise<void> {
	await request('/v1/web/course-neg', { session_id: id, course }, { ...base(opts), method: 'PUT' });
}

/** GET /v1/web/course-pool —— 认课词池（共享池全部贡献 + 本码 WebTerms / sessterms）。
 * 回包形状破了就抛，不装成功 —— 调用方（end-match）拿不到池就回 none。 */
export async function getCoursePool(opts: CourseMatchOptions = {}): Promise<CoursePool> {
	const res = await request<Partial<CoursePool>>('/v1/web/course-pool', undefined, {
		...base(opts),
		method: 'GET'
	});
	const n = res?.n_docs;
	if (typeof n !== 'number' || !Number.isFinite(n) || n < 0 || !res?.df || typeof res.df !== 'object' || Array.isArray(res.df)) {
		throw new Error('词池回包形状不对');
	}
	const df: Record<string, number> = {};
	for (const [k, c] of Object.entries(res.df)) {
		if (typeof c === 'number' && Number.isFinite(c) && c >= 1) df[k] = c;
	}
	return { n_docs: n, df };
}
