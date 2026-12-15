// LiveSession —— 把采音 / 识别 / 实时核心串成一条真会话，对界面露出与 DemoPlayer 相同的形状。
//
// 对外只有两件事：只读字幕（rows / draftEn / draftZh / playing）与状态（status / level / message），
// 生命周期 start() / end()。任何阶段的失败都变成 status='error' + 可读中文 message，不往界面抛。
//
// 为什么依赖全注入：麦克风、Soniox、Python 核心都在外面造，本模块只决定「谁在什么时候推一拍」——
// 于是同一份代码既能跑真链路，也能在 Node 里拿磁带（tape.ts）端到端跑。
// 时钟不靠 setInterval：推核心的节拍永远挂在音频帧上（PLAN A10），静音判定也数帧不数墙钟。
import type { AsrClient } from '../asr';
import type { AudioFrame, AudioSource } from '../audio';
import type { Core } from '../core';
import type { ViewState } from '../state/viewstate';
import type { Translator } from '../translate';
import { latencyOf, type LatencyReport, type LatencySample } from '../translate';
import { DraftGate } from '../translate/draft-gate';
import type { LocalMt } from '../translate/local-mt';
import { createLoopGuard, type LoopGuard } from '../live/loop-guard';

export type LiveStatus = 'starting' | 'listening' | 'silent' | 'reconnecting' | 'paused' | 'ended' | 'error';

/** 与 `demo/player.svelte.ts` 的 `CapRow` 同形（界面换源一行都不用改） */
export interface CapRow {
	/** 句子序号（从 1 起，与 ViewState 的 `seg` 同一个值） */
	id: number;
	en: string;
	zh: string;
	/** 这句的音频起点（秒） */
	t: number;
	/** 定稿译文还没到：zh 是草稿译文占位（或空），界面按草稿样式显示，且不拿英文顶替中文那行 */
	pending?: boolean;
	/** 说话人字母（主讲不标 → 没有）；同 demo 那份 */
	spk?: string;
	/** 中文是浏览器本机机翻（云端翻译这句放弃了才有）：界面标「机翻」 */
	mt?: boolean;
}

/** 一份译文的一次变化（`Translator` 的回调；本模块只负责落进行和打点）。 */
export interface TranslationEvent {
	seg: number;
	zh: string;
	en: string;
	done: boolean;
	failed: boolean;
}

/** 6 s 没有声音 → 提示检查麦克风（PLAN M1 / E1）。帧长 100 ms，所以数 60 帧。 */
export const SILENCE_FRAMES = 60;
/** 「有声」的电平下限：与桌面 vad 的 `min_rms` 同口径，不做 dB 换算。 */
export const LOUD_LEVEL = 0.008;
/** 草稿桥换手点：定稿中文长到占位（封口时的草稿译文）的这个比例就换上（桌面 caption_flow.BRIDGE_RATIO） */
export const BRIDGE_RATIO = 0.6;
/**
 * 本机机翻兜底在界面上的状态（见 `LiveSession.mtState`）：off = 用户点了「不用」（不再试）；
 * failed = 点了「用」却没装上（界面要明说，不许静默消失，OCR 12-10）
 */
export type MtUi = '' | 'offer' | 'downloading' | 'on' | 'off' | 'failed';
/** 本机机翻刚启用时往回补几句（更早的已经滚出屏幕，补了没人看） */
/** sxzh：封口后最多等这么久让 Soniox 中文的尾巴到（实测最慢 238 ms，见 `#phWait`）；不长也不再等 */
export const PH_SETTLE_MS = 300;
export const MT_BACKFILL = 20;

