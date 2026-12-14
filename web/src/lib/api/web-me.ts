// lib/api/web-me.ts —— 「怎么称呼你」：通行码自己的昵称（docs/API-web-v0-20261117.md §3.13，2026-12-14）。
// 对外：getNick() · setNick(nick) · cachedNick()。
// 服务端是唯一真源（管理面板也读那份）；本机 `cl.nick` 只是缓存：首页先用它把问候语画出来，
// 拿到服务端那份再对齐，免得每次打开都先闪一下「没有名字」。归一规则只在服务端（passes-core.normalizeNick），
// 这里不另抄一份 —— setNick 返回的就是归一后的结果。
import { request, type FetchLike } from './http';
import * as storage from '../store/local';

const NICK_KEY = 'cl.nick';

export interface MeOptions {
	fetch?: FetchLike;
	deadlineMs?: number;
}

const asNick = (raw: unknown): string | null => {
	const n = raw && typeof raw === 'object' ? (raw as { nick?: unknown }).nick : null;
	return typeof n === 'string' && n.trim() ? n : null;
};

function remember(nick: string | null): void {
	if (nick) storage.set(NICK_KEY, nick);
	else storage.remove(NICK_KEY);
}

/** 本机缓存的昵称（没有 = null）；不联网 */
export function cachedNick(): string | null {
	const n = storage.get(NICK_KEY);
	return n && n.trim() ? n : null;
}

/** GET /v1/web/me —— 服务端那份；顺手更新本机缓存。失败抛 ApiError（界面决定吞不吞） */
export async function getNick(opts: MeOptions = {}): Promise<string | null> {
	const nick = asNick(await request<unknown>('/v1/web/me', undefined, { call: 'web_me', ...opts, method: 'GET' }));
	remember(nick);
	return nick;
}

/** PUT /v1/web/me —— 写自己的昵称；空串 = 清掉。返回服务端归一后的结果（null = 已清掉） */
export async function setNick(nick: string, opts: MeOptions = {}): Promise<string | null> {
	const out = asNick(await request<unknown>('/v1/web/me', { nick }, { call: 'web_me', ...opts, method: 'PUT' }));
	remember(out);
	return out;
}
