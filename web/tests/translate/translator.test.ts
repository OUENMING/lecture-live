// Translator 的行为判据（不连网）：并发上限、失败重试一次后放弃、草稿只译最新、旧的作废。
//
// 请求体用真的 `rt.py`（Node 的 pyodide），所以「拼装 + 解析 + 重试」是同一份代码在跑；
// 网络那一层换成 `fakeFetch`，SSE 还按任意位置切开 —— 三件事都在这一层验，不靠真上游。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { loadPyodide } from 'pyodide';
import type { PyodideLike } from '../../src/lib/core/pyodide-runtime.ts';
import { pyPromptFromPyodide, type PromptBuilder } from '../../src/lib/translate/prompt.ts';
import { Translator, type ChatFn } from '../../src/lib/translate/translator.ts';
import { streamChat } from '../../src/lib/translate/stream.ts';
import { fakeFetch, sseText, type Recorded, type Scripted } from './fake-fetch.ts';

const CORE_PY = path.resolve(import.meta.dirname, '../../static/core-py');
const PYODIDE_DIR = path.dirname(new URL(import.meta.resolve('pyodide/package.json')).pathname);

let booted: Promise<PromptBuilder> | null = null;

function prompt(): Promise<PromptBuilder> {
	booted ??= (async () => {
		const { files } = JSON.parse(fs.readFileSync(path.join(CORE_PY, 'manifest.json'), 'utf8')) as {
			files: string[];
		};
		const py = (await loadPyodide({
			indexURL: `${PYODIDE_DIR}/`,
			stdout: () => {}
		})) as unknown as PyodideLike;
		for (const rel of files) {
			const dst = `/core-py/${rel}`;
			py.FS.mkdirTree(dst.slice(0, dst.lastIndexOf('/')));
			py.FS.writeFile(dst, new Uint8Array(await fs.promises.readFile(path.join(CORE_PY, rel))));
		}
		py.runPython(
			'import sys\n' +
				'if "/core-py" not in sys.path: sys.path.insert(0, "/core-py")\n' +
				'import rt\n' +
				'build_request = rt.build_request\n' +
				'build_draft_request = rt.build_draft_request\n' +
				'draft_begin = rt.draft_begin\n' +
				'draft_accept = rt.draft_accept\n' +
				'draft_final = rt.draft_final\n'
		);
		return pyPromptFromPyodide(py);
	})();
	return booted;
}

const ZH = '期中考试覆盖第一到三章。';
const EN = 'The midterm covers chapters one to three.';

function finalSse(zh = ZH, en = EN): string {
	return sseText(['ZH: ', zh, '\n', `EN: ${en}`]);
}

/** 造一个 Translator，`chat` 走真的 `streamChat` + 假 fetch。 */
function make(
	p: PromptBuilder,
	script: Scripted[]
): {
	tr: Translator;
	calls: Recorded[];
	events: { seg: number; zh: string; en: string; done: boolean; failed: boolean }[];
	drafts: string[];
	sleeps: number[];
} {
	const ff = fakeFetch(script);
	const sleeps: number[] = [];
	const events: { seg: number; zh: string; en: string; done: boolean; failed: boolean }[] = [];
	const drafts: string[] = [];
	const chat: ChatFn = (opts) => streamChat({ ...opts, fetch: ff.fetch });
	const tr = new Translator({
		prompt: p,
		// 与桌面一致：翻译不带调用类（`llm_client.headers(key)` 不传 call_class）
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat,
		onFinal: (ev) => events.push(ev),
		onDraft: (ev) => drafts.push(ev.zh),
		// 退避不真等：只记下每次要等多久；random 钉在 0.5 让时长可复现
		sleep: async (ms) => {
			sleeps.push(ms);
		},
		random: () => 0.5
	});
	return { tr, calls: ff.calls, events, drafts, sleeps };
}

