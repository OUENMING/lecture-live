// 一些事儿（老师说到的截止 / 考试 / 作业）的课上状态：课上只亮一个计数，不弹、不闪；点开才处理，不理也行，
// 课后页再问一次（docs/design/redesign-20261208/RESEARCH-reminders-20261209.md：打断放到粗断点 = 下课）。
// 决定写服务端 duties.json；本机按服务端会话号记一份（cl.duty.<会话号>），刷新 / 课后页不再问已经点过的。
import type { SummaryDuty } from '#lib/api/index.ts';
import { putDutyDecision, type DutyAction } from '#lib/api/web-duties.ts';

type Done = Record<string, DutyAction>;
const key = (sid: string) => `cl.duty.${sid}`;

function readDone(sid: string | null): Done {
	if (!sid) return {};
	try {
		const raw = JSON.parse(localStorage.getItem(key(sid)) ?? '{}');
		return raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
	} catch {
		return {};
	}
}
function writeDone(sid: string, done: Done) {
	try {
		localStorage.setItem(key(sid), JSON.stringify(done));
	} catch {
		/* 本机记不住也行：服务端已经存了 */
	}
}

export class DutyDesk {
	/** 浮层开着（用户点开的）；真正显示看 `show` */
	open = $state(false);
	err = $state('');
	#serverId: () => string | null;
	#put: typeof putDutyDecision;
	/** 已处理的：换了会话号就从本机重读，之后本页的决定直接覆盖（可写 derived，不用 effect 去同步） */
	done: Done;
	/** 还没处理的 */
	readonly list: SummaryDuty[];
	/** 全处理完了，浮层自己收起（不用 effect 去改 open） */
	readonly show: boolean;

	constructor(serverId: () => string | null, duties: () => SummaryDuty[], put = putDutyDecision) {
		this.#serverId = serverId;
		this.#put = put;
		this.done = $derived<Done>(readDone(serverId()));
		this.list = $derived(duties().filter((d) => !this.done[d.id]));
		this.show = $derived(this.open && this.list.length > 0);
	}

	/** 点胶囊：开着就收、收着就开 */
	toggle() {
		this.open = !this.show;
	}

	async decide(d: SummaryDuty, action: DutyAction) {
		const id = this.#serverId();
		if (!id) return;
		this.done = { ...this.done, [d.id]: action };
		// 处理完最后一条就收起；之后新来的只亮计数，不会自己弹开
		if (this.list.length === 0) this.open = false;
		try {
			await this.#put(id, d.id, action);
			this.err = '';
			writeDone(id, this.done);
		} catch {
			const rest = { ...this.done };
			delete rest[d.id];
			this.done = rest;
			// 本机那份也回写：别的在飞的决定成功时可能已把这条一起存进去了
			writeDone(id, rest);
			this.err = '没存上，网络好了再点一次';
			this.open = true; // 刚点的那条回来了，浮层留着让人看见为什么
		}
	}
}
