// lib/course/decide.ts —— 三档判定（Horvitz 混合主动：直接归课 / 弹候选问 / 先不动）与未起名分组。
// 门槛是 P0 实测定案（docs/PLAN-web-course-match-20261208.md「P0 结果」）：
//   高档零错 T_act=0.14、M=0.03；中档 T_ask=0.14（= T_act，不设死区：缺口不足但够强的节归中档问候选）。
// 纯函数：others / negatives 全由调用方注入，这一层不知道 Worker 与页面。

import { sharedTerms, similarity, type Sig } from './signature.ts';

/** 高档：最像的课 ≥ T_act 且比第二名高出 ≥ M —— 直接归课，零错门槛（P0） */
export const T_ACT = 0.14;
/** 高档的缺口要求 */
export const M_GAP = 0.03;
/** 中档：≥ T_ask 给 2–3 个候选（P0 定 = T_ACT，缺口不足的节都归这里） */
export const T_ASK = 0.14;

/** 别的节：课名（空串 = 还没起名，判定时跳过）+ 它的签名 */
export interface OtherSession {
	course: string;
	sig: Sig;
}

/** 中档的候选课：课名 + 这节的签名与该课最好一节的相似度 */
export interface Candidate {
	course: string;
	score: number;
}

export type Decision =
	| { tier: 'act'; course: string; candidates: Candidate[]; reason: string[] }
	| { tier: 'ask'; course: null; candidates: Candidate[]; reason: string[] }
	| { tier: 'none'; course: null; candidates: Candidate[]; reason: string[] };

/**
 * 三档判定。negatives = 用户对**这一节**点过「不是 / 不对」的课名（否定表，server 端按 (节, 课) 存），
 * 命中的课整门剔除，不再建议。每门课的得分 = 与该课各节相似度的最大值（P0 同口径）。
 */
export function decide(
	sig: Sig,
	others: readonly OtherSession[],
	negatives: readonly string[] = []
): Decision {
	const neg = new Set(negatives.map((c) => c.trim().toLowerCase()).filter(Boolean));
	type Best = { score: number; sig: Sig };
	const per = new Map<string, Best>();
	for (const o of others) {
		const course = o.course.trim();
		if (!course || neg.has(course.toLowerCase())) continue;
		const s = similarity(sig, o.sig);
		const cur = per.get(course);
		if (!cur || s > cur.score) per.set(course, { score: s, sig: o.sig });
	}
	if (per.size === 0) return { tier: 'none', course: null, candidates: [], reason: [] };
	const rank = [...per.entries()].sort(
		(a, b) => b[1].score - a[1].score || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0)
	);
	const top = rank[0][1].score;
	const second = rank.length > 1 ? rank[1][1].score : 0;
	if (top >= T_ACT && top - second >= M_GAP) {
		// 理由 = 与那门课最好一节共有的前 3 个术语（按 idf 降序）
		return { tier: 'act', course: rank[0][0], candidates: [], reason: sharedTerms(sig, rank[0][1].sig) };
	}
	if (top >= T_ASK) {
		return {
			tier: 'ask',
			course: null,
			candidates: rank.slice(0, 3).map(([course, v]) => ({ course, score: v.score })),
			reason: []
		};
	}
	return { tier: 'none', course: null, candidates: [], reason: [] };
}

/** 未起名的一节：id + 签名（groupUnnamed 的输入） */
export interface UnnamedSession {
	id: string;
	sig: Sig;
}

/** 没起名的课里两两都像的一组（≥3 节才成组）——给这组一个建议名（页面上用） */
export interface UnnamedGroup {
	ids: string[];
	/** 组内最差一对的相似度（成组判据本身，展示「抱团有多紧」用） */
	score: number;
}

/**
 * 低档兜底：没起名的节里，≥3 节两两相似度都 ≥ threshold 的抱成一组。
 * 贪心：按输入序，能整组加入的第一个组就进（与组内全部成员 ≥ threshold）；进不去就开新组。
 * 确定性：同输入同输出；输入按时间序给，组就是时间上连续的簇。
 */
export function groupUnnamed(sessions: readonly UnnamedSession[], threshold = T_ASK): UnnamedGroup[] {
	const groups: { ids: string[]; sigs: Sig[]; min: number }[] = [];
	for (const s of sessions) {
		let placed = false;
		for (const g of groups) {
			let min = g.min;
			let ok = true;
			for (const x of g.sigs) {
				const v = similarity(s.sig, x);
				if (v < threshold) {
					ok = false;
					break;
				}
				if (v < min) min = v;
			}
			if (ok) {
				g.ids.push(s.id);
				g.sigs.push(s.sig);
				g.min = min;
				placed = true;
				break;
			}
		}
		if (!placed) groups.push({ ids: [s.id], sigs: [s.sig], min: 1 });
	}
	return groups
		.filter((g) => g.ids.length >= 3)
		.map((g) => ({ ids: g.ids, score: Math.round(g.min * 1e6) / 1e6 }));
}
