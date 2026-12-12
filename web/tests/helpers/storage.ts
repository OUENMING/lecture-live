// 测试共用的假 localStorage（Node 没有）。网页代码只经 `src/lib/store/local.ts` 读写，那边每次现取
// `globalThis.localStorage`，所以装一份假的就够了。`throwOn` 里的操作故意抛异常，模拟隐私窗口 / 禁用存储。
export class FakeStorage implements Storage {
	readonly map: Map<string, string>;
	throwOn = new Set<'get' | 'set' | 'remove' | 'key'>();
	constructor(init: Record<string, string> = {}) {
		this.map = new Map(Object.entries(init));
	}
	get length(): number {
		return this.map.size;
	}
	key(i: number): string | null {
		if (this.throwOn.has('key')) throw new Error('SecurityError');
		return [...this.map.keys()][i] ?? null;
	}
	getItem(k: string): string | null {
		if (this.throwOn.has('get')) throw new Error('SecurityError');
		return this.map.get(k) ?? null;
	}
	setItem(k: string, v: string): void {
		if (this.throwOn.has('set')) throw new Error('SecurityError');
		this.map.set(k, String(v));
	}
	removeItem(k: string): void {
		if (this.throwOn.has('remove')) throw new Error('SecurityError');
		this.map.delete(k);
	}
	clear(): void {
		this.map.clear();
	}
}

/** 装上一份假存储（默认全新的空一份）并返回它 */
export function useFakeStorage(s: FakeStorage | Record<string, string> = new FakeStorage()): FakeStorage {
	const fake = s instanceof FakeStorage ? s : new FakeStorage(s);
	(globalThis as unknown as { localStorage: Storage }).localStorage = fake;
	return fake;
}

/** 模拟「根本没有 localStorage」 */
export function dropStorage(): void {
	delete (globalThis as { localStorage?: unknown }).localStorage;
}