export interface LiveDeps {
	audio: AudioSource;
	core: Core;
	/** 领临时 key（single_use）。原样交给 `asr` 工厂，本模块不认发 key 的地址 */
	getKey: () => Promise<string>;
	/**
	 * 识别连接：给现成的 `AsrClient`，或给一个工厂。
	 *
	 * 工厂存在的理由：Soniox 客户端**构造即开始连**，而本模块只想在 `start()` 里连，
	 * 所以把「什么时候造」交给这里，key 原样递进去（`createSonioxClient({ getKey, url })`）。
	 */
	asr: AsrClient | ((getKey: () => Promise<string>) => AsrClient);
	/**
	 * 造翻译器（`lib/translate` 的 `Translator`）。不给 = 不翻译（只出英文，M1 的行为）。
	 *
	 * 是个工厂而不是实例：译文回到哪一行、延迟往哪记都是本模块的事，所以 hooks 由这里给；
	 * 而 `prompt`（Pyodide）/ `endpoint`（通行码）由调用方注入 —— 本模块不认网络也不认 Python。
	 */
	makeTranslator?: (hooks: TranslationHooks) => Translator;
	/**
	 * 复读环自愈：识别流被主动重开时调一次（遥测 `asr_loop_reset` 挂这里）。
	 * 可选 —— 磁带 / 测试不传就是没人在意。
	 */
	onLoopReset?: () => void;
	/**
	 * 一句刚封口（页内句号，还没译）。接回续号靠它（`live/resume.noteSealed`）：落盘要等译完，只看落盘会重用号。
	 * 可选 —— 磁带 / 测试不传就是不记。
	 */
	onSealed?: (seg: number) => void;
	/**
	 * 实验（2026-12-09）：中文草稿用 Soniox 自带翻译（核心快照的 `draftZh` / 每句 `zhDraft`），
	 * 不再发 DeepSeek 草稿请求；定稿仍是 DeepSeek 整句替换（顺手修听错的词和术语）。
	 */
	sonioxZh?: boolean;
	/**
	 * 本机机翻兜底（`lib/translate/local-mt`，浏览器 Translator API）：云端翻译某句放弃了（`failed` 且没中文）
	 * 才用它补一行灰字「机翻」。不给 = 照旧显示英文。
	 */
	localMt?: LocalMt;
	/** 兜底补上一句时调一次（遥测挂这里；不带正文） */
	onMt?: (ev: { reason: 'failed' | 'backfill'; src: 'browser' | 'soniox' }) => void;
}

/** 翻译器往回推的两个出口（`Translator` 的构造依赖就是这两条）。 */
export interface TranslationHooks {
	onFinal: (ev: TranslationEvent) => void;
	onDraft: (ev: { zh: string }) => void;
	/** 定稿请求要带的这句 Soniox 中文草稿（sxzh 模式 = 屏上的占位；关着 = 空串）。交给 `Translator` 的 `draftOf` */
	draftOf: (seg: number) => string;
	/** 定稿请求发之前要不要等这句 Soniox 中文长完（sxzh 且封口时有草稿 → Promise；否则 null）。交给 `Translator` 的 `draftReady` */
	draftReady: (seg: number) => Promise<void> | null;
}

interface Waiter {
	rev: number;
	done: () => void;
}

