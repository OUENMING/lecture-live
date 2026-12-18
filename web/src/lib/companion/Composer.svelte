<!--
	面板底下的输入框：问句 + 输入时这节课里的原句命中（lib/ai/search.ts）+ 清空对话。
	只管收字；发出去、等、出错都在 AskThread（ask-thread.svelte.ts）。
-->
<script lang="ts">
	import { mmss } from '#lib/time.ts';
	import { ASK_Q_MAX } from '#lib/ai/ask.ts';
	import { findLines, type SearchLine } from '#lib/ai/search.ts';
	import type { AskThread } from './ask-thread.svelte.ts';

	interface Props {
		thread: AskThread;
		canAsk: boolean;
		lines: readonly SearchLine[];
		onjump: (seq: number) => void;
		track: (type: string, data: Record<string, unknown>) => void;
		/** 外面（示例问题）往框里放字 */
		q?: string;
		/** 上课时：服务器已收到的最后一句是几分几秒（「参考到 31:05」）—— 回答只看得到这之前的；课后不给 */
		upTo?: string | null;
	}
	let { thread, canAsk, lines, onjump, track, q = $bindable(''), upTo = null }: Props = $props();

	let input = $state<HTMLTextAreaElement>();
	const hits = $derived(q.trim().length >= 2 && !thread.busy ? findLines(lines, q, { max: 5, fuzzy: true }) : []);

	export function focus() {
		input?.focus();
	}

	function send() {
		const text = q;
		if (!text.trim() || thread.busy) return;
		q = '';
		void thread.send(text);
	}

	function onkey(e: KeyboardEvent) {
		if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
			e.preventDefault();
			send();
		}
	}

	function hit(seq: number) {
		track('hub_search', { seq });
		onjump(seq);
	}
</script>

<div class="composer">
	{#if hits.length}
		<ul class="hits" aria-label="这节课里的原句">
			{#each hits as h (h.seq)}
				<li>
					<button type="button" onclick={() => hit(h.seq)}>
						<span class="t num">{mmss(h.t_s ?? 0)}</span>
						<span class="s">{h.snip.before}<mark>{h.snip.match}</mark>{h.snip.after}</span>
					</button>
				</li>
			{/each}
		</ul>
	{/if}
	{#if upTo && canAsk}<p class="upto" title="回答只根据已经传到服务器的字幕，最新几句要过一会儿才进去">参考到 <span class="num">{upTo}</span></p>{/if}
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
			onfocus={() => canAsk && thread.warm()}
		></textarea>
		<button class="send" type="button" disabled={!canAsk || thread.busy || !q.trim()} onclick={send}>问</button>
	</div>
	{#if thread.msgs.length && !thread.busy}
		<button class="clear" type="button" onclick={() => thread.clear()}>清空这节的对话</button>
	{/if}
</div>

<style>
	.composer {
		display: grid;
		gap: 8px;
	}
	.upto {
		margin: 0 0 0 16px;
		font-size: var(--fs-xs);
		line-height: 1.4;
		color: var(--ink-3);
	}
	.upto .num {
		font-variant-numeric: tabular-nums;
	}
	.hits {
		list-style: none;
		margin: 0;
		padding: 4px;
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
		padding: 4px 4px 4px 16px;
		border-radius: var(--radius-pill);
		border: 1px solid var(--field-line);
		background: var(--paper-2);
		transition: border-color var(--fast) var(--ease);
	}
	/* 聚焦只有一道细环：1px 边框提到 --ink-3，不加外环（文本框鼠标点进去也算 :focus-visible，另加 outline 就是双环） */
	.box:focus-within {
		border-color: var(--ink-3);
	}
	textarea {
		flex: 1;
		min-width: 0;
		height: 38px;
		padding: 9px 0;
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
		height: 38px;
		min-width: 52px;
		padding: 0 14px;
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
