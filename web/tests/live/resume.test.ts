// web/tests/live/resume.test.ts —— 刷新 / 重开浏览器接回同一节课（lib/live/resume.ts）的离线自测。
// 钉的判据：心跳新鲜 + 同课名才接回；过期 / 换课名 / 坏记录一律开新课；只清自己的记录；
//          同一节课只许一个标签页拿到锁（刷新瞬间旧锁还没放时短等重试）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
	ACTIVE_KEY, RESUME_WINDOW_MS, clearActive, holdClassLock, noteSealed, pickResume, readActive, resumeSeqBase, tryTakeClassLock, writeActive,
	type LockApi
} from '../../src/lib/live/resume.ts';

const SID = 'web-20261120-103000-abc123';
const SID2 = 'web-20261120-110000-def456';
/** 换一份全新的假 localStorage（store/local 每次现取 globalThis.localStorage） */
function mem(): { raw: Map<string, string> } {
	const raw = new Map<string, string>();
	const fake = {
		get length() { return raw.size; },
		key: (i: number) => [...raw.keys()][i] ?? null,
		getItem: (k: string) => raw.get(k) ?? null,
		setItem: (k: string, v: string) => void raw.set(k, v),
		removeItem: (k: string) => void raw.delete(k)
	};
	(globalThis as unknown as { localStorage: unknown }).localStorage = fake;
	return { raw };
}

test('心跳新鲜 + 同课名 → 接回；课名首尾空格不算不同', () => {
	mem();
	writeActive({ session_id: SID, course: 'ECON10740', beat: 1000 });
	assert.equal(pickResume(' ECON10740 ', 1000 + 5000), SID);
});

test('过窗口 / 换课名 / 时钟倒退 / 没记录 → 不接回', () => {
	mem();
	assert.equal(pickResume('A', 0), null);
	writeActive({ session_id: SID, course: 'A', beat: 1000 });
	assert.equal(pickResume('A', 1000 + RESUME_WINDOW_MS + 1), null);
	assert.equal(pickResume('B', 2000), null);
	assert.equal(pickResume('A', 500), null);
});

test('空课名也能接回（课名可下课后再填）', () => {
	mem();
	writeActive({ session_id: SID, course: '', beat: 1000 });
	assert.equal(pickResume('', 2000), SID);
	assert.equal(pickResume('  ', 2000), SID);
});

test('坏记录 / 乱会话号 / 没有存储 → null，不抛', () => {
	const kv = mem();
	kv.raw.set(ACTIVE_KEY, '{bad');
	assert.equal(readActive(), null);
	kv.raw.set(ACTIVE_KEY, JSON.stringify({ session_id: 'x/../y', course: 'A', beat: 1 }));
	assert.equal(readActive(), null);
	delete (globalThis as { localStorage?: unknown }).localStorage;
	assert.equal(pickResume('A', 1), null);
	writeActive({ session_id: SID, course: 'A', beat: 1 });
});

test('clearActive 只清自己的：别的标签页开了新一节就不能误删', () => {
	mem();
	writeActive({ session_id: SID2, course: 'A', beat: 1 });
	clearActive(SID);
	assert.equal(readActive()?.session_id, SID2);
	clearActive(SID2);
	assert.equal(readActive(), null);
});

function fakeLocks(): LockApi & { held: Set<string>; drop(name: string): void } {
	const held = new Set<string>();
	const releasers = new Map<string, () => void>();
	return {
		held,
		drop: (n) => releasers.get(n)?.(),
		async request(name, opts, cb) {
			if (opts.ifAvailable && held.has(name)) return cb(null);
			held.add(name);
			const p = Promise.resolve(cb({ name }));
			releasers.set(name, () => held.delete(name));
			return p.finally(() => held.delete(name));
		}
	};
}

test('同一节课只有一个持有者；release 后别人能拿', async () => {
	const locks = fakeLocks();
	const a = await holdClassLock(locks, SID);
	assert.ok(a);
	assert.equal(await holdClassLock(locks, SID), null);
	assert.ok(await holdClassLock(locks, SID2), '另一节课不受影响');
	a!.release();
	await new Promise((r) => setTimeout(r, 0));
	assert.ok(await holdClassLock(locks, SID));
});

test('刷新瞬间旧锁还没放：短等几次后拿到；一直占着则放弃', async () => {
	const locks = fakeLocks();
	const old = await holdClassLock(locks, SID);
	let waits = 0;
	const got = await tryTakeClassLock(locks, SID, async () => {
		waits += 1;
		if (waits === 2) old!.release();
		await new Promise((r) => setTimeout(r, 0));
	});
	assert.ok(got);
	assert.equal(waits, 2);

	const locks2 = fakeLocks();
	await holdClassLock(locks2, SID);
	let n = 0;
	assert.equal(await tryTakeClassLock(locks2, SID, async () => void n++, 3), null);
	assert.equal(n, 2);
});

test('浏览器没有 Web Locks → 当作拿到（只靠心跳判据）', async () => {
	assert.ok(await holdClassLock(null, SID));
	assert.ok(await tryTakeClassLock(null, SID));
});

test('接回续号（12-15）：在译没落盘的句号不重用 —— 库里最大 3、封口到 5 → seq_base 5，新页第一句 6', () => {
	mem();
	for (let seq = 1; seq <= 5; seq++) noteSealed(SID, seq);
	const stored = [1, 2, 3].map((seq) => ({ seq }));
	assert.equal(resumeSeqBase(SID, stored), 5);
	assert.equal(resumeSeqBase(SID2, stored), 3, '按会话分开；没记过就只看库');
});

test('接回续号：只增不减、坏值当没记、库比记录大时取库（老版本页面没记过）', () => {
	const { raw } = mem();
	noteSealed(SID, 7);
	noteSealed(SID, 4);
	assert.equal(resumeSeqBase(SID, []), 7);
	raw.set(`cl.sealed.${SID2}`, 'x');
	assert.equal(resumeSeqBase(SID2, [{ seq: 9 }]), 9);
	noteSealed(SID2, Number.NaN);
	assert.equal(resumeSeqBase(SID2, []), 0);
});

test('clearActive 顺手删这节的封口最大号（下课后不会再接回）；别的会话的不动', () => {
	const { raw } = mem();
	noteSealed(SID, 7);
	noteSealed(SID2, 3);
	writeActive({ session_id: SID2, course: 'A', beat: 1 });
	clearActive(SID);
	assert.equal(raw.has(`cl.sealed.${SID}`), false);
	assert.equal(resumeSeqBase(SID2, []), 3);
	assert.equal(readActive()?.session_id, SID2, '别人的「正在上的课」照旧只清自己的');
});
