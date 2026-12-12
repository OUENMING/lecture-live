// 开课前就判断浏览器能不能用（E5）：第一版只承诺电脑上的 Chrome / Edge。
// `?ua=safari|firefox|mobile` 只给设计稿预览出错状态用。
// 通行码的读写已搬到 `lib/api/identity.ts`（请求头与安装号要跟它在一处），这里只 re-export ——
// 现有调用方（`routes/+page.svelte`）不用改。

import { passcode } from './api/identity';
import { isServerSessionId } from './api/http';
import * as storage from './store/local';

export type BrowserVerdict = 'ok' | 'other' | 'mobile';

export function browserVerdict(): BrowserVerdict {
	if (typeof navigator === 'undefined') return 'ok';
	const forced = new URLSearchParams(location.search).get('ua');
	if (forced === 'mobile') return 'mobile';
	if (forced === 'safari' || forced === 'firefox') return 'other';

	const ua = navigator.userAgent;
	const uad = (navigator as Navigator & { userAgentData?: { mobile: boolean; brands: { brand: string }[] } })
		.userAgentData;
	const mobile = uad?.mobile ?? /Android|iPhone|iPad|Mobile/i.test(ua);
	if (mobile) return 'mobile';
	const brands = uad?.brands.map((b) => b.brand).join(' ') ?? ua;
	const chromium = /Google Chrome|Microsoft Edge|Chrome\/|Edg\//.test(brands) && !/OPR\/|Firefox/.test(ua);
	// 置顶小窗靠 Document Picture-in-Picture，只有 Chromium 116+ 有
	const pip = 'documentPictureInPicture' in globalThis;
	return chromium && pip ? 'ok' : 'other';
}

const COURSE_KEY = 'cl.courses';

export const recentCourses = (): string[] => storage.getJSON<string[]>(COURSE_KEY, []);
export function rememberCourse(c: string): void {
	storage.setJSON(COURSE_KEY, [c, ...recentCourses().filter((x) => x !== c)].slice(0, 6));
}

// 通行码：真正读写住在 `lib/api/identity.ts`（与安装号、请求头同一处，老键名不变）
export const hasPass = (): boolean => passcode.get() !== '';
export const savePass = (p: string): void => passcode.set(p);

// 术语表（A9 最简版）：每门课一份，存本机；一行一个术语，`#` 开头是注释（与桌面 glossary/<课号>.txt 同格式）
// 课名可以为空（2026-11-19 起课名可课后填）：空课名的术语存进草稿键 `cl.terms.__next`，
// 下课命名时用 `mergeTermsInto` 并进那门课、再 `clearDraftTerms()`。
export const DRAFT_TERMS_KEY = 'cl.terms.__next';
/** 同一门课的判等口径（首尾空格、大小写不算不同）：本机按课存的键、课名比较都用它 */
export const courseKey = (course: string): string => course.trim().toLowerCase();
const termKey = (course: string) => {
	const c = courseKey(course);
	return c ? `cl.terms.${c}` : DRAFT_TERMS_KEY;
};
export const termsText = (course: string): string => storage.get(termKey(course)) ?? '';
/** 存不住也能上课，只是没有术语 */
export function saveTerms(course: string, text: string): void {
	if (text.trim()) storage.set(termKey(course), text);
	else storage.remove(termKey(course));
}
/**
 * 合并去重用的解析：只去注释 / 空行 / 单条超长 / 重复，**不截条数**。
 * 2026-12-02 为什么单独一个：展示用的 100 条上限（`parseTerms`）不是存储上限 —— 服务端允许 500 条，
 * 拿它取 `have` 再整体覆写，超过 100 条的那门课改名时会把第 101 条以后静默删掉（本机先丢，再推回云端也丢）。
 */
