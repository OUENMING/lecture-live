// lib/live/back-ask.ts —— 「离开回来要不要问还在不在上课」的判据（纯状态机，不碰 DOM / 定时器）。
//
// 为什么有它（2026-11-30 boluo 第 1 节）：11-26 版只看「页签隐藏 ≥90 s」就问，60 s 不答自动下课。
// 但网页上「切到别的窗口看课件」和「合盖」是两回事：前者麦克风和识别一直在跑、字幕一直在出，
// 课明明还在上 —— 那节课离开 27 min 回来 7 s 又切走，60 s 后被收掉，用户感觉「只能录半小时」。
// 桌面 lid_policy 判的是**睡眠**（≥90 s），网页版照搬时错换成了**隐藏**。
//
// 现在只在有「人/机器不在」的证据时才问：
//   · 睡过：离开期间音频帧断档 ≥ sleepGapS（合盖 / 系统睡眠时 AudioWorklet 停摆；
//     后台页签的 AudioWorklet 不受定时器节流，帧照常来，所以断档就是睡了或麦克风死了）；
//   · 或者离开期间**一个新字都没出**（没在上课了）。
// 离开期间字幕在涨 → 不问（课还在上）。安静 + 后台更久的情况由 autoend 的 hidden 判据兜底。
// ⭐ 置顶小窗开着（2026-11-30）：主页面「藏起来」只是因为学生在盯小窗 —— 人一直在，只认「睡过」。

export interface BackAskOpts {
	now?: () => number;
	/** 离开至少多久才考虑问（秒），默认 90 —— 与桌面 lid_policy 同 */
	minAwayS?: number;
	/** 音频帧间隔超过多少秒算「睡过」，默认 30 */
	sleepGapS?: number;
}

export type BackVerdict =
	| { ask: false; why: 'short' | 'text-flowing' | 'pip' }
	| { ask: true; why: 'slept' | 'no-text'; awayS: number };

export interface BackAsk {
	/** 每个音频帧调一次（帧节拍里调，和 autoend 同一处）；`pip` = 置顶小窗此刻开着 */
	frame(text: number, pip?: boolean): void;
	/** 页签藏起来 */
	hidden(): void;
	/** 页签回来：结账，说要不要问 */
	shown(): BackVerdict;
}

export function createBackAsk(opts: BackAskOpts = {}): BackAsk {
	const now = opts.now ?? (() => Date.now());
	const minAwayMs = (opts.minAwayS ?? 90) * 1000;
	const sleepGapMs = (opts.sleepGapS ?? 30) * 1000;

	let lastFrameAt: number | null = null;
	let lastText: number | null = null;
	let hiddenAt: number | null = null;
	let maxGap = 0;
	let textMoved = false;
	let pipAway = false;

	return {
		frame(text, pip = false) {
			const t = now();
			if (hiddenAt !== null) {
				if (pip) pipAway = true;
				// 离开期间：第一帧对齐到离开时刻（离开前最后一帧可能早于 hiddenAt）
				const prev = lastFrameAt === null ? hiddenAt : Math.max(lastFrameAt, hiddenAt);
				maxGap = Math.max(maxGap, t - prev);
				if (lastText !== null && text !== lastText) textMoved = true;
			}
			lastFrameAt = t;
			lastText = text;
		},
		hidden() {
			if (hiddenAt !== null) return;
			hiddenAt = now();
			maxGap = 0;
			textMoved = false;
			pipAway = false;
		},
		shown() {
			const t = now();
			const started = hiddenAt;
			hiddenAt = null;
			if (started === null) return { ask: false, why: 'short' };
			const away = t - started;
			if (away < minAwayMs) return { ask: false, why: 'short' };
			// 回来这一刻还没来过帧：从最后一帧（或离开时刻）到现在都算断档
			const tailGap = t - Math.max(lastFrameAt ?? started, started);
			const gap = Math.max(maxGap, tailGap);
			const awayS = Math.round(away / 1000);
			if (gap >= sleepGapMs) return { ask: true, why: 'slept', awayS };
			if (pipAway) return { ask: false, why: 'pip' };
			if (!textMoved) return { ask: true, why: 'no-text', awayS };
			return { ask: false, why: 'text-flowing' };
		}
	};
}
