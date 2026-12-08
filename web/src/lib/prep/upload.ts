// lib/prep/upload.ts —— 课件文字上云的「永不抛」包装（2026-12-08）。
// prepare 抽出的 texts 逐份 PUT /v1/web/materials：一份失败只计数、不带走其余 ——
// 课件是课后笔记的加分项，别为它挡住下课或报错弹窗；调用方只看 {ok, failed}。
// 结构化依赖（`MaterialsApi`）：真链路给 `api`（lib/api/index.ts），测试给假对象。
export interface UploadableMaterial {
	name: string;
	text: string;
}

/** `lib/api` 里被用到的那一个口子（`putMaterial`）—— 测试注入假实现就照这个形状 */
export interface MaterialsApi {
	putMaterial(course: string, name: string, text: string): Promise<unknown>;
}

export interface UploadMaterialsResult {
	/** 上传成功几份 */
	ok: number;
	/** 失败几份（网络 / 413 / 409 都算 —— 都不重试，下课那一刻尽力而为） */
	failed: number;
}

/** 逐份上传；`course` 是用户填的课名（与上传术语同一口径，服务端自己归一键）。 */
export async function uploadMaterials(
	api: MaterialsApi,
	course: string,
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
			await api.putMaterial(course, t.name, t.text);
			ok += 1;
		} catch {
			failed += 1;
		}
	}
	return { ok, failed };
}
