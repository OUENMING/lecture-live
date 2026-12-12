// 本机会话号：造出来的一定认得出；别的形状（服务端号、少位、大写）不认。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { isLocalSessionId, newLocalSessionId } from '../../src/lib/store/session-id.ts';

test('按本地时间拼、随机段取 6 位小写十六进制', () => {
	const id = newLocalSessionId(new Date(2026, 11, 2, 9, 5, 7), 'ABCDEF12-3456-7890-abcd-ef0123456789');
	assert.equal(id, 'web-20261202-090507-abcdef');
	assert.ok(isLocalSessionId(id));
	assert.ok(isLocalSessionId(newLocalSessionId()));
});

test('别的形状不认', () => {
	for (const v of ['s_0123456789ab', 'web-20261202-0905-abcdef', 'web-20261202-090507-ABCDEF', '', null, 42]) {
		assert.equal(isLocalSessionId(v), false, String(v));
	}
});
