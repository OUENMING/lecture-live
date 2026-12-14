<!--
	问候语里的称呼（2026-12-14 Owen：「小明这里点一下就能改」）。放在开课台 h1 里、紧跟「晚上好」：
	- 有昵称：「，小明」，名字是个按钮，点了原地变成输入框（同字号），回车 / 点别处存，Esc 不改；清空再存 = 不要称呼。
	- 没昵称：后面跟一行小字「怎么称呼你？」，点了同样原地变输入框。不做一打开就弹的框：开课台是赶着上课用的，
	  不能挡开课（NN/g：模态框只给必须先处理的事）；小字一直在、不催，填过就消失。
	服务端是唯一真源（lib/api/web-me.ts）；本机缓存先画、服务端到了再对齐。存失败就退回原名并说一句。
-->
<script lang="ts">
	import { onMount, tick } from 'svelte';
	import { cachedNick, getNick, setNick } from '#lib/api/web-me.ts';

	let nick = $state(cachedNick());
	let editing = $state(false);
	let draft = $state('');
	let saving = $state(false);
	let err = $state('');
	let input = $state<HTMLInputElement | null>(null);
	// 这次打开后自己点过名字：服务端那份晚到（慢网下 GET 可能比「改 → 存」还晚回来）就不再拿它盖掉刚改的
	let touched = false;

	onMount(() => {
		getNick()
			.then((n) => {
				if (!touched) nick = n;
			})
			.catch(() => {}); // 拿不到就用缓存那份，不挡开课台
	});

	async function edit() {
		touched = true;
		draft = nick ?? '';
		err = '';
		editing = true;
		await tick();
		input?.focus();
		input?.select();
	}

	async function save() {
		if (!editing) return;
		editing = false;
		const next = draft.trim();
		if (next === (nick ?? '')) return;
		const before = nick;
		nick = next || null; // 先换上，服务端归一后的结果回来再对齐
		saving = true;
		try {
			nick = await setNick(next);
		} catch {
			nick = before;
			err = '没存上，网络好了再点名字试一次。';
		} finally {
			saving = false;
		}
	}

	function onkeydown(e: KeyboardEvent) {
		if (e.key === 'Enter') {
			e.preventDefault();
			void save();
		} else if (e.key === 'Escape') {
			e.preventDefault();
			editing = false;
		}
	}
</script>

{#if editing}<span class="sep">，</span><input
		bind:this={input}
		bind:value={draft}
		class="field"
		maxlength="20"
		placeholder="你的名字"
		aria-label="怎么称呼你（最多 20 个字，清空 = 不要称呼）"
		autocomplete="nickname"
		enterkeyhint="done"
		{onkeydown}
		onblur={save}
	/>{:else if nick}<span class="sep">，</span><button type="button" class="name" onclick={edit} title="点一下改称呼" aria-label={`${nick}（点一下改称呼）`}>{nick}</button
	>{:else}<button type="button" class="ask" onclick={edit}>怎么称呼你？</button>{/if}
{#if err}<span class="err" role="status">{err}</span>{/if}

<style>
	/* 名字和「晚上好」同一个字：继承 h1 的字号字重；只在悬停 / 键盘聚焦时露出一条细下划线，提示能点 */
	.name,
	.field {
		padding: 0;
		border: 0;
		background: none;
		color: inherit;
		font: inherit;
		letter-spacing: inherit;
	}
	.name {
		cursor: text;
		text-decoration: underline;
		text-decoration-color: transparent;
		text-decoration-thickness: 2px;
		text-underline-offset: 0.14em;
		transition: text-decoration-color var(--fast) var(--ease);
	}
	.name:hover {
		text-decoration-color: var(--line-2);
	}
	.name:focus-visible,
	.ask:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 4px;
		border-radius: 4px;
	}
	/* 输入框和名字同宽同高，原地替换；底下一条线表示正在改 */
	.field {
		field-sizing: content;
		min-width: 3em;
		max-width: 10em;
		width: 6em; /* 不支持 field-sizing 的浏览器 */
		border-bottom: 2px solid var(--line-2);
		outline: none;
		caret-color: var(--t1);
	}
	@supports (field-sizing: content) {
		.field {
			width: auto;
		}
	}
	.field::placeholder {
		color: var(--t3);
	}
	.field:focus {
		border-bottom-color: var(--t2);
	}
	/* 没昵称时的小字邀请：和问候同一行、按基线对齐，字号是正文档，颜色最浅 —— 看得见但不抢 */
	.ask {
		margin-left: 0.6em;
		padding: 0;
		border: 0;
		background: none;
		color: var(--t3);
		font: inherit;
		font-size: var(--fs-m);
		font-weight: 400;
		letter-spacing: 0;
		vertical-align: baseline;
		text-decoration: underline;
		text-decoration-color: var(--line-2);
		text-underline-offset: 5px;
		cursor: pointer;
		transition: color var(--fast) var(--ease);
	}
	.ask:hover {
		color: var(--t2);
	}
	.err {
		display: block;
		margin-top: 8px;
		font-size: var(--fs-s);
		font-weight: 400;
		letter-spacing: 0;
		color: var(--t2);
	}
</style>
