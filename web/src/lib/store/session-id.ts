// 本机会话号：`web-YYYYMMDD-HHMMSS-xxxxxx`（开课那一刻的本地时间 + 6 位随机十六进制）。
// 造（开课）和认（接回、读本机记录）都只看这一处；服务端会话号另有一套（api/http.isServerSessionId）。

const LOCAL_SID = /^web-\d{8}-\d{6}-[0-9a-f]{6}$/;
const p2 = (n: number) => String(n).padStart(2, '0');

export function newLocalSessionId(now: Date = new Date(), rand: string = crypto.randomUUID()): string {
	const d = now;
	const stamp = `${d.getFullYear()}${p2(d.getMonth() + 1)}${p2(d.getDate())}-${p2(d.getHours())}${p2(d.getMinutes())}${p2(d.getSeconds())}`;
	return `web-${stamp}-${rand.replace(/-/g, '').slice(0, 6).toLowerCase()}`;
}

export const isLocalSessionId = (v: unknown): v is string => typeof v === 'string' && LOCAL_SID.test(v);
