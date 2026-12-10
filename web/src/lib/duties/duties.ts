// lib/duties/duties.ts —— 「一些事儿」页的纯函数：按日期分组、月历。
// 日期一律 "YYYY-MM-DD" 字符串比（服务端给的就是这个形状），不经 Date 的时区换算。
import type { DutyRow } from '../api/web-duties';

export interface DutyGroups {
	/** 今天到这周日 */
	week: DutyRow[];
	/** 下周一以后 */
	later: DutyRow[];
	/** 没说哪天（date 空或服务端没定） */
	undated: DutyRow[];
	/** 日子已经过了，最近的在前 */
	past: DutyRow[];
}

const ISO = /^\d{4}-\d{2}-\d{2}$/;

/** "YYYY-MM-DD" 加 n 天（按 UTC 算，只做日历加法） */
export function addDays(iso: string, n: number): string {
	const d = new Date(`${iso}T00:00:00Z`);
	d.setUTCDate(d.getUTCDate() + n);
	return d.toISOString().slice(0, 10);
}

/** 周一 = 0 … 周日 = 6 */
export function weekdayIdx(iso: string): number {
	return (new Date(`${iso}T00:00:00Z`).getUTCDay() + 6) % 7;
}

const WD = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
export const weekdayName = (iso: string): string => WD[weekdayIdx(iso)];

/** 「12 月 1 日」；跨年才带年份 */
export function dayLabel(iso: string, today: string): string {
	if (!ISO.test(iso)) return '';
	const [y, m, d] = iso.split('-').map(Number);
	return `${y !== Number(today.slice(0, 4)) ? `${y} 年 ` : ''}${m} 月 ${d} 日`;
}

/** 分组；组内保持服务端的顺序（已按 date 升序排好），只有 past 反过来、最近的在前 */
export function groupDuties(rows: readonly DutyRow[], today: string): DutyGroups {
	const sunday = addDays(today, 6 - weekdayIdx(today));
	const g: DutyGroups = { week: [], later: [], undated: [], past: [] };
	for (const r of rows) {
		if (r.undecided || !ISO.test(r.date)) g.undated.push(r);
		else if (r.date < today) g.past.push(r);
		else if (r.date <= sunday) g.week.push(r);
		else g.later.push(r);
	}
	g.past.reverse();
	return g;
}

export interface MonthCell {
	iso: string;
	day: number;
	/** 不是这个月的（补齐首尾周的格子） */
	outside: boolean;
}

/** 这个月的月历：从包含 1 号的那周一，到包含月底的那周日 */
export function monthGrid(today: string): { title: string; weeks: MonthCell[][] } {
	const first = `${today.slice(0, 8)}01`;
	const m = today.slice(0, 7);
	let cur = addDays(first, -weekdayIdx(first));
	const weeks: MonthCell[][] = [];
	do {
		const w: MonthCell[] = [];
		for (let i = 0; i < 7; i++) {
			w.push({ iso: cur, day: Number(cur.slice(8)), outside: cur.slice(0, 7) !== m });
			cur = addDays(cur, 1);
		}
		weeks.push(w);
	} while (cur.slice(0, 7) === m);
	return { title: `${Number(today.slice(5, 7))} 月`, weeks };
}

/** 本地时区的今天，"YYYY-MM-DD" */
export function todayIso(now: Date = new Date()): string {
	const p = (n: number) => String(n).padStart(2, '0');
	return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}
