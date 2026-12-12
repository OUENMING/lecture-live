// `npm test`：跑 package.json 里全部 `test:*`（一个接一个），最后一张汇总表；有一组红就退出码 1。
// 顺带守一条：tests/ 下每个目录都得被某个 `test:*` 覆盖 —— 以前 tests/course、tests/recap 共 54 条没人跑。
// `--skip a,b` 跳过某几组（如 audio-asr 要真浏览器时）。
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const root = path.resolve(import.meta.dirname, '..');
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
const skipArg = process.argv.indexOf('--skip');
const skip = new Set(skipArg > 0 ? process.argv[skipArg + 1].split(',').map((s) => `test:${s}`) : []);
const suites = Object.entries(pkg.scripts).filter(([k]) => k.startsWith('test:'));

const covered = new Set(suites.flatMap(([, cmd]) => [...cmd.matchAll(/tests\/([\w-]+)\//g)].map((m) => m[1])));
const orphans = fs
	.readdirSync(path.join(root, 'tests'), { withFileTypes: true })
	.filter((e) => e.isDirectory() && e.name !== 'helpers' && !covered.has(e.name))
	.map((e) => e.name);

const rows = [];
for (const [name] of suites) {
	if (skip.has(name)) {
		rows.push([name, 'skip', '']);
		continue;
	}
	const t0 = Date.now();
	const r = spawnSync('npm', ['run', '-s', name], { cwd: root, encoding: 'utf8' });
	const out = `${r.stdout}\n${r.stderr}`;
	const pass = out.match(/^# pass (\d+)/m)?.[1] ?? '?';
	const fail = out.match(/^# fail (\d+)/m)?.[1] ?? (r.status ? '?' : '0');
	rows.push([name, r.status === 0 ? 'ok' : 'FAIL', `pass ${pass} fail ${fail} · ${((Date.now() - t0) / 1000).toFixed(1)} s`]);
	if (r.status !== 0) process.stdout.write(out.split('\n').filter((l) => /^not ok|error:|Error/.test(l)).slice(0, 12).join('\n') + '\n');
}
for (const [n, s, d] of rows) console.log(`${s.padEnd(5)} ${n.padEnd(18)} ${d}`);
if (orphans.length) console.log(`FAIL  没有 test:* 覆盖的测试目录：${orphans.join(', ')}`);
process.exit(rows.some((r) => r[1] === 'FAIL') || orphans.length ? 1 : 0);
