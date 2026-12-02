// 课后笔记（服务端 note.html = 桌面 note_html.py 同一份页面）引用的排版增强 heti 与导图 markmap：
// 桌面是装到笔记旁边的相对路径（.classlive-assets/…），网页嵌进 iframe 时取不到 → 导图不出、排版退化。
// build 前把仓库里的副本（`vendor/heti/<版本>/`、`vendor/markmap/<版本>/`，唯一真源）拷进 static/note-assets/，
// `lib/after/note-frame.ts` 把相对路径改成本站同源地址（国内到 jsDelivr 时好时坏，同 vendor-fetch 的理由）。
// 不进仓库（.gitignore /static/note-assets/），免得两份漂移。
import { cpSync, mkdirSync, readdirSync, statSync, existsSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const vendor = join(here, '..', '..', 'vendor');
const dst = join(here, '..', 'static', 'note-assets');
let n = 0;
for (const lib of ['heti', 'markmap']) {
	const root = join(vendor, lib);
	if (!existsSync(root)) {
		console.error(`sync-note-assets: 缺 ${root}`);
		process.exit(1);
	}
	for (const ver of readdirSync(root)) {
		const src = join(root, ver);
		if (!statSync(src).isDirectory()) continue;
		mkdirSync(join(dst, lib, ver), { recursive: true });
		for (const f of readdirSync(src)) {
			if (!statSync(join(src, f)).isFile()) continue;
			cpSync(join(src, f), join(dst, lib, ver, f));
			n++;
		}
	}
}
console.log(`sync-note-assets: vendor/{heti,markmap} → static/note-assets/（${n} 个文件）`);
