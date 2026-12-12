// lib/after/backfill-session.ts —— 课后页的「补译这一节」：把 backfill.ts（纯翻译逻辑）接到真依赖上。
// 术语与上课页同一套：这节的个人术语快照优先（课名当时可能还没定），没有就按课名取；再加同课共享池。
// 翻译走同一个出口（Worker 的 /v1/chat/completions，同一套请求头），提示词由 Pyodide 里的 prompt_core 拼，用完就关。
// 译好一句落一句（本机 store.fillZh），再告诉界面（onSaved）。网络 / 术语出错都不抛：术语拉不到就不带术语。
import { api, apiBase, headers } from '../api';
import { sessionTermsOf } from '../env';
import type { LineStore, Line, SessionMeta } from '../store';
import { mergeForContext, termsForClass } from '../terms/cloud';
import { createPrompt } from '../translate';
import { backfill, type BackfillResult } from './backfill';

async function termsFor(m: SessionMeta): Promise<string[]> {
	try {
		const pulled = await termsForClass(api, m.course);
		const snap = sessionTermsOf(m.session_id);
		const personal = snap.trim() ? snap.split('\n').filter((x) => x.trim()) : pulled.personal;
		return mergeForContext(personal, pulled.shared);
	} catch {
		return []; // 没术语也照样补
	}
}

export async function backfillSession(p: {
	store: Pick<LineStore, 'fillZh'>;
	meta: SessionMeta;
	lines: readonly Line[];
	onSaved: (seq: number, zh: string) => void;
	onProgress: (done: number, total: number) => void;
}): Promise<BackfillResult> {
	const prompt = createPrompt();
	try {
		const terms = await termsFor(p.meta);
		return await backfill(p.lines, {
			prompt,
			endpoint: () => ({ url: `${apiBase()}/v1/chat/completions`, headers: headers() }),
			cfg: terms.length ? { terms } : undefined,
			save: async (seq, zh) => {
				await p.store.fillZh(p.meta.session_id, seq, zh);
				p.onSaved(seq, zh);
			},
			onProgress: p.onProgress
		});
	} finally {
		prompt.dispose();
	}
}
