// lib/live/region-probe.ts —— Soniox 选区探测（桌面 `region_route.py` 的网页版）。
// 对外：startRegionProbe(deps?) · regionChoice(now?) · decide(...) · probeOne(...) · runProbe(...)。
//
// 为什么要它：Worker 按出口国家选区（`soniox-core.pickRegion`）。开分流代理的人（翻译走美国、Soniox 直连）
// 被认成美国 → 连 us，实际直连日本快约 3 倍（docs/reference/RESEARCH-web-cn-latency-20261203.md §3/§7）。
// 全局代理的人 us 本来就近，测出来也是 us，不改道。所以不用猜代理类型，量一次就知道。
//
// 不推迟开课（同桌面第一前提）：首页一有通行码就在后台量；上课页只读量好的结果（`regionChoice`），
// 没有 / 过期就不带 region，交给 Worker 默认。上课页从不等探测。
//
// 协议同桌面 `_ws_probe`：每个区领一把 `purpose=probe` 的 key（Worker 压到 15 s 会话）→ 连 ws_url →
// config + 200 ms 静音 + 空帧（官方结束信号）→ 等 `finished`。可比数 = 建连 + 往返。
// 四个问题并行（不带 region 的那次 = 默认区），按**回的** region 去重，总预算 3 s。
import { getSonioxKey, type SonioxKey } from '../api/soniox-key';

export const REGIONS = ['us', 'jp', 'eu'] as const;
/** 别的区要比默认区快这么多（毫秒）才改道（桌面 `EDGE_MS`） */
export const EDGE_MS = 80;
/** 探测总预算（桌面 `PROBE_TIMEOUT_S`） */
export const BUDGET_MS = 3000;
/** 结果有效期：网页没有网络指纹（桌面用网关 MAC 哈希），换网 / 开关代理只能靠短有效期兜 */
export const TTL_MS = 30 * 60 * 1000;
const CACHE_KEY = 'cl.regionProbe';

export interface RegionMeasure {
	connect_ms: number | null;
	rtt_ms: number | null;
	error: string;
}
export interface ProbeResult {
	/** 不带 region 那次回的区（失败 → null） */
	default: string | null;
	regions: Record<string, RegionMeasure>;
	/** 量完的时刻（epoch ms） */
	at: number;
	ms: number;
}
export type Reason = 'none' | 'stale' | 'default_missing' | 'no_other' | 'close' | 'faster';
export interface Choice {
	/** 领 key 时带的 region；'' = 不带（Worker 默认） */
	region: string;
	reason: Reason;
	/** 结果多旧（秒）；没结果 → null */
	age_s: number | null;
}

const total = (m: RegionMeasure | undefined): number | null =>
	m && typeof m.connect_ms === 'number' && typeof m.rtt_ms === 'number' ? m.connect_ms + m.rtt_ms : null;

/** 桌面 `decide` 的同一张表：默认区没数 / 没有别的区 / 差不到 80 ms → 不改道。纯函数。 */
export function decide(def: string | null, regions: Record<string, RegionMeasure>, edge = EDGE_MS): { selected: string; reason: Reason } {
	const d = def ? total(regions[def]) : null;
	if (!def || d === null) return { selected: '', reason: 'default_missing' };
	let best = '';
	let bv: number | null = null;
	for (const r of Object.keys(regions).sort()) {
		if (r === def) continue;
		const v = total(regions[r]);
		if (v !== null && (bv === null || v < bv)) [best, bv] = [r, v];
	}
	if (!best || bv === null) return { selected: '', reason: 'no_other' };
	return d - bv >= edge ? { selected: best, reason: 'faster' } : { selected: '', reason: 'close' };
}

type Open = (url: string, protocols: string[]) => WebSocket;

/** 量一个区。永不抛；到点没量完 → error='timeout'。 */
export function probeOne(wsUrl: string, key: string, budgetMs: number, open: Open = (u, p) => new WebSocket(u, p)): Promise<RegionMeasure> {
	const out: RegionMeasure = { connect_ms: null, rtt_ms: null, error: '' };
	const t0 = performance.now();
	return new Promise((resolve) => {
		let ws: WebSocket | null = null;
		let tEnd = 0;
		const done = (error = '') => {
			if (timer === null) return;
			clearTimeout(timer);
			timer = null;
			if (error && !out.error) out.error = error;
			try {
				ws?.close();
			} catch {
				/* 关不掉就算了，探测不是会话 */
			}
			resolve(out);
		};
		let timer: ReturnType<typeof setTimeout> | null = setTimeout(() => done('timeout'), Math.max(50, budgetMs));
		try {
			ws = open(wsUrl, ['soniox-api-key', key]);
		} catch (e) {
			done(`open:${(e as Error)?.name ?? 'error'}`);
			return;
		}
		ws.onopen = () => {
			out.connect_ms = Math.round(performance.now() - t0);
			const frame = new Uint8Array(3200); // 100 ms 静音（16 kHz · 16 bit 单声道）
			ws!.send(JSON.stringify({ model: 'stt-rt-v6', audio_format: 'pcm_s16le', sample_rate: 16000, num_channels: 1 }));
			ws!.send(frame);
			ws!.send(frame);
			tEnd = performance.now();
			ws!.send(''); // 空帧 = 官方「音频结束」
		};
		ws.onmessage = (ev) => {
			let msg: { finished?: boolean; error_type?: string; error_code?: unknown } | null = null;
			try {
				msg = JSON.parse(String(ev.data));
			} catch {
				return;
			}
			if (msg?.finished && tEnd) {
				out.rtt_ms = Math.round(performance.now() - tEnd);
				done();
			} else if (msg?.error_type || msg?.error_code) done(`upstream:${String(msg.error_type ?? msg.error_code).slice(0, 40)}`);
		};
		ws.onerror = () => done('ws_error');
		ws.onclose = () => done('closed');
	});
}

