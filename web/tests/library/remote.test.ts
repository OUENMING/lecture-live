import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fetchRemote, type RemoteApi } from '../../src/lib/library/remote.ts';
import type { SessionView } from '../../src/lib/api/web-session.ts';

const view = (o: Partial<SessionView> = {}): SessionView => ({
	session_id: 's_000000000001',
	course: 'SOC10020',
	state: 'ended',
	created_at: '2026-12-01T10:00:00Z',
	ended_at: '2026-12-01T10:50:00Z',
	lines_confirmed: 3,
	note: null,
	tombstone: null,
	...o
});

test('翻页拉全、秒数换算、元数据换成本机形状', async () => {
	const pages = [
		{ lines: [{ seq: 1, en: 'a', zh: '甲', t_ms: 1500 }, { seq: 2, en: 'b', zh: '' }], next_after: 2 },
		{ lines: [{ seq: 3, en: 'c', zh: '丙', t_ms: 9000 }] }
	];
	const afters: (number | undefined)[] = [];
	const api: RemoteApi = {
		getSession: async () => view(),
		getLines: async (_id, o) => (afters.push(o.after), pages[afters.length - 1])
	};
	const r = await fetchRemote(api, 's_000000000001');
	assert.deepEqual(afters, [undefined, 2]);
	assert.deepEqual(r.lines.map((l) => [l.seq, l.t_s, l.zh]), [[1, 1.5, '甲'], [2, 0, ''], [3, 9, '丙']]);
	assert.equal(r.meta.course, 'SOC10020');
	assert.equal(r.meta.started_at, Date.parse('2026-12-01T10:00:00Z'));
	assert.equal(r.meta.ended_at, Date.parse('2026-12-01T10:50:00Z'));
});

test('服务端翻页不前进也会停（不死循环）', async () => {
	let n = 0;
	const api: RemoteApi = {
		getSession: async () => view({ ended_at: null }),
		getLines: async () => (n++, { lines: [{ seq: 1, en: 'a', zh: '' }], next_after: 1 })
	};
	const r = await fetchRemote(api, 's_000000000001');
	assert.ok(n <= 2, `调了 ${n} 次`);
	assert.equal(r.meta.ended_at, null);
});

test('拿会话失败照样往上抛（课后页据此说「没连上」）', async () => {
	const api: RemoteApi = {
		getSession: async () => {
			throw new Error('net');
		},
		getLines: async () => ({ lines: [] })
	};
	await assert.rejects(fetchRemote(api, 's_000000000001'), /net/);
});
