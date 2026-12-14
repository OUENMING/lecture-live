// lib/ui/xmas-window.ts —— 圣诞开场「今天该不该自动播」的判据（纯函数，XmasIntro.svelte 用；不看钟、不碰存储）。
// 每年 12-01 到 12-14（Owen 2026-12-14 定，只比月-日、年年生效），每人每年最多自动播 AUTO_MAX 次、一天最多一次。
// ⚠️ 只网页版年年生效：桌面 `xmas/__init__.py` 仍是 2026-11-30 到 12-10 的绝对日期（今年已过，桌面不再播）。

/** 窗口首尾，'MM-DD'（不是完整日期：拿 todayIso() 整串来比会恒不成立） */
export const XMAS_FIRST_MD = '12-01';
export const XMAS_LAST_MD = '12-14';
export const AUTO_MAX = 2;

/**
 * today = 'YYYY-MM-DD'（当地）；played = 存着的「自动播过的日子」逗号串（旧版只存一个日期，同样格式）。
 * 该播 → 返回要存回去的新串（只留今年的日子 + 今天）；不该播 → null。
 */
export function xmasDue(today: string, played: string, reducedMotion: boolean): string | null {
	const md = today.slice(5);
	if (md < XMAS_FIRST_MD || md > XMAS_LAST_MD || reducedMotion) return null;
	const days = played.split(',').filter((x) => x.startsWith(today.slice(0, 4)));
	if (days.includes(today) || days.length >= AUTO_MAX) return null;
	return [...days, today].join(',');
}
