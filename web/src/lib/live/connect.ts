// lib/live/connect.ts —— 上课页用的「真链路」装配：麦克风 + Soniox + Pyodide 核心 + 翻译 + 本机落盘。
//
// LiveSession 本身全靠注入（便于磁带测试）；这里是唯一把真实现塞进去的地方，界面只调 `connectLive()`。
// 为什么开课前先领一次 key：Soniox 的 WebSocket 地址（ws_url）跟 key 一起回来，按区域不同，
// 客户端构造时就要地址；这一把 key 顺手给第一次连接用（single_use，60 s 内有效），重连再现领。
import { apiBase, api, getSonioxKey, headers, type SonioxKey } from '../api';
import { createSonioxClient } from '../asr/soniox';
import { createMicSource } from '../audio/mic';
import type { AudioSource } from '../audio';
import { createCore } from '../core';
import { LiveSession } from '../session';
import { createLocalMt } from '../translate/local-mt';
import { openStore, type LineStore } from '../store';
import { newLocalSessionId } from '../store/session-id';
import { Translator, createPrompt } from '../translate';
import { appendTerms, mergeForContext, termsForClass } from '../terms/cloud';
import { attachSync, type SyncView } from './sync';
import { takeWarm } from './warm';
import { probeSummary, regionChoice } from './region-probe';
import { startClassTelemetry } from './class-telemetry';
import { marksOf, saveSessionTerms, sessionTermsOf, termsText } from '../env';
import { personalTerms } from '../terms/personal';
import { UNNAMED_COURSE } from '../course/naming';
import { BEAT_MS, clearActive, pickResume, tryTakeClassLock, writeActive, holdClassLock, noteSealed, resumeSeqBase, type LockApi } from './resume';

/** 一节课是怎么结束的（遥测用）：user=点了下课 · back-*=离开回来那个弹窗 · auto-*=autoend 判据 ·
 *  leave=离开上课页（刷新 / 关页 / 跳走） */
export type EndReason =
	| 'user'
	| 'back-answer'
	| 'back-timeout'
	| 'auto-quiet'
	| 'auto-hidden'
	| 'auto-no-speech'
	| 'leave'
	| 'unknown';

export interface LiveHandle {
	session: LiveSession;
	/** 本机落盘（打不开 IndexedDB 时是内存兜底，`persistent=false`） */
	store: LineStore | null;
	session_id: string;
	/** 刷新 / 重开浏览器后接回了上一节没下课的课（字幕从接回那刻起；之前的在课后页） */
	readonly resumed: boolean;
	/** 接回时上一段已有的最大句号；本页新句的服务端序号 = 页内句号 + seq_base（新开的课恒为 0） */
	readonly seq_base: number;
	/** 接回时这节课已经上了多少秒（开课到这页打开；新开的课恒为 0）—— 下课弹窗按整节课时长定默认要不要笔记 */
	readonly t_base: number;
	/** 麦克风（上课页的「换麦克风」用 `switchDevice`；拔掉时 `onDeviceLost`） */
	readonly audio: AudioSource;
	/** 同步到 Worker 的现状（只读快照，界面画小字用；存不了本机就是 `null`） */
	readonly sync: SyncView | null;
	/** 下课：收尾会话 → 推完最后几句 → 记下课时间 / 报下课 → 释放 Python。幂等（只认第一次的 reason）。
	 *  `reason` 进 class_report / class_end 遥测：谁收的这节课（2026-11-30 前看不出来，只能靠时间对） */
	end(reason?: EndReason): Promise<void>;
	/**
	 * 今天的网页额度大约在哪一刻（墙钟毫秒）用完；`null` = 不限 / Worker 没给。
	 * 每领一次 key 按 `web_rt_left_s` 刷新（2026-11-30 前没读它：额度提示是死代码）。
	 */
	readonly quotaEndsAt: number | null;
	/** 说话人分离现在开没开（开课时按 `connectLive` 的 `diarize`，默认关） */
	readonly diarize: boolean;
	/** 上课中途切说话人分离：换一条识别流（约 1 秒，那一刻没说完的半句会丢）。返回是否真的切了 */
	setDiarize(on: boolean): boolean;
	/**
	 * 上课中途加术语（课上传课件挑出来的）：翻译下一句就用上；识别（Soniox context）要等下一条流
	 * （断线续接 / 切说话人分离）才带上 —— 不为加词重开识别流（Owen 12-10 按推荐定）。
	 * 去重（不分大小写），总数到 CONTEXT_TERMS_MAX 为止；返回实际新加了几个。
	 */
	addTerms(list: readonly string[]): number;
	/** 课上标记改了（本机已存进 `env.saveMarks`）：防抖约 3 s 后把整份发给服务端；页面隐藏时立刻补发（F2） */
	marksChanged(): void;
	/** 页面上的单次事件进本节课遥测（小窗开没开成之类；2026-12-02 加：12-01 小窗失败只有未捕获异常可查） */
	track(type: string, data?: Record<string, unknown>): void;
}

