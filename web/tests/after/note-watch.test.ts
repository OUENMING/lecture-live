// `lib/after/note-watch.ts` 的判据：服务器账本的每一种状态 → 课后页「笔记」那格说什么、停不停轮询。
// 直接调 noteLoader（一轮），不走定时器；假 api 记下每次调用。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { ApiError, type LiveSummary, type SessionView } from '../../src/lib/api/index.ts';
import { noteLoader, type NoteApi } from '../../src/lib/after/note-watch.ts';

const ID = 's_0123456789ab';
const SUM = { session_id: ID, chapters: [] } as unknown as LiveSummary;

function sess(note: Partial<NonNullable<SessionView['note']>> | null, extra: Partial<SessionView> = {}): SessionView {
	return {
		session_id: ID,
		course: 'ECON',
		state: 'ended',
		created_at: '2026-12-11T09:00:00Z',
		ended_at: '2026-12-11T09:50:00Z',
		lines_confirmed: 2,
		note: note && { job_id: 'j', state: 'queued', attempt: 1, note_md: null, note_html: null, expires_at: null, ...note },
		tombstone: null,
		...extra
	};
}

function fake(views: (SessionView | Error)[], html: (string | null)[] = []) {
	const calls: string[] = [];
	const api: NoteApi = {
		async getSession() {
			calls.push('session');
			const v = views.length > 1 ? views.shift()! : views[0];
			if (v instanceof Error) throw v;
			return v;
		},
		async getNote() {
			calls.push('note');
			return html.length > 1 ? html.shift()! : (html[0] ?? null);
		},
		async getSummary() {
			calls.push('summary');
			return SUM;
		}
	};
	return { api, calls };
}

test('还没开始写 → waiting，带上实时总结垫着，继续轮询', async () => {
	const { api } = fake([sess({ state: 'queued' })]);
	const r = await noteLoader(api, ID)();
	assert.deepEqual(r, { value: { status: 'waiting', summary: SUM, expires: null, queuedAt: null } });
});

test('排上队的时刻（P2a「已等 N 分钟」）：queued_at 换成毫秒；老 Worker 不给 = null', async () => {
	const r = await noteLoader(fake([sess({ state: 'running', queued_at: '2026-12-17T10:00:00Z' })]).api, ID)();
	assert.equal(r.value.queuedAt, Date.parse('2026-12-17T10:00:00Z'));
});

test('正在写 → writing；没有任务也没跳过 → waiting', async () => {
	assert.equal((await noteLoader(fake([sess({ state: 'running' })]).api, ID)()).value.status, 'writing');
	assert.equal((await noteLoader(fake([sess(null)]).api, ID)()).value.status, 'waiting');
});

test('写好了 → 取一次 HTML 就停；过期时间换成毫秒；实时总结也带上（伴学面板的章节要它）', async () => {
	const { api, calls } = fake([sess({ state: 'done', expires_at: '2027-01-01T00:00:00Z' })], ['<p>笔记</p>']);
	const r = await noteLoader(api, ID)();
	assert.deepEqual(r, { value: { status: 'done', html: '<p>笔记</p>', expires: Date.parse('2027-01-01T00:00:00Z'), summary: SUM }, done: true });
	assert.deepEqual(calls, ['session', 'note', 'summary']);
});

test('账本说 done、HTML 还没到 → 当作还在写，下一轮再取', async () => {
	const { api, calls } = fake([sess({ state: 'done' })], [null, '<p>到了</p>']);
	const load = noteLoader(api, ID);
	assert.deepEqual(await load(), { value: { status: 'writing', expires: null } });
	const r2 = await load();
	assert.equal(r2.value.status, 'done');
	assert.equal(r2.done, true);
	assert.deepEqual(calls, ['session', 'note', 'session', 'note', 'summary']);
});

test('还没要笔记（P2a：下课都不排）→ skipped 并停，实时总结照样垫在生成卡下面', async () => {
	const { api, calls } = fake([sess(null, { note_skipped: true })]);
	assert.deepEqual(await noteLoader(api, ID)(), { value: { status: 'skipped', summary: SUM }, done: true });
	assert.deepEqual(calls, ['session', 'summary']);
});

test('写失败 → failed 并停，总结照给；「再试一次」次数从服务端来，老 Worker 不给 = 0', async () => {
	const r = await noteLoader(fake([sess({ state: 'failed', retries_left: 2 })]).api, ID)();
	assert.deepEqual(r, { value: { status: 'failed', summary: SUM, expires: null, retriesLeft: 2 }, done: true });
	const old = await noteLoader(fake([sess({ state: 'failed' })]).api, ID)();
	assert.equal(old.value.retriesLeft, 0);
});

test('服务器上没这节 / 已删 → missing / gone 并停；别的错往外抛（交给轮询退避）', async () => {
	const nf = new ApiError('not_found', 'session_not_found', 'x', 404);
	const gone = new ApiError('gone', 'session_deleted', 'x', 410);
	assert.deepEqual(await noteLoader(fake([nf]).api, ID)(), { value: { status: 'missing' }, done: true });
	assert.deepEqual(await noteLoader(fake([gone]).api, ID)(), { value: { status: 'gone' }, done: true });
	await assert.rejects(noteLoader(fake([new Error('fetch')]).api, ID)(), /fetch/);
});
