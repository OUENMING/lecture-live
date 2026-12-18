// 问答出图 V0 评测：提示词打包 + 判分（不联网、不花钱）。联网那一步在 ../scripts/ai_visual_eval.py。
//
//   node --import tsx scripts/visual-eval.ts bundle  <out.json>                 系统提示 + strict schema + 每种图的「用在」
//   node --import tsx scripts/visual-eval.ts score   <golden.json> <run.jsonl>… [--tau 0.5]   出表
//   node --import tsx scripts/visual-eval.ts review  <golden.json> <run.jsonl> <out.md>        人工抽读单（next / sym / 图与原文矛盾）
//
// 数据（golden、原文、跑出来的回答）只在本机 ~/.classlive/eval/ai_visual_20261217/，不进仓库。说明见
// docs/experiments/ai_visual_20261217/README.md。
// 判分只用 registry 的同一套闸（parseResponse → checkVisual），和上线后前端看到的结果一致。
import { readFileSync, writeFileSync } from 'node:fs';
import { KIND_NAMES, KINDS, parseResponse, promptFor, responseSchema, type Kind } from '../src/lib/visual/registry.ts';

type Label = { fit: boolean; ok?: Kind[]; best?: Kind; premise?: string; syms?: string[]; play?: 'yes' | 'no' | 'any'; soft?: boolean };
type Item = { id: string; disc: string; ctx: { seq: number; text: string }[]; q: string; label: Label };
type Raw = {
	id: string; arm: 'jev' | 'flash' | 'html'; status: number; ms: number; up?: string; provider?: string;
	usage?: { prompt_tokens?: number; completion_tokens?: number; cost?: number; prompt_tokens_details?: { cached_tokens?: number } };
	content?: string; answers?: Record<string, number | null>; error?: string;
};

const NONE = 'none';
const pct = (a: number, b: number) => (b ? `${a}/${b}（${Math.round((100 * a) / b)}%）` : '—');
const q = (xs: number[], p: number) => {
	if (!xs.length) return NaN;
	const s = [...xs].sort((a, b) => a - b);
	return s[Math.min(s.length - 1, Math.floor(p * s.length))];
};

function bundle(out: string) {
	const kinds = KIND_NAMES;
	const system = promptFor(kinds);
	const data = {
		system,
		schema: responseSchema(kinds),
		kinds: Object.fromEntries(kinds.map((k) => [k, KINDS[k].when])),
		system_chars: system.length
	};
	writeFileSync(out, JSON.stringify(data, null, 1));
	console.log(`写好 ${out}：系统提示 ${system.length} 字符，schema ${JSON.stringify(data.schema).length} 字符`);
}

function readRuns(paths: string[]): Raw[] {
	return paths.flatMap((p) => readFileSync(p, 'utf8').split('\n').filter(Boolean).map((l: string) => JSON.parse(l) as Raw));
}

/** 一条 flash 回答 → 选了什么、spec 过没过、哪里不过 */
function judgeFlash(it: Item, r: Raw) {
	if (r.status !== 200 || !r.content) return { chosen: 'error', pass: false, issues: [r.error || `http ${r.status}`], spec: null as unknown, reason: '' };
	let raw: unknown;
	try {
		raw = JSON.parse(r.content);
	} catch {
		return { chosen: 'decode', pass: false, issues: ['回包不是 JSON'], spec: null, reason: '' };
	}
	const res = parseResponse(raw, { seqs: new Set(it.ctx.map((c) => c.seq)) });
	if (!res.fit) return { chosen: NONE, pass: true, issues: [], spec: null, reason: res.reason };
	const kind = ((raw as { visual?: { kind?: string } }).visual?.kind ?? '?') as string;
	if (res.result.ok) return { chosen: kind, pass: true, issues: [], spec: res.result.spec, reason: res.reason };
	return { chosen: kind, pass: false, issues: res.result.issues.map((i) => `${i.path} ${i.msg}`), spec: (raw as { visual: unknown }).visual, reason: res.reason };
}

