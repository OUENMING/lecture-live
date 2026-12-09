// lib/course/decide.ts —— 三档判定（只猜一门 / 给候选问 / 先不动）与未起名分组。
// 门槛是留一实测定案（docs/PLAN-web-course-match-20261208.md「P0 结果」）：
//   T_ASK=0.14 存候选（前 3）；T_GUESS=0.22 + M_GUESS=0.02 弹窗只猜一门（猜中率 ≥ 90% 里覆盖最大）。
// 纯函数：others / negatives 全由调用方注入，这一层不知道 Worker 与页面。
// **跳过后永不自动归课**：这里只产建议（guess / ask / none），归不归课只由用户点。

import { sharedTerms, similarity, type Sig } from './signature.ts';

/** ask 档：最像的课 ≥ T_ASK → 弹窗给 2–3 个候选 */
export const T_ASK = 0.14;
/** guess 档：最像的课 ≥ T_GUESS 且比第二名高出 ≥ M_GUESS → 弹窗只猜一门 */
export const T_GUESS = 0.22;
export const M_GUESS = 0.02;

/** 别的节：课名（空串 = 还没起名，判定时跳过）+ 它的签名 */
export interface OtherSession {
	course: string;
	sig: Sig;
}

/** 候选课：课名 + 这节的签名与该课最好一节的相似度 */
export interface Candidate {
	course: string;
	score: number;
}

export type Decision =
	| { tier: 'guess'; candidates: Candidate[]; reason: string[] }
	| { tier: 'ask'; candidates: Candidate[]; reason: string[] }
	| { tier: 'none'; candidates: Candidate[]; reason: string[] };

/**
 * 三档判定。negatives = 用户对**这一节**点过「不是 / 不对」的课名（否定表，server 端按 (节, 课) 存），
 * 命中的课整门剔除，不再建议。每门课的得分 = 与该课各节相似度的最大值（P0 同口径）。
 * guess：candidates 只有那一门，reason = 双方共有的前 3 个术语；ask：candidates 前 3 名带分数；
 * none：不提。猜错只是多点一下，guess 的门槛按「只猜一门时猜中率 ≥ 90%」定（P0）。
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
	if (per.size === 0) return { tier: 'none', candidates: [], reason: [] };
	const rank = [...per.entries()].sort(
		(a, b) => b[1].score - a[1].score || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0)
	);
	const top = rank[0][1].score;
	const second = rank.length > 1 ? rank[1][1].score : 0;
	if (top >= T_GUESS && top - second >= M_GUESS) {
		// 理由 = 与那门课最好一节共有的前 3 个术语（按 idf 降序）
		return {
			tier: 'guess',
			candidates: [{ course: rank[0][0], score: top }],
			reason: sharedTerms(sig, rank[0][1].sig)
		};
	}
	if (top >= T_ASK) {
		return {
			tier: 'ask',
			candidates: rank.slice(0, 3).map(([course, v]) => ({ course, score: v.score })),
			reason: []
		};
	}
	return { tier: 'none', candidates: [], reason: [] };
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
 * none 档兜底：没起名的节里，≥3 节两两相似度都 ≥ threshold 的抱成一组。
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
