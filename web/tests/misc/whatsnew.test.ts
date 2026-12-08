// web/tests/misc/whatsnew.test.ts —— 网页版版号 + 更新弹窗该弹哪几版（lib/whatsnew.ts）
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { WEB_RELEASES, WEB_VERSION, cmpVer, markSeen, pendingReleases } from '../../src/lib/whatsnew.ts';

/** 像 localStorage：数据是自身可枚举属性（Object.keys 能列出来），方法在原型上 */
function fakeStore(init: Record<string, string> = {}): Storage {
	const proto = {
		getItem(this: Record<string, string>, k: string) {
			return Object.hasOwn(this, k) ? this[k] : null;
		},
		setItem(this: Record<string, string>, k: string, v: string) {
			this[k] = String(v);
		}
	};
	return Object.assign(Object.create(proto), init) as Storage;
}

test('版号：package.json 的 version = 更新记录最新一版；版号逐版严格变大、格式 x.y.z', () => {
	const pkg = JSON.parse(readFileSync(new URL('../../package.json', import.meta.url), 'utf8'));
	assert.equal(pkg.version, WEB_VERSION, '发新版要两处一起改');
	for (const r of WEB_RELEASES) assert.match(r.ver, /^\d+\.\d+\.\d+$/, r.ver);
	for (let i = 1; i < WEB_RELEASES.length; i++) assert.ok(cmpVer(WEB_RELEASES[i - 1].ver, WEB_RELEASES[i].ver) > 0, WEB_RELEASES[i].ver);
	for (const r of WEB_RELEASES) assert.ok(r.lines.length >= 1 && r.lines.length <= 4, `${r.ver} 每版 1–4 条`);
});

test('cmpVer 按数字比，不按字典序（1.10.0 > 1.9.0）', () => {
	assert.ok(cmpVer('1.10.0', '1.9.0') > 0);
	assert.equal(cmpVer('1.2.0', '1.2.0'), 0);
	assert.ok(cmpVer('1.2.0', '1.2.1') < 0);
});

test('弹哪几版：看过的之后的都弹；看过最新的不弹；第一次来的不弹且记成已看', () => {
	const used = { 'cl.pass': 'x' };
	assert.deepEqual(pendingReleases(fakeStore({ ...used, 'cl.whatsnew.seen': WEB_VERSION })), []);
	const older = WEB_RELEASES[1].ver;
	assert.deepEqual(pendingReleases(fakeStore({ ...used, 'cl.whatsnew.seen': older })).map((r) => r.ver), [WEB_VERSION]);
	const fresh = fakeStore();
	assert.deepEqual(pendingReleases(fresh), []);
	assert.equal(fresh.getItem('cl.whatsnew.seen'), WEB_VERSION);
	const s = fakeStore(used);
	markSeen('1.1.0', s);
	assert.equal(s.getItem('cl.whatsnew.seen'), '1.1.0');
});

test('老格式（12-02 上午存的是日期）：同一天后发的 1.2.0 照样会弹', () => {
	const st = fakeStore({ 'cl.pass': 'x', 'cl.whatsnew.seen': '2026-12-02' });
	const vers = pendingReleases(st).map((r) => r.ver);
	// 1.2.0 之后又发过版时，1.2.0 会被「最多摊 3 版」挤掉 —— 判据跟着 WEB_RELEASES 算，不写死
	assert.deepEqual(vers, WEB_RELEASES.filter((r) => cmpVer(r.ver, '1.1.0') > 0).slice(0, 3).map((r) => r.ver));
	assert.ok(!vers.includes('1.1.0'), '那天上午看过的 1.1.0 不再弹');
	assert.deepEqual(
		pendingReleases(fakeStore({ 'cl.pass': 'x', 'cl.whatsnew.seen': '2026-12-01' })).map((r) => r.ver),
		WEB_RELEASES.filter((r) => cmpVer(r.ver, '1.0.0') > 0).slice(0, 3).map((r) => r.ver)
	);
});
