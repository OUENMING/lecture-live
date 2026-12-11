// lib/asr/soniox.ts —— AsrClient 的正式实现：原生 WebSocket + 临时 key + ping 保活 + stream reconnect
//
// 逻辑来自 S2 穿刺（~/classlive-web-spike/s2/web/main.js，S2b 自测 26/26），2026-11-26 大修：
//   · 浏览器不能设请求头 → 临时 key 走 WebSocket 子协议 `['soniox-api-key', key]`，
//     连上后第一条消息是 config（=`stream_asr._config()` 的字段与顺序，pcm 路线）；
//   · 临时 key 是 single_use，**每次新开流前重新取** —— 取 key 的动作由调用方注入（`getKey`）；
//     ⚠️ reconnect 例外：续接必须用**开流那把 key**（官方：temporary key 过期后仍能续它开的流），
//     所以 start 时把它存进 `rcKey`；
//   · 保活：每 `keepaliveMs`（默认 5 s = 官方 idle/4）发 `{type:"ping"}`，pong 兼做静默掉线判检测
//     （掉线常常无声无息，官方同页）。⭐ 2026-12-02：在途 ping 超过 `keepaliveMs` 没回 pong 就判死
//     （官方清单「pong 超 5 s = 连接丢了，立刻续接」），判死后**不等 onclose**（线上见过晚到 27 s，
//     续接窗口 20 s 早过了）—— 自己 gen+=1、丢弃 socket、close(4000)、立刻重连。
//     ping 不占消息编号（官方明说），只记水位截断 outbox；
//   · stream reconnect（docs.soniox.com/stt/rt/stream-reconnect，2026-11-26 全链路实测）：
//     start 时服务端先发 reconnect(token+url)；掉线后**先试续接**（连 url 发
//     {type:"reconnect",token,last_seq}，回 reconnected 后从 last_request+1 补发），
//     失败/超窗才退回领新 key 开新流。转写、说话人、计费流全部连续；
//   · ⭐ 2026-12-02 续接判据按官方线格式修：所有错误都是**一帧 JSON 再 close(1000)**，那帧
//     **没有 `type`**、只有 `error_code` / `error_type`（如 `{"tokens":[],"error_code":400,
//     "error_type":"reconnect_failed"}`）。旧版只认 `type === 'reconnect_failed'` → 永不命中 →
//     凭证不作废 → 拿同一张 token 无限续接（线上 6 次后弹「连不上」）。现在：`reconnected` 之前
//     收到的任何带 `error_code` 的帧都算被拒；且续接阶段有「掉线时刻 lostAt + 窗口
//     `resumeWindowMs`（默认 18 s，留余量）」与「单次续接超时 `resumeTimeoutMs`（默认 5 s）」，
//     续接重试间隔短（0/250/500 ms）且**不消耗**新开流的 6 次退避额度；
//   · 断线缓冲升级为**带编号的 outbox**（旧 ring 的语义 + 编号）：在线帧发出去也留着，
//     pong 到达截断；掉线期间的帧照常编号入队；重连（无论哪条路）补发不重不漏，
//     溢出丢最旧音频（默认 300 帧 = 30 s）；
//   · 旧连接迟到的消息一律丢：每次连接一个代号（gen），消息/关闭回调先比代号。
//
// 不解析 token：识别消息原样交给 core（lib/core）；这里只识别控制帧
// （reconnect / reconnected / reconnect_failed / pong / seq 水位）。

import type { AsrClient, AsrConn } from './index';

/** 第 1..6 次重连的等待（S2：`BACKOFF_MS`） */
// ⭐ 2026-12-02：新开流的退避从 6 次（≈15 s 就放弃）拉长到 ≈2 分钟。新流失败不花钱，
// 教室网络抖 30 s–1 min 很常见（12-01 两节课都是断一下就被判「连不上」、学生只好重开课）。
export const DEFAULT_BACKOFF_MS: readonly number[] = [
	500, 1000, 2000, 4000, 4000, 4000, 8000, 8000, 15000, 15000, 15000, 15000, 15000, 15000
];

/** WebSocket 的最小面（浏览器 WebSocket 满足它；测试用本地假类） */
export interface SocketLike {
	readonly readyState: number;
	readonly bufferedAmount?: number;
	binaryType?: string;
	onopen: ((ev: unknown) => void) | null;
	onmessage: ((ev: { data: unknown }) => void) | null;
	onclose: ((ev: { code?: number; reason?: string }) => void) | null;
	onerror: ((ev: unknown) => void) | null;
	send(data: string | ArrayBuffer): void;
	/** `code` 省略 = 1000（正常结束流）；主动废弃一条还活着的连接传 4000 ——
	 *  Soniox 把 1000 视为「这节课真的下线了」，reconnect 流会被它杀掉（官方文档明说） */
	close(code?: number): void;
}

