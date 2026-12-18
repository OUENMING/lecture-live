// 上课页的显示偏好：底色 / 字号 / 字幕模式 / 侧栏 / 小球冒泡。记在本机（cl.capTheme / cl.capScale / cl.capMode / cl.rail / cl.orb.peek），下节课沿用。
// 改动时发一条遥测（字号连按只记最后一次，停 1 秒才发）；遥测出口由调用方注入，没开课时为空。

import * as storage from '#lib/store/local.ts';
import { PEEK_MODE_KEY, parsePeekMode, type PeekMode } from '#lib/companion/orb.ts';

export const SCALES = [1.15, 1.35, 1.6, 1.9, 2.25];
export type Mode = 'both' | 'zh' | 'en';
export const MODES: { id: Mode; label: string }[] = [
	{ id: 'both', label: '双语' },
	{ id: 'zh', label: '中文' },
	{ id: 'en', label: '英文' }
];
export type Theme = 'dark' | 'light';
type Track = (event: string, props: Record<string, unknown>) => void;

export class CaptionPrefs {
	theme = $state<Theme>('dark');
	scaleIdx = $state(2);
	mode = $state<Mode>('both');
	rail = $state(true);
	peek = $state<PeekMode>('active');
	readonly scale = $derived(SCALES[this.scaleIdx]);
	#track: () => Track | undefined;
	#fontTimer: ReturnType<typeof setTimeout> | undefined;

	/** `track` 每次现取（开课前是 undefined，开课后才有） */
	constructor(track: () => Track | undefined) {
		this.#track = track;
	}

	/** 从本机读回上次的设置；侧栏没记过就按屏幕宽度定（≥1100 开） */
	load(screenW: number) {
		const t = storage.get('cl.capTheme');
		if (t === 'light' || t === 'dark') this.theme = t;
		const raw = storage.get('cl.capScale');
		const s = raw === null ? NaN : Number(raw);
		if (Number.isInteger(s) && s >= 0 && s < SCALES.length) this.scaleIdx = s;
		const m = storage.get('cl.capMode');
		if (m === 'both' || m === 'zh' || m === 'en') this.mode = m;
		const r = storage.get('cl.rail');
		this.rail = r === null ? screenW >= 1100 : r === '1';
		this.peek = parsePeekMode(storage.get(PEEK_MODE_KEY));
	}

	setTheme(t: Theme) {
		this.theme = t;
		storage.set('cl.capTheme', t);
	}

	setScale(i: number) {
		const next = Math.max(0, Math.min(SCALES.length - 1, i));
		if (next === this.scaleIdx) return;
		this.scaleIdx = next;
		storage.set('cl.capScale', String(next));
		clearTimeout(this.#fontTimer);
		this.#fontTimer = setTimeout(() => this.#track()?.('font_size', { size: SCALES[this.scaleIdx] }), 1000);
	}

	setMode(m: Mode) {
		if (m === this.mode) return;
		this.mode = m;
		storage.set('cl.capMode', m);
		this.#track()?.('caption_mode', { mode: m });
	}

	toggleRail() {
		this.rail = !this.rail;
		storage.set('cl.rail', this.rail ? '1' : '0');
		this.#track()?.('sidebar', { open: this.rail });
	}

	setPeek(m: PeekMode) {
		if (m === this.peek) return;
		this.peek = m;
		storage.set(PEEK_MODE_KEY, m);
		this.#track()?.('companion_peek_mode', { mode: m });
	}

	/** 离开页面时调：别在页面没了之后再发字号遥测 */
	dispose() {
		clearTimeout(this.#fontTimer);
	}
}