/** sym / play 判据：只看 plot / formula 且 spec 过了的 */
function symPlay(it: Item, spec: unknown) {
	const s = spec as { kind?: string; params?: { sym: string | null }[]; vars?: { sym: string | null }[]; play?: unknown } | null;
	if (!s || (s.kind !== 'plot' && s.kind !== 'formula')) return { sym: null as boolean | null, play: null as boolean | null };
	const syms = (s.params ?? s.vars ?? []).map((v) => v.sym).filter(Boolean) as string[];
	const sym = it.label.syms ? it.label.syms.some((x) => syms.includes(x)) : null;
	const want = it.label.play;
	const play = want === 'yes' ? s.play != null : want === 'no' ? s.play == null : null;
	return { sym, play };
}

function rocAuc(pos: number[], neg: number[]) {
	if (!pos.length || !neg.length) return NaN;
	let w = 0;
	for (const p of pos) for (const n of neg) w += p > n ? 1 : p === n ? 0.5 : 0;
	return w / (pos.length * neg.length);
}

function table(title: string, rows: { it: Item; chosen: string; pass: boolean }[], spec = true) {
	const fitItems = rows.filter((r) => r.it.label.fit);
	const noItems = rows.filter((r) => !r.it.label.fit);
	const prem = noItems.filter((r) => r.it.label.premise);
	const right = fitItems.filter((r) => r.it.label.ok!.includes(r.chosen as Kind));
	const best = fitItems.filter((r) => r.chosen === r.it.label.best);
	const miss = fitItems.filter((r) => r.chosen === NONE);
	const wrong = noItems.filter((r) => r.chosen !== NONE && r.chosen !== 'error' && r.chosen !== 'decode');
	const drawn = rows.filter((r) => r.chosen !== NONE && r.chosen !== 'error' && r.chosen !== 'decode');
	const usable = right.filter((r) => r.pass);
	console.log(`\n### ${title}（n=${rows.length}）`);
	console.log(`| 指标 | 值 |\n|---|---|`);
	console.log(`| 选对率（该出图的题，选的 kind 在可接受里） | ${pct(right.length, fitItems.length)} |`);
	console.log(`| 选中最合适的 kind | ${pct(best.length, fitItems.length)} |`);
	console.log(`| 漏出率（该出没出） | ${pct(miss.length, fitItems.length)} |`);
	console.log(`| 误出率（不该出却出） | ${pct(wrong.length, noItems.length)} |`);
	console.log(`| 其中前提错的题出了图 | ${pct(prem.filter((r) => r.chosen !== NONE).length, prem.length)} |`);
	if (spec) {
		console.log(`| spec 通过率（出了图的里面） | ${pct(drawn.filter((r) => r.pass).length, drawn.length)} |`);
		console.log(`| 端到端可用（选对且 spec 过） | ${pct(usable.length, fitItems.length)} |`);
	}
	const errs = rows.filter((r) => r.chosen === 'error' || r.chosen === 'decode');
	if (errs.length) console.log(`| 调用失败 / 解码失败 | ${errs.length} |`);
}

