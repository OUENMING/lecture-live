<script lang="ts">
	// 下课认课（只对没起名的课）：按内容比对的三档（lib/course/decide.ts，门槛见 docs/PLAN-web-course-match-20261208.md）
	//   guess →「这节像是 FE」［是，归到 FE］［不是］［先不起］
	//   ask   →「这节是哪门课？」2–3 个候选，点一下就归；都不是就自己写
	//   none  → 名字框预填建议名（课上念过的课号 > 第一章标题），［存］［先不起］
	// 名字带讲次（FE L10.1 / ECON10770 Lecture 5 / 第3讲）→ 课名归到 FE，讲次留作这节的副标题（naming.stripLecture）。
	// 跳过后永不自动归课（Owen 12-09）：这里只建议，归不归由用户点。
	// 比对结果由页面算好传进来（match = null 表示还在算 / 没算成，就只给一个空名字框）。
	import { stripLecture } from '#lib/course/naming.ts';

	interface EndMatch {
		tier: 'guess' | 'ask' | 'none';
		candidates: { course: string; score: number }[];
		reason: string[];
		suggest: string;
	}

	let {
		match,
		maxlength,
		onname,
		onreject,
		onskip
	}: {
		match: EndMatch | null;
		maxlength: number;
		/** 存名字：course 已拆掉讲次；失败就抛，错误文案显示在框下面 */
		onname: (course: string, lecture: string | null) => Promise<void>;
		/** 用户说「不是这门」：记进否定表，以后这节不再猜它（失败不挡操作） */
		onreject: (course: string) => void;
		onskip: () => void;
	} = $props();

	// 用户点了「不是」/「都不是」或自己开始写 → 换成名字框
	let typing = $state(false);
	let draft = $state<string | null>(null);
	const value = $derived(draft ?? (match?.tier === 'none' ? match.suggest : ''));
	let busy = $state(false);
	let err = $state('');

	// 已经动手写了（draft 不是 null）就一直留在名字框：比对结果晚到也不把正在写的框换掉
	const mode = $derived(typing || draft !== null || !match || match.tier === 'none' ? 'type' : match.tier);
	const split = $derived(stripLecture(value));
	// 「归到 FE，L10.1 记作这一讲」：只在真拆出讲次、而且还剩课名时提示
	const lectureHint = $derived(
		split.lecture && split.course ? `会归到「${split.course}」，记作第 ${split.lecture} 讲` : ''
	);

	async function save(course: string, lecture: string | null) {
		if (busy || !course.trim()) return;
		busy = true;
		err = '';
		try {
			await onname(course.trim(), lecture);
		} catch (e) {
			err = e instanceof Error ? e.message : String(e);
		} finally {
			busy = false;
		}
	}
	function submit(e: SubmitEvent) {
		e.preventDefault();
		const s = split.course ? split : { course: value.trim(), lecture: null };
		void save(s.course, s.lecture);
	}
	function notThis(course: string) {
		onreject(course);
		err = '';
		typing = true;
		draft = '';
	}
	function noneOfThese() {
		err = '';
		for (const c of match?.candidates ?? []) onreject(c.course);
		typing = true;
		draft = '';
	}
</script>

