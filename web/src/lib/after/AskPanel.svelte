<!--
	课后页「问」格（PLAN-ai-hub-v0-slice §1，设计见 web/DESIGN.md「问答」）。
	管：本节对话线程（lib/ai/thread.ts，只存本机）、发问（lib/ai/ask.ts）、四态、输入时的本节原句命中（lib/ai/search.ts）。
	不管：跳句本身 —— 点出处只回调 onjump(seq)，由课后页切到「字幕」并滚过去。
-->
<script lang="ts">
	import { onMount } from 'svelte';
	import { fade } from 'svelte/transition';
	import { mmss } from '#lib/time.ts';
	import { askSession, warmSession, ASK_Q_MAX, ASK_FIRST_TIMEOUT_MS, ASK_TIMEOUT_MS, ASK_SLOW_MS, type AskErrorCode, type AskResult } from '#lib/ai/ask.ts';
	import { openThreads, historyOf, type ThreadMessage, type ThreadPart, type ThreadStore } from '#lib/ai/thread.ts';
	import { findLines, type SearchLine } from '#lib/ai/search.ts';

	interface Props {
		/** 服务端会话号；null = 这节问不了（原因见 blocked） */
		sessionId: string | null;
		/** 问不了时说为什么（一句话）；null = 能问 */
		blocked: string | null;
		/** 本节字幕：即时命中 + 出处的时间 */
		lines: readonly SearchLine[];
		onjump: (seq: number) => void;
		track?: (type: string, data: Record<string, unknown>) => void;
		/** 注入发问（截图 / 测试用）；不给就真发 */
		ask?: typeof askSession;
		/** 注入预热（截图 / 测试用）；不给就真发 */
		warm?: typeof warmSession;
	}
	let { sessionId, blocked, lines, onjump, track = () => {}, ask = askSession, warm = warmSession }: Props = $props();

	const SAY: Record<AskErrorCode, string> = {
		wallet_empty: 'AI 额度用完了：对话都还在。明天再来问；明天还不行，就问给你码的人。',
		rate_limited: '问得有点快，等一分钟再问。',
		session_not_found: '服务器上找不到这节课（可能换过通行码），这节问不了。',
		session_deleted: '这节课在服务器上已经删除，问不了。',
		too_long: '这节课太长，暂时问不了。',
		timeout: '等太久没回来：问题还在，再问一次试试。',
		upstream: '这次没答上来：问题还在，再问一次试试。',
		network: '没连上服务器：问题还在，连上网再问一次。',
		passcode: '通行码不能用了 —— 问给你码的人。',
		bad_request: '这个问题发不出去 —— 改短一点再试。'
	};
	const RETRY: ReadonlySet<AskErrorCode> = new Set(['timeout', 'upstream', 'network', 'rate_limited']);
	const EXAMPLES = ['这节课的重点是什么？', '老师举了哪些例子？', '有没有提到作业或考试？'];

	let store: ThreadStore | null = null;
	let msgs = $state<ThreadMessage[]>([]);
	let ready = $state(false);
	let q = $state('');
	let busy = $state(false);
	let failed = $state<AskErrorCode | null>(null);
	/** 等了超过 ASK_SLOW_MS 还没回来 */
	let slow = $state(false);
	/** 这一节在本页答成过一次 = 服务端缓存热了，之后按短超时等 */
	let hot = false;
	let input = $state<HTMLTextAreaElement>();

	const tOf = $derived(new Map(lines.map((l) => [l.seq, l.t_s ?? 0])));
	const hits = $derived(q.trim().length >= 2 && !busy ? findLines(lines, q, { max: 5, fuzzy: true }) : []);
	const canAsk = $derived(!!sessionId && !blocked);

	onMount(() => {
		track('hub_open', { surface: 'after' });
	});

	$effect(() => {
		const sid = sessionId;
		ready = false;
		msgs = [];
		failed = null;
		hot = false;
		if (!sid) {
			ready = true;
			return;
		}
		let alive = true;
		void (async () => {
			store ??= await openThreads();
			const got = await store.load(sid).catch(() => []);
			if (!alive) return;
			msgs = got;
			ready = true;
		})();
		return () => {
			alive = false;
		};
	});

	function partsOf(r: Extract<AskResult, { ok: true }>): ThreadPart[] {
		return r.segments.flatMap((s): ThreadPart[] => [
			{ type: 'text', text: s.text, verified: s.verified },
			{ type: 'cite', refs: s.refs }
		]);
	}

	/** 发问：问句先进线程（落本机），回答回来再进；失败只留在页面上，问句不丢 */
	async function send(text: string, again = false) {
		const sid = sessionId;
		const qq = text.trim().slice(0, ASK_Q_MAX);
		if (!sid || !qq || busy || !store) return;
		const before = again ? msgs.slice(0, -1) : msgs;
		if (!again) {
			const m: ThreadMessage = { role: 'user', text: qq, at: Date.now() };
			msgs = [...msgs, m];
			q = '';
			void store.append(sid, m).catch(() => {});
		}
		busy = true;
		failed = null;
		slow = false;
		const slowTimer = setTimeout(() => (slow = true), ASK_SLOW_MS);
		const r = await ask(
			{ sessionId: sid, q: qq, history: historyOf(before) },
			{ timeoutMs: hot ? ASK_TIMEOUT_MS : ASK_FIRST_TIMEOUT_MS }
		);
		clearTimeout(slowTimer);
		busy = false;
		slow = false;
		if (sessionId !== sid) return;
		if (!r.ok) {
			failed = r.code;
			track('hub_error', { code: r.code, ms: r.ms });
			return;
		}
		hot = true;
		const m: ThreadMessage = { role: 'assistant', parts: partsOf(r), found: r.found, meta: r.meta, at: Date.now() };
		msgs = [...msgs, m];
		void store.append(sid, m).catch(() => {});
		track('hub_ask', {
			found: r.found,
			ms: r.ms,
			segs: r.segments.length,
			cites: r.meta?.cites_total ?? 0,
			dropped: r.meta?.cites_dropped ?? 0,
			moved: r.meta?.cites_moved ?? 0,
			tokens_in: r.meta?.tokens_in ?? 0,
			tokens_out: r.meta?.tokens_out ?? 0,
			cache_hit: r.meta?.cache_hit ?? 0,
			hedged: r.meta?.hedged ?? false,
			garble: r.meta?.garble_hits ?? 0,
			winner: r.meta?.winner ?? '',
			again
		});
	}

	function retry() {
		const last = msgs.at(-1);
		if (last?.role === 'user') void send(last.text, true);
	}

	async function clearThread() {
		if (!sessionId || !store) return;
		await store.clear(sessionId).catch(() => {});
		msgs = [];
		failed = null;
	}

	function jump(seq: number, from: 'cite' | 'hit') {
		track(from === 'cite' ? 'hub_cite_click' : 'hub_search', { seq });
		onjump(seq);
	}

	/** 光标进框就让服务端先读这节课（同一节 5 分钟一次，ask.ts 里去重） */
	function onfocus() {
		if (!sessionId || blocked) return;
		const sid = sessionId;
		void warm(sid).then((sent) => {
			if (sent) track('hub_warm', {});
		});
	}

	function onkey(e: KeyboardEvent) {
		if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
			e.preventDefault();
			void send(q);
		}
	}

	function useExample(text: string) {
		q = text;
		input?.focus();
	}
