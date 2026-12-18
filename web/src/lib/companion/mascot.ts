// lib/companion/mascot.ts —— 团子（Aora 引擎原版 mochi）的纯规则：哪些表情、哪些颜色、首页问候配哪张脸。
// 纯函数、不碰 DOM、不加载引擎（引擎只在 Mascot.svelte 里懒加载）。规格：docs/PLAN-ai-companion-20261217.md §5。

import type { Greeting } from '../desk/greet.ts';

/** 团子用到的表情：Aora 44 个状态里挑的子集（名字与引擎 CHARACTER_STATES 一致，加新的先看引擎有没有） */
export type MascotFace =
	| 'idle'
	| 'happy'
	| 'excited'
	| 'playful'
	| 'proud'
	| 'curious'
	| 'notifying'
	| 'humming'
	| 'laughing'
	| 'shy'
	| 'surprised'
	| 'confused'
	// 上课小球（orb.ts orbFace）
	| 'listening'
	| 'sleeping'
	| 'drowsy'
	// 伴学面板标题：在这节课里找答案
	| 'searching';

/** 颜色预设：只用 Aora 自带色（浅 / 深色页面引擎自动换墨色），不开自由取色（Owen 12-17）。第一个是默认。
 *  换色入口另定（Owen 12-17：不放首页点团子；大版本更新时团子出来介绍新功能那会儿再换，或放别处） */
export const MASCOT_COLORS = [
	{ id: 'butter', name: '奶黄' },
	{ id: 'blush', name: '樱花粉' },
	{ id: 'sky', name: '天空蓝' },
	{ id: 'lilac', name: '丁香紫' },
	{ id: 'meadow', name: '青草绿' },
	{ id: 'cream', name: '奶白' }
] as const;
export type MascotColor = (typeof MASCOT_COLORS)[number]['id'];
export const DEFAULT_COLOR: MascotColor = 'butter';
/** 本机存的颜色（经 #lib/store/local 读写） */
export const COLOR_KEY = 'cl.orb.color';

/** 存的值 → 颜色；没存过 / 旧版本存了不认识的值 → 默认奶黄 */
export function parseColor(raw: string | null): MascotColor {
	return MASCOT_COLORS.find((c) => c.id === raw)?.id ?? DEFAULT_COLOR;
}

/**
 * 首页问候（greet.ts 的 why）→ 团子的脸。跟着那句话的意思走，不另造情绪：
 * 该上课了 = 兴奋；有截止 = 提醒（不用带红色感叹号的 alerting，全站不用彩色强调）；第一次来 = 好奇；
 * 好久不见 = 开心；今天上过了 = 得意；这周上了几节 = 哼歌；周末 = 玩；默认问「上哪门课」和还在加载 = 平常脸。
 */
export function deskFace(why: Greeting['why']): MascotFace {
	switch (why) {
		case 'now':
			return 'excited';
		case 'due':
			return 'notifying';
		case 'first':
			return 'curious';
		case 'back':
			return 'happy';
		case 'today':
			return 'proud';
		case 'week':
			return 'humming';
		case 'weekend':
			return 'playful';
		case 'ask':
		case 'loading':
			return 'idle';
	}
}

/** 戳一下团子的反应：换一张脸 + 一个动作，过 ms 毫秒回到原来的脸 */
export interface Poke {
	face: MascotFace;
	move: 'bounce' | 'spin' | 'none';
	/** bounce 的高度（引擎 1 = 满高四段弹跳）；spin 的圈数 */
	amount: number;
	ms: number;
}

/** 两次戳之间不超过这么久算「连着戳」 */
export const STREAK_MS = 1500;

// 单戳轮着来，连戳越戳越兴奋，戳狠了转晕（之后再戳只晕、不再转，免得越戳越闹）。
// 社区做法：同一下反应别每次一样（重复的可爱第五十次会烦）；按下就有回应、反应短、不挡操作。
const SINGLE: readonly Poke[] = [
	{ face: 'happy', move: 'bounce', amount: 0.8, ms: 1400 },
	{ face: 'laughing', move: 'bounce', amount: 0.55, ms: 1500 },
	{ face: 'shy', move: 'none', amount: 0, ms: 1600 },
	{ face: 'playful', move: 'spin', amount: 1, ms: 1500 }
];
const DIZZY_AT = 5;

/**
 * 第 total 次戳（从 1 数）、这是连着戳的第 streak 下 → 怎么反应。
 * streak 1：按 total 在 SINGLE 里轮；2–4：兴奋，越跳越高；5：转两圈晕了；6 起：只晕不动。
 */
export function pokeReaction(total: number, streak: number): Poke {
	if (streak >= DIZZY_AT) {
		return streak === DIZZY_AT
			? { face: 'confused', move: 'spin', amount: 2, ms: 2400 }
			: { face: 'confused', move: 'none', amount: 0, ms: 2400 };
	}
	if (streak >= 2) return { face: 'excited', move: 'bounce', amount: Math.min(1, 0.5 + 0.15 * streak), ms: 1300 };
	return SINGLE[(Math.max(1, total) - 1) % SINGLE.length];
}
