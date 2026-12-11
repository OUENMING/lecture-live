// 上课页电平条（LevelBars）的算法部分，纯函数好测。2026-12-11 Owen 定的「A · 中线电平条」：
// 借 islandcn（opencoredev/islandcn，MIT）components/islandcn/level-meter.tsx 的做法 ——
// 从中线上下长、每根有固定峰形；但只吃真实音量，不要它的假循环动画。
//
// 两处和旧版不同：
// 1. 参考电平跟着这节课的响度走：旧版固定 -54..-12 dB，课堂录音中位数就有 -16.7 dB（12-11 实测），
//    大声的课 5 根条几乎一直顶满，看不出起伏。现在显示「最近最响的那一下」往下 30 dB 的范围。
// 2. 每根条吃这 100 ms 帧里不同的 20 ms 片段（切段在 lib/audio/mic.ts 的 subLevels），不会整排同步跳；快升慢落（落满全程 0.5 s）。
// 「没声音就不动」照旧：低于 -54 dB 一律算 0，参考电平再怎么降也不会把底噪放大成跳动。

/** 每根条的峰形：中间高两边低，像一团人声 */
export const WEIGHT: readonly number[] = [0.5, 0.8, 1, 0.75, 0.5];
/** 低于这个算没声音（和旧版同一条线） */
export const SILENCE_DB = -54;
/** 显示多宽的动态范围 */
export const RANGE_DB = 30;
/** 参考电平最低降到哪 */
export const REF_FLOOR_DB = -40;
/** 参考电平每帧（100 ms）降多少：每秒 0.5 dB */
export const REF_DECAY_DB = 0.05;
/** 每帧最多落多少（满幅 = 1）：0.5 s 落到底 */
export const FALL_PER_FRAME = 0.2;
/** 最矮不低于这个，免得条缩成看不见 */
export const MIN_SCALE = 0.14;
/** 没麦克风时的静止轮廓（像个图标，不跳） */
export const IDLE_SCALE = 0.6;

const clamp01 = (x: number) => Math.max(0, Math.min(1, x));
const toDb = (rms: number) => (rms > 0 ? 20 * Math.log10(rms) : -Infinity);

export interface Meter {
	/** 喂一帧的分段电平（null = 没麦克风），返回每根条的 scaleY */
	step(levels: readonly number[] | null): number[];
}

export function createMeter(weight: readonly number[] = WEIGHT): Meter {
	let ref = REF_FLOOR_DB;
	const shown = weight.map(() => 0);
	return {
		step(levels) {
			if (!levels) {
				shown.fill(0);
				return weight.map((w) => w * IDLE_SCALE);
			}
			const dbs = weight.map((_, i) => toDb(levels[i] ?? 0));
			const peak = Math.max(...dbs);
			if (peak >= SILENCE_DB) ref = Math.max(peak, ref - REF_DECAY_DB, REF_FLOOR_DB);
			else ref = Math.max(ref - REF_DECAY_DB, REF_FLOOR_DB);
			return weight.map((w, i) => {
				const db = dbs[i];
				const t = db < SILENCE_DB ? 0 : clamp01((db - (ref - RANGE_DB)) / RANGE_DB) ** 1.4 * w;
				shown[i] = t >= shown[i] ? t : Math.max(t, shown[i] - FALL_PER_FRAME);
				return Math.max(MIN_SCALE, shown[i]);
			});
		},
	};
}
