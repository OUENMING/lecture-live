// `lib/api/web-course.ts` 的判据（契约 = docs/API-web-v0-20261117.md §3.11）：地址 / 方法 / 头 /
// body 形状，sig 的坏 session_id 本地就挡，course-pool 形状破了抛错不装成功，409/404 翻成哪个 kind。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { ApiError, apiBase } from '../../src/lib/api/http.ts';
import { passcode } from '../../src/lib/api/identity.ts';
import {
	getCoursePool,
	getSigs,
	putCourseMeta,
	putCourseNeg,
	putSig
} from '../../src/lib/api/web-course.ts';

const CODE = 'cl-owen-0123456789abcdef';
const SID = 's_3f9a1c2e7b40';

class FakeStorage {
	readonly map = new Map<string, string>();
	getItem(k: string): string | null {
		return this.map.get(k) ?? null;
	}
	setItem(k: string, v: string): void {
		this.map.set(k, String(v));
	}
}

/** 按剧本回包，记下每次调用的地址 / 方法 / body */
function fakeFetch(script: (n: number) => Response) {
	const calls: { url: string; method: string; body: unknown }[] = [];
	const fetch = async (url: string, init: RequestInit): Promise<Response> => {
		calls.push({
			url,
			method: String(init.method ?? ''),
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

test('putSig：PUT …/sig，头是 web 那套，body 只有 sig；空签名也照发', async () => {
	const { calls, fetch } = fakeFetch(() => json(200, { session_id: SID, terms: 0 }));
	await putSig(SID, {}, { fetch });
	assert.equal(calls.length, 1);
	assert.equal(calls[0].url, `${apiBase()}/v1/web/session/${SID}/sig`);
	assert.deepEqual(calls[0].body, { sig: {} });
	await putSig(SID, { curve: 3.07 }, { fetch });
	assert.deepEqual(calls[1].body, { sig: { curve: 3.07 } });
});

test('session_id 形状不对本地就挡：不发请求', async () => {
	const { calls, fetch } = fakeFetch(() => json(200, {}));
	await assert.rejects(() => putSig('local-1', {}, { fetch }), /session_id/);
	await assert.rejects(() => putCourseMeta('s_NOTHEX', { lecture: 'L1' }, { fetch }), /session_id/);
	assert.equal(calls.length, 0);
});

test('getSigs：GET /v1/web/sigs，坏行整行丢、negatives 只收字符串数组', async () => {
	const { calls, fetch } = fakeFetch(() =>
		json(200, {
			sigs: [
				{ session_id: SID, course: 'ECON10740', sig: { curve: 2 } },
				{ session_id: 's_ffffffffffff', course: 'FE', sig: 'bad' },
				null
			],
			negatives: { [SID]: ['FE', 7, 'IE3'], other: 'not-array' }
		})
	);
	const res = await getSigs({ fetch });
	assert.equal(calls[0].method, 'GET');
	assert.deepEqual(res.sigs, [{ session_id: SID, course: 'ECON10740', sig: { curve: 2 } }]);
	assert.deepEqual(res.negatives, { [SID]: ['FE', 'IE3'] });
});

test('getSigs 老回包（还没有 negatives 字段）：当空表，不炸', async () => {
	const { fetch } = fakeFetch(() => json(200, { sigs: [] }));
	assert.deepEqual(await getSigs({ fetch }), { sigs: [], negatives: {} });
});

test('putCourseMeta / putCourseNeg：只送给出的字段 / 否定对带 session_id', async () => {
	const { calls, fetch } = fakeFetch(() => json(200, { session_id: SID, course_suggest: ['FE'] }));
	await putCourseMeta(SID, { course_suggest: ['FE', 'IE3'] }, { fetch });
	assert.equal(calls[0].url, `${apiBase()}/v1/web/session/${SID}/course-meta`);
	assert.deepEqual(calls[0].body, { course_suggest: ['FE', 'IE3'] });
	await putCourseNeg(SID, 'FE', { fetch });
	assert.equal(calls[1].url, `${apiBase()}/v1/web/course-neg`);
	assert.deepEqual(calls[1].body, { session_id: SID, course: 'FE' });
});

test('getCoursePool：GET /v1/web/course-pool，df 只收有限正数', async () => {
	const { calls, fetch } = fakeFetch(() =>
		json(200, { n_docs: 57, df: { curve: 40, beta: 1, bad: 'x', neg: -1 } })
	);
	const pool = await getCoursePool({ fetch });
	assert.equal(calls[0].method, 'GET');
	assert.deepEqual(pool, { n_docs: 57, df: { curve: 40, beta: 1 } });
});

test('getCoursePool 形状破了：抛错不装成功（调用方拿不到池就回 none）', async () => {
	for (const bad of [{ df: { a: 1 } }, { n_docs: -1, df: {} }, { n_docs: 1 }, { n_docs: 1, df: [] }]) {
		const { fetch } = fakeFetch(() => json(200, bad));
		await assert.rejects(() => getCoursePool({ fetch }), /词池回包形状不对/);
	}
});

test('错误归一：409 neg_limit → quota 那族没有，回 server；404 → not_found', async () => {
	const { fetch } = fakeFetch(() => json(409, { error: 'neg_limit' }));
	let err: unknown;
	try {
		await putCourseNeg(SID, 'FE', { fetch });
	} catch (e) {
		err = e;
	}
	assert.ok(err instanceof ApiError && err.kind === 'server');
	const { fetch: f2 } = fakeFetch(() => json(404, { error: 'not_found' }));
	try {
		await putSig(SID, { a: 1 }, { fetch: f2 });
	} catch (e) {
		assert.ok(e instanceof ApiError && e.kind === 'not_found');
		return;
	}
	assert.fail('404 应当抛 ApiError');
});
