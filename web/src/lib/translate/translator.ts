// 翻译接线：定稿句（排队、逐句流式上屏）+ 草稿句（只译最新、旧的作废）。
// 对外：`new Translator({ prompt, request, ... })` → `final(...)` / `draft(...)` / `noteFinal(seg)`；
// 状态与回调用在构造时注入，所以本模块不碰 DOM、不碰计时器全局、不认 fetch 地址。
// 为什么这样分两条：桌面版也是两条线程 —— 定稿串行（一句接一句，`final_worker`），
// 草稿单槽（新的顶掉旧的，`DraftTranslator`）。并发上限照桌面：定稿 1、草稿 1、互不等待。
// 失败口径：软失败（回显 / 空包 / 4xx）立刻重试一次；基础设施类失败（断网 / 500 502 503 504）按「退避 + 抖动 + 限次」
// 最多再试三次；用完预算就标「这句没译出」（`failed`），下一句照常，不卡队列（见 `BACKOFF_CAPS_MS`）。

import { fillerZh, stripInlineBackchannel } from './filler';
import { createRepeatCache } from './repeat-cache';
import type { TwoLineResult } from './format';
import { TwoLineParser, looksLikeEcho } from './format';
import type { PromptBuilder, TermConfig } from './prompt';
import { MAX_TOKENS, finalMaxTokens, streamChat, type ChatError } from './stream';

/** 一次流式请求的注入面（真链路是 `streamChat`，测试里是假 fetch 塞进 `streamChat`）。 */
export type ChatFn = typeof streamChat;

export interface TranslatorDeps {
	/** 请求体拼装（Pyodide 里的 `prompt_core`；见 prompt.ts） */
	prompt: PromptBuilder;
	/** POST 的目标 URL + 请求头（含通行码）；每次调用现取，通行码可能中途换掉 */
	endpoint: () => { url: string; headers: Record<string, string> };
	/** 本课术语/领域配置；缺省 = 空（与桌面空术语表逐字相同） */
	cfg?: TermConfig;
	/** 注入的流式请求；默认真的 `streamChat` */
	chat?: ChatFn;
	/** 注入的时钟（延迟打点用）；默认 `Date.now` */
	now?: () => number;
	/** 定稿句译文变化：`zh` 是到目前累积的中文，`en` 是解析出的修正英文（还没出现就是原文） */
	onFinal: (ev: { seg: number; zh: string; en: string; done: boolean; failed: boolean }) => void;
	/** 草稿译文变化（整段覆盖，空串 = 清掉） */
	onDraft: (ev: { zh: string }) => void;
	/**
	 * 定稿请求发出那一刻这句屏上的 Soniox 中文草稿（只有 sxzh 模式给；不给 / 回空 = 不带，请求与原来逐字相同）。
	 * 每次发请求现取（重试也是）：Soniox 的译文封口后还会往后长，越晚取越全。
	 */
	draftOf?: (seg: number) => string;
	/**
	 * 这句的定稿请求要不要先等草稿长完（只有 sxzh 模式给）：回 `null` = 不等，照原样立刻发（关着时一个微任务都不多）；
	 * 回 Promise = 等它 resolve 再取 `draftOf`。只在第一次发请求时等，重试不等。
	 */
	draftReady?: (seg: number) => Promise<void> | null;
	/** 排障打点（可选，旁路）：每次请求一条。抛错被吞，不影响翻译 */
	onTrace?: (ev: TraceEvent) => void;
	/** 注入的等待（退避用）；默认 setTimeout，`close()` 会让它提前醒 */
	sleep?: (ms: number) => Promise<void>;
	/** 注入的 [0,1) 随机数（退避抖动用）；默认 `Math.random` */
	random?: () => number;
	/** 积压放开并发的阈值；缺省用 `CONCURRENCY`（只填想改的那几项） */
	concurrency?: Partial<ConcurrencyPolicy>;
}

/**
 * 定稿在途上限的判据（2026-12：258 句的课句子来得比译得快，排队 60–90 s、下课时没译完）。
 * 正常节奏仍是 1 个在途（定稿串行，别让同一只模型自己抢自己）；只有「队首已经等太久」
 * 或「队列堆起来了」才放开到 `maxPar`，积压一消化就自动收回 1。
 */
