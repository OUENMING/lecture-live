// lib/course/naming.ts —— 用户给的名字拆「课 + 讲次」、从转录里听「课上念过的课号」（纯函数）。
// 产品行为（PLAN-web-course-match-20261208「已定的产品行为」）：
//   用户输入带讲次的名字（FE L10.1 / FE 9.2 / ECON10770 Lecture 5 / Week 3 / 第3讲）→ 归到课，
//   讲次留作这节的副标题，不丢；IFRS 18 这种「名字本身就是数字结尾」的不能剥。
//   建议名的优先级：课上念过的课号 > 第一个章节标题。

/** 拆出来的名字：course 可能是空串（整段都是讲次，如「第3讲」），lecture 匹配原文数字（如 '10.1'） */
export interface StrippedName {
	course: string;
	lecture: string | null;
}

/** 「讲次」标记的各形态；挨个试，命中即拆。顺序：中文 → Week → Lecture → L → 裸小数。 */
const PATTERNS: RegExp[] = [
	// 第3讲 金融 / 金融 第3讲
	[/^第(\d+)讲\s*(.*)$/, (_, n: string, c: string) => [c.trim(), n]],
	[/^(.*?)\s*第(\d+)讲$/, (_, c: string, n: string) => [c.trim(), n]],
	// Week 3 Microeconomics / Microeconomics Week 3（课名可缺：'Week 3' 也算讲次）
	[/^week\s+(\d+)(?:\s+(.+))?$/i, (_, n: string, c?: string) => [c?.trim() ?? '', n]],
	[/^(.+?)\s+week\s+(\d+)$/i, (_, c: string, n: string) => [c.trim(), n]],
	// Lecture 5 Micro / ECON10770 Lecture 5（整数也要剥：有 Lecture 这个词作证）
	[/^lec(?:ture)?\s+(\d+(?:\.\d+)?)(?:\s+(.+))?$/i, (_, n: string, c?: string) => [c?.trim() ?? '', n]],
	[/^(.+?)\s+lec(?:ture)?\s+(\d+(?:\.\d+)?)$/i, (_, c: string, n: string) => [c.trim(), n]],
	// FE L10.1（L 是讲次标记；L 与数字之间可无空格）
	[/^(.+?)\s+l\s*(\d+(?:\.\d+)?)$/i, (_, c: string, n: string) => [c.trim(), n]],
	// FE 9.2 / IE3 9.1（裸小数 = 讲次）；纯整数不剥——IFRS 18 是课名不是讲次
	[/^(.+?)\s+(\d+\.\d+)$/, (_, c: string, n: string) => [c.trim(), n]]
] as RegExp[];

/**
 * 拆「课 + 讲次」。没有讲次标记 → {course: 原名, lecture: null}，一个字符都不动。
 * 判据（表驱动测试钉住）：FE L10.1 / FE 9.2 / IE3 9.1 / ECON10770 Lecture 5 /
 * Week 3 Microeconomics / 第3讲 金融 要剥；IFRS 18 不剥。
 */
export function stripLecture(name: string): StrippedName {
	const s = name.trim();
	if (!s) return { course: '', lecture: null };
	for (const [rx, pick] of PATTERNS) {
		const m = s.match(rx);
		if (m) {
			const [course, lecture] = pick(...(m as unknown as string[]));
			return { course, lecture };
		}
	}
	return { course: s, lecture: null };
}

/** 课上念过的课号：归一后带出现次数，次数降序、平手课号升序 */
export interface HeardCode {
	code: string;
	count: number;
}

// 课号形态：≥2 个字母（首字母大写，避开 "page 10770" 这类小写噪声）+ 可选空格 + 4–6 位数字。
// 抓宽了不怕——它只给「建议名」排序用，最终名字用户确认。
const CODE = /\b([A-Z][A-Za-z]{1,4})\s?(\d{4,6})\b/g;

/** 从整节英文句里数课上念过的课号（ECON10770 / ECON 10770 / BUSI 3193 都算同一个码） */
export function heardCode(lines: readonly string[]): HeardCode[] {
	const count = new Map<string, number>();
	for (const line of lines) {
		for (const m of line.matchAll(CODE)) {
			const code = (m[1] + m[2]).toUpperCase();
			count.set(code, (count.get(code) ?? 0) + 1);
		}
	}
	return [...count.entries()]
		.map(([code, c]) => ({ code, count: c }))
		.sort((a, b) => b.count - a.count || (a.code < b.code ? -1 : a.code > b.code ? 1 : 0));
}
