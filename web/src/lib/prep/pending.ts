// lib/prep/pending.ts —— 首页 prep 与上课页之间的「课件文字交接」（2026-12-08 返工，纯模块内存）。
// 为什么有它：课件现在按 session_id 存，而 session_id 要到上课页 `startSession` 之后才有 ——
// 首页 prepare() 抽出的 texts 得先放这儿，上课页拿到 session_id 再 `takePendingTexts()` 取走、
// `uploadMaterials` 上云。**不写 localStorage / sessionStorage**：课件文字敏感、不落盘，
// 刷新页面即弃（课件只是加分项，丢了下次 prep 重跑就有）。
// 取走即清空：两次开课不会把同一批课件传两遍。页面接线（.svelte）由 Claude 做，本模块不带 UI。
import type { PrepText } from './prepare.ts';

/** 只收形状对的（形状不对静默丢 —— 与 upload.ts 的「计数在调用方」不同，这里连计数都不给界面） */
const validTexts = (texts: readonly unknown[]): PrepText[] =>
	texts.filter(
		(t): t is PrepText =>
			!!t && typeof (t as PrepText).name === 'string' && typeof (t as PrepText).text === 'string'
	);

let pending: PrepText[] = [];

/** 存进待传区（浅拷贝、覆盖上次；传 null / undefined / 空数组 = 清空）。 */
export function setPendingTexts(texts: readonly PrepText[] | null | undefined): void {
	pending = validTexts(texts ?? []).map((t) => ({ name: t.name, text: t.text }));
}

/** 取走待传的课件文字（取走即清空；没有 = 空数组，不抛、不回头补）。 */
export function takePendingTexts(): PrepText[] {
	const out = pending;
	pending = [];
	return out;
}
