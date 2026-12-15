// lib/live/warm.ts —— 开课前预热：在开课台就把两个 Pyodide Worker（实时核心 + 提示词）boot 起来，
// 点「开始上课」跳到上课页时 `connectLive` 直接接手，不再从零下载 / 编译 / 装 Python。
//
// 为什么：2026-12-15 量 42 次真开课，核心启动中位 2.0 s、P90 8.0 s、最长 19.6 s（慢的多在国内）；
// 而用户在开课台填课名、点按钮这段时间 Worker 本来就闲着。
// 只造 Worker：不领 key、不碰麦克风、不连识别、不花额度。没人接手 10 分钟就放掉（两份 Pyodide 常驻内存）。
// 页面跳转是 SPA 内导航，模块状态跟着留下；整页刷新就没了，`connectLive` 照旧现造。
import { createCore, type Core } from '../core';
import { createPrompt } from '../translate';

type Prompt = ReturnType<typeof createPrompt>;

export interface Warmed {
	core: Core;
	prompt: Prompt;
	/** 预热起来多久了（ms，进遥测：看预热是不是真的赶在开课前） */
	age_ms: number;
}

export interface WarmDeps {
	/** 课名在接手时才知道：核心每出一版快照现读 */
	makeCore: (course: () => string) => Core;
	makePrompt: () => Prompt;
	now: () => number;
	setTimer: (f: () => void, ms: number) => unknown;
	clearTimer: (t: unknown) => void;
}

/** 没人接手多久放掉 */
export const WARM_IDLE_MS = 10 * 60_000;

interface Slot {
	core: Core;
	prompt: Prompt;
	at: number;
	course: string;
	/** 任一 Worker boot 失败：接手时丢掉重造，别把坏的交出去 */
	bad: boolean;
	timer: unknown;
}

export function createWarmer(deps: WarmDeps) {
	let slot: Slot | null = null;

	function dispose(s: Slot): void {
		deps.clearTimer(s.timer);
		for (const w of [s.core, s.prompt]) {
			try {
				w.dispose();
			} catch {
				/* 放不掉也不影响下一节 */
			}
		}
	}

	function drop(): void {
		const s = slot;
		slot = null;
		if (s) dispose(s);
	}

	/** 幂等：已经在热着就只把「没人用就放掉」的倒计时重置。 */
	function prewarm(): void {
		if (slot) {
			deps.clearTimer(slot.timer);
			slot.timer = deps.setTimer(drop, WARM_IDLE_MS);
			return;
		}
		let core: Core | null = null;
		try {
			const s = { at: deps.now(), course: '', bad: false } as Slot;
			core = deps.makeCore(() => s.course);
			s.core = core;
			s.prompt = deps.makePrompt();
			const fail = () => {
				s.bad = true;
			};
			s.core.ready().catch(fail);
			s.prompt.ready().catch(fail);
			s.timer = deps.setTimer(drop, WARM_IDLE_MS);
			slot = s;
		} catch {
			// 造不出来（浏览器不给 Worker 等）：放掉造了一半的，开课时照旧现造
			try {
				core?.dispose();
			} catch {
				/* 同上 */
			}
		}
	}

	/** 开课接手：交出热好的一对（之后归调用方释放）；没热 / 热坏了给 `null`。 */
	function take(course: string): Warmed | null {
		const s = slot;
		slot = null;
		if (!s) return null;
		if (s.bad) {
			dispose(s);
			return null;
		}
		deps.clearTimer(s.timer);
		s.course = course;
		return { core: s.core, prompt: s.prompt, age_ms: deps.now() - s.at };
	}

	return { prewarm, take, drop };
}

const warmer = createWarmer({
	makeCore: (course) => createCore({ course }),
	makePrompt: () => createPrompt(),
	now: () => Date.now(),
	setTimer: (f, ms) => setTimeout(f, ms),
	clearTimer: (t) => clearTimeout(t as ReturnType<typeof setTimeout>)
});

export const prewarmLive = warmer.prewarm;
export const takeWarm = warmer.take;
export const dropWarm = warmer.drop;
