// Pyodide 两个大文件（wasm 9.2 MB、stdlib 2.4 MB）的资源计时 → 进 `core_ready` 遥测。
//
// 为什么：开课等待里慢的那批 60–85% 卡在核心启动，`ms_boot` 分不清是下载慢还是编译 / 装 Python 慢，
// 也看不出 wasm 走没走缓存。资源条目在 **Worker 自己的** `performance` 里（Pyodide 在 Worker 里 fetch），
// 所以在 `worker.ts` 里取、这里整理成纯数据。
// 读法：`transfer == 0 && encoded > 0` = 直接用了 HTTP 缓存；`transfer` 只有几百字节（远小于 encoded）= 304 重新验证
// （本机 dev 实测热缓存是 300；线上 Cloudflare 静态资源 `vendor/` 是 immutable 一年，应是 0）；CDN 兜底跨域且没给 Timing-Allow-Origin 时
// size 全是 0，照实记，靠 `src` 区分。

export interface BootFile {
	/** transferSize：真走网络的字节（含头）；0 = 缓存或跨域看不到 */
	transfer: number;
	/** encodedBodySize：压缩后的正文字节 */
	encoded: number;
	/** duration（ms，取整）：发请求到收完 */
	ms: number;
	/** 同源自托管（`/vendor/pyodide/`）还是 CDN 兜底 */
	src: 'self' | 'cdn';
}

export interface BootFiles {
	wasm: BootFile | null;
	stdlib: BootFile | null;
}

/** `PerformanceResourceTiming` 用得到的几项（测试好造） */
export interface ResourceLike {
	name: string;
	transferSize: number;
	encodedBodySize: number;
	duration: number;
}

export const BOOT_FILE_NAMES = { wasm: 'pyodide.asm.wasm', stdlib: 'python_stdlib.zip' } as const;

function pathOf(url: string): string {
	return url.split(/[?#]/, 1)[0];
}

/**
 * 从资源条目里挑出两个文件。同名多条取最后一条（最近那次加载）；找不到就是 null。
 * `origin` 是 Worker 的 `location.origin`（`originBase()`），空串时一律算 cdn。
 */
export function bootFiles(entries: readonly ResourceLike[], origin: string): BootFiles {
	const pick = (file: string): BootFile | null => {
		let hit: ResourceLike | null = null;
		for (const e of entries) if (pathOf(e.name).endsWith(`/${file}`)) hit = e;
		if (!hit) return null;
		return {
			transfer: hit.transferSize,
			encoded: hit.encodedBodySize,
			ms: Math.round(hit.duration),
			src: origin && hit.name.startsWith(`${origin}/`) ? 'self' : 'cdn'
		};
	};
	return { wasm: pick(BOOT_FILE_NAMES.wasm), stdlib: pick(BOOT_FILE_NAMES.stdlib) };
}