export class LiveSession {
	rows = $state.raw<CapRow[]>([]);
	draftEn = $state.raw('');
	draftZh = $state.raw('');
	playing = $state(false);
	status = $state.raw<LiveStatus>('starting');
	/** 开课卡在哪一步（只在 status='starting' 时有意义）：界面据此说「正在下载识别核心」而不是笼统的「正在连接」 */
	step = $state.raw<'core' | 'asr' | 'mic' | ''>('core');
	/** 麦克风电平 0..1（每帧更新，给界面画电平条 / 静音提示） */
	level = $state.raw(0);
	/** 上课页电平条用的分段电平（音源没有就 null，电平条退回只用 level） */
	levels = $state.raw<readonly number[] | null>(null);
	/**
	 * 本机机翻兜底的状态（界面据此出按钮）：'' = 没用到；offer = 云端译失败了、本机语言包还没下，
	 * 等用户点「用本机机翻」（下载必须由点击触发）；downloading = 点了在下；on = 在用；off = 用不了。
	 */
	mtState = $state.raw<MtUi>('');
	/** 同一份状态的普通字段（逻辑只读这份；$state 那份只给界面） */
	#mt: MtUi = '';
	#setMt(v: MtUi): void {
		this.#mt = v;
		this.mtState = v;
	}
	/** 出错 / 提示的中文说明（U6：失败不许静默） */
	message = $state.raw('');
	/** 用户点了暂停（界面据此换「继续」按钮；逻辑读 `#paused`） */
	paused = $state.raw(false);
	#paused = false;
	#resuming = false;
	#seqBase = 0;
	/** 麦克风起来过（开课走完）：没开成的课不能暂停。普通字段 —— 逻辑别读 $state 那份 */
	#running = false;
	#lastSeq = 0;
	/** 正在暂停（收口中）：续上要等它做完，免得新流和旧流的尾巴交错 */
	#pausing: Promise<void> | null = null;

	#deps: LiveDeps;
	#asr: AsrClient | null = null;
	#started = false;
	#ended = false;
	#ending: Promise<void> | null = null;
	#rev = 0;
	#silentFrames = 0;
	#waiters: Waiter[] = [];
	#tr: Translator | null = null;
	/** 每句的译文与打点（`latency()` 的唯一来源；界面不读）。 */
	#trRows = new Map<
		number,
		{
			zh: string;
			en: string;
			state: 'none' | 'draft' | 'final' | 'failed';
			/** 封口那一刻的草稿译文 */
			ph: string;
			/** 说话人字母（主讲 → 空串） */
			spk: string;
			/** zh 来自本机机翻 */
			mt?: boolean;
		}
	>();
	#samples = new Map<number, LatencySample & { tAudioEnd: number | null }>();
	/** 每句的音频起点（秒），接 `t_s` 与打点用 */
	#sealedAt = new Map<number, number>();
	/** 最后一次看到草稿变化的墙钟（毫秒）：段尾 → 封口那段耗时的起点 */
	/** 每句草稿最后一次变化的时刻（毫秒）：段尾 → 封口那段耗时的起点 */
	#draftStartAt = new Map<number, number>();
	/** 草稿送翻节流（桌面 `draft_policy` 的 novel 档）：不然每变一个词就发一次请求 */
	#gate = new DraftGate();
	/** 草稿槽此刻显示的中文（普通字段：封口时要读，别去读 $state 那份） */
	#shownDraftZh = '';
	/** Soniox 中文草稿模式：每句第一次看到 Soniox 中文的墙钟（毫秒），和 DeepSeek 首字比延迟 */
	#sxAt = new Map<number, number>();
	// ⚠️ 单端：网页，待重构时进共用核心（2026-12-10 owen-60：两端都要用时才放进 core-py；桌面没有 Soniox 中文草稿）
	/**
	 * sxzh：封口后等这句 Soniox 中文的尾巴再发定稿（seg → 放行）。依据（lec11 真流 54 句，12-10）：
	 * 46 句封口后**恰好**再来一块译文（16–60 ms，最慢一句 238 ms），8 句没有；没有一句来两块。
	 * 所以「长完」= 封口后这句的占位长过一次；一直没长就等满 `PH_SETTLE_MS` 放行。
	 */
	#phWait = new Map<number, () => void>();
	/** 同一批等待的 Promise，交给翻译器取一次就删 */
	#phPromise = new Map<number, Promise<void>>();
	/** 复读环检测（2026-11-30）：整句附和词扎堆 = Soniox 陷进去了，重开识别流 */
	#guard: LoopGuard = createLoopGuard();

	constructor(deps: LiveDeps) {
		this.#deps = deps;
	}

	/** 起核心 → 连识别 → 起麦克风。失败落到 status='error'，不抛。 */
	async start(): Promise<void> {
		if (this.#started) return;
		this.#started = true;
		const { core, audio, asr, getKey } = this.#deps;

		core.onView((vs) => this.#onView(vs));
		this.step = 'core';
		try {
			await core.ready();
		} catch (e) {
			this.#fail('识别核心没能启动（网页版需要 Chrome / Edge，并允许下载约 13 MB 的 WebAssembly）', e);
			return;
		}
		if (this.#ended) return;

		if (this.#deps.makeTranslator) {
			try {
				this.#tr = this.#deps.makeTranslator({
					onFinal: (ev) => this.#onTranslation(ev),
					onDraft: (ev) => this.#onDraftZh(ev.zh),
					draftOf: (seg) => (this.#deps.sonioxZh ? (this.#trRows.get(seg)?.ph ?? '') : ''),
					draftReady: (seg) => this.#phReady(seg)
				});
			} catch (e) {
				// 翻译起不来不该挡字幕：英文照出，只是没有中文
				const detail = e instanceof Error ? e.message : String(e);
				this.message = `翻译没起来（${detail.slice(0, 120)}）—— 先只显示英文`;
			}
		}

		this.step = 'asr';
		try {
			this.#asr = typeof asr === 'function' ? asr(getKey) : asr;
			this.#asr.onMessage((raw) => {
				core.feed(raw);
				this.#settle();
			});
		} catch (e) {
			this.#fail('连不上实时识别（领取临时通行证失败），请检查网络后重试', e);
			return;
		}

		this.step = 'mic';
		try {
			await audio.start((f) => this.#onFrame(f));
		} catch (e) {
			this.#fail('打不开麦克风：请在地址栏允许使用麦克风，并检查系统里的麦克风权限', e);
			return;
		}
		if (this.#ended) return;
		// 麦已经起来了：playing 由这里置位（不会因为「第一帧还没到」卡在 starting）
		this.step = '';
		this.playing = true;
		this.#running = true;
		this.#silentFrames = 0;
		this.#settle();
	}

	/**
	 * 下课：停麦 → flush（尾句强制定稿）→ 关识别。
	 *
	 * `flush` 那一版快照要等它落地再关连接，否则最后一句可能还在队列里；最多等 2 s 就放弃。
	 * 幂等：重复调只有第一次干活（同一句进两次笔记是不可恢复的错）。
	 */
	async end(): Promise<void> {
		this.#ending ??= this.#runEnd();
		return this.#ending;
	}

	async #runEnd(): Promise<void> {
		this.#paused = false;
		this.paused = false;
		if (this.#ended) return;
		this.#ended = true;
		this.playing = false;
		try {
			this.#deps.audio.stop();
		} catch {
			/* 麦已经没了，不是错 */
		}
		const before = this.#rev;
		try {
			this.#deps.core.flush();
		} catch (e) {
			this.#fail('核心没响应，最后半句可能没存下来', e);
		}
		await this.#awaitRev(before, 2000);
		// 尾句已经排进翻译队列：等它跑完再收（最多 3 s），否则下课那一句永远只有英文
		try {
			await this.#drainTranslation(3000);
		} catch {
			/* 翻译收尾失败不影响下课 */
		}
		for (const go of [...this.#phWait.values()]) go();
		this.#tr?.close();
		try {
			this.#deps.localMt?.dispose(); // 浏览器 Translator 实例别留到下一节课（OCR 12-10）
		} catch {
			/* 已经没了 */
		}
		try {
			this.#asr?.close();
		} catch {
			/* 已经关了 */
		}
		if (this.status !== 'error') this.status = 'ended';
	}

	// ---- 暂停 / 续上（2026-12-11）

	/**
	 * 暂停整条链路：关麦克风（标签页上的麦克风灯灭）→ 识别流收口并结束（Soniox 按流时长计费，挂着也收钱，
	 * 所以是真关，见 `AsrClient.pause`）→ 手上没封口的半句强制定稿（和下课同一条 `flush`）→ 照常翻译。
	 * 帧停了，挂在帧节拍上的东西（autoend、back-ask 的帧计数）自然停。幂等；没开课 / 已下课不做。
	 */
	async pause(): Promise<void> {
		if (this.#ended || this.#paused || !this.#running) return;
		this.#paused = true;
		this.paused = true;
		this.#pausing = this.#runPause();
		try {
			await this.#pausing;
		} finally {
			this.#pausing = null;
		}
	}

	async #runPause(): Promise<void> {
		try {
			this.#deps.audio.stop();
		} catch {
			/* 麦已经没了 */
		}
		this.level = 0;
		this.#settle();
		try {
			await this.#asr?.pause?.();
		} catch {
			/* 收口失败：下面的 flush 兜住手上那半句 */
		}
		if (this.#ended) return;
		const before = this.#rev;
		try {
			this.#deps.core.flush();
		} catch (e) {
			this.#fail('核心没响应，暂停前最后半句可能没存下来', e);
			return;
		}
		await this.#awaitRev(before, 2000);
		this.#settle();
	}

	/**
	 * 续上：先重开麦克风（最容易失败的一步放前面），起来了再新开识别流。时间轴接着暂停前走。
	 * 麦克风打不开：留在暂停态 + 中文提示，识别流没动 —— 用户允许麦克风后再点「继续」就行，不用重开课。
	 */
	async resume(): Promise<void> {
		if (this.#ended || !this.#paused || this.#resuming) return;
		if (this.#pausing) await this.#pausing;
		if (this.#ended || this.status === 'error') return;
		this.#resuming = true;
		try {
			this.#seqBase = this.#lastSeq + 1;
			try {
				// 识别流还是 paused：这几十毫秒的帧 send 会丢掉（不补发），换来失败时什么都不用回滚
				await this.#deps.audio.start((f) => this.#onFrame(f));
			} catch (e) {
				const detail = e instanceof Error ? e.message : String(e);
				this.message = `打不开麦克风：请在地址栏允许使用麦克风，再点「继续」（${detail.slice(0, 200)}）`;
				return;
			}
			if (this.#ended) return;
			this.message = '';
			this.#paused = false;
			this.paused = false;
			this.#asr?.resume?.();
			this.#silentFrames = 0;
			this.#settle();
		} finally {
			this.#resuming = false;
		}
	}

	// ---- 帧节拍

	#onFrame(f: AudioFrame): void {
		this.#asr?.send(f.pcm);
		// 麦克风每次 start 帧序号从 0 数；续上后接着暂停前往后数，核心看到的序号单调
		this.#lastSeq = f.seq + this.#seqBase;
		this.#deps.core.tick(this.#lastSeq);
		this.level = this.#deps.audio.level;
		this.levels = this.#deps.audio.levels ?? null;
		if (this.level >= LOUD_LEVEL) this.#silentFrames = 0;
		else this.#silentFrames += 1;
		this.#settle();
		// ⭐ 2026-11-26：帧节拍对外订阅（autoend 的 tick 就挂这 —— 仓库规矩：逻辑不靠 setInterval 推时钟）。
		// 回调永不抛：订阅方坏了不能拖死帧链路。
		for (const fn of this.#frameCbs) {
			try {
				fn();
			} catch {
				/* 丢一次订阅回调，不是帧的错 */
			}
		}
	}

	#frameCbs = new Set<() => void>();

	/** 订阅「音频帧到了」节拍（每帧一次，麦克风活着就不停 —— 页签隐藏也不受 timer 节流影响）。
	 *  返回取消订阅。不传参：帧数据是 session 内部的，订阅方只该拿节拍，不该拿内容。 */
	onFrame(cb: () => void): () => void {
		this.#frameCbs.add(cb);
		return () => this.#frameCbs.delete(cb);
	}

	/** 由「帧节拍 / 识别消息 / 生命周期」推一次状态；error 与 ended 是终点，不再被覆盖。 */
	#settle(): void {
		if (this.status === 'ended' || this.status === 'error') return;
		if (this.#paused) {
			this.status = 'paused';
			return;
		}
		const conn = this.#asr?.state;
		if (conn === 'failed') {
			this.#fail('实时识别连不上了（自动重连了约 2 分钟都没成功），请检查网络后重新开课');
			return;
		}
		if (conn === 'closed') {
			this.status = 'ended';
			this.playing = false;
			return;
		}
		if (conn === 'reconnecting') {
			this.status = 'reconnecting';
			return;
		}
		// 还没开课 / 识别连接还没开：诚实地说还在起动，不假装在听
		if (!this.playing || conn === 'idle' || conn === 'connecting') {
			this.status = 'starting';
			return;
		}
		if (this.#silentFrames >= SILENCE_FRAMES) {
			this.status = 'silent';
			return;
		}
		this.status = 'listening';
	}

	// ---- 核心快照 → 界面形状

	#onView(vs: ViewState): void {
		this.#rev = vs.rev;
		let draftEn = '';
		let draftSeg = 0;
		for (const r of vs.rows) {
			if (r.kind === 'draft') {
				draftEn = r.en;
				draftSeg = r.seg;
				continue;
			}
			if (!this.#sealedAt.has(r.seg)) {
				if (r.cut) this.#caps.push({ seg: r.seg, cut: r.cut });
				this.#newFinal(r.seg, r.en, r.t_s, r.spk ?? '', r.zhDraft);
			} else if (this.#deps.sonioxZh && r.zhDraft) this.#growPh(r.seg, r.zhDraft.trim());
		}
		if (this.#deps.sonioxZh) {
			const zh = vs.draftZh ?? '';
			if (zh && !this.#sxAt.has(draftSegOf(vs))) this.#sxAt.set(draftSegOf(vs), Date.now());
			if (zh !== this.#shownDraftZh) this.#onDraftZh(zh);
		}
		// 投机定稿翻译：句末标点刚出现就先发（必须在上面的封口之后 —— 同一拍封了上一句、又出了下一句候选）
		// ⚠️ 单端：网页，待重构时进共用核心（2026-12-10 owen-60：两端都要用时才放进 core-py；桌面没有 Soniox 中文草稿）
		// sxzh 不投机：投机请求发在封口前，带不上这句的 Soniox 中文（接过来就绕过了定稿带草稿）；
		// 而且 lec11 那盘 sxzh 真流 1417 个快照里一个 cand 都没有（开翻译后句末标点到时已是 final、当拍就封口）
		if (vs.cand && !this.#deps.sonioxZh) this.#tr?.speculate(vs.cand);
		if (draftEn !== this.draftEn) {
			this.draftEn = draftEn;
			if (!this.#deps.sonioxZh && draftEn.trim() !== '' && this.#gate.admit(draftSeg, draftEn, Date.now() / 1000)) {
				this.#draftStartAt.set(draftSeg, Date.now());
				void this.#tr?.draft(draftSeg, draftEn);
			}
		}
		this.#render();
		if (vs.status.notice) this.message = vs.status.notice;
		this.#release();
	}

	/** 一句刚封口：记打点、排进翻译队列（串行，一句接一句）。 */
	#newFinal(seg: number, en: string, t_s: number, spk = '', zhDraft?: string): void {
		this.#sealedAt.set(seg, t_s);
		this.#deps.onSealed?.(seg);
		// 封口时把正在看的草稿译文接过来当占位：中文那行不消失、不先变英文再重打（2026-11-20 实测每句都闪）。
		// 草稿槽同时清空，免得同一句中文上下各一份。
		// Soniox 中文草稿模式：核心已经把属于这句的译文块交过来了（草稿槽里剩下的是下一句的，别清）。
		const sx = this.#deps.sonioxZh;
		const ph = (sx ? (zhDraft ?? '') : this.#shownDraftZh).trim();
		if (sx && ph && !this.#sxAt.has(seg)) this.#sxAt.set(seg, Date.now());
		this.#trRows.set(seg, { zh: '', en, state: 'none', ph, spk });
		if (ph && !sx) this.#onDraftZh('');
		if (sx && ph) this.#armPhWait(seg);
		this.#samples.set(seg, {
			// 段尾 → 封口：最后一次看到这句还是草稿的时刻（桌面 `seg_to_zh` 的拆分口径）
			tAudioEnd: this.#draftStartAt.get(seg) ?? null,
			tSealed: Date.now(),
			tZhFirst: null
		});
		const tr = this.#tr;
		// 下一句要是有中文就先排队；没翻译器（只出英文）也得接着查复读环
		if (tr) void tr.final(seg, en).then(() => tr.noteFinal(seg));
		this.#checkLoop(en);
	}

	/**
	 * 复读环自愈（2026-11-30）：一句定稿进来就喂给检测器；判它扎堆就重开识别流。
	 *
	 * 为什么重开有效：Soniox 生成式解码器会陷入自我强化的复读（同一条流里越来越多单独一句
	 * "Yeah."），只有新 key + 新流把解码器状态清零。已吐出来的定稿撤不回，只救之后。
	 * 新流 token 时间从 0 起：偏移由 soniox.ts 平移回本课时间轴（`streamOffsetMs`），这里不用管；
	 * 代价是重开那一刻还没定稿的半句会丢（新流的 non-final 快照整批替换掉它）。
	 */
	/**
	 * 换一条识别流（上课中途切说话人分离用：config 只在开流时发，改了要新流才生效）。
	 * 与复读环自愈同一条路（`asr.restart()`）；没这能力的客户端 / 已下课 → false。
	 */
	restartAsr(): boolean {
		const asr = this.#asr;
		if (this.#ended || !asr?.restart) return false;
		try {
			asr.restart();
			return true;
		} catch {
			return false;
		}
	}

	#checkLoop(en: string): void {
		if (!this.#guard.final(en)) return;
		if (this.#ended) return;
		const asr = this.#asr;
		if (!asr?.restart) return; // 没有这个能力的客户端（磁带）就只告警不重开
		try {
			asr.restart();
		} catch {
			/* 重开失败：客户端自己会退避重连，不把上课拖垮 */
		}
		this.#deps.onLoopReset?.();
	}

	/**
	 * 上一次渲染出的行对象（seg → CapRow）。内容没变的行**沿用同一个对象**：
	 * Svelte 的 keyed each 看到同一引用就整行跳过。2026-12-02：以前每来一个译文分片都给全部行造新对象，
	 * 3000 行时（12-01 复读环那节）每次刷新都把整列过一遍 —— 量具 4× 降频下 20 s 里卡 19 s；沿用后 1.2 s。
	 */
	#rowCache = new Map<number, CapRow>();

	/** 按 `#trRows` 重建界面形状（`rows` 是 `$state.raw`，必须整份换掉；没变的行沿用旧对象）。 */
	#render(): void {
		const out: CapRow[] = [];
		const next = new Map<number, CapRow>();
		for (const [seg, r] of [...this.#trRows].sort((a, b) => a[0] - b[0])) {
			const settled = r.state === 'final' || r.state === 'failed';
			// 定稿译文逐字流进来时，长到占位的 BRIDGE_RATIO 之前继续显示占位：整句只换一次，不从一两个字重新长。
			// 比例同桌面 `caption_flow.BRIDGE_RATIO`：原来要追满占位长度，定稿比草稿短时旧草稿一直挂到译完（Owen：译文滞留）
			const zh = settled || r.zh.length >= BRIDGE_RATIO * r.ph.length ? r.zh : r.ph;
			const t = this.#sealedAt.get(seg) ?? 0;
			const prev = this.#rowCache.get(seg);
			const row: CapRow =
				prev && prev.en === r.en && prev.zh === zh && prev.t === t && prev.pending === !settled && (prev.spk ?? '') === (r.spk ?? '') && !!prev.mt === !!r.mt
					? prev
					: { id: seg, en: r.en, zh, t, pending: !settled, ...(r.spk ? { spk: r.spk } : {}), ...(r.mt ? { mt: true } : {}) };
			out.push(row);
			next.set(seg, row);
		}
		this.#rowCache = next;
		this.rows = out;
	}

	/** `Translator` 的定稿回调：中文逐字上屏，首字落时刻（延迟量具的唯一来源）。 */
	#onTranslation(ev: TranslationEvent): void {
		const row = this.#trRows.get(ev.seg);
		if (!row) return;
		const sample = this.#samples.get(ev.seg);
		if (ev.zh) {
			row.zh = ev.zh;
			if (sample && sample.tZhFirst === null) sample.tZhFirst = Date.now();
		}
		if (ev.en) row.en = ev.en;
		row.state = ev.failed ? 'failed' : ev.done ? 'final' : 'draft';
		this.#render();
		if (ev.failed && !row.zh) void this.#fillMt(ev.seg, 'failed');
	}

	/** 云端放弃了的那句：本机机翻补一行。语言包还没下 → 只把状态置 offer，等用户点按钮（`enableMt`）。 */
	async #fillMt(seg: number, reason: 'failed' | 'backfill'): Promise<void> {
		const row = this.#trRows.get(seg);
		if (!row) return;
		// Soniox 中文草稿模式下这句本来就有一份机器译文（占位）：直接用它，比浏览器本机模型准
		if (this.#deps.sonioxZh && row.ph) {
			row.zh = row.ph;
			row.mt = true;
			this.#render();
			this.#emitMt(reason, 'soniox');
			return;
		}
		const mt = this.#deps.localMt;
		if (!mt || this.#mt === 'off' || this.#mt === 'failed') return;
		const zh = await mt.translate(row.en);
		// 等的这会儿这句可能被别的结果填上了（重试成功 / 课已结束）：只补仍然空着的失败句
		if (!zh) {
			if (this.#mt === '' && (await mt.probe()) === 'downloadable' && this.#mt === '') this.#setMt('offer');
			return;
		}
		if (row.state !== 'failed' || row.zh) return;
		row.zh = zh;
		row.mt = true;
		if (this.#mt !== 'on') this.#setMt('on');
		this.#render();
		this.#emitMt(reason, 'browser');
	}

	#emitMt(reason: 'failed' | 'backfill', src: 'browser' | 'soniox'): void {
		try {
			this.#deps.onMt?.({ reason, src });
		} catch {
			/* 遥测出错不影响字幕 */
		}
	}

	/** 用户点了「用本机机翻」：必须在点击处理函数里**同步**调起（下载语言包要用户激活）。成功后补最近没译出的句子。 */
	enableMt(): Promise<boolean> {
		const mt = this.#deps.localMt;
		if (!mt) return Promise.resolve(false);
		this.#setMt('downloading');
		return mt.enable().then((ok) => {
			if (this.#mt === 'off') return ok; // 下载途中点了「先看英文」：尊重那次选择
			this.#setMt(ok ? 'on' : 'failed');
			if (ok) {
				const todo = [...this.#trRows].filter(([, r]) => r.state === 'failed' && !r.zh).map(([seg]) => seg);
				for (const seg of todo.slice(-MT_BACKFILL)) void this.#fillMt(seg, 'backfill');
			}
			return ok;
		});
	}

	/** 用户点了「不用」/「先看英文」：这节课不再尝试本机机翻（不然每句失败还会去问一遍浏览器） */
	declineMt(): void {
		this.#setMt('off');
	}

	/** Soniox 中文草稿模式：句号后晚到的那块译文补进已封口那句的占位（定稿译文还没回来时才看得见） */
	#growPh(seg: number, zh: string): void {
		const r = this.#trRows.get(seg);
		if (!r || r.ph === zh) return;
		r.ph = zh;
		if (!this.#sxAt.has(seg)) this.#sxAt.set(seg, Date.now());
		this.#phWait.get(seg)?.();
		this.#render();
	}

	/** 封口时有草稿才等；没草稿不等（照 owen-60 定的规矩）。到点 / 长过一次 / 下课 都放行，放行只一次。 */
	#armPhWait(seg: number): void {
		let release!: () => void;
		const p = new Promise<void>((r) => (release = r));
		const timer = setTimeout(() => go(), PH_SETTLE_MS);
		const go = () => {
			clearTimeout(timer);
			this.#phWait.delete(seg);
			// 已放行的不必再等：附和词 / 缓存命中的句子根本不发请求，不删就一直留着（OCR 12-10）
			this.#phPromise.delete(seg);
			release();
		};
		this.#phWait.set(seg, go);
		this.#phPromise.set(seg, p);
	}

	#phReady(seg: number): Promise<void> | null {
		const p = this.#phPromise.get(seg);
		if (!p) return null;
		this.#phPromise.delete(seg);
		return p;
	}

	#onDraftZh(zh: string): void {
		this.#shownDraftZh = zh;
		this.draftZh = zh;
	}

	/** 等翻译队列排空（下课收尾用）。到点就放弃 —— 不许把下课卡住。 */
	async #drainTranslation(ms: number): Promise<void> {
		if (!this.#tr) return;
		const deadline = Date.now() + ms;
		while (Date.now() < deadline) {
			if (this.#tr.context.length >= this.#trRows.size) return;
			await new Promise<void>((r) => setTimeout(r, 50));
		}
	}

	/**
	 * 延迟汇总：说完 → 中文首字（毫秒）。没数据时各项为 null，不返回 0 冒充达标。
	 *
	 * ⚠️ 「说完」这里只能取**这段草稿最后一次变化**的时刻（`ViewState` 只有 `t_s` = 段起点，
	 * 没有段尾），所以封口那一段会量得偏短。要权威数字用 `scripts/measure-latency.ts`
	 * （它拿得到 `Snapshot.sealed[].end`）。
	 */
	/** 本课按词数硬切的句子（标点崩塌兜底，`rt.py` `_seal_cap`）。遥测下课总账用，界面不读。 */
	#caps: { seg: number; cut: 'gate' | 'hard' }[] = [];

	/** 硬切计数：gate = 通篇没标点（真·标点崩塌）/ hard = 有逗号没句号；`segs` 前 20 句的句号，回头查原文用。 */
	caps(): { gate: number; hard: number; segs: number[] } {
		const n = (k: 'gate' | 'hard') => this.#caps.filter((c) => c.cut === k).length;
		return { gate: n('gate'), hard: n('hard'), segs: this.#caps.slice(0, 20).map((c) => c.seg) };
	}

	latency(): LatencyReport {
		return latencyOf([...this.#samples.values()]);
	}

	/** 一句的延迟拆分（毫秒；遥测逐句打点用，对齐桌面 `.live.jsonl`）。没这句 / 没译出的字段为 null。 */
	sampleOf(seg: number): { seal_ms: number | null; zh_ms: number | null; total_ms: number | null; sx_ms?: number } | null {
		const s = this.#samples.get(seg);
		if (!s) return null;
		const zh = s.tZhFirst === null ? null : s.tZhFirst - s.tSealed;
		const seal = s.tAudioEnd === null || s.tAudioEnd === undefined ? null : s.tSealed - s.tAudioEnd;
		// Soniox 中文第一次出现 → 封口（负数 = 封口前就有中文了）
		const sx = this.#sxAt.get(seg);
		return { seal_ms: seal, zh_ms: zh, total_ms: zh === null ? null : zh + (seal ?? 0), ...(sx !== undefined ? { sx_ms: sx - s.tSealed } : {}) };
	}

	#awaitRev(before: number, ms: number): Promise<void> {
		if (this.#rev > before) return Promise.resolve();
		return new Promise<void>((resolve) => {
			const waiter: Waiter = { rev: before, done: () => resolve() };
			const timer = setTimeout(() => {
				this.#waiters = this.#waiters.filter((w) => w !== waiter);
				resolve();
			}, ms);
			waiter.done = () => {
				clearTimeout(timer);
				resolve();
			};
			this.#waiters.push(waiter);
		});
	}

	#release(): void {
		if (this.#waiters.length === 0) return;
		const left: Waiter[] = [];
		for (const w of this.#waiters) {
			if (this.#rev > w.rev) w.done();
			else left.push(w);
		}
		this.#waiters = left;
	}

	/** 一处收尾：状态、提示、资源都收干净（失败也要把麦关掉，不然权限灯一直亮）。 */
	#fail(text: string, e?: unknown): void {
		// 出错是终点：界面别再按「已暂停」画（按钮、电平条都看 paused）
		this.#paused = false;
		this.paused = false;
		const detail = e instanceof Error ? e.message : e === undefined ? '' : String(e);
		this.message = detail ? `${text}（${detail.slice(0, 200)}）` : text;
		// ⭐ 2026-11-26：错误态先关 ASR。不关的话连接挂着，唯一保活是 setInterval 驱动的
		// ping，页面切后台被节流后赶不上 Soniox 20 s idle → 21 s 循环断连烧 key
		// （11-26 实测：mic 失败 + 后台 3 分钟领了 9 把 single-use key）。
		// close() 幂等（closed guard）；end() 路径再调一次也无害。
		try {
			this.#asr?.close();
		} catch {
			/* 已经关了 */
		}
		this.status = 'error';
		this.playing = false;
		try {
			this.#deps.audio.stop();
		} catch {
			/* 本来就没起来 */
		}
	}
}

/** 快照里草稿行的段号（没有草稿行 = 下一句的段号） */
function draftSegOf(vs: ViewState): number {
	const d = vs.rows.find((r) => r.kind === 'draft');
	return d ? d.seg : vs.rows.length + 1;
}