export interface ConcurrencyPolicy {
	/** 队首那句从封口到现在等了多少毫秒，到顶就放开 */
	waitMs: number;
	/** 队列里攒到几句就放开 */
	queueLen: number;
	/** 放开时最多几个在途 */
	maxPar: number;
}

export const CONCURRENCY: ConcurrencyPolicy = { waitMs: 4000, queueLen: 4, maxPar: 3 };

/** 一次翻译请求的结局（遥测用；对齐桌面 `.live.jsonl` 的逐句打点，外加失败原因） */
export interface TraceEvent {
	kind: 'final' | 'draft' | 'spec';
	seg: number;
	attempt?: number;
	/** ok / stale（草稿过期丢弃）/ empty / echo / error / aborted / prompt（拼请求失败）/ local（整句附和词，本地给中文，filler.ts）/ cache（同一句以前译过，直接复用 repeat-cache） */
	outcome: 'ok' | 'stale' | 'empty' | 'echo' | 'error' | 'aborted' | 'prompt' | 'local' | 'cache';
	/** 封口 → 发出请求（定稿排队等了多久） */
	wait_ms?: number;
	/** 发出 → 第一个增量 */
	first_ms?: number | null;
	/** 发出 → 结束 */
	ms: number;
	status?: number;
	err?: string;
	/** 这次失败后决定退避多久再重试（毫秒）；没有重试就不带 */
	retry_in_ms?: number;
	/** 并发启用时（发出这次请求时在途 > 1）的在途数；串行时不带，trace 保持原样 */
	par?: number;
	/** 这句用的是投机请求：比封口早发了多少毫秒（没用投机就不带） */
	spec_ms?: number;
}

/**
 * 投机定稿翻译（2026-12-09）：句末标点刚在 non-final 里出现、核心还在等它稳 0.3 s 时，先按这句发定稿请求。
 * 封出来的句子逐字相同 → 直接接这条流；不同 / 候选变了 → 取消丢掉。
 * 离线重放 3 段 Soniox 录音（docs/design/redesign-20261208/RESEARCH-draft-pipeline-20261209.md）：81% 的句子早 0.30 s，白发约 1%。
 */
interface Spec {
	key: string;
	/** 发出时的前文窗口；封口时前文变了（并发乱序）就不认 */
	ctx: string;
	t0: number;
	ctl: AbortController;
	/** 还没人接手之前到的增量，接手时一次补给 */
	buf: string[];
	sink: ((d: string) => void) | null;
	result: Promise<string>;
}

const specKey = (en: string): string => en.replace(/\s+/g, ' ').trim();

interface Queued {
	seg: number;
	en: string;
	context: string[];
	/** 封口时刻（毫秒），交给 `onFinal` 时原样带上，供 LiveSession 打延迟 */
	tSealed: number;
	attempt: number;
	/** 接手的投机请求（只用于第一次尝试） */
	spec?: Spec;
	/** 送翻译前去掉了句中附和词（`stripInlineBackchannel`）→ 回给界面的英文用这份原句（英文原文不改） */
	origEn?: string;
}

interface DraftJob {
	seq: number;
	seg: number;
	gen: number;
	en: string;
	ctl: AbortController;
	/** 本句上一版显示的中文（偏置重译，2026-12-10）；空 = 不带 */
	prevZh: string;
}

/** 软失败（回显 / 空包 / 4xx / 提示词拼装失败）最多试几次（桌面：`fix_and_translate_stream` 失败由调用方兜底；这里多给一次重试）。 */
const MAX_ATTEMPTS = 2;

/** 定稿前等草稿的硬上限（调用方 LiveSession 自己 300 ms 就放行；这里只防它出错永不放行） */
export const DRAFT_READY_CAP_MS = 1000;

/**
 * 基础设施类失败（断网 / 500 502 503 504）的退避预算：每次重试前等 `cap/2 + 随机(0~cap/2)`（equal jitter），cap 逐次拉长。
 * 最长约 17 s、平均约 13 s —— 够盖住 2026-11-23 12:20Z 那次通行码 Durable Object 约 15 s 的不可用
 * （旧口径两次请求隔约 20 ms，第 174–178 句整串丢译文）。
 * 依据：AWS Builders Library「Timeouts, retries, and backoff with jitter」、Google SRE「Addressing Cascading Failures」
 * （退避 + 抖动 + 限次）、Cloudflare DO 文档「Error handling」（瞬时错误要指数退避）。
 */
