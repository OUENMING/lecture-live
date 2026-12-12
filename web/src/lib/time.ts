// 时间与日期：显示格式 + 纯日历加法（不碰时钟，「现在」都由调用方给）。网页各页共用这一份，别再各写一个 padStart。
// 日期一律 `YYYY-MM-DD`：本地时区的「哪一天」用 todayIso，日历加减用 addDays（按 UTC 算，不受夏令时影响）。

const p2 = (n: number) => String(n).padStart(2, '0');

/** 秒 → `MM:SS`（开课后第几分几秒；超过 99 分钟照写三位分钟）。负数 / 非数按 0 */
export function mmss(seconds: number): string {
	const t = Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
	return `${p2(Math.floor(t / 60))}:${p2(Math.floor(t % 60))}`;
}

/** 本地时区的「哪一天」，`YYYY-MM-DD`：不给就是今天；给时刻（Date 或 epoch ms）就是那一刻在本地是哪天。
 *  ⚠️ 别用 `toISOString().slice(0, 10)` 取「哪天」—— 那是 UTC 的日子，北京早上 8 点前的课会落到前一天 */
export function todayIso(now: Date | number = new Date()): string {
	const d = typeof now === 'number' ? new Date(now) : now;
	return `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
}

/** `YYYY-MM-DD` 加 n 天（只做日历加法） */
export function addDays(iso: string, n: number): string {
	const d = new Date(`${iso}T00:00:00Z`);
	d.setUTCDate(d.getUTCDate() + n);
	return d.toISOString().slice(0, 10);
}
