// `lib/live/connect.ts` 的失败回滚判据（H16 / H17）：装配或收尾任一步抛出，都要把
// 心跳定时器、班级锁、Pyodide Worker、提示词 Worker 放掉；收尾失败要允许重试。
//
// 为什么用子进程跑：这条路径唯一的接缝是**模块级**的（`import { createCore } from '../core'` 等），
// 不改 `connect.ts` 就塞不进假件。`node:test` 的 `mock.module` 要另开 `--experimental-test-module-mocks`、
// 而且只在测试回调里、相对本文件的路径才生效 —— 所以子进程脚本临时写进 `tests/live/` 再删掉。
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';

const HERE = import.meta.dirname;

const SCRIPT = String.raw`
import '../session/runes.ts';
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';

// ---- 记录「有没有被释放」的假件 -------------------------------------------------
const seen = {
	beats: 0,
	released: 0,
	coreDisposed: 0,
	promptDisposed: 0,
	teleEnd: [],
	sessionEnd: 'ok',
	failPrompt: false,
	failCore: false
};

const fakeCore = {
	onView() {},
	ready: () => Promise.resolve({ ms_boot: 0, files: { wasm: null, stdlib: null }, at: 0 }),
	feed() {},
	tick() {},
	flush() {},
	dispose() {
		seen.coreDisposed++;
	}
};

/** 每个用例各自装一遍假件：mock.module 只在测试回调里有效 */
async function boot() {
	await mock.module('../../src/lib/core/index.ts', {
		namedExports: {
			createCore: () => {
				if (seen.failCore) throw new Error('Worker 造不出来（CSP 被拦）');
				return fakeCore;
			}
		}
	});
	await mock.module('../../src/lib/translate/index.ts', {
		namedExports: {
			createPrompt: () => {
				if (seen.failPrompt) throw new Error('提示词 Worker 造不出来');
				return { dispose() { seen.promptDisposed++; } };
			},
			Translator: class {
				constructor() {}
			}
		}
	});
	await mock.module('../../src/lib/terms/cloud.ts', {
		namedExports: {
			termsForClass: async () => ({ personal: [], shared: [] }),
			mergeForContext: () => [],
			appendTerms: () => []
		}
	});
	const realApi = await import('../../src/lib/api/index.ts');
	await mock.module('../../src/lib/api/index.ts', {
		namedExports: {
			...realApi,
			apiBase: () => 'http://127.0.0.1:1',
			api: {},
			headers: () => ({}),
			getSonioxKey: async () => ({
				api_key: 'k',
				ws_url: 'ws://127.0.0.1:1',
				region: 'eu',
				expires_in_seconds: 60,
				max_session_s: 3600,
				web_rt_left_s: 600
			})
		}
	});
	await mock.module('../../src/lib/live/class-telemetry.ts', {
		namedExports: {
			startClassTelemetry: () => ({
				tel: { track() {}, stop() {} },
				track() {},
				createSocket: () => ({ send() {}, close() {} }),
				attach() {},
				trace() {},
				sentence() {},
				end(extra) {
					seen.teleEnd.push(extra?.reason ?? '');
					return Promise.resolve();
				}
			})
		}
	});
	await mock.module('../../src/lib/audio/mic.ts', {
		namedExports: { createMicSource: () => ({ start: async () => {}, stop() {}, level: 0 }) }
	});
	await mock.module('../../src/lib/asr/soniox.ts', {
		namedExports: { createSonioxClient: () => ({ onMessage() {}, send() {}, close() {}, restart() {} }) }
	});
	await mock.module('../../src/lib/store/index.ts', { namedExports: { openStore: async () => null } });
	await mock.module('../../src/lib/session/index.ts', {
		namedExports: {
			LiveSession: class {
				rows = [];
				sampleOf() {
					return null;
				}
				latency() {
					return null;
				}
				caps() {
					return { gate: 0, hard: 0, segs: [] };
				}
				restartAsr() {
					return true;
				}
				end() {
					if (seen.sessionEnd === 'throw') throw new Error('收尾炸了');
					return Promise.resolve();
				}
			}
		}
	});
	// 心跳 / 锁：包一层真的 resume 模块，数「心跳打了没」「锁放了没」
	const resume = await import('../../src/lib/live/resume.ts');
	await mock.module('../../src/lib/live/resume.ts', {
		namedExports: {
			...resume,
			writeActive: (...a) => {
				seen.beats++;
				return resume.writeActive(...a);
			},
			holdClassLock: async () => ({
				release() {
					seen.released++;
				}
			})
		}
	});
	const { connectLive } = await import('../../src/lib/live/connect.ts');
	return connectLive;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

test('H17：装配阶段抛（核心 Worker 造不出来）→ 心跳停、锁放、遥测收尾', async () => {
	const connectLive = await boot();
	seen.failCore = true;
	await assert.rejects(() => connectLive('ECON10770'));

	assert.equal(seen.released, 1, '班级锁要放');
	assert.ok(seen.teleEnd.includes('init_failed'), '遥测要收尾（reason=init_failed）');
	const beats1 = seen.beats;
	await sleep(150);
	assert.equal(seen.beats, beats1, '心跳定时器要停（停不掉会每 10 s 刷一次 cl.active）');

	// H16：收尾抛（session.end 抛）→ 仍然放锁 / 关两个 Worker，且允许再试一次
	seen.failCore = false;
	const live = await connectLive('ECON10770');
	assert.equal(seen.coreDisposed, 0, '开成功的课不该顺手关掉核心');

	seen.sessionEnd = 'throw';
	await assert.rejects(() => live.end('user'));
	assert.equal(seen.released, 2, '收尾抛了也要把锁放掉');
	assert.equal(seen.coreDisposed, 1, '核心 Worker 要关');
	assert.equal(seen.promptDisposed, 1, '提示词 Worker 要关');

	// 允许重试：第一次的把手不能把后面的清理永远钉死（原来 rejected promise 被 ??= 缓存）
	seen.sessionEnd = 'ok';
	await live.end('user');
	assert.equal(seen.coreDisposed, 2, '第二次下课真的又跑了一遍清理');
	assert.equal(seen.released, 3);
});
`;

const CHILD = path.join(HERE, '__connect-guard.child.test.ts');
/** ⚠️ 必须删掉 NODE_TEST_CONTEXT：继承了它，子进程的 node:test 认为自己是「嵌套运行」，直接跳过文件、退出码 0（假绿）。 */
function childEnv(): NodeJS.ProcessEnv {
	const env: NodeJS.ProcessEnv = { ...process.env, NODE_OPTIONS: '' };
	delete env.NODE_TEST_CONTEXT;
	return env;
}

test('H16 / H17：装配与收尾失败都要回滚（心跳 / 锁 / Worker）', () => {
	fs.writeFileSync(CHILD, SCRIPT);
	try {
		const res = spawnSync(
			process.execPath,
			['--experimental-test-module-mocks', '--import', 'tsx', '--test', CHILD],
			{ cwd: path.resolve(HERE, '../..'), encoding: 'utf8', env: childEnv(), timeout: 60_000 } // 子进程挂住就判失败（12-02 挂过 65 分钟）
		);
		const out = `${res.stdout ?? ''}${res.stderr ?? ''}`;
		assert.equal(res.status, 0, `子进程没跑绿：\n${out.slice(-2500)}`);
		assert.doesNotMatch(out, /^not ok/m);
	} finally {
		fs.rmSync(CHILD, { force: true });
	}
});
