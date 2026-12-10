// 网页版的版号 + 更新记录（同桌面 whatsnew 的规矩：每版最多 4 条、每条一句、写用户感得到的变化）。
//
// 版号（Owen 2026-12-02 定要有）：WEB_RELEASES[0].ver 就是当前网页版版号，package.json 的 version 必须一样
// （vite 把它注入成 __CL_VERSION__ → 遥测 ver / X-ClassLive-Version 头；tests/whatsnew.test.ts 钉着）。
// 怎么升：加了用户看得见的新东西 → 中间那位 +1（1.2.0 → 1.3.0）；只修毛病 → 末位 +1（1.2.0 → 1.2.1）。
// 发网页新版时：在最前面加一条，文案先给 Owen 看；同时改 package.json 的 version。
//
// 两处展示：
//   · 弹窗（WhatsNew.svelte）：这台浏览器以前用过、且没看过这一版才弹；第一次来的人不弹（直接记成已看）。
//   · 首页「更新记录」（ReleaseNotes.svelte）：一直在，最新一版摊开，更早的折起来。

export type WebRelease = {
	/** 版号 x.y.z（排序 / 已看记账都按它，同一天发两版也分得开） */
	ver: string;
	/** 发布日（ISO 日期，给 <time datetime> 用） */
	day: string;
	/** 给人看的日期 */
	date: string;
	lines: string[];
	/** 哪几条带「去看看 →」：键是 lines 的下标（从 0 数），值只能是 LINK_ROUTES 里的站内页。不写 = 都不带 */
	links?: Partial<Record<number, LinkRoute>>;
};

/** 更新条目能链去的页（写错路径会 404 —— 类型 + tests/misc/whatsnew.test.ts 双重钉着） */
export const LINK_ROUTES = ['/library', '/duties'] as const;
export type LinkRoute = (typeof LINK_ROUTES)[number];

export const WEB_RELEASES: WebRelease[] = [
	// 12-10 草稿，等 Owen 定稿；发的时候把 day/date 改成发布当天。
	{
		ver: '1.4.0',
		day: '2026-12-10',
		date: '12 月 10 日',
		lines: [
			'[新增] 全新界面：底部控制条，实时总结放进侧栏（按 S 开关）',
			'[新增] 笔记库按课整理以前的笔记，下课会帮你猜这节是哪门课',
			'[新增] 老师说的作业、截止日期会自动记下来，可以一键加进日历',
			'[改进] 中文字幕出得更快；云端没译出来的句子，可以用本机翻译补上'
		],
		links: { 1: '/library', 2: '/duties' }
	},
	{
		ver: '1.3.1',
		day: '2026-12-04',
		date: '12 月 4 日',
		lines: [
			'[改进] 电脑外放声音时，也能实现转录',
			'[修复] 修复了一点点bug'
		]
	},
	{
		ver: '1.3.0',
		day: '2026-12-02',
		date: '12 月 2 日',
		lines: [
			'[修复] 字幕里不再冒出一些莫名其妙的单词，小窗不再一跳一跳',
			'[改进] 刷新页面接回这节课后，刷新前的字幕还在屏幕上',
			'[新增] 课后笔记增加知识导图概念',
			'[修复] 修复了一些 bug'
		]
	},
	{
		ver: '1.2.0',
		day: '2026-12-02',
		date: '12 月 2 日',
		lines: [
			'[修复] 字幕里不再冒出老师没说的「Mm-hm」「Yeah」，小窗不再一跳一跳',
			'[修复] 修复了一些 bug'
		]
	},
	{
		ver: '1.1.0',
		day: '2026-12-02',
		date: '12 月 2 日',
		lines: [
			'[改进] 网断了会自动接回，字幕接着出，不用重开课',
			'[修复] 长课越上越卡：字幕区只排最近的部分，往上翻照样能看全',
			'[修复] 修复了大量 bug'
		]
	},
	{
		ver: '1.0.0',
		day: '2026-12-01',
		date: '12 月 1 日',
		lines: [
			'🎄 提前祝大家圣诞快乐！',
			'[改进] 离开一会儿再回来，不再乱问「还在上课吗」',
			'[新增] 课后页自动补译课上没译出来的句子',
			'[修复] 修复了一些 bug'
		]
	}
];

/** 当前网页版版号 */
export const WEB_VERSION = WEB_RELEASES[0]?.ver ?? '0.0.0';

const SEEN_KEY = 'cl.whatsnew.seen';

/** 加版号之前（12-02 上午）存的是发布日；那时线上只有这两版，按日子换成当时看到的版号 */
const LEGACY_SEEN: Record<string, string> = { '2026-12-01': '1.0.0', '2026-12-02': '1.1.0' };

/** 一次最多摊开几版（同桌面 whatsnew.MAX_VERSIONS / cc-switch EXPANDED_VERSIONS = 3）；更早的不提。 */
export const MAX_VERSIONS = 3;

/** x.y.z 比大小（不是数字的段当 0）；a < b → 负数 */
export function cmpVer(a: string, b: string): number {
	const pa = a.split('.').map((x) => Number(x) || 0);
	const pb = b.split('.').map((x) => Number(x) || 0);
	for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
		const d = (pa[i] ?? 0) - (pb[i] ?? 0);
		if (d) return d;
	}
	return 0;
}

/** 存着的「看过哪版」→ 版号（老格式是日期）；没有 / 认不出 → null */
function seenVer(raw: string | null): string | null {
	if (!raw) return null;
	if (/^\d+\.\d+\.\d+$/.test(raw)) return raw;
	return LEGACY_SEEN[raw] ?? null;
}

/** 该弹的那几版（新的在前，空数组 = 不弹）：上次看过的那版之后的都算（同桌面「已更新到 X」报 (seen, cur]）。
 *  用过的判据：存过通行码或上过课（同 env.ts 的键）。 */
export function pendingReleases(store: Storage | undefined = globalThis.localStorage): WebRelease[] {
	const latest = WEB_RELEASES[0];
	if (!latest || !store) return [];
	try {
		const seen = seenVer(store.getItem(SEEN_KEY));
		if (seen && cmpVer(seen, latest.ver) >= 0) return [];
		const used = Object.keys(store).some((k) => k === 'cl.pass' || k.startsWith('cl.courses') || k.startsWith('cl.terms.'));
		if (!used) {
			store.setItem(SEEN_KEY, latest.ver);
			return [];
		}
		return WEB_RELEASES.filter((r) => !seen || cmpVer(r.ver, seen) > 0).slice(0, MAX_VERSIONS);
	} catch {
		return []; // 无痕 / 禁存储：不弹
	}
}

export function markSeen(ver: string, store: Storage | undefined = globalThis.localStorage): void {
	try {
		store?.setItem(SEEN_KEY, ver);
	} catch {
		/* 存不了就下次再弹一次，无害 */
	}
}

/** `[改进] xxx` → { tag: '改进', text: 'xxx' }；没标签的行（节日问候）tag 为空 */
export function splitTag(line: string): { tag: string; text: string } {
	const m = /^\[(.+?)\]\s*(.*)$/.exec(line);
	return m ? { tag: m[1], text: m[2] } : { tag: '', text: line };
}

/** 第 i 条（从 0 数）的链接；没带、或不是 LINK_ROUTES 里的页 → null（数据写坏了也只是不显示链接） */
export function linkOf(rel: Pick<WebRelease, 'links'>, i: number): LinkRoute | null {
	const href = rel.links?.[i];
	return href && (LINK_ROUTES as readonly string[]).includes(href) ? href : null;
}
