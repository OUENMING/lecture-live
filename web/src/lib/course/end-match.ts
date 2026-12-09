// lib/course/end-match.ts —— 下课认课的深模块：词池 → 本节签名 → 存签名 → 拿历史 → 三档判定。
// 全部失败面收在 matchSession 里：任何一步挂了都回 {tier:'none',…}，不抛 ——
// 下课弹窗宁可不建议（用户手起一次名），不能被这个加分项挡住。
// rejectCourse / saveCourseMeta 反过来：它们是用户明确点的动作，失败要抛 ApiError 给界面。
// 三档门槛与签名口径在 decide.ts / signature.ts（留一定案，别在这里另起一套数）。

import { getCoursePool, getSigs, putCourseMeta, putCourseNeg, putSig } from '../api/web-course.ts';
import type { CoursePool } from '../api/web-course.ts';
import type { FetchLike } from '../api/http.ts';
import { decide } from './decide.ts';
import { heardCode } from './naming.ts';
import { signature, type Pool } from './signature.ts';

export interface EndMatch {
	tier: 'guess' | 'ask' | 'none';
	candidates: { course: string; score: number }[];
	reason: string[];
	suggest: string;
}

const NONE = (suggest: string): EndMatch => ({ tier: 'none', candidates: [], reason: [], suggest });

/** 占位课名（与 `lib/live/connect.ts` 的 UNNAMED 是一对）：没起名的节不当候选 */
const UNNAMED = '未命名';

/** 词池的内存缓存：同一次会话（页面不重载）只拉一次，不进 localStorage ——
 * 里面是全体码的共享池子，落盘等于替别人存数据。只在拿到时缓存，失败不缓存（下次下课再试）。 */
let poolCache: CoursePool | null = null;
/** 测试专用：重置词池缓存（生产代码别调） */
export function resetCoursePoolCache(): void {
	poolCache = null;
}

/** df → idf：log(1 + n_docs / df)，与 eval_sigs.py 同式（df ≤ n_docs 恒成立，idf ≥ log 2 > 0） */
function idfPool(pool: CoursePool): Pool {
	const out: Pool = {};
	for (const [t, df] of Object.entries(pool.df)) {
		if (df >= 1) out[t] = Math.log(1 + pool.n_docs / df);
	}
	return out;
}

/** 建议名两级：课上念过的课号优先，否则第一个章节标题，都没有 = '' */
function suggestOf(lines: readonly string[], chapters?: readonly string[]): string {
	const heard = heardCode(lines);
	if (heard.length > 0) return heard[0].code;
	const c = chapters?.[0];
	return typeof c === 'string' ? c.trim() : '';
}

/**
 * 这节课像哪门课。比对在浏览器算（Worker 免费档 10 ms CPU 算不动）：
 * 词池（GET /v1/web/course-pool）→ 本节签名 → PUT sig → GET sigs（去掉本节）→
 * 否定表（只取本节那组）→ decide。只对「已有课名的节」比；
 * 池里此刻还没有本节自己的术语（runner 课后才提），天然就是 P0 的留一口径。
 * suggest 与网络无关，失败路也照给 —— 名字框预填不依赖服务器。
 */
export async function matchSession(o: {
	serverId: string;
	lines: string[];
	chapters?: string[];
	fetch?: FetchLike;
}): Promise<EndMatch> {
	const suggest = suggestOf(o.lines, o.chapters);
	try {
		const pool = poolCache ?? await getCoursePool({ fetch: o.fetch });
		const sig = signature(o.lines, idfPool(pool));
		poolCache = pool;
		await putSig(o.serverId, sig, { fetch: o.fetch });
		const { sigs, negatives } = await getSigs({ fetch: o.fetch });
		const others = sigs
			.filter(
				(s) =>
					s.session_id !== o.serverId &&
					s.course.trim() !== '' &&
					s.course.trim() !== UNNAMED
			)
			.map((s) => ({ course: s.course, sig: s.sig }));
		const d = decide(sig, others, negatives[o.serverId] ?? []);
		return { tier: d.tier, candidates: d.candidates, reason: d.reason, suggest };
	} catch {
		return NONE(suggest);
	}
}

/** 用户点了「不是，这不是那门课」：记进否定表，以后这节不再建议它。失败抛 ApiError。 */
export async function rejectCourse(serverId: string, course: string): Promise<void> {
	await putCourseNeg(serverId, course);
}

/** 存课元数据：弹窗给的候选课（course_suggest）与讲次副标题（lecture）。失败抛 ApiError。 */
export async function saveCourseMeta(
	serverId: string,
	m: { course_suggest?: string[]; lecture?: string }
): Promise<void> {
	await putCourseMeta(serverId, m);
}