</script>

<section class="ask" aria-label="问这节课">
	{#if blocked}
		<div class="empty">
			<h2>这节暂时不能问</h2>
			<p class="sub">{blocked}</p>
		</div>
	{:else if ready && msgs.length === 0 && !busy}
		<div class="empty">
			<h2>问这节课讲过的东西</h2>
			<p class="sub">回答只根据这节课的原话，每段后面标出是哪一句，点一下就回到字幕里那句。</p>
			<div class="examples">
				{#each EXAMPLES as ex (ex)}
					<button class="chip" type="button" onclick={() => useExample(ex)}>{ex}</button>
				{/each}
			</div>
		</div>
	{/if}

	{#if msgs.length}
		<ol class="thread" aria-live="polite">
			{#each msgs as m (m.at + m.role)}
				{#if m.role === 'user'}
					<li class="q">{m.text}</li>
				{:else}
					<li class="a" class:none={!m.found} in:fade={{ duration: 200 }}>
						{#each m.parts as p, i (i)}
							{#if p.type === 'text'}
								<p class:unverified={!p.verified && m.found}>
									{#if p.text.startsWith('延伸：')}<span class="lead">延伸：</span>{p.text.slice(3)}{:else}{p.text}{/if}{#if !p.verified && m.found}<span class="tag">未核实</span>{/if}
									{#if m.parts[i + 1]?.type === 'cite'}
										{@const next = m.parts[i + 1]}
										{#if next.type === 'cite'}
											{#each next.refs as r (r.seq[0])}
												<button
													class="cite num"
													type="button"
													title={r.quote?.exact ?? ''}
													aria-label={`跳到 ${mmss(r.t?.[0] ?? tOf.get(r.seq[0]) ?? 0)} 那句字幕`}
													onclick={() => jump(r.seq[0], 'cite')}>{mmss(r.t?.[0] ?? tOf.get(r.seq[0]) ?? 0)}</button
												>
											{/each}
										{/if}
									{/if}
								</p>
							{/if}
						{/each}
					</li>
				{/if}
			{/each}
			{#if busy}
				<li class="a loading" aria-busy="true">
					<p class="sub">{slow ? '这节课比较长，正在读…' : '正在这节课里找…'}</p>
					<div class="bones" aria-hidden="true"><span></span><span></span><span class="short"></span></div>
				</li>
			{:else if failed}
				<li class="a err" role="alert">
					<p>{SAY[failed]}</p>
					{#if RETRY.has(failed)}<button class="btn" type="button" onclick={retry}>再问一次</button>{/if}
				</li>
			{/if}
		</ol>
	{/if}

	<div class="composer">
		{#if hits.length}
			<ul class="hits" aria-label="这节课里的原句">
				{#each hits as h (h.seq)}
					<li>
						<button type="button" onclick={() => jump(h.seq, 'hit')}>
							<span class="t num">{mmss(h.t_s ?? 0)}</span>
							<span class="s">{h.snip.before}<mark>{h.snip.match}</mark>{h.snip.after}</span>
						</button>
					</li>
				{/each}
			</ul>
		{/if}
		<div class="box">
			<textarea
				bind:this={input}
				bind:value={q}
				rows="1"
				maxlength={ASK_Q_MAX}
				placeholder={canAsk ? '问这节课…' : '这节问不了'}
				aria-label="问这节课"
				disabled={!canAsk}
				onkeydown={onkey}
				{onfocus}
			></textarea>
			<button class="send" type="button" disabled={!canAsk || busy || !q.trim()} onclick={() => send(q)}>问</button>
		</div>
		{#if msgs.length && !busy}
			<button class="clear" type="button" onclick={clearThread}>清空这节的对话</button>
		{/if}
	</div>
</section>

<style>
	.ask {
		max-width: 720px;
		display: grid;
		gap: 24px;
	}
	.empty h2 {
		margin: 0 0 8px;
		font-size: var(--fs-l);
		font-weight: 600;
		line-height: 1.35;
		text-wrap: balance;
	}
	.sub {
		margin: 0;
		font-size: var(--fs-s);
		line-height: 1.6;
		color: var(--ink-3);
	}
	.examples {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin-top: 18px;
	}
	.chip {
		height: 34px;
		padding: 0 14px;
		border-radius: var(--radius-pill);
		border: 1px solid var(--field-line);
		background: none;
		color: var(--ink-2);
		font: 400 var(--fs-s) / 1 var(--cl-font);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.chip:hover {
		background: var(--paper-2);
		color: var(--ink);
	}
	.chip:active {
		transform: scale(0.97);
	}
	.thread {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 20px;
	}
	.q {
		justify-self: end;
		max-width: 80%;
		padding: 10px 14px;
		border-radius: var(--radius);
		background: var(--paper-2);
		color: var(--ink-2);
		font-size: var(--fs-s);
		line-height: 1.6;
		overflow-wrap: anywhere;
	}
	.a {
		display: grid;
		gap: 12px;
	}
	.a p {
		margin: 0;
		font-size: var(--fs-m);
		line-height: var(--lh-body);
		color: var(--ink);
		text-wrap: pretty;
		line-break: strict;
		overflow-wrap: anywhere;
	}
	.lead {
		color: var(--ink-3);
	}
	.a p.unverified {
		color: var(--ink-3);
	}
	.a.none p {
		color: var(--ink-2);
	}
	.a p.sub {
		font-size: var(--fs-s);
		color: var(--ink-3);
	}
	.tag {
		margin-left: 8px;
		padding: 1px 6px;
		border-radius: var(--radius-s);
		box-shadow: inset 0 0 0 1px var(--line-2);
		font-size: var(--fs-xs);
		color: var(--ink-3);
		vertical-align: 1px;
	}
	.cite {
		margin-left: 6px;
		padding: 1px 6px;
		border: 0;
		border-radius: var(--radius-s);
		background: none;
		color: var(--ink-3);
		font: 500 var(--fs-xs) / 1.4 var(--cl-font);
		font-variant-numeric: tabular-nums;
		vertical-align: 1px;
		cursor: pointer;
		box-shadow: inset 0 0 0 1px var(--field-line);
		transition:
			color var(--fast) var(--ease),
			background-color var(--fast) var(--ease);
	}
	.cite:hover {
		color: var(--ink);
		background: var(--paper-2);
	}
	.bones {
		display: grid;
		gap: 10px;
	}
	.bones span {
		height: 12px;
		border-radius: var(--radius-pill);
		background: var(--paper-2);
		animation: pulse 1.6s var(--ease) infinite alternate;
	}
	.bones .short {
		width: 55%;
	}
	@keyframes pulse {
		from {
			opacity: 0.5;
		}
		to {
			opacity: 1;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.bones span {
			animation: none;
		}
	}
	.err {
		justify-items: start;
	}
	.btn {
		height: 36px;
		padding: 0 14px;
		border-radius: var(--radius-s);
		border: 1px solid var(--field-line);
		background: none;
		color: var(--ink);
		font: 500 var(--fs-s) / 1 var(--cl-font);
		cursor: pointer;
	}
	.btn:hover {
		background: var(--paper-2);
	}
	.composer {
		position: sticky;
		bottom: 0;
		display: grid;
		gap: 8px;
		padding: 12px 0 16px;
		background: var(--paper);
	}
	.hits {
		list-style: none;
		margin: 0;
		padding: 6px;
		border-radius: var(--radius);
		background: var(--paper-2);
	}
	.hits button {
		display: flex;
		gap: 10px;
		width: 100%;
		padding: 6px 8px;
		border: 0;
		border-radius: var(--radius-s);
		background: none;
		color: var(--ink-2);
		font: 400 var(--fs-s) / 1.5 var(--cl-font);
		text-align: left;
		cursor: pointer;
	}
	.hits button:hover {
		background: var(--hover);
		color: var(--ink);
	}
	.hits .t {
		flex: none;
		color: var(--ink-3);
	}
	.hits .s {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	mark {
		background: none;
		color: var(--ink);
		font-weight: 600;
	}
	.box {
		display: flex;
		align-items: center;
		gap: 6px;
		padding: 4px 4px 4px 18px;
		border-radius: var(--radius-pill);
		border: 1px solid var(--field-line);
		background: var(--paper-2);
		transition:
			border-color var(--fast) var(--ease),
			box-shadow var(--fast) var(--ease);
	}
	/* 聚焦只有一道细环：1px 边框提到 --ink-3，不加外环。文本框在 Chrome 里鼠标点进去也算 :focus-visible，
	   另加 outline 就永远是双环；这道边框鼠标、键盘都看得见 */
	.box:focus-within {
		border-color: var(--ink-3);
	}
	textarea {
		flex: 1;
		min-width: 0;
		height: 40px;
		padding: 10px 0;
		border: 0;
		background: none;
		color: var(--ink);
		caret-color: var(--ink);
		font: 400 var(--fs-m) / 20px var(--cl-font);
		resize: none;
		outline: none;
		field-sizing: content;
		max-height: 120px;
	}
	textarea::placeholder {
		color: var(--ink-3);
	}
	.send {
		flex: none;
		height: 40px;
		min-width: 56px;
		padding: 0 16px;
		border: 0;
		border-radius: var(--radius-pill);
		background: var(--ink);
		color: var(--paper);
		font: 600 var(--fs-s) / 1 var(--cl-font);
		cursor: pointer;
		transition:
			opacity var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.send:active:not(:disabled) {
		transform: scale(0.97);
	}
	.send:disabled {
		opacity: 0.3;
		cursor: default;
	}
	.send:focus-visible,
	.cite:focus-visible,
	.chip:focus-visible,
	.btn:focus-visible,
	.clear:focus-visible,
	.hits button:focus-visible {
		outline: 2px solid var(--ink);
		outline-offset: 2px;
	}
	.clear {
		justify-self: start;
		padding: 0;
		border: 0;
		background: none;
		color: var(--ink-3);
		font: 400 var(--fs-xs) / 1.6 var(--cl-font);
		text-decoration: underline;
		text-underline-offset: 3px;
		cursor: pointer;
	}
	.clear:hover {
		color: var(--ink);
	}
</style>
