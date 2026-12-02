import fs from 'node:fs';
import { createLoopGuard } from '../../src/lib/live/loop-guard';
import { fillerZh } from '../../src/lib/translate/filler';
const R = JSON.parse(fs.readFileSync(process.argv[2], 'utf8')) as { t: number; en: string }[];
let now = 0; const g = createLoopGuard({ now: () => now });
const fired: number[] = [];
for (const r of R) { now = r.t * 1000; if (g.final(r.en)) fired.push(r.t); }
console.log('fillerZh("All right.") =', fillerZh('All right.'), '| fillerZh("Right.") =', fillerZh('Right.'));
console.log('guard fired at (s):', fired);
// 同一判据，但「同一句英文在 60 s 内 ≥12 次且 ≥40%」（不看词表）
const win: { t: number; k: string }[] = []; let first: number | null = null;
for (const r of R) { const k = r.en.trim().toLowerCase().replace(/[^a-z0-9 ]/g, '');
  win.push({ t: r.t, k }); while (win[0].t <= r.t - 60) win.shift();
  const n = win.filter((x) => x.k === k).length;
  if (first === null && n >= 12 && n >= 0.4 * win.length) first = r.t; }
console.log('same-sentence rule would fire at (s):', first);
