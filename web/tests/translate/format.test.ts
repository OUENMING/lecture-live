// 两行格式的解析判据：桌面 `translator._StreamParser` 的容错口径（增量切分后结果必须一致）。
// 判的是「屏幕最终显示什么」，不是中间态；每条用例都同时跑「一次喂完」和「逐字符喂」。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { TwoLineParser, enFixTruncated, looksLikeEcho } from '../../src/lib/translate/format.ts';

function run(deltas: readonly string[], enRaw = 'asr raw'): { en: string; zh: string } {
	const p = new TwoLineParser();
	for (const d of deltas) p.feed(d);
	return p.result(enRaw);
}

test('标准两行：ZH / EN 各归各位', () => {
	const r = run(['ZH: 期中考试覆盖第一到三章。\n', 'EN: The midterm covers chapters one to three.']);
	assert.equal(r.zh, '期中考试覆盖第一到三章。');
	assert.equal(r.en, 'The midterm covers chapters one to three.');
});

test('逐字符喂与一次喂完结果相同（标记被切开也一样）', () => {
	const text = 'ZH: 期中考试覆盖第一到三章。\nEN: The midterm covers chapters one to three.';
	const once = run([text]);
	const chars = run([...text]);
	assert.deepEqual(chars, once);
});

test('全角冒号也认', () => {
	const r = run(['ZH：期中考试。\nEN：The midterm.']);
	assert.equal(r.zh, '期中考试。');
	assert.equal(r.en, 'The midterm.');
});

test('模型不按格式（没 ZH: 标记）→ 攒够 24 字符后全当中文', () => {
	const r = run(['这是一句没有标记的中文译文，长度足够触发兜底判据。']);
	assert.ok(r.zh.startsWith('这是一句没有标记的中文译文'));
});

test('英文段混入中文 → 回退 ASR 原文', () => {
	const r = run(['ZH: 中文。\nEN: 英文 mixed 中文'], 'the raw asr');
	assert.equal(r.en, 'the raw asr');
});

test('没有 ZH: 标记 → 全文当中文、英文回退原文（与桌面 wait_zh 兜底同）', () => {
	const r = run(['EN: only english, no marker at all.'], 'the raw asr');
	assert.equal(r.en, 'the raw asr');
	assert.equal(r.zh, 'EN: only english, no marker at all.');
});

test('回显判据：术语表 / 空 / 长输入短输出', () => {
	assert.equal(looksLikeEcho('', 'x'), true);
	assert.equal(looksLikeEcho('课程术语：…', 'x'), true);
	assert.equal(looksLikeEcho('短', 'one two three four five six seven eight nine ten'), true);
	assert.equal(looksLikeEcho('这是一句正常的译文', 'hello there'), false);
});

test('增量回调：中文先到、英文后到（首字打点靠它）', () => {
	const zh: string[] = [];
	const en: string[] = [];
	const p = new TwoLineParser((d) => zh.push(d), (d) => en.push(d));
	p.feed('ZH: 期中');
	p.feed('考试。\nEN: The mid');
	p.feed('term.');
	p.result('x');
	// 逐条增量按桌面口径**不裁空白**（`ZH:` 后面的那个空格属于第一个 delta）；整段 result 才裁
	assert.equal(zh.join('').trim(), '期中考试。');
	assert.equal(en.join('').trim(), 'The midterm.');
});

// ⭐ 2026-11-20 网页用户课：长句的 EN 段被 220 token 截断，截断版覆盖了完整原文（句子是编的，同形状）
const LONG_RAW =
	"so the firm keeps raising output, um, and if you remember when we drew the cost curve last week, marginal cost starts climbing once the factory runs near capacity, which pushes the supply curve up and to the left, and that is why the price rises in the short run. Does everyone see why the curve bends?";

test('EN 段被截断（原文有句末标点、修正版没有且更短）→ 回退原文', () => {
	const r = run(['ZH: 所以企业不断提高产量……大家明白曲线为什么会弯吗？\n', 'EN: so the firm keeps raising output, um, and if you remember when we drew the'], LONG_RAW);
	assert.equal(r.en, LONG_RAW);
	assert.equal(r.zh, '所以企业不断提高产量……大家明白曲线为什么会弯吗？');
});

test('正常矫正（改词、删重复、带句末标点）不回退', () => {
	const raw = 'So the the midterm covers chapter one two three.';
	const r = run(['ZH: 期中考试覆盖第一到三章。\nEN: So the midterm covers chapters one to three.'], raw);
	assert.equal(r.en, 'So the midterm covers chapters one to three.');
});

