// lib/desk/greet.ts —— 开课台顶上的问候语（2026-12-14，Owen：「像 Claude 那样的问候语，带上猜到的课和分析到的东西」）。
// 纯函数：不联网、不看钟（now / zone 由调用方传），同样的输入永远同样的话 —— 刷新不会换一句。
// 两行：hello = 「晚上好，小明」（按当地钟点分五段；没昵称就只问好）；line = 一句**有数据撑着**的话，
// 按下面的先后取第一条成立的。每句都只说查得到的事实，不假装关心（NN/g 2026-01「Humanizing AI Is a Trap」）；
// 已经在开课台别处显示的（上节要点、没听懂几处）不在这里重复。

import { addDays } from '../time.ts';
import { parts, type DeskDuty, type DeskSession, type Guess } from './desk.ts';

export interface GreetInput {
	now: number;
	zone?: string;
	nick: string | null;
	/** null = 列表还没拿到：只给 hello，line 留空（界面先占住那一行的高度） */
	sessions: readonly DeskSession[] | null;
	guess: Guess | null;
	/** 「接下来的事儿」（已按 14 天窗口过滤、排好序） */
	duties: readonly DeskDuty[];
	/** listSessions 一次拿的上限：拿满了说明可能还有更早的，「第几节」这种总数就不说 */
	pageLimit?: number;
}

export interface Greeting {
	hello: string;
	line: string;
	/** 这句是哪条规则出的（测试与遥测用；界面不显示） */
	why: 'loading' | 'now' | 'due' | 'today' | 'back' | 'weekend' | 'week' | 'first' | 'ask';
}

const DAY = 86400000;
/** 多久没上课算「好久不见」 */
export const BACK_DAYS = 14;

/** 当地日期 → 天号（同一天同一个数，跨夏令时不漂） */
function dayNo(ms: number, zone?: string): number {
	const p = parts(ms, zone);
	return Date.UTC(p.y, p.m - 1, p.d) / DAY;
}

function hello(h: number, nick: string | null): string {
	// [起始钟点, 说法]，从晚往早找第一个 ≤ h 的；23 点以后和 5 点以前都是「夜深了」
	const slots: [number, string][] = [[23, '夜深了'], [18, '晚上好'], [13, '下午好'], [11, '中午好'], [5, '早上好']];
	const w = slots.find(([from]) => h >= from)?.[1] ?? '夜深了';
	return nick ? `${w}，${nick}` : w;
}

const started = (s: DeskSession): number => Date.parse(s.created_at);
const real = (s: DeskSession): boolean => s.lines_confirmed > 0 && Number.isFinite(started(s));

export function greet(o: GreetInput): Greeting {
	const p = parts(o.now, o.zone);
	const hi = hello(p.h, o.nick?.trim() || null);
	if (!o.sessions) return { hello: hi, line: '', why: 'loading' };

	const all = o.sessions.filter(real).sort((a, b) => started(b) - started(a));
	const complete = all.length < (o.pageLimit ?? 50);
	const today = dayNo(o.now, o.zone);
	// 周一开头的一周（Date.UTC 天号 0 = 1970-01-01 周四）
	const weekStart = today - ((today + 3) % 7);
	const days = all.map((s) => dayNo(started(s), o.zone));
	const nToday = days.filter((d) => d === today).length;
	const nWeek = days.filter((d) => d >= weekStart && d <= today).length;
	const nLast = days.filter((d) => d >= weekStart - 7 && d < weekStart).length;

	// ① 这个时段像是哪门课：直接说「该上了」；列表是全的就说这是第几节
	if (o.guess) {
		const n = all.filter((s) => s.course.trim() === o.guess!.course).length;
		return { hello: hi, line: complete ? `该上 ${o.guess.course} 了，这是第 ${n + 1} 节。` : `该上 ${o.guess.course} 了。`, why: 'now' };
	}
	// ② 今天 / 明天有截止或考试
	const isoToday = `${p.y}-${String(p.m).padStart(2, '0')}-${String(p.d).padStart(2, '0')}`;
	for (const [d, word] of [
		[isoToday, '今天'],
		[addDays(isoToday, 1), '明天']
	] as const) {
		const hit = o.duties.find((x) => x.date === d);
		if (hit) return { hello: hi, line: `${word}${hit.type === 'exam' ? '考试' : ''}：${hit.title}。`, why: 'due' };
	}
	// ③ 第一次来
	if (!all.length) return { hello: hi, line: '第一节课？在下面填个课名就能开始。', why: 'first' };
	// ④ 今天已经上过
	if (nToday) return { hello: hi, line: `今天已经上了 ${nToday} 节课，笔记在右边。`, why: 'today' };
	// ⑤ 好久没来
	const gap = today - days[0];
	if (gap >= BACK_DAYS) {
		const q = parts(started(all[0]), o.zone);
		return { hello: hi, line: `好久不见，上次上课是 ${q.m} 月 ${q.d} 日。`, why: 'back' };
	}
	// ⑥ 周末：这周上了几节
	const wd = (today + 4) % 7; // 0 = 周日
	if ((wd === 0 || wd === 6) && nWeek) return { hello: hi, line: `这周上了 ${nWeek} 节课，笔记都在笔记库。`, why: 'weekend' };
	// ⑦ 平日：这周已经上了几节（比上周多才提上周）
	if (nWeek >= 2) {
		const more = nWeek - nLast;
		return { hello: hi, line: `这周已经上了 ${nWeek} 节${more > 0 && nLast > 0 ? `，比上周多 ${more} 节` : ''}。`, why: 'week' };
	}
	return { hello: hi, line: '今天上哪门课？', why: 'ask' };
}