export interface SonioxOptions {
	/** 领临时 key（single_use，每次连接前调一次）。地址由调用方决定，本模块不写死 */
	getKey: () => Promise<string>;
	/** Soniox 的 WebSocket 地址（调用方给） */
	url: string;
	/** 模型；默认 `stt-rt-v6`（S2 同口径） */
	model?: string;
	/** 可选上下文，原样进 config.context */
	context?: unknown;
	/**
	 * 说话人分离（`enable_speaker_diarization`）。**默认关**（2026-12-02）：同一段嘈杂教室录音，开着多出
	 * 50 句老师没说的「Okay / Yeah」、WER 17.5% → 25.6%（模型把底噪当第二个人、替他补附和）。
	 * 传函数 = 每条新流开流时现读（上课中途切换：调用方改值后 `restart()`；续接旧流不重发 config，不受影响）。
	 */
	diarize?: boolean | (() => boolean);
	/**
	 * 实验（2026-12-09）：开 Soniox 自带翻译当中文草稿（`translation: one_way zh`）。
	 * 实测：译文 token 全是 final（只追加不改）、每个短语说完约 0.9 s 就出中文；代价是开了以后 Soniox 只在
	 * final 里打句号（P_stable / 投机翻译都不再触发）。见 docs/design/redesign-20261208/RESEARCH-draft-pipeline-20261209.md
	 */
	translateZh?: boolean;
	/** 多久没发音频发一次 ping（pong 兼做掉线判检测）；默认 5 s = 官方 idle/4 */
	keepaliveMs?: number;
	/** keepalive 检查节拍；默认 500 ms（S2） */
	keepaliveTickMs?: number;
	/** 退避用完以后：false（默认）= 放弃（`failed`）；true = 按最后一档间隔一直重试，直到 `close()`。
	 *  上课页传 true（2026-12-02 Owen：兜底必须到位，网断多久都自己接回来，不让学生重开课）。 */
	persist?: boolean;
	/** 重连等待序列；默认 `DEFAULT_BACKOFF_MS` */
	backoffMs?: readonly number[];
	/** 连接活过多久算「稳」并清零退避；默认 3 s */
	stableMs?: number;
	/** 断线缓冲上限（帧）；默认 300 = 30 s */
	ringCap?: number;
	/** 握手超时；默认 10 s（S2） */
	handshakeTimeoutMs?: number;
	/** 续接窗口：掉线超过这么久就不再续接、直接领新 key 开新流；默认 18 s
	 *  （官方窗口 = idle timeout 20 s，从服务端最后收到消息算；18 s 留余量，2026-12-02） */
	resumeWindowMs?: number;
	/** 暂停时等服务端把手上音频定稿（回 `<fin>`）最多多久；默认 1.5 s（官方：finalize 通常几百毫秒内回） */
	finalizeWaitMs?: number;
	/** 单次续接尝试的超时（五秒内没收到 `reconnected` 就丢掉这条连接、同一个 token 再试）；默认 5 s */
	resumeTimeoutMs?: number;
	/** 连上后等「流真开始」（`reconnect` / 首条回包）最多多久，超了当连接坏了；默认 15 s（2026-12-02） */
	streamStartMaxMs?: number;
	/** 造 socket（测试注入）；默认 `new WebSocket(url, protocols)` */
	createSocket?: (url: string, protocols: string[]) => SocketLike;
}

const WS_OPEN = 1;

/** config 的字段与顺序 = `stream_asr._config()`（pcm 路线，`audio_format:auto` 不在其中） */
function buildConfig(opts: SonioxOptions): Record<string, unknown> {
	const cfg: Record<string, unknown> = {
		model: opts.model ?? 'stt-rt-v6',
		audio_format: 'pcm_s16le',
		sample_rate: 16000,
		num_channels: 1,
		language_hints: ['en'],
		enable_endpoint_detection: true,
		// ⭐ 2026-11-26：端点三参数（docs.soniox.com/stt/rt/endpoint-detection，官方「低延迟推荐档」）。
		// 默认档（0/0.0/2000）在真实讲课下「说完未封口」积压 p50 47–51 s、一句连说 24.8 s（11-25/11-26
		// 两节课 + 本地重放实测）；三参数后 5.2 s、句长 37 字。代价：切句更碎（fragment_merge 合）、
		// 准确率略降（官方明说）——笔记质量盯一周。桌面端不改（有 semantic_seal 兜底，seal p50 1.1 s）。
		endpoint_latency_adjustment_level: 2,
		endpoint_sensitivity: 0.3,
		max_endpoint_delay_ms: 1500,
		// ⭐ stream reconnect（docs/stt/rt/stream-reconnect）：不开就收不到 reconnect 凭证，
		// 掉线只能新开流 —— 新 key + 整段 outbox 重发（重复计费）。审计抓过漏配（第一版只写了
		// 重连逻辑、忘了开总开关，全部重连路径变死代码）。
		enable_reconnect: true,
	};
	if (opts.context) cfg.context = opts.context;
	if (opts.translateZh) cfg.translation = { type: 'one_way', target_language: 'zh' };
	// 说话人分离（桌面 `stream_asr.DIARIZE`）：开了才带这个键 —— 关 = 与加分离之前逐字相同的 config
	if (typeof opts.diarize === 'function' ? opts.diarize() : opts.diarize) cfg.enable_speaker_diarization = true;
	return cfg;
}

function browserSocket(url: string, protocols: string[]): SocketLike {
	return new WebSocket(url, protocols) as unknown as SocketLike;
}

const err = (e: unknown): Error => (e instanceof Error ? e : new Error(String(e)));
const sleep = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));

/**
 * 造一个 Soniox 连接。构造即开始连（`state` 由 `connecting` 起）。
 * 所有失败都会自己退避重试；只有 `close()` 或 6 次重连都用完才停（`closed` / `failed`）。
 */