test('修正版不到原文一半 → 回退原文（即使碰巧以句号结尾）', () => {
	const r = run(['ZH: 某句。\nEN: So the firm keeps raising output.'], LONG_RAW);
	assert.equal(r.en, LONG_RAW);
});

test('原文没句末标点（本地 ASR）时，修正版没标点不算截断', () => {
	const raw = 'and the price goes up when demand rises';
	const r = run(['ZH: 需求上升时价格上涨\nEN: and the price goes up when demand rises'], raw);
	assert.equal(r.en, raw);
	assert.equal(enFixTruncated('and the price goes up when demand', raw), false);
});

// ⭐ 2026-12-03：模型偶发**倒序**输出（`EN:` 在前、`ZH:` 在后）→ EN 行不许混进中文。
// 桌面 `tests/test_stream_parser_order.py` 是同一组用例。
const EN_LINE = 'The world and where, where heading and so on.';
const ZH_LINE = '世界以及哪里，哪里的走向等等。';
const EN_BLOCK = `EN: ${EN_LINE}\n`;
const ZH_BLOCK = `ZH: ${ZH_LINE}\n`;

function assertReversed(r: { en: string; zh: string }, zhOut?: string): void {
	assert.equal(r.zh, ZH_LINE);
	assert.equal(r.en, EN_LINE);
	for (const s of [r.zh, r.en]) {
		assert.ok(!s.includes('EN:') && !s.includes('EN：') && !s.includes('ZH:') && !s.includes('ZH：'), s);
		assert.ok(!/^EN/.test(s), s);
	}
	if (zhOut !== undefined) assert.ok(!zhOut.includes('world') && !zhOut.includes('EN:'), zhOut);
}

test('倒序（整块喂）：en = EN 段、zh = ZH 段', () => {
	const r = run([EN_BLOCK + ZH_BLOCK], 'asr raw');
	assertReversed(r);
});

test('倒序（逐字符喂）：中文回调里不许先闪英文', () => {
	const text = EN_BLOCK + ZH_BLOCK;
	const zh: string[] = [];
	const en: string[] = [];
	const p = new TwoLineParser((d) => zh.push(d), (d) => en.push(d));
	for (const c of text) p.feed(c);
	assertReversed(p.result('asr raw'), zh.join(''));
	assert.ok(en.join('').includes('world'));
	assert.ok(zh.join('').includes('世界'));
});

test('倒序（随机切块喂，定种子）：与整块喂结果一致', () => {
	const text = EN_BLOCK + ZH_BLOCK;
	let seed = 20261204;
	const rnd = (): number => {
		seed = (seed * 1103515245 + 12345) % 2147483648;
		return seed / 2147483648;
	};
	for (let n = 0; n < 60; n++) {
		const chunks: string[] = [];
		let i = 0;
		while (i < text.length) {
			const take = 1 + Math.floor(rnd() * 7);
			chunks.push(text.slice(i, i + take));
			i += take;
		}
		const zh: string[] = [];
		const p = new TwoLineParser((d) => zh.push(d));
		for (const c of chunks) p.feed(c);
		assertReversed(p.result('asr raw'), zh.join(''));
	}
});

test('倒序 + 全角冒号', () => {
	assertReversed(run([`EN： ${EN_LINE}\nZH： ${ZH_LINE}\n`], 'asr raw'));
	assertReversed(run([...`EN： ${EN_LINE}\nZH： ${ZH_LINE}\n`], 'asr raw'));
});

test('倒序 + 标记被切开（E|N: … / Z|H: …）', () => {
	const text = EN_BLOCK + ZH_BLOCK;
	const deltas: string[] = [];
	for (let i = 1; i < text.length; i += 2) deltas.push(text.slice(i - 1, i + 1));
	if (deltas.join('') !== text) deltas.push(text.slice(deltas.join('').length));
	assertReversed(run(deltas, 'asr raw'));
});

test('倒序 + 前面有噪声', () => {
	assertReversed(run([`Here you go:\n${EN_BLOCK}${ZH_BLOCK}`], 'asr raw'));
});

test('只有 EN: 没等到 ZH: → 与桌面同的老兜底（全文当中文、英文用原文）', () => {
	const r = run(['EN: only english, no marker at all.'], 'the raw asr');
	assert.equal(r.en, 'the raw asr');
	assert.equal(r.zh, 'EN: only english, no marker at all.');
});

test('正序回归：倒序支持不影响正序（整块 / 逐字符）', () => {
	const text = `ZH: ${ZH_LINE}\nEN: ${EN_LINE}`;
	for (const deltas of [[text], [...text]]) {
		const r = run(deltas, 'asr raw');
		assert.equal(r.zh, ZH_LINE);
		assert.equal(r.en, EN_LINE);
	}
});
