// tail-glide.ts 的认句判据（逐格 FLIP 本身要 DOM，靠逐帧量具验：docs/HANDOFF-20261213-allo-caption-final.md）
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { sameLine } from '../../src/lib/ui/tail-glide.ts';

test('只差一个词的两句不认成一句（6 个字母不够）', () => {
	assert.equal(sameLine('What are the inputs?', 'What are the outputs?'), 0);
});

test('同一句：标点、大小写不算，返回公共前缀长度', () => {
	assert.equal(sameLine("So those are just", 'so, those are JUST the'), 'sothosearejust'.length);
});

test('新草稿刚冒出个开头：短的看全长，多个候选时长的分高', () => {
	const short = sameLine('So', 'So those are just the');
	const long = sameLine('So those are just', 'So those are just the');
	assert.equal(short, 2);
	assert.ok(long > short);
});

test('空串不算对上', () => {
	assert.equal(sameLine('', 'anything'), 0);
	assert.equal(sameLine('', ''), 0);
});