test('定稿句：请求体、请求头、增量上屏、最终两行都对', async () => {
	const p = await prompt();
	const { tr, calls, events } = make(p, [{ sse: finalSse(), cuts: [7, 40, 120] }]);
	await tr.final(1, 'the midterm covers chapters one to three.', 1.5);

	assert.equal(calls.length, 1);
	const rec = calls[0];
	assert.equal(rec.url, 'https://example.test/v1/chat/completions');
	assert.equal(rec.headers['X-ClassLive-Call'], undefined, '翻译不带调用类（与桌面 llm_client.headers(key) 同）');
	assert.equal(rec.body.stream, true);
	assert.equal(rec.body.model, 'deepseek-flash');
	assert.equal(rec.body.max_tokens, 220, '短句仍是 220');
	assert.deepEqual(rec.body.thinking, { type: 'disabled' });
	const want = await p.final('the midterm covers chapters one to three.', [], undefined);
	assert.equal(rec.body.messages[0].content, want.system);
	assert.equal(rec.body.messages[1].content, want.user);

	// 中间态：中文是累积的，不许回退成更短的串
	let prev = '';
	for (const e of events) {
		assert.ok(e.zh.startsWith(prev), `中文中间态退化了：${JSON.stringify([prev, e.zh])}`);
		prev = e.zh;
	}
	const last = events[events.length - 1];
	assert.equal(last.done, true);
	assert.equal(last.failed, false);
	assert.equal(last.zh, ZH);
	assert.equal(last.en, EN);
	// 前文窗口：下一句带上这句的修正英文
	assert.deepEqual([...tr.context], [EN]);
});

test('4xx 失败：立刻重试一次、两次都失败就标 failed，后面照常翻（不退避）', async () => {
	const p = await prompt();
	const { tr, calls, events, sleeps } = make(p, [
		{ status: 403 },
		{ status: 403 },
		{ sse: finalSse('第二句译文。', 'The second sentence.') }
	]);
	await tr.final(1, 'the midterm covers chapters one to three.');
	const failed = events.filter((e) => e.done && e.failed);
	assert.equal(failed.length, 1, '两次失败后必须落一条 failed');
	assert.equal(failed[0].zh, '', '失败那句没有中文（界面显示英文）');
	assert.equal(failed[0].en, 'the midterm covers chapters one to three.');
	assert.equal(calls.length, 2, '4xx 不是基础设施抖动：只许立刻重试一次（共两次请求）');
	assert.deepEqual(sleeps, [], '4xx 不退避');

	await tr.final(2, 'the second sentence.');
	const ok = events.filter((e) => e.done && !e.failed);
	assert.equal(ok.length, 1);
	assert.equal(ok[0].zh, '第二句译文。', '失败之后下一句照常翻');
});

// 2026-11-23 12:20Z 实测：通行码 DO 约 15 s 不可用，Worker 回 503 passes_unavailable；
// 旧口径两次请求隔 ~20 ms，第 174–178 句整串丢译文。AWS Builders Library / Google SRE / Cloudflare DO 文档
// 都要求：基础设施类失败（网络断 / 5xx）退避 + 抖动 + 限次。
test('503（DO 抖动）：退避重试，恢复后这句照样译出来', async () => {
	const p = await prompt();
	const { tr, calls, events, sleeps } = make(p, [{ status: 503 }, { status: 503 }, { status: 503 }, { sse: finalSse() }]);
	await tr.final(174, 'the midterm covers chapters one to three.');
	assert.equal(calls.length, 4, '首发 + 三次退避重试');
	// random=0.5 → equal jitter：cap/2 + 0.5 * cap/2 = 0.75 * cap
	assert.deepEqual(sleeps, [1500, 3750, 7500], '上限 2 / 5 / 10 s，指数拉长');
	const last = events[events.length - 1];
	assert.ok(last.done && !last.failed && last.zh === ZH, '恢复后译文正常上屏');
	assert.equal(events.filter((e) => e.failed).length, 0, '中途不许落 failed');
});

test('退避等待落进 onTrace.retry_in_ms，最后一次失败 / 成功没有', async () => {
	const p = await prompt();
	const ff = fakeFetch([{ status: 502 }, { sse: finalSse() }]);
	const traces: import('../../src/lib/translate/translator.ts').TraceEvent[] = [];
	const tr = new Translator({
		prompt: p,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat: (opts) => streamChat({ ...opts, fetch: ff.fetch }),
		onFinal: () => {},
		onDraft: () => {},
		onTrace: (ev) => traces.push(ev),
		sleep: async () => {},
		random: () => 0.5
	});
	await tr.final(1, 'the midterm covers chapters one to three.');
	assert.equal(traces[0].status, 502);
	assert.equal(traces[0].retry_in_ms, 1500);
	assert.equal(traces[1].outcome, 'ok');
	assert.equal(traces[1].retry_in_ms, undefined);
});

test('断网（fetch 抛 TypeError）也算基础设施失败：退避重试', async () => {
	const p = await prompt();
	const { tr, calls, events, sleeps } = make(p, [{ throw: true }, { sse: finalSse() }]);
	await tr.final(1, 'the midterm covers chapters one to three.');
	assert.equal(calls.length, 2);
	assert.deepEqual(sleeps, [1500]);
	assert.ok(events[events.length - 1].done && !events[events.length - 1].failed);
});

