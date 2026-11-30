// lib/live/loop-guard.ts —— 「复读环」检测：Soniox 陷入自我强化复读时，主动重开一条流。
//
// 为什么（2026-11-30 一位网页用户）：同一节课里 Soniox 在同一条流上越来越多地吐单独一句 "Yeah."
// （每分钟 7→24→100 句，夹在每个碎句之间，共 528 句 / 1032 行的一半；定稿翻译串行，队列被堵 60–90 s）。
// 用同一份录音新开流重放复现不了 —— Soniox 官方 wiki：生成式解码器会陷入自我强化的复读环。
// 对策：整句附和词占比异常 → 结束这条流、新开一条（新 key、解码器状态清零，实测干净 15 分钟）。
//
// 纯状态机：无 DOM、无定时器，时钟由 `now` 注入（与 `autoend` 同一套写法，可毫秒级单测）。
// 判据只吃**定稿英文整句**：「整句只是附和词」沿用 `fillerZh(en) !== null`（lib/translate/filler.ts），
// 句子里夹着 yeah / 问句 "Right?" 都不算 —— 那本来就是正常课堂语言。

import { fillerZh } from '../translate/filler';

export interface LoopGuardOptions {
	/** 墙钟（ms），测试注入 */
	now?: () => number;
	/** 统计窗口（秒）；默认 60 */
	windowS?: number;
	/** 窗口内整句附和词至少几句；默认 12 */
	minCount?: number;
	/** 且占窗口内定稿句数的比例至少多少；默认 0.4 */
	ratio?: number;
	/** 触发后多久不再触发（秒）；默认 300 */
	cooldownS?: number;
}

export interface LoopGuard {
	/** 每来一句定稿英文调一次；`true` = 现在该重开识别流 */
	final(en: string): boolean;
}

interface Hit {
	/** 到达时刻（ms） */
	t: number;
	/** 这句是不是整句附和词 */
	f: boolean;
}

export function createLoopGuard(opts: LoopGuardOptions = {}): LoopGuard {
	const now = opts.now ?? (() => Date.now());
	const windowMs = (opts.windowS ?? 60) * 1000;
	const minCount = opts.minCount ?? 12;
	const ratio = opts.ratio ?? 0.4;
	const cooldownMs = (opts.cooldownS ?? 300) * 1000;

	/** 窗口内的定稿句（时间序，只往后加、从头丢） */
	const hits: Hit[] = [];
	/** 上次触发的时刻；null = 还没触发过 */
	let firedAt: number | null = null;

	return {
		final(en: string): boolean {
			const t = now();
			// 滑出窗口：只留 t-window 之后的（严格早于边界的不算）
			while (hits.length > 0 && (hits[0] as Hit).t <= t - windowMs) hits.shift();
			hits.push({ t, f: fillerZh(en) !== null });

			// 冷却期内照常记账（这样冷却结束时窗口里的现状是真的），只是不触发
			if (firedAt !== null && t - firedAt < cooldownMs) return false;

			let filler = 0;
			for (const h of hits) if (h.f) filler += 1;
			if (filler < minCount) return false;
			if (filler < ratio * hits.length) return false;

			firedAt = t;
			return true;
		}
	};
}
