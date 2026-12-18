// lib/companion/color.svelte.ts —— 团子颜色（全站一份，存在本机 cl.orb.color）。
// 模块加载时读一次存储（预渲染时读不到 = 默认奶黄；浏览器里加载这个模块时读到真值）。
// 现在只读：换色入口等 Owen 定（大版本更新时团子出来介绍新功能那会儿，或别处）；入口来了在这里加 set。
import * as storage from '#lib/store/local.ts';
import { COLOR_KEY, parseColor, type MascotColor } from './mascot.ts';

export const mascotColor: MascotColor = parseColor(storage.get(COLOR_KEY));
