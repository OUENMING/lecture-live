// 我的课（笔记库）：服务器列表为准，并上这台电脑还没传完的课；按课名分组。纯函数，界面在 routes/after。
//
// 为什么要并：服务器列表跟着通行码走（换电脑也在），但刚下课、还没同步上的课只在本机；
// 两边的会话 id 不一样 —— 本机 id 开课时生成，服务器 id 由 live/sync.ts 存在 `cl.srv.<本机 id>`。

export interface ServerRow {
	session_id: string;
	course: string;
	created_at: string;
	lines_confirmed: number;
	title?: string;
}
export interface LocalRow {
	session_id: string;
	course: string;
	started_at: number;
	/** 下课时间；还没下课 / 不知道就缺 */
	ended_at?: number | null;
}

export interface LibItem {
	/** 课后页地址用的 id：本机有就用本机的（字幕不用再下载），没有就用服务器的 */
	id: string;
	local: string | null;
	server: string | null;
	course: string;
	title: string;
	at: number;
	/** 服务器确认的句数；只在本机的课不知道（null） */
	lines: number | null;
	/** 上了多少分钟：只有本机记了下课时间才知道 */
	minutes: number | null;
}

export interface LibGroup {
	/** '' = 没起名的课 */
	course: string;
	items: LibItem[];
}

/** 本机 id → 服务器 id（`cl.srv.*`），读不到给 null */
export type SrvOf = (local: string) => string | null;

export function libraryOf(server: readonly ServerRow[], local: readonly LocalRow[], srvOf: SrvOf): LibGroup[] {
	const bySrv = new Map(server.map((s) => [s.session_id, s]));
	const items: LibItem[] = [];
	const used = new Set<string>();
	for (const l of local) {
		const sid = srvOf(l.session_id);
		const s = sid ? bySrv.get(sid) : undefined;
		if (s) used.add(s.session_id);
		items.push({
			id: l.session_id,
			local: l.session_id,
			server: sid,
			// 改名是本机先改、服务器排队补发，所以本机的课名更新
			course: (l.course.trim() || s?.course.trim()) ?? '',
			title: s?.title?.trim() ?? '',
			at: l.started_at,
			lines: s ? s.lines_confirmed : null,
			minutes: l.ended_at ? Math.max(1, Math.round((l.ended_at - l.started_at) / 60000)) : null
		});
	}
	for (const s of server) {
		// 一句都没有的（开了马上关）不进库；本机那份已经并过的跳过
		if (used.has(s.session_id) || s.lines_confirmed <= 0) continue;
		items.push({
			id: s.session_id,
			local: null,
			server: s.session_id,
			course: s.course.trim(),
			title: s.title?.trim() ?? '',
			at: Date.parse(s.created_at) || 0,
			lines: s.lines_confirmed,
			minutes: null
		});
	}
	items.sort((a, b) => b.at - a.at);

	const groups = new Map<string, LibItem[]>();
	for (const it of items) {
		const k = it.course;
		const g = groups.get(k);
		if (g) g.push(it);
		else groups.set(k, [it]);
	}
	// 没起名的放最前（要你动手的），其余按最近一节排
	const out = [...groups].map(([course, its]) => ({ course, items: its }));
	return out.sort((a, b) => (a.course === '' ? -1 : b.course === '' ? 1 : b.items[0].at - a.items[0].at));
}

/** 课后页拿到的 id 可能是本机的，也可能是服务器的（首页「最近的笔记」、换了电脑） */
export function resolveSession(
	id: string,
	local: readonly LocalRow[],
	srvOf: SrvOf
): { local: string | null; server: string | null } {
	if (local.some((l) => l.session_id === id)) return { local: id, server: srvOf(id) };
	const hit = local.find((l) => srvOf(l.session_id) === id);
	return hit ? { local: hit.session_id, server: id } : { local: null, server: id };
}

/** 行首的日期两行：「12 月 1 日」「周二，52 分钟」 */
export function dayParts(at: number, minutes: number | null): { day: string; sub: string } {
	const d = new Date(at);
	const week = '周' + '日一二三四五六'[d.getDay()];
	return { day: `${d.getMonth() + 1} 月 ${d.getDate()} 日`, sub: minutes ? `${week}，${minutes} 分钟` : week };
}

export interface SearchLine {
	seq: number;
	en: string;
	zh: string;
}
export interface SearchHit {
	item: LibItem;
	/** 命中的那句（截前后一段）；只命中标题 / 课名时为 null */
	snip: { before: string; match: string; after: string; seq: number } | null;
	/** 这节一共几句命中 */
	count: number;
}

const AROUND = 24;

/** 搜标题、课名和这台电脑上的字幕（英文 + 中文）。不分大小写；每节只给一条，命中多的在前，同样多按新的在前。 */
export function searchLibrary(
	items: readonly LibItem[],
	linesOf: (local: string) => readonly SearchLine[] | undefined,
	query: string,
	max = 50
): SearchHit[] {
	const q = query.trim().toLowerCase();
	if (!q) return [];
	const out: SearchHit[] = [];
	for (const it of items) {
		const head = `${it.title}\n${it.course}`.toLowerCase().includes(q);
		let count = 0;
		let snip: SearchHit['snip'] = null;
		for (const l of (it.local && linesOf(it.local)) || []) {
			for (const text of [l.zh, l.en]) {
				const i = text.toLowerCase().indexOf(q);
				if (i < 0) continue;
				count++;
				if (!snip) {
					const a = Math.max(0, i - AROUND);
					const b = Math.min(text.length, i + q.length + AROUND);
					snip = {
						before: (a > 0 ? '…' : '') + text.slice(a, i),
						match: text.slice(i, i + q.length),
						after: text.slice(i + q.length, b) + (b < text.length ? '…' : ''),
						seq: l.seq
					};
				}
				break; // 一句只算一次
			}
		}
		if (head || count) out.push({ item: it, snip, count });
	}
	out.sort((a, b) => b.count - a.count || b.item.at - a.item.at);
	return out.slice(0, max);
}