test('长故障：这句用完退避预算落 failed；之后的句子进降级档只退避一次，一次成功就恢复完整预算', async () => {
	const p = await prompt();
	const { tr, calls, events, sleeps } = make(p, [
		{ status: 503 }, { status: 503 }, { status: 503 }, { status: 503 }, // 第 1 句：1 + 3 次全败
		{ status: 503 }, { status: 503 },                                   // 第 2 句：降级档 1 + 1 次
		{ sse: finalSse('第三句。', 'Third.') },                             // 第 3 句：恢复
		{ status: 503 }, { status: 503 }, { status: 503 }, { sse: finalSse('第四句。', 'Fourth.') } // 第 4 句：又有完整预算
	]);
	await tr.final(1, 'first sentence.');
	assert.equal(calls.length, 4);
	assert.equal(events.filter((e) => e.done && e.failed).length, 1, '第 1 句落 failed');
	assert.deepEqual(sleeps, [1500, 3750, 7500]);

	sleeps.length = 0;
	await tr.final(2, 'second sentence.');
	assert.equal(calls.length, 6, '降级档：只多退避重试一次');
	assert.deepEqual(sleeps, [1500]);
	assert.equal(events.filter((e) => e.done && e.failed).length, 2);

	sleeps.length = 0;
	await tr.final(3, 'third sentence.');
	assert.equal(calls.length, 7, '服务回来了：一次成功');
	await tr.final(4, 'fourth sentence.');
	assert.deepEqual(sleeps, [1500, 3750, 7500], '成功过一次 → 退出降级档，重新有完整预算');
	assert.equal(events.filter((e) => e.done && e.failed).length, 2, '第 3、4 句都译出来了');
});

test('下课（close）时正在退避的句子立刻醒来收工，不挂着等满', async () => {
	const p = await prompt();
	const ff = fakeFetch([{ status: 503 }, { sse: finalSse() }]);
	const events: { done: boolean; failed: boolean }[] = [];
	const tr = new Translator({
		prompt: p,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat: (opts) => streamChat({ ...opts, fetch: ff.fetch }),
		onFinal: (ev) => events.push(ev),
		onDraft: () => {},
		random: () => 0 // 默认 sleep：cap/2 = 1000 ms
	});
	const t0 = Date.now();
	const pending = tr.final(1, 'the midterm covers chapters one to three.');
	await new Promise((r) => setTimeout(r, 50));
	tr.close();
	await pending;
	assert.ok(Date.now() - t0 < 600, `close 后应立刻醒（实际 ${Date.now() - t0} ms）`);
	assert.equal(ff.calls.length, 1, '关了就不再发请求');
});

test('并发上限：定稿串行（同时在途最多 1 个）', async () => {
	const p = await prompt();
	const ff = fakeFetch([{ sse: finalSse() }]);
	let inFlight = 0;
	let peak = 0;
	const chat: ChatFn = async (opts) => {
		inFlight += 1;
		peak = Math.max(peak, inFlight);
		try {
			return await streamChat({ ...opts, fetch: ff.fetch });
		} finally {
			inFlight -= 1;
		}
	};
	const tr = new Translator({
		prompt: p,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat,
		onFinal: () => {},
		onDraft: () => {}
	});
	await Promise.all([tr.final(1, 'one.'), tr.final(2, 'two.'), tr.final(3, 'three.')]);
	assert.equal(peak, 1, `定稿请求不许并发（实测峰值 ${peak}）`);
	assert.equal(ff.calls.length, 3);
});

test('草稿：只译最新一条，在途的旧请求被取消（旧的译文不上屏）', async () => {
	const p = await prompt();
	const ff = fakeFetch([
		{ hang: true }, // 第一份草稿：挂住，等 abort
		{ sse: sseText(['第二份草稿的译文']) }
	]);
	let aborted = 0;
	const chat: ChatFn = (opts) =>
		streamChat({ ...opts, fetch: ff.fetch }).catch((e: unknown) => {
			if ((e as { aborted?: boolean })?.aborted) aborted += 1;
			throw e;
		});
	const drafts: string[] = [];
	const tr = new Translator({
		prompt: p,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat,
		onFinal: () => {},
		onDraft: (ev) => drafts.push(ev.zh)
	});
	tr.draft(1, 'The midterm covers');
	await new Promise<void>((r) => setTimeout(r, 20));
	tr.draft(1, 'The midterm covers chapters one to three.');
	await new Promise<void>((r) => setTimeout(r, 200));

	assert.equal(aborted, 1, '旧草稿请求必须被 abort（不是等它跑完再丢）');
	assert.deepEqual(drafts.filter((d) => d !== ''), ['第二份草稿的译文'], '只有最新的那份上屏');
});

