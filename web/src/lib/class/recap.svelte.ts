// 课前回顾：有课名按课名找上一节；没课名按上课时间猜（同星期几、同时段、这门课已上过 ≥2 节），
// 猜不出就不显示 —— 猜错比不猜更伤（RESEARCH-reminders-20261209 #7）。只在字幕出来前占舞台，
// 第一句出来就让位（整块换成字幕，不做淡出，免得和字幕的 FLIP 叠在一起），之后在侧栏「实时总结」顶上能再打开。
import { api } from '#lib/api/index.ts';
import { getRecap } from '#lib/api/web-duties.ts';
import { card as recapCard, type RecapCard } from '#lib/recap/card.ts';
import { confidentCourse, scheduleMatches } from '#lib/course/schedule.ts';
import { todayIso } from '#lib/time.ts';

export type RecapView = { card: RecapCard; date: string; guessed: boolean };

/** 找上一节的回顾卡；没有 / 拿不到 / 卡是空的都返回 null（回顾是加分项，字幕不受影响） */
export async function findRecap(courseRaw: string, now = Date.now()): Promise<RecapView | null> {
	try {
		let name = courseRaw;
		let guessed = false;
		if (!name) {
			const { sessions } = await api.listSessions({ limit: 50 });
			const past = sessions.map((x) => ({ course: x.course, started_at: Date.parse(x.created_at) }));
			name = confidentCourse(scheduleMatches(past, now)) ?? '';
			guessed = true;
		}
		if (!name) return null;
		const hit = await getRecap(name);
		if (!hit) return null;
		const c = recapCard(hit.recap, { day: todayIso(now) });
		if (!c.points.length && !c.duties.length && !c.open.length) return null;
		return { card: { ...c, course: name }, date: hit.date || c.date, guessed };
	} catch {
		return null;
	}
}

/** 这一页的回顾：舞台上那张大的和侧栏里那张小的共用一份（点开的要点两边一致） */
export class Recap {
	view = $state<RecapView | null>(null);
	/** 点了「收起 / 不是这门」：这节课不再显示 */
	dismissed = $state(false);
	/** 哪几个要点点开了答案 */
	revealed = $state<Record<number, boolean>>({});
	#tried = false;

	readonly visible = $derived(!!this.view && !this.dismissed);

	/** 每页只找一次 */
	load(courseRaw: string) {
		if (this.#tried) return;
		this.#tried = true;
		void findRecap(courseRaw).then((v) => (this.view = v));
	}

	reveal(i: number) {
		this.revealed = { ...this.revealed, [i]: !this.revealed[i] };
	}
}
