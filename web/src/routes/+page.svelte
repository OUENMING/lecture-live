<script lang="ts">
	// 开课页 = 门面（放映厅，web/DESIGN.md）。主角是一句正在出来的中文（真课回放，不是样机）：没定的字暗，定了变亮。
	// 开课只要一步：课名和术语都可选（Owen 2026-11-19）。没填课名时术语存成「下一节的草稿」，下课在课后页命名时并进那门课。
	import { onMount } from 'svelte';
	import { fly } from 'svelte/transition';
	import { cubicOut } from 'svelte/easing';
	import { prefersReducedMotion } from 'svelte/motion';
	import { goto } from '$app/navigation';
	import SiteHeader from '#lib/ui/SiteHeader.svelte';
	import SiteFooter from '#lib/ui/SiteFooter.svelte';
	import WhatsNew from '#lib/ui/WhatsNew.svelte';
	import ReleaseNotes from '#lib/ui/ReleaseNotes.svelte';
	import Desk from '#lib/desk/Desk.svelte';
	import type { Guess } from '#lib/desk/desk.ts';
	import { autoXmas } from '#lib/ui/XmasIntro.svelte';
	import { clip } from '#lib/demo/player.svelte.ts';
	import { Showcase } from '#lib/demo/showcase.svelte.ts';
	import {
		browserVerdict,
		recentCourses,
		rememberCourse,
		hasPass,
		savePass,
		termsText,
		parseTerms,
		type BrowserVerdict
	} from '#lib/env.ts';
	import { ApiError, api, checkPasscode } from '#lib/api/index.ts';
	import { startRegionProbe } from '#lib/live/region-probe.ts';
	import { prewarmLive } from '#lib/live/warm.ts';
	import { pullTerms, retryPendingTerms, saveTermsSynced, shareEnabled, setShareEnabled } from '#lib/terms/cloud.ts';

	let verdict = $state<BrowserVerdict>('ok');
	let courses = $state<string[]>([]);
	let course = $state('');
	let pass = $state('');
	let needPass = $state(true);
	let error = $state('');
	let starting = $state(false);
	let copied = $state(false);
	// 换了课就换成那门课存着的术语表；课名为空 = 下一节的草稿。用户输入直接覆盖（可写的 $derived）
	// 云端术语拉回来以后 bump 一下，让下面的 $derived 重读本机
	let termsRev = $state(0);
	// 本机存的那份跟着课名走；用户一动手（敲字 / 从课件生成）就以他的为准，
	// 之后改课名、云端拉回都不再盖掉正在编辑的内容（OCR C：原来改一个字课名就把刚敲的术语清空）
	let typed = $state<string | null>(null);
	const stored = $derived((void termsRev, termsText(course.trim())));
	const terms = $derived(typed ?? stored);
	let share = $state(true);
	// 存了通行码的人（回访）首页换成开课台（Owen 12-08）。只在挂载时定一次：中途点「更换」通行码不把整页换掉
	let back = $state(false);
	// 开课台按上课时间猜到的课：课名还空着就先填上（猜不准就不填，DESIGN.md「课前回顾」）
	let guess = $state<Guess | null>(null);
	function onGuess(g: Guess | null) {
		guess = g;
		if (g && !course.trim()) {
			course = g.course;
			typed = null;
		}
	}
	// 首页那句字幕：只放完整句子、一句一句来（选句和节奏在 lib/demo/showcase.ts，Owen 12-08）。
	// 版面高度固定；逐字 / 逐词各是一个元素，新出来的淡入，最后几个先暗一点再亮；换句时旧句上移淡出、新句从下面浮上来。
	const sc = new Showcase();
	const tidy = (t: string) => t.replace(/([，。？！；：、])\s+/g, '$1');
	const reel = $derived.by(() => {
		const cur = sc.cur;
		const words: { k: number; t: string; on: boolean }[] = [];
		let w = 0;
		for (const [k, t] of (cur?.en ?? '').split(/(\s+)/).entries()) {
			if (!/\S/.test(t)) {
				if (w < sc.words) words.push({ k, t, on: true });
				continue;
			}
			if (w++ >= sc.words) break;
			words.push({ k, t, on: !sc.typing || w < sc.words });
		}
		const zh = tidy(cur?.zh ?? '');
		const shown = Math.min(zh.length, sc.chars);
		return {
			id: sc.n,
			en: words,
			zh: [...zh.slice(0, shown)].map((c, k) => ({ k, c, on: !sc.typing || k < shown - 3 })),
			past: sc.past ? { id: sc.n - 1, zh: tidy(sc.past.zh) } : null
		};
	});
	const rise = () => ({ y: prefersReducedMotion.current ? 0 : 18, duration: prefersReducedMotion.current ? 0 : 350, easing: cubicOut });
	const leave = () => ({ y: prefersReducedMotion.current ? 0 : -18, duration: prefersReducedMotion.current ? 0 : 200, easing: cubicOut });

	let moreOpen = $state(false);
	const termCount = $derived(parseTerms(terms).length);
	const moreSummary = $derived(
		[course.trim(), termCount ? `${termCount} 个术语` : ''].filter(Boolean).join('，')
	);
	// 从课件生成候选术语（第一次点会下载约 13 MB 的 Python 运行时）
	let prepBusy = $state(false);
	let prepNote = $state('');
	let fileInput = $state<HTMLInputElement>();
	function prepFrom(e: Event) {
		const input = e.currentTarget as HTMLInputElement;
		const files = [...(input.files ?? [])];
		input.value = '';
		void prepFiles(files);
	}
	// 课件可以直接拖到这页任何地方（和桌面版一样）：松手就展开「课名和术语」并开始挑
	const PREP_EXT = /\.(pdf|pptx|docx)$/i;
	let dragging = $state(false);
	let dragDepth = 0;
	const hasFiles = (e: DragEvent) => !!e.dataTransfer?.types.includes('Files');
	function onDragEnter(e: DragEvent) {
		if (!hasFiles(e) || verdict !== 'ok') return;
		e.preventDefault();
		dragDepth++;
		dragging = true;
	}
	function onDragOver(e: DragEvent) {
		if (!hasFiles(e) || verdict !== 'ok') return;
		e.preventDefault();
		if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
	}
	function onDragLeave() {
		dragDepth = Math.max(0, dragDepth - 1);
		if (!dragDepth) dragging = false;
	}
	function onDrop(e: DragEvent) {
		if (!hasFiles(e) || verdict !== 'ok') return;
		e.preventDefault();
		dragDepth = 0;
		dragging = false;
		const all = [...(e.dataTransfer?.files ?? [])];
		const files = all.filter((f) => PREP_EXT.test(f.name));
		moreOpen = true;
		if (!files.length) {
			prepNote = '只认 PDF / PPTX / DOCX。';
			return;
		}
		if (prepBusy) return;
		void prepFiles(files);
	}
	async function prepFiles(files: File[]) {
		if (!files.length) return;
		const c = course.trim();
		prepBusy = true;
		prepNote = '正在读课件（第一次要下载约 13 MB）…';
		try {
			if (needPass) {
				if (!pass.trim()) throw new ApiError('passcode', 'missing', '先填通行码。');
				await checkPasscode(pass.trim());
				savePass(pass.trim());
				needPass = false;
			}
			const { termsFromFiles } = await import('#lib/prep/browser.ts');
			const r = await termsFromFiles(files, c || '这节课', (p) => (prepNote = `正在从课件里挑术语（${p.done}/${p.total}）…`));
			const before = parseTerms(terms).length;
			const merged = parseTerms([terms, ...r.terms].join('\n'));
			typed = merged.join('\n');
			void saveTermsSynced(api, c, terms);
			const added = merged.length - before;
			const bad = r.failed.map((f) => `${f.name}：${f.reason}`).join('；');
			prepNote = (r.terms.length ? `挑出 ${r.terms.length} 个，新加 ${added} 个。` : '没挑出术语。') + (bad ? ` 没读成：${bad}` : '');
		} catch (err) {
			if (err instanceof ApiError && err.kind === 'passcode') needPass = true;
			prepNote = err instanceof ApiError ? err.message : `生成失败：${err instanceof Error ? err.message : String(err)}`;
		} finally {
			prepBusy = false;
		}
	}
	/** 浏览器开了「省流量」（Chrome Data Saver / 系统低数据模式） */
	function saveData(): boolean {
		return (navigator as { connection?: { saveData?: boolean } }).connection?.saveData === true;
	}
	/** 首屏画完、主线程闲下来再做（最迟 3 s）；没有 requestIdleCallback 的浏览器（Safari）退 1.5 s */
	function whenIdle(f: () => void): void {
		const ric = (globalThis as { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number }).requestIdleCallback;
		if (ric) ric(f, { timeout: 3000 });
		else setTimeout(f, 1500);
	}
	const TERMS_PLACEHOLDER = '一行一个：人名、专有名词、课上常说的缩写\nCobb-Douglas\nMarginal rate of substitution';

	onMount(() => {
		verdict = browserVerdict();
		courses = recentCourses().slice(0, 3);
		needPass = !hasPass();
		share = shareEnabled();
		back = !needPass && verdict === 'ok';
		delete document.documentElement.dataset.back; // app.html 里先藏起首页字幕，免得回访的人先看见它闪一下
		if (!back) void sc.start(prefersReducedMotion.current);
		autoXmas(); // 每年 12-01 到 12-14 每天第一次打开门面播一遍（每人每年最多 2 次，同桌面开课面板）
		// 术语以云端为准：换电脑、清过浏览器也找得回来（通行码就是账号）
		if (!needPass) {
			// Soniox 选区：后台量一次各区建连 + 往返（3 s 内，30 分钟有效），上课页只读结果、不等它
			void startRegionProbe();
			// 回访的人多半是来开课的：页面闲下来就预热识别核心（开了「省流量」的不预热，点开课时再热）
			if (back && !saveData()) whenIdle(prewarmLive);
			void retryPendingTerms(api).catch(() => {});
			void pullTerms(api)
				.then((r) => {
					if (r.updated) termsRev++;
				})
				.catch(() => {});
		}
		return () => sc.stop();
	});

	async function copyLink() {
		try {
			await navigator.clipboard.writeText(location.href);
			copied = true;
		} catch {
			copied = false;
		}
	}

	async function start(e: SubmitEvent) {
		e.preventDefault();
		error = '';
		const c = course.trim();
		if (needPass && !pass.trim()) {
			error = '请填通行码。';
			(document.getElementById('pass') as HTMLInputElement | null)?.focus();
			return;
		}
		starting = true;
		// 验码、跳页这一两秒也拿来预热（幂等：开课台已经热着就只续期）
		if (verdict === 'ok') prewarmLive();
		// 第一次填码：先问一次 Worker 这个码能不能用（领一把临时 key，不花对话额度），不行就留在这页说清楚
		if (needPass) {
			try {
				await checkPasscode(pass.trim());
			} catch (err) {
				error = err instanceof ApiError ? err.message : '连不上服务器。检查一下网络，或者开着代理就先关掉再试。';
				starting = false;
				return;
			}
			savePass(pass.trim());
		}
		if (c) rememberCourse(c);
		// 写本机 + 推上云（失败自己排队，不挡开课）。只有用户动过术语才推：没动过的是本机那份，
		// 换电脑第一次填码时本机是空的，推上去会把云端这门课的术语整份盖掉（OCR 2026-12-02）
		if (typed !== null) void saveTermsSynced(api, c, terms);
		// 麦克风权限在上课页开课时要（同一个页面会话，这次点击算用户手势）
		await goto(c ? `/class?course=${encodeURIComponent(c)}` : '/class');
	}
