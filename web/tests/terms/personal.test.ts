// `lib/terms/personal.ts` 的判据：合并口径（text ∪ auto − auto_del）与服务端
// `web-terms-core.personalTerms` **同口径** —— 两边跑同一组数（personal-cases.json；
// Worker 侧 server/asr-worker/test-web-terms-auto.mjs 读同一份，改表要连那边一起改）。
// 外加 auto 层本机缓存的存取与旧缓存兼容。不连服务器、不花 key。
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { beforeEach, test } from 'node:test';
import { autoTerms, personalTerms, saveAutoTerms } from '../../src/lib/terms/personal.ts';

interface Case {
	name: string;
	text: string;
	auto: { en?: string; zh?: string; n?: number }[];
	auto_del: string[];
	want: string[];
}

// ⭐ 与 Worker 侧同一份表（唯一真源）：服务端 personalTerms(entry) 与这边
// personalTerms(text, auto, auto_del) 必须给出同一个 want。
const CASES: Case[] = JSON.parse(
	readFileSync(new URL('./personal-cases.json', import.meta.url), 'utf8')
) as Case[];

class FakeStorage {
	readonly map = new Map<string, string>();
	getItem(k: string): string | null {
		return this.map.get(k) ?? null;
	}
	setItem(k: string, v: string): void {
		this.map.set(k, String(v));
	}
	removeItem(k: string): void {
		this.map.delete(k);
	}
}

beforeEach(() => {
	(globalThis as unknown as { localStorage: FakeStorage }).localStorage = new FakeStorage();
});

test('personalTerms：与服务端同口径 —— 两边同一组表（personal-cases.json）', () => {
	assert.ok(CASES.length >= 5, '表别被误删');
	for (const c of CASES) {
		assert.deepEqual(personalTerms(c.text, c.auto, c.auto_del), c.want, c.name);
	}
});

test('personalTerms：auto / autoDel 没有就当空（旧回包、旧调用零感知）', () => {
	assert.deepEqual(personalTerms('a\nb'), ['a', 'b']);
	assert.deepEqual(personalTerms('a', [{ en: 'B', n: 1 }]), ['a', 'B'], 'autoDel 缺省当空');
	assert.deepEqual(personalTerms('', [{ en: 'B', n: 1 }]), ['B'], 'text 空照样并 auto');
});

test('autoTerms / saveAutoTerms：本机缓存镜像 + 旧缓存兼容', () => {
	assert.deepEqual(autoTerms('ECON10770'), [], '没存过 → 空');
	saveAutoTerms('ECON10770', [
		{ en: 'Deadweight Loss', zh: '无谓损失', n: 3 },
		{ en: 'Beta', zh: '', n: 1 }
	]);
	assert.deepEqual(autoTerms('ECON10770'), [
		{ en: 'Deadweight Loss', zh: '无谓损失', n: 3 },
		{ en: 'Beta', zh: '', n: 1 }
	]);
	assert.deepEqual(autoTerms(' econ10770 '), [
		{ en: 'Deadweight Loss', zh: '无谓损失', n: 3 },
		{ en: 'Beta', zh: '', n: 1 }
	], '课名折叠（trim + 小写）后是同一个键');
	saveAutoTerms('ECON10770', []);
	assert.deepEqual(autoTerms('ECON10770'), [], '空列表删键，不留空壳');
	// 旧缓存 / 坏数据不炸：非数组、没有 en 的行都当空 / 滤掉
	const ls = (globalThis as unknown as { localStorage: FakeStorage }).localStorage;
	ls.setItem('cl.autoTerms.x', '不是数组');
	assert.deepEqual(autoTerms('X'), []);
	ls.setItem('cl.autoTerms.y', JSON.stringify([{ zh: '没有 en' }, { en: 'ok', n: 1 }]));
	assert.deepEqual(autoTerms('Y'), [{ en: 'ok', n: 1 }], '缺 en 的行滤掉，不炸');
});
