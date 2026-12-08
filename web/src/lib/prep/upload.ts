// lib/prep/upload.ts —— 课件文字上云的「永不抛」包装（2026-12-08；同日返工：按会话传）。
// prepare 抽出的 texts 逐份 PUT /v1/web/materials：一份失败只计数、不带走其余 ——
// 课件是课后笔记的加分项，别为它挡住下课或报错弹窗；调用方只看 {ok, failed}。
// 结构化依赖（`MaterialsApi`）：真链路给 `api`（lib/api/index.ts），测试给假对象。
// `sessionId` 从 `lib/api/web-session.startSession` 回包来；首页 prep 与上课页之间的交接
// 走 `lib/prep/pending.ts`（纯内存）。
export interface UploadableMaterial {
	name: string;
	text: string;
}

/** `lib/api` 里被用到的那一个口子（`putMaterial`）—— 测试注入假实现就照这个形状 */
export interface MaterialsApi {
	putMaterial(sessionId: string, name: string, text: string): Promise<unknown>;
}

export interface UploadMaterialsResult {
	/** 上传成功几份 */
	ok: number;
	/** 失败几份（网络 / 413 / 409 都算 —— 都不重试，下课那一刻尽力而为） */
	failed: number;
}

/** 逐份上传；`sessionId` 是服务端回的会话 id（课件跟着这节课走，课名怎么改都不影响）。 */
export async function uploadMaterials(
	api: MaterialsApi,
	sessionId: string,
	texts: readonly UploadableMaterial[]
): Promise<UploadMaterialsResult> {
	let ok = 0;
	let failed = 0;
	for (const t of texts || []) {
		if (!t || typeof t.name !== 'string' || typeof t.text !== 'string') {
			failed += 1; // 形状不对也算失败（计数诚实），但绝不抛
			continue;
		}
		try {
			await api.putMaterial(sessionId, t.name, t.text);
			ok += 1;
		} catch {
			failed += 1;
		}
	}
	return { ok, failed };
}
