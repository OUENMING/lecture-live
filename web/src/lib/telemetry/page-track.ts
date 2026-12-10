// lib/telemetry/page-track.ts —— 上课页以外的页面（首页、笔记库、一些事儿）记遥测的小出口。
// 规矩（owen-60 12-10）：页面埋点只带计数 / 开关 / 类型，不带课名、标题、字幕原文。
// 所以字段在这里过一遍 safeData：数字、布尔照收；字符串只收「小写短标识」（路由、版号、动作名），
// 课号（大写）、中文、带空格的句子一律丢掉 —— 调用方写错字段也漏不出去。
// 第一次 track 才建发送器（不开页面就不发），每条记完立刻 flush；离开页面调 stop()。
import { createTelemetry, type Telemetry } from './index';

/** 页面埋点的全部事件名（tests/telemetry/page-track.test.ts 核对：每个都真有地方发，页面里发的也都在这张表上） */
export const PAGE_EVENTS = [
	'wn_click', // 更新弹窗 / 首页更新记录里点「去看看 →」{ ver, href, where: popup|notes }
	'library_view', // 进笔记库 { courses, loose, sessions, server_err, local_err }
	'library_search', // 搜索停手 1.2 s { len, hits }
	'library_file', // 归课 { via: server|pick|hint, n, ok }
	'library_hint_no', // 课页顶建议点「不是」{ n, ok }
	'duties_view', // 进一些事儿 { kept, undecided, err }
	'duty_decide', // 记下 / 改成 X / 不用记 { action: keep|ignore, alt, left, ok }
	'duty_ics' // 加进日历 { ok }
] as const;

export type PageValue = number | boolean | string;

const SLUG = /^[a-z0-9_./-]{1,32}$/;

/** 只留下能进遥测的字段（见文件头） */
export function safeData(data: Record<string, unknown>): Record<string, PageValue> {
	const out: Record<string, PageValue> = {};
	for (const [k, v] of Object.entries(data)) {
		if (typeof v === 'boolean' || (typeof v === 'number' && Number.isFinite(v))) out[k] = v;
		else if (typeof v === 'string' && SLUG.test(v)) out[k] = v;
	}
	return out;
}

export type PageTracker = {
	track(type: string, data?: Record<string, unknown>): void;
	stop(): void;
};

export function pageTracker(make: () => Telemetry = () => createTelemetry()): PageTracker {
	let tel: Telemetry | null = null;
	return {
		track(type, data = {}) {
			try {
				tel ??= make();
				tel.track(type, safeData(data));
				void tel.flush();
			} catch {
				/* 遥测出错不挡界面 */
			}
		},
		stop() {
			tel?.stop();
			tel = null;
		}
	};
}
