// lib/record/jump.ts —— 「跳回原句」的地址：课后页 `/after?session=<sid>#l<句号>`（课后页每句是 `<li id="l<句号>">`）。
// 对外：afterHref(ref) 造地址、seqFromHash(hash) 读回句号。句号是服务端口径（本机库存的也是服务端句号，见 live/connect.ts）。
// 课后页的字幕是异步读的，浏览器自己的锚点跳转那时还没有那一行 —— 读完之后由课后页按 seqFromHash 再滚一次。
import type { SessionRef } from './ref';

export function afterHref(ref: SessionRef): string {
	return `/after?session=${encodeURIComponent(ref.sid)}#l${ref.seq[0]}`;
}

/** `#l123` → 123；别的（空、`#top`、`#l0`、`#l12x`）→ null */
export function seqFromHash(hash: string): number | null {
	const m = /^#l([1-9]\d{0,8})$/.exec(hash ?? '');
	return m ? Number(m[1]) : null;
}
