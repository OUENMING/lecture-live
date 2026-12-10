// lib/translate/local-mt.ts —— 浏览器自带的本机翻译（Translator API）：只在云端翻译这句放弃了的时候兜底。
// 对外：`createLocalMt()` → `probe()` / `enable()` / `translate(en)`。永不抛错：拿不到就回 null，调用方照旧显示英文。
//
// 为什么只当兜底（2026-12-10 实测，docs/design/redesign-20261208/RESEARCH-frontier-supplement-20261209.md ③）：
//   Edge 158 每句 35 ms，但专业词和口语碎句常错（final → 「决赛」、否定整个丢掉），不配和 DeepSeek 定稿同台。
// API 约束（developer.chrome.com/docs/ai/translator-api，抓取 12-10）：
//   - 只有桌面 Chrome 138+ / Edge 148+；Web Worker 里没有 → 只能在页面主线程用（本模块就在主线程）。
//   - 语言包第一次要下载，而 `availability` 是 downloadable / downloading 时 `create()` 必须在用户点击里调
//     （否则 NotAllowedError）→ 由界面上的「用本机机翻」按钮调 `enable()`；已经下好（available）就不用点。
//   - 请求按顺序执行：本模块自己串成一条链，免得并发调用互相排队还各自超时。

/** 浏览器 `Translator` 全局的最小形状（便于测试注入假的）。 */
export interface TranslatorApi {
	availability(o: { sourceLanguage: string; targetLanguage: string }): Promise<string>;
	create(o: { sourceLanguage: string; targetLanguage: string }): Promise<{ translate(text: string): Promise<string>; destroy?(): void }>;
}

/** unsupported = 浏览器没这个 API；unavailable = 有 API 但这对语言用不了；downloadable = 要点一下下载；ready = 能直接译 */
export type MtState = 'unsupported' | 'unavailable' | 'downloadable' | 'ready';

export interface LocalMt {
	/** 现在能不能用（不下载、不需要点击） */
	probe(): Promise<MtState>;
	/** 必须在用户点击的处理函数里同步调起：下载语言包并建好翻译器。成功 = true */
	enable(): Promise<boolean>;
	/** 已就绪才译；没就绪 / 出错 / 超时 / 空结果 → null */
	translate(en: string): Promise<string | null>;
	dispose(): void;
}

/** 单句超时：本机模型实测 p90 61 ms，给到 3 s 仍没回就当坏了（别让一句挂住后面的链）：这个实例销毁、下一句重建 */
export const MT_TIMEOUT_MS = 3000;
/**
 * 建翻译器（含第一次下载约 80 MB 语言包）的上限。Edge 158 语言包已在时 create 10.7 s；下载卡住时
 * 浏览器可能一直不 settle —— 不设上限，串行链和「正在下载」横幅会永远挂着（OCR 12-10）。
 */
export const MT_CREATE_TIMEOUT_MS = 90_000;

export function createLocalMt(opts: { api?: TranslatorApi | null; source?: string; target?: string } = {}): LocalMt {
	const api: TranslatorApi | null =
		opts.api !== undefined ? opts.api : ((globalThis as { Translator?: TranslatorApi }).Translator ?? null);
	const pair = { sourceLanguage: opts.source ?? 'en', targetLanguage: opts.target ?? 'zh' };
	let tr: Awaited<ReturnType<TranslatorApi['create']>> | null = null;
	let creating: Promise<boolean> | null = null;
	let chain: Promise<unknown> = Promise.resolve();
	let closed = false;

	const avail = async (): Promise<string> => {
		if (!api || typeof api.availability !== 'function') return 'unsupported';
		try {
			return await api.availability(pair);
		} catch {
			return 'unavailable';
		}
	};

	/** 销毁一个实例（吞掉错误：可能早已坏了） */
	const kill = (t: { destroy?(): void } | null): void => {
		try {
			t?.destroy?.();
		} catch {
			/* 已经没了 */
		}
	};

	const build = (): Promise<boolean> =>
		(creating ??= (async () => {
			let timer: ReturnType<typeof setTimeout> | undefined;
			try {
				if (!api) return false;
				// 同步调起 create()（用户激活只在这个任务里有效），再和上限赛跑
				const made = api.create(pair);
				const t = await Promise.race([
					made,
					new Promise<null>((r) => (timer = setTimeout(() => r(null), MT_CREATE_TIMEOUT_MS)))
				]);
				if (!t) {
					// 超时：晚到的实例不再用，到了就销毁
					void made.then(kill, () => {});
					return false;
				}
				if (closed) {
					kill(t); // dispose 之后才建好：别复活
					return false;
				}
				tr = t;
				return true;
			} catch {
				return false;
			} finally {
				clearTimeout(timer);
				creating = null;
			}
		})());

	return {
		async probe() {
			if (tr) return 'ready';
			const a = await avail();
			if (a === 'available') return 'ready';
			if (a === 'downloadable' || a === 'downloading') return 'downloadable';
			return a === 'unsupported' ? 'unsupported' : 'unavailable';
		},
		enable() {
			if (tr) return Promise.resolve(true);
			// 不先 await availability：点击带来的「用户激活」要在同一个任务里交给 create()
			return build();
		},
		translate(en) {
			const text = en.trim();
			if (!text || closed) return Promise.resolve(null);
			const run = async (): Promise<string | null> => {
				if (!tr) {
					// 已经下好的语言包不需要点击：直接建
					if ((await avail()) !== 'available' || !(await build())) return null;
				}
				const t = tr;
				if (!t) return null;
				let timer: ReturnType<typeof setTimeout> | undefined;
				let timedOut = false;
				try {
					const out = await Promise.race([
						t.translate(text),
						new Promise<null>((r) => (timer = setTimeout(() => ((timedOut = true), r(null)), MT_TIMEOUT_MS)))
					]);
					if (timedOut) {
						// 实例卡住了（请求按序执行，后面每句都会排在它后面白等）：换一个
						if (tr === t) tr = null;
						kill(t);
						return null;
					}
					return typeof out === 'string' && out.trim() ? out.trim() : null;
				} catch {
					return null;
				} finally {
					clearTimeout(timer);
				}
			};
			const p = chain.then(run, run);
			chain = p.catch(() => null);
			return p;
		},
		dispose() {
			closed = true;
			kill(tr);
			tr = null;
		}
	};
}
