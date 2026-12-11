// lib/asr —— Soniox 连接、重连、临时 key。M1 实现。
// 起点：s2 的 main.js（断线指数退避重连 + 断线期间缓冲补发、15 s keepalive，S2b 自测 26/26）。

/** paused = 用户点了暂停：流已结束、不重连、不发音频；`resume()` 后新开一条流（2026-12-11） */
export type AsrConn = 'idle' | 'connecting' | 'open' | 'reconnecting' | 'paused' | 'closed' | 'failed';

export interface AsrClient {
	/** 帧进 */
	send(pcm: ArrayBuffer): void;
	/** 原始消息出（原样交给 core，不在 JS 里解析 token） */
	onMessage(cb: (raw: string) => void): void;
	readonly state: AsrConn;
	close(): void;
	/**
	 * 丢掉当前这条流、新开一条（复读环自愈用）。
	 *
	 * 与 `close()` 的区别：`close()` 是下课，流真的结束；`restart()` 是「这条流坏了，换一条」，
	 * 调用方（`LiveSession`）之后照常继续推音频。实现负责结束旧流、作废旧凭证、清空待补发音频，
	 * 然后新开一条流。可选：没有实现这条能力的客户端（磁带回放等）不必提供。
	 */
	restart?(): void;
	/**
	 * 暂停（2026-12-11 Owen 要的「暂停整条链路、再点续上」）：把手上的音频收口成定稿 → 结束这条流 → 不重连。
	 * Soniox 按流的**整段时长**计费，暂停期间连接开着（ping / keepalive）也照收（官方 keepalive 页、Web SDK pause 一节），
	 * 所以暂停 = 真的关流，不是挂着不发。resolve 时最后一批定稿已经交给 onMessage 了（最多等约 1.5 s）。
	 */
	pause?(): Promise<void>;
	/** 暂停后续上：领新 key、新开一条流；时间轴接着暂停前（暂停那段不占时间）。不在暂停就什么都不做 */
	resume?(): void;
}
