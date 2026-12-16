// lib/recap/card.ts —— `recap.card()`（桌面 recap.py）的 TS 版：课前回顾数据 → 界面要的行。
// ⭐ 与 Python 同一套过滤（判据两边都要过同一批样例）：每块上限、stars 不带数字、
//   「临近的一些事儿」按今天过滤（upcoming）、空的块就是空数组（UI 据此整行不画）。
// 纯函数：坏形状不炸，字段收窄成字符串；不联网、不看钟（「今天」由调用方传进来）。

import { addDays } from '../time';
import { asSessionRef, type SessionRef } from '../record/ref';

export const POINTS_MAX = 6;
export const STARS_MAX = 3;
export const OPEN_MAX = 2;
export const DUTIES_MAX = 3;
export const TODAY_MAX = 2;
/** 「临近的一些事儿」只看未来这么多天（期末那种两个月后的不进回顾的行） */
export const DUTIES_WINDOW_DAYS = 14;
/** 没日期的条目最多随课传几次（不知道远近，不给上限会永远留着） */
export const DUTIES_CARRY_MAX = 2;

/** 一条「一些事儿」（recap.json duties 的行） */
export interface RecapDuty {
	type: string;
	title: string;
	when: string;
	date?: string;
	carry?: number;
	[key: string]: unknown;
}

/** 一个要点。`ref` = 上节里讲它的第一句原话（runner 挑的，R1 收尾 12-16）；老回顾 / 挑不出 = null，界面不给链接 */
export interface RecapPoint {
	name: string;
	explain: string;
	ref: SessionRef | null;
}

export interface RecapCard {
	course: string;
	date: string;
	points: RecapPoint[];
	stars: string[];
	open: string[];
	duties: { type: string; title: string; when: string }[];
	today: string[];
}

const flat = (v: unknown): string => String(v ?? '').replace(/\s+/g, ' ').trim();
const noDigits = (s: string): boolean => !/[0-9]/.test(s);

/** `"2026-10-16"` → 日期；认不出（含空串）→ null（当"没日期"，不是丢掉） */
export function isoDate(v: unknown): string | null {
	const s = String(v ?? '').trim();
	if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return null;
	const t = new Date(`${s}T00:00:00Z`);
	return Number.isNaN(t.getTime()) ? null : s;
}

/**
 * 「临近的一些事儿」按今天过滤（与 recap.upcoming 同一套规则）：
 * ① 有日期的只在 `[今天, 今天+14 天]` 之内（过去的不跟着一节节传下去）；
 * ② 没日期的留，但 `carry` 到上限就丢；
 * ③ 不知道今天是哪天（day = null）→ 日期一条都不过滤（宁可多留，不要错杀），carry 照旧。
 * ⚠️ carry 上限只约束**没有可用日期**的条目（窗口内的考试不许因为传了几次就被丢）。
 */
export function upcoming(duties: unknown, day: string | null): RecapDuty[] {
	const horizon = day ? addDays(day, DUTIES_WINDOW_DAYS) : null;
	const out: RecapDuty[] = [];
	for (const x of Array.isArray(duties) ? duties : []) {
		if (!x || typeof x !== 'object') continue;
		const d = isoDate((x as RecapDuty).date);
		if (day && d) {
			if (d < day || d > (horizon as string)) continue;
		} else {
			// 没日期（或认不出日期）/ 不知道今天 → 只受 carry 上限管
			if (Number((x as RecapDuty).carry ?? 0) >= DUTIES_CARRY_MAX) continue;
		}
		out.push(x as RecapDuty);
	}
	return out;
}

/** 数据 → 界面要的行。**纯函数**：「没有就不显示」的唯一定义点 —— 空块就是空数组。 */
export function card(
	data: unknown,
	opts: { day?: string | null } = {}
): RecapCard {
	const d = (data && typeof data === 'object' ? data : {}) as Record<string, unknown>;
	const day = opts.day === undefined ? null : opts.day;

	const points: RecapPoint[] = [];
	for (const p of Array.isArray(d.points) ? d.points : []) {
		if (!p || typeof p !== 'object') continue;
		const o = p as Record<string, unknown>;
		const name = flat(o.name);
		const refs = Array.isArray(o.refs) ? o.refs : [];
		if (name) points.push({ name, explain: flat(o.explain), ref: asSessionRef(refs[0]) });
	}
	const stars = (Array.isArray(d.stars) ? d.stars : []).map(flat)
		.filter((s) => s && noDigits(s)).slice(0, STARS_MAX);
	const open = (Array.isArray(d.open) ? d.open : []).map(flat)
		.filter(Boolean).slice(0, OPEN_MAX);
	const duties: { type: string; title: string; when: string }[] = [];
	for (const x of upcoming(d.duties, day)) {
		const title = flat(x.title);
		if (title) duties.push({ type: flat(x.type), title, when: flat(x.when) });
	}
	const today = (Array.isArray(d.today) ? d.today : []).map(flat)
		.filter(Boolean).slice(0, TODAY_MAX);
	return {
		course: flat(d.course),
		date: flat(d.date),
		points: points.slice(0, POINTS_MAX),
		stars,
		open,
		duties: duties.slice(0, DUTIES_MAX),
		today
	};
}
