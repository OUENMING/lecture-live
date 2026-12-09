// lib/duties/when.ts —— 一些事儿的「什么时候」那一行（纯函数，上课页卡片与课后页共用）。
// 字段来自 summary.json 的 duties（契约 §5）：date 是 runner 按开课当天推出来的，inferred = 从
// 「next Friday」这类相对说法推算的（不是老师直接说的日期），所以标「推算」；undecided = 说到了时间但推不出哪天。

const WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];

export interface DutyTime {
	date: string;
	time: string;
	inferred: boolean;
	undecided: boolean;
}

/** `{date:'2026-12-15', time:'14:00', inferred:true}` → `12月15日 周一 14:00（推算）`；什么都没有 → 空串 */
export function dutyWhen(d: DutyTime): string {
	const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d.date);
	if (m) {
		const t = new Date(`${d.date}T00:00:00Z`);
		if (!Number.isNaN(t.getTime())) {
			const time = /^\d{2}:\d{2}$/.test(d.time) ? ` ${d.time}` : '';
			return `${Number(m[2])}月${Number(m[3])}日 ${WEEK[t.getUTCDay()]}${time}${d.inferred ? '（推算）' : ''}`;
		}
	}
	return d.undecided ? '说到了时间，没听出是哪天' : '';
}
