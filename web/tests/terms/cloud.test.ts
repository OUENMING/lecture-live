// `lib/terms/cloud.ts` 的判据：拉下来的新旧规则、本机赢就要补推、失败排队、空课名不推、
// 共享开关透传、`termsForClass` 超时给空 shared 且不抛、共享词按大小写/空白去重。
// 全部假 localStorage + 假 api，不连服务器、不花 key。
import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';
import { ApiError } from '../../src/lib/api/http.ts';
import { termsText } from '../../src/lib/env.ts';
import {
	META_KEY,
	PENDING_PREFIX,
	CONTEXT_TERMS_MAX,
	mergeForContext,
	pullTerms,
	pushTerms,
	retryPendingTerms,
	saveTermsSynced,
	setShareEnabled,
	shareEnabled,
	termsForClass,
	type TermsApi
} from '../../src/lib/terms/cloud.ts';
import { autoTerms, saveAutoTerms } from '../../src/lib/terms/personal.ts';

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
	key(i: number): string | null {
		return [...this.map.keys()][i] ?? null;
	}
	get length(): number {
		return this.map.size;
	}
	*[Symbol.iterator](): IterableIterator<string> {
		yield* this.map.keys();
	}
}

interface PutCall {
	course: string;
	text: string;
	share: boolean;
}

/** 假 api：`putFail` 次网络错之后成功；各接口都记下调用 */
function fakeApi(opts: { courses?: Record<string, { text: string; updated_at: number }>; putFail?: number; getFail?: boolean; shared?: { term: string; users: number; tier?: 'course' | 'subject' | 'field' }[]; sharedNever?: boolean } = {}) {
	const puts: PutCall[] = [];
	let left = opts.putFail ?? 0;
	let seq = 1000;
	const api: TermsApi = {
		async getTerms() {
			if (opts.getFail) throw new ApiError('network', 'fetch', '连不上服务器');
			return { courses: { ...(opts.courses ?? {}) } };
		},
		async putTerms(course, text, share) {
			puts.push({ course, text, share });
			if (left > 0) {
				left--;
				throw new ApiError('network', 'fetch', '连不上服务器');
			}
			return { updated_at: ++seq };
		},
		async sharedTerms() {
			if (opts.sharedNever) return new Promise(() => {}); // 永不回：测超时
			return { course_key: 'ECON10770', terms: opts.shared ?? [] };
		}
	};
	return { api, puts };
}

const meta = () => JSON.parse(localStorage.getItem(META_KEY) ?? '{}') as Record<string, number>;

beforeEach(() => {
	(globalThis as unknown as { localStorage: FakeStorage }).localStorage = new FakeStorage();
});

test('pullTerms：服务端更新的赢（落本机 + 记 updated_at）', async () => {
	localStorage.setItem('cl.terms.econ10770', 'old term');
	localStorage.setItem(META_KEY, JSON.stringify({ ECON10770: 100 }));
	const { api } = fakeApi({ courses: { ECON10770: { text: 'new term', updated_at: 200 } } });

	const res = await pullTerms(api);

	assert.deepEqual(res, { updated: 1 });
	assert.equal(termsText('ECON10770'), 'new term');
	assert.equal(meta().ECON10770, 200);
});

test('pullTerms：本机更新的不动本机（服务端那份不覆盖）', async () => {
	localStorage.setItem('cl.terms.econ10770', 'mine');
	localStorage.setItem(META_KEY, JSON.stringify({ ECON10770: 500 }));
	const { api, puts } = fakeApi({ courses: { ECON10770: { text: 'theirs', updated_at: 200 } } });

	const res = await pullTerms(api);

	assert.deepEqual(res, { updated: 0 });
	assert.equal(termsText('ECON10770'), 'mine');
	assert.equal(puts.length, 0, '只是旧，不是「没推上」，不该补推');
});

test('pullTerms：本机有没推上去的改动 → 本机赢，然后补推', async () => {
	localStorage.setItem('cl.terms.econ10770', 'local edit');
	localStorage.setItem(PENDING_PREFIX + 'ECON10770', 'local edit');
	localStorage.setItem(META_KEY, JSON.stringify({ ECON10770: 100 }));
	const { api, puts } = fakeApi({ courses: { ECON10770: { text: 'server copy', updated_at: 900 } } });

	const res = await pullTerms(api);

	assert.deepEqual(res, { updated: 0 }, '本机赢不算「从服务端更新了」');
	assert.equal(termsText('ECON10770'), 'local edit', '本机改动没被覆盖');
	assert.deepEqual(
		puts.map((p) => p.text),
		['local edit']
	);
	assert.equal(localStorage.getItem(PENDING_PREFIX + 'ECON10770'), null, '推成功就清排队');
});