export function createSonioxClient(opts: SonioxOptions): AsrClient {
	const backoff = opts.backoffMs ?? DEFAULT_BACKOFF_MS;
	// ⭐ 2026-11-26：15 s → 5 s，官方建议 idle/4（idle 20 s）；语义从 keepalive 变成 ping 间隔
	const keepaliveMs = opts.keepaliveMs ?? 5000;
	const keepaliveTickMs = opts.keepaliveTickMs ?? 500;
	const stableMs = opts.stableMs ?? 3000;
	const ringCap = opts.ringCap ?? 300;
	const handshakeTimeoutMs = opts.handshakeTimeoutMs ?? 10000;
	const resumeWindowMs = opts.resumeWindowMs ?? 18000;
	const resumeTimeoutMs = opts.resumeTimeoutMs ?? 5000;
	const finalizeWaitMs = opts.finalizeWaitMs ?? 1500;
	/** 续接阶段的重试间隔（官方：5 s 没 reconnected 就同 token 再试）；用完停在最后一档 */
	const RESUME_RETRY_MS: readonly number[] = [0, 250, 500];
	const createSocket = opts.createSocket ?? browserSocket;

	let state: AsrConn = 'idle';
	let socket: SocketLike | null = null;
	/** 连接代号：每条连接 +1；旧代号的消息、关闭事件一律忽略 */
	let gen = 0;
	let attempts = 0;
	let openedAt = 0;
	let lastSendAt = Date.now();
	let reconnecting = false;
	/** 每暂停一次 +1：暂停前起的重连循环看到它变了就退出 */
	let pauseEpoch = 0;
	/** 正在收口（等 <fin> / 关流）：resume 排在它后面 */
	let pausing: Promise<void> | null = null;
	let keepaliveTimer: ReturnType<typeof setInterval> | null = null;
	let cb: ((raw: string) => void) | null = null;

	// ---- stream reconnect（docs.soniox.com/stt/rt/stream-reconnect，2026-11-26 实测）----
	// 服务端在流开始时发 reconnect(token+url)；掉线后连 url、发 {type:reconnect,token,last_seq}，
	// 回 reconnected(new token, last_request) 后补发缺的音频 —— 转写/说话人/计费流全部连续。
	// 掉线判检测靠 ping/pong（官方同页推荐）；pong 未回 = 静默掉线，主动 close(4000) 再接。
	// 旧 token 在新一次成功 reconnect 前一直有效；超窗（≈idle 20 s）后 reconnect_failed → 退回领新 key 开新流。
	/** 服务端给的续接凭证；null = 这条流还没拿到（或已作废） */
	let rcToken: string | null = null;
	let rcUrl: string | null = null;
	/** 开流用的那把 key：续接必须用它（官方：temporary key 过期后仍能续它开的流） */
	let rcKey: string | null = null;
	/** 已收到的最大响应序号（reconnect 要带 last_seq） */
	let lastSeq = 0;
	/** 已发出但还没被 pong 确认的消息（不含 ping）。掉线后按编号补发。 */
	const outbox: Array<{ n: number; data: string | ArrayBuffer; pos: number }> = [];
	/**
	 * ⭐ 2026-11-30 流时间偏移（桌面 `stream_asr._t_off` 的网页对应物）。
	 * Soniox **每条新流**的 token 时间都从 0 起；core-py 的水位线按 token 绝对毫秒判「旧词」
	 * （`stream_core.py:313`）。不加偏移的话，课中途新开一条流（续接失败 / 复读环重开）后，
	 * 新流的定稿会全落在水位线之前被当旧词丢掉 —— 字幕静默空白，直到新流时间追上旧水位。
	 * `posMs` = 本课已进缓冲的音频总时长；每帧记下自己的起点 `pos`；
	 * 新开流时偏移 = 这条流收到的第一帧在本课的位置。续接（同一条流）不改偏移。
	 */
	let posMs = 0;
	let streamOffsetMs = 0;
	/** 把一条 Soniox 消息的 token 时间平移到本课时间轴（偏移 0 = 原样，第一条流逐字不变） */
	const shifted = (raw: string): string => {
		if (streamOffsetMs <= 0 || !raw.includes('"tokens"')) return raw;
		try {
			const m = JSON.parse(raw) as { tokens?: Array<Record<string, unknown>> };
			if (!Array.isArray(m.tokens)) return raw;
			for (const t of m.tokens) {
				if (typeof t.start_ms === 'number') t.start_ms += streamOffsetMs;
				if (typeof t.end_ms === 'number') t.end_ms += streamOffsetMs;
			}
			return JSON.stringify(m);
		} catch {
			return raw;
		}
	};
	let msgN = 0;
	/** 在途 ping：id → { at: 发它的时刻, cut: 发它时的最大消息号 }。pong 按 id 回，各删各的水位
	 *  （迟到旧 pong 不越权）；`at` 只给判死用（2026-12-02）。 */
	const pendingPings = new Map<number, { at: number; cut: number }>();
	let pingId = 0;
	let lastPingAt = 0;
	/**
	 * ⭐ 2026-12-02 pong 计时从「流真开始」算（官方 stream-reconnect：Start timing pongs after the
	 * `reconnect` message arrives；keepalive 页：开流请求之后发的 ping 要等流开始才回）。
	 * 判死阈值收紧到 5 s 以后，开流慢（12-01 线上见过连上 5.7 s）会把健康的新流误判死 → 没凭证只能再开新流 → 循环。
	 * 新流：收到 `reconnect` 那一刻 = true；续接：收到 `reconnected` 那一刻 = true。
	 */
	let streamLive = false;
	/** 开流后迟迟等不到 `reconnect`（流没真开始）的兜底上限 */
	const STREAM_START_MAX_MS = opts.streamStartMaxMs ?? 15000;
	/**
	 * ⭐ 2026-12-02 掉线时刻（判死 / onclose / onerror 时记）。续接窗口从**这一下**算：
	 * 官方窗口 = 服务端最后收到消息起 idle timeout（20 s）。onclose 线上晚到 27 s，
	 * 所以判死路径：决定续不续用**掉线时刻**而不是「现在」。0 = 没掉过线。
	 */
	let lostAt = 0;
	/** 现在能不能走 reconnect：token 在、且不是用户主动下课 */
	const canResume = (): boolean => rcToken !== null && rcUrl !== null;
	/** 凭证作废：之后只能领新 key 开新流（`scheduleReconnect` 靠 `canResume()` 分叉） */
	const dropResume = (): void => {
		rcToken = null;
		rcUrl = null;
	};
	/** 续接还值得试吗：有凭证且没过窗口（`lostAt` = 0 时只凭证） */
	const resumeStillWorth = (): boolean =>
		canResume() && (lostAt === 0 || Date.now() - lostAt <= resumeWindowMs);

	const setState = (s: AsrConn): void => {
		state = s;
	};
	// 用谓词而不是直接写 `state === …`：TS 会在循环条件里把 state 收窄，await 之后就不认别的值了
	const isOpen = (): boolean => state === 'open';
	const isTerminal = (): boolean => state === 'closed' || state === 'failed';
	/** 不该再连的状态：终点，或用户暂停着（重连循环、退避后的重试都看它） */
	const isStopped = (): boolean => isTerminal() || state === 'paused';
	/** 暂停收口时等 `<fin>`：收到就放行（见 `pause()`） */
	let finWaiter: (() => void) | null = null;

	/** 一帧进缓冲并返回它的编号。溢出丢**最旧的**音频（新帧更接近当前）。
	 *  在线时也走这里：编号 + 发送由调用方做，本函数只管队列。 */
	function outboxPush(pcm: ArrayBuffer): number {
		outbox.push({ n: ++msgN, data: pcm, pos: posMs });
		posMs += pcm.byteLength / 32; // pcm_s16le 16 kHz 单声道：32 字节 = 1 ms
		while (outbox.length > ringCap) outbox.shift();
		return msgN;
	}

	/** 把 outbox 里 `n > fromN` 的消息**按原序**发到一条新连接上（同步发完，不给新帧插队）。
	 *  ⭐ 只发送、不删除：发出的条目要等 pong 确认才丢（掉线时未确认的仍要补发）。
	 *  `renumber` = 新开流：编号从头数（start 消息占 1 号，调用方已在 flush 前置好 msgN）；
	 *  续接（fromN = last_request）不重编号 —— 官方：同一条流的编号不重置。
	 *  发送失败就地停下，剩下的留给下一次重连。 */
	function outboxFlush(ws: SocketLike, fromN: number, renumber: boolean): void {
		if (renumber) for (const m of outbox) m.n = ++msgN;
		for (const m of outbox) {
			if (m.n <= fromN) continue;
			if (ws.readyState !== WS_OPEN) break;
			try {
				ws.send(m.data);
				lastSendAt = Date.now();
			} catch {
				break;
			}
		}
	}

	function startKeepalive(): void {
		if (keepaliveTimer) return;
		keepaliveTimer = setInterval(() => {
			if (state !== 'open' || !socket) return;
			const my = gen;
			const ws = socket;
			if (!streamLive) {
				// 流还没开始：不发 ping、不判死（官方：此时 ping 要等流开始才回）。只防「永远开不起来」
				if (openedAt > 0 && Date.now() - openedAt > STREAM_START_MAX_MS) {
					lostAt = Date.now();
					dropResume(); // 没开始的流没有凭证可续
					dropConnection(my, ws);
				}
				return;
			}
			// ⭐ 2026-11-26（审计修正版）：ping 走**自己的节拍**，与是否在发音频无关 ——
			// 官方原文 "Ping every quarter of the idle timeout (even when you send audio)"。
			// 第一版把 ping 关在「静音才发」的旧 keepalive 语义里：连续说话时 ping 永不发出、
			// pong 超时判据却在跑 → 15 s 必自断（审计真链路复现 16.3 s，计费 2.24×）。
			const now = Date.now();
			// ⭐ 2026-12-02 判死：只看「最老的在途 ping」发出多久没被 pong 确认。
			// 不用 lastPingAt / lastPongAt 相减 —— 那样 pong 只要没停过就永不判死（迟到旧 pong 也能推后
			// lastPongAt），反过来也会在「刚发一枚新 ping」时把老 ping 的年龄洗掉。阈值 = 一个周期。
			let oldest = Infinity;
			for (const p of pendingPings.values()) oldest = Math.min(oldest, p.at);
			if (oldest !== Infinity && now - oldest >= keepaliveMs) {
				// pong 超过 keepaliveMs（官方：5 s）没回 = 连接丢了：立刻续接，**不等 onclose**
				// （线上 onclose 晚到 27 s，续接窗口早过；这条路线上真实复现过 6 次死循环）
				lostAt = oldest;
				dropConnection(my, ws);
				return;
			}
			if (now - lastPingAt < keepaliveMs) return;
			// ping 不占消息编号（官方明说 pings 不进 outbox/seq）：按 id 记「发这枚 ping 时的
			// 最大消息号」，pong 带 id 回来按各自水位丢 outbox —— 迟到的旧 pong 只删它自己
			// 覆盖的那段，不会越权删掉新帧（审计 repro_pong2 抓过这个丢帧 bug）。
			pingId += 1;
			// cut = 发这枚 ping 时的最大消息号：pong 带 id 回来就截断到这里
			pendingPings.set(pingId, { at: now, cut: msgN });
			lastPingAt = now;
			try {
				ws.send(JSON.stringify({ type: 'ping', id: pingId }));
			} catch {
				/* 下一拍再试；socket 迟早会 close 触发重连 */
			}
		}, keepaliveTickMs);
	}

	function stopKeepalive(): void {
		if (keepaliveTimer) clearInterval(keepaliveTimer);
		keepaliveTimer = null;
	}

	/** 判死后的共用路径：旧 socket 的一切回调作废（gen+=1）→ 丢弃 → close(4000) → 立刻重连。
	 *  ⭐ 2026-12-02：不等 onclose（线上晚到 27 s，续接窗口 20 s 早过）。
	 *  `my`/`ws` 是调用时看到的连接；它们若已不是当前连接就什么都不做（不误杀新连接）。 */
	function dropConnection(my: number, ws: SocketLike): void {
		if (my !== gen) return;
		// 暂停着（含收口等 <fin> 那 1.5 s）也不排重连：不然暂停被翻回 reconnecting，流接着开、接着计费
		if (isStopped()) return;
		gen += 1; // 旧 socket 迟到的 message / close / error 全失效（不会再排一次重连）
		socket = null;
		openedAt = 0;
		stopKeepalive();
		setState('reconnecting');
		try {
			ws.close(4000); // 废弃连接：不能 1000（Soniox 把 1000 视为「流结束」，续接流会被杀）
		} catch {
			/* 假实现 / 已关的连接不认参数也无所谓 */
		}
		scheduleReconnect();
	}

	function giveUp(): void {
		outbox.length = 0;
		stopKeepalive();
		socket = null;
		setState('failed');
	}

	/** 控制帧解析（失败当没有）：识别消息原样交给 core，这里只认 reconnect 族 / pong / seq。
	 *  ⚠️ 每条消息都要 parse 一次 —— 成本与 core.feed 同量级（那边也 parse），可接受。 */
	function onControl(raw: string): void {
		let m: Record<string, unknown>;
		try {
			m = JSON.parse(raw) as Record<string, unknown>;
		} catch {
			return;
		}
		const t = m.type;
		if (t === 'reconnect' && typeof m.reconnect_token === 'string' && typeof m.reconnect_url === 'string') {
			rcToken = m.reconnect_token;
			rcUrl = m.reconnect_url;
			streamLive = true;
			return;
		}
		// 暂停收口：服务端把手上的音频都定稿后回一个 `<fin>` token（官方 manual finalization）
		if (finWaiter && Array.isArray(m.tokens) && m.tokens.some((t) => (t as { text?: unknown })?.text === '<fin>')) finWaiter();
		// 没开续接的流（或服务端没给 reconnect）：第一条正常回包也说明流已开始
		if (!streamLive && (Array.isArray(m.tokens) || t === 'pong')) streamLive = true;
		if (typeof m.seq === 'number') lastSeq = Math.max(lastSeq, m.seq);
		if (t === 'pong') {
			// pong 带 id（官方）：按发那枚 ping 时记的水位截断，迟到的旧 pong 只删它自己覆盖的
			const p = typeof m.id === 'number' ? pendingPings.get(m.id) : undefined;
			if (p) {
				pendingPings.delete(m.id as number);
				const cut = p.cut;
				for (let i = outbox.length - 1; i >= 0; i--) {
					if ((outbox[i] as { n: number }).n <= cut) outbox.splice(i, 1);
				}
			} else if (typeof m.id !== 'number' && pendingPings.size > 0) {
				// 没带 id 的 pong：只知道「还活着」，按 FIFO 确认最老那枚 ping（2026-12-02）——
				// 否则判死只看 pendingPings，无 id 的 pong 永远清不掉，健康连接也会被判死。
				// 没法算水位时不动 outbox（宁可多补，不可少补）。
				const oldestId = pendingPings.keys().next().value;
				if (typeof oldestId === 'number') pendingPings.delete(oldestId);
			}
		}
	}

	/** 连接共享件：装回调、握手超时、失败关连接。`awaitHandshake` = 等 open 后由调用方发首条消息。 */
	function wireSocket(my: number, ws: SocketLike, onOpen: () => void): Promise<void> {
		return new Promise<void>((resolve, reject) => {
			let settled = false;
			const timer = setTimeout(() => {
				if (settled) return;
				settled = true;
				try {
					ws.close(4000); // 握手期废弃：不能 1000（可能已到达服务端、会误杀流）
				} catch {
					/* ignore */
				}
				reject(new Error('握手超时'));
			}, handshakeTimeoutMs);
			const finish = (e?: Error): void => {
				if (settled) return;
				settled = true;
				clearTimeout(timer);
				if (e) reject(e);
				else resolve();
			};

			ws.onopen = () => {
				if (my !== gen) return;
				openedAt = Date.now();
				lastSendAt = openedAt;
				lastPingAt = 0; // 新连接从零数 ping；在途 ping 的水位作废
				pendingPings.clear();
				streamLive = false; // 新流：等 `reconnect` 到了才开始 ping / 计 pong
				onOpen();
				startKeepalive();
				finish();
			};

			ws.onmessage = (ev) => {
				if (my !== gen) return; // 迟到的消息：丢
				if (typeof ev.data !== 'string') return;
				onControl(ev.data);
				cb?.(shifted(ev.data));
			};

			ws.onerror = () => {
				if (my !== gen) return;
				if (openedAt > 0) {
					// ⭐ 2026-12-02 已连上的连接报错：走「立刻重连」那条共用路（不等 onclose）
					lostAt = Date.now();
					settled = true;
					clearTimeout(timer);
					dropConnection(my, ws);
					reject(new Error('WebSocket error'));
					return;
				}
				try {
					ws.close(4000);
				} catch {
					/* ignore */
				}
				finish(new Error('WebSocket error'));
			};

			ws.onclose = () => {
				if (my !== gen) return;
				socket = null;
				if (state === 'closed' || state === 'paused') return;
				const wasOpen = openedAt > 0;
				const aliveMs = wasOpen ? Date.now() - openedAt : 0;
				openedAt = 0;
				if (!wasOpen) {
					finish(new Error('连接在握手前关闭'));
					return;
				}
				// 只有「非用户关闭」才重连；稳过 3 s 才清零退避（连上即被踢别一直 0.5 s）
				lostAt = Date.now(); // 续接窗口从掉线那一刻算（2026-12-02）
				setState('reconnecting');
				if (aliveMs >= stableMs) attempts = 0;
				scheduleReconnect();
			};
		});
	}

	/** 新开一条流；失败抛异常。config 与补发都在 onopen 里同步做完。 */
	async function startOnce(): Promise<void> {
		const my = ++gen;
		setState('connecting');
		const key = await opts.getKey();
		if (my !== gen) throw new Error('连接已被取代');
		rcKey = key; // 续接必须用开流这把（官方：temporary key 过期/用掉后仍能续它开的流）
		lostAt = 0; // 新流：旧掉线时刻作废（2026-12-02）
		rcToken = null; // 新流 = 旧凭证作废
		rcUrl = null;
		lastSeq = 0;
		msgN = 0;
		// ⚠️ start 请求不占 outbox 编号：服务端 last_request 只数它要补的（审计实测发 config+10 帧
		// → last_request=10；config 不在内）。编号体系 = 音频帧从 1 数，与 outbox 一一对应。

		const ws = createSocket(opts.url, ['soniox-api-key', key]);
		socket = ws;
		try {
			ws.binaryType = 'arraybuffer';
		} catch {
			/* 某些假实现只读，无所谓 */
		}

		await wireSocket(my, ws, () => {
			setState('open');
			try {
				ws.send(JSON.stringify(buildConfig(opts))); // 每条新流现拼：说话人分离可能刚切过
			} catch (e) {
				try {
					ws.close(4000);
				} catch {
					/* ignore */
				}
				throw err(e);
			}
			// 新流：断线期间的旧编号作废，按新流编号从头重发（音频帧从 1 数）
			for (const m of outbox) m.n = ++msgN;
			// 新流的 0 ms = 它收到的第一帧在本课的位置（outbox 空 = 接下来那一帧）
			streamOffsetMs = outbox.length ? outbox[0].pos : posMs;
			outboxFlush(ws, 0, false);
		});
	}

	/** 续接一条还活着的流（掉线后）。失败抛异常；凭证是否作废由调用方按错误决定。 */
	async function reconnectOnce(): Promise<void> {
		const my = ++gen;
		setState('connecting');
		const token = rcToken as string;
		const url = rcUrl as string;
		const key = rcKey ?? (await opts.getKey()); // 正常有 rcKey；极端情况（页面刷新重建）退回领新 key

		const ws = createSocket(url, ['soniox-api-key', key]);
		socket = ws;
		try {
			ws.binaryType = 'arraybuffer';
		} catch {
			/* 某些假实现只读，无所谓 */
		}

		await new Promise<void>((resolve, reject) => {
			let settled = false;
			const timer = setTimeout(() => {
				if (settled) return;
				settled = true;
				try {
					ws.close(4000); // 只是这次尝试失败：不能 1000（服务端可能已接受这次续接）
				} catch {
					/* ignore */
				}
				reject(new Error('续接超时'));
				// ⭐ 2026-12-02：`resumeTimeoutMs`（默认 5 s）—— 官方：5 s 没 reconnected 就丢掉这条连接、
				// 用同一个 token 再试。不用 10 s 的 handshakeTimeoutMs（窗口只有 20 s）
			}, resumeTimeoutMs);
			const finish = (e?: Error): void => {
				if (settled) return;
				settled = true;
				clearTimeout(timer);
				if (e) reject(e);
				else resolve();
			};

			ws.onopen = () => {
				if (my !== gen) return;
				// 官方：reconnect 消息必须**第一条**，之后什么都不能发（连 ping 也不行）
				try {
					ws.send(JSON.stringify({ type: 'reconnect', reconnect_token: token, last_seq: lastSeq }));
				} catch (e) {
					try {
						ws.close(4000);
					} catch {
						/* ignore */
					}
					finish(err(e));
					return;
				}
			};

			ws.onmessage = (ev) => {
				if (my !== gen) return;
				if (typeof ev.data !== 'string') return;
				let m: Record<string, unknown>;
				try {
					m = JSON.parse(ev.data) as Record<string, unknown>;
				} catch {
					return;
				}
				if (m.type === 'reconnected') {
					// 官方：每次续接都给新 token；url 不变
					if (typeof m.reconnect_token === 'string') rcToken = m.reconnect_token;
					const lastRequest = typeof m.last_request === 'number' ? m.last_request : 0;
					openedAt = Date.now();
					lastSendAt = openedAt;
					lastPingAt = 0;
					lostAt = 0; // 续上了：窗口重新计时
					pendingPings.clear();
					streamLive = true; // 续接确认 = 流在跑，pong 立刻开始计时
					setState('open');
					// 只补发服务端没收到的；编号延续（同一条流不重置）
					outboxFlush(ws, lastRequest, false);
					startKeepalive();
					finish();
					return;
				}
				// ⭐ 2026-12-02 被拒：官方所有错误都是**一帧 JSON 再 close(1000)**，那帧**没有 type**，
				// 只有 error_code / error_type（如 {"tokens":[],"error_code":400,
				// "error_type":"reconnect_failed"}）。旧版只认 type === 'reconnect_failed' → 永不命中
				// → 凭证不作废 → 拿同一张 token 死循环续接（线上 6 次后弹「连不上」）。
				// 现在：reconnected 之前的**任何**带 error_code 的帧都算被拒。
				const rejected =
					m.type === 'reconnect_failed' || m.error_type === 'reconnect_failed' || typeof m.error_code === 'number';
				if (rejected) {
					// 流已结束（超窗）或凭证已废 → 作废凭证，调用方走新开流
					dropResume();
					try {
						ws.close(4000);
					} catch {
						/* ignore */
					}
					const why = String(m.error_type ?? m.error_message ?? m.error_code ?? '').slice(0, 120);
					finish(new Error(`续接被拒：${why}`));
					return;
				}
				onControl(ev.data);
				cb?.(shifted(ev.data));
			};

			ws.onerror = () => {
				if (my !== gen) return;
				try {
					ws.close(4000);
				} catch {
					/* ignore */
				}
				finish(new Error('WebSocket error'));
			};

			ws.onclose = () => {
				if (my !== gen) return;
				socket = null;
				if (state === 'closed' || state === 'paused') return;
				const wasOpen = openedAt > 0;
				const aliveMs = wasOpen ? Date.now() - openedAt : 0;
				openedAt = 0;
				if (!wasOpen) {
					finish(new Error('续接在确认前关闭'));
					return;
				}
				lostAt = Date.now(); // 续接上去又掉：窗口重新从这一下算（2026-12-02）
				setState('reconnecting');
				if (aliveMs >= stableMs) attempts = 0;
				scheduleReconnect();
			};
		});
	}

	/**
	 * 重连主循环（全模块唯一的排程点）。
	 *
	 * ⭐ 2026-12-02 两条额度分开算：
	 * · 续接（同一条流）按官方清单试：进环先试一次（不等待），失败后 0 / 250 / 500 ms 再试；
	 *   过了 `resumeWindowMs`（默认 18 s，从 `lostAt` 算）或凭证被服务端拒掉（已 `dropResume()`）
	 *   就不再试、改走新开流；
	 * · **续接失败不消耗** `attempts` —— 旧版每轮都 `attempts += 1`，超窗那阵子拿 same token
	 *   空转把 6 次额度吃光，弹「连不上」却一次新流都没开。只有新开流失败才计额度。
	 */
	function scheduleReconnect(): void {
		if (reconnecting || isStopped()) return;
		reconnecting = true;
		const epoch = pauseEpoch;
		/** 暂停过（哪怕已经续上）：这个循环作废，续上那边自己开流 */
		const stale = () => isStopped() || epoch !== pauseEpoch;
		void (async () => {
			try {
				let resumeTries = 0;
				while (!isOpen() && !stale()) {
					// 1) 续接阶段
					if (resumeStillWorth()) {
						const d = RESUME_RETRY_MS[Math.min(resumeTries, RESUME_RETRY_MS.length - 1)];
						resumeTries += 1;
						if (d > 0) await sleep(d);
						if (stale()) return;
						if (!resumeStillWorth()) {
							// 超窗：凭证作废，落到新开流
							dropResume();
							continue;
						}
						try {
							await reconnectOnce();
						} catch {
							/* 下一轮：被拒已作废凭证（→ 新开流），否则还有时间就再续 */
						}
						continue;
					}
					dropResume(); // 过期 / 没凭证：确保往下走 startOnce

					// 2) 新开流阶段（这里才计 attempts）
					if (attempts >= backoff.length) {
						if (!opts.persist || backoff.length === 0) {
							giveUp();
							return;
						}
						attempts = backoff.length - 1; // 一直停在最后一档（默认 15 s）重试
					}
					const delay = backoff[attempts];
					attempts += 1;
					await sleep(delay);
					if (stale()) return;
					try {
						await startOnce();
					} catch {
						/* 下一轮：还有额度就再退避试 */
					}
				}
			} finally {
				if (epoch === pauseEpoch) reconnecting = false;
			}
		})();
	}

	function send(pcm: ArrayBuffer): void {
		if (state === 'paused') return; // 暂停着：音频不进缓冲（续上后不补发暂停那段）
		const n = outboxPush(pcm);
		if (state === 'open' && socket && socket.readyState === WS_OPEN) {
			try {
				socket.send(pcm);
				lastSendAt = Date.now();
			} catch {
				/* 掉线也没关系：条目已在 outbox 里（n 记着），重连补发 */
			}
		}
		void n;
	}

	function onMessage(fn: (raw: string) => void): void {
		cb = fn;
	}

	function close(): void {
		if (state === 'closed') return;
		stopKeepalive();
		gen += 1; // 之后旧 socket 的一切回调都丢
		const ws = socket;
		socket = null;
		outbox.length = 0;
		rcToken = null; // 用户下课 = 流真的结束，别让迟到的重连续接一条死流
		rcUrl = null;
		lostAt = 0;
		setState('closed');
		try {
			ws?.close(); // 默认 1000 = Soniox 语义「正常结束流」，这里要保持
		} catch {
			/* ignore */
		}
	}

	/**
	 * 丢掉这条流、新开一条（2026-11-30 复读环）：Soniox 生成式解码器会陷入自我强化的复读
	 * （同一条流里越来越多单独一句 "Yeah."），只有新 key + 新流能清掉解码器状态。
	 *
	 * 与 `close()` 的区别只在「之后还要不要接着上课」：这里不把状态落到 `closed`，而是直接开新流。
	 * 顺序有意：
	 * 1. 旧 socket 用 **1000** 关 —— 官方语义「流结束」，这就是我们想要的：这条坏流丢掉，
	 *    它手上的续接凭证也一并不作数（不能再用 4000，那是「废弃连接、等着续接」）；
	 * 2. 作废 rcToken / rcUrl（`scheduleReconnect` 见 `canResume()` = false → 只能走 `startOnce()`）；
	 * 3. **清空 outbox** —— 旧流的音频绝不能补发进新流（会出重复字）；
	 * 4. `gen += 1`：旧 socket 迟到的 message / close 回调全部失效（否则它的 onclose 会把
	 *    新流的状态改成 reconnecting、再排一次重连）。
	 */
	function restart(): void {
		if (isStopped()) return; // 已经死透 / 下课了 / 暂停着：没什么可重开的
		const prev = state;
		stopKeepalive();
		gen += 1;
		const ws = socket;
		socket = null;
		outbox.length = 0;
		rcToken = null;
		rcUrl = null;
		try {
			ws?.close(1000); // 结束流（不是废弃连接）
		} catch {
			/* 假实现 / 已关的连接不认参数也无所谓 */
		}
		// 刚开课前（idle / connecting）重开不算「掉线」：别把界面推到 reconnecting
		setState(prev === 'open' ? 'reconnecting' : 'connecting');
		openedAt = 0;
		void startOnce().catch(() => {
			if (isStopped()) return;
			setState('reconnecting');
			scheduleReconnect();
		});
	}

	/**
	 * 暂停：先把状态落到 paused（之后 send 丢帧、重连循环 / 迟到的 onclose 都不再连），
	 * 流还开着就发 `{"type":"finalize"}`、等 `<fin>`（最多 `finalizeWaitMs`），这段时间的识别消息照常交给 core；
	 * 然后用 1000 结束这条流（Soniox 语义：流结束 = 停止计费），作废续接凭证、清空待补发音频。
	 */
	function pause(): Promise<void> {
		if (isStopped()) return pausing ?? Promise.resolve();
		pausing = runPause().finally(() => {
			pausing = null;
		});
		return pausing;
	}

	async function runPause(): Promise<void> {
		const ws = socket;
		pauseEpoch += 1;
		reconnecting = false; // 旧循环看到纪元变了会自己退出；这里放开，续上后要重连能再排
		const live = state === 'open' && ws !== null && ws.readyState === WS_OPEN && streamLive;
		setState('paused');
		stopKeepalive();
		if (live && ws) {
			try {
				ws.send(JSON.stringify({ type: 'finalize' }));
				await new Promise<void>((resolve) => {
					const t = setTimeout(resolve, finalizeWaitMs);
					finWaiter = () => {
						clearTimeout(t);
						resolve();
					};
				});
			} catch {
				/* 发不出去：手上那半句交给调用方的 flush */
			} finally {
				finWaiter = null;
			}
		}
		if (state !== 'paused') {
			// 等的时候被 close() 了：close 自己会关当前 socket；这条是暂停前捕获的，保险再关一次
			try {
				ws?.close(1000);
			} catch {
				/* 已经关了 */
			}
			return;
		}
		gen += 1; // 旧 socket 迟到的消息 / 关闭一律作废
		socket = null;
		openedAt = 0;
		outbox.length = 0;
		pendingPings.clear();
		dropResume();
		lostAt = 0;
		try {
			ws?.close(1000);
		} catch {
			/* 已经关了 */
		}
	}

	function resume(): void {
		// 收口还没做完：排在它后面（不然新流开起来、旧流没关，暂停前没确认的音频还会被新流补发）
		if (pausing) {
			void pausing.then(resume);
			return;
		}
		if (state !== 'paused') return;
		attempts = 0;
		// 新流的 0 ms = 续上后第一帧在本课的位置（outbox 已空 → posMs）：暂停那段不占时间轴
		void startOnce().catch(() => {
			if (isStopped()) return;
			setState('reconnecting');
			scheduleReconnect();
		});
	}

	const client: AsrClient = {
		send,
		onMessage,
		close,
		restart,
		pause,
		resume,
		get state() {
			return state;
		},
	};

	// 构造即连；首次失败也算一次退避（与 S2 的 `connect(false)` 不同：S2 由页面按钮触发重连）
	void startOnce().catch(() => {
		if (isStopped()) return;
		setState('reconnecting');
		scheduleReconnect();
	});

	return client;
}
