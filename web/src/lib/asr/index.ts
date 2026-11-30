// lib/asr —— Soniox 连接、重连、临时 key。M1 实现。
// 起点：s2 的 main.js（断线指数退避重连 + 断线期间缓冲补发、15 s keepalive，S2b 自测 26/26）。

export type AsrConn = 'idle' | 'connecting' | 'open' | 'reconnecting' | 'closed' | 'failed';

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
}
