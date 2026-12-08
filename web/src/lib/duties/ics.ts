// lib/duties/ics.ts —— 「一些事儿」→ .ics 日历文件（RFC 5545，iOS / macOS / Outlook /
// 国内日历都能导入，不依赖 Google）。`icsFor(item, { course, now })` → 字符串；没日期 → null。
// ⚠️ 全是纯文本模板：不联网、不调模型、`now` 可注入（测试确定性）。
// 细节：CRLF 行尾；文本转义（\\ ; , 换行）；75 **字节**折行（UTF-8 不切断字符）；
//   没时间 = 全天事件；有时间 = 浮动本地时间（不写 TZID —— 用户导入到哪个日历就按那个时区显示），
//   默认持续 1 小时；UID 固定 `<id>@class.bldcam.page`（同一件事重复导入会覆盖，不堆重复）。

/** summary.json duties 的一条（契约 §5，2026-12-08） */
export interface DutyItem {
	id: string;
	type: string;
	title: string;
	quote: string;
	quote_kind: string;
	date: string;
	time: string;
	inferred: boolean;
	phrase: string;
	undecided: boolean;
}

export interface IcsOptions {
	course?: string;
	/** DTSTAMP 用（默认现在）；测试注入固定值 */
	now?: Date;
}

const CRLF = '\r\n';
const stampOf = (now: Date): string =>
	`${now.toISOString().replace(/[-:]/g, '').slice(0, 15)}Z`;

/** RFC 5545 文本转义：反斜杠、分号、逗号；换行写成字面 `\\n` */
const escapeText = (s: string): string =>
	String(s ?? '').replace(/\\/g, '\\\\').replace(/;/g, '\\;')
		.replace(/,/g, '\\,').replace(/\r?\n/g, '\\n');

/** 75 字节折行（RFC 5545 §3.1）：续行以一个空格开头；按 UTF-8 字节数、绝不切断多字节字符。
 * ⚠️ 逐**字符**迭代（不是逐字节）—— 在多字节的续字节上判断边界会把字符切开。 */
export function foldLine(line: string): string {
	const enc = new TextEncoder();
	if (enc.encode(line).byteLength <= 75) return line;
	const chunks: string[] = [];
	let cur = '';
	let curBytes = 0;
	let first = true;
	for (const ch of line) {
		const size = enc.encode(ch).byteLength;
		const cap = first ? 75 : 74;      // 续行首那个空格占 1 字节
		if (curBytes + size > cap) {
			chunks.push(cur);
			cur = ' ';
			curBytes = 1;
			first = false;
		}
		cur += ch;
		curBytes += size;
	}
	chunks.push(cur);
	return chunks.join(CRLF);
}

const ymd = (d: string): string => d.replace(/-/g, '');

/** `2026-12-09` + `1` 天 → `2026-12-10`（UTC 算术，纯日期加减） */
const datePlus = (d: string, n: number): string => {
	const t = new Date(`${d}T00:00:00Z`);
	t.setUTCDate(t.getUTCDate() + n);
	return t.toISOString().slice(0, 10);
};

/** `18:00` → `180000`；形状不对 → null（当全天处理） */
const hms = (time: string): string | null => {
	const m = /^(\d{1,2}):(\d{2})$/.exec(String(time ?? '').trim());
	if (!m) return null;
	const h = Number(m[1]);
	if (h > 23 || Number(m[2]) > 59) return null;
	return `${String(h).padStart(2, '0')}${m[2]}00`;
};

/** 「一些事儿」一条 → 整份 .ics 文件内容；**没日期不生成**（返回 null）。 */
export function icsFor(item: DutyItem, opts: IcsOptions = {}): string | null {
	const date = String(item?.date ?? '');
	if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || Number.isNaN(new Date(`${date}T00:00:00Z`).getTime())) {
		return null;
	}
	const title = String(item?.title ?? '').trim();
	const quote = String(item?.quote ?? '').trim();
	const course = String(opts.course ?? '').trim();
	const t = hms(item?.time);
	const start = t ? `${ymd(date)}T${t}` : ymd(date);
	const plus = t ? hoursLater(date, t) : null;
	const end = plus
		? `${ymd(plus.date)}T${plus.hms}`             // 默认 1 小时（23:30 会进位到次日）
		: ymd(datePlus(date, 1));                     // 全天：DTEND 不含当天（RFC 排他）
	const description = [course, quote].filter(Boolean).join('\n');
	const lines = [
		'BEGIN:VCALENDAR',
		'VERSION:2.0',
		'PRODID:-//ClassLive//Web//CN',
		'CALSCALE:GREGORIAN',
		'BEGIN:VEVENT',
		`UID:${item.id}@class.bldcam.page`,
		`DTSTAMP:${stampOf(opts.now ?? new Date())}`,
		t ? `DTSTART:${start}` : `DTSTART;VALUE=DATE:${start}`,
		t ? `DTEND:${end}` : `DTEND;VALUE=DATE:${end}`,
		`SUMMARY:${escapeText(title || quote || '课堂事项')}`,
		...(description ? [`DESCRIPTION:${escapeText(description)}`] : []),
		'END:VEVENT',
		'END:VCALENDAR'
	];
	return lines.map(foldLine).join(CRLF) + CRLF;
}

/** `("2026-12-09", "230000")` → `{date:"2026-12-10", hms:"000000"}`：默认 1 小时，跨天进位 */
const hoursLater = (date: string, t: string): { date: string; hms: string } => {
	const h = Number(t.slice(0, 2)) + 1;
	return h > 23
		? { date: datePlus(date, 1), hms: `00${t.slice(2)}` }
		: { date, hms: `${String(h).padStart(2, '0')}${t.slice(2)}` };
};
