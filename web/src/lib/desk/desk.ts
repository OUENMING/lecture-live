// lib/desk/desk.ts —— 开课台（老用户首页）要的几样东西，全是纯函数：不联网、不看钟（now / zone 由调用方传）。
// ① 今天这个时段像是哪门课（按上课时间猜，同星期几同时段、≥2 节、一门独占才算；猜不准就不猜）
// ② 回顾看哪门课、那行小字怎么写（猜到的写「上节停在这里」，没猜到就老实写「最近一节是」）
// ③ 最近的笔记（≤3 节）、「接下来的事儿」那一列的日期格式

import { confidentCourse, scheduleMatches } from '#lib/course/schedule.ts';
import { isoDate, upcoming } from '#lib/recap/card.ts';

export interface DeskSession {
	session_id: string;
	course: string;
	created_at: string;
	lines_confirmed: number;
	/** 后端加上之前没有（owen-60 12-09：取这节第一章的中文标题） */
	title?: string;
}

export interface Guess {
	course: string;
	/** 「你周二 10 点的课」 */
	why: string;
}

const WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];

/** 当地的年月日、星期、时分（zone 不传 = 这台电脑的时区）；问候语（greet.ts）也用 */
export function parts(ms: number, zone?: string) {
	const f = new Intl.DateTimeFormat('en-US', {
		timeZone: zone,
		year: 'numeric',
		month: 'numeric',
		day: 'numeric',
		weekday: 'short',
		hour: 'numeric',
		minute: 'numeric',
		hourCycle: 'h23'
	});
	const o: Record<string, string> = {};
	for (const p of f.formatToParts(ms)) o[p.type] = p.value;
	const wd = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].indexOf(o.weekday);
	return { y: +o.year, m: +o.month, d: +o.day, wd: WEEK[wd] ?? '', h: +o.hour, min: +o.minute };
}

/** `12 月 1 日`（数字和单位之间有空格，DESIGN.md「字」） */
export function dayLabel(ms: number, zone?: string): string {
	if (!Number.isFinite(ms)) return '';
	const p = parts(ms, zone);
	return `${p.m} 月 ${p.d} 日`;
}

/** 课表上的钟点：开课按钮常常晚按几分钟，取最近的半点 → `10 点` / `10:30 `（数字后留空格再接「的」） */
function clock(h: number, min: number): string {
	const t = Math.round((h * 60 + min) / 30) * 30;
	const hh = Math.floor(t / 60) % 24;
	return t % 60 ? `${hh}:30 ` : `${hh} 点`;
}

/** 按上课时间猜今天这节是哪门课；猜不准（没有一门独占这个时段）→ null，界面就不预选 */
export function guessCourse(sessions: readonly DeskSession[], now: number, zone?: string): Guess | null {
	const past = sessions.map((s) => ({ course: s.course, started_at: Date.parse(s.created_at) }));
	const hits = scheduleMatches(past, now, zone);
	const course = confidentCourse(hits);
	if (!course) return null;
	const hit = hits.find((h) => h.course === course);
	if (!hit) return null;
	const p = parts(hit.last, zone);
	return { course, why: `你${p.wd} ${clock(p.h, p.min)}的课` };
}

/** 一节课的开课时刻（ms） */
export const started = (s: DeskSession): number => Date.parse(s.created_at);
/** 算数的一节：有确认过的字幕、开课时刻读得出来（空节、坏行不算）。问候语和回顾共用这一份口径 */
export const real = (s: DeskSession): boolean => !!s && s.lines_confirmed > 0 && Number.isFinite(started(s));

/** 回顾看哪门课：选中的 > 猜到的 > 最近一节有课名的；都没有 → null（开课台左边就只放开课） */
export function recapCourse(chosen: string, guess: Guess | null, sessions: readonly DeskSession[]): string | null {
	if (chosen.trim()) return chosen.trim();
	if (guess) return guess.course;
	const named = sessions.filter((s) => real(s) && s.course.trim()).sort((a, b) => started(b) - started(a));
	return named[0]?.course.trim() ?? null;
}

/** 回顾上面那行小字：猜到 / 选了的课写「上节停在这里」，否则写「最近一节是」—— 不把别的课说成「上节」 */
export function recapLabel(course: string, day: string, sure: boolean): string {
	const when = day ? `，${day}` : '';
	// course 为空 = 课名已经是下面的大标题了，小字不再重复
	if (sure) return `${course ? `${course} ` : ''}上节停在这里${when}`;
	return course ? `最近一节是 ${course}${when}` : `最近一节${when}`;
}

export interface RecentNote {
	id: string;
	course: string;
	title: string;
	day: string;
}

/** 最近的笔记：有字幕的节，新的在前，≤n 节；没起名的写「没起名的课」 */
export function recentNotes(sessions: readonly DeskSession[], n = 3, zone?: string): RecentNote[] {
	return sessions
		.filter(real)
		.sort((a, b) => started(b) - started(a))
		.slice(0, n)
		.map((s) => ({
			id: s.session_id,
			course: s.course.trim() || '没起名的课',
			title: (s.title ?? '').trim(),
			day: dayLabel(started(s), zone)
		}));
}

export interface DeskDuty {
	title: string;
	/** 日期那格的大数字（`11`）；没日期 = '' */
	num: string;
	/** 大数字下面那行（`周五`）；没日期写 recap 里原来的说法 */
	sub: string;
	/** 服务端原样的中文：考试 / 作业截止 / 调课 / 其他（duty.py TYPES） */
	type: string;
	/** "YYYY-MM-DD"；没日期 = ''（问候语判「今天 / 明天截止」用） */
	date: string;
}

/** 「接下来的事儿」：照 recap 的 14 天窗口过滤，有日期的按日期排、没日期的排后面，≤max 条 */
export function deskDuties(raw: unknown, today: string, max = 3): DeskDuty[] {
	return upcoming(raw, today)
		.map((x) => {
			const d = isoDate(x.date);
			const t = d ? new Date(`${d}T12:00:00Z`) : null;
			return {
				key: d ?? '9999',
				date: d ?? '',
				title: String(x.title ?? '').trim(),
				type: String(x.type ?? '').trim(),
				num: t ? String(t.getUTCDate()) : '',
				sub: t ? WEEK[t.getUTCDay()] : String(x.when ?? '').trim() || '日期没定'
			};
		})
		.filter((x) => x.title)
		.sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0))
		.slice(0, max)
		.map(({ key: _k, ...rest }) => rest);
}
