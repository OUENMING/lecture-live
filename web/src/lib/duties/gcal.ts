// lib/duties/gcal.ts —— 「加到 Google 日历」链接（次选：.ics 之外的另一条路）。
// `googleCalendarUrl(item, { course })` → 跳 calendar.google.com/render?action=TEMPLATE 的 URL；
// 没日期 → null。浮动本地时间（不写时区后缀 —— Google 按用户自己的日历时区解释）；
// 全天事件 dates=YYYYMMDD/YYYYMMDD（次日起，排他）。

import { eventSpan, type DutyItem, type IcsOptions } from './ics';

/** 「一些事儿」一条 → Google 日历的「新建活动」链接；没日期不生成（null）。 */
export function googleCalendarUrl(item: DutyItem, opts: IcsOptions = {}): string | null {
	const span = eventSpan(item);
	if (!span) return null;
	// ⚠️ Google 的 dates 里逗号 / 分号 / 冒号都是分隔符本身，文本字段用 URLSearchParams 整体转义即可
	const dates = `${span.start}/${span.end}`;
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
