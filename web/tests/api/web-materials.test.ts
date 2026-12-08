// `lib/api/web-materials.ts` 的判据（docs/PLAN-web-notes-materials-20261208.md；返工按会话存）：
// 地址 / 方法 / 头 / body 形状（session_id 而不是课名），413 翻成 too_large。全部假 fetch，不连 Worker。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { ApiError, apiBase } from '../../src/lib/api/http.ts';
import { passcode } from '../../src/lib/api/identity.ts';
import { listMaterials, putMaterial } from '../../src/lib/api/web-materials.ts';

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

/** 记下每次调用（地址 / 方法 / 头 / body），按剧本回包 */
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

test('putMaterial：PUT /v1/web/materials，头是 web 那套，body 带 session_id', async () => {
	const { calls, fetch } = fakeFetch(() => new Response(null, { status: 204 }));
	await putMaterial(SID, 'wk1.pdf', 'chapter 1 text', { fetch });
	assert.equal(calls.length, 1);
	assert.equal(calls[0].url, `${apiBase()}/v1/web/materials`);
	assert.equal(calls[0].method, 'PUT');
	assert.equal(calls[0].headers.Authorization, `Bearer ${CODE}`);
	assert.equal(calls[0].headers['X-ClassLive-Client'], 'web');
	assert.equal(calls[0].headers['X-ClassLive-Call'], 'web_materials');
	assert.deepEqual(calls[0].body, { session_id: SID, name: 'wk1.pdf', text: 'chapter 1 text' });
});

test('putMaterial：413 翻成 ApiError(too_large)，reason 透传服务端错码', async () => {
	const { fetch } = fakeFetch(() => json(413, { error: 'too_large' }));
	await assert.rejects(putMaterial(SID, 'big.pdf', 'x', { fetch }), (e: unknown) => {
		assert.ok(e instanceof ApiError);
		assert.equal((e as ApiError).kind, 'too_large');
		assert.equal((e as ApiError).reason, 'too_large');
		return true;
	});
});

test('listMaterials：GET 带 session_id 查询串，回 files 元数据；形状不对的行丢掉', async () => {
	const { calls, fetch } = fakeFetch(() =>
		json(200, {
			files: [
				{ name: 'wk1.pdf', chars: 11, at: '2026-12-08T09:00:00Z' },
				{ name: 1, chars: 2 },
				null
			]
		})
	);
	const got = await listMaterials(SID, { fetch });
	assert.equal(calls[0].method, 'GET');
	assert.equal(calls[0].url, `${apiBase()}/v1/web/materials?session_id=${SID}`);
	assert.deepEqual(got.files, [{ name: 'wk1.pdf', chars: 11, at: '2026-12-08T09:00:00Z' }]);
	assert.deepEqual((await listMaterials(SID, { fetch: fakeFetch(() => json(200, {})).fetch })).files, [],
		'没给 files 也回空数组');
});
