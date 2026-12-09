// lib/terms/personal.ts —— 个人术语的**合并口径**（纯函数）+ auto 层的本机缓存。
// ⭐ 2026-12-09 返工 C：服务端 /all 只回手写 text + auto 列表（不回合并视图，否则自动词
//    会在用户下一次整段 PUT 时「升格」进手写层：升格后 auto-del 管不到、n 丢、术语本分不出
//    哪些是自动的）。上课取词在这里合：text 在前、auto 按 n 降序、减 auto_del、撞 text 的
//    不重复 —— 口径与服务端 `web-terms-core.personalTerms` **相同**，表驱动测试两边同一组数
//    （tests/terms/personal-cases.json；Worker 侧 server/asr-worker/test-web-terms-auto.mjs
//    读同一份）。改口径要连两边的表一起改。

import type { AutoTerm } from '../api/web-terms';

export type { AutoTerm };

/** 单条 / 条数上限：对齐服务端 `parseTermsText`（TERM_MAX_LEN / TERMS_MAX_LINES） */
const TERM_MAX_LEN = 80;
const TERMS_MAX_LINES = 500;

/** 比较键：大小写 + 折叠空白 —— 与服务端 `termKey` 同式 */
const fold = (t: string): string => t.trim().toLowerCase().replace(/\s+/g, ' ');
/** 控制字符（与服务端 parseTermsText 同一张表） */
const CONTROL = /[\u0000-\u001f\u007f-\u009f]/g;

/**
 * 手写 text → 行：与服务端 `parseTermsText` 同判（拆行 / 去控制字符 / trim / 去空 /
 * **精确**去重保序）。单条超 80 或去重后超 500 条 → **整单拒**（null）—— 服务端那头
 * 这时 text 部分整个为空，合并口径两边要一致就不能各做各的宽容。
 */
function parseText(text: string): string[] | null {
	const seen = new Set<string>();
	const lines: string[] = [];
	for (const raw of text.split(/\r?\n/)) {
		const line = raw.replace(CONTROL, '').trim();
		if (!line) continue;
		if (line.length > TERM_MAX_LEN) return null;
		if (seen.has(line)) continue;
		seen.add(line);
		lines.push(line);
	}
	if (lines.length > TERMS_MAX_LINES) return null;
	return lines;
}

/**
 * 一门课的个人术语：`text`（手写）在前、auto 按 n 降序（同 n 保持进层顺序）、
 * 减 `autoDel`（墓碑）、与 text 撞词（fold）的不重复出现，总数 ≤ 500。
 * `auto` / `autoDel` 没有就当空 —— 旧缓存、旧回包零感知。
 */
export function personalTerms(
	text: string,
	auto?: readonly AutoTerm[] | null,
	autoDel?: readonly string[] | null
): string[] {
	const out = parseText(text) ?? [];
	const seen = new Set(out.map(fold));
	const del = new Set((autoDel ?? []).map(fold));
	const rows = (Array.isArray(auto) ? auto : [])
		.filter((a): a is AutoTerm => !!a && typeof a.en === 'string' && !del.has(fold(a.en)))
		.slice()
		.sort((x, y) => (Number(y?.n) || 0) - (Number(x?.n) || 0));
	for (const a of rows) {
		if (out.length >= TERMS_MAX_LINES) break;
		const k = fold(a.en);
		if (seen.has(k)) continue;
		seen.add(k);
		out.push(a.en);
	}
	return out;
}

// ---- auto 层的本机缓存（服务端只存不改，这里只是镜像一份给上课用）----

/** 缓存键前缀；课名折叠式与 env.ts 的 termKey 同款（那边没 export，双胞胎互相指着改） */
export const AUTO_KEY_PREFIX = 'cl.autoTerms.';
const storeKey = (course: string): string => AUTO_KEY_PREFIX + course.trim().toLowerCase();

/** 该课本机缓存的自动词；没存过 / 读不到 → []（旧缓存兼容：没 auto 字段当空） */
export function autoTerms(course: string): AutoTerm[] {
	try {
		const raw = localStorage.getItem(storeKey(course));
		if (!raw) return [];
		const v = JSON.parse(raw) as unknown;
		if (!Array.isArray(v)) return [];
		return v.filter(
			(a): a is AutoTerm => !!a && typeof (a as AutoTerm).en === 'string' && !!(a as AutoTerm).en
		);
	} catch {
		return [];
	}
}

/** 镜像服务端的 auto 列表（pull 远端赢时调用）；空列表删键，不留空壳 */
export function saveAutoTerms(course: string, rows: readonly AutoTerm[] | null | undefined): void {
	const c = course.trim();
	if (!c) return;
	try {
		const list = rows ?? [];
		if (list.length) localStorage.setItem(storeKey(c), JSON.stringify(list));
		else localStorage.removeItem(storeKey(c));
	} catch {
		/* 存不住照用：下次 pull 再对齐 */
	}
}
