// 示例字幕回放：门面循环播放一段真课，上课页在 M1 接上麦克风之前也用它演示。
// 产出的形状与 ViewState 的行一致（定稿行 + 草稿），字幕组件只认这个形状，换成真数据不用改组件。
// 时钟：按事件时刻链式 setTimeout，不用 setInterval 推时钟（PLAN A10）。

type Ev = [number, 'd' | 'dz' | 'f', string, string?];
/** t：这句定稿时离开课多少秒（演示里按回放时间算） */
export type CapRow = {
	id: number;
	en: string;
	zh: string;
	t: number;
	/** 定稿译文还没到（见 session/live 的同名字段） */
	pending?: boolean;
	/** 说话人字母（主讲不标 → 没有）；Stream 在行首显示「说话人 B」 */
	spk?: string;
	/** 中文是本机机翻（见 session/live 的同名字段）；Stream 在行首显示「机翻」 */
	mt?: boolean;
};

/** 英文比开头用：小写、去标点空白（草稿和定稿常差个逗号 / 空格） */
const normEn = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, '');

export class DemoPlayer {
	rows = $state.raw<CapRow[]>([]);
	draftEn = $state('');
	draftZh = $state('');
	playing = $state(false);
	ready = $state(false);
	/** 回放走到哪了（录音里的秒数）：门面背后的课件按它翻页 */
	pos = $state(0);

	#evs: Ev[] = [];
	#i = 0;
	#timer: ReturnType<typeof setTimeout> | null = null;
	#t0 = 0;
	#next = 1;
	#keep: number;
	/** 只给设计稿对照用（上课页 `?demo=1&lag=900`）：定稿先挂草稿译文当占位（pending），lag 毫秒后才换成定稿译文 —— 照真课的样子 */
	lag = 0;
	#pairs: [string, string][] = [];
	#lagTimers = new Map<ReturnType<typeof setTimeout>, () => void>();
	#from: number;
	#to: number;

	/** from / to：循环的区间（秒）；keep：屏上保留几行定稿 */
	constructor(opts: { from?: number; to?: number; keep?: number } = {}) {
		this.#from = opts.from ?? 0;
		this.#to = opts.to ?? Infinity;
		this.#keep = opts.keep ?? 4;
	}

	async load(url: string): Promise<void> {
		// 缺文件时静态托管会回退成 index.html：不认 200 以外、也不认非 JSON —— 抛出去由 startDemo 清缓存
		const res = await fetch(url);
		if (!res.ok) throw new Error(`demo ${res.status}`);
		const all: Ev[] = await res.json();
		this.#pairs = [];
		this.#evs = all.filter((e) => e[0] >= this.#from && e[0] <= this.#to);
		this.ready = this.#evs.length > 0;
	}

