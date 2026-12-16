// lib/ai/flag.ts 的判据：「问」格默认关；?ask=1 打开并记住；?ask=0 关掉并清除。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { askEnabled, ASK_FLAG_KEY } from '../../src/lib/ai/flag.ts';
import * as storage from '../../src/lib/store/local.ts';
import { useFakeStorage } from '../helpers/storage.ts';

beforeEach(() => useFakeStorage());

test('默认不显示「问」格', () => {
	assert.equal(askEnabled(''), false);
	assert.equal(askEnabled('?session=s_0123456789ab'), false);
	assert.equal(storage.get(ASK_FLAG_KEY), null);
});

test('?ask=1 打开并记住；之后不带参数也开；?ask=0 关掉并清除；手写 cl.ask=1 也算', () => {
	assert.equal(askEnabled('?ask=1'), true);
	assert.equal(storage.get(ASK_FLAG_KEY), '1');
	assert.equal(askEnabled(''), true);
	assert.equal(askEnabled('?ask=0'), false);
	assert.equal(storage.get(ASK_FLAG_KEY), null);
	storage.set(ASK_FLAG_KEY, '1');
	assert.equal(askEnabled(new URLSearchParams('')), true);
});
