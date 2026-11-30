// lib/after/backfill.ts —— 课后补译：课上没来得及译 / 译失败的句子，到课后页再译一遍（桌面 backfill.py 的网页对应物）。
//
// 为什么有它（2026-11-30 boluo 第 2 节）：定稿翻译排队到 90 s，下课时 258 句还没译，
// 课后页和下载的 Markdown 里这些句子永远是「（这句没译出）」。桌面版下课收尾有补译，网页版没有。
//
// 做法：与课上同一份 prompt（`PromptBuilder.final`，前文取前 5 句英文）、同一个接口（`streamChat`），
// 并发 3；每句失败重试 1 次，再失败就留空（界面照旧显示「没译出」）；整句附和词本地给（filler.ts）。
// ⚠️ 只写本机（`LineStore.fillZh`）：服务端那节课下课后不再收句子（409 session_ended），
//    服务端原文和课后笔记仍是英文为准 —— 笔记本来就从英文生成，不受影响。

import type { Line } from '../store';
import type { PromptBuilder, TermConfig } from '../translate/prompt';
import { TwoLineParser, looksLikeEcho } from '../translate/format';
import { finalMaxTokens, streamChat, type StreamChatOptions } from '../translate/stream';
import { fillerZh } from '../translate/filler';

export interface BackfillDeps {
	prompt: Pick<PromptBuilder, 'final'>;
	endpoint: () => { url: string; headers: Record<string, string> };
	/** 译好一句就落一句（本机 store.fillZh） */
	save: (seq: number, zh: string) => Promise<void>;
	chat?: (opts: StreamChatOptions) => Promise<string>;
	cfg?: TermConfig;
	concurrency?: number;
	/** 每译完 / 放弃一句回调一次（界面画进度） */
	onProgress?: (done: number, total: number) => void;
	signal?: AbortSignal;
}

export interface BackfillResult {
	total: number;
	filled: number;
	failed: number;
}

/** 需要补译的：有英文、没中文 */
export function needsBackfill(lines: readonly Line[]): Line[] {
	return lines.filter((l) => l.en.trim() && !l.zh.trim());
}

export async function backfill(lines: readonly Line[], deps: BackfillDeps): Promise<BackfillResult> {
	const todo = needsBackfill(lines);
	const res: BackfillResult = { total: todo.length, filled: 0, failed: 0 };
	if (!todo.length) return res;
	const chat = deps.chat ?? streamChat;
	const bySeq = [...lines].sort((a, b) => a.seq - b.seq);
	const idx = new Map(bySeq.map((l, i) => [l.seq, i]));
	let next = 0;
	let done = 0;

	const one = async (l: Line): Promise<string> => {
		const local = fillerZh(l.en);
		if (local !== null) return local;
		const i = idx.get(l.seq) ?? 0;
		const context = bySeq.slice(Math.max(0, i - 5), i).map((x) => x.en);
		for (let attempt = 0; attempt < 2; attempt++) {
			if (deps.signal?.aborted) return '';
			try {
				const prompt = await deps.prompt.final(l.en, context, deps.cfg);
				const { url, headers } = deps.endpoint();
				const parser = new TwoLineParser(() => {});
				await chat({ url, headers, prompt, maxTokens: finalMaxTokens(l.en), signal: deps.signal, onDelta: (d) => parser.feed(d) });
				const zh = parser.result(l.en).zh.trim();
				if (zh && !looksLikeEcho(zh, l.en)) return zh;
			} catch {
				/* 再试一次；还不行就留空 */
			}
		}
		return '';
	};

	const worker = async (): Promise<void> => {
		while (next < todo.length && !deps.signal?.aborted) {
			const l = todo[next++];
			const zh = await one(l);
			if (zh) {
				try {
					await deps.save(l.seq, zh);
					res.filled++;
				} catch {
					res.failed++;
				}
			} else res.failed++;
			done++;
			deps.onProgress?.(done, todo.length);
		}
	};
	const n = Math.max(1, Math.min(deps.concurrency ?? 3, todo.length));
	await Promise.all(Array.from({ length: n }, worker));
	return res;
}
