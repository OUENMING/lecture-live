// lib/store/local.ts：存储抛异常 / 没有存储时一律退回默认，不抛；枚举只用标准接口。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import * as storage from '../../src/lib/store/local.ts';
import { dropStorage, useFakeStorage, type FakeStorage } from '../helpers/storage.ts';

let s: FakeStorage;
beforeEach(() => {
	s = useFakeStorage({ 'cl.a': '1', 'cl.b.x': '{"n":2}', 'cl.b.y': 'bad{', other: 'z' });
});

test('读写删 + JSON + 按前缀列键', () => {
	assert.equal(storage.get('cl.a'), '1');
	assert.equal(storage.get('nope'), null);
	assert.deepEqual(storage.getJSON('cl.b.x', null), { n: 2 });
	assert.equal(storage.getJSON('cl.b.y', 'fb'), 'fb', '坏 JSON 给默认');
	assert.equal(storage.set('k', 'v'), true);
	assert.equal(s.getItem('k'), 'v');
	assert.equal(storage.setJSON('j', [1]), true);
	assert.equal(s.getItem('j'), '[1]');
	storage.remove('k');
	assert.equal(s.getItem('k'), null);
	assert.deepEqual(storage.keys('cl.b.').sort(), ['cl.b.x', 'cl.b.y']);
});

test('边遍历边删也安全（keys 先收齐）', () => {
	for (const k of storage.keys('cl.')) storage.remove(k);
	assert.deepEqual([...s.map.keys()], ['other']);
});

test('隐私窗口：每个操作都抛 → 默认值，不抛', () => {
	s.throwOn = new Set(['get', 'set', 'remove', 'key']);
	assert.equal(storage.get('cl.a'), null);
	assert.equal(storage.getJSON('cl.a', 7), 7);
	assert.equal(storage.set('k', 'v'), false);
	assert.doesNotThrow(() => storage.remove('cl.a'));
	assert.deepEqual(storage.keys('cl.'), []);
});

test('根本没有 localStorage（Node / 被禁）→ 默认值', () => {
	dropStorage();
	assert.equal(storage.get('cl.a'), null);
	assert.equal(storage.set('k', 'v'), false);
	assert.deepEqual(storage.keys(''), []);
});
