// `lib/course/end-match.ts` 的判据：三档走出真流程（假 fetch 按路径回包）、
// 任何一步失败回 none（池挂 / PUT sig 挂）、否定表把真课剔掉、本节不当自己的候选、
// suggest 两级（课号 → 章节标题）、rejectCourse 失败抛 ApiError、词池同会话只拉一次。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { ApiError, apiBase } from '../../src/lib/api/http.ts';
import { passcode } from '../../src/lib/api/identity.ts';
import { resetCoursePoolCache } from '../../src/lib/course/end-match.ts';
import { matchSession, rejectCourse } from '../../src/lib/course/end-match.ts';

const CODE = 'cl-owen-0123456789abcdef';
const SID = 's_3f9a1c2e7b40';
const FE = 's_0f0f0f0f0f0f';
const IE3 = 's_1e1e1e1e1e1e';

class FakeStorage {
	readonly map = new Map<string, string>();
	getItem(k: string): string | null {
		return this.map.get(k) ?? null;
	}
	setItem(k: string, v: string): void {
		this.map.set(k, String(v));
	}
}
const json = (status: number, body: unknown): Response =>
	new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

/** 按路径回包（404 = 没配的那条），记下每次调用的路径 / 方法 / body */
function routerFetch(routes: Record<string, { status?: number; body?: unknown }>) {
	const calls: { url: string; method: string; body: unknown }[] = [];
	const fetch = async (url: string, init: RequestInit): Promise<Response> => {
		const path = url.slice(apiBase().length);
		calls.push({
			url: path,
			method: String(init.method ?? ''),
			body: init.body === undefined ? undefined : JSON.parse(String(init.body))
		});
		const r = routes[path] ?? { status: 404, body: { error: 'not_found' } };
		return json(r.status ?? 200, r.body ?? {});
	};
	return { calls, fetch };
}

const W = Math.log(3); // 池 n_docs=2、df 全 1 → idf = log(1+2/1)
const mk = (keys: readonly string[]) => Object.fromEntries(keys.map((k) => [k, W]));
const T20 = 'abcdefghijklmnopqrst'.split('');
const POOL = { n_docs: 2, df: Object.fromEntries(T20.map((k) => [k, 1])) };
const SIG_URL = `/v1/web/session/${SID}/sig`;
const base = (sigs: unknown[], negatives: Record<string, string[]> = {}) => ({
	'/v1/web/course-pool': { body: POOL },
	[SIG_URL]: { body: {} },
	'/v1/web/sigs': { body: { sigs, negatives } }
});

beforeEach(() => {
	(globalThis as unknown as { localStorage: FakeStorage }).localStorage = new FakeStorage();
	passcode.set(CODE);
	resetCoursePoolCache();
});

test('guess：与一门课几乎全同 → 只猜一门，PUT 发的是本节签名', async () => {
	const { calls, fetch } = routerFetch(base([{ session_id: FE, course: 'FE', sig: mk(['a', 'b', 'c', 'd']) }]));
	const r = await matchSession({ serverId: SID, lines: ['a b c d'], fetch });
	assert.equal(r.tier, 'guess');
	assert.equal(r.candidates.length, 1);
	assert.equal(r.candidates[0].course, 'FE');
	assert.ok(Math.abs(r.candidates[0].score - 1) < 1e-9);
	assert.ok(r.reason.length > 0 && r.reason.length <= 3);
	const put = calls.find((c) => c.url === SIG_URL && c.method === 'PUT');
	assert.equal(Object.keys(put?.body?.sig ?? {}).length, 4, '空签名才怪——本节命中的 4 个词都存上');
});

test('ask：分够 T_ASK 但分不开第二名 → 不猜一门，给前 3 候选带分数', async () => {
	const { fetch } = routerFetch(
		base([
			{ session_id: FE, course: 'FE', sig: mk(T20) },
			{ session_id: IE3, course: 'IE3', sig: mk(T20.slice(0, 19)) }
		])
	);
	const r = await matchSession({ serverId: SID, lines: ['a b c d'], fetch });
	assert.equal(r.tier, 'ask');
	assert.deepEqual(r.candidates.map((c) => c.course), ['IE3', 'FE']);
	assert.ok(Math.abs(r.candidates[0].score - 4 / 19) < 1e-9);
});

test('none：与历史都不像（没有交集）→ 不提', async () => {
	const { fetch } = routerFetch(base([{ session_id: FE, course: 'FE', sig: mk(['e', 'f', 'g', 'h']) }]));
	const r = await matchSession({ serverId: SID, lines: ['a b c d'], fetch });
	assert.deepEqual(r, { tier: 'none', candidates: [], reason: [], suggest: '' });
});