test('pullTerms：拉不到就什么都不动（不抛）', async () => {
	localStorage.setItem('cl.terms.econ10770', 'mine');
	const { api } = fakeApi({ getFail: true });

	assert.deepEqual(await pullTerms(api), { updated: 0 });
	assert.equal(termsText('ECON10770'), 'mine');
});

test('返工 C：远端赢时 text 落手写原文、auto 另存缓存（不并进 text）', async () => {
	localStorage.setItem('cl.terms.econ10770', 'old');
	localStorage.setItem(META_KEY, JSON.stringify({ ECON10770: 100 }));
	const { api, puts } = fakeApi({
		courses: {
			ECON10770: {
				text: 'new term',
				auto: [
					{ en: 'Deadweight Loss', zh: '无谓损失', n: 3 },
					{ en: 'new term', n: 1 }
				],
				auto_del: ['beta'],
				updated_at: 200
			}
		}
	});

	assert.deepEqual(await pullTerms(api), { updated: 1 });
	assert.equal(termsText('ECON10770'), 'new term', 'text 只有手写原文 —— 自动词不升格');
	assert.deepEqual(autoTerms('ECON10770'), [
		{ en: 'Deadweight Loss', zh: '无谓损失', n: 3 },
		{ en: 'new term', n: 1 }
	]);
	// 旧回包没有 auto：本机缓存清空、text 照落（旧服务端兼容）
	const { api: api2 } = fakeApi({ courses: { ECON10770: { text: 'new term', updated_at: 300 } } });
	assert.deepEqual(await pullTerms(api2), { updated: 1 });
	assert.deepEqual(autoTerms('ECON10770'), [], '远端没有 auto → 缓存清空');
	assert.equal(puts.length, 0, '没有排队，不用推');
});

test('返工 C：text 一样但 auto 变了（/auto 也刷 updated_at）→ 只对齐 auto', async () => {
	localStorage.setItem('cl.terms.econ10770', 'same');
	saveAutoTerms('ECON10770', [{ en: 'Old Auto', n: 1 }]);
	localStorage.setItem(META_KEY, JSON.stringify({ ECON10770: 100 }));
	const { api } = fakeApi({
		courses: { ECON10770: { text: 'same', auto: [{ en: 'New Auto', zh: '新词', n: 2 }], updated_at: 300 } }
	});

	assert.deepEqual(await pullTerms(api), { updated: 1 });
	assert.equal(termsText('ECON10770'), 'same', 'text 不动');
	assert.deepEqual(autoTerms('ECON10770'), [{ en: 'New Auto', zh: '新词', n: 2 }]);
	assert.equal(meta().ECON10770, 300);
});

test('pullTerms：内容一样不重复写，只对齐 updated_at', async () => {
	localStorage.setItem('cl.terms.econ10770', 'same');
	localStorage.setItem(META_KEY, JSON.stringify({ ECON10770: 100 }));
	const { api } = fakeApi({ courses: { ECON10770: { text: 'same', updated_at: 300 } } });

	assert.deepEqual(await pullTerms(api), { updated: 0 });
	assert.equal(meta().ECON10770, 300);
});

test('pushTerms 失败排队、retryPendingTerms 补发成功并清键', async () => {
	const { api, puts } = fakeApi({ putFail: 1 });

	await pushTerms(api, 'ECON10770', 'deadweight loss');

	assert.equal(localStorage.getItem(PENDING_PREFIX + 'ECON10770'), 'deadweight loss');
	assert.equal(termsText('ECON10770'), 'deadweight loss', '本机照样生效');

	assert.equal(await retryPendingTerms(api), 1);
	assert.equal(localStorage.getItem(PENDING_PREFIX + 'ECON10770'), null);
	assert.deepEqual(
		puts.map((p) => p.course),
		['ECON10770', 'ECON10770']
	);
	assert.equal(await retryPendingTerms(api), 0, '没排队就不该再发');
	assert.equal(puts.length, 2, '不重试风暴');
});

