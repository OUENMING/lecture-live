// lib/companion/ask-thread.svelte.ts —— 一节课的问答线程：读本机线程、发问、重试、清空、预热。
// 从课后页原来的 AskPanel.svelte 拆出来（PLAN-ai-companion §6 第 3 步）：时间线（Thread.svelte）只管画、
// 输入框（Composer.svelte）只管收字，状态和规则都在这一处。引擎照用 lib/ai/ask.ts、lib/ai/thread.ts（不改）。
// 规则：问句先进线程（落本机），回答回来再进；失败只留在页面上，问句不丢；同一节答成过一次后按短超时等。

import { askSession, warmSession, ASK_Q_MAX, ASK_FIRST_TIMEOUT_MS, ASK_TIMEOUT_MS, ASK_SLOW_MS, type AskErrorCode, type AskResult, type AskSurface } from '../ai/ask.ts';
import { openThreads, historyOf, type ThreadMessage, type ThreadPart, type ThreadStore } from '../ai/thread.ts';

type Track = (type: string, data: Record<string, unknown>) => void;

export const ASK_SAY: Record<AskErrorCode, string> = {
	wallet_empty: 'AI 额度用完了：对话都还在。明天再来问；明天还不行，就问给你码的人。',
	rate_limited: '问得有点快，等一分钟再问。',
	session_not_found: '服务器上找不到这节课（可能换过通行码），这节问不了。',
	session_deleted: '这节课在服务器上已经删除，问不了。',
	too_long: '这节课太长，暂时问不了。',
	timeout: '等太久没回来：问题还在，再问一次试试。',
	upstream: '这次没答上来：问题还在，再问一次试试。',
	network: '没连上服务器：问题还在，连上网再问一次。',
	passcode: '通行码不能用了 —— 问给你码的人。',
	bad_request: '这个问题发不出去 —— 改短一点再试。'
};
export const ASK_RETRY: ReadonlySet<AskErrorCode> = new Set(['timeout', 'upstream', 'network', 'rate_limited']);

function partsOf(r: Extract<AskResult, { ok: true }>): ThreadPart[] {
	return r.segments.flatMap((s): ThreadPart[] => [
		{ type: 'text', text: s.text, verified: s.verified },
		{ type: 'cite', refs: s.refs }
	]);
}

export interface AskThreadDeps {
	/** 哪一页在问（上课页 / 课后页），随每问发给服务端 */
	surface: AskSurface;
	track?: Track;
	/** 注入发问 / 预热（截图 / 测试用）；不给就真发 */
	ask?: typeof askSession;
	warm?: typeof warmSession;
	open?: () => Promise<ThreadStore>;
}

export class AskThread {
	msgs = $state<ThreadMessage[]>([]);
	ready = $state(false);
	busy = $state(false);
	failed = $state<AskErrorCode | null>(null);
	/** 等了超过 ASK_SLOW_MS 还没回来 */
	slow = $state(false);
	/** 现在对着哪一节（null = 这节问不了） */
	sessionId = $state<string | null>(null);
	#store: ThreadStore | null = null;
	/** 这一节在本页答成过一次 = 服务端缓存热了，之后按短超时等 */
	#hot = false;
	#gen = 0;
	#d: Required<AskThreadDeps>;

	constructor(deps: AskThreadDeps) {
		this.#d = { track: () => {}, ask: askSession, warm: warmSession, open: () => openThreads(), ...deps };
	}

	/** 换到某一节（读回本机线程）；null = 这节问不了 */
	async use(sid: string | null): Promise<void> {
		const my = ++this.#gen;
		this.sessionId = sid;
		this.ready = false;
		this.msgs = [];
		this.failed = null;
		this.#hot = false;
		if (!sid) {
			this.ready = true;
			return;
		}
		this.#store ??= await this.#d.open();
		const got = await this.#store.load(sid).catch(() => []);
		if (my !== this.#gen) return;
		this.msgs = got;
		this.ready = true;
	}

	async send(text: string, again = false): Promise<void> {
		const sid = this.sessionId;
		const store = this.#store;
		const qq = text.trim().slice(0, ASK_Q_MAX);
		if (!sid || !qq || this.busy || !store) return;
		const before = again ? this.msgs.slice(0, -1) : this.msgs;
		if (!again) {
			const m: ThreadMessage = { role: 'user', text: qq, at: Date.now() };
			this.msgs = [...this.msgs, m];
			void store.append(sid, m).catch(() => {});
		}
		this.busy = true;
		this.failed = null;
		this.slow = false;
		const slowTimer = setTimeout(() => (this.slow = true), ASK_SLOW_MS);
		const r = await this.#d.ask({ sessionId: sid, surface: this.#d.surface, q: qq, history: historyOf(before) }, { timeoutMs: this.#hot ? ASK_TIMEOUT_MS : ASK_FIRST_TIMEOUT_MS });
		clearTimeout(slowTimer);
		this.busy = false;
		this.slow = false;
		if (this.sessionId !== sid) return;
		if (!r.ok) {
			this.failed = r.code;
			this.#d.track('hub_error', { code: r.code, ms: r.ms });
			return;
		}
		this.#hot = true;
		const m: ThreadMessage = { role: 'assistant', parts: partsOf(r), found: r.found, meta: r.meta, at: Date.now() };
		this.msgs = [...this.msgs, m];
		void store.append(sid, m).catch(() => {});
		this.#d.track('hub_ask', {
			found: r.found,
			ms: r.ms,
			segs: r.segments.length,
			cites: r.meta?.cites_total ?? 0,
			dropped: r.meta?.cites_dropped ?? 0,
			moved: r.meta?.cites_moved ?? 0,
			tokens_in: r.meta?.tokens_in ?? 0,
			tokens_out: r.meta?.tokens_out ?? 0,
			cache_hit: r.meta?.cache_hit ?? 0,
			hedged: r.meta?.hedged ?? false,
			garble: r.meta?.garble_hits ?? 0,
			winner: r.meta?.winner ?? '',
			again
		});
	}

	retry(): void {
		const last = this.msgs.at(-1);
		if (last?.role === 'user') void this.send(last.text, true);
	}

	async clear(): Promise<void> {
		if (!this.sessionId || !this.#store) return;
		await this.#store.clear(this.sessionId).catch(() => {});
		this.msgs = [];
		this.failed = null;
	}

	/** 光标进框就让服务端先读这节课（同一节 5 分钟一次，ask.ts 里去重） */
	warm(): void {
		const sid = this.sessionId;
		if (!sid) return;
		void this.#d.warm(sid).then((sent) => {
			if (sent) this.#d.track('hub_warm', {});
		});
	}
}
