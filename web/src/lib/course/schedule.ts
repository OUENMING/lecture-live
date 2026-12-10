// lib/course/schedule.ts —— 按上课时间猜是哪门课（纯函数，上课页课前回顾 / 起课名候选用）。
// 思路：学生每周同一时间上同一门课；把「同星期几、当地时刻相差 ≤WINDOW_MIN」的过去节按课分组，
// 上过 ≥MIN_COUNT 节才算数；宁可不说、不说错 —— 猜不出就给空。
// 星期几与时刻一律按 IANA 时区用 Intl 取（不用 getDay/getHours，那些只看本机时区，DST 会错）。

export const WINDOW_MIN = 30; // 开课时刻相差 ≤30 分钟算同一时段
export const MIN_COUNT = 2; // 这门课在这个时段至少上过 2 节才算
export const LOOKBACK_DAYS = 70; // 只看最近 70 天（换学期的旧课表不算）
export const MAX_HITS = 3;

export interface PastSession {
	course: string;
	started_at: number; // epoch ms
}

export interface ScheduleHit {
	course: string; // 该组最近一节的原拼写（trim）
	count: number;
	last: number; // 最近一节 started_at
}

const DAY_MS = 86_400_000;

/** 课名归一 = 去掉全部空白 + 小写（与 Worker looseCourseKey 同口径），只用于分组与排序 */
const normKey = (name: string): string => name.replace(/\s+/g, '').toLowerCase();

const formatters = new Map<string, Intl.DateTimeFormat>();
function zoneFmt(zone?: string): Intl.DateTimeFormat {
	const key = zone || Intl.DateTimeFormat().resolvedOptions().timeZone;
	let f = formatters.get(key);
	if (!f) {
		f = new Intl.DateTimeFormat('en-US', {
			timeZone: key,
			weekday: 'short',
			hour: '2-digit',
			minute: '2-digit',
			hourCycle: 'h23'
		});
		formatters.set(key, f);
	}
	return f;
}

/** 当地「星期几 + 当天分钟数」；只在同星期几里比时刻，跨午夜的差不算同一时段 */
function localSlot(ms: number, fmt: Intl.DateTimeFormat): { weekday: string; minute: number } {
	const parts = fmt.formatToParts(ms);
	let weekday = '';
	let hour = '';
	let minute = '';
	for (const p of parts) {
		if (p.type === 'weekday') weekday = p.value;
		else if (p.type === 'hour') hour = p.value;
		else if (p.type === 'minute') minute = p.value;
	}
	return { weekday, minute: Number(hour) * 60 + Number(minute) };
}

/** 同星期几、当地时刻相差 ≤WINDOW_MIN、在 [now-LOOKBACK_DAYS, now) 之内、课名非空的过去节，
 *  按课分组计数；只留 count ≥ MIN_COUNT；排序 count 降序 → last 降序 → 课名升序；最多 MAX_HITS 个。 */
/** 没起名的节在服务器上的占位课名（live/connect.ts）：不算一门课 */
const UNNAMED = '未命名';

export function scheduleMatches(past: readonly PastSession[], now: number, zone?: string): ScheduleHit[] {
	if (!Number.isFinite(now)) return [];
	const fmt = zoneFmt(zone);
	const here = localSlot(now, fmt);
	const cutoff = now - LOOKBACK_DAYS * DAY_MS;
	const groups = new Map<string, { count: number; last: number; display: string }>();
	for (const s of past) {
		if (!s || typeof s !== 'object') continue;
		const name = typeof s.course === 'string' ? s.course.trim() : '';
		const t = s.started_at;
		if (!name || name === UNNAMED || typeof t !== 'number' || !Number.isFinite(t)) continue; // 坏行跳过，不抛
		if (t < cutoff || t >= now) continue; // 只算过去 70 天
		const slot = localSlot(t, fmt);
		if (slot.weekday !== here.weekday || Math.abs(slot.minute - here.minute) > WINDOW_MIN) continue;
		const key = normKey(name);
		const g = groups.get(key);
		if (!g) groups.set(key, { count: 1, last: t, display: name });
		else {
			g.count += 1;
			if (t > g.last) {
				g.last = t; // last 与显示拼写都取最近一节
				g.display = name;
			}
		}
	}
	return [...groups]
		.filter(([, g]) => g.count >= MIN_COUNT)
		.map(([key, g]) => ({ course: g.display, count: g.count, last: g.last, key }))
		.sort((a, b) => b.count - a.count || b.last - a.last || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0))
		.slice(0, MAX_HITS)
		.map(({ course, count, last }) => ({ course, count, last }));
}

/** 课前回顾用：只有「一门课独占」才算有把握 —— hits[0] 存在且（只有它一个，或它的 count 严格大于第二名）。否则 null。 */
export function confidentCourse(hits: readonly ScheduleHit[]): string | null {
	if (!hits.length) return null;
	if (hits.length === 1) return hits[0].course;
	return hits[0].count > hits[1].count ? hits[0].course : null;
}