const FALLBACK_WS = 'wss://stt-rt.soniox.com/transcribe-websocket';

/**
 * 先领 key（同时就是查码 + 查额度）再装配。领 key 失败直接抛 `ApiError`，界面按 kind 出提示；
 * 后面任何一环失败都由 LiveSession 变成 status='error' + 中文 message，不抛。
 *
 * `course` 可以为空串（2026-11-19 起课名可下课后再填）：这时术语取草稿键 `cl.terms.__next`，
 * 同步开课时发服务端要的非空占位 `'未命名'`，课后页 `renameCourse` 再改成真课名。
 */
export async function connectLive(course: string, opts: { diarize?: boolean; sonioxZh?: boolean } = {}): Promise<LiveHandle> {
	// 开课等待的起点：core_ready 的 ms_wait 从这里量（预热命中、核心早已 ready 时记 0）
	const t0 = performance.now();
	let diarize = opts.diarize === true;
	const locks = (typeof navigator !== 'undefined' ? ((navigator as unknown as { locks?: LockApi }).locks ?? null) : null) as LockApi | null;
	// 刷新 / 重开：同课名、心跳新鲜、没被别的标签页占着 → 接回同一节课（不开新会话）
	const prev = pickResume(course, Date.now());
	let lock = prev ? await tryTakeClassLock(locks, prev) : null;
	const resumed = !!lock;
	const session_id = lock && prev ? prev : newLocalSessionId();
	if (!lock) lock = await holdClassLock(locks, session_id);
	const courseKey = course.trim();
	const beat = () => writeActive({ session_id, course: courseKey, beat: Date.now() });
	beat();
	const beatTimer = setInterval(beat, BEAT_MS);
	const stopBeat = (forget: boolean) => {
		clearInterval(beatTimer);
		if (forget) clearActive(session_id);
		lock?.release();
	};
	// 测试数据（旁路，出错只丢数据）：开课前就起，领 key 失败也要记下来
	const ct = startClassTelemetry({ session_id, course, diarize, sxzh: opts.sonioxZh === true });
	const k0 = performance.now();
	// 选区：首页后台量好的结果（`region-probe.ts`）；没有 / 过期 / 差不到 80 ms 就不带，交给 Worker 默认。只读、不等。
	const pick = regionChoice();
	let first: SonioxKey;
	try {
		first = await getSonioxKey(pick.region || undefined);
	} catch (e) {
		ct.track('key_failed', { ms: Math.round(performance.now() - k0), err: String((e as Error)?.message ?? e).slice(0, 300), kind: (e as { kind?: string })?.kind });
		void ct.end({ reason: 'key_failed' });
		// 没开成：新会话的记录不留（下次不去「接回」一节从没开始过的课）；接回的那节记录留着，下次还能接
		stopBeat(!resumed);
		throw e;
	}
	ct.track('key_ok', { ms: Math.round(performance.now() - k0), region: first.region, max_session_s: first.max_session_s, web_rt_left_s: first.web_rt_left_s, probe: probeSummary(pick) });
	if (opts.sonioxZh) ct.track('sxzh_on'); // 实验：Soniox 中文草稿（逐句延迟在 tr 句子打点的 lat.sx_ms 里）
	let quotaEndsAt = first.web_rt_left_s === null ? null : Date.now() + first.web_rt_left_s * 1000;
	let spare: string | null = first.api_key;
	const getKey = async () => {
		if (spare) {
			const k = spare;
			spare = null;
			return k;
		}
		const t = performance.now();
		try {
			const got = await getSonioxKey(first.region || undefined);
			if (got.web_rt_left_s !== null) quotaEndsAt = Date.now() + got.web_rt_left_s * 1000;
			ct.track('key_ok', { ms: Math.round(performance.now() - t), again: true, web_rt_left_s: got.web_rt_left_s });
			return got.api_key;
		} catch (e) {
			ct.track('key_failed', { ms: Math.round(performance.now() - t), again: true, err: String((e as Error)?.message ?? e).slice(0, 300) });
			throw e;
		}
	};

	let store: LineStore | null = null;
	let syncer: ReturnType<typeof attachSync> | null = null;
	let seqBase = 0;
	let tBase = 0;
	try {
		store = await openStore();
		await store.openSession(session_id, course);
		if (resumed) {
			// 页内句号从 1 重新数，服务端按 (session, seq) 先到先得 —— 不垫高会把接回后的句子全当重复丢掉。
			// 还要垫过「封口过的最大号」：刷新那刻在译的句子没落盘，只看库会重用它们的号（resume.noteSealed）
			const have = await store.linesOf(session_id);
			seqBase = resumeSeqBase(session_id, have);
			const meta = (await store.listSessions()).find((m) => m.session_id === session_id);
			if (meta) tBase = Math.max(0, Math.round((Date.now() - meta.started_at) / 1000));
			ct.track('resumed', { seq_base: seqBase, t_base: tBase });
		}
		// 本机不按天数清（Owen 12-09：测试期间都留着，用户自己删）
		// 同步到 Worker：开课不在这里等（没网也照常上课，句子先落本机，恢复后补传）
		syncer = attachSync({
			store,
			local_session_id: session_id,
			// 服务端要求 course 非空；没命名就发占位，课后改名会覆盖它
			course: course.trim() || UNNAMED_COURSE,
			api
		});
	} catch {
		store = null; // 存不了也照常上课；界面按 store=null 提示「关掉就没了」
	}
	// 课上标记（F2）：页面一隐藏（切走 / 关页 / 锁屏）就把防抖里没发的标记补发，不等 3 s
	const onHidden = () => {
		if (document.visibilityState === 'hidden') void syncer?.flushMarks();
	};
	if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onHidden);

	// 术语：个人（本机）+ 同课共享池里个人没有的词，进 Soniox context（提高识别率）和翻译提示词的 user 段。
	// 课名只进 Soniox 的 general，不进翻译 system（桌面的 domain 会改 system 提示词，服务端白名单只认三版原文）。
	// 共享池拉不到 / 超时就是空数组（`termsForClass` 不抛）：网络问题不能挡上课。
	const pulled = await termsForClass(api, course);
	// 同一个数组给 Soniox context 和翻译 cfg：课中 addTerms 原地追加，两边都看得到（翻译每句现序列化；Soniox 每条新流现拼）
	const terms = mergeForContext(pulled.personal, pulled.shared);
	// 这节实际用过的**个人**术语存一份快照：课后命名时靠它并进那门课的术语表（课名当时还没定）。
	// 共享池的不进快照 —— 那不是用户自己敲的，不该在改名时被写进他的术语表。
	// 快照只存手写的那份：课后改名会把它并进课的术语表，自动词（auto）不许借此升格成手写
	const personalRaw = personalTerms(termsText(course), []).join('\n');
	saveSessionTerms(session_id, personalRaw);
	const sonioxContext = {
		general: [
			{ key: 'topic', value: course.slice(0, 120) },
			{ key: 'setting', value: 'university lecture' },
			{ key: 'language', value: 'English' }
		],
		...(terms.length ? { terms } : {})
	} as { general: { key: string; value: string }[]; terms?: string[] };
	// 翻译 cfg 恒为对象：空 terms 与不给 cfg 出来的 prompt 逐字相同（rt.py `_config` 缺字段当空）
	const trCfg = { terms };

	// 2026-12-02 H17：这一段原来在 try 之外 —— 造 Worker / 造会话任何一步抛，心跳定时器（每 10 s 写一次 `cl.active`）、
	// 班级锁、采集器都留在原地没人释放，用户重进还会被「接回」一节从没开过的课。失败一律走这里的回滚。
	let core!: ReturnType<typeof createCore>;
	let prompt!: ReturnType<typeof createPrompt>;
	let session!: LiveSession;
	// 浏览器本机机翻（云端放弃的句子兜底）：建在外面，失败回滚 / 下课都能销毁（OCR 12-10：以前从没 dispose）
	const localMt = createLocalMt();
	let mic!: AudioSource;
	// 一句译完（或放弃）才落盘：store.append 是「写一次」，写早了中文就缺了
	// 写入串成一条链：下课时要等它写完再推，否则最后几句可能还没落盘就 flush 了
	let writing: Promise<unknown> = Promise.resolve();
	const persist = (seg: number, en: string, zh: string) => {
		const t_s = (session.rows.find((r) => r.id === seg)?.t ?? 0) + tBase;
		// push 在落盘之后：同步器读快照前清零计数，push 早于落盘的话那句会漏数（2026-12-02）
		writing =
			store
				?.append({ session_id, seq: seg + seqBase, en, zh, t_s })
				.catch(() => {})
				.then(() => syncer?.push()) ?? writing;
	};
	try {
		// 开课台预热过就接手那一对（省掉下载 / 编译 / 装 Python），没有就现造（lib/live/warm.ts）
		const warm = takeWarm(course);
		core = warm?.core ?? createCore({ course });
		prompt = warm?.prompt ?? createPrompt();
		ct.track('core_warm', warm ? { hit: true, age_s: Math.round(warm.age_ms / 1000) } : { hit: false });
		// 核心 ready 时记一条：拆「下载慢（files）还是启动慢（ms_boot）」；预热的核心早就 ready 了，结果留在
		// ready() 里，这里接手时补发。失败不记（session.start 那边会报 init 失败）
		const age_s = warm ? Math.round(warm.age_ms / 1000) : null;
		void core.ready().then(
			(b) =>
				ct.track('core_ready', {
					ms_boot: b.ms_boot,
					ms_wait: Math.max(0, Math.round(b.at - t0)),
					warm: warm ? 'hit' : 'miss',
					age_s,
					files: b.files
				}),
			() => {}
		);
		mic = createMicSource();
		session = new LiveSession({
			audio: mic,
			core,
			getKey,
			asr: (gk) =>
				createSonioxClient({
					getKey: gk,
					url: first.ws_url || FALLBACK_WS,
					context: sonioxContext,
					diarize: () => diarize,
					translateZh: opts.sonioxZh === true,
					// 网断多久都自己接回来（≈2 分钟后每 15 s 试一次），不让学生因为断网重开课（2026-12-02）
					persist: true,
					createSocket: (u, pr) => ct.createSocket(u, pr)
				}),
			sonioxZh: opts.sonioxZh === true,
			makeTranslator: (hooks) =>
				new Translator({
					prompt,
					cfg: trCfg,
					endpoint: () => ({ url: `${apiBase()}/v1/chat/completions`, headers: headers() }),
					onFinal: (ev) => {
						hooks.onFinal(ev);
						if (ev.done || ev.failed)
							ct.sentence({ seg: ev.seg, failed: ev.failed, en_len: ev.en.length, zh_len: ev.zh.length, lat: session.sampleOf(ev.seg) });
						if (ev.done || ev.failed) persist(ev.seg, ev.en, ev.failed ? '' : ev.zh);
					},
					onDraft: hooks.onDraft,
					// sxzh：定稿带上屏上的 Soniox 草稿（RESEARCH-frontier-supplement-20261209 ①）；关着时回空串、请求不变
					draftOf: hooks.draftOf,
					draftReady: hooks.draftReady,
					onTrace: (ev) => ct.trace(ev)
				}),
			// 云端翻译放弃的句子用浏览器本机机翻补（只记来源和原因，不记正文）
			localMt,
			onMt: (ev) => ct.track('local_mt', { reason: ev.reason, src: ev.src, lang: 'zh' }),
			// 复读环自愈：识别流被主动重开一次就记一笔（2026-11-30 一节课冒 528 句 "Yeah."）
			onLoopReset: () => ct.track('asr_loop_reset', {}),
			onSealed: (seg) => noteSealed(session_id, seg + seqBase)
		});

		ct.attach({ session, mic, sync: () => syncer?.state() ?? null });
	} catch (e) {
		// 回滚：别让「没开成的课」留下心跳 / 锁 / Worker（否则会刷新 cl.active，下次被接回一个空课）
		ct.track('init_failed', { err: String((e as Error)?.message ?? e).slice(0, 300) });
		void ct.end({ reason: 'init_failed' }).catch(() => {});
		stopBeat(!resumed);
		disposeQuiet(core);
		disposeQuiet(prompt);
		disposeQuiet(localMt);
		throw e;
	}

	let ending: Promise<void> | null = null;
	const end = (reason: EndReason = 'unknown') =>
		(ending ??= (async () => {
			// 先同步摘掉「正在上的课」记录、停心跳（第一个 await 之前）：收尾要好几秒，这期间回到上课页不许把
			// 这节正在下课的课「接回」去。2026-12-02 Owen 实测：离开上课页马上回来 → 接回 → 旧页面那边按「要笔记」
			// 下了课 → 再点「只要字幕」被服务端去重，课后页一直「笔记排上队了」，接回后的句子也推不上去（已下课）。
			clearInterval(beatTimer);
			clearActive(session_id);
			// 2026-12-02 H16：收尾任一环抛出（`session.end()` 之外还有 persist 循环 / `ct.end` / `syncer.end`）
			// 都要先把心跳、锁、Worker 放掉 —— 原来跳过 stopBeat/core.dispose，`ending` 又缓存着，再也清不掉
			try {
				await session.end();
				const tele = ct.end({
					reason,
					rows: session.rows.length,
					latency: session.latency(),
					// 标点崩塌硬切了几次（gate 多 = 该接模型找切点了，见 docs/reference/DECISION-web-semantic-seal-20261208.md）
					caps: session.caps(),
					sync: syncer?.state() ?? null,
					persistent: !!store,
					// ❓ 课上标记（桌面 `.lost.jsonl` 的网页版）：只记句号，不记内容
					marks: marksSafe(session_id)
				});
				// 收尾时还没译完的句子：按现状补写（已写过的不会被覆盖）
				for (const r of session.rows) persist(r.id, r.en, r.zh);
				await writing.catch(() => {});
				// 先把最后几句推完再记下课：顺序反过来服务端会拒收尾批（409 session_ended）
				await syncer?.end({ marks: marksSafe(session_id) }).catch(() => {});
				await store?.closeSession(session_id).catch(() => {});
				// 不等：录音最后一段 / 遥测尾批在后台收（≤4 s），下课跳课后页不被它拖住
				void tele;
			} finally {
				if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onHidden);
				// 每一件各自兜：一个抛了不能让其余留在原地
				disposeQuiet({ dispose: () => stopBeat(true) });
				disposeQuiet(core);
				disposeQuiet(prompt);
				disposeQuiet(localMt);
			}
		})().catch((e) => {
			// 收尾失败要允许重试：不把 rejected 的 promise 永远缓存在 `ending` 里
			ending = null;
			throw e;
		}));

	return {
		audio: mic,
		session,
		store,
		session_id,
		resumed,
		seq_base: seqBase,
		t_base: tBase,
		get sync() {
			return syncer?.state() ?? null;
		},
		get quotaEndsAt() {
			return quotaEndsAt;
		},
		get diarize() {
			return diarize;
		},
		setDiarize(on: boolean) {
			if (on === diarize) return false;
			diarize = on;
			const ok = session.restartAsr();
			ct.track('diarize_toggle', { on, restarted: ok });
			return ok;
		},
		addTerms(list: readonly string[]) {
			const added = appendTerms(terms, list);
			const n = added.length;
			if (n && !sonioxContext.terms) sonioxContext.terms = terms;
			if (n) {
				// 课后命名时靠这份快照把本节术语并进那门课（见上面 personalRaw）
				saveSessionTerms(session_id, [sessionTermsOf(session_id), ...added].filter(Boolean).join('\n'));
			}
			ct.track('terms_add_live', { n, total: terms.length });
			return n;
		},
		marksChanged: () => syncer?.marks(marksSafe(session_id)),
		track: (type, data) => ct.track(type, data ?? {}),
		end
	};
}

/** 释放时出错只记账：收尾路径上不允许一个 dispose 把后面的都拦下（H16） */
function disposeQuiet(d: { dispose(): void } | null | undefined): void {
	try {
		d?.dispose();
	} catch {
		/* 已经关了 / 关的时候抛：都不该挡住其余收尾 */
	}
}

function marksSafe(id: string): number[] {
	try {
		return marksOf(id).slice(0, 500);
	} catch {
		return [];
	}
}