export interface ProbeDeps {
	getKey?: (region: string) => Promise<SonioxKey>;
	open?: Open;
	budgetMs?: number;
	now?: () => number;
}

/** 四个问题并行（默认 + us/jp/eu），按回的 region 去重。总耗时 ≤ budget。永不抛。 */
export async function runProbe(deps: ProbeDeps = {}): Promise<ProbeResult> {
	const getKey = deps.getKey ?? ((r: string) => getSonioxKey(r || undefined, { purpose: 'probe' }));
	const budget = deps.budgetMs ?? BUDGET_MS;
	const now = deps.now ?? Date.now;
	const t0 = performance.now();
	const deadline = t0 + budget;
	const regions: Record<string, RegionMeasure> = {};
	const one = async (ask: string): Promise<string> => {
		let k: SonioxKey;
		try {
			k = await Promise.race([
				getKey(ask),
				new Promise<never>((_, rej) => setTimeout(() => rej(new Error('timeout')), Math.max(50, deadline - performance.now())))
			]);
		} catch {
			return '';
		}
		const reg = k.region;
		if (!(REGIONS as readonly string[]).includes(reg)) return '';
		if (regions[reg]) return reg; // 同一个区只量一次
		regions[reg] = { connect_ms: null, rtt_ms: null, error: 'pending' };
		regions[reg] = await probeOne(k.ws_url, k.api_key, deadline - performance.now(), deps.open);
		return reg;
	};
	const [def] = await Promise.all(['', ...REGIONS].map(one));
	for (const m of Object.values(regions)) if (m.error === 'pending') m.error = 'timeout';
	return { default: def || null, regions, at: now(), ms: Math.round(performance.now() - t0) };
}

function store(): Storage | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}

export function readProbe(kv: Storage | null = store()): ProbeResult | null {
	try {
		const v = JSON.parse(kv?.getItem(CACHE_KEY) ?? 'null');
		return v && typeof v.at === 'number' && v.regions && typeof v.regions === 'object' ? (v as ProbeResult) : null;
	} catch {
		return null;
	}
}

/** 上课页用：量好的、没过期的结果 → 该带的 region。只读，不联网，不等。 */
export function regionChoice(now = Date.now(), kv: Storage | null = store()): Choice {
	const p = readProbe(kv);
	if (!p) return { region: '', reason: 'none', age_s: null };
	const age_s = Math.round((now - p.at) / 1000);
	if (now - p.at > TTL_MS || now < p.at) return { region: '', reason: 'stale', age_s };
	const d = decide(p.default, p.regions);
	return { region: d.selected, reason: d.reason, age_s };
}

/** 遥测用的一行（进 `key_ok`）：选了什么、为什么、各区建连 + 往返多少毫秒。不含 key。 */
export function probeSummary(c: Choice, kv: Storage | null = store()): Record<string, unknown> {
	const p = c.age_s === null ? null : readProbe(kv);
	const ms: Record<string, number | string> = {};
	for (const [r, m] of Object.entries(p?.regions ?? {})) ms[r] = total(m) ?? m.error.slice(0, 20);
	return { pick: c.region, reason: c.reason, age_s: c.age_s, def: p?.default ?? null, ms };
}

let inflight: Promise<ProbeResult | null> | null = null;

/** 首页用：没有新鲜结果就在后台量一次并存下。同一页面只跑一个；永不抛。 */
export function startRegionProbe(deps: ProbeDeps & { kv?: Storage | null } = {}): Promise<ProbeResult | null> {
	const kv = deps.kv === undefined ? store() : deps.kv;
	const now = deps.now ?? Date.now;
	const p = readProbe(kv);
	if (p && now() - p.at <= TTL_MS && now() >= p.at) return Promise.resolve(p);
	if (typeof navigator !== 'undefined' && navigator.onLine === false) return Promise.resolve(null);
	inflight ??= runProbe(deps)
		.then((r) => {
			// 一个区都没量成（没网 / 码不对）就不存：下次进首页再量，别把「全失败」缓存 30 分钟
			if (Object.values(r.regions).some((m) => total(m) !== null)) kv?.setItem(CACHE_KEY, JSON.stringify(r));
			return r;
		})
		.catch(() => null)
		.finally(() => {
			inflight = null;
		});
	return inflight;
}
