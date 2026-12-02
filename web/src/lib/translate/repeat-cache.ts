// lib/translate/repeat-cache.ts —— 重复句译文复用：同一句话第二次进来时不发请求，直接给上次的中文。
//
// 为什么（2026-12-02）：12-01 一节网页课里 Soniox 陷入复读，2548 句里 1809 句是同一条 "All right."
// （第 7 分钟起每分钟约 100 句），每一句都排队 = 队列 p90 到 92 s。复读环现在由 loop-guard 掐流，
// 但正常课里也有反复出现的短句（"Any questions?" / "All right." / "Okay, next slide."），
// 同一句的译文也一模一样 —— 译过一次就够了。
//
// 只缓存**短句**（≤ maxWords 个词）：长句里换个词意思就变，按规范化键命中会张冠李戴。
// 键用 `normalizeSentence`（与 loop-guard 的「同一句」判据同一份实现，两处口径必须一致）。
// 纯状态机：无 DOM、无定时器，时钟由 `now` 注入，可毫秒级单测。

export interface RepeatCacheOptions {
	/** 墙钟（ms），测试注入；默认 `Date.now` */
	now?: () => number;
	/** 译文保鲜期（ms）；默认 120000 = 2 分钟。过期不返回 */
	ttlMs?: number;
	/** 超过这么多个词的句子不缓存；默认 8 */
	maxWords?: number;
	/** 最多存几句；默认 64（超了丢最早的） */
	size?: number;
}

export interface RepeatCache {
	/** 这句（规范化后）译过且没过期 → 上次的中文；否则 `null` */
	get(en: string): string | null;
	/** 记一句译好的（空串 / 超长 / 空键都不记） */
	put(en: string, zh: string): void;
}

/**
 * 规范化：小写、去掉所有非字母数字、中间只留单个空格。
 * "All right." / "Alright!" / "ALL   RIGHT" → 都是 "all right"（复读环会把同一句的写法抖开）。
 */
export function normalizeSentence(en: string): string {
	const k = en.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
	if (!k) return '';
	// 连写归一：解码器两种写法来回抖，键必须相同（loop-guard 与这里共用）
	return k === 'alright' ? 'all right' : k;
}

/** 缓存键：问句与陈述分开（"Right?" 译「对吧？」、"Right." 译「对。」，语气不同不能互相复用）。 */
function cacheKey(en: string): string {
	const k = normalizeSentence(en);
	if (!k) return '';
	return /[?？]/.test(en) ? `${k}?` : k;
}

interface Entry {
	k: string;
	zh: string;
	t: number;
}

export function createRepeatCache(opts: RepeatCacheOptions = {}): RepeatCache {
	const now = opts.now ?? (() => Date.now());
	const ttlMs = opts.ttlMs ?? 120_000;
	const maxWords = opts.maxWords ?? 8;
	const size = opts.size ?? 64;

	/** 按写入先后（旧的在前）；同一个键重复 put 就挪到后面 */
	const entries: Entry[] = [];

	const drop = (i: number): void => {
		entries.splice(i, 1);
	};

	return {
		get(en: string): string | null {
			const k = cacheKey(en);
			if (!k) return null;
			const i = entries.findIndex((e) => e.k === k);
			if (i < 0) return null;
			const e = entries[i] as Entry;
			if (now() - e.t >= ttlMs) {
				drop(i);
				return null;
			}
			return e.zh;
		},
		put(en: string, zh: string): void {
			const k = cacheKey(en);
			if (!k || !zh) return;
			if (normalizeSentence(en).split(' ').length > maxWords) return;
			const i = entries.findIndex((e) => e.k === k);
			if (i >= 0) entries.splice(i, 1);
			entries.push({ k, zh, t: now() });
			while (entries.length > size) drop(0);
		}
	};
}
