// 控制条状态字 / 好不好（lib/class/status.ts）：拆页前写在 +page.svelte 里的两条三元链，逐格对照。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { classStatus, type Phase } from '../../src/lib/class/status.ts';

/** 拆页前的原式（routes/class/+page.svelte @ b067e50，statusText / statusOk），一字不改搬来当参照 */
const STATUS_TEXT: Record<string, string> = { starting: '正在连接', listening: '在听', silent: '没听到声音', reconnecting: '重连中', ended: '已下课', error: '连接断了' };
function before(phase: Phase, liveError: string, sess: { status: string } | null) {
	const text =
		phase === 'live'
			? liveError ? '没开成' : sess ? STATUS_TEXT[sess.status] : '正在连接'
			: phase === 'reconnect' ? '重连中' : phase === 'nomic' ? '没听到声音' : phase === 'demo' ? '回放中' : '在听';
	const ok =
		phase === 'live' ? !liveError && (sess?.status === 'listening' || sess?.status === 'starting' || !sess) : phase === 'demo' || phase === 'listening';
	return { text, ok };
}

test('每个阶段 × 开课错误 × 会话状态：与拆页前一致', () => {
	const phases: Phase[] = ['live', 'demo', 'listening', 'nomic', 'reconnect'];
	const statuses = [undefined, 'starting', 'listening', 'silent', 'reconnecting', 'ended', 'error'];
	let n = 0;
	for (const p of phases)
		for (const err of ['', '通行码不对'])
			for (const st of statuses) {
				assert.deepEqual(classStatus(p, err, st), before(p, err, st === undefined ? null : { status: st }), `${p} / ${err} / ${st}`);
				n++;
			}
	assert.equal(n, 70);
});