test('retryPendingTerms：又失败就留着，本轮算 0（每门课只试一次）', async () => {
	const { api } = fakeApi({ putFail: 1 });
	await pushTerms(api, 'ECON10770', 'x');
	const again = fakeApi({ putFail: 1 });

	assert.equal(await retryPendingTerms(again.api), 0);
	assert.equal(localStorage.getItem(PENDING_PREFIX + 'ECON10770'), 'x');
	assert.equal(again.puts.length, 1);
});

test('空课名不推：草稿只留本机', async () => {
	const { api, puts } = fakeApi();

	await pushTerms(api, '   ', 'draft term');
	await saveTermsSynced(api, '', 'draft term');

	assert.equal(puts.length, 0, '草稿不上云');
	assert.equal(termsText(''), 'draft term', '草稿照样存本机');
});

test('share 开关透传：默认 true，关掉后带 false', async () => {
	assert.equal(shareEnabled(), true, '默认开');

	const a = fakeApi();
	await pushTerms(a.api, 'ECON10770', 'term');
	assert.equal(a.puts[0].share, true);

	setShareEnabled(false);
	assert.equal(shareEnabled(), false);
	const b = fakeApi();
	await pushTerms(b.api, 'ECON10770', 'term');
	assert.equal(b.puts[0].share, false);

	// 补发也走同一个开关
	setShareEnabled(false);
	const c = fakeApi({ putFail: 1 });
	await pushTerms(c.api, 'ECON10770', 'term');
	await retryPendingTerms(c.api);
	assert.deepEqual(
		c.puts.map((p) => p.share),
		[false, false]
	);
});

test('saveTermsSynced：本机立刻生效，成功时记 updated_at', async () => {
	const { api } = fakeApi();

	await saveTermsSynced(api, 'ECON10770', 'a\nb');

	assert.equal(termsText('ECON10770'), 'a\nb');
	assert.ok(meta().ECON10770 > 0);
});

test('返工 C：termsForClass 的 personal = 手写 text ∪ 本机 auto（auto 没缓存当空）', async () => {
	localStorage.setItem('cl.terms.econ10770', 'Price Ceiling');
	saveAutoTerms('ECON10770', [
		{ en: 'Shutdown Price', zh: '停业价格', n: 5 },
		{ en: 'price   ceiling', zh: '', n: 9 },
		{ en: 'Deadweight Loss', zh: '', n: 2 }
	]);
	const { api } = fakeApi({ shared: [] });

	const res = await termsForClass(api, 'ECON10770');

	assert.deepEqual(res.personal, ['Price Ceiling', 'Shutdown Price', 'Deadweight Loss'],
		'手写在前；auto 按 n 降序；撞词（price ceiling）只留 text 那份');
});

test('termsForClass：个人在前，共享补位，大小写/空白不同算同词', async () => {
	localStorage.setItem('cl.terms.econ10770', 'Price Ceiling');
	const { api } = fakeApi({
		shared: [
			{ term: ' price   ceiling ', users: 5 },
			{ term: 'Deadweight Loss', users: 3 },
			{ term: 'deadweight loss', users: 2 }
		]
	});

	const res = await termsForClass(api, 'ECON10770');

	assert.deepEqual(res.personal, ['Price Ceiling']);
	assert.deepEqual(res.shared, ['Deadweight Loss'], '个人已有的、重复的都不要');
});

test('termsForClass：W24 三层共享词按服务端顺序补位，个人已有的先挡住（近的层自然在前）', async () => {
	localStorage.setItem('cl.terms.econ10770', 'externality');
	const { api } = fakeApi({
		shared: [
			{ term: 'ExternalitY', users: 9, tier: 'course' },
			{ term: 'elasticity', users: 3, tier: 'subject' },
			{ term: 'discount rate', users: 4, tier: 'field' }
		]
	});

	const res = await termsForClass(api, 'ECON10770');

	assert.deepEqual(res.personal, ['externality']);
	assert.deepEqual(res.shared, ['elasticity', 'discount rate'], '服务端顺序不动，只去掉个人已有的');
	assert.equal(mergeForContext(res.personal, res.shared).length, 3);
});