export const BACKOFF_CAPS_MS = [2000, 5000, 10000] as const;
/** 降级档（上一句已用完预算、至今没成功过）：只退避一次，免得每句都等满 17 s、队列越堆越长。 */
const DEGRADED_CAPS_MS = [2000] as const;

/** 这次失败算不算「基础设施类」：断网 / 流被掐（ChatError 且 status 0）、500 / 502 / 503 / 504。取消、回显、空包、4xx 都不算。 */
function isInfraFailure(e: unknown): boolean {
	if (!(e instanceof Error) || e.name !== 'ChatError') return false;
	const { aborted, status } = e as Partial<ChatError>;
	if (aborted === true) return false;
	return status === 0 || status === 500 || status === 502 || status === 503 || status === 504;
}

export class Translator {
	#deps: TranslatorDeps;
	#now: () => number;
	#chat: ChatFn;
	/** 已定稿的修正英文（桌面 `finals`）：下一句的前文窗口从这里取 */
	#finals: string[] = [];
	#q: Queued[] = [];
	#trace: (ev: TraceEvent) => void;
	/** `#finals` 每一条对应的段号（同序）：并发完成是乱序的，前文窗口必须按段号排 */
	#finalSegs: number[] = [];
	/** 在途的定稿句（Promise → job）：并发上限与「等一个腾位」都靠它 */
	#finalJobs = new Map<Promise<void>, Queued>();
	#par: ConcurrencyPolicy;
	/** pump 循环已跑起来（不是「有活干」；循环在队列空时自己退） */
	#pumping = false;
	/** 「有新句到达 / 关课」的门：让等位的 pump 立刻重算一次上限（不然满 4 句要等上一句译完才放宽） */
	#gate: { p: Promise<void>; open: () => void } | null = null;
	#closed = false;
	/** 上一句把退避预算用完、之后还没成功过 → 进降级档（见 `DEGRADED_CAPS_MS`） */
	#degraded = false;
	/** 正在退避等待的句子：`close()` 叫醒它们 */
	#sleepers = new Set<() => void>();
	#draft: DraftJob | null = null;
	/** 最近一次上屏的草稿译文（清空时要知道上一条是不是自己发的） */
	#draftZh = '';
	/** 最近一次送翻的草稿（段号 + 原文），用来去重 —— 桌面由 `draft_policy` 的触发判据挡在前面 */
	#lastDraftSeg = -1;
	#lastDraftEn = '';
	/**
	 * 短句译文缓存（repeat-cache.ts）：同一句话第二次进来时不发请求、不进前文窗口。
	 * 2026-12-02：12-01 复读环 1809 句 "All right." 全去排队（p90 92 s）；掐流之外再把这层堵住。
	 */
	#repeat = createRepeatCache({ now: () => this.#now() });
	/** 在途的投机请求（最多一条） */
	#spec: Spec | null = null;

	constructor(deps: TranslatorDeps) {
		this.#deps = deps;
		this.#now = deps.now ?? (() => Date.now());
		this.#chat = deps.chat ?? streamChat;
		this.#par = { ...CONCURRENCY, ...deps.concurrency };
		const tr = deps.onTrace;
		this.#trace = tr
			? (ev) => {
					try {
						tr(ev);
					} catch {
						/* 打点永不影响翻译 */
					}
				}
			: () => {};
	}

	/** 已定稿句的修正英文序列（前文窗口的唯一来源）。 */
	get context(): readonly string[] {
		return this.#finals;
	}

