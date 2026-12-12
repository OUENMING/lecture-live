// 时间的显示格式（只格式化，不碰时钟）：网页各页共用这一份，别再各写一个 padStart。

const p2 = (n: number) => String(n).padStart(2, '0');

/** 秒 → `MM:SS`（开课后第几分几秒；超过 99 分钟照写三位分钟）。负数 / 非数按 0 */
export function mmss(seconds: number): string {
	const t = Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
	return `${p2(Math.floor(t / 60))}:${p2(Math.floor(t % 60))}`;
}

/** 本地时区的今天，`YYYY-MM-DD` */
export function todayIso(now: Date = new Date()): string {
	return `${now.getFullYear()}-${p2(now.getMonth() + 1)}-${p2(now.getDate())}`;
}