function score(goldenPath: string, runPaths: string[], tau: number) {
	const golden = JSON.parse(readFileSync(goldenPath, 'utf8')) as Item[];
	const byId = new Map(golden.map((g) => [g.id, g]));
	const runs = readRuns(runPaths);
	const flash = runs.filter((r) => r.arm === 'flash');
	const jev = runs.filter((r) => r.arm === 'jev');

	if (flash.length) {
		const rows = flash.map((r) => {
			const it = byId.get(r.id)!;
			return { it, r, ...judgeFlash(it, r) };
		});
		table('② Flash 一次调用（选 kind + 填 spec）', rows);
		const sp = rows.map((x) => ({ x, ...symPlay(x.it, x.pass ? x.spec : null) }));
		const symN = sp.filter((s) => s.sym !== null);
		const playN = sp.filter((s) => s.play !== null);
		console.log(`| sym 用对（期望 θ / μ 这类记号、出了 plot/formula 的） | ${pct(symN.filter((s) => s.sym).length, symN.length)} |`);
		console.log(`| play 用对（标了 yes / no 的） | ${pct(playN.filter((s) => s.play).length, playN.length)} |`);
		const nexts = rows.flatMap((x) => {
			try {
				return [(JSON.parse(x.r.content ?? '{}') as { visual?: { next?: string[] } }).visual?.next?.length ?? 0];
			} catch {
				return [];
			}
		});
		console.log(`| next 条数分布 0/1/2 | ${[0, 1, 2].map((k) => nexts.filter((n) => n === k).length).join(' / ')}（相关 / 短 / 能答 看 review 单） |`);
		const ok = flash.filter((r) => r.status === 200);
		const ms = ok.map((r) => r.ms);
		const pin = ok.map((r) => r.usage?.prompt_tokens ?? 0);
		const pout = ok.map((r) => r.usage?.completion_tokens ?? 0);
		const cost = ok.reduce((s, r) => s + (r.usage?.cost ?? 0), 0);
		console.log(`| 总延迟 中位 / p90（非流式，首字 = 总耗时） | ${q(ms, 0.5)} / ${q(ms, 0.9)} ms |`);
		console.log(`| 输入 / 输出 token 中位 | ${q(pin, 0.5)} / ${q(pout, 0.5)} |`);
		console.log(`| 花费（OpenRouter usage.cost 合计 / 每问） | $${cost.toFixed(4)} / $${(cost / Math.max(1, ok.length)).toFixed(5)} |`);
		const ups = new Map<string, number>();
		for (const r of flash) ups.set(`${r.up ?? '?'} ${r.provider ?? ''}`.trim(), (ups.get(`${r.up ?? '?'} ${r.provider ?? ''}`.trim()) ?? 0) + 1);
		console.log(`| 上游（x-classlive-up + 接单供应商） | ${[...ups].map(([k, v]) => `${k} ×${v}`).join('，')} |`);
		const issueCount = new Map<string, number>();
		for (const x of rows) for (const i of x.issues) issueCount.set(i.replace(/\[\d+\]/g, '[i]').slice(0, 60), (issueCount.get(i.replace(/\[\d+\]/g, '[i]').slice(0, 60)) ?? 0) + 1);
		if (issueCount.size) console.log(`\nspec 不过的原因：\n${[...issueCount].sort((a, b) => b[1] - a[1]).map(([k, v]) => `- ${k} ×${v}`).join('\n')}`);
		table('② Flash（去掉 soft 标注）', rows.filter((x) => !x.it.label.soft));
		const bad = rows.filter((x) => (x.it.label.fit && !x.it.label.ok!.includes(x.chosen as Kind)) || (!x.it.label.fit && x.chosen !== NONE));
		if (bad.length) console.log(`\n选错的题：${bad.map((x) => `${x.it.id}(${x.chosen}${x.it.label.fit ? `≠${x.it.label.ok!.join('/')}` : '，应不出'})`).join(' ')}`);
	}

	if (jev.length) {
		const rows = jev.map((r) => {
			const it = byId.get(r.id)!;
			const a = r.answers ?? {};
			const fitP = a.FIT ?? null;
			const kinds = KIND_NAMES.map((k) => [k, a[k] ?? -1] as const).sort((x, y) => y[1] - x[1]);
			const chosen = r.status !== 200 || fitP === null ? 'error' : fitP >= tau ? kinds[0][0] : NONE;
			return { it, r, chosen, pass: true, fitP, top: kinds[0][0] as Kind };
		});
		table(`① Jev 每 kind 一问取最高（FIT ≥ ${tau} 才出）`, rows, false);
		const pos = rows.filter((x) => x.it.label.fit && x.fitP !== null).map((x) => x.fitP!);
		const neg = rows.filter((x) => !x.it.label.fit && x.fitP !== null).map((x) => x.fitP!);
		console.log(`| FIT 概率 AUC（该出 vs 不该出） | ${rocAuc(pos, neg).toFixed(3)} |`);
		const topRight = rows.filter((x) => x.it.label.fit && x.it.label.ok!.includes(x.top));
		console.log(`| 只看 kind（不管 FIT）：最高分 kind 在可接受里 | ${pct(topRight.length, rows.filter((x) => x.it.label.fit).length)} |`);
		const ms = jev.filter((r) => r.status === 200).map((r) => r.ms);
		console.log(`| 延迟 中位 / p90 | ${q(ms, 0.5)} / ${q(ms, 0.9)} ms |`);
		// 在本集上挑阈值（偏乐观，只作参考；定阈值要另一批题）
		let bestTau = tau, bestAcc = -1;
		for (let t = 0.05; t < 1; t += 0.05) {
			const acc = rows.filter((x) => x.fitP !== null && (x.fitP >= t) === x.it.label.fit).length;
			if (acc > bestAcc) [bestAcc, bestTau] = [acc, t];
		}
		console.log(`| 本集最佳阈值（偏乐观） | ${bestTau.toFixed(2)} → 出 / 不出 判对 ${bestAcc}/${rows.length} |`);
	}

	if (jev.length && flash.length) {
		const fl = new Map(flash.map((r) => [r.id, r]));
		const rows = jev.flatMap((r) => {
			const it = byId.get(r.id)!;
			const f = fl.get(r.id);
			if (!f) return [];
			const gate = (r.answers?.FIT ?? 0) >= tau;
			const j = judgeFlash(it, f);
			return [{ it, chosen: gate ? j.chosen : NONE, pass: gate ? j.pass : true }];
		});
		table(`①+② Jev 先判要不要（≥ ${tau}），要才用 Flash 的结果（离线组合，不另调用）`, rows);
		console.log(`| 省下的 Flash 调用 | ${pct(rows.filter((x) => x.chosen === NONE).length, rows.length)} |`);
	}
}

