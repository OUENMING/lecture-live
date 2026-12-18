// lib/ai/thread.ts + store/idb.ts 的判据（总筹 12-16）：
//   ① 线程存本机、重开还在、清空这一节不动别节、封顶 THREAD_MAX；打不开退回内存
//   ② 主库 classlive 还是版本 1、表与内容一个不少（线程单开 cl-hub 库，不升主库）
//   ③「删除我的全部数据」（store.deleteAll）连 cl-hub 一起删
import 'fake-indexeddb/auto';
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { indexedDB as fakeIdb } from 'fake-indexeddb';
import { openThreads, historyOf, THREAD_MAX, type ThreadMessage } from '../../src/lib/ai/thread.ts';
import { openStore } from '../../src/lib/store/idb.ts';

let n = 0;
const names = () => {
	n += 1;
	return { main: `classlive-t${n}-${Date.now()}`, hub: `cl-hub-t${n}-${Date.now()}` };
};
const user = (text: string, at = 1): ThreadMessage => ({ role: 'user', text, at });
const bot = (text: string, at = 2): ThreadMessage => ({ role: 'assistant', parts: [{ type: 'text', text, verified: true }, { type: 'cite', refs: [] }], found: true, at });

test('① 线程：重开还在、清空只清这一节、封顶；打不开退回内存', async () => {
	const { hub } = names();
	const a = await openThreads({ indexedDB: fakeIdb, name: hub });
	assert.equal(a.persistent, true);
	await a.append('s_a', user('q1'));
	await a.append('s_a', bot('a1'));
	await a.append('s_b', user('别的课'));
	const b = await openThreads({ indexedDB: fakeIdb, name: hub });
	assert.deepEqual((await b.load('s_a')).map((m) => m.role), ['user', 'assistant']);
	await b.clear('s_a');
	assert.deepEqual(await b.load('s_a'), []);
	assert.equal((await b.load('s_b')).length, 1);
	for (let i = 0; i < THREAD_MAX + 5; i++) await b.append('s_c', user(`q${i}`, i));
	const c = await b.load('s_c');
	assert.equal(c.length, THREAD_MAX);
	assert.equal((c[0] as { text: string }).text, 'q5', '丢最旧的');
	assert.deepEqual(historyOf([user('q'), bot('答')], 4), [{ role: 'user', text: 'q' }, { role: 'assistant', text: '答' }]);

	const mem = await openThreads({ indexedDB: null });
	assert.equal(mem.persistent, false);
	await mem.append('s_a', user('x'));
	assert.equal((await mem.load('s_a')).length, 1);
});

function rawOpen(name: string): Promise<IDBDatabase> {
	return new Promise((resolve, reject) => {
		const r = fakeIdb.open(name);
		r.onsuccess = () => resolve(r.result);
		r.onerror = () => reject(r.error);
	});
}
function rawAll(db: IDBDatabase, store: string): Promise<unknown[]> {
	return new Promise((resolve, reject) => {
		const r = db.transaction(store, 'readonly').objectStore(store).getAll();
		r.onsuccess = () => resolve(r.result);
		r.onerror = () => reject(r.error);
	});
}

test('② 主库还是版本 1，表与内容一个不少（线程在单独的库里）', async () => {
	const { main, hub } = names();
	const store = await openStore({ name: main, indexedDB: fakeIdb, hubName: hub, now: () => 1000 });
	await store.openSession('w_1', 'ECON10770');
	for (let i = 1; i <= 5; i++) await store.append({ session_id: 'w_1', seq: i, en: `en ${i}`, zh: `中 ${i}`, t_s: i });
	await store.ack('w_1', 3);
	const db0 = await rawOpen(main);
	const before = { lines: await rawAll(db0, 'lines'), sessions: await rawAll(db0, 'sessions') };
	db0.close();

	const t = await openThreads({ indexedDB: fakeIdb, name: hub });
	await t.append('s_0123456789ab', user('q'));
	await t.append('s_0123456789ab', bot('a'));
	await openStore({ name: main, indexedDB: fakeIdb, hubName: hub });   // 新版页面再开一次主库

	const db = await rawOpen(main);
	assert.equal(db.version, 1, '主库版本没动');
	assert.deepEqual([...db.objectStoreNames].sort(), ['lines', 'sessions'], '主库没多表');
	assert.deepEqual({ lines: await rawAll(db, 'lines'), sessions: await rawAll(db, 'sessions') }, before, '主库内容逐条相同');
	db.close();
});

test('③ 删除我的全部数据：主库清空，cl-hub 线程也删掉', async () => {
	const { main, hub } = names();
	const store = await openStore({ name: main, indexedDB: fakeIdb, hubName: hub });
	await store.append({ session_id: 'w_1', seq: 1, en: 'x', zh: '', t_s: 0 });
	const t = await openThreads({ indexedDB: fakeIdb, name: hub });   // 开着（同页 / 别的标签页）也要删得掉
	await t.append('s_0123456789ab', user('q'));
	await store.deleteAll();
	assert.deepEqual(await store.listSessions(), []);
	const dbs = (await fakeIdb.databases()).map((d) => d.name);
	assert.ok(!dbs.includes(hub), 'cl-hub 库已删');
	const again = await openThreads({ indexedDB: fakeIdb, name: hub });
	assert.deepEqual(await again.load('s_0123456789ab'), []);
});

test('visual part：历史里只带「（附图：标题：图注）」，没有标题就不带', async () => {
	const { partText } = await import('../../src/lib/ai/thread.ts');
	assert.equal(partText({ type: 'visual', spec: { kind: 'plot', title: '成本曲线', caption: 'MC 穿过 AC 最低点' } }), '（附图：成本曲线：MC 穿过 AC 最低点）');
	assert.equal(partText({ type: 'visual', spec: { kind: 'sankey' } }), null, '认不得也没标题：不进历史');
	assert.equal(partText({ type: 'visual', spec: null }), null);
	const msg: ThreadMessage = { role: 'assistant', found: true, at: 1, parts: [{ type: 'text', text: '答', verified: true }, { type: 'visual', spec: { title: '图', caption: '注' } }] };
	assert.deepEqual(historyOf([msg]), [{ role: 'assistant', text: '答\n（附图：图：注）' }]);
});
