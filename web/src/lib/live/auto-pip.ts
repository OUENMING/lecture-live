// lib/live/auto-pip.ts —— 切走时自动开置顶小窗（Owen 12-10 定 ①）+ 开不了小窗时「回来提示一次」（⑤）的判据。纯函数，不碰 DOM。
//
// 为什么：12-08 调研 25 节课里页面隐藏占课时 28%，开过小窗的只有 2 节 —— 切去看课件时字幕就没人看了。
// Chrome 120+：页面正在用麦克风时，注册 mediaSession 的 'enterpictureinpicture' 动作，切走标签页浏览器会调它，
// 在里面开 Document PiP 就是「自动小窗」。条件以浏览器为准（切到别的 App 会不会触发要真机测）。
//
// 规矩（owen-60 评估、Owen 12-10 定）：
//   · 两样 API 都有才注册自动；只试一次 —— 自动开失败记 pip_fail {auto:true} 后注销，不重试（12-01 连败 3 次就是重试出来的）；
//   · 开不了小窗的浏览器：回来时提示一次（每节最多一次），离开期间小窗开过就不提示；
//   · 和「还在上课吗」合成一个提示（界面那边拼），不连弹两个。

/** auto = 能自动开；manual = 只能手动点（老 Chrome / 自动注册失败）；none = 根本没有小窗（Safari / Firefox / 套壳） */
export type PipCap = 'auto' | 'manual' | 'none';

export interface PipEnv {
	documentPictureInPicture?: unknown;
	navigator?: { mediaSession?: { setActionHandler?: unknown } };
}

/** 能力只看 API 在不在；真能不能注册由 `registerAutoPip` 的结果再降级 */
export function pipCap(env: PipEnv): PipCap {
	if (!env.documentPictureInPicture) return 'none';
	return typeof env.navigator?.mediaSession?.setActionHandler === 'function' ? 'auto' : 'manual';
}

export interface MediaSessionLike {
	setActionHandler(action: string, handler: (() => void) | null): void;
}

/**
 * 注册自动小窗。返回注销函数；注册不了（浏览器不认这个动作名会抛 TypeError）返回 null —— 调用方降级为 manual。
 */
export function registerAutoPip(ms: MediaSessionLike | undefined, open: () => void): (() => void) | null {
	if (!ms) return null;
	try {
		ms.setActionHandler('enterpictureinpicture', open);
	} catch {
		return null;
	}
	return () => {
		try {
			ms.setActionHandler('enterpictureinpicture', null);
		} catch {
			/* 注销失败无所谓：页面走了它也就没了 */
		}
	};
}

export const LEAVE_HINT = {
	// 能力是 auto、可浏览器没调我们（Edge 158 实测切走不调；站点「自动画中画」被关）。
	// 是个标记，不是文案：调用方记 pip_auto_miss，并改用 manual 那句提示（2026-12-16 Owen 改定；12-10 曾定不提示）
	auto: 'auto-miss',
	none: '这个浏览器切走时用不了小窗，字幕只在这页出。想边看课件边看字幕，请换电脑上的 Chrome 或 Edge。',
	manual: '切走时小窗不会自己弹出。下次切走前先点「小窗」（或按 P），字幕就浮在课件上面。'
} as const;

export interface LeaveHint {
	hidden(): void;
	/** 回来时调：`cap` = 此刻的小窗能力，`pipOpened` = 离开期间小窗开过。要提示就给文案，否则 null */
	shown(cap: PipCap, pipOpened: boolean): string | null;
}

/**
 * 回来提示一次：离开 ≥ minAwayS 秒、这节还没提示过、离开期间小窗没开过。
 * auto 也返回（LEAVE_HINT.auto 标记）：能注册不等于浏览器真会调（12-10 Edge 158 切走没弹）。调用方记遥测，并改用 manual 那句提示一次（2026-12-16）。
 */
export function createLeaveHint(opts: { now?: () => number; minAwayS?: number } = {}): LeaveHint {
	const now = opts.now ?? (() => Date.now());
	const minAwayMs = (opts.minAwayS ?? 10) * 1000;
	let hiddenAt: number | null = null;
	let done = false;
	return {
		hidden() {
			hiddenAt ??= now();
		},
		shown(cap, pipOpened) {
			const at = hiddenAt;
			hiddenAt = null;
			if (done || at === null || pipOpened || now() - at < minAwayMs) return null;
			done = true;
			return LEAVE_HINT[cap];
		}
	};
}
