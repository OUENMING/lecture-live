// 首页幕布的时钟：按 showcase.ts 的节奏一句一句放。只在首页用；上课页的示例回放仍是 player.svelte.ts。
import { clip } from './player.svelte.ts';
import { frameAt, lengthOf, pickSentences, type Pair } from './showcase.ts';

const TICK = 40;

export class Showcase {
	list = $state.raw<Pair[]>([]);
	/** 第几句（一直往上加，取模用；画面按它换句） */
	n = $state(0);
	words = $state(0);
	chars = $state(0);
	typing = $state(false);

	#t0 = 0;
	#timer: ReturnType<typeof setInterval> | null = null;
	#still = false;
	#stopped = false;

	cur = $derived(this.list.length ? this.list[this.n % this.list.length] : null);
	past = $derived(this.list.length && this.n > 0 ? this.list[(this.n - 1) % this.list.length] : null);

	/** still：减少动态效果时整句直接出，不逐字 */
	async start(still: boolean): Promise<void> {
		this.#still = still;
		try {
			const res = await fetch(clip.url);
			if (!res.ok) return;
			this.list = pickSentences(await res.json(), clip.from, clip.to);
		} catch {
			return; // 示例起不来就空着，开课不受影响
		}
		if (!this.list.length || this.#stopped) return;
		this.n = Math.floor(Math.random() * this.list.length);
		this.#begin();
		this.#timer = setInterval(() => this.#tick(), TICK);
	}

	stop(): void {
		this.#stopped = true;
		if (this.#timer) clearInterval(this.#timer);
		this.#timer = null;
	}

	#begin(): void {
		this.#t0 = performance.now();
		this.#tick();
	}

	#tick(): void {
		const p = this.cur;
		if (!p) return;
		const t = performance.now() - this.#t0;
		if (t >= lengthOf(p)) {
			this.n++;
			this.#begin();
			return;
		}
		const f = this.#still ? { words: Infinity, chars: Infinity, typing: false } : frameAt(p, t);
		this.words = f.words;
		this.chars = f.chars;
		this.typing = f.typing;
	}
}
