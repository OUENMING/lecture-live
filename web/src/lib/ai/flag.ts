// lib/ai/flag.ts —— 课后「问」格的开关。Owen 12-16 批上线：**默认显示**。
// 留一个关闭开关，出问题时可以让个别用户先关掉：localStorage `cl.ask=0`，或打开带 `?ask=0` 的地址
// （顺手写进 localStorage，之后不用再带）；`?ask=1` 清掉这个记录、回到默认。
// 关着时：课后页不出第三格、不发预热、不发问（预热和发问都只在「问」格里触发）。
import * as storage from '../store/local';

export const ASK_FLAG_KEY = 'cl.ask';
const DEFAULT_ON = true;

export function askEnabled(search: { get(name: string): string | null } | string = ''): boolean {
	const q = typeof search === 'string' ? new URLSearchParams(search) : search;
	const v = q.get('ask');
	if (v === '0') storage.set(ASK_FLAG_KEY, '0');
	else if (v === '1') storage.remove(ASK_FLAG_KEY);
	const got = storage.get(ASK_FLAG_KEY);
	return got === null ? DEFAULT_ON : got !== '0';
}
