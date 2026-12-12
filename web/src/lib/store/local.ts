// 本机小数据（localStorage）的唯一出口：`import * as storage from "#lib/store/local"`。网页里所有 `cl.*` 键都经这里读写。
// 隐私窗口 / 禁用存储 / 存满了时 localStorage 会抛异常：这里统一吞掉、退回默认值，调用方不用各自 try/catch。
// 每次调用现取 `globalThis.localStorage`：测试里换成假存储也认得。
// 枚举只用标准 Storage 接口（length / key(i)）：`Object.keys(localStorage)` 依赖实现细节，假存储上没有。
// ⚠️ 别的文件不许直接碰 localStorage（tests/store/local-contract.test.ts 钉着；app.html 里开屏前那行除外）。

function store(): Storage | null {
	try {
		return globalThis.localStorage ?? null;
	} catch {
		return null;
	}
}

/** 读一个键；没有 / 读不到 = null */
export function get(key: string): string | null {
	try {
		return store()?.getItem(key) ?? null;
	} catch {
		return null;
	}
}

/** 写一个键；返回存没存上（存不住时这一程照用，刷新后才丢） */
export function set(key: string, value: string): boolean {
	try {
		const s = store();
		if (!s) return false;
		s.setItem(key, value);
		return true;
	} catch {
		return false;
	}
}

export function remove(key: string): void {
	try {
		store()?.removeItem(key);
	} catch {
		/* 读不到存储也就没东西可删 */
	}
}

/** 读 JSON；没有 / 读不到 / 不是合法 JSON = fallback（形状由调用方自己再收窄） */
export function getJSON<T>(key: string, fallback: T): T {
	const raw = get(key);
	if (raw === null) return fallback;
	try {
		return JSON.parse(raw) as T;
	} catch {
		return fallback;
	}
}

export function setJSON(key: string, value: unknown): boolean {
	return set(key, JSON.stringify(value));
}

/** 以 `prefix` 开头的全部键（先收齐再返回：调用方边删边遍历也安全）；读不到存储 = [] */
export function keys(prefix: string): string[] {
	const out: string[] = [];
	try {
		const s = store();
		if (!s) return out;
		for (let i = 0; i < s.length; i++) {
			const k = s.key(i);
			if (k !== null && k.startsWith(prefix)) out.push(k);
		}
	} catch {
		/* 读到一半出错：给已经收到的 */
	}
	return out;
}
