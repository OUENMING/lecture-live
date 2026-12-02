// 临时复现（job tmp 用，不入库）：续接时服务端回一条非 reconnect_failed 的错误再 close(1000)
import { makeSocketFarm, until, sleep } from './lib.mjs';
import { createSonioxClient } from '../../src/lib/asr/soniox.ts';
const farm = makeSocketFarm(); const keys = [];
const client = createSonioxClient({ getKey: async () => { keys.push('k'); return 'tk' + keys.length; },
  url: 'wss://example.test/rt', createSocket: (u, p) => new farm.FakeSocket(u, p),
  backoffMs: [5, 5, 5, 5, 5, 5], keepaliveMs: 15000, keepaliveTickMs: 500 });
const s0 = await until(() => farm.created[0], 500); s0.doOpen();
s0.doMessage(JSON.stringify({ type: 'reconnect', reconnect_token: 'tok1', reconnect_url: 'wss://example.test/rt?reconnect=true' }));
s0.doClose(1006, '');
for (let i = 1; i <= 6; i++) {
  const s = await until(() => farm.created[i], 1500).catch(() => null);
  if (!s) break;
  s.doOpen();
  // Soniox 风格错误帧（没有 type 字段），然后服务端正常关
  s.doMessage(JSON.stringify({ error_code: 400, error_message: 'Invalid reconnect token.' }));
  s.doClose(1000, '');
}
await sleep(200);
console.log(JSON.stringify({ sockets: farm.created.length, urls: farm.created.map(s => String(s.url).includes('reconnect') ? 'resume' : 'new'), getKey_calls: keys.length, state: client.state }));
client.close();
