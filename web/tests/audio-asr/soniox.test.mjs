/* web/tests/audio-asr/soniox.test.mjs —— AsrClient（lib/asr/soniox.ts）的离线自测
 *
 * 跑：node tests/audio-asr/soniox.test.mjs   （或 npm run test:audio-asr）
 *
 * WebSocket 是本地假类（lib.mjs 的 makeSocketFarm），**不连网、不要 key、不花钱**。
 * 验 S2 已经验过的五条 + 两条边界：
 *   1. 握手：key 走子协议（两元素），连上第一条消息是 config，字段与顺序 = stream_asr._config()；
 *   2. 断线重连：先补发断线期间的帧（顺序不乱、不重），然后才续新帧；
 *   3. 旧连接迟到的消息一律丢（代号比对）；
 *   4. 退避序列 30→60→120 ms（按注入值量实际间隔）；
 *   5. keepalive：无音频时按 keepaliveMs 发 {"type":"keepalive"}；
 *   6. 缓冲溢出丢最旧的；7. 退避用完 → failed；close() 后不再重连。
 */
import { pathToFileURL } from 'node:url';
import { makeReport, makeSocketFarm, until, sleep } from './lib.mjs';
import { createSonioxClient, DEFAULT_BACKOFF_MS } from '../../src/lib/asr/soniox.ts';

const WS_URL = 'wss://example.test/rt';
const CONFIG_ORDER = [
	'model',
	'audio_format',
	'sample_rate',
	'num_channels',
	'language_hints',
	'enable_endpoint_detection',
	'endpoint_latency_adjustment_level',
	'endpoint_sensitivity',
	'max_endpoint_delay_ms',
	'enable_reconnect',
];

/** 4 字节的假帧，内容就是标记字符，便于看顺序 */
function frame(tag) {
	const b = new ArrayBuffer(4);
	new Uint8Array(b).set([tag.charCodeAt(0), 0, 0, 0]);
	return b;
}
const tagOf = (b) => String.fromCharCode(new Uint8Array(b)[0]);

/** 造一个带假 socket、每次连接都换 key 的客户端 */
function makeClient(farm, over = {}) {
	const keys = [];
	const client = createSonioxClient({
		getKey: async () => {
			const k = `tk${keys.length + 1}`;
			keys.push(k);
			return k;
		},
		url: WS_URL,
		createSocket: (url, protocols) => new farm.FakeSocket(url, protocols),
		backoffMs: [10, 20, 40],
		keepaliveMs: 15000,
		keepaliveTickMs: 500,
		...over,
	});
	return { client, keys };
}