	/** 先把开头几行铺上，第一眼就不是空窗 */
	prime(lines: number): void {
		while (this.#i < this.#evs.length && this.rows.length < lines) this.#apply(this.#evs[this.#i++]);
		this.draftEn = this.draftZh = '';
	}

	play(): void {
		if (this.playing || !this.ready) return;
		this.playing = true;
		const at = this.#evs[this.#i]?.[0] ?? this.#from;
		this.#t0 = performance.now() - (at - this.#from) * 1000 + 600;
		this.#schedule();
	}

	pause(): void {
		this.playing = false;
		if (this.#timer) clearTimeout(this.#timer);
		this.#timer = null;
		this.#settleLag();
	}

	/** 晚到的定稿译文：停下 / 重来时不再悬着 —— 立即落成定稿，免得行一直挂 pending */
	#settleLag(): void {
		for (const [t, fn] of this.#lagTimers) {
			clearTimeout(t);
			fn();
		}
		this.#lagTimers.clear();
	}

	#schedule(): void {
		if (!this.playing) return;
		const ev = this.#evs[this.#i];
		if (!ev) {
			// 循环：停一拍再从头来，旧行留着，像同一节课继续往下讲
			this.#i = 0;
			this.#pairs = [];
			this.#timer = setTimeout(() => {
				this.#t0 = performance.now();
				this.#schedule();
			}, 1800);
			return;
		}
		const wait = Math.max(0, this.#t0 + (ev[0] - this.#from) * 1000 - performance.now());
		this.#timer = setTimeout(() => {
			const now = (performance.now() - this.#t0) / 1000 + this.#from;
			while (this.#i < this.#evs.length && this.#evs[this.#i][0] <= now + 0.001) {
				this.#apply(this.#evs[this.#i++]);
			}
			this.#schedule();
		}, wait);
	}

	#apply(ev: Ev): void {
		this.pos = ev[0];
		if (ev[1] === 'd') this.draftEn = ev[2];
		else if (ev[1] === 'dz') {
			this.draftZh = ev[2];
			// 只给 lag 对照用：lag=0 时不记
			if (this.lag > 0 && this.draftEn) this.#pairs = [...this.#pairs.slice(-11), [this.draftEn, ev[2]]];
		}
		else {
			const id = this.#next++;
			const zh = ev[3] ?? '';
			// 占位用「这一句」的草稿译文：草稿可能已经切到下一句了，按英文开头找回这一句最后那版（真课里占位也是按句存的）
			const target = normEn(ev[2]);
			const ph =
				this.#pairs.findLast(([en]) => {
					const d = normEn(en);
					const n = Math.min(d.length, target.length);
					return n >= 8 && d.slice(0, n) === target.slice(0, n);
				})?.[1] ?? '';
			const lagged = this.lag > 0 && !!ph;
			this.rows = [...this.rows.slice(-(this.#keep - 1)), { id, en: ev[2], zh: lagged ? ph : zh, t: ev[0] - this.#from, ...(lagged ? { pending: true } : {}) }];
			this.draftEn = '';
			this.draftZh = '';
			if (lagged) {
				const done = () => {
					this.rows = this.rows.map((r) => (r.id === id ? { ...r, zh, pending: false } : r));
				};
				const t = setTimeout(() => {
					this.#lagTimers.delete(t);
					done();
				}, this.lag);
				this.#lagTimers.set(t, done);
			}
		}
	}
}

/** 首页轮播的公开课片段：每次打开随机放一门，不给用户选（Owen 2026-12-08）。
 *  回放文件不进库（static/demo/ 在 .gitignore 里），发版时随静态资源一起传；新增一门 = 加一行 + 放好文件。 */
export type DemoClip = {
	url: string;
	from: number;
	to: number;
	subject: string;
	course: string;
	who: string;
	href: string;
	license: string;
};
export const CLIPS: readonly DemoClip[] = [
	{
		url: '/demo/replay.json',
		from: 8,
		to: 620,
		subject: '心理学',
		course: 'MIT 9.13 The Human Brain',
		who: 'Nancy Kanwisher',
		href: 'https://ocw.mit.edu/courses/9-13-the-human-brain-spring-2019/',
		license: 'CC BY-NC-SA 4.0'
	}
];
export const clip: DemoClip = CLIPS[Math.floor(Math.random() * CLIPS.length)];

/** 门面、上课页、说明页共用一个示例播放器：从门面过渡进上课页时，字幕接着往下走，不重来。 */
export const demo = new DemoPlayer({ from: clip.from, to: clip.to, keep: 80 });
let loading: Promise<void> | null = null;
export function startDemo(lines = 2): Promise<void> {
	// 失败不缓存（2026-12-02 审查）：一次断网 / 漏发不该让这一页之后的示例永远起不来；调用方多数不 await，这里吞掉
	loading ??= demo
		.load(clip.url)
		.then(() => demo.prime(lines))
		.catch(() => {
			loading = null;
		});
	return loading.then(() => demo.play());
}
