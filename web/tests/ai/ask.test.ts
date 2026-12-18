// lib/ai/ask.ts 的判据：SSE 解析成段落 + 引文、各种失败归一成 AskError.code、15 s 判超时、请求体形状。
// 全部注入假 fetch，不连网、不花钱。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { askSession, parseSse, segmentsOf, warmSession, _resetWarm, ASK_HISTORY_MAX, WARM_TTL_MS } from '../../src/lib/ai/ask.ts';
import { useFakeStorage } from '../helpers/storage.ts';

const CODE = 'cl-owen-0123456789abcdef';
const SID = 's_0123456789ab';
beforeEach(() => useFakeStorage());

const sse = (events: unknown[]) => events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('');
const ref = (seq: number, status = 'verified') => ({ kind: 'session', sid: SID, seq: [seq, seq], t: [seq * 10, seq * 10], quote: { exact: `line ${seq}` }, status });
const OK = sse([
	{ type: 'start', id: 'a_1' },
	{ type: 'text', text: '第一段', verified: true },
	{ type: 'cite', refs: [ref(12), ref(14, 'moved')] },
	{ type: 'text', text: '第二段，引文被核掉了', verified: false },
	{ type: 'cite', refs: [] },
	{ type: 'data-meta', found: true, cites_total: 3, cites_dropped: 1, cites_moved: 1, upstream: 'cmd:200', tokens_in: 9000, tokens_out: 200, cache_hit: 8000, ms: 3100 },
	{ type: 'done' }
]);

function fake(res: () => Response | Promise<Response>) {
	const calls: { url: string; init: RequestInit; body: Record<string, unknown> }[] = [];
	const fetch = async (url: string, init: RequestInit) => {
		calls.push({ url, init, body: JSON.parse(String(init.body)) });
		return res();
	};
	return { calls, fetch };
}

test('成功：段落、引文（带 status）、meta；请求体是 v1 单节形状', async () => {
	const f = fake(() => new Response(OK, { status: 200, headers: { 'content-type': 'text/event-stream' } }));
	const r = await askSession(
		{ sessionId: SID, surface: 'class', q: '  什么是弹性？ ', history: Array.from({ length: 6 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', text: `h${i}` }) as const) },
		{ fetch: f.fetch, code: CODE }
	);
	assert.ok(r.ok);
	if (!r.ok) return;
	assert.equal(r.id, 'a_1');
	assert.equal(r.found, true);
	assert.deepEqual(r.segments.map((s) => [s.text, s.verified, s.refs.map((x) => [x.seq[0], x.status])]), [
		['第一段', true, [[12, 'verified'], [14, 'moved']]],
		['第二段，引文被核掉了', false, []]
	]);
	assert.equal(r.meta?.cache_hit, 8000);
	assert.match(f.calls[0].url, /\/v1\/ai\/ask$/);
	const b = f.calls[0].body;
	assert.deepEqual(b.scope, { kind: 'session', session_id: SID });
	assert.equal(b.q, '什么是弹性？');
	assert.equal((b.history as unknown[]).length, ASK_HISTORY_MAX);
	assert.equal(b.surface, 'class', '哪一页问就带哪一页');
	const h = new Headers(f.calls[0].init.headers);
	assert.equal(h.get('authorization'), `Bearer ${CODE}`);
	assert.equal(h.get('x-classlive-call'), 'ask');
});

test('没讲过：found=false 照样是成功', async () => {
	const body = sse([{ type: 'start', id: 'a' }, { type: 'text', text: '这节课没讲到。', verified: false }, { type: 'cite', refs: [] }, { type: 'data-meta', found: false }, { type: 'done' }]);
	const r = await askSession({ sessionId: SID, surface: 'after', q: 'x' }, { fetch: fake(() => new Response(body)).fetch, code: CODE });
	assert.ok(r.ok && r.found === false);
});

test('失败归一：HTTP 4xx 的 error、流里的 upstream、空回答、网络断', async () => {
	const cases: [Response | Error, string][] = [
		[new Response(JSON.stringify({ error: 'rate_limited' }), { status: 429 }), 'rate_limited'],
		[new Response(JSON.stringify({ error: 'wallet_empty', limit: 'day' }), { status: 402 }), 'wallet_empty'],
		[new Response(JSON.stringify({ error: 'session_not_found' }), { status: 404 }), 'session_not_found'],
		[new Response(JSON.stringify({ error: 'session_deleted' }), { status: 410 }), 'session_deleted'],
		[new Response(JSON.stringify({ error: 'too_long' }), { status: 413 }), 'too_long'],
		[new Response(sse([{ type: 'start', id: 'a' }, { type: 'error', code: 'upstream' }, { type: 'done' }])), 'upstream'],
		[new Response(sse([{ type: 'start', id: 'a' }, { type: 'done' }])), 'upstream'],
		[new TypeError('Failed to fetch'), 'network']
	];
	for (const [res, code] of cases) {
		const r = await askSession({ sessionId: SID, surface: 'after', q: 'x' }, {
			fetch: async () => { if (res instanceof Error) throw res; return res; },
			code: CODE
		});
		assert.ok(!r.ok, code);
		if (!r.ok) assert.equal(r.code, code);
	}
});

test('超时：到墙钟回 timeout（可重试），不挂住', async () => {
	const never = async (_u: string, init: RequestInit) =>
		new Promise<Response>((_, reject) => init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError'))));
	const t0 = Date.now();
	const r = await askSession({ sessionId: SID, surface: 'after', q: 'x' }, { fetch: never, code: CODE, timeoutMs: 50 });
	assert.ok(!r.ok);
	if (!r.ok) assert.equal(r.code, 'timeout');
	assert.ok(Date.now() - t0 < 2000);
});

test('parseSse / segmentsOf：坏块与不认识的事件跳过；cite 归前一段', () => {
	const evs = parseSse('data: {"type":"text","text":"a"}\n\ndata: {bad\n\ndata: {"type":"visual","kind":"sd"}\n\ndata: {"type":"cite","refs":[{"kind":"session","sid":"s_0123456789ab","seq":[3,3]},{"kind":"nope"}]}\n\n');
	assert.deepEqual(evs.map((e) => e.type), ['text', 'visual', 'cite']);
	const segs = segmentsOf(evs);
	assert.equal(segs.length, 1);
	assert.deepEqual(segs[0].refs.map((r) => r.seq), [[3, 3]]);
});

test('预热：body 是 warm:true、同一节 5 分钟内只发一次、别的节照发、失败不抛', async () => {
	_resetWarm();
	const f = fake(() => new Response(JSON.stringify({ ok: true, warm: 'started' }), { status: 202 }));
	let t = 1_000_000;
	const now = () => t;
	assert.equal(await warmSession(SID, { fetch: f.fetch, code: CODE, now }), true);
	assert.deepEqual(f.calls[0].body, { v: 1, scope: { kind: 'session', session_id: SID }, warm: true });
	assert.match(f.calls[0].url, /\/v1\/ai\/ask$/);
	t += WARM_TTL_MS - 1;
	assert.equal(await warmSession(SID, { fetch: f.fetch, code: CODE, now }), false);
	assert.equal(await warmSession('s_ba9876543210', { fetch: f.fetch, code: CODE, now }), true);
	t += 2;
	assert.equal(await warmSession(SID, { fetch: f.fetch, code: CODE, now }), true);
	assert.equal(f.calls.length, 3);
	const bad = await warmSession('s_000000000001', { fetch: async () => { throw new TypeError('offline'); }, code: CODE, now });
	assert.equal(bad, false);
});