test('池失败 → none：不发 PUT sig；suggest 是纯本地活，照给', async () => {
	const { calls, fetch } = routerFetch({ '/v1/web/course-pool': { status: 500, body: { error: 'upstream' } } });
	const r = await matchSession({ serverId: SID, lines: ['welcome to ECON10770 today'], chapters: ['章一'], fetch });
	assert.equal(r.tier, 'none');
	assert.equal(r.suggest, 'ECON10770', '课号照取（heardCode 优先）');
	assert.equal(calls.filter((c) => c.url === SIG_URL).length, 0, '拿不到池就算不了签名，一步都不再走');
});

test('PUT sig 失败 → none（存不上还判，下一节就比不了这节）', async () => {
	const { fetch } = routerFetch({ ...base([]), [SIG_URL]: { status: 500, body: { error: 'upstream' } } });
	const r = await matchSession({ serverId: SID, lines: ['a b c d'], fetch });
	assert.equal(r.tier, 'none');
});

test('否定表把真课剔掉：最像的 FE 被点过「不是」→ 整门不出候选', async () => {
	const { fetch } = routerFetch(base([{ session_id: FE, course: 'FE', sig: mk(['a', 'b', 'c', 'd']) }], { [SID]: ['FE'] }));
	const r = await matchSession({ serverId: SID, lines: ['a b c d'], fetch });
	assert.deepEqual(r.candidates, []);
	assert.equal(r.tier, 'none');
});

test('本节不当自己的候选：GET sigs 里那节与自己同 id → 剔掉，只剩 IE3 可比', async () => {
	const { fetch } = routerFetch(
		base([
			{ session_id: SID, course: 'FE', sig: mk(['a', 'b', 'c', 'd']) },
			{ session_id: IE3, course: 'IE3', sig: mk(['a', 'b', 'c', 'd']) }
		])
	);
	const r = await matchSession({ serverId: SID, lines: ['a b c d'], fetch });
	assert.equal(r.tier, 'guess');
	assert.equal(r.candidates[0].course, 'IE3', '自己那节（FE）不进来，否则打平抢第一');
});

test('没课名的节不当候选：空串 / 「未命名」直接跳过', async () => {
	const { fetch } = routerFetch(
		base([
			{ session_id: FE, course: '', sig: mk(['a', 'b', 'c', 'd']) },
			{ session_id: IE3, course: '未命名', sig: mk(['a', 'b', 'c', 'd']) }
		])
	);
	const r = await matchSession({ serverId: SID, lines: ['a b c d'], fetch });
	assert.equal(r.tier, 'none');
});

test('suggest 两级：没课号 → 第一个章节标题；都没有 → 空串', async () => {
	const f1 = routerFetch({ '/v1/web/course-pool': { status: 500, body: {} } });
	assert.equal(
		(await matchSession({ serverId: SID, lines: ['nothing here'], chapters: [' Week 3 Recap ', '章二'], fetch: f1.fetch })).suggest,
		'Week 3 Recap'
	);
	const f2 = routerFetch({ '/v1/web/course-pool': { status: 500, body: {} } });
	assert.equal((await matchSession({ serverId: SID, lines: ['plain words'], fetch: f2.fetch })).suggest, '');
});

test('词池同会话只拉一次（内存缓存，不进 localStorage）', async () => {
	const routes = base([]);
	const { calls, fetch } = routerFetch(routes);
	await matchSession({ serverId: SID, lines: ['a b c d'], fetch });
	await matchSession({ serverId: SID, lines: ['a b c d'], fetch });
	assert.equal(calls.filter((c) => c.url === '/v1/web/course-pool').length, 1);
});

test('rejectCourse：PUT /v1/web/course-neg，失败抛 ApiError（用户点的动作不吞）', async () => {
	// 接口没有 fetch 注入口（冻结的形状）：测试替全局 fetch（http.ts 缺省走它）
	const g = globalThis as { fetch?: unknown };
	const saved = g.fetch;
	try {
		const { calls, fetch } = routerFetch({ '/v1/web/course-neg': {} });
		g.fetch = fetch;
		await rejectCourse(SID, 'FE');
		assert.deepEqual(calls[0], { url: '/v1/web/course-neg', method: 'PUT', body: { session_id: SID, course: 'FE' } });
		const { fetch: bad } = routerFetch({ '/v1/web/course-neg': { status: 409, body: { error: 'neg_limit' } } });
		g.fetch = bad;
		await assert.rejects(
			() => rejectCourse(SID, 'FE'),
			(e: Error) => e instanceof ApiError && e.kind === 'server'
		);
	} finally {
		g.fetch = saved;
	}
});
