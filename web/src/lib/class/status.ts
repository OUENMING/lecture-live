// 控制条上那几个字（在听 / 重连中 / 没开成…）和「状态好不好」：好 = 电平条正常色、工具条可以隐去；
// 不好 = 字变成提示、工具条常驻（断线 / 没声音要让人看见）。纯函数，按上课页的阶段和会话状态算。
export type Phase = 'live' | 'demo' | 'listening' | 'nomic' | 'reconnect';

const STATUS_TEXT: Record<string, string> = {
	starting: '正在连接',
	listening: '在听',
	silent: '没听到声音',
	reconnecting: '重连中',
	ended: '已下课',
	error: '连接断了'
};
/** 设计稿预览（`?state=…` / `?demo=1`）各自固定的字 */
const PREVIEW_TEXT: Record<Exclude<Phase, 'live'>, string> = {
	reconnect: '重连中',
	nomic: '没听到声音',
	demo: '回放中',
	listening: '在听'
};

/**
 * @param liveError 开课前就失败了（码 / 额度 / 网络）的原因，没失败 = ''
 * @param status 会话状态；还没连上 = undefined
 */
export function classStatus(phase: Phase, liveError: string, status: string | undefined): { text: string; ok: boolean } {
	if (phase !== 'live') return { text: PREVIEW_TEXT[phase], ok: phase === 'demo' || phase === 'listening' };
	if (liveError) return { text: '没开成', ok: false };
	if (status === undefined) return { text: '正在连接', ok: true };
	return { text: STATUS_TEXT[status], ok: status === 'listening' || status === 'starting' };
}