	/** 排队翻一句定稿。返回 Promise 在本句真正处理完（成功 / 放弃）时 resolve。 */
	final(seg: number, en: string, tSealed: number = this.#now()): Promise<void> {
		if (this.#closed) return Promise.resolve();
		// 整句附和词：本地给中文、不排队、不进前文窗口（filler.ts 文件头：boluo 11-30 被 528 句 "Yeah." 堵了 90 s）
		const local = fillerZh(en);
		if (local !== null) {
			this.#trace({ kind: 'final', seg, outcome: 'local', wait_ms: 0, first_ms: null, ms: 0 });
			this.#deps.onFinal({ seg, zh: local, en, done: true, failed: false });
			return Promise.resolve();
		}
		// 短句以前译过：同一句的译文就那一份，直接给（同样不排队、不进前文窗口）
		const cached = this.#repeat.get(en);
		if (cached !== null) {
			this.#trace({ kind: 'final', seg, outcome: 'cache', wait_ms: 0, first_ms: null, ms: 0 });
			this.#deps.onFinal({ seg, zh: cached, en, done: true, failed: false });
			return Promise.resolve();
		}
		// 句中被句号隔开的「Mm-hm.」不送翻译（12-16 Owen 定；filler.ts 文件头：Soniox 在停顿里补的）
		const send = stripInlineBackchannel(en);
		const spec = this.#takeSpec(send);
		return new Promise<void>((resolve) => {
			this.#q.push({
				seg,
				en: send,
				context: this.#finals.slice(),
				tSealed,
				attempt: 0,
				...(spec ? { spec } : {}),
				...(send !== en ? { origEn: en } : {})
			});
			this.#done.set(seg, resolve);
			this.#pulse();
			void this.#pump();
		});
	}

	#done = new Map<number, () => void>();

	/**
	 * 候选句（核心快照的 `cand`）：只在定稿线空闲时发 —— 队列空、没有在途，这样封口时的前文窗口
	 * 和现在一样，请求体逐字相同，接过来用不会和不投机的结果有差别。
	 */
	speculate(en: string): void {
		const key = specKey(en);
		if (this.#spec?.key === key) return;
		this.#dropSpec();
		if (this.#closed || !key || this.#q.length || this.#finalJobs.size) return;
		// 附和词 / 缓存命中的句子封口时本来就不发请求
		if (fillerZh(en) !== null || this.#repeat.get(en) !== null) return;
		const context = this.#finals.slice();
		const ctl = new AbortController();
		const spec: Spec = { key, ctx: context.join('\n'), t0: this.#now(), ctl, buf: [], sink: null, result: Promise.resolve('') };
		spec.result = (async () => {
			const prompt = await this.#deps.prompt.final(en, context, this.#deps.cfg);
			const { url, headers } = this.#deps.endpoint();
			return this.#chat({
				url,
				headers,
				prompt,
				maxTokens: finalMaxTokens(en),
				signal: ctl.signal,
				onDelta: (d) => (spec.sink ? spec.sink(d) : spec.buf.push(d))
			});
		})();
		spec.result.catch(() => {}); // 没人接手就被取消：不算未处理的拒绝
		this.#spec = spec;
	}

	/** 封口的这句和投机的那句逐字相同、前文也没变 → 交出去；否则取消 */
	#takeSpec(en: string): Spec | null {
		const s = this.#spec;
		if (!s) return null;
		if (s.key === specKey(en) && s.ctx === this.#finals.join('\n')) {
			this.#spec = null;
			return s;
		}
		this.#dropSpec();
		return null;
	}

	#dropSpec(): void {
		const s = this.#spec;
		if (!s) return;
		this.#spec = null;
		s.ctl.abort();
		this.#trace({ kind: 'spec', seg: -1, outcome: 'stale', ms: this.#now() - s.t0 });
	}

	/** 某段定稿了：告诉 DraftView（清草稿槽 / 判过期），并取消在途的旧草稿请求。 */
	async noteFinal(seg: number): Promise<void> {
		// 这段定稿了，在途的草稿译文一定过期 —— 先取消，不必等 Python 回话
		if (this.#draft && this.#draft.seg <= seg) this.#cancelDraft();
		let drop = true;
		try {
			drop = await this.#deps.prompt.draftFinal(seg);
		} catch {
			/* 判据坏了不挡字幕：退回「定稿就清草稿槽」的保守做法 */
		}
		if (drop && this.#draftZh) {
			this.#draftZh = '';
			this.#deps.onDraft({ zh: '' });
		}
	}

	/**
	 * 一份英文草稿到了。要不要发、旧请求作不作废全在 `DraftView`（Pyodide 那份）。
	 * 同一段内文本没变、或这段已定稿，都不会发请求。
	 */
	draft(seg: number, en: string): void {
		if (this.#closed) return;
		if (!en.trim()) return;
		void this.#submitDraft(seg, en);
	}

	async #submitDraft(seg: number, en: string): Promise<void> {
		// 同一段同文本重复到达（每拍都可能有）不发第二遍；段号倒退的（晚到的旧草稿）直接丢
		if (seg < this.#lastDraftSeg) return;
		if (seg === this.#lastDraftSeg && en === this.#lastDraftEn) return;
		this.#lastDraftSeg = seg;
		this.#lastDraftEn = en;
		let b;
		try {
			b = await this.#deps.prompt.draftBegin(seg, en);
		} catch {
			return;
		}
		if (this.#closed) return;
		if (b.clear && this.#draftZh) {
			this.#draftZh = '';
			this.#deps.onDraft({ zh: '' });
		}
		// 只译最新一条：在途的旧请求一律取消
		this.#cancelDraft();
		// ⭐ 偏置重译：此刻屏上的草稿中文就是本句上一版 —— clear 为真时上面已经清空（新句不带），
		//    所以这里非空 = 判据说过「同一句接着长」；上一版没译出来也是空串，同样不带。
		const job: DraftJob = { seq: b.seq, seg, gen: b.gen, en, ctl: new AbortController(), prevZh: this.#draftZh };
		this.#draft = job;
		void this.#runDraft(job);
	}

	/** 下课：不再接新活，在途的草稿丢掉（已发出去的定稿跑完，最多 `maxPar` 句）。 */
	close(): void {
		this.#closed = true;
		this.#cancelDraft();
		this.#dropSpec();
		for (const wake of [...this.#sleepers]) wake();
		// 还在队列里没发出去的：直接收工，不给调用方留永不 resolve 的 Promise
		for (const job of this.#q.splice(0)) {
			job.spec?.ctl.abort();
			this.#resolve(job.seg);
		}
		this.#pulse(); // 卡在「等一个腾位」的循环也醒一下，好看见队列已空
	}

	/** 本句处理完（成功 / 放弃 / 关课丢弃）：叫醒 `final()` 的调用方。 */
	#resolve(seg: number): void {
		const done = this.#done.get(seg);
		this.#done.delete(seg);
		done?.();
	}

	#sleep(ms: number): Promise<void> {
		if (this.#deps.sleep) return this.#deps.sleep(ms);
		return new Promise<void>((resolve) => {
			const wake = (): void => {
				clearTimeout(timer);
				this.#sleepers.delete(wake);
				resolve();
			};
			const timer = setTimeout(wake, ms);
			this.#sleepers.add(wake);
		});
	}

	#cancelDraft(): void {
		const job = this.#draft;
		if (!job) return;
		this.#draft = null;
		job.ctl.abort();
	}

	async #runDraft(job: DraftJob): Promise<void> {
		const ctx = this.#finals.slice(-1);
		let prompt: { system: string; user: string };
		const t0 = this.#now();
		let first: number | null = null;
		const done = (outcome: TraceEvent['outcome'], e?: unknown) =>
			this.#trace({
				kind: 'draft',
				seg: job.seg,
				outcome,
				first_ms: first === null ? null : first - t0,
				ms: this.#now() - t0,
				...(e !== undefined ? errOf(e) : {})
			});
		try {
			prompt = await this.#deps.prompt.draft(job.en, ctx, this.#deps.cfg, job.prevZh);
		} catch (e) {
			done('prompt', e);
			return; // 拼请求失败不值得打扰用户：草稿是锦上添花
		}
		const { url, headers } = this.#deps.endpoint();
		let text = '';
		try {
			text = await this.#chat({
				url,
				headers,
				prompt,
				maxTokens: MAX_TOKENS.draft,
				signal: job.ctl.signal,
				onDelta: () => {
					if (first === null) first = this.#now();
				}
			});
		} catch (e) {
			done((e as ChatError)?.aborted === true ? 'aborted' : 'error', e);
			return; // 草稿失败不重试（下一份草稿马上就会来），也不上屏错误
		}
		if (this.#draft !== job || !text.trim()) {
			done(text.trim() ? 'stale' : 'empty');
			return;
		}
		// 过期判据：段已定稿 / 已有更新的草稿 / 更新的译文已显示 → 丢
		try {
			if ((await this.#deps.prompt.draftAccept(job.seq, job.seg, job.gen)) !== true) {
				done('stale');
				return;
			}
		} catch (e) {
			done('prompt', e);
			return;
		}
		// OCR B：draftAccept 是一次 Worker 往返，期间可能已换成更新的草稿 → 这份过期，别上屏、也别把新 job 抹掉
		if (this.#draft !== job) {
			done('stale');
			return;
		}
		done('ok');
		this.#draft = null;
		this.#draftZh = text.trim();
		this.#deps.onDraft({ zh: this.#draftZh });
	}

	/** 让等位的 pump 重新算一次（新句到达 / 关课都算「情况变了」）。 */
	#pulse(): void {
		const g = this.#gate;
		this.#gate = null;
		g?.open();
	}

	#waitForSignal(): Promise<void> {
		if (!this.#gate) {
			let open!: () => void;
			const p = new Promise<void>((r) => (open = r));
			this.#gate = { p, open };
		}
		return this.#gate.p;
	}

	/**
	 * 现在的在途上限：正常 1；队首等满 `waitMs` 或队列攒到 `queueLen` → `maxPar`。
	 * 只在 pump 里每个 job 出队前读，所以积压一消化就自动收回 1 个。
	 */
	#limit(): number {
		if (this.#finalJobs.size >= this.#par.maxPar) return this.#finalJobs.size; // 到顶：等一个腾位
		const head = this.#q[0];
		const pressed =
			this.#q.length >= this.#par.queueLen ||
			(head !== undefined && this.#now() - head.tSealed >= this.#par.waitMs);
		return pressed ? this.#par.maxPar : 1;
	}

	/**
	 * 单循环调度（`#pumping` 保证只有一个）：在途不到上限就放出去，到上限就等最先进的那个回来。
	 * 前文窗口在 `final()` 入队时已取快照，所以并发不会串；队列空循环就退，下次 `final()` 再起。
	 */
	async #pump(): Promise<void> {
		if (this.#pumping) return;
		this.#pumping = true;
		try {
			while (this.#q.length) {
				// 到上限就等：有在途的回包，或者有新句到达（队首又等久了 / 队列又长了）
				while (this.#finalJobs.size >= this.#limit()) {
					await Promise.race([...this.#finalJobs.keys(), this.#waitForSignal()]);
				}
				const job = this.#q.shift();
				if (!job) break; // 等的时候 close() 把队列清了

				// 本句「腾位」的凭证：先建好再起跑（不然回调里引用自己会撞 TDZ / 类型检查）
				let settle!: () => void;
				const finished = new Promise<void>((r) => (settle = r));
				void (async () => {
					try {
						await this.#runFinal(job);
					} finally {
						this.#finalJobs.delete(finished); // 先腾位再叫醒，醒来看到的就是腾好的
						settle();
						this.#resolve(job.seg);
					}
				})();
				this.#finalJobs.set(finished, job);
			}
		} finally {
			this.#pumping = false;
		}
	}

	/** 记一条已定稿的修正英文，按段号顺序插入（并发完成会乱序，前文窗口不能跟着乱）。 */
	#recordFinal(seg: number, en: string): void {
		let at = this.#finalSegs.length;
		while (at > 0 && (this.#finalSegs[at - 1] as number) > seg) at -= 1;
		this.#finalSegs.splice(at, 0, seg);
		this.#finals.splice(at, 0, en);
	}

	async #runFinal(job: Queued): Promise<void> {
		const patch = (zh: string, en: string, done: boolean, failed = false): void => {
			this.#deps.onFinal({ seg: job.seg, zh, en: job.origEn ?? en, done, failed });
		};
		let zh = '';
		let enFixed = '';
		/** 软失败次数（上限 MAX_ATTEMPTS 次请求）与已用掉的退避次数（上限 caps.length）分开记 */
		let soft = 0;
		let backoffs = 0;
		const caps = this.#degraded ? DEGRADED_CAPS_MS : BACKOFF_CAPS_MS;
		const rand = this.#deps.random ?? Math.random;
		for (;;) {
			job.attempt += 1;
			if (this.#closed) return;
			// sxzh：第一次发之前等这句 Soniox 中文长完（接投机流的不等 —— 那条请求早发出去了）。算进 wait_ms，不算进 first_ms
			if (job.attempt === 1 && !job.spec) {
				// 调度器自己兜底（OCR 12-10）：判据抛错 → 照常立刻发；Promise 不放行 → 最多等 DRAFT_READY_CAP_MS，
				// 且 close() 能唤醒（#sleep）—— 不让一句挂住后面整条串行队列
				try {
					const ready = this.#deps.draftReady?.(job.seg);
					if (ready) await Promise.race([ready, this.#sleep(DRAFT_READY_CAP_MS)]);
				} catch {
					/* 等草稿只是锦上添花 */
				}
				if (this.#closed) return;
			}
			zh = '';
			enFixed = '';
			const t0 = this.#now();
			let first: number | null = null;
			// 这条请求发出时队列里有几个在途（自己算一个）；串行时不带，trace 保持原样
			const par = this.#finalJobs.size;
			const trace = (outcome: TraceEvent['outcome'], e?: unknown, retryInMs?: number) =>
				this.#trace({
					kind: 'final',
					seg: job.seg,
					attempt: job.attempt,
					outcome,
					wait_ms: job.attempt === 1 ? t0 - job.tSealed : undefined,
					first_ms: first === null ? null : first - t0,
					ms: this.#now() - t0,
					...(e !== undefined ? errOf(e) : {}),
					...(retryInMs !== undefined ? { retry_in_ms: retryInMs } : {}),
				...(par > 1 ? { par } : {}),
				...(spec ? { spec_ms: Math.max(0, job.tSealed - spec.t0) } : {})
				});
			const parser = new TwoLineParser((d) => {
				if (first === null) first = this.#now();
				// 增量只去掉行首空白：`ZH: ` 后面那个空格属于第一个 delta，
				// 留着会让首字位置漂一下；末尾不清（下一块可能接着同一个词）
				zh += d;
				patch(zh.replace(/^\s+/, ''), enFixed || job.en, false);
			});
			const spec = job.spec;
			job.spec = undefined; // 只接第一次；重试走正常请求
			try {
				let text: string;
				if (spec) {
					for (const d of spec.buf.splice(0)) parser.feed(d);
					spec.sink = (d) => parser.feed(d);
					text = await spec.result;
				} else {
					const zhDraft = this.#deps.draftOf?.(job.seg) ?? '';
					// 没草稿时参数个数也和原来一样（老测试按调用参数逐个比）
					const prompt = zhDraft
						? await this.#deps.prompt.final(job.en, job.context, this.#deps.cfg, zhDraft)
						: await this.#deps.prompt.final(job.en, job.context, this.#deps.cfg);
					const { url, headers } = this.#deps.endpoint();
					text = await this.#chat({
						url,
						headers,
						prompt,
						maxTokens: finalMaxTokens(job.en),
						onDelta: (d) => parser.feed(d)
					});
				}
				if (!text.trim() && !zh) throw Object.assign(new Error('空回包'), { aborted: false, outcome: 'empty' });
				const res: TwoLineResult = parser.result(job.en);
				if (looksLikeEcho(res.zh, job.en)) throw Object.assign(new Error('回显'), { aborted: false, outcome: 'echo' });
				this.#recordFinal(job.seg, res.en);
				this.#degraded = false;
				// 译成功的短句存起来：下一句一样就不必再发请求（failed / 空译文不进，别把失败固化下来）
				if (res.zh.trim()) this.#repeat.put(job.en, res.zh);
				patch(res.zh, res.en, true);
				trace('ok');
				return;
			} catch (e) {
				const aborted = (e as ChatError)?.aborted === true;
				const oc = (e as { outcome?: TraceEvent['outcome'] })?.outcome;
				if (aborted) {
					trace('aborted', e);
					patch(zh, enFixed || job.en, true, true);
					return;
				}
				// 决定还试不试、等多久（先决定再打点，retry_in_ms 才能带进这一条）
				let waitMs: number | null = null;
				if (isInfraFailure(e)) {
					if (backoffs < caps.length) {
						const cap = caps[backoffs];
						waitMs = Math.round(cap / 2 + (rand() * cap) / 2);
						backoffs += 1;
					} else {
						this.#degraded = true; // 预算用完：之后的句子别再每句都等满
					}
				} else if ((soft += 1) < MAX_ATTEMPTS) {
					waitMs = 0;
				}
				trace(oc ?? 'error', e, waitMs && waitMs > 0 ? waitMs : undefined);
				if (waitMs === null) break;
				// 还有下一次：把这一段已上屏的中文清掉，避免「垃圾+正文」粘连
				if (zh) patch('', job.en, false);
				if (waitMs > 0) await this.#sleep(waitMs);
			}
		}
		// 预算用完：界面显示英文，中文标失败，后面照常
		this.#recordFinal(job.seg, job.en);
		patch('', job.en, true, true);
	}
}

/** 失败原因（截短；只取 message 与 HTTP 状态，不带请求体） */
function errOf(e: unknown): { err: string; status?: number } {
	const st = (e as { status?: unknown })?.status;
	return {
		err: String((e as Error)?.message ?? e).slice(0, 200),
		...(typeof st === 'number' && st > 0 ? { status: st } : {})
	};
}
