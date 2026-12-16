// web/tests/translate/filler.test.ts —— 整句附和词判定（lib/translate/filler.ts）
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fillerZh, isBackchannel, isBackchannelDraft, stripInlineBackchannel } from '../../src/lib/translate/filler.ts';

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

test('stripInlineBackchannel：句中独立成句的 Mm-hm. / Mm-hmm. 去掉（boluo 12-15 原句）', () => {
	assert.equal(stripInlineBackchannel('Are reliable. Mm-hm. Okay? Mm-hm. As an auditor.'), 'Are reliable. Okay? As an auditor.');
	assert.equal(stripInlineBackchannel('Mm-hmm. The quality of the exam paper.'), 'The quality of the exam paper.');
	assert.equal(stripInlineBackchannel('One measures about quantity. Mm-hmm. And the other one measures about quality.'),
		'One measures about quantity. And the other one measures about quality.');
	assert.equal(stripInlineBackchannel('Feedback. mm-hm! Why I lost so many marks.'), 'Feedback. Why I lost so many marks.');
});

test('stripInlineBackchannel：不该动的不动', () => {
	for (const s of [
		' Mm-hm.', // 整句：归 fillerZh / isBackchannel
		'Okay. So, observation takes this point.', // Okay / Right / Yeah 常是真话
		'Right? Mm-hm? You save the trouble.', // 问句形式不动
		'He said mm-hm and left.', // 夹在句子里的词
		'No backchannel here.'
	])
		assert.equal(stripInlineBackchannel(s), s, s);
});