function parseTermsRaw(text: string, maxLen: number = TERM_MAX_LEN): string[] {
	const seen = new Set<string>();
	const out: string[] = [];
	for (const raw of text.split(/\r?\n/)) {
		const t = raw.trim();
		if (!t || t.startsWith('#') || t.length > maxLen) continue;
		const k = t.toLowerCase();
		if (seen.has(k)) continue;
		seen.add(k);
		out.push(t);
	}
	return out;
}
/** 把 text 里的术语并进该课已存的术语：去重（不分大小写）保序，返回新加了几个；空课名不写 */
export function mergeTermsInto(course: string, text: string): number {
	if (!course.trim()) return 0;
	// 已存的按旧上限 200 读：这里是整体覆写，按 80 读会把用户以前存的 81–200 字那几条从本机删掉（12-02 审查）。
	// 新并进来的才按 80 卡，保证新增的每条都推得上云。
	const have = parseTermsRaw(termsText(course), STORED_MAX_LEN);
	const seen = new Set(have.map((t) => t.toLowerCase()));
	const added: string[] = [];
	for (const t of parseTermsRaw(text)) {
		const k = t.toLowerCase();
		if (seen.has(k)) continue;
		seen.add(k);
		added.push(t);
	}
	if (added.length) saveTerms(course, [...have, ...added].join('\n'));
	return added.length;
}
export const clearDraftTerms = (): void => storage.remove(DRAFT_TERMS_KEY);
/** 界面上显示课名的地方都走这里：没命名就说「未命名的课」，不留空白 */
export const courseLabel = (course: string): string => course.trim() || '未命名的课';
/** 1.3.0 之前本机单条上限（已存的数据可能有这么长；合并覆写时不能按新上限删掉） */
const STORED_MAX_LEN = 200;
/** 单条术语上限：对齐服务端 `web-terms-core.js` 的 `TERM_MAX_LEN`（超一条整段 400） */
export const TERM_MAX_LEN = 80;
/** 解析成术语列表：去注释、去空行、去重、单条 ≤80 字（= 服务端 `TERM_MAX_LEN`）、最多 100 条（展示用，不是存储上限） */
export function parseTerms(text: string): string[] {
	const seen = new Set<string>();
	const out: string[] = [];
	for (const raw of text.split(/\r?\n/)) {
		const t = raw.trim();
		// 2026-12-02 上限从 200 收到 80：服务端 80 且整段拒（400 bad_body），本地能存能显示却永远推不上云
		if (!t || t.startsWith('#') || t.length > TERM_MAX_LEN) continue;
		const k = t.toLowerCase();
		if (seen.has(k)) continue;
		seen.add(k);
		out.push(t);
		if (out.length >= 100) break;
	}
	return out;
}

// 本机会话 → 服务器会话号：开课时 live/sync 记下（刷新后靠它续推，不重开一节）；课后页 / 课库 / 改课名补发都按它找服务器那节。
// 读出来的形状不对当没有（服务器会话号永远是 `s_` + 12 位十六进制）。
const srvKey = (local: string) => `cl.srv.${local}`;
export function serverIdOf(local: string): string | null {
	const v = storage.get(srvKey(local));
	return isServerSessionId(v) ? v : null;
}
/** 记下（或 null = 忘掉：服务器那边已经没有这节了） */
export function linkServerId(local: string, srv: string | null): void {
	if (srv) storage.set(srvKey(local), srv);
	else storage.remove(srvKey(local));
}

// 这节课实际用过的个人术语快照（一行一个）：课名课后才定，命名时靠它把本节术语并进那门课；用一次就删。
// 存不住只影响「课后并术语」这一步。
const sessTermsKey = (sid: string) => `cl.sessterms.${sid}`;
export const sessionTermsOf = (sid: string): string => storage.get(sessTermsKey(sid)) ?? '';
export function saveSessionTerms(sid: string, text: string): void {
	if (text.trim()) storage.set(sessTermsKey(sid), text);
	else storage.remove(sessTermsKey(sid));
}

// 「没听懂」标记：按会话存本机（句子序号列表），课后页高亮、导出时带 ❓
const markKey = (sid: string) => `cl.marks.${sid}`;
export function marksOf(sid: string): number[] {
	const v = storage.getJSON<unknown>(markKey(sid), []);
	return Array.isArray(v) ? v.filter((x): x is number => Number.isInteger(x)) : [];
}
export function saveMarks(sid: string, seqs: number[]): void {
	storage.setJSON(markKey(sid), seqs);
}
/** 「删除这台电脑上的全部记录」：标记跟字幕一起清 */
export function clearLocalMarks(): void {
	for (const k of storage.keys('cl.marks.')) storage.remove(k);
}
