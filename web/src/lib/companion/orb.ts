// lib/companion/orb.ts —— 上课页小球的纯规则：哪章刚讲完、冒不冒泡（peekPolicy）、小球什么脸。
// 纯函数、不碰 DOM、不读时钟（now 由调用方给）。规格：docs/PLAN-ai-companion-20261217.md §2 §3。
// 第 2 步只接「章节讲完」；离开回来 / 下课两种冒泡在第 4 步加（加的时候 PeekKind 多两个值）。

import type { SummaryChapter } from '../api/web-artifacts.ts';
import type { MascotFace } from './mascot.ts';

/** 冒泡设置三档（放「更多」）：主动冒一行 / 只亮小点 / 什么都不出 */
export type PeekMode = 'active' | 'dot' | 'quiet';
export const PEEK_MODES: { id: PeekMode; label: string }[] = [
	{ id: 'active', label: '主动' },
	{ id: 'dot', label: '只亮点' },
	{ id: 'quiet', label: '安静' }
];
export const PEEK_MODE_KEY = 'cl.orb.peek';
export function parsePeekMode(raw: string | null): PeekMode {
	return raw === 'dot' || raw === 'quiet' ? raw : 'active';
}

/**
 * 两次冒泡至少隔多久。规格说「上线前用真课 summary 量章节间隔再定」—— 还没量，先取 3 分钟：
 * runner 每 20 s 写一版，章节短的课两三分钟一章，3 分钟能挡住连着两章一起闭合时冒两次。
 */
export const PEEK_GAP_MS = 3 * 60_000;
/** 一行冒出来停多久没人理算「没理」（悬停 / 聚焦时不算时间） */
export const PEEK_SHOW_MS = 8000;
/** 连着这么多次没理 → 之后只亮点（并说一次） */
export const IGNORE_LIMIT = 3;

export interface PeekState {
	/** 上次冒出来的时刻（ms）；没冒过 = null */
	lastShownAt: number | null;
	/** 连着没理的次数（点开过就清零） */
	ignored: number;
	/** 「之后只亮点」那句说过没有 */
	told: boolean;
	/** 没冒出来、记成小点的条数 */
	unread: number;
}
export const PEEK_INIT: PeekState = { lastShownAt: null, ignored: 0, told: false, unread: 0 };

export interface PeekCtx {
	now: number;
	mode: PeekMode;
	/** 正在打字 / 弹窗或面板开着：不打断，记成小点 */
	busy: boolean;
}

/** show = 冒一行（last = 这一行末尾说「之后只亮点」）；dot = 只亮点；drop = 什么都不做 */
export type PeekVerdict = { act: 'show'; last: boolean } | { act: 'dot' } | { act: 'drop' };

/**
 * 来了一件值得说的事（第 2 步只有「一章讲完」）→ 冒不冒。顺序就是优先级：
 * 安静 → 不出；只亮点 → 点；忙着 → 点；连着没理够了 → 说一次之后只亮点；
 * 离上次冒泡太近 → 点；否则冒。
 */
export function peekPolicy(s: PeekState, ctx: PeekCtx): { state: PeekState; verdict: PeekVerdict } {
	const dot = (): { state: PeekState; verdict: PeekVerdict } => ({ state: { ...s, unread: s.unread + 1 }, verdict: { act: 'dot' } });
	if (ctx.mode === 'quiet') return { state: s, verdict: { act: 'drop' } };
	if (ctx.mode === 'dot' || ctx.busy) return dot();
	if (s.ignored >= IGNORE_LIMIT) {
		if (s.told) return dot();
		return { state: { ...s, told: true, lastShownAt: ctx.now, unread: 0 }, verdict: { act: 'show', last: true } };
	}
	if (s.lastShownAt !== null && ctx.now - s.lastShownAt < PEEK_GAP_MS) return dot();
	return { state: { ...s, lastShownAt: ctx.now, unread: 0 }, verdict: { act: 'show', last: false } };
}

/** 冒出来的那行被点开了 / 小球被点了：人在看，清零「没理」和小点（之后照常冒） */
export function peekOpened(s: PeekState): PeekState {
	return { ...s, ignored: 0, told: false, unread: 0 };
}

/** 冒出来的那行停满没人理 */
export function peekIgnored(s: PeekState): PeekState {
	return { ...s, ignored: s.ignored + 1 };
}

/**
 * 两次轮询之间哪些章刚讲完（closed 由 false 变 true，或第一次见就已经 closed）。
 * `seen` = null 是这节课第一次读到总结：已经讲完的章当作「早就知道」，不冒（接回的课 / 课上到一半才开页）。
 */
export function closedChapters(seen: ReadonlySet<number> | null, chapters: readonly SummaryChapter[]): { seen: Set<number>; fresh: SummaryChapter[] } {
	const now = new Set(chapters.filter((c) => c.closed).map((c) => c.idx));
	if (seen === null) return { seen: now, fresh: [] };
	return { seen: new Set([...seen, ...now]), fresh: chapters.filter((c) => c.closed && !seen.has(c.idx)) };
}

/** 一章讲完那一行（只说最新那章；同一拍闭合两章也只冒一次） */
export function chapterLine(c: Pick<SummaryChapter, 'idx' | 'title'>): string {
	return `第 ${c.idx + 1} 章讲完：${c.title}`;
}

/**
 * 离开回来那一行（§2）：离开期间闭合的章（0 起的 idx）→「你离开 4 分钟，错过第 3 章」/「错过第 3–5 章」；
 * 一章都没错过 = null（不冒）。分钟向上取整、至少 1。
 */
export function awayLine(awayMs: number, missed: readonly number[]): string | null {
	if (!missed.length) return null;
	const min = Math.max(1, Math.ceil(awayMs / 60_000));
	const lo = Math.min(...missed) + 1;
	const hi = Math.max(...missed) + 1;
	return `你离开 ${min} 分钟，错过第 ${lo === hi ? lo : `${lo}–${hi}`} 章`;
}

/** 下课那一行（课后页，接 P2a「生成笔记」：笔记点了才生成） */
export const END_LINE = '下课了。要笔记就点「生成笔记」，一般 5–15 分钟好';

export interface OrbSignals {
	/** 会话状态（LiveSession.status）；示例回放 / 还没连上 = undefined */
	status: string | undefined;
	/** 正冒着一行 */
	peeking: boolean;
	/** 有没看的小点 */
	unread: boolean;
}

/**
 * 小球的脸。系统状态（断网 / 出错）不抢横幅的活：小球只灰掉、平常脸（`gray`）。
 * 暂停 = 睡；没声音 = 犯困；冒着一行 = 提醒；有小点 = 好奇；其余 = 在听。
 */
export function orbFace(s: OrbSignals): { face: MascotFace; gray: boolean } {
	if (s.status === 'reconnecting' || s.status === 'error' || s.status === 'ended') return { face: 'idle', gray: true };
	if (s.status === 'paused') return { face: 'sleeping', gray: false };
	if (s.status === 'silent') return { face: 'drowsy', gray: false };
	if (s.peeking) return { face: 'notifying', gray: false };
	if (s.unread) return { face: 'curious', gray: false };
	return { face: 'listening', gray: false };
}
