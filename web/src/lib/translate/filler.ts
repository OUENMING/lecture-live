// lib/translate/filler.ts —— 整句只是附和词（"Yeah." / "Okay." / "Um."）时本地给中文，不发请求。
//
// 为什么（2026-11-30 boluo 第 2 节）：Soniox 实况冒出 528 句单独的 "Yeah."（占 1032 行的一半，
// 用同一份录音重放复现不了，根因未定），定稿翻译是**串行**的，每句 ~1 s，句子来得比译得快 →
// 排队 60–90 s，258 句到下课都没译完。这些整句附和词译出来本来也就是「是的 / 嗯」，
// 本地给同样的结果：译文不变，队列不再被它们堵死。
//
// 只认**整句**完全是下表里的一个词（大小写、首尾标点、空白不计）；句子里夹着的附和词不动。
// 不进前文窗口（context）：前文是给模型看上下文的，几百个 "Yeah." 只会挤掉真内容。

// 2026-12-02：加上 "All right." / "Alright." —— 12-01 那节课 Soniox 复读吐的正是这句
// （2548 句里 1809 句），而这里原来没有它，一句没被本地化，全排队去翻译。
// 注意 "all right" 中间有空格：查表前会把连续空白压成单个空格，首尾标点本来就去掉了。

const ZH: Record<string, string> = {
	yeah: '是的。',
	yes: '是的。',
	yep: '是的。',
	yup: '是的。',
	okay: '好。',
	ok: '好。',
	right: '对。',
	'all right': '好。',
	alright: '好。',
	uh: '呃。',
	um: '嗯。',
	uhm: '嗯。',
	hmm: '嗯。',
	mm: '嗯。',
	'mm-hmm': '嗯。',
	'uh-huh': '嗯。'
};

/** 整句是附和词 → 本地中文；否则 `null`（照常排队翻译）。 */
export function fillerZh(en: string): string | null {
	// 问句（"Right?" / "Okay?"）是在问人，「对。」「好。」会译错语气 —— 交给模型
	if (en.includes('?') || en.includes('？')) return null;
	const k = en
		.trim()
		.toLowerCase()
		.replace(/^[\s"'“”‘’.,!?…]+|[\s"'“”‘’.,!?…]+$/g, '')
		// 中间多余空白压成一个："All  right." 也是同一句（"mm-hmm" 这种带连字符的不动）
		.replace(/\s+/g, ' ');
	if (!k) return null;
	return Object.hasOwn(ZH, k) ? ZH[k] : null;
}