test('偏置重译：同句第二版草稿的请求带上第一版的中文，措辞与桌面一字不改', async () => {
	const p = await prompt();
	const ff = fakeFetch([{ sse: sseText(['第一版中文']) }, { sse: sseText(['第一版中文又长了']) }]);
	const drafts: string[] = [];
	const tr = new Translator({
		prompt: p,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat: (opts) => streamChat({ ...opts, fetch: ff.fetch }),
		onFinal: () => {},
		onDraft: (ev) => drafts.push(ev.zh)
	});
	tr.draft(1, 'The midterm covers');
	await new Promise<void>((r) => setTimeout(r, 60));
	tr.draft(1, 'The midterm covers chapters one to three');
	await new Promise<void>((r) => setTimeout(r, 120));

	assert.equal(ff.calls.length, 2);
	const first = ff.calls[0].body.messages[1].content as string;
	const second = ff.calls[1].body.messages[1].content as string;
	assert.ok(!first.includes('Previous draft translation'), '首版不该带偏置段');
	const head =
		'Previous draft translation of this same sentence (reuse its wording where it is still correct; ' +
		'change only what the new English requires, and append the rest):\n';
	assert.ok(second.includes(head + '第一版中文'), '第二版该带上一版中文（措辞一字不改）');
	assert.ok(
		second.indexOf(head + '第一版中文') < second.indexOf('Current speech'),
		'偏置段该在 Current speech 之前'
	);
	assert.deepEqual(drafts, ['第一版中文', '第一版中文又长了']);
});

test('偏置重译：换句（判据判 clear）不带上一版', async () => {
	const p = await prompt();
	const ff = fakeFetch([{ sse: sseText(['第一版中文']) }, { sse: sseText(['新句的中文']) }]);
	const tr = new Translator({
		prompt: p,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat: (opts) => streamChat({ ...opts, fetch: ff.fetch }),
		onFinal: () => {},
		onDraft: () => {}
	});
	tr.draft(1, 'The midterm covers');
	await new Promise<void>((r) => setTimeout(r, 60));
	tr.draft(1, 'A completely different sentence begins'); // 文本不接着长 → clear → 不带
	await new Promise<void>((r) => setTimeout(r, 120));
	const second = ff.calls[1].body.messages[1].content as string;
	assert.ok(!second.includes('Previous draft translation'), '换句后不该带上一版');
});

test('草稿：这段定稿后，在途的草稿译文不许再贴回来', async () => {
	const p = await prompt();
	const ff = fakeFetch([{ sse: sseText(['晚到的草稿译文']) }]);
	const drafts: string[] = [];
	const tr = new Translator({
		prompt: p,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat: (opts) => streamChat({ ...opts, fetch: ff.fetch }),
		onFinal: () => {},
		onDraft: (ev) => drafts.push(ev.zh)
	});
	tr.draft(1, 'The midterm covers chapters');
	await tr.noteFinal(1); // 这段定稿了：`DraftView.on_final` 让那份送翻过期
	await new Promise<void>((r) => setTimeout(r, 120));
	assert.deepEqual(drafts.filter((d) => d !== ''), [], '定稿之后草稿译文不许上屏');
});

// 11-20 排障打点：每次请求一条 trace（结局 / HTTP 状态 / 耗时），且 onTrace 抛错不影响翻译
test('onTrace：失败带状态码、重试带 attempt、成功带首字耗时；回调抛错照常翻', async () => {
	const p = await prompt();
	const ff = fakeFetch([{ status: 503 }, { sse: finalSse() }]);
	const traces: import('../../src/lib/translate/translator.ts').TraceEvent[] = [];
	const events: { done: boolean; failed: boolean; zh: string }[] = [];
	const tr = new Translator({
		prompt: p,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat: (opts) => streamChat({ ...opts, fetch: ff.fetch }),
		onFinal: (ev) => events.push(ev),
		onDraft: () => {},
		onTrace: (ev) => {
			traces.push(ev);
			throw new Error('打点坏了');
		},
		sleep: async () => {}
	});
	await tr.final(1, 'the midterm covers chapters one to three.');
	assert.equal(traces.length, 2);
	assert.equal(traces[0].outcome, 'error');
	assert.equal(traces[0].status, 503);
	assert.equal(traces[0].attempt, 1);
	assert.equal(typeof traces[0].wait_ms, 'number');
	assert.equal(traces[1].outcome, 'ok');
	assert.equal(traces[1].attempt, 2);
	assert.equal(typeof traces[1].first_ms, 'number');
	const last = events[events.length - 1];
	assert.equal(last.done && !last.failed && last.zh, ZH, 'onTrace 抛错不许拦住译文');
});

