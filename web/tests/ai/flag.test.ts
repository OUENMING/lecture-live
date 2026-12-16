// lib/ai/flag.ts 的判据：「问」格默认显示（Owen 12-16 批上线）；?ask=0 关掉并记住；?ask=1 回到默认。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { askEnabled, ASK_FLAG_KEY } from '../../src/lib/ai/flag.ts';
import * as storage from '../../src/lib/store/local.ts';
import { useFakeStorage } from '../helpers/storage.ts';

beforeEach(() => useFakeStorage());

test('默认显示「问」格', () => {
	assert.equal(askEnabled(''), true);
	assert.equal(askEnabled('?session=s_0123456789ab'), true);
	assert.equal(storage.get(ASK_FLAG_KEY), null);
});

test('?ask=0 关掉并记住；之后不带参数也关；?ask=1 清掉回到默认；手写 cl.ask=0 也算', () => {
	assert.equal(askEnabled('?ask=0'), false);
	assert.equal(storage.get(ASK_FLAG_KEY), '0');
	assert.equal(askEnabled(''), false);
	assert.equal(askEnabled('?ask=1'), true);
	assert.equal(storage.get(ASK_FLAG_KEY), null);
	storage.set(ASK_FLAG_KEY, '0');
	assert.equal(askEnabled(new URLSearchParams('')), false);
	storage.set(ASK_FLAG_KEY, '1');
	assert.equal(askEnabled(''), true, '老的 cl.ask=1 记录照样是开');
});
