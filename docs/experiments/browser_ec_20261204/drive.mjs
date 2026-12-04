import fs from 'node:fs'; import { createRequire } from 'node:module';
const req = createRequire('/opt/homebrew/lib/node_modules/@mermaid-js/mermaid-cli/'); const puppeteer = req('puppeteer');
const [wav, ec, ns, agc, secs, out] = process.argv.slice(2);
const b = await puppeteer.launch({headless:'shell',args:['--use-fake-ui-for-media-stream','--use-fake-device-for-media-stream',`--use-file-for-fake-audio-capture=${wav}`,'--no-sandbox','--disable-features=AudioServiceSandbox,AudioServiceOutOfProcess','--autoplay-policy=no-user-gesture-required','--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows']});
const p = await b.newPage(); await p.goto('http://127.0.0.1:5391/page.html');
const r = await p.evaluate((a,b2,c,d)=>window.go(a,b2,c,d), ec==='1', ns==='1', agc==='1', Number(secs));
fs.writeFileSync(out, Buffer.from(r.b64,'base64')); console.log(JSON.stringify({rate:r.rate,n:r.n,k:r.k,state:r.state}));
await b.close();