</script>

<svelte:head>
	<title>ClassLive：英文课，实时看中文</title>
	<meta name="description" content="老师讲英文，屏幕上实时出中英双语字幕，下课出笔记。" />
</svelte:head>

{#snippet startArea()}
					{#if moreOpen}
						<div class="more" id="more">
							{#if needPass}
								<div class="field">
									<label for="course">课名</label>
									<input
										id="course"
										name="course"
										list="course-list"
										autocomplete="off"
										spellcheck="false"
										placeholder="如 ECON10770"
										bind:value={course}
										disabled={verdict !== 'ok'}
									/>
								</div>
							{/if}
							<div class="field">
								<label for="terms">术语{#if moreSummary}<span class="sum">{moreSummary}</span>{/if}</label>
								<textarea
									id="terms"
									rows="4"
									spellcheck="false"
									placeholder={TERMS_PLACEHOLDER}
									value={terms}
									oninput={(e) => (typed = e.currentTarget.value)}
									disabled={verdict !== 'ok'}
								></textarea>
							</div>
							<div class="prep">
								<button type="button" class="ghost" onclick={() => fileInput?.click()} disabled={prepBusy || verdict !== 'ok'}>
									{prepBusy ? '正在生成…' : '从课件生成'}
								</button>
								<span class="hint">也可以把 PDF、PPTX、DOCX 拖到这页上</span>
								<input
									bind:this={fileInput}
									class="file"
									type="file"
									accept=".pdf,.pptx,.docx"
									multiple
									onchange={prepFrom}
									tabindex="-1"
									aria-hidden="true"
								/>
							</div>
							{#if prepNote}<p class="hint" role="status">{prepNote}</p>{/if}
							<label class="share">
								<input
									type="checkbox"
									checked={share}
									onchange={(e) => {
										share = e.currentTarget.checked;
										setShareEnabled(share);
									}}
								/>
								<span>和相近课的同学共享术语</span>
							</label>
							<p class="hint">术语跟着通行码存在云端，换电脑也在。</p>
						</div>
					{/if}

					{#if !needPass && courses.length}
						<div class="quick" role="group" aria-label="上过的课：点一下带上那门课的术语">
							{#each courses as c (c)}
								<button
									type="button"
									class="chip"
									aria-pressed={course.trim() === c}
									onclick={() => {
										course = course.trim() === c ? '' : c;
										typed = null; // 换成那门课存着的术语（chip 说的「带上那门课的术语」）
									}}>{c}</button
								>
							{/each}
						</div>
					{/if}

					<form class="start" onsubmit={start} novalidate>
						{#if needPass}
							<label class="sr" for="pass">通行码</label>
							<input
								id="pass"
								name="pass"
								class="num"
								autocomplete="off"
								spellcheck="false"
								placeholder="输入通行码"
								aria-describedby="pass-hint"
								bind:value={pass}
								disabled={verdict !== 'ok'}
							/>
						{:else}
							<label class="sr" for="course">课名</label>
							<input
								id="course"
								name="course"
								list="course-list"
								autocomplete="off"
								spellcheck="false"
								placeholder="课名"
								bind:value={course}
								disabled={verdict !== 'ok'}
							/>
							{#if guess && course.trim() === guess.course}<span class="why">{guess.why}</span>{/if}
						{/if}
						<datalist id="course-list">
							{#each courses as c (c)}<option value={c}></option>{/each}
						</datalist>
						<button class="go" type="submit" disabled={verdict !== 'ok' || starting}>
							{starting ? (needPass ? '正在核对…' : '正在进教室…') : '开始上课'}
						</button>
					</form>
					{#if error}<p class="err" role="alert">{error}</p>{/if}
					{#if verdict === 'other'}
						<p class="err" role="alert">请换电脑上的 Chrome 或 Edge：字幕要浮在课件上，只有它们支持置顶小窗。</p>
					{/if}

					<div class="under">
						{#if needPass}
							<span id="pass-hint">发你链接的朋友会给你，只填这一次</span>
						{:else}
							<span>通行码已保存，<button type="button" class="link" onclick={() => (needPass = true)}>更换</button></span>
						{/if}
						<button type="button" class="link" aria-expanded={moreOpen} aria-controls="more" onclick={() => (moreOpen = !moreOpen)}>
							课名和术语
						</button>
					</div>
{/snippet}

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div class="page" ondragenter={onDragEnter} ondragover={onDragOver} ondragleave={onDragLeave} ondrop={onDrop}>
	<SiteHeader />
	{#if dragging}
		<div class="drop" aria-hidden="true">
			<p>松手，从课件里挑术语</p>
			<span>PDF、PPTX、DOCX</span>
		</div>
	{/if}

	{#if back}
		<main class="desk-wrap">
			<Desk {course} onguess={onGuess}>{@render startArea()}</Desk>
		</main>
	{:else}
	<main class="hero">
		<section class="reel" aria-label="示例：一节英文公开课的实时中文字幕">
			<div class="reel-in" aria-hidden="true">
				<div class="stack past">
					{#if reel.past}
						{#key reel.past.id}
							<p in:fly={rise()} out:fly={leave()}>{reel.past.zh}</p>
						{/key}
					{/if}
				</div>
				<div class="stack en">
					{#key reel.id}
						<p in:fly={rise()} out:fly={leave()}>
							{#each reel.en as w (w.k)}<span class="bit" class:dim={!w.on}>{w.t}</span>{/each}
						</p>
					{/key}
				</div>
				<div class="stack zh">
					{#key reel.id}
						<p in:fly={rise()} out:fly={leave()}>
							{#each reel.zh as ch (ch.k)}<span class="bit" class:dim={!ch.on}>{ch.c}</span>{/each}{#if sc.typing}<span
									class="caret"
								></span>{/if}
						</p>
					{/key}
				</div>
			</div>
		</section>

		<div class="foot">
			<p class="claim"><b>英文课，实时看中文。</b>老师说完一句，中文就出来一句。<br />下课后整节课整理成笔记。</p>

			<div class="act">
				{#if verdict === 'mobile'}
					<div class="notice" role="status">
						<p><b>请在电脑上打开。</b>上课要用电脑上的 Chrome 或 Edge，把链接发到电脑上。</p>
						<button type="button" class="go" onclick={copyLink}>{copied ? '已复制链接' : '复制链接'}</button>
					</div>
				{:else}
					{@render startArea()}
				{/if}
			</div>
		</div>

		<p class="credit">
			这段来自 {clip.course}（{clip.who}），<a href={clip.href} target="_blank" rel="noopener">MIT OpenCourseWare</a>，{clip.license}；译文由 ClassLive 实时生成
		</p>
	</main>
	{/if}

	<section class="log" aria-label="更新记录">
		<ReleaseNotes />
	</section>
	<WhatsNew />
	<SiteFooter />
</div>

<style>
	.page {
		min-height: 100dvh;
		display: grid;
		grid-template-rows: auto 1fr auto;
		background: var(--bg);
		color: var(--t1);
		font-family: var(--cl-font);
	}

	/* 一屏三层：上面是幕布（那句字幕），下面一行左边一句话说清是什么，右边开课胶囊，最底下一行出处。
	   左右边距与 SiteHeader 同一个 clamp，字幕、说明和 logo 对齐在同一条竖线上。 */
	.hero {
		--gutter: clamp(16px, 4vw, 56px);
		display: grid;
		grid-template-rows: minmax(0, 1fr) auto auto;
		min-height: calc(100dvh - 72px);
		padding: 0 var(--gutter) 20px;
		box-sizing: border-box;
	}

	/* 幕布：三块高度都是固定的（上一句两行、英文两行、中文三行），字怎么变版面都不动 */
	.reel {
		display: flex;
		flex-direction: column;
		justify-content: center;
		min-height: 0;
		overflow: hidden;
		padding: 24px 0 clamp(32px, 7vh, 96px);
	}
	.stack {
		display: grid;
	}
	/* 换句时新旧两句叠在同一格里交替，不挤动下面 */
	.stack > p {
		grid-area: 1 / 1;
		margin: 0;
	}
	.past {
		height: 3em;
		font-size: var(--fs-l);
		line-height: 1.5;
		font-weight: 500;
		color: var(--t4);
	}
	.past p {
		display: -webkit-box;
		-webkit-box-orient: vertical;
		-webkit-line-clamp: 2;
		line-clamp: 2;
		overflow: hidden;
	}
	.en {
		height: 2.8em;
		margin-top: clamp(16px, 3vh, 36px);
		max-width: 46em;
		font-size: var(--fs-lede);
		line-height: 1.4;
		letter-spacing: -0.01em;
		color: var(--t2);
	}
	.zh {
		--zh: calc(var(--fs-hero) * 0.72);
		height: calc(var(--zh) * 1.18 * 3);
		margin-top: clamp(14px, 2.4vh, 24px);
		max-width: 17em;
		font-size: var(--zh);
		font-weight: 700;
		line-height: 1.18;
		letter-spacing: -0.02em;
	}
	/* 每个字 / 词：出现时淡入；没定的偏暗，定下来慢慢亮 */
	.bit {
		transition: opacity calc(var(--stage) * 1.5) var(--ease);
		animation: appear var(--stage) var(--ease) backwards;
	}
	.bit.dim {
		opacity: 0.35;
	}
	@media (prefers-reduced-motion: reduce) {
		.bit {
			animation: none;
			transition: none;
		}
	}
	@keyframes appear {
		from {
			opacity: 0;
		}
	}
	.caret {
		display: inline-block;
		width: 0.055em;
		height: 0.8em;
		margin-left: 0.08em;
		vertical-align: -0.05em;
		background: var(--t1);
	}

	.foot {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(320px, 520px);
		align-items: start;
		gap: 32px clamp(32px, 6vw, 120px);
	}
	.claim {
		margin: 8px 0 0;
		max-width: 36em;
		font-size: var(--fs-m);
		line-height: 1.75;
		color: var(--t2);
		text-wrap: pretty;
	}
	.claim b {
		color: var(--t1);
		font-weight: 500;
	}

	/* 回访的人：app.html 在第一帧前打上 data-back，首页字幕先藏着，挂载后换成开课台 */
	:global(:root[data-back]) .hero {
		visibility: hidden;
	}
	/* 胶囊里课名后面那句「你周二 10 点的课」：只在课名就是猜到的那门时出现 */
	.why {
		flex: none;
		align-self: center;
		padding-right: 6px;
		font-size: var(--fs-s);
		color: var(--t3);
		white-space: nowrap;
	}
	@media (max-width: 560px) {
		.why {
			display: none; /* 窄屏让给课名，课名本身就是猜到的那门 */
		}
	}

	/* 开课胶囊：输入框和按钮是同一个能点的东西，所以整条是胶囊；焦点圈画在整条上 */
	.start {
		display: flex;
		gap: 8px;
		padding: 6px;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-pill);
		background: var(--bg-2);
		view-transition-name: dock;
	}
	.start:focus-within {
		outline: 2px solid var(--t2);
		outline-offset: 3px;
	}
	/* 焦点圈画在外层胶囊上，见 .start:focus-within */
	.start input {
		flex: 1;
		min-width: 0;
		padding: 0 18px;
		border: 0;
		outline: 0; /* unslop-anything-ignore focus-removed */
		background: transparent;
		color: var(--t1);
		font: inherit;
		font-size: var(--fs-m);
	}
	.start input::placeholder,
	.more input::placeholder,
	.more textarea::placeholder {
		color: var(--t3);
	}
	.go {
		flex: none;
		padding: 14px 26px;
		border: 0;
		border-radius: var(--radius-pill);
		background: var(--t1);
		color: var(--bg);
		font: inherit;
		font-size: var(--fs-m);
		font-weight: 500;
		white-space: nowrap;
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.go:hover:not(:disabled) {
		background: var(--press);
	}
	.go:active:not(:disabled) {
		transform: scale(0.97);
	}
	.go:disabled {
		opacity: 0.5;
		cursor: default;
	}

	.under {
		display: flex;
		justify-content: space-between;
		gap: 16px;
		margin-top: 14px;
		padding: 0 25px; /* 和输入框里的字对齐：胶囊边 1 + 内边距 6 + 输入框 18 */
		font-size: var(--fs-s);
		color: var(--t3);
	}
	.link {
		padding: 0;
		border: 0;
		border-bottom: 1px solid var(--line-2);
		background: none;
		color: var(--t2);
		font: inherit;
		cursor: pointer;
		transition: color var(--fast) var(--ease);
	}
	.link:hover {
		color: var(--t1);
	}
	.err {
		margin: 12px 0 0;
		padding: 0 25px;
		font-size: var(--fs-s);
		font-weight: 500;
		color: var(--t1);
	}

	/* 上过的课：点一下带上那门课的术语 */
	.quick {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin-bottom: 12px;
		padding: 0 6px;
	}
	.chip {
		padding: 6px 14px;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-pill);
		background: none;
		color: var(--t2);
		font: inherit;
		font-size: var(--fs-s);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease);
	}
	.chip:hover {
		color: var(--t1);
	}
	.chip[aria-pressed='true'] {
		background: var(--bg-3);
		color: var(--t1);
	}

	/* 课名和术语：成块内容，16px */
	.more {
		display: grid;
		gap: 14px;
		margin-bottom: 12px;
		padding: 20px;
		border-radius: var(--radius);
		background: var(--bg-2);
	}
	.field {
		display: grid;
		gap: 8px;
	}
	.field label {
		display: flex;
		gap: 12px;
		font-size: var(--fs-s);
		color: var(--t2);
	}
	.sum {
		margin-left: auto;
		color: var(--t3);
	}
	.more input,
	.more textarea {
		box-sizing: border-box;
		width: 100%;
		padding: 10px 16px;
		border: 1px solid var(--line-2);
		background: var(--bg);
		color: var(--t1);
		font: inherit;
		font-size: var(--fs-m);
	}
	.more input {
		border-radius: var(--radius-pill);
	}
	.more textarea {
		border-radius: var(--radius-s);
		resize: vertical;
		line-height: 1.6;
	}
	.prep {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 8px 12px;
	}
	.ghost {
		padding: 8px 16px;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-pill);
		background: none;
		color: var(--t1);
		font: inherit;
		font-size: var(--fs-s);
		cursor: pointer;
		transition: background-color var(--fast) var(--ease);
	}
	.ghost:hover:not(:disabled) {
		background: var(--hover);
	}
	.file {
		display: none;
	}
	.share {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: var(--fs-s);
		color: var(--t2);
	}
	.share input {
		accent-color: var(--t1);
	}
	.hint {
		margin: 0;
		font-size: var(--fs-s);
		color: var(--t3);
	}

	.notice {
		padding: 20px;
		border-radius: var(--radius);
		background: var(--bg-2);
	}
	.notice p {
		margin: 0 0 14px;
		font-size: var(--fs-m);
		line-height: 1.7;
		color: var(--t2);
	}
	.notice b {
		color: var(--t1);
		font-weight: 500;
	}

	.credit {
		margin: 28px 0 0;
		font-size: var(--fs-xs);
		color: var(--t3);
	}
	.credit a {
		color: inherit;
	}

	.log {
		padding: 56px var(--gutter, clamp(16px, 4vw, 56px)) 72px;
		border-top: 1px solid var(--line);
	}

	/* 拖课件进来：整页盖一层，说松手会怎样 */
	.drop {
		position: fixed;
		inset: 12px;
		z-index: 40;
		display: grid;
		place-content: center;
		gap: 8px;
		text-align: center;
		border: 1px dashed var(--line-2);
		border-radius: var(--radius);
		background: color-mix(in srgb, var(--bg) 92%, transparent);
		pointer-events: none;
	}
	.drop p {
		margin: 0;
		font-size: var(--fs-xl);
		font-weight: 500;
	}
	.drop span {
		font-size: var(--fs-s);
		color: var(--t3);
	}

	.sr {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}

	@media (max-width: 900px) {
		.foot {
			grid-template-columns: minmax(0, 1fr);
		}
	}
	@media (max-width: 520px) {
		.hero {
			min-height: auto;
		}
		.reel {
			min-height: 52vh;
		}
		.past {
			font-size: var(--fs-m);
		}
		.claim br {
			display: none;
		}
		.go {
			padding: 12px 20px;
		}
	}
</style>
