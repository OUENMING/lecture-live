// 桌面源在哪（core-py 漂移判据用）：与 `scripts/sync-core.py` 的 find_desktop 同一条规则 ——
// `CL_DESKTOP` > 同一份 checkout 的仓库根（web/ 的上一层，有 stream_asr.py 就是）> 旁边的 ../lecture-live。
// 先认同一份 checkout：拿同一个提交里的桌面代码比，才不会因为 ~/lecture-live 停在别的分支而误报漂移。
import fs from 'node:fs';
import path from 'node:path';

export function desktopRoot(webRoot: string): string {
	if (process.env.CL_DESKTOP) return process.env.CL_DESKTOP;
	const same = path.resolve(webRoot, '..');
	return fs.existsSync(path.join(same, 'stream_asr.py')) ? same : path.resolve(webRoot, '../../lecture-live');
}