<section class="ask" aria-label="这节课叫什么">
	{#if mode === 'guess' && match}
		{@const c = match.candidates[0].course}
		<!-- 「这节像是」和课名同一行同一字号，前半句压暗：不在课名上面另放一行小字标签 -->
		<p class="guess"><span class="pre">这节像是</span> {c}</p>
		{#if match.reason.length}<p class="why">都讲到了 {match.reason.join('、')}</p>{/if}
		<div class="row guess-do">
			<button class="pill solid" type="button" disabled={busy} onclick={() => void save(c, null)}>{#if busy}正在存…{:else}是<span class="long">，归到 {c}</span>{/if}</button>
			<button class="pill" type="button" disabled={busy} onclick={() => notThis(c)}>不是</button>
			<button class="pill quiet" type="button" disabled={busy} onclick={onskip}>先不起名</button>
		</div>
	{:else if mode === 'ask' && match}
		<p class="q big">这节是哪门课？</p>
		<div class="row" role="group" aria-label="像的几门课">
			{#each match.candidates as c (c.course)}
				<button class="pill" type="button" disabled={busy} onclick={() => void save(c.course, null)}>{c.course}</button>
			{/each}
			<button class="pill quiet" type="button" disabled={busy} onclick={noneOfThese}>都不是</button>
		</div>
		<p class="why">按这节讲的内容和你以前的课比出来的，点一下就归进那门课。</p>
	{:else}
		<form class="type" onsubmit={submit}>
			<label class="q" for="course-name">给这节课起个名</label>
			<div class="field">
				<!-- svelte-ignore a11y_autofocus -->
				<input
					id="course-name"
					autocomplete="off"
					spellcheck="false"
					{maxlength}
					placeholder="如 ECON10770"
					{value}
					oninput={(e) => (draft = e.currentTarget.value)}
					autofocus={typing}
				/>
				<button class="pill solid" type="submit" disabled={busy || !value.trim()}>{busy ? '正在存…' : '存'}</button>
			</div>
			<p class="why">
				{#if lectureHint}{lectureHint}。{:else if !typing && match?.suggest && value === match.suggest}按课上内容建议的，可以改。{/if}这节用过的术语会一起存进这门课。
			</p>
			<button class="pill quiet skip" type="button" disabled={busy} onclick={onskip}>先不起名</button>
		</form>
	{/if}
	{#if err}<p class="err" role="alert">{err}</p>{/if}
</section>

<style>
	.ask {
		display: grid;
		justify-items: start;
		gap: 10px;
		max-width: 640px;
		margin-bottom: 20px;
	}
	.q {
		margin: 0;
		font-size: var(--fs-s);
		color: var(--t3);
	}
	.guess {
		margin: 0;
		font-size: var(--fs-xl);
		font-weight: 700;
		line-height: var(--lh-tight);
		letter-spacing: -0.01em;
	}
	.q.big {
		font-size: var(--fs-l);
		font-weight: 700;
		color: var(--t1);
	}
	.guess .pre {
		color: var(--t3);
		font-weight: 500;
	}
	.why {
		margin: 0;
		font-size: var(--fs-s);
		line-height: var(--lh-body);
		color: var(--t3);
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin-top: 6px;
	}
	.pill {
		height: 40px;
		padding: 0 18px;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-pill);
		background: none;
		color: var(--t1);
		font: 500 var(--fs-m) / 1 var(--cl-font);
		white-space: nowrap;
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.pill:hover:not(:disabled) {
		background: var(--bg-2);
	}
	.pill:active:not(:disabled) {
		transform: scale(0.97);
	}
	.pill:focus-visible {
		outline: 2px solid var(--t2);
		outline-offset: 2px;
	}
	.pill.solid {
		border-color: var(--t1);
		background: var(--t1);
		color: var(--bg);
	}
	.pill.solid:hover:not(:disabled) {
		background: var(--t2);
		border-color: var(--t2);
	}
	.pill.quiet {
		border-color: transparent;
		color: var(--t2);
	}
	.pill:disabled {
		opacity: 0.4;
		cursor: default;
	}
	.type {
		display: grid;
		gap: 10px;
		justify-items: start;
		width: 100%;
	}
	.field {
		display: flex;
		gap: 6px;
		width: 100%;
		padding: 5px;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-pill);
		background: var(--bg-2);
		box-sizing: border-box;
	}
	.field:focus-within {
		outline: 2px solid var(--t2);
		outline-offset: 3px;
	}
	/* 焦点圈画在外层胶囊上，见 .field:focus-within */
	.field input {
		flex: 1;
		min-width: 0;
		padding: 0 14px;
		border: 0;
		outline: 0; /* unslop-anything-ignore focus-removed */
		background: transparent;
		color: var(--t1);
		font: inherit;
		font-size: var(--fs-l);
	}
	.field input::placeholder {
		color: var(--t3);
	}
	.skip {
		margin-left: -18px;
	}
	@media (max-width: 480px) {
		/* 窄屏课名已经大字写在上面，按钮只留「是」，三个能排一行 */
		.long {
			display: none;
		}
	}
	.err {
		margin: 0;
		font-size: var(--fs-s);
		color: var(--t1);
	}
</style>
