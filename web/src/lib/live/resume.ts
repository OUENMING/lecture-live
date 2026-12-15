// lib/live/resume.ts —— 上课中刷新 / 关掉浏览器再开：接回同一节课，而不是开一节新的。
// 对外：readActive / writeActive / clearActive（本机「正在上的课」记录）、pickResume（该不该接回）、
//       noteSealed / resumeSeqBase（接回后从几号接着编）、
//       holdClassLock / tryTakeClassLock（Web Locks：同一节课只许一个标签页接手）。
//
// 为什么要有：以前每次进上课页都生成新的本机会话号 → 服务端开新一节、旧的一节永远停在 live，
// 管理面板上出现「两节课在上」，一节课的字幕被切成两段。
// 判据：记录里有同课名的会话、最后心跳在窗口内、且没被别的标签页占着 → 接回；否则开新的。
// 时钟 / 锁可注入；存储走 `store/local`（测试换 globalThis.localStorage），Node 下直接测（tests/live/resume.test.ts）。

import * as storage from '../store/local';
import { isLocalSessionId } from '../store/session-id';

export const ACTIVE_KEY = 'cl.active';
/** 最后一次心跳到现在不超过这么久才接回（刷新是几秒；合盖 / 重开浏览器放宽到 15 分钟） */
export const RESUME_WINDOW_MS = 15 * 60_000;
/** 心跳间隔：每 10 s 写一次 `beat`（后台标签页被浏览器降频也远小于窗口） */
export const BEAT_MS = 10_000;

export interface Active {
	session_id: string;
	/** trim 后的课名；空串 = 没命名 */
	course: string;
	/** 最后一次心跳（epoch ms） */
	beat: number;
}


export function readActive(): Active | null {
	const v = storage.getJSON<Partial<Active> | null>(ACTIVE_KEY, null);
	if (!v || typeof v !== 'object') return null;
	if (!isLocalSessionId(v.session_id)) return null;
	if (typeof v.course !== 'string' || !Number.isFinite(v.beat)) return null;
	return { session_id: v.session_id, course: v.course, beat: v.beat as number };
}

/** 存不住就退回「刷新开新课」，不影响上课 */
export const writeActive = (a: Active): void => void storage.setJSON(ACTIVE_KEY, a);

/** 只清自己的记录：别的标签页已经开了新一节，不能把人家的记录删了。
 *  这节的「封口最大号」一并删：走到这里（下课 / 新开的课没开成）这节就不会再被接回，留着没用 */
export function clearActive(session_id: string): void {
	if (readActive()?.session_id === session_id) storage.remove(ACTIVE_KEY);
	storage.remove(sealedKey(session_id));
}

/** 该接回哪一节：记录存在、同课名、心跳新鲜 → 它的会话号；否则 null */
export function pickResume(course: string, now: number): string | null {
	const a = readActive();
	if (!a) return null;
	if (a.course !== course.trim()) return null;
	const age = now - a.beat;
	if (age < 0 || age > RESUME_WINDOW_MS) return null;
	return a.session_id;
}

// ---- Web Locks：防「两个标签页同时接手同一节课」（会重复推 seq、重复开麦、双份计费）----

// 接回续号（12-15）：本节封口过的最大句号（服务端口径 = 页内句号 + seq_base），一句封口就记；落盘要等这句译完或放弃。
// 接回时 seq_base 取「这个」和「本机库里最大句号」的较大值：刷新那一刻还在译的句子没落盘，只看库会让新页
// 重用这些号，旧页打的标记 / 造的 Ref 就指到别的句子上。宁可留空号，不重用号。
// 下课时 clearActive 顺手删掉（下课后不会再接回）。
const sealedKey = (sid: string) => `cl.sealed.${sid}`;
function sealedHighOf(sid: string): number {
	const v = Number(storage.get(sealedKey(sid)));
	return Number.isSafeInteger(v) && v > 0 ? v : 0;
}
/** 一句封口了（服务端句号）；只增不减 */
export function noteSealed(sid: string, seq: number): void {
	if (Number.isSafeInteger(seq) && seq > sealedHighOf(sid)) storage.set(sealedKey(sid), String(seq));
}
/** 接回后新页的 seq_base：封口过的最大号与本机库最大号取大 */
export function resumeSeqBase(sid: string, stored: readonly { seq: number }[]): number {
	return stored.reduce((m, l) => Math.max(m, l.seq), sealedHighOf(sid));
}

export interface LockApi {
	request(
		name: string,
		opts: { ifAvailable: boolean },
		cb: (lock: unknown) => Promise<unknown> | unknown
	): Promise<unknown>;
}

const lockName = (sid: string) => `cl-class-${sid}`;

/**
 * 占住这节课，一直占到页面消失（刷新 / 关页浏览器自动放锁）或调 `release()`。
 * 拿到 → { release }；别人占着 → null；浏览器不支持 Web Locks → 当作拿到（退回只靠心跳判据）。
 */
export async function holdClassLock(locks: LockApi | null, sid: string): Promise<{ release(): void } | null> {
	if (!locks) return { release() {} };
	let release: () => void = () => {};
	const held = new Promise<void>((r) => (release = r));
	const got = await new Promise<boolean>((resolve) => {
		locks
			.request(lockName(sid), { ifAvailable: true }, (lock) => {
				if (!lock) {
					resolve(false);
					return;
				}
				resolve(true);
				return held; // 不 resolve = 一直占着
			})
			.catch(() => resolve(true)); // 锁 API 自己出错：别挡上课
	});
	return got ? { release } : null;
}

/**
 * 刷新的瞬间旧页面的锁可能还没放：短等几次再判「被别的标签页占着」。
 * 返回拿到的锁；一直占着 → null（调用方开新课）。
 */
export async function tryTakeClassLock(
	locks: LockApi | null,
	sid: string,
	wait: (ms: number) => Promise<void> = (ms) => new Promise((r) => setTimeout(r, ms)),
	tries = 6,
	gapMs = 300
): Promise<{ release(): void } | null> {
	for (let i = 0; i < tries; i++) {
		const h = await holdClassLock(locks, sid);
		if (h) return h;
		if (i < tries - 1) await wait(gapMs);
	}
	return null;
}
