// web/tests/translate/filler.test.ts —— 整句附和词判定（lib/translate/filler.ts）
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fillerZh, isBackchannel, isBackchannelDraft } from '../../src/lib/translate/filler.ts';

test('整句附和词：大小写 / 首尾标点 / 空白不计', () => {
	for (const s of ['Yeah.', 'yeah', ' YEAH! ', '"Yes."', 'Okay.', 'Um…', 'Mm-hmm.', 'Right.']) {
		assert.notEqual(fillerZh(s), null, s);
	}
	assert.equal(fillerZh('Yeah.'), '是的。');
});

test('不是整句附和词就不管（照常翻译）', () => {
	for (const s of ['', '...', 'Yeah, right.', 'Yeah yeah', 'Right angle.', 'OK so next slide.', 'Sinopec.', 'Right?', 'Okay?']) {
		assert.equal(fillerZh(s), null, s);
	}
});

// 2026-12-02：12-01 那节课 Soniox 复读吐的就是 "All right."（2548 句里 1809 句），
// 词表里没它 → 一句没本地化，全排队去翻译。写法会披成 All right. / Alright! / ALL  RIGHT，都得认。
test('"All right." / "Alright." 本地给「好。」（词表新增）', () => {
	for (const s of ['All right.', 'all right', 'Alright!', 'ALRIGHT.', '  All   right  ']) {
		assert.equal(fillerZh(s), '好。', s);
	}
	assert.equal(fillerZh('All right?'), null, '问句仍然交给模型');
	assert.equal(fillerZh('All right, so next slide.'), null, '句子里夹着的不算整句');
});

test('isBackchannel：整句附和词（含问句、12-02 线上的 "Mm-hm."）不上屏；夹在句子里的、正常短句照常', () => {
	for (const s of ['Mm-hm.', 'Mm-hmm.', ' Okay.', 'Okay?', 'Right?', 'Yeah.', 'All right.', 'Mhm.', 'Uh-huh.']) {
		assert.equal(isBackchannel(s), true, s);
	}
	for (const s of ['Okay, so the market.', 'Yeah, right.', 'Of shares.', '500.', 'Employment.', 'So.', 'Ah, okay.', '']) {
		assert.equal(isBackchannel(s), false, s);
	}
	assert.equal(fillerZh('Mm-hm.'), '嗯。', '本地给中文，不排队去翻译');
	assert.equal(fillerZh('Okay?'), null, '翻译那边问句照旧交给模型（只是不上屏）');
});

test('isBackchannelDraft：正长成附和词的半截草稿先不上屏，真句子照常', () => {
	for (const s of ['Mm', 'Mm-h', 'All', 'All rig', 'Ok', 'Yeah', 'Okay?']) assert.equal(isBackchannelDraft(s), true, s);
	for (const s of ['All of these', 'Okay so', 'So', 'The market', 'Yesterday', '']) assert.equal(isBackchannelDraft(s), false, s);
});
