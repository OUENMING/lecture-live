// 只在服务器上的课（换了电脑、清过浏览器、从首页「最近的笔记」点进来）：把元数据和逐句拉回来，
// 摆成和本机一样的形状，课后页照常显示。只读：不补译、不写进本机库（Owen 12-09：不存本机笔记）。

import type { LinesPage, SessionView } from '../api/web-session';
import type { Line, SessionMeta } from '../store';

export interface RemoteApi {
	getSession(id: string): Promise<SessionView>;
	getLines(id: string, opts: { after?: number; limit?: number }): Promise<LinesPage>;
}

/** 一页最多 1000 句；一节课 2 小时也就两三千句，50 页是防服务端翻页不前进的死循环 */
const PAGE = 1000;
const MAX_PAGES = 50;

export async function fetchRemote(api: RemoteApi, id: string): Promise<{ meta: SessionMeta; lines: Line[] }> {
	const s = await api.getSession(id);
	const lines: Line[] = [];
	let after: number | undefined;
	for (let i = 0; i < MAX_PAGES; i++) {
		const p = await api.getLines(id, { after, limit: PAGE });
		for (const l of p.lines) {
			lines.push({ session_id: id, seq: l.seq, en: l.en, zh: l.zh, t_s: (l.t_ms ?? 0) / 1000 });
		}
		if (p.next_after === undefined || p.next_after === after || !p.lines.length) break;
		after = p.next_after;
	}
	const started = Date.parse(s.created_at) || 0;
	const ended = s.ended_at ? Date.parse(s.ended_at) || null : null;
	return {
		meta: { session_id: id, course: s.course ?? '', started_at: started, ended_at: ended, acked_seq: lines.length },
		lines
	};
}
