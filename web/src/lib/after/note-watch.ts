// lib/after/note-watch.ts —— 课后页「笔记」这一格的状态：问服务器这节的笔记写到哪了，写好了就把 HTML 取回来。
// 对外：watchNote(api, serverId, onchange) → { stop }；noteLoader(api, serverId) 是它每一轮做的事（判据直接调它，不走定时器）。
// 轮询节奏归 lib/summary/poll.ts（10 s 起、失败退避到 60 s、回前台补一轮）；这里只管「服务器回什么 → 界面说什么」。
import { ApiError, type LiveSummary, type SessionView } from '../api';
import { pollEvery, type PollState } from '../summary/poll';

/** loading = 还没问到；none = 没传到服务器；skipped = 还没要笔记（12-17 P2a 起下课都不排，课后页点了才生成）；
 *  waiting = 服务器还没开始写（含下课还没送达）；
 *  writing = 正在写；done = 写好了；failed = 写失败；missing = 服务器上没这节；gone = 数据已删 */
export type NoteStatus = 'loading' | 'none' | 'skipped' | 'waiting' | 'writing' | 'done' | 'failed' | 'missing' | 'gone';

export interface NoteView {
	status: NoteStatus;
	html?: string;
	expires?: number | null;
	/** 笔记出来之前垫着的实时总结 */
	summary?: LiveSummary | null;
	/** failed 时：「再试一次」还能点几次（老 Worker 不给 = 0，不给按钮） */
	retriesLeft?: number;
	/** waiting / writing 时：任务什么时候排上的（毫秒；页上「已等 N 分钟」） */
	queuedAt?: number | null;
}

export interface NoteApi {
	getSession(id: string): Promise<SessionView>;
	getNote(id: string, fmt: 'html'): Promise<string | null>;
	getSummary(id: string): Promise<LiveSummary | null>;
}

/** 一轮：问一次账本，按状态决定取不取 HTML / 总结、停不停。HTML 只取一次。 */
export function noteLoader(api: NoteApi, id: string): () => Promise<{ value: NoteView; done?: boolean }> {
	let htmlFetched = false;
	return async () => {
		try {
			const s = await api.getSession(id);
			const n = s.note;
			const expires = n?.expires_at ? Date.parse(n.expires_at) || null : null;
			if (n?.state === 'done' && !htmlFetched) {
				const html = await api.getNote(id, 'html');
				// 账本说 done、对象还没到 R2（极短的窗口）：当作还在写，下轮再取
				if (!html) return { value: { status: 'writing', expires } };
				htmlFetched = true;
				// 伴学面板的章节也要这份实时总结（笔记好了也要）；取不到不挡笔记
				const summary = await api.getSummary(id).catch(() => null);
				return { value: { status: 'done', html, expires, summary }, done: true };
			}
			const summary = await api.getSummary(id).catch(() => null);
			// 还没要笔记：不轮询（没有任务会来），等人点「生成笔记」；实时总结照样垫在生成卡下面
			if (!n && s.note_skipped) return { value: { status: 'skipped', summary }, done: true };
			if (n?.state === 'failed') return { value: { status: 'failed', summary, expires, retriesLeft: n.retries_left ?? 0 }, done: true };
			const queuedAt = n?.queued_at ? Date.parse(n.queued_at) || null : null;
			return { value: { status: n?.state === 'running' ? 'writing' : 'waiting', summary, expires, queuedAt } };
		} catch (e) {
			if (e instanceof ApiError && e.kind === 'not_found') return { value: { status: 'missing' }, done: true };
			if (e instanceof ApiError && e.kind === 'gone') return { value: { status: 'gone' }, done: true };
			throw e;
		}
	};
}

export function watchNote(api: NoteApi, id: string, onchange: (s: PollState<NoteView>) => void): { stop: () => void } {
	return pollEvery<NoteView>({ everyMs: 10_000, maxMs: 60_000, load: noteLoader(api, id), onchange });
}
