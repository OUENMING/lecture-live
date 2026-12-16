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
	// 2026-12-02 线上：Soniox 吐的是 "Mm-hm."（一个 m），原表没有 → 50 句全排队去翻译
	'mm-hm': '嗯。',
	'mm hmm': '嗯。',
	mhm: '嗯。',
	hm: '嗯。',
	'uh-huh': '嗯。'
};

/** 整句是附和词 → 本地中文；否则 `null`（照常排队翻译）。 */
export function fillerZh(en: string): string | null {
	// 问句（"Right?" / "Okay?"）是在问人，「对。」「好。」会译错语气 —— 交给模型
	if (en.includes('?') || en.includes('？')) return null;
	const k = keyOf(en);
	return k && Object.hasOwn(ZH, k) ? ZH[k] : null;
}

const hidden = new Map<string, boolean>();
/**
 * 字幕上不占行的句子：整句只是附和词，问句也算（"Okay?" / "Right?"）。只管**显示**，转写记录 / 下载 / 笔记照留。
 *
 * 为什么（2026-12-02 Owen 实测 + 重放）：Soniox 会在句间停顿里自己补 "Mm-hm." / "Yeah." / "Okay."，
 * 老师没说。同一段录音：线上那条流 3 个、新开流重放 36 个 —— 随流而变、和端点参数无关；
 * 置信度 0.9+、时间戳与真话分不开，识别结果里认不出哪句是补的。夹在每句之间，小窗 4 行一直被顶着跳。
 * 整句附和词本来就没有信息（真说了也只是「好 / 嗯」），所以一律不上屏，比猜哪句是补的稳。
 */
export function isBackchannel(en: string): boolean {
	let v = hidden.get(en);
	if (v === undefined) {
		const k = keyOf(en.replace(/[?？]/g, ''));
		v = !!k && Object.hasOwn(ZH, k);
		if (hidden.size > 2000) hidden.clear();
		hidden.set(en, v);
	}
	return v;
}

const KEYS = Object.keys(ZH);
/**
 * 草稿行用：整句附和词，或者正长成附和词的半截（"Mm" / "All" / "Ok"）。
 * 不先藏的话 "Mm" 草稿先上屏、定稿成 "Mm-hm." 又被藏掉，等于闪一下。
 * 真句子开头撞上（"All of these…" 的 "All"）只是晚几百毫秒出来，多一个词就不再像了。
 */
export function isBackchannelDraft(en: string): boolean {
	if (isBackchannel(en)) return true;
	const k = keyOf(en.replace(/[?？]/g, ''));
	return !!k && KEYS.some((w) => w.startsWith(k));
}

function keyOf(en: string): string {
	return en
		.trim()
		.toLowerCase()
		.replace(/^[\s"'“”‘’.,!?…]+|[\s"'“”‘’.,!?…]+$/g, '')
		// 中间多余空白压成一个："All  right." 也是同一句（"mm-hmm" 这种带连字符的不动）
		.replace(/\s+/g, ' ');
}


const INLINE = new Set(['mm-hm', 'mm-hmm']);
/**
 * 句中被句号隔开、单独成句的「Mm-hm.」「Mm-hmm.」去掉（只这两个；Okay / Right / Yeah 常是真话，不动；问句不动）。
 * 只用于**送翻译**和**上屏**；转写记录里的英文原句不改。整句只有附和词的不归这里管（`fillerZh` / `isBackchannel`）。
 *
 * 为什么（2026-12-16，docs/experiments/fillers-boluo-20261215）：boluo 12-15 那节 Soniox 在老师每个停顿里补
 * "Mm-hm."：整句 129 句之外，句中还夹 377 处，296 句的中文因此出了「嗯哼」。
 * 去掉后什么都不剩（整句就是附和词）→ 原样返回，交给整句那条路。
 */
export function stripInlineBackchannel(en: string): string {
	if (!/mm-hm/i.test(en)) return en;
	const parts = en.match(/[^.!?]+[.!?]+["'”’)\]]*\s*|[^.!?]+$/g);
	if (!parts || parts.length < 2) return en;
	const kept = parts.filter((p) => /[?？]/.test(p) || !INLINE.has(keyOf(p)));
	if (kept.length === parts.length || !kept.length) return en;
	return kept.map((p) => p.trim()).join(' ');
}