test('OCR B：draftAccept 往返期间换成了更新的草稿 → 旧的不上屏、新的不被抹掉', async () => {
	const p = await prompt();
	const ff = fakeFetch([{ sse: sseText(['旧草稿译文']) }, { sse: sseText(['新草稿译文']) }]);
	let release!: () => void;
	const gate = new Promise<void>((r) => (release = r));
	let first = true;
	const wrapped = new Proxy(p, {
		get(t, k, r) {
			if (k === 'draftAccept')
				return async (...a: Parameters<PromptBuilder['draftAccept']>) => {
					const ok = await t.draftAccept(...a);
					if (first) {
						first = false;
						await gate; // 模拟：Worker 判完「接受」、回包还在路上
						return true;
					}
					return ok;
				};
			const v = Reflect.get(t, k, r);
			return typeof v === 'function' ? v.bind(t) : v;
		}
	}) as PromptBuilder;
	const drafts: string[] = [];
	const tr = new Translator({
		prompt: wrapped,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat: (opts) => streamChat({ ...opts, fetch: ff.fetch }),
		onFinal: () => {},
		onDraft: (ev) => drafts.push(ev.zh)
	});
	tr.draft(90, 'The midterm covers');
	await new Promise<void>((r) => setTimeout(r, 60)); // 旧的已卡在 accept
	tr.draft(90, 'The midterm covers chapters one to three.'); // 段号用 90：rt 的 DraftView 跨用例共享，前面的用例已定稿 1
	await new Promise<void>((r) => setTimeout(r, 20));
	release();
	await new Promise<void>((r) => setTimeout(r, 200));
	assert.deepEqual(drafts.filter((d) => d !== '').slice(-1), ['新草稿译文'], '最后上屏的必须是新草稿');
	assert.ok(!drafts.includes('旧草稿译文'), '旧草稿不该上屏');
});

test('定稿 max_tokens 按原文长度加，封顶 400', async () => {
	const { finalMaxTokens } = await import('../../src/lib/translate/stream.ts');
	assert.equal(finalMaxTokens('short sentence.'), 220);
	assert.equal(finalMaxTokens('x'.repeat(488)), 366);   // 2026-11-20 那句长句：220 不够
	assert.equal(finalMaxTokens('x'.repeat(2000)), 400);  // Worker 网页封顶 400
	const p = await prompt();
	const longEn = 'word '.repeat(100).trim() + '.';
	const { tr, calls } = make(p, [{ sse: finalSse(), cuts: [] }]);
	await tr.final(1, longEn, 1.5);
	assert.equal(calls[0].body.max_tokens, finalMaxTokens(longEn));
	assert.ok(calls[0].body.max_tokens > 220);
});

test('整句附和词（"Yeah."）本地给中文：不发请求、不排队、不进前文窗口（boluo 11-30 回归）', async () => {
	const p = await prompt();
	const { tr, calls, events } = make(p, [{ sse: finalSse(), cuts: [] }]);
	await tr.final(1, 'Yeah.', 1);
	await tr.final(2, '  okay ', 2);
	assert.equal(calls.length, 0, '附和词一个请求都不该发');
	assert.deepEqual(
		events.map((e) => [e.seg, e.zh, e.done, e.failed]),
		[
			[1, '是的。', true, false],
			[2, '好。', true, false]
		]
	);
	assert.deepEqual([...tr.context], []);
	// 真句子照常走请求；句子里夹着的附和词不算
	await tr.final(3, 'Yeah, the midterm covers chapters one to three.', 3);
	assert.equal(calls.length, 1);
});

test('句中独立的「Mm-hm.」不送翻译；回给界面的英文仍是原句（12-16 boluo）', async () => {
	const p = await prompt();
	const { tr, calls, events } = make(p, [{ sse: finalSse('是可靠的。作为审计师。', 'Are reliable. As an auditor.'), cuts: [] }]);
	const en = 'Are reliable. Mm-hm. As an auditor.';
	await tr.final(1, en, 1);
	assert.equal(calls.length, 1);
	const sent = JSON.stringify(calls[0].body);
	assert.ok(sent.includes('Are reliable. As an auditor.'), '送的是去掉附和词的那句');
	assert.ok(!sent.includes('Are reliable. Mm-hm.'), '原句不该进请求');
	const last = events[events.length - 1];
	assert.equal(last.zh, '是可靠的。作为审计师。');
	assert.equal(last.en, en, '英文原文不改');
});

