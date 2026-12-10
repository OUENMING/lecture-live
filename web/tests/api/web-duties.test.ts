// `lib/api/web-duties.ts` 的判据：地址 / 方法 / 头 / body 形状；getRecap 的 404 = null。
// 全部假 fetch，不连 Worker。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { ApiError, apiBase } from '../../src/lib/api/http.ts';
import { passcode } from '../../src/lib/api/identity.ts';
import { getRecap, listDuties, putDutyDecision } from '../../src/lib/api/web-duties.ts';

const CODE = 'cl-owen-0123456789abcdef';
const SID = 's_0123456789ab';

class FakeStorage {
	readonly map = new Map<string, string>();
	getItem(k: string): string | null {
		return this.map.get(k) ?? null;
	}
	setItem(k: string, v: string): void {
		this.map.set(k, String(v));
	}
}

function fakeFetch(script: (n: number) => Response) {
	const calls: { url: string; method: string; headers: Record<string, string>; body: unknown }[] = [];
	const fetch = async (url: string, init: RequestInit): Promise<Response> => {
		calls.push({
			url,
			method: String(init.method ?? ''),
			headers: (init.headers ?? {}) as Record<string, string>,
			body: init.body === undefined ? undefined : JSON.parse(String(init.body))
		});
		return script(calls.length);
	};
	return { calls, fetch };
}

const json = (status: number, body: unknown): Response =>
	new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

beforeEach(() => {
	(globalThis as unknown as { localStorage: FakeStorage }).localStorage = new FakeStorage();
	passcode.set(CODE);
});

test('putDutyDecision：PUT /v1/web/session/:id/duties，头是 web 那套，body 就 {id, action}', async () => {
	const { calls, fetch } = fakeFetch(() => new Response(null, { status: 204 }));
	await putDutyDecision(SID, 'abc123def456', 'keep', undefined, { fetch });
	assert.equal(calls.length, 1);
	assert.equal(calls[0].url, `${apiBase()}/v1/web/session/${SID}/duties`);
	assert.equal(calls[0].method, 'PUT');
	assert.equal(calls[0].headers.Authorization, `Bearer ${CODE}`);
	assert.equal(calls[0].headers['X-ClassLive-Client'], 'web');
	assert.equal(calls[0].headers['X-ClassLive-Call'], 'web_recap');
	assert.deepEqual(calls[0].body, { id: 'abc123def456', action: 'keep' });
});

test('putDutyDecision：带 date → body 是 {id, action, date}；没带（undefined / 空串）就不进 body', async () => {
	const a = fakeFetch(() => new Response(null, { status: 204 }));
	await putDutyDecision(SID, 'abc123def456', 'keep', '2026-12-11', { fetch: a.fetch });
	assert.equal(a.calls.length, 1);
	assert.equal(a.calls[0].method, 'PUT');
	assert.deepEqual(a.calls[0].body, { id: 'abc123def456', action: 'keep', date: '2026-12-11' });

	const b = fakeFetch(() => new Response(null, { status: 204 }));
	await putDutyDecision(SID, 'abc123def456', 'keep', undefined, { fetch: b.fetch });
	assert.deepEqual(b.calls[0].body, { id: 'abc123def456', action: 'keep' }, 'date 没传就不进 body');

	const c = fakeFetch(() => new Response(null, { status: 204 }));
	await putDutyDecision(SID, 'abc123def456', 'keep', '', { fetch: c.fetch });
	assert.deepEqual(c.calls[0].body, { id: 'abc123def456', action: 'keep' }, '空串当没带');
});

test('putDutyDecision：action 不在 keep / ignore 里 → 本地就拒，不发请求', async () => {
	const { calls, fetch } = fakeFetch(() => new Response(null, { status: 204 }));
	await assert.rejects(putDutyDecision(SID, 'abc123def456', 'maybe' as 'keep', undefined, { fetch }));
	assert.equal(calls.length, 0);
});

test('putDutyDecision：id 不在本节 summary（404）照常抛 ApiError', async () => {
	const { fetch } = fakeFetch(() => json(404, { error: 'not_found' }));
	await assert.rejects(putDutyDecision(SID, 'fff999fff999', 'keep', undefined, { fetch }), (e: unknown) => {
		assert.ok(e instanceof ApiError);
		assert.equal((e as ApiError).status, 404);
		return true;
	});
});

test('getRecap：200 → {session_id, date, recap} 原样透传', async () => {
	const recap = {
		course: 'ECON 10770', date: '2026-12-01',
		points: [{ name: '停业价格', explain: 'x' }], stars: [], open: [], duties: [], tail: 't'
	};
	const { calls, fetch } = fakeFetch(() =>
		json(200, { session_id: SID, date: '2026-12-01', recap }));
	const hit = await getRecap('ECON 10770', { fetch });
	assert.equal(calls[0].url, `${apiBase()}/v1/web/recap?course=ECON+10770`);
	assert.equal(calls[0].method, 'GET');
	assert.deepEqual(hit, { session_id: SID, date: '2026-12-01', recap });
});

test('getRecap：404 not_ready = 还没有上一节回顾 → null，不抛', async () => {
	const { fetch } = fakeFetch(() => json(404, { error: 'not_ready' }));
	assert.equal(await getRecap('SOC10020', { fetch }), null);
});

test('getRecap：回包形状不对 → null；5xx 照常抛', async () => {
	const bad = fakeFetch(() => json(200, { nope: 1 }));
	assert.equal(await getRecap('X', { fetch: bad.fetch }), null);
	const broken = fakeFetch(() => json(502, { error: 'upstream' }));
	await assert.rejects(getRecap('X', { fetch: broken.fetch }), (e: unknown) => {
		assert.ok(e instanceof ApiError);
		assert.equal((e as ApiError).status, 502);
		return true;
	});
});

test('listDuties：GET /v1/web/duties?decision=（缺省 keep）；回包原样给、没有 duties 当空数组', async () => {
	const rows = [{ id: 'abc123def456', type: '作业截止', title: 'Problem set 6', quote: 'ps6',
		date: '2026-12-15', alt_date: '2026-12-11', phrase: 'next Friday', undecided: false,
		course: 'ECON10770', session_id: SID, session_date: '2026-12-09' }];
	const { calls, fetch } = fakeFetch(() => json(200, { duties: rows }));
	assert.deepEqual(await listDuties('keep', { fetch }), rows);
	assert.equal(calls[0].method, 'GET');
	assert.equal(calls[0].url, `${apiBase()}/v1/web/duties?decision=keep`);
	assert.deepEqual(await listDuties(undefined, { fetch }), rows, '缺省 keep');
	assert.deepEqual(await listDuties('undecided', { fetch }), rows, '三种都透传');

	const empty = fakeFetch(() => json(200, {}));
	assert.deepEqual(await listDuties('ignore', { fetch: empty.fetch }), [], '回包没有 duties = 空数组');
});

test('listDuties：decision 不是三个之一 → 本地就抛，一个请求都不发', async () => {
	const { calls, fetch } = fakeFetch(() => json(200, { duties: [] }));
	await assert.rejects(() => listDuties('maybe', { fetch }), /keep \/ ignore \/ undecided/);
	assert.equal(calls.length, 0);
});
