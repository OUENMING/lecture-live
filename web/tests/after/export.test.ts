// `lib/after/export.ts`：下载文件的名字与 Markdown 正文。日期一律是上课那天的**本地**日期（不是 UTC 那天）。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fileBase, noteFileName, noteTitle, toMarkdown } from '../../src/lib/after/export.ts';
import type { SessionMeta } from '../../src/lib/store/index.ts';
import { useFakeStorage } from '../helpers/storage.ts';

useFakeStorage();
// 本地 0:30 开课：UTC 在东边时区是前一天 —— 名字里必须是本地那天
const AT = new Date(2026, 5, 2, 0, 30).getTime();
const meta = (course: string): SessionMeta => ({ session_id: 'web-x', course, started_at: AT, ended_at: AT + 3_000_000, acked_seq: 2 });

test('字幕文件名：课名-本地日期；没起名用 ClassLive；斜杠这类换成 -', () => {
	assert.equal(fileBase(meta('ECON10770')), 'ECON10770-2026-06-02');
	assert.equal(fileBase(meta('  ')), 'ClassLive-2026-06-02');
	assert.equal(fileBase(meta('A/B:C')), 'A-B-C-2026-06-02');
	assert.equal(fileBase(null), 'ClassLive-class');
});

test('笔记名：显示名 + 本地日期 + 笔记；文件名再去掉不许的字符', () => {
	assert.equal(noteTitle(meta('ECON10770')), 'ECON10770 2026-06-02 笔记');
	assert.equal(noteFileName(meta('A/B')), 'A-B 2026-06-02 笔记.html');
	assert.equal(noteTitle(meta('')), '未命名的课 2026-06-02 笔记');
});

test('Markdown：❓ 标记、MM:SS、没译出的句子写明', () => {
	const md = toMarkdown(meta('ECON10770'), [
		{ session_id: 'web-x', seq: 1, en: 'Demand.', zh: '需求。', t_s: 65 },
		{ session_id: 'web-x', seq: 2, en: 'Supply.', zh: '', t_s: 70 }
	], new Set([2]));
	assert.match(md, /\*\*\[01:05\]\*\* Demand\.\n\n需求。/);
	assert.match(md, /❓ \*\*\[01:10\]\*\* Supply\.\n\n（这句没译出）/);
	assert.match(md, /· 2 句/);
});