// 2026-12-02：12-01 复读环 1809 句 "All right." 全去排队（p90 92 s）。loop-guard 负责捧流，
// 这里再堆一层：同一句译过一次，第二次直接给同样的中文，不发请求、不进前文窗口。
test('重复句：同一短句第二次 final 不发请求、同中文、前文窗口不多一条', async () => {
	const p = await prompt();
	const { tr, calls, events } = make(p, [{ sse: finalSse('好，下一张。', 'All right.'), cuts: [] }]);
	await tr.final(1, 'All right, next slide.', 1);
	assert.equal(calls.length, 1, '第一次要译');
	const ctxAfterFirst = [...tr.context];
	assert.deepEqual(ctxAfterFirst, ['All right.'], '定稿修正英文进了前文窗口');

	await tr.final(2, '  ALL RIGHT, next slide. ', 2);
	assert.equal(calls.length, 1, '第二次一个字都不该发（规范化后同一句）');
	const last = events[events.length - 1];
	assert.equal(last.seg, 2);
	assert.equal(last.zh, '好，下一张。', '直接复用上次的中文');
	assert.equal(last.done, true);
	assert.deepEqual([...tr.context], ctxAfterFirst, '缓存命中不进前文窗口');
});

test('重复句：失败那句不进 cache（下一句照样发请求）', async () => {
	const p = await prompt();
	const { tr, calls, events } = make(p, [
		{ status: 403 },
		{ status: 403 },
		{ sse: finalSse('好，下一张。', 'All right.') }
	]);
	await tr.final(1, 'All right, next slide.');
	assert.equal(events.filter((e) => e.done && e.failed).length, 1);
	await tr.final(2, 'All right, next slide.');
	assert.equal(calls.length, 3, '失败没有入缓存：第二句仍要自己译');
	assert.equal(events[events.length - 1].zh, '好，下一张。');
});

// ── 2026-12 积压放开并发（258 句下课时没译完 / 排队 60–90 s）────────────────────────────────
// 口径：队列短且队首没多久等 → 仍是 1 个在途（上面「定稿串行」那条判据不变）；
// 队首等满 `waitMs` 或队列已有 `queueLen` 句 → 最多 `maxPar` 个在途。
const wait = (ms: number): Promise<void> => new Promise<void>((r) => setTimeout(r, ms));

/** 等到 `ok()` 为真（轮询）：pyodide 拼请求的耗时不定，不靠固定 sleep 押时间点。 */
async function until(ok: () => boolean, label: string, ms = 8000): Promise<void> {
	const t0 = Date.now();
	while (!ok()) {
		if (Date.now() - t0 > ms) throw new Error(`等不到：${label}`);
		await wait(2);
	}
}

/** 按请求里的段号造 SSE 文本的假 chat：每个请求自己定结局，完成顺序可控（不排 script）。 */
function segChat(opts: { delayMs: (seg: number) => number; counter?: { now: number; peak: number } }): ChatFn {
	return async (o) => {
		const seg = Number(/number (\d+)/.exec(o.prompt.user)?.[1] ?? 0);
		const c = opts.counter;
		if (c) {
			c.now += 1;
			c.peak = Math.max(c.peak, c.now);
		}
		const body = `ZH: 第${seg}句。\nEN: Correction ${seg}.`;
		try {
			await wait(opts.delayMs(seg));
			o.onDelta?.(body);
			return body;
		} finally {
			if (c) c.now -= 1;
		}
	};
}

function bare(p: PromptBuilder, chat: ChatFn, extra: Record<string, unknown> = {}) {
	const events: { seg: number; zh: string; en: string; done: boolean; failed: boolean }[] = [];
	const traces: import('../../src/lib/translate/translator.ts').TraceEvent[] = [];
	const tr = new Translator({
		prompt: p,
		endpoint: () => ({ url: 'https://example.test/v1/chat/completions', headers: {} }),
		chat,
		onFinal: (ev) => events.push(ev),
		onDraft: () => {},
		onTrace: (ev) => traces.push(ev),
		...extra
	});
	return { tr, events, traces };
}

test('正常节奏（每句到来时队里最多 2 句）→ 定稿仍串行，同时在途最多 1 个', async () => {
	const p = await prompt();
	const counter = { now: 0, peak: 0 };
	// 一次塞 3 句：队列长度 2 < queueLen(4)、队首也没等满 → 不许并发（上面「定稿串行」那条判据不变）
	const { tr, events } = bare(p, segChat({ delayMs: () => 15, counter }));
	await Promise.all([1, 2, 3].map((i) => tr.final(200 + i, `The sentence number ${i}.`)));
	assert.equal(counter.peak, 1, `没有积压就不许并发（实测峰值 ${counter.peak}）`);
	assert.equal(events.filter((e) => e.done).length, 3);
});