test('termsForClass：共享池超时 → shared 空数组，不抛', async () => {
	localStorage.setItem('cl.terms.econ10770', 'mine');
	const { api } = fakeApi({ sharedNever: true });
	const t0 = Date.now();

	const res = await termsForClass(api, 'ECON10770', { timeoutMs: 60 });

	assert.deepEqual(res, { personal: ['mine'], shared: [] });
	assert.ok(Date.now() - t0 < 1000, '不该等到 http 的 10 s');
});

test('termsForClass：共享池报错 → shared 空数组，不抛', async () => {
	localStorage.setItem('cl.terms.econ10770', 'mine');
	const api: TermsApi = {
		...fakeApi().api,
		async sharedTerms() {
			throw new ApiError('server', 'http_500', '服务器出错了');
		}
	};

	assert.deepEqual(await termsForClass(api, 'ECON10770'), { personal: ['mine'], shared: [] });
});

test('termsForClass：空课名只要个人术语，连共享池都不拉', async () => {
	localStorage.setItem('cl.terms.__next', 'draft');
	let asked = 0;
	const api: TermsApi = {
		...fakeApi().api,
		async sharedTerms() {
			asked++;
			return { course_key: null, terms: [] };
		}
	};

	assert.deepEqual(await termsForClass(api, ''), { personal: ['draft'], shared: [] });
	assert.equal(asked, 0);
});

test('mergeForContext：个人在前，按上限截断', () => {
	const personal = Array.from({ length: 5 }, (_, i) => `p${i}`);
	const shared = Array.from({ length: 5 }, (_, i) => `s${i}`);
	assert.deepEqual(mergeForContext(personal, shared).slice(0, 6), ['p0', 'p1', 'p2', 'p3', 'p4', 's0']);

	const many = Array.from({ length: CONTEXT_TERMS_MAX + 20 }, (_, i) => `t${i}`);
	assert.equal(mergeForContext(many, []).length, CONTEXT_TERMS_MAX);
	assert.equal(mergeForContext([], many).length, CONTEXT_TERMS_MAX);
});

test('OCR B：本机有术语但从没对齐过（meta=0、无 pending）→ 不被远端盖掉，补推', async () => {
	localStorage.setItem('cl.terms.econ10770', 'legacy local');
	const { api, puts } = fakeApi({ courses: { ECON10770: { text: 'theirs', updated_at: 200 } } });
	const res = await pullTerms(api);
	assert.deepEqual(res, { updated: 0 });
	assert.equal(termsText('ECON10770'), 'legacy local');
	assert.equal(puts.length, 1);
	assert.equal(puts[0].text, 'legacy local');
});

/** 慢 api：每个请求按标签手动放行（'get' / put 的序号），用来造「在飞期间用户又存了一次」 */
function slowApi(remote: Record<string, { text: string; updated_at: number }> = {},
	onPut: (n: number) => 'ok' | 'fail' | 'gate' = () => 'gate') {
	const puts: PutCall[] = [];
	const gates = new Map<string | number, () => void>();
	let seq = 1000;
	let n = 0;
	const wait = (tag: string | number): Promise<void> =>
		new Promise<void>((r) => gates.set(tag, r));
	const api: TermsApi = {
		async getTerms() {
			await wait('get');
			return { courses: { ...remote } };
		},
		async putTerms(course, text, share) {
			puts.push({ course, text, share });
			const tag = n++;
			// updated_at 按**发出顺序**定（服务端写入时刻），所以先发的那发后到时值更小
			const at = ++seq;
			const mode = onPut(tag);
			if (mode === 'fail') throw new ApiError('network', 'fetch', '连不上服务器');
			if (mode === 'gate') await wait(tag);
			return { updated_at: at };
		},
		async sharedTerms() {
			return { course_key: null, terms: [] };
		}
	};
	const release = (tag: string | number): void => {
		const g = gates.get(tag);
		if (!g) throw new Error(`没有在等的请求：${String(tag)}`);
		gates.delete(tag);
		g();
	};
	return { api, puts, release, waiting: () => gates.size };
}
const tick = () => new Promise((r) => setTimeout(r, 0));