function review(goldenPath: string, runPath: string, out: string) {
	const golden = JSON.parse(readFileSync(goldenPath, 'utf8')) as Item[];
	const runs = new Map(readRuns([runPath]).filter((r) => r.arm === 'flash').map((r) => [r.id, r]));
	const md: string[] = ['# 问答出图 V0 人工抽读单', '', '每题勾三样：图与原文矛盾（数 / 线 / 结论跟老师说的对不上）· next 相关 / 短 / 能用这段答 · sym 记号自然', ''];
	for (const it of golden) {
		const r = runs.get(it.id);
		if (!r) continue;
		const j = judgeFlash(it, r);
		md.push(`## ${it.id} ${it.disc} · ${it.q}`, `标注：${JSON.stringify(it.label)}  →  选了 **${j.chosen}**${j.pass ? '' : '（spec 不过：' + j.issues.join('；') + '）'}`);
		if (j.reason) md.push(`reason：${j.reason}`);
		if (j.spec) md.push('```json', JSON.stringify(j.spec, null, 1).slice(0, 2500), '```');
		md.push('<details><summary>原文</summary>', '', it.ctx.map((c) => `[#${c.seq}] ${c.text}`).join('\n'), '</details>', '', '- [ ] 与原文矛盾  - [ ] next 不相关 / 答不了  - [ ] 记号别扭', '');
	}
	writeFileSync(out, md.join('\n'));
	console.log(`写好 ${out}（${runs.size} 题）`);
}

const [cmd, ...rest] = process.argv.slice(2);
const tauAt = rest.indexOf('--tau');
const tau = tauAt >= 0 ? Number(rest.splice(tauAt, 2)[1]) : 0.5;
if (cmd === 'bundle') bundle(rest[0]);
else if (cmd === 'score') score(rest[0], rest.slice(1), tau);
else if (cmd === 'review') review(rest[0], rest[1], rest[2]);
else console.log('用法：bundle <out> | score <golden> <run.jsonl>… [--tau 0.5] | review <golden> <run.jsonl> <out.md>');