test('积压（一次塞 8 句、chat 慢）→ 最多 3 个在途且到过 ≥2；8 句都 done；前文窗口仍按 seg 顺序', async () => {
	const p = await prompt();
	const counter = { now: 0, peak: 0 };
	// 越晚的句越快回 → 完成顺序与入队顺序相反，专门压 #finals 的顺序
	const { tr, events, traces } = bare(p, segChat({ delayMs: (seg) => (9 - seg) * 10, counter }));
	const pending: Promise<void>[] = [];
	for (let i = 1; i <= 8; i += 1) pending.push(tr.final(200 + i, `The sentence number ${i}.`));
	await Promise.all(pending);

	assert.ok(counter.peak <= 3, `并发不许超过 3（实测峰值 ${counter.peak}）`);
	assert.ok(counter.peak >= 2, `积压时必须真的放开并发（实测峰值 ${counter.peak}）`);
	assert.equal(events.filter((e) => e.done).length, 8, '8 句都要 done');
	assert.deepEqual(
		[...tr.context],
		[1, 2, 3, 4, 5, 6, 7, 8].map((n) => `Correction ${n}.`),
		'前文窗口必须按 seg 顺序（并发完成乱序也不许串）'
	);
	const par = traces.filter((t) => t.kind === 'final' && typeof t.par === 'number').map((t) => t.par as number);
	assert.ok(par.length > 0, '并发启用时 trace 要带 par');
	assert.ok(par.every((n) => n > 1 && n <= 3), `par 就是当时的在途数：${JSON.stringify(par)}`);
});

test('队首等满 4 s（队列只有 3 句）→ 也放开并发；参数可注入', async () => {
	const p = await prompt();
	const counter = { now: 0, peak: 0 };
	let clock = 0;
	const { tr } = bare(p, segChat({ delayMs: () => 40, counter }), { now: () => clock });
	const pending: Promise<void>[] = [];
	for (let i = 1; i <= 6; i += 1) pending.push(tr.final(200 + i, `The sentence number ${i}.`));
	await until(() => counter.now === 3, '积压时先放开到 3');
	clock += 5000; // 假装过了 5 s：队首早等满了，就算队列已经短了也该继续放开
	await Promise.all(pending);
	assert.equal(counter.peak, 3, `队首久等就该放开到 3（实测峰值 ${counter.peak}）`);

	// 阈值注入：queueLen=2 → 队列里攒到 2 句就放开（默认 4 时同样 3 句必须串行，上面「正常节奏」钉着）
	let release!: () => void;
	const gate = new Promise<void>((r) => (release = r));
	const c2 = { now: 0, peak: 0 };
	const { tr: tr2 } = bare(
		p,
		async (o) => {
			c2.now += 1;
			c2.peak = Math.max(c2.peak, c2.now);
			try {
				await gate; // 每句都卡住：队列一定攒得起来
				return await segChat({ delayMs: () => 0 })(o);
			} finally {
				c2.now -= 1;
			}
		},
		{ concurrency: { queueLen: 2 } }
	);
	const pending2 = [1, 2, 3].map((i) => tr2.final(300 + i, `The sentence number ${i}.`));
	await until(() => c2.now === 2, 'queueLen=2 时第 2 句就放开');
	release();
	await Promise.all(pending2);
	assert.equal(c2.peak, 2, `queueLen 注入成 2 后两句就该并行（实测峰值 ${c2.peak}）`);
});

test('close() 时 3 个在途：全部 resolve（不挂），之后不再发新请求', async () => {
	const p = await prompt();
	const counter = { now: 0, peak: 0 };
	const calls: string[] = [];
	const inner = segChat({ delayMs: () => 150, counter });
	const { tr } = bare(p, async (o) => {
		calls.push(o.prompt.user);
		return inner(o);
	});
	const pending: Promise<void>[] = [];
	for (let i = 1; i <= 6; i += 1) pending.push(tr.final(200 + i, `The sentence number ${i}.`));
	await until(() => counter.now === 3, '积压时应有 3 个在途');
	tr.close();
	const guard = wait(5000).then(() => {
		throw new Error('close 之后还有句子没 resolve（挂住了）');
	});
	await Promise.race([Promise.all(pending), guard]);
	assert.equal(calls.length, 3, 'close 之后不再发新请求（队列里的立刻收工）');
});

