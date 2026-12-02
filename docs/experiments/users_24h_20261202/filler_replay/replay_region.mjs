// 实时速度重放 PCM 到 Soniox，统计每分钟定稿句与 "All right." 数。用 test1 码（花费极小）。
import fs from 'node:fs';
const [pcmPath, variant, outPath] = process.argv.slice(2);
const code = fs.readFileSync(process.env.HOME + '/.classlive/test-key', 'utf8').trim();
const kr = await fetch('https://asr.bldcam.page/v1/soniox/key', { method: 'POST', headers: { Authorization: 'Bearer ' + code, 'content-type': 'application/json', 'X-ClassLive-Install': process.env.CL_INSTALL_ID }, body: JSON.stringify({ region: process.env.REGION || 'eu' }) });
const key = (await kr.json()).api_key;
const base = { model: 'stt-rt-v6', audio_format: 'pcm_s16le', sample_rate: 16000, num_channels: 1, language_hints: ['en'], enable_endpoint_detection: true };
const web = { ...base, endpoint_latency_adjustment_level: 2, endpoint_sensitivity: 0.3, max_endpoint_delay_ms: 1500, enable_speaker_diarization: true, enable_reconnect: true };
const cfg = { web, web_noep: { ...base, enable_speaker_diarization: true, enable_reconnect: true }, desk: { ...base, enable_language_identification: true, enable_speaker_diarization: true } }[variant];
const pcm = fs.readFileSync(pcmPath); const FR = 3200; // 100 ms
const ws = new WebSocket('wss://stt-rt.' + (process.env.REGION || 'eu') + '.soniox.com/transcribe-websocket', ['soniox-api-key', key]);
let cur = '', curT = 0; const sents = []; let i = 0, timer;
ws.onopen = () => { ws.send(JSON.stringify(cfg)); timer = setInterval(() => { if (i >= pcm.length) { clearInterval(timer); ws.send(''); return; } ws.send(pcm.subarray(i, i + FR)); i += FR; }, 100); };
ws.onmessage = (e) => { const m = JSON.parse(String(e.data)); if (m.error_code) { console.error('ERR', m.error_message); }
  for (const t of m.tokens || []) { if (!t.is_final) continue; if (t.text === '<end>') { if (cur.trim()) sents.push({ t: curT / 1000, en: cur.trim() }); cur = ''; continue; } if (!cur) curT = t.start_ms; cur += t.text; } };
ws.onclose = (e) => { if (cur.trim()) sents.push({ t: curT / 1000, en: cur.trim() }); fs.writeFileSync(outPath, JSON.stringify(sents)); console.log(variant, 'closed', e.code, sents.length); process.exit(0); };
