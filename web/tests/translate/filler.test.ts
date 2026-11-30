// web/tests/translate/filler.test.ts —— 整句附和词判定（lib/translate/filler.ts）
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fillerZh } from '../../src/lib/translate/filler.ts';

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
