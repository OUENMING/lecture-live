// 「没听懂」标记的序号换算（纯函数）。上课页里句子的 id 是**页内**句号（从 1 起）；
// 接回过的课（刷新 / 断开后重进同一节）页内句号要加 `base`（刷新前那页已有的句数 = seq_base）才是
// 服务端 / 本机库 / 课后页认的序号。标记存的永远是**整节课**的序号（env.marksOf / saveMarks）。

/**
 * 接回时：存着的整节标记里，哪些落在刷新前那页、而且那句读回来了 → 返回它们的**页内**句号。
 * `restored` 是读回来的那些句子的页内句号（刷新前那页 seq − base）。
 */
export function priorMarks(saved: readonly number[], base: number, restored: ReadonlySet<number>): number[] {
	return saved.filter((x) => x <= base && restored.has(x - base)).map((x) => x - base);
}

/**
 * 点一下标记之后要存的整节标记：
 * ① 刷新前那页的旧标记（≤ base）—— 屏幕上看得到的那几句以屏幕为准，看不到的（没读回来）原样留着；
 * ② 屏幕上现在标着的（页内句号）加上 base。
 */
export function mergeMarks(
	saved: readonly number[],
	base: number,
	onScreen: (pageId: number) => boolean,
	pageMarks: readonly number[]
): number[] {
	const kept = base ? saved.filter((x) => x <= base && !onScreen(x - base)) : [];
	return [...kept, ...pageMarks.map((id) => id + base)];
}
