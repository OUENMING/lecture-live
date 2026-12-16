// lib/ai/flag.ts —— 课后「问」格的开关（默认关，总筹 12-16）。
// 为什么：AI 中心分支要并进 main，之后网页随便哪次部署都会把「问」带上线；Owen 批网页上线之前界面上不能出现。
// 开：localStorage `cl.ask=1`，或打开带 `?ask=1` 的地址（顺手写进 localStorage，之后不用再带）；`?ask=0` 关掉并清除。
// 关着时：课后页不出第三格、不发预热、不发问。Owen 批上线后把 DEFAULT_ON 改成 true（或删掉这个开关）。
import * as storage from '../store/local';

export const ASK_FLAG_KEY = 'cl.ask';
const DEFAULT_ON = false;

export function askEnabled(search: { get(name: string): string | null } | string = ''): boolean {
	const q = typeof search === 'string' ? new URLSearchParams(search) : search;
	const v = q.get('ask');
	if (v === '1') storage.set(ASK_FLAG_KEY, '1');
	else if (v === '0') storage.remove(ASK_FLAG_KEY);
	const got = storage.get(ASK_FLAG_KEY);
	return got === null ? DEFAULT_ON : got === '1';
}
