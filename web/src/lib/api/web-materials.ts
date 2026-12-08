// lib/api/web-materials.ts —— 课件文字上云的两个接口（docs/PLAN-web-notes-materials-20261208.md）。
// 对外：putMaterial / listMaterials；一律经 `lib/api/http.request` + `identity.headers('web')`，不自己 fetch。
// 按**会话**存（返工 2026-12-08）：一份课件一次 PUT，服务端按「session_id + 课件名哈希」存 R2，
// 同名覆盖（幂等），prep 重跑整批重传不会堆重复对象；课件跟着这一节课走，课名开课前是空占位、
// 课后随便改名都不影响。失败只抛 `ApiError` —— 要不要吞由 `lib/prep/upload.ts` 定（课件只是加分项）。
import { request, type FetchLike } from './http';

/** 调用方可以不传网络选项：测试注入假 fetch，生产走默认 */
export interface WebMaterialsOptions {
	fetch?: FetchLike;
	/** 总墙钟；默认交给 http.ts（10 s） */
	deadlineMs?: number;
}

/** GET /v1/web/materials 回的元数据（给界面以后显示用；不带正文） */
export interface MaterialFileSummary {
	name: string;
	chars: number;
	at: string;
}

export interface MaterialsList {
	files: MaterialFileSummary[];
}

const base = (opts: WebMaterialsOptions) => ({ call: 'web_materials', ...opts });

/** 上传一份课件抽出的文字（超 200 000 字符服务端回 413；prepare.ts 那头已先截好）。 */
export async function putMaterial(
	sessionId: string,
	name: string,
	text: string,
	opts: WebMaterialsOptions = {}
): Promise<void> {
	await request('/v1/web/materials', { session_id: sessionId, name, text }, {
		...base(opts),
		method: 'PUT'
	});
}

/** 这节课已存的课件列表（会话不在 / 没传过 = 空数组）。 */
export async function listMaterials(
	sessionId: string,
	opts: WebMaterialsOptions = {}
): Promise<MaterialsList> {
	const q = new URLSearchParams({ session_id: sessionId });
	const res = await request<Partial<MaterialsList>>(
		`/v1/web/materials?${q.toString()}`,
		undefined,
		{ ...base(opts), method: 'GET' }
	);
	const files = Array.isArray(res?.files)
		? res.files.filter(
				(f): f is MaterialFileSummary =>
					!!f && typeof f.name === 'string' && Number.isFinite(f.chars)
			)
		: [];
	return { files };
}