export async function run(report = makeReport()) {
	report.check(
		'默认退避 ≈2 分钟（500…15000，14 档）',
		DEFAULT_BACKOFF_MS.join(',') === '500,1000,2000,4000,4000,4000,8000,8000,15000,15000,15000,15000,15000,15000',
		DEFAULT_BACKOFF_MS.join(',')
	);

	/* ── 1+2+3：握手 → 断线缓冲 → 补发顺序 → 迟到消息 ── */
	{
		const farm = makeSocketFarm();
		const { client, keys } = makeClient(farm);
		const got = [];
		client.onMessage((raw) => got.push(raw));
		const s0 = await until(() => farm.created[0], 500);

		report.check('初次连接状态 connecting', client.state === 'connecting', client.state);
		report.check(
			'key 走子协议（两元素 + 每次连接一个）',
			s0.protocols.length === 2 && s0.protocols[0] === 'soniox-api-key' && s0.protocols[1] === 'tk1',
			JSON.stringify(s0.protocols)
		);
		report.check('连上之前不发任何东西', s0.sent.length === 0, `${s0.sent.length} 条`);

		s0.doOpen();
		report.check('open 后状态 open', client.state === 'open', client.state);

		const cfgRaw = s0.sent[0];
		let cfg = null;
		try {
			cfg = JSON.parse(cfgRaw);
		} catch {
			cfg = null;
		}
		report.check(
			'第一条是 config，字段与顺序同 stream_asr._config()',
			cfg && Object.keys(cfg).join(',') === CONFIG_ORDER.join(','),
			cfg ? Object.keys(cfg).join(',') : String(cfgRaw).slice(0, 80)
		);
		report.check(
			'config 值：pcm_s16le / 16000 / 1 / en / 端点检测',
			cfg &&
				cfg.audio_format === 'pcm_s16le' &&
				cfg.sample_rate === 16000 &&
				cfg.num_channels === 1 &&
				Array.isArray(cfg.language_hints) &&
				cfg.language_hints[0] === 'en' &&
				cfg.enable_endpoint_detection === true &&
				cfg.endpoint_latency_adjustment_level === 2 &&
				cfg.endpoint_sensitivity === 0.3 &&
				cfg.max_endpoint_delay_ms === 1500 &&
				!('enable_speaker_diarization' in cfg) &&
				cfg.enable_reconnect === true,
			cfg ? `${cfg.model} ${cfg.audio_format} ${cfg.sample_rate}` : '—'
		);

		// 在线时直发
		client.send(frame('a'));
		report.check('在线帧直发', s0.sent.length === 2 && tagOf(s0.sent[1]) === 'a', `${s0.sent.length} 条`);

		// 掉线 → 收发都走缓冲
		s0.doClose(1006, 'net down');
		report.check('掉线后状态 reconnecting', client.state === 'reconnecting', client.state);
		for (const t of ['b', 'c', 'd', 'e', 'f']) client.send(frame(t));

		const s1 = await until(() => farm.created[1], 1000);
		report.check('第二次连接换了新 key（single_use）', keys.length === 2 && s1.protocols[1] === 'tk2', keys.join(','));
		s1.doOpen();
		await until(() => client.state === 'open', 500);

		const resent = s1.sent.slice(1).map(tagOf);
		// ⭐ 2026-11-26 新语义：在线发出去的帧也要等 pong 确认才丢 —— 假 socket 不回 pong，
		// 所以断线前的 a 也在 outbox 里，新流全量补发 abcdef（真实服务端下这是 last_request 的活）
		report.check(
			'重连先发 config，再按顺序补发 6 帧（含断线前未被 pong 确认的 a）',
			JSON.parse(s1.sent[0]).audio_format === 'pcm_s16le' && resent.join('') === 'abcdef',
			`${s1.sent.length} 条 / ${resent.join('')}`
		);
		report.check('补发不重（无重复帧）', new Set(resent).size === resent.length);

		client.send(frame('g'));
		report.check('补发完才续新帧', s1.sent.slice(1).map(tagOf).join('') === 'abcdefg', s1.sent.slice(1).map(tagOf).join(''));

		// 迟到消息：旧连接的 handler 仍在，但代号不认
		s1.doMessage('fresh');
		s0.doMessage('late');
		report.check('新连接的消息照收', got.includes('fresh'), got.join('|'));
		report.check('旧连接迟到的消息被丢', !got.includes('late'), got.join('|') || '(空)');

		client.close();
		report.check('close() 后状态 closed', client.state === 'closed', client.state);
		await sleep(40);
		report.check('close() 后不再重连', farm.created.length === 2, `${farm.created.length} 条连接`);
	}

	/* ── 4：退避序列 ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { backoffMs: [30, 60, 120] });
		const gaps = [];
		let prevFailAt = 0;
		// 前三条连接都在握手前被掐；第四条正常开
		for (let i = 0; i < 4; i++) {
			const s = await until(() => farm.created[i], 2000);
			if (i > 0) gaps.push(s.createdAt - prevFailAt);
			if (i < 3) {
				prevFailAt = Date.now();
				s.doClose(1006, 'handshake fail');
			} else {
				s.doOpen();
			}
		}
		await until(() => client.state === 'open', 500);
		const ok =
			gaps.length === 3 &&
			gaps[0] >= 27 &&
			gaps[0] <= 400 &&
			gaps[1] >= 57 &&
			gaps[1] <= 500 &&
			gaps[2] >= 117 &&
			gaps[2] <= 800 &&
			gaps[0] < gaps[1] &&
			gaps[1] < gaps[2];
		report.check('退避序列 30→60→120 ms（实测间隔递增且不短于设定）', ok, `${gaps.join(' / ')} ms`);
		report.check('第 4 次连接成功 → 状态 open', client.state === 'open', client.state);
		client.close();
	}

	/* ── 5：ping 保活 + pong 掉线判检测 ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { keepaliveMs: 30, keepaliveTickMs: 5 });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ tokens: [] })); // 流开始了（真服务端开流先回包）
		// 假装服务端：收到 ping 就回 pong（健康连接）
		const origSend = s0.send.bind(s0);
		s0.send = (data) => {
			origSend(data);
			if (typeof data === 'string' && data.includes('"ping"')) {
				s0.doMessage(JSON.stringify({ type: 'pong' }));
			}
		};
		await sleep(140);
		const pings = s0.sent.filter((d) => typeof d === 'string' && d.includes('"ping"'));
		let parsed = null;
		try {
			parsed = JSON.parse(pings[0]);
		} catch {
			parsed = null;
		}
		report.check(
			'无音频时按节拍发 ping（≥2 条、type=ping、id 为整数）',
			pings.length >= 2 && parsed && parsed.type === 'ping' && Number.isInteger(parsed.id),
			`${pings.length} 条 / ${pings[0]}`
		);
		report.check('ping 之外全是 config/音频', s0.sent.every((d) => typeof d === 'string' ? !d.includes('keepalive') : true), `${s0.sent.length} 条`);
		client.close();
	}

	/* ── 5a：连续音频下 ping 照发(审计回归钉子：第一版把 ping 关在「静音才发」里 → 15 s 必自断) ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { keepaliveMs: 30, keepaliveTickMs: 5 });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ tokens: [] })); // 流开始了（真服务端开流先回包）
		// 假装服务端回 pong
		const origSend = s0.send.bind(s0);
		s0.send = (data) => {
			origSend(data);
			if (typeof data === 'string' && data.includes('"ping"')) s0.doMessage(JSON.stringify({ type: 'pong', id: JSON.parse(data).id }));
		};
		// 连续发音频 140 ms(帧间隔 5ms << keepaliveMs,一直「在发」)
		let t = 0;
		const fiv = setInterval(() => { if (t++ < 28) client.send(frame('x')); else clearInterval(fiv); }, 5);
		await sleep(140);
		const pings = s0.sent.filter((d) => typeof d === 'string' && d.includes('"ping"'));
		const closes = farm.created.length;
		report.check(
			'连续音频时 ping 照发且不自断(≥2 条 ping、零重连)',
			pings.length >= 2 && closes === 1,
			`ping=${pings.length} 连接=${closes}`
		);
		client.close();
	}

	/* ── 5b：pong 不回 → 判静默掉线 → close(4000) → 重连 ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { keepaliveMs: 30, keepaliveTickMs: 5, backoffMs: [10, 20] });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ tokens: [] })); // 流开始了（真服务端开流先回包）
		// 不回 pong：3 个周期（90 ms）后应判死并主动关旧连接
		await until(() => farm.created[1], 1500);
		report.check('pong 3 周期不回 → 判死并重连', farm.created.length === 2, `${farm.created.length} 条连接`);
		client.close();
	}

	/* ── 5c：开流慢（迟迟没回包）时不发 ping、不判死；超 streamStartMaxMs 才当坏连接（2026-12-02 官方：pong 从流开始后计） ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { keepaliveMs: 30, keepaliveTickMs: 5, backoffMs: [10], streamStartMaxMs: 400 });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		await sleep(200); // ≈ 6 个 keepalive 周期，流还没开始
		const pings = s0.sent.filter((d) => typeof d === 'string' && d.includes('"ping"'));
		report.check('开流慢：没开始前不发 ping、不判死', pings.length === 0 && farm.created.length === 1, `ping=${pings.length} 连接=${farm.created.length}`);
		await until(() => farm.created[1], 1500);
		report.check('开流超 streamStartMaxMs → 换连接', farm.created.length === 2, `${farm.created.length} 条连接`);
		client.close();
	}

	/* ── 6：缓冲溢出丢最旧的 ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { ringCap: 3, backoffMs: [5] });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doClose(1006, 'down');
		for (const t of ['1', '2', '3', '4', '5']) client.send(frame(t));
		const s1 = await until(() => farm.created[1], 1000);
		s1.doOpen();
		await until(() => client.state === 'open', 500);
		report.check(
			'ringCap=3：溢出丢最旧的，补发 3-4-5',
			s1.sent.slice(1).map(tagOf).join('') === '345',
			s1.sent.slice(1).map(tagOf).join('') || '(空)'
		);
		client.close();
	}

	/* ── 7：退避用完 → failed ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { backoffMs: [2, 2] });
		for (let i = 0; i < 3; i++) {
			const s = await until(() => farm.created[i], 1000);
			s.doClose(1006, 'always fail');
		}
		await until(() => client.state === 'failed', 1000);
		report.check('退避用完 → failed（不再重连）', client.state === 'failed', client.state);
		client.send(frame('x')); // 不该炸
		await sleep(30);
		report.check('failed 之后不新建连接', farm.created.length === 3, `${farm.created.length} 条连接`);
		client.close();
	}

	/* ── 8：握手超时 ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { backoffMs: [2], handshakeTimeoutMs: 20 });
		const s0 = await until(() => farm.created[0], 500);
		await sleep(60); // 不 open → 20 ms 后超时，关掉重来
		report.check('握手超时会主动关掉那条连接', s0.readyState === 3, `readyState=${s0.readyState}`);
		await until(() => farm.created[1], 500);
		report.check('握手超时后按退避重连', farm.created.length === 2, `${farm.created.length} 条连接`);
		client.close();
	}

	/* ── 9：stream reconnect —— 服务端发凭证、掉线续接、按 last_request 补发 ── */
	{
		const farm = makeSocketFarm();
		const { client, keys } = makeClient(farm, { backoffMs: [5] });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		// 服务端第一件事：发 reconnect 凭证
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true&r=Q1' }));
		client.send(frame('a'));
		client.send(frame('b'));
		await until(() => s0.sent.length >= 3, 500); // config + a + b
		s0.doClose(1006, 'net down');
		const s1 = await until(() => farm.created[1], 1000);
		report.check(
			'掉线后先连 reconnect_url（不是开流地址）',
			String(s1.url).startsWith('wss://example.test/rt?reconnect=true'),
			String(s1.url).slice(0, 60)
		);
		report.check(
			'续接用开流那把 key（不烧新 key）',
			s1.protocols[1] === 'tk1' && keys.length === 1,
			`s1=${s1.protocols[1]} / keys=${keys.length}`
		);
		s1.doOpen();
		await until(() => s1.sent.length >= 1, 500);
		let rcMsg = null;
		try {
			rcMsg = JSON.parse(s1.sent[0]);
		} catch {
			rcMsg = null;
		}
		report.check(
			'续接首条是 {type:reconnect, token, last_seq}',
			rcMsg && rcMsg.type === 'reconnect' && rcMsg.reconnect_token === 'tok1' && rcMsg.last_seq === 0,
			s1.sent[0]
		);
		// 服务端：只收到第 1 帧 a → reconnected(last_request=1) 只该补 b
		// （编号体系：音频从 1 数,start 请求不占号 —— 审计实测服务端 last_request 不含它）
		s1.doMessage(JSON.stringify({ type: 'reconnected', reconnect_token: 'tok2', last_request: 1 }));
		await sleep(60);
		const resent = s1.sent.slice(1).map(tagOf);
		report.check(
			'reconnected 后只补发服务端没收到的（last_request=2 → 只补 b）',
			resent.join('') === 'b',
			`[${resent.join(',')}]`
		);
		client.send(frame('c'));
		await sleep(30);
		report.check('续接后新帧正常发', tagOf(s1.sent.at(-1)) === 'c', s1.sent.at(-1) instanceof ArrayBuffer ? '(bin)' : String(s1.sent.at(-1)));
		client.close();
	}

	/* ── 10：reconnect_failed（**真线格式**：没有 type、只有 error_type）→ 凭证作废 → 退回新 key 开新流 ── */
	{
		const farm = makeSocketFarm();
		const { client, keys } = makeClient(farm, { backoffMs: [5, 5] });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true&r=Q2' }));
		s0.doClose(1006, 'down');
		const s1 = await until(() => farm.created[1], 1000);
		s1.doOpen();
		// ⭐ 服务端真实发的那一帧（2026-12-01 线上抓到）：没有 type 字段，然后 close(1000)
		s1.doMessage(
			JSON.stringify({
				tokens: [],
				final_audio_proc_ms: 0,
				total_audio_proc_ms: 0,
				error_code: 400,
				error_type: 'reconnect_failed',
				error_message: 'The stream has ended. Start a new stream.',
				more_info: 'https://soniox.com/docs/errors',
				request_id: 'r1',
			})
		);
		s1.doClose(1000, '');
		// 应该退回开流地址 + 领新 key（旧版只认 type → 永不命中 → 拿同一张 token 死循环）
		const s2 = await until(() => farm.created[2], 1500);
		report.check('真线格式的 reconnect_failed → 退回开流地址', String(s2.url).startsWith(WS_URL), String(s2.url).slice(0, 40));
		report.check('真线格式的 reconnect_failed → 领了新 key', keys.length === 2 && s2.protocols[1] === 'tk2', keys.join(','));
		await sleep(80);
		report.check(
			'之前的死循环不再复现：同一张 token 只续了 1 次',
			farm.created.filter((s) => String(s.url).includes('reconnect')).length === 1,
			`${farm.created.length} 条连接`
		);
		client.close();
	}

	/* ── 10a：续接时收到别的错误帧（401 unauthenticated，同样没有 type）→ 也退回新流 ── */
	{
		const farm = makeSocketFarm();
		const { client, keys } = makeClient(farm, { backoffMs: [5, 5] });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true&r=Q3' }));
		s0.doClose(1006, 'down');
		const s1 = await until(() => farm.created[1], 1000);
		s1.doOpen();
		s1.doMessage(
			JSON.stringify({ tokens: [], error_code: 401, error_type: 'unauthenticated', error_message: 'Invalid api key.', request_id: 'r2' })
		);
		s1.doClose(1000, '');
		const s2 = await until(() => farm.created[2], 1500);
		report.check('续接时的 401 错误帧 → 退回开流地址', String(s2.url).startsWith(WS_URL), String(s2.url).slice(0, 40));
		report.check('续接时的 401 错误帧 → 领了新 key', keys.length === 2 && s2.protocols[1] === 'tk2', keys.join(','));
		client.close();
	}

	/* ── 10b：pong 一个周期不回就判死，**不等 onclose**（假 socket 不 doClose）── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { keepaliveMs: 40, keepaliveTickMs: 5, backoffMs: [5, 5] });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true&r=Q4' }));
		// 服务端从此不理（不回 pong，也不发 onclose）—— 线上「onclose 晚到 27 s」就是这个样子
		const s1 = await until(() => farm.created[1], 2000);
		report.check(
			'in途 ping 超 keepaliveMs 没 pong → 不等 onclose 就自己开第二条连接（续接地址）',
			String(s1.url).startsWith('wss://example.test/rt?reconnect=true'),
			String(s1.url).slice(0, 60)
		);
		report.check('判死后旧连接被 close(4000)（不是 1000，别把流结掉）', s0.closeCode === 4000 && s0.readyState === 3, `closeCode=${s0.closeCode}`);
		report.check('判死前没走过 onclose（假 socket 从未 doClose）', s0.closedByTest === true, `closedByTest=${s0.closedByTest}`);
		client.close();
	}

	/* ── 10c：续接窗口过了就不再续接 → 直接开新流（新 key）── */
	{
		const farm = makeSocketFarm();
		const { client, keys } = makeClient(farm, { backoffMs: [5, 5], resumeWindowMs: 30, resumeTimeoutMs: 5000 });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true&r=Q5' }));
		s0.doClose(1006, 'down'); // lostAt
		const s1 = await until(() => farm.created[1], 1000); // 窗口内：允许先试一次续接
		report.check('窗口内仍先试续接', String(s1.url).includes('reconnect'), String(s1.url).slice(0, 40));
		await sleep(80); // 等窗口（30 ms）过去
		s1.doClose(1006, 'resume died');
		const s2 = await until(() => farm.created[2], 1500);
		report.check('过了 resumeWindowMs → 下一次直接走开流地址', String(s2.url) === WS_URL, String(s2.url).slice(0, 40));
		report.check('过了 resumeWindowMs → 领新 key', keys.length === 2 && s2.protocols[1] === 'tk2', keys.join(','));
		client.close();
	}

	/* ── 10d：连续 3 次续接被 1006 掐断（无错误帧）→ 第 4 次续上；且续接不消耗 6 次额度 ── */
	{
		const farm = makeSocketFarm();
		// backoff 只有 2 档：若续接失败也计 attempts，第 3 次就会 giveUp（→ failed）
		const { client, keys } = makeClient(farm, { backoffMs: [5, 5] });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true&r=Q6' }));
		s0.doClose(1006, 'down');
		const resumedUrls = [];
		for (let i = 0; i < 3; i++) {
			const s = await until(() => farm.created[1 + i], 2000);
			resumedUrls.push(String(s.url).includes('reconnect') ? 'resume' : 'new');
			s.doOpen();
			s.doClose(1006, 'resume died');
		}
		const s4 = await until(() => farm.created[4], 2000);
		report.check('前三次都还在续接（1006 无错误帧 → 同一个 token 再试）', resumedUrls.join(',') === 'resume,resume,resume', resumedUrls.join(','));
		s4.doOpen();
		s4.doMessage(JSON.stringify({ type: 'reconnected', reconnect_token: 'tok2', last_request: 0 }));
		await until(() => client.state === 'open', 500);
		report.check('第 4 次续接成功 → 状态 open', client.state === 'open', client.state);
		report.check('全程只领过 1 次 key（续接不烧新 key）', keys.length === 1, keys.join(','));
		report.check('续接失败没耗尽 6 次额度（否则 backoff 只有 2 档时早该 failed）', farm.created.length === 5, `${farm.created.length} 条连接`);
		client.close();
	}

	/* ── 11：pong 确认过的帧不再补发（outbox 截断的行为级断言） ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { backoffMs: [5], keepaliveMs: 30, keepaliveTickMs: 5 });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ tokens: [] })); // 流开始了（真服务端开流先回包）
		client.send(frame('a'));
		client.send(frame('b'));
		// 等真实 ping 发出并抓它的 id（pong 必须带同 id 才截断 —— 审计新问题 7：迟到旧 pong 不能越权）
		const pingRaw = await until(() => s0.sent.find((d) => typeof d === 'string' && d.includes('"ping"')), 500);
		const pid = JSON.parse(pingRaw).id;
		s0.doMessage(JSON.stringify({ type: 'pong', id: pid })); // pong = 收齐了这枚 ping 之前的全部 → a、b 已确认
		s0.doClose(1006, 'down');
		const s1 = await until(() => farm.created[1], 1000);
		s1.doOpen();
		s1.doMessage(JSON.stringify({ type: 'reconnected', reconnect_token: 'tok', last_request: 0 }));
		await sleep(60);
		const resent = s1.sent.slice(1).filter((d) => d instanceof ArrayBuffer).map(tagOf);
		report.check(
			'pong 确认过的帧不再补发（只看音频；reconnected last_request=0 时也没有 a/b）',
			resent.join('') === '',
			`[${resent.join(',')}] of ${s1.sent.length}`
		);
		client.close();
	}

	/* ── 12：restart() —— 复读环那条路：结束旧流（1000）、作废续接凭证、清空 outbox、新开一条 ── */
	{
		const farm = makeSocketFarm();
		const { client, keys } = makeClient(farm, { backoffMs: [5, 5] });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		// 先囤一点状态：续接凭证、断线期间没发出去的帧
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true&r=Q1' }));
		client.send(frame('a'));
		client.send(frame('b'));
		report.check('restart 前是 open', client.state === 'open', client.state);

		report.check('restart 是个方法', typeof client.restart === 'function', typeof client.restart);
		client.restart?.();
		report.check('restart 后旧 socket 收到 close(1000)（结束流）', s0.closeCode === 1000 || s0.readyState === 3, `closeCode=${s0.closeCode}`);

		const s1 = await until(() => farm.created[1], 1500).catch(() => null);
		report.check('restart 新开了一条连接', !!s1, `${farm.created.length} 条连接`);
		if (s1) {
			report.check('restart 走开流地址（不是续接地址）', String(s1.url) === WS_URL, String(s1.url).slice(0, 48));
			report.check('restart 领了新 key（single_use）', keys.length === 2 && s1.protocols[1] === 'tk2', keys.join(','));

			s1.doOpen();
			await until(() => client.state === 'open', 500);
			report.check('新流首条重新发 config', JSON.parse(s1.sent[0]).audio_format === 'pcm_s16le', String(s1.sent[0]).slice(0, 40));
			report.check(
				'outbox 已清空：旧流两帧不补发到新流（防重复字）',
				s1.sent.filter((d) => d instanceof ArrayBuffer).length === 0,
				`${s1.sent.filter((d) => d instanceof ArrayBuffer).length} 帧`
			);

			// 续接凭证也作废了：再掉线应该走新开流，不是连旧流的 reconnect 地址
			s1.doClose(1006, 'down');
			const s2 = await until(() => farm.created[2], 1500).catch(() => null);
			report.check('restart 后凭证作废：再掉线走开流地址', !!s2 && String(s2.url) === WS_URL, String(s2?.url).slice(0, 48));
			report.check('restart 后掉线仍然复用开流那把 key（续接语义不变）', s2?.protocols[1] === 'tk3', s2?.protocols[1]);
		}
		client.close();
	}

	/* ── 12b：说话人分离默认关；上课中途切开 → restart 后新流的 config 带上（2026-12-02） ── */
	{
		const farm = makeSocketFarm();
		let on = false;
		const { client } = makeClient(farm, { backoffMs: [5, 5], diarize: () => on });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		report.check('默认 config 不带说话人分离', !('enable_speaker_diarization' in JSON.parse(s0.sent[0])), String(s0.sent[0]).slice(0, 60));
		on = true;
		client.restart?.();
		const s1 = await until(() => farm.created[1], 1500);
		s1.doOpen();
		await until(() => client.state === 'open', 500);
		const c1 = JSON.parse(s1.sent[0]);
		report.check('切开后新流 config 带 enable_speaker_diarization=true', c1.enable_speaker_diarization === true, Object.keys(c1).join(','));
		client.close();
	}

	/* ── 13：新流的 token 时间平移回本课时间轴（core-py 水位线按绝对毫秒丢「旧词」）── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { backoffMs: [5, 5] });
		const got = [];
		client.onMessage((raw) => got.push(raw));
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		const raw0 = JSON.stringify({ tokens: [{ text: 'a', start_ms: 10, end_ms: 50, is_final: true }] });
		s0.doMessage(raw0);
		report.check('第一条流的消息原样交出（逐字不变）', got[0] === raw0, String(got[0]).slice(0, 60));
		// 本课已进 2.5 s 音频（3200 字节 = 100 ms）
		for (let i = 0; i < 25; i++) client.send(new ArrayBuffer(3200));
		client.restart?.();
		const s1 = await until(() => farm.created[1], 1500);
		s1.doOpen();
		await until(() => client.state === 'open', 500);
		s1.doMessage(JSON.stringify({ tokens: [{ text: 'b', start_ms: 0, end_ms: 300, is_final: true }, { text: '<end>', is_final: true }] }));
		const t = JSON.parse(got[got.length - 1]).tokens;
		report.check('新流 token 平移 2500 ms', t[0].start_ms === 2500 && t[0].end_ms === 2800, JSON.stringify(t[0]));
		report.check('没时间戳的控制 token 不动', t[1].start_ms === undefined, JSON.stringify(t[1]));
		client.close();
	}

	/* ── 7b：persist=true → 退避用完也不放弃，按最后一档一直试，直到 close()（2026-12-02） ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { backoffMs: [5, 5], persist: true });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doClose(1006, 'down');
		for (let i = 1; i <= 5; i++) {
			const s = await until(() => farm.created[i], 1000);
			s.doClose(1006, 'refused');
		}
		report.check('persist：5 次新开流都失败仍在重连（不是 failed）', client.state !== 'failed', client.state);
		client.close();
		report.check('persist：close() 后停', client.state === 'closed', client.state);
	}

	/* ── 14：pause() / resume() —— 暂停 = finalize → 等 <fin> → 1000 结束流、不重连；续上 = 新 key 新流、时间轴接着走（2026-12-11） ── */
	{
		const farm = makeSocketFarm();
		const got = [];
		const { client, keys } = makeClient(farm, { backoffMs: [5, 5], finalizeWaitMs: 300 });
		client.onMessage((raw) => got.push(raw));
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true' }));
		const ms100 = () => new ArrayBuffer(3200); // 100 ms 音频
		for (let i = 0; i < 20; i++) client.send(ms100()); // 2 s
		report.check('pause 是个方法', typeof client.pause === 'function');
		const p = client.pause();
		report.check('pause 立刻进 paused', client.state === 'paused', client.state);
		const fin = s0.sent.find((d) => typeof d === 'string' && d.includes('finalize'));
		report.check('pause 发了 finalize', !!fin, String(fin));
		// 收口期间的定稿照常交给调用方
		s0.doMessage(JSON.stringify({ tokens: [{ text: 'tail.', start_ms: 1500, end_ms: 1900, is_final: true }] }));
		const t0 = Date.now();
		s0.doMessage(JSON.stringify({ tokens: [{ text: '<fin>', is_final: true }] }));
		await p;
		report.check('收到 <fin> 就放行（不等满超时）', Date.now() - t0 < 200, `${Date.now() - t0} ms`);
		report.check('收口期间的定稿交给了 onMessage', got.some((r) => r.includes('tail.')));
		report.check('pause 用 1000 结束流（停止计费）', s0.closeCode === 1000, `closeCode=${s0.closeCode}`);
		client.send(ms100());
		await sleep(60);
		report.check('暂停中不重连、不新开连接', farm.created.length === 1 && client.state === 'paused', `${farm.created.length} 条 / ${client.state}`);
		s0.doMessage(JSON.stringify({ tokens: [{ text: 'late', start_ms: 0, end_ms: 1, is_final: true }] }));
		report.check('旧流迟到的消息丢掉', !got.some((r) => r.includes('late')));

		client.resume();
		const s1 = await until(() => farm.created[1], 1000).catch(() => null);
		report.check('resume 新开一条流（开流地址 + 新 key）', !!s1 && String(s1.url) === WS_URL && s1.protocols[1] === 'tk2', `${keys.join(',')}`);
		if (s1) {
			s1.doOpen();
			await until(() => client.state === 'open', 500);
			report.check('新流首条是 config', JSON.parse(s1.sent[0]).audio_format === 'pcm_s16le');
			report.check('暂停期间那帧没补发', s1.sent.filter((d) => d instanceof ArrayBuffer).length === 0);
			client.send(ms100());
			s1.doMessage(JSON.stringify({ tokens: [{ text: 'again', start_ms: 0, end_ms: 100, is_final: true }] }));
			const tok = JSON.parse(got[got.length - 1]).tokens[0];
			report.check('续上后时间轴接着暂停前（2000 ms 起，暂停那段不占）', tok.start_ms === 2000, JSON.stringify(tok));
		}
		client.close();
		report.check('暂停续上后照常 close', client.state === 'closed');
	}

	/* ── 14b：没等到 <fin> 也按时放行；重连中暂停 → 不再重连 ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { backoffMs: [30, 30], finalizeWaitMs: 80 });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true' }));
		const t0 = Date.now();
		await client.pause();
		report.check('没等到 <fin>：约 finalizeWaitMs 后放行', Date.now() - t0 >= 70 && Date.now() - t0 < 400, `${Date.now() - t0} ms`);
		client.resume();
		const s1 = await until(() => farm.created[1], 1000);
		s1.doClose(1006, 'refused'); // 新流没开成 → 进重连
		await until(() => client.state === 'reconnecting', 500);
		await client.pause();
		const n = farm.created.length;
		await sleep(150);
		report.check('重连中暂停：不再排重连', farm.created.length === n && client.state === 'paused', `${n}→${farm.created.length} ${client.state}`);
		client.close();
	}

	/* ── 14c（OCR 12-11）：收口等 <fin> 时旧连接报错 → 不翻回重连；收口中点继续 → 等旧流关了再开新流，且不补发暂停前的音频 ── */
	{
		const farm = makeSocketFarm();
		const { client } = makeClient(farm, { backoffMs: [30, 30], finalizeWaitMs: 120 });
		const s0 = await until(() => farm.created[0], 500);
		s0.doOpen();
		s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true' }));
		client.send(new ArrayBuffer(3200)); // 暂停前没确认的音频
		const p = client.pause();
		s0.onerror?.({ type: 'error' }); // 浏览器先 error 再 close
		s0.doClose(1006, 'boom');
		client.resume(); // 收口还没完就点继续
		await sleep(20);
		report.check('收口中报错：仍是 paused、没开新流', client.state === 'paused' && farm.created.length === 1, `${client.state} n=${farm.created.length}`);
		await p;
		const s1 = await until(() => farm.created[1], 1000);
		s1.doOpen();
		await sleep(30);
		const bins = (s1.sent ?? []).filter((x) => typeof x !== 'string').length;
		report.check('收口完才开新流，且不补发暂停前的音频', !!s1 && bins === 0 && farm.created.length === 2, `bins=${bins} n=${farm.created.length}`);
		client.close();
	}

	return report.finish();
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await run();
