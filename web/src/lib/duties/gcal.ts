// lib/duties/gcal.ts —— 「加到 Google 日历」链接（次选：.ics 之外的另一条路）。
// `googleCalendarUrl(item, { course })` → 跳 calendar.google.com/render?action=TEMPLATE 的 URL；
// 没日期 → null。浮动本地时间（不写时区后缀 —— Google 按用户自己的日历时区解释）；
// 全天事件 dates=YYYYMMDD/YYYYMMDD（次日起，排他）。

import type { DutyItem, IcsOptions } from './ics';

const ymd = (d: string): string => d.replace(/-/g, '');
const datePlus = (d: string, n: number): string => {
	const t = new Date(`${d}T00:00:00Z`);
	t.setUTCDate(t.getUTCDate() + n);
	return t.toISOString().slice(0, 10);
};
const hms = (time: string): string | null => {
	const m = /^(\d{1,2}):(\d{2})$/.exec(String(time ?? '').trim());
	return m && Number(m[1]) <= 23 && Number(m[2]) <= 59
		? `${String(Number(m[1])).padStart(2, '0')}${m[2]}00` : null;
};

/** `"180000"` → `"190000"`；23 点会进位到次日（浮动本地时间，无时区后缀） */
const hourLater = (date: string, t: string): string => {
	const h = Number(t.slice(0, 2)) + 1;
	return h > 23 ? `${ymd(datePlus(date, 1))}T00${t.slice(2)}` : `${ymd(date)}T${String(h).padStart(2, '0')}${t.slice(2)}`;
};

/** 「一些事儿」一条 → Google 日历的「新建活动」链接；没日期不生成（null）。 */
export function googleCalendarUrl(item: DutyItem, opts: IcsOptions = {}): string | null {
	const date = String(item?.date ?? '');
	if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || Number.isNaN(new Date(`${date}T00:00:00Z`).getTime())) {
		return null;
	}
	const t = hms(item?.time);
	// ⚠️ Google 的 dates 里逗号 / 分号 / 冒号都是分隔符本身，文本字段用 URLSearchParams 整体转义即可
	const dates = t
		? `${ymd(date)}T${t}/${hourLater(date, t)}`
		: `${ymd(date)}/${ymd(datePlus(date, 1))}`;
	const title = String(item?.title ?? '').trim();
	const quote = String(item?.quote ?? '').trim();
	const course = String(opts.course ?? '').trim();
	const q = new URLSearchParams({
		action: 'TEMPLATE',
		text: title || quote || '课堂事项',
		dates,
		...(quote || course ? { details: [course, quote].filter(Boolean).join('\n') } : {})
	});
	return `https://calendar.google.com/calendar/render?${q.toString()}`;
}
