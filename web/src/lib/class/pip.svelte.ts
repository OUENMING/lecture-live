// 置顶小窗（Document Picture-in-Picture）：开 / 收、切走自动开、失败降级、尺寸记忆、小窗自己的屏幕唤醒锁。
// 小窗里画什么由调用方决定（`render` 把字幕组件挂进小窗 body，返回卸载函数）；这里只管窗口本身的生命周期。
import { pipCap, registerAutoPip, type PipCap } from '#lib/live/auto-pip.ts';
import { holdWakeLock, type WakeDeps } from '#lib/live/wake.ts';
import * as storage from '#lib/store/local.ts';
import { TimedNote } from './timed-note.svelte.ts';

type Track = (event: string, props: Record<string, unknown>) => void;
type DocPip = { requestWindow(o: object): Promise<Window> };

export type PipDeps = {
	/** 遥测出口（开课前为空） */
	track: () => Track | undefined;
	/** 小窗标题 */
	title: () => string;
	/** 把内容挂进小窗，返回卸载函数 */
	render: (w: Window) => () => void;
	/** 焦点在小窗里时按键也要管用（M 标记、+/− 字号、P 收回） */
	onkey: (e: KeyboardEvent) => void;
	/** 在小窗里点一下也算「人在」 */
	onactive: () => void;
};

export const pipSupported = typeof globalThis !== 'undefined' && 'documentPictureInPicture' in globalThis;

/** 把主页面的样式表抄进小窗（跨域的表读不了 cssRules，退回 <link>） */
function copyStyles(to: Document) {
	for (const sheet of Array.from(document.styleSheets)) {
		try {
			const s = to.createElement('style');
			s.textContent = Array.from(sheet.cssRules, (r) => r.cssText).join('\n');
			to.head.append(s);
		} catch {
			if (sheet.href) {
				const l = to.createElement('link');
				l.rel = 'stylesheet';
				l.href = sheet.href;
				to.head.append(l);
			}
		}
	}
}

export class PipWindow {
	/** 开着的小窗（没开 = null） */
	win = $state<Window | null>(null);
	/** 小窗没开成的提示（几秒后自己消失）；浏览器偶尔拒开（12-01 线上 3 次 "no window"），字幕本身不受影响 */
	readonly fail = new TimedNote();
	/** 小窗能力：auto 能自动开 / manual 只能手动 / none 没有；自动开失败一次就降成 manual（不重试） */
	cap: PipCap = 'none';
	/** 离开期间小窗开过（离开提示据此不提示） */
	duringAway = false;
	/** 这次小窗是切走时自动开的（回来就自动收）；pip_close 带上 */
	#auto = false;
	#openedAt = 0;
	#opening = false; // 双击 / 连按 P：第二次别再 requestWindow
	#unAuto: (() => void) | null = null;
	#d: PipDeps;

	constructor(deps: PipDeps) {
		this.#d = deps;
	}

	/** 开课后调一次：切走自动开小窗（页面在用麦克风时 Chrome 120+ 会调这个动作）；注册不了就降成手动 */
	arm(): PipCap {
		this.cap = pipCap(globalThis as never);
		if (this.cap === 'auto') {
			this.#unAuto = registerAutoPip(navigator.mediaSession as never, () => {
				console.info('[pip] 浏览器调了自动小窗');
				void this.open(true);
			});
			if (!this.#unAuto) this.cap = 'manual';
		}
		return this.cap;
	}

	/** 页面切走：记下离开时小窗开没开 */
	hidden() {
		this.duringAway = !!this.win;
	}

	/** 页面回来：自动开的小窗自动收（Chrome 一般自己会收，这里兜底） */
	shown() {
		if (this.win && this.#auto) this.win.close();
	}

	async toggle() {
		if (this.win) {
			this.win.close();
			return;
		}
		await this.open(false);
	}

	async open(auto: boolean) {
		if (this.win || this.#opening) return;
		this.#opening = true;
		try {
			await this.#open(auto);
		} finally {
			this.#opening = false;
		}
	}

	dispose() {
		this.#unAuto?.();
		this.fail.dispose();
		this.win?.close();
	}

	async #open(auto: boolean) {
		const d = this.#d;
		const dpip = (globalThis as unknown as { documentPictureInPicture: DocPip }).documentPictureInPicture;
		// 小窗尺寸记住：每个人摆课件的方式不同，上次拖成什么样这次就还是什么样
		let size = { width: 560, height: 200 };
		const kept = storage.getJSON<{ width?: unknown; height?: unknown } | null>('cl.pipSize', null);
		const width = Number(kept?.width), height = Number(kept?.height);
		if (width >= 240 && height >= 80) size = { width, height };
		let w: Window;
		try {
			w = await dpip.requestWindow(size);
		} catch (e) {
			// 浏览器拒开小窗：主页面字幕照常，告诉学生怎么办。
			// 12-01 线上 3 次全是 "Internal error: no window"，UA 报 Chrome 132（正版 Chrome 早自动升到 15x）
			// → 多半是带 Chromium 内核的国产 / 套壳浏览器：API 露出来了，但宿主没实现小窗（Electron / CEF / Tauri
			// 社区同一报错，见 tauri#14411、cef#3685）。这种情况点几次都开不了，直接说换浏览器。
			const msg = e instanceof Error ? e.message : String(e);
			const host = /no window/i.test(msg);
			const ua = navigator.userAgent.slice(0, 200);
			if (auto) {
				// 自动开失败：记一次、注销、降成手动，不重试，也不在主页面弹（学生此刻看不见主页面）
				d.track()?.('pip_fail', { auto: true, err: msg.slice(0, 200), ua });
				this.#unAuto?.();
				this.#unAuto = null;
				this.cap = host ? 'none' : 'manual';
				return;
			}
			if (host) this.cap = 'none';
			this.fail.show(
				host ? '这个浏览器开不了小窗（字幕在这页照常出）。想用小窗请换 Chrome 或 Edge 打开' : '小窗这次没打开，再点一次试试（字幕在这页照常出）',
				6000
			);
			d.track()?.('pip_fail', { auto: false, err: msg.slice(0, 200), ua });
			console.warn('pip requestWindow failed', e);
			return;
		}
		d.track()?.('pip_open', { auto });
		this.#auto = auto;
		this.#openedAt = Date.now();
		if (document.visibilityState === 'hidden') this.duringAway = true;
		copyStyles(w.document);
		w.document.title = d.title();
		w.addEventListener('keydown', d.onkey);
		const unrender = d.render(w);
		this.win = w;
		w.addEventListener('pointerdown', d.onactive);
		// 主页面藏起来时它那把屏幕唤醒锁会被浏览器收走（规范：只有看得见的文档能持有）；
		// 小窗自己是看得见的文档 → 由小窗再持一把，盯小窗时屏幕不熄。拿不到就静默降级。
		const lock = holdWakeLock({
			wakeLock: (w.navigator as unknown as { wakeLock?: NonNullable<WakeDeps['wakeLock']> }).wakeLock ?? null,
			doc: w.document as unknown as WakeDeps['doc']
		});
		w.addEventListener('pagehide', () => {
			lock.release();
			storage.setJSON('cl.pipSize', { width: w.innerWidth, height: w.innerHeight });
			unrender();
			this.win = null;
			d.track()?.('pip_close', { ms: Date.now() - this.#openedAt, auto: this.#auto });
			this.#auto = false;
		});
	}
}
