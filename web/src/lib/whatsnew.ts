// 网页版的「更新了什么」卡（同桌面 whatsnew 的规矩：每版最多 4 条、每条一句、写用户感得到的变化）。
// 发网页新版时：在 WEB_RELEASES 最前面加一条（id 用日期，字典序 = 时间序），文案先给 Owen 看。
// 谁会看到：这台浏览器以前用过（存过通行码或上过课）、且没看过这一版。第一次来的人不弹——
// 他没见过旧版，「更新了」对他没意义；直接记成已看。

export type WebRelease = { id: string; date: string; lines: string[] };

export const WEB_RELEASES: WebRelease[] = [
	{
		id: '2026-12-02',
		date: '12 月 2 日',
		lines: [
			'[改进] 网断了会自动接回，字幕接着出，不用重开课',
			'[修复] 长课越上越卡：字幕区只排最近的部分，往上翻照样能看全',
			'[修复] 修复了大量 bug'
		]
	},
	{
		id: '2026-12-01',
		date: '12 月 1 日',
		lines: [
			'🎄 提前祝大家圣诞快乐！',
			'[改进] 离开一会儿再回来，不再乱问「还在上课吗」',
			'[新增] 课后页自动补译课上没译出来的句子',
			'[修复] 修复了一些 bug'
		]
	}
];

const SEEN_KEY = 'cl.whatsnew.seen';

/** 一次最多摊开几版（同桌面 whatsnew.MAX_VERSIONS / cc-switch EXPANDED_VERSIONS = 3）；更早的不提。 */
export const MAX_VERSIONS = 3;

/** 该弹的那几版（新的在前，空数组 = 不弹）：上次看过的那版之后的都算（同桌面「已更新到 X」报 (seen, cur]）。
 *  用过的判据：存过通行码或上过课（同 env.ts 的键）。 */
export function pendingReleases(): WebRelease[] {
	const latest = WEB_RELEASES[0];
	if (!latest) return [];
	try {
		const seen = localStorage.getItem(SEEN_KEY);
		if (seen && seen >= latest.id) return [];
		const used = Object.keys(localStorage).some((k) => k === 'cl.pass' || k.startsWith('cl.courses') || k.startsWith('cl.terms.'));
		if (!used) {
			localStorage.setItem(SEEN_KEY, latest.id);
			return [];
		}
		return WEB_RELEASES.filter((r) => !seen || r.id > seen).slice(0, MAX_VERSIONS);
	} catch {
		return []; // 无痕 / 禁存储：不弹
	}
}

export function markSeen(id: string): void {
	try {
		localStorage.setItem(SEEN_KEY, id);
	} catch {
		/* 存不了就下次再弹一次，无害 */
	}
}

/** `[改进] xxx` → { tag: '改进', text: 'xxx' }；没标签的行（节日问候）tag 为空 */
export function splitTag(line: string): { tag: string; text: string } {
	const m = /^\[(.+?)\]\s*(.*)$/.exec(line);
	return m ? { tag: m[1], text: m[2] } : { tag: '', text: line };
}