test('定稿带草稿：draftOf 有值 → 请求里带这句草稿；重试时现取最新的；没给 / 回空 → 请求不带', async () => {
	const p = await prompt();
	const users: string[] = [];
	let n = 0;
	const chat: ChatFn = async (opts) => {
		users.push(String((opts.prompt as { user: string }).user));
		n += 1;
		if (n === 1) {
			draft = '价格下降了。'; // 第一次请求在途时 Soniox 的译文又长了一截
			throw Object.assign(new Error('回显'), { name: 'Error', aborted: false });
		}
		opts.onDelta?.('ZH: 价格下降。\nEN: Prices fall.');
		return 'ZH: 价格下降。\nEN: Prices fall.';
	};
	let draft = '价格';
	const { tr, events } = bare(p, chat, { draftOf: (seg: number) => (seg === 1 ? draft : '') });
	const done = tr.final(1, 'Prices fall.');
	await done;
	assert.equal(users.length, 2, '第一次软失败、第二次成功');
	assert.ok(users[0].includes('Machine draft of this utterance') && users[0].includes('\n价格\n\n'), '第一次带当时的草稿');
	assert.ok(users[1].includes('\n价格下降了。\n\n'), '重试时现取最新的草稿');
	assert.ok(events.at(-1)?.done && !events.at(-1)?.failed);
	users.length = 0;
	n = 1;
	await tr.final(2, 'Then they rise.');
	assert.ok(!users[0].includes('Machine draft'), 'draftOf 回空 → 不带草稿段');
	const { tr: tr2 } = bare(p, chat);
	users.length = 0;
	await tr2.final(3, 'No hook here.');
	assert.ok(!users[0].includes('Machine draft'), '没给 draftOf → 不带');
});

test('等草稿长完：draftReady 回 Promise → 等它放行才发、发出去带长完的草稿；重试不再等；回 null → 不等', async () => {
	const p = await prompt();
	const users: string[] = [];
	let n = 0;
	const chat: ChatFn = async (opts) => {
		users.push(String((opts.prompt as { user: string }).user));
		n += 1;
		if (n === 1) throw Object.assign(new Error('回显'), { name: 'Error', aborted: false });
		opts.onDelta?.('ZH: 价格下降了。\nEN: Prices fall.');
		return 'ZH: 价格下降了。\nEN: Prices fall.';
	};
	let draft = '价格';
	let release!: () => void;
	let asked = 0;
	const gate = new Promise<void>((r) => (release = r));
	const { tr } = bare(p, chat, {
		draftOf: () => draft,
		draftReady: () => (asked++, gate)
	});
	const done = tr.final(1, 'Prices fall.');
	await new Promise((r) => setTimeout(r, 30));
	assert.equal(users.length, 0, '没放行前不发');
	draft = '价格下降了。';
	release();
	await done;
	assert.equal(users.length, 2, '第一次软失败、第二次成功');
	assert.ok(users[0].includes('\n价格下降了。\n\n'), '放行后取到长完的草稿');
	assert.equal(asked, 1, '重试不再等');
	users.length = 0;
	n = 1;
	const { tr: tr2 } = bare(p, chat, { draftOf: () => '价', draftReady: () => null });
	await tr2.final(2, 'Then they rise.');
	assert.equal(users.length, 1, '回 null → 直接发');
});

test('draftReady 出错不挂队列：抛错 → 照常立刻发；永不放行 → 最多等 DRAFT_READY_CAP_MS 也发', async () => {
	const { DRAFT_READY_CAP_MS } = await import('../../src/lib/translate/translator.ts');
	const p = await prompt();
	let sent = 0;
	const chat: ChatFn = async (opts) => {
		sent += 1;
		opts.onDelta?.('ZH: 好。\nEN: Ok.');
		return 'ZH: 好。\nEN: Ok.';
	};
	const { tr, events } = bare(p, chat, {
		draftOf: () => '好',
		draftReady: () => {
			throw new Error('判据坏了');
		}
	});
	await tr.final(1, 'Okay then we go.');
	assert.equal(sent, 1, '抛错照常发');
	assert.ok(events.at(-1)?.done && !events.at(-1)?.failed);

	const { tr: tr2 } = bare(p, chat, { draftOf: () => '好', draftReady: () => new Promise<void>(() => {}) });
	const t0 = Date.now();
	await tr2.final(2, 'Then we stop here.');
	const waited = Date.now() - t0;
	assert.equal(sent, 2, '永不放行也发出去了');
	assert.ok(waited >= DRAFT_READY_CAP_MS - 50 && waited < DRAFT_READY_CAP_MS + 500, `等到上限（${waited} ms）`);
});
