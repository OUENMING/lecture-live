// lib/visual/play.ts —— S12「演示一遍」：让一个滑块从 from 走到 to，图跟着变。
// 对外：runPlay(o) → 取消函数。时钟与帧调度可注入（测试用假时钟）。用户一碰滑块，调用方调取消函数就停在当前值。
// 减少动态效果：不连续动，改成 5 档跳，每档停 0.5 s（内容演示还是要给，只是不做平滑运动）。

export const PLAY_MS = 2500;

/** 先慢后快再慢（easeInOutCubic）：起止都在原地停一下，中间看得清变化 */
export function ease(t: number): number {
	const u = Math.min(1, Math.max(0, t));
	return u < 0.5 ? 4 * u * u * u : 1 - (-2 * u + 2) ** 3 / 2;
}

export interface PlayOpts {
	from: number;
	to: number;
	set: (v: number) => void;
	done?: () => void;
	reduced?: boolean;
	ms?: number;
	now?: () => number;
	frame?: (cb: () => void) => unknown;
	cancelFrame?: (h: unknown) => void;
}

export function runPlay(o: PlayOpts): () => void {
	const ms = o.ms ?? PLAY_MS;
	const now = o.now ?? (() => performance.now());
	const frame = o.frame ?? ((cb) => requestAnimationFrame(cb));
	const cancelFrame = o.cancelFrame ?? ((h) => cancelAnimationFrame(h as number));
	let handle: unknown = null;
	let stopped = false;
	const t0 = now();
	const steps = 5;
	const tick = () => {
		if (stopped) return;
		const t = Math.min(1, (now() - t0) / (o.reduced ? steps * 500 : ms));
		const k = o.reduced ? Math.min(1, Math.ceil(t * steps) / steps) : ease(t);
		o.set(o.from + (o.to - o.from) * k);
		if (t >= 1) {
			stopped = true;
			o.done?.();
			return;
		}
		handle = frame(tick);
	};
	o.set(o.from);
	handle = frame(tick);
	return () => {
		if (stopped) return;
		stopped = true;
		if (handle !== null) cancelFrame(handle);
		o.done?.();
	};
}