test('H44：push 在飞时用户又存了一次（新排队已落盘）→ 旧回包不许删掉它', async () => {
	// 第 1 发挂在网络里，第 2 发立刻失败（就地排队 = 新 pending 落盘）
	const slow = slowApi({}, (n) => (n === 0 ? 'gate' : 'fail'));
	const first = pushTerms(slow.api, 'ECON10770', 'old terms');
	await tick();
	await saveTermsSynced(slow.api, 'ECON10770', 'new terms');
	assert.equal(localStorage.getItem(PENDING_PREFIX + 'ECON10770'), 'new terms', '新的一版在排队');

	slow.release(0); // 旧的那一发成功了
	await first;
	assert.equal(
		localStorage.getItem(PENDING_PREFIX + 'ECON10770'),
		'new terms',
		'旧的删了就会让最新改动永远补推不上去'
	);

	// 下一次补推把最新的那份送上去
	const later = slowApi({}, () => 'ok');
	await retryPendingTerms(later.api);
	assert.deepEqual(later.puts.map((p) => p.text), ['new terms']);
	assert.equal(localStorage.getItem(PENDING_PREFIX + 'ECON10770'), null);
});

test('H44：retryPendingTerms 在飞时又存了一次 → 成功回来只删自己发的那份', async () => {
	localStorage.setItem('cl.terms.econ10770', 'queued');
	localStorage.setItem(PENDING_PREFIX + 'ECON10770', 'queued');
	const slow = slowApi({}, (n) => (n === 0 ? 'gate' : 'fail'));
	const retrying = retryPendingTerms(slow.api);
	await tick();
	await saveTermsSynced(slow.api, 'ECON10770', 'newer');
	assert.equal(localStorage.getItem(PENDING_PREFIX + 'ECON10770'), 'newer');

	slow.release(0);
	assert.equal(await retrying, 1);
	assert.equal(localStorage.getItem(PENDING_PREFIX + 'ECON10770'), 'newer', '最新的改动还在排队');
});

test('H44：晚到的旧 updated_at 不把 meta 往回拨（否则下次 pull 判 remote 回滚本机）', async () => {
	const slow = slowApi();
	const first = pushTerms(slow.api, 'ECON10770', 'older'); // updated_at 101
	await tick();
	const second = pushTerms(slow.api, 'ECON10770', 'newer'); // updated_at 102
	await tick();

	slow.release(1); // 新的先回
	await second;
	assert.equal(meta().ECON10770, 1002);
	slow.release(0); // 旧的后回（值更小）
	await first;
	assert.equal(meta().ECON10770, 1002, 'meta 只许往前走：拨回去下次 pull 会拿旧远端盖本机');
});

test('H45：getTerms 在飞期间存的术语不被旧远端盖掉，回来改推本机那份', async () => {
	// 这门课对齐过（meta=800）、远端更新（900）→ decide 本来会判 remote 直接盖
	localStorage.setItem('cl.terms.econ10770', 'mine');
	localStorage.setItem(META_KEY, JSON.stringify({ ECON10770: 800 }));
	const slow = slowApi({ ECON10770: { text: 'remote old', updated_at: 900 } }, () => 'ok');
	const pulling = pullTerms(slow.api);
	await tick();
	// 在飞期间用户保存：本机已写、pending 还没落（只是输入框自动保存）
	localStorage.setItem('cl.terms.econ10770', 'just typed');

	slow.release('get'); // getTerms 回来了
	await pulling;

	assert.equal(termsText('ECON10770'), 'just typed', '刚敲的那份不能被旧远端盖掉');
	assert.deepEqual(
		slow.puts.map((p) => p.text),
		['just typed'],
		'本机在这期间变了 → 本机赢，补推'
	);
});

test('appendTerms：课中加词原地追加、去重不分大小写、到上限为止，返回新加的', async () => {
	const { appendTerms } = await import('../../src/lib/terms/cloud.ts');
	const terms = ['Cobb-Douglas', 'GDP'];
	const ref = terms;
	assert.deepEqual(appendTerms(terms, [' gdp ', 'Solow model', '', 'solow MODEL', 'IS-LM'], 4), ['Solow model', 'IS-LM']);
	assert.equal(ref, terms, '必须是同一个数组（Soniox context 和翻译 cfg 共用引用）');
	assert.deepEqual(terms, ['Cobb-Douglas', 'GDP', 'Solow model', 'IS-LM']);
	assert.deepEqual(appendTerms(terms, ['Phillips curve'], 4), [], '满了不再加');
});
