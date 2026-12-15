// `lib/api/web-me.ts` 的判据：地址 / 方法 / body、本机缓存 `cl.nick` 的写入与清空、2xx 非 JSON 当没有昵称；
// 外加界面输入框上限与服务端 NICK_MAX 互钉（服务端从源码文本里读，同 identity.test.ts 的做法）。全部假 fetch，不连 Worker。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { beforeEach, test } from 'node:test';
import { apiBase } from '../../src/lib/api/http.ts';
import { passcode } from '../../src/lib/api/identity.ts';
import { cachedNick, getNick, setNick } from '../../src/lib/api/web-me.ts';
import { FakeStorage, useFakeStorage } from '../helpers/storage.ts';

const CODE = 'cl-owen-0123456789abcdef';
let store: FakeStorage;

function fakeFetch(res: () => Response) {
	const calls: { url: string; method: string; body: string | undefined }[] = [];
	const fetch = async (url: string, init: RequestInit): Promise<Response> => {
		calls.push({ url, method: String(init.method ?? ''), body: init.body === undefined ? undefined : String(init.body) });
		return res();
	};
	return { calls, fetch };
}
const json = (body: unknown): Response => new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });

beforeEach(() => {
	store = new FakeStorage();
	useFakeStorage(store);
	passcode.set(CODE);
});

test('getNick：GET /v1/web/me 不带 body；拿到的写进本机缓存', async () => {
	const { calls, fetch } = fakeFetch(() => json({ nick: '小明' }));
	assert.equal(await getNick({ fetch }), '小明');
	assert.deepEqual(calls, [{ url: `${apiBase()}/v1/web/me`, method: 'GET', body: undefined }]);
	assert.equal(cachedNick(), '小明');
});

test('setNick：PUT {nick}；返回服务端归一后的值并缓存；清空 = null 且删缓存', async () => {
	const a = fakeFetch(() => json({ nick: 'Ming' }));
	assert.equal(await setNick(' Ming ', { fetch: a.fetch }), 'Ming');
	assert.equal(a.calls[0].method, 'PUT');
	assert.deepEqual(JSON.parse(a.calls[0].body!), { nick: ' Ming ' });
	assert.equal(cachedNick(), 'Ming');
	const b = fakeFetch(() => json({ nick: null }));
	assert.equal(await setNick('', { fetch: b.fetch }), null);
	assert.equal(cachedNick(), null);
});

test('2xx 但不是 JSON / 没有 nick：当没有昵称，缓存清掉', async () => {
	store.setItem('cl.nick', '旧名');
	const { fetch } = fakeFetch(() => new Response('ok', { status: 200 }));
	assert.equal(await getNick({ fetch }), null);
	assert.equal(cachedNick(), null);
});

test('慢网：GET 比「改 → 存」晚回来，旧值不盖掉刚存的缓存', async () => {
	let release!: () => void;
	const gate = new Promise<void>((r) => (release = r));
	const slow = async (): Promise<Response> => {
		await gate;
		return json({ nick: '旧名' });
	};
	const pending = getNick({ fetch: slow });
	await setNick('新名', { fetch: fakeFetch(() => json({ nick: '新名' })).fetch });
	release();
	await pending;
	assert.equal(cachedNick(), '新名');
});

test('输入框 maxlength 与服务端 NICK_MAX 是同一个数', () => {
	const web = path.resolve(import.meta.dirname, '../..');
	const server = fs.readFileSync(path.resolve(web, '../server/asr-worker/src/passes-core.js'), 'utf8');
	const ui = fs.readFileSync(path.resolve(web, 'src/lib/desk/Nick.svelte'), 'utf8');
	const max = server.match(/NICK_MAX\s*=\s*(\d+)/)?.[1];
	assert.ok(max, 'passes-core.js 里找不到 NICK_MAX');
	assert.equal(ui.match(/maxlength="(\d+)"/)?.[1], max);
});
