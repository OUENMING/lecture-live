// 圣诞开场动画网页版：直接用桌面那份页面（`xmas/page/`，唯一真源），build 前拷进 static/xmas/。
// 不进仓库（.gitignore /static/xmas/），免得两份漂移；桌面改了动画，网页下次发版自动跟上。
import { cpSync, mkdirSync, existsSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const src = join(here, '..', '..', 'xmas', 'page');
const dst = join(here, '..', 'static', 'xmas');
mkdirSync(dst, { recursive: true });
for (const f of ['index.html', 'cats.js', 'doodles.js']) {
	if (!existsSync(join(src, f))) {
		console.error(`sync-xmas: 缺 ${join(src, f)}`);
		process.exit(1);
	}
	cpSync(join(src, f), join(dst, f));
}
console.log('sync-xmas: xmas/page → static/xmas/');
