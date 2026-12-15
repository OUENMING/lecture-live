// lib/record/locate.ts —— 一条 Ref 落到「本页屏上的哪一行」（上课页：实时总结要点点了跳回原句）。
// 对外：locateRow(ref, rows, base)。本页行号 = 服务端句号 − base（接回的课 base = seq_base，新开的课 0）。
// 先按句号找、再用原话核（resolveRef）：挪了位置的照样跳到原话那里；原话对不上 / 不在屏上 = null（界面就不给点）。
import { resolveRef, type SessionRef } from './ref';

export function locateRow(ref: SessionRef, rows: readonly { id: number; en: string }[], base: number): number | null {
	const r = resolveRef(ref, rows.map((x) => ({ seq: x.id + base, en: x.en })));
	if (r.status === 'changed' || r.status === 'missing') return null;
	const id = r.seq[0] - base;
	return rows.some((x) => x.id === id) ? id : null;
}
