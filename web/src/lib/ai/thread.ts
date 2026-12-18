// lib/ai/thread.ts —— 课后「问」的对话线程，只存本机（Owen 定 ①）。
// 对外：openThreads({indexedDB?, name?}) → ThreadStore { persistent, load(sid), append(sid, msg), clear(sid) }。
// 为什么单开一个库（`cl-hub`）、不往主库 `classlive` 里加表：升主库版本时，别的标签页开着旧版在上课 →
//   新页 open 被 blocked → 主库退回内存，课上字幕不落盘。单开库主库一个字节都不动（总筹 12-16 批，
//   PLAN-ai-hub-v0-slice §8）。「删除我的全部数据」由 store/idb.ts 的 deleteAll 连这个库一起删（HUB_DB_NAME）。
// 打不开（无痕 / 被禁）退回内存实现：本页还能问，关页就没了。
// 消息形状 = R3 parts：用户 {role:'user', text}；助手 {role:'assistant', parts[], found, meta?}。未知 part 只显示文字。
// visual part：问答出图的规格原样存（docs/PLAN-ai-visual-20261217.md）。读回来不预先校验 —— 渲染时 lib/visual 的
//   checkVisual 再验一遍，旧版本 / 不认识的 kind 退成 fallbackText（标题 + 图注），连标题都没有就不显示。

import { HUB_DB_NAME } from '../store/idb';
import type { AskMeta, AskRef } from './ask';
import { visualLabel } from '../visual/registry.ts';

export type ThreadPart =
	| { type: 'text'; text: string; verified: boolean }
	| { type: 'cite'; refs: AskRef[] }
	| { type: 'visual'; spec: unknown };

export type ThreadMessage =
	| { role: 'user'; text: string; at: number }
	| { role: 'assistant'; parts: ThreadPart[]; found: boolean; meta?: AskMeta | null; at: number };

export interface ThreadStore {
	persistent: boolean;
	/** 这一节的全部消息，旧的在前 */
	load(session_id: string): Promise<ThreadMessage[]>;
	append(session_id: string, msg: ThreadMessage): Promise<void>;
	/** 清空这一节的对话 */
	clear(session_id: string): Promise<void>;
}

const STORE = 'threads';
const VERSION = 1;
/** 一节最多留多少条（超了丢最旧的）：线程是给人回看的，不是档案 */
export const THREAD_MAX = 200;

interface Row {
	session_id: string;
	messages: ThreadMessage[];
	updated_at: number;
}

function memoryThreads(): ThreadStore {
	const m = new Map<string, ThreadMessage[]>();
	return {
		persistent: false,
		load: async (sid) => structuredClone(m.get(sid) ?? []),
		append: async (sid, msg) => {
			m.set(sid, [...(m.get(sid) ?? []), structuredClone(msg)].slice(-THREAD_MAX));
		},
		clear: async (sid) => {
			m.delete(sid);
		}
	};
}

function openDb(factory: IDBFactory, name: string): Promise<IDBDatabase> {
	return new Promise((resolve, reject) => {
		let req: IDBOpenDBRequest;
		try {
			req = factory.open(name, VERSION);
		} catch (e) {
			reject(e);
			return;
		}
		req.onupgradeneeded = () => {
			if (!req.result.objectStoreNames.contains(STORE)) req.result.createObjectStore(STORE, { keyPath: 'session_id' });
		};
		req.onsuccess = () => {
			const db = req.result;
			// 别的页要删这个库（「删除我的全部数据」）：让路，不挡着
			db.onversionchange = () => db.close();
			resolve(db);
		};
		req.onerror = () => reject(req.error ?? new Error('打不开 cl-hub'));
		req.onblocked = () => reject(new Error('cl-hub 被其他标签页占用'));
	});
}

function tx<T>(db: IDBDatabase, mode: IDBTransactionMode, body: (st: IDBObjectStore, done: (v: T) => void) => void): Promise<T> {
	return new Promise((resolve, reject) => {
		let out!: T;
		const t = db.transaction(STORE, mode);
		t.oncomplete = () => resolve(out);
		t.onerror = () => reject(t.error ?? new Error('cl-hub 事务失败'));
		t.onabort = () => reject(t.error ?? new Error('cl-hub 事务被中止'));
		body(t.objectStore(STORE), (v) => (out = v));
	});
}

export async function openThreads(opts: { indexedDB?: IDBFactory | null; name?: string; now?: () => number } = {}): Promise<ThreadStore> {
	const factory = opts.indexedDB === undefined ? globalThis.indexedDB : opts.indexedDB;
	const now = opts.now ?? Date.now;
	if (!factory) return memoryThreads();
	let db: IDBDatabase;
	try {
		db = await openDb(factory, opts.name ?? HUB_DB_NAME);
	} catch {
		return memoryThreads();
	}
	return {
		persistent: true,
		load: (sid) =>
			tx<ThreadMessage[]>(db, 'readonly', (st, done) => {
				const r = st.get(sid) as IDBRequest<Row | undefined>;
				r.onsuccess = () => done(r.result?.messages ?? []);
			}),
		append: (sid, msg) =>
			tx<void>(db, 'readwrite', (st, done) => {
				const r = st.get(sid) as IDBRequest<Row | undefined>;
				r.onsuccess = () => {
					const messages = [...(r.result?.messages ?? []), msg].slice(-THREAD_MAX);
					st.put({ session_id: sid, messages, updated_at: now() } satisfies Row);
					done(undefined);
				};
			}),
		clear: (sid) =>
			tx<void>(db, 'readwrite', (st, done) => {
				st.delete(sid);
				done(undefined);
			})
	};
}

/** 一个 part 在历史 / 纯文字里显示成什么：文字原样；图只给「（附图：标题：图注）」；引文不给 */
export function partText(p: ThreadPart): string | null {
	if (p.type === 'text') return p.text;
	if (p.type === 'visual') {
		const t = visualLabel(p.spec);
		return t ? `（附图：${t}）` : null;
	}
	return null;
}

/** 助手消息 → 下一问要带的历史文字（只给文字，不给引文） */
export function historyOf(msgs: ThreadMessage[], max = 4): { role: 'user' | 'assistant'; text: string }[] {
	return msgs.slice(-max).map((m) =>
		m.role === 'user'
			? { role: 'user', text: m.text }
			: { role: 'assistant', text: m.parts.flatMap((p) => partText(p) ?? []).join('\n') }
	);
}
