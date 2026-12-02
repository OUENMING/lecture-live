// 真 Soniox：开流(enable_reconnect) → 拿 token → 断(4000) → 续接成功拿新 token → 断(4000)
// → 情形A：用「旧(已用过)」token 续接；情形B：开 socket 后 6 s 才发 reconnect（模拟主线程卡）
import fs from 'node:fs';
const code = fs.readFileSync(process.env.HOME + '/.classlive/test-key', 'utf8').trim();
const kr = await fetch('https://asr.bldcam.page/v1/soniox/key', { method: 'POST', headers: { Authorization: 'Bearer ' + code, 'content-type': 'application/json', 'X-ClassLive-Install': process.env.CL_INSTALL_ID }, body: JSON.stringify({ region: 'jp' }) });
const kj = await kr.json(); console.log('key', kr.status); const key = kj.api_key;
const URL0 = 'wss://stt-rt.jp.soniox.com/transcribe-websocket';
const silence = new ArrayBuffer(3200);
const log = (...a) => console.log(new Date().toISOString().slice(11, 23), ...a);
function open(url, first, delayFirst = 0) {
  return new Promise((res) => {
    const ws = new WebSocket(url, ['soniox-api-key', key]); const msgs = []; let timer;
    ws.onopen = () => { setTimeout(() => { try { ws.send(first) } catch {} ; timer = setInterval(() => { try { ws.send(silence) } catch {} }, 100); }, delayFirst); };
    ws.onmessage = (e) => { const m = String(e.data); if (!/^{"tokens":[]/.test(m)) msgs.push(m); };
    ws.onerror = (e) => console.log('ws error', e.message); ws.onclose = (e) => { clearInterval(timer); res({ code: e.code, reason: e.reason, msgs }); };
    ws._msgs = msgs; ws._timer = () => clearInterval(timer);
    res.ws = ws; open.last = ws;
  });
}
const cfg = JSON.stringify({ model: 'stt-rt-v6', audio_format: 'pcm_s16le', sample_rate: 16000, num_channels: 1, language_hints: ['en'], enable_reconnect: true });
// 1 开流
let p = open(URL0, cfg); let ws = open.last; await new Promise(r => setTimeout(r, 2500));
const rc = ws._msgs.map(m => { try { return JSON.parse(m) } catch { return {} } }).find(m => m.type === 'reconnect');
log('start ok', !!rc); ws._timer(); ws.close(4000); log('close1', JSON.stringify(await p));
// 2 续接成功
p = open(rc.reconnect_url, JSON.stringify({ type: 'reconnect', reconnect_token: rc.reconnect_token, last_seq: 0 })); ws = open.last;
await new Promise(r => setTimeout(r, 2000));
const rd = ws._msgs.map(m => { try { return JSON.parse(m) } catch { return {} } }).find(m => m.type === 'reconnected');
log('resume1', ws._msgs.map(m=>m.slice(0,90))); ws._timer(); ws.close(4000); log('close2', JSON.stringify(await p));
// A 用旧 token
p = open(rc.reconnect_url, JSON.stringify({ type: 'reconnect', reconnect_token: rc.reconnect_token, last_seq: 0 })); log('A old-token', JSON.stringify(await Promise.race([p, new Promise(r => setTimeout(() => r('still-open-8s'), 8000))])), open.last._msgs.map(m=>m.slice(0,160)));
try { open.last._timer(); open.last.close(4000) } catch {}
// B 新 token，但 6 s 后才发 reconnect
p = open(rc.reconnect_url, JSON.stringify({ type: 'reconnect', reconnect_token: rd?.reconnect_token, last_seq: 0 }), 6000); log('B delayed', JSON.stringify(await Promise.race([p, new Promise(r => setTimeout(() => r('still-open-12s'), 12000))])));
try { open.last._timer(); open.last.close(1000) } catch {}
// C 再用新 token 续接一次（B 之后）
p = open(rc.reconnect_url, JSON.stringify({ type: 'reconnect', reconnect_token: rd?.reconnect_token, last_seq: 0 })); log('C after-B', JSON.stringify(await Promise.race([p, new Promise(r => setTimeout(() => r('still-open-8s'), 8000))])), open.last._msgs.map(m=>m.slice(0,160)));
try { open.last._timer(); open.last.close(1000) } catch {}
process.exit(0);
