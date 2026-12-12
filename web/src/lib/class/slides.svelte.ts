// 课上传课件（Owen 12-10 按推荐定）：挑出的术语这节翻译下一句就用上（识别等下一条流），也并进这门课的术语表。
// 两个入口：「更多」里的「传课件」按钮、整页拖进来（拖的时候盖一层薄罩）。
import { ApiError, api } from '#lib/api/index.ts';
import { mergeTermsInto, termsText } from '#lib/env.ts';
import { pushTerms } from '#lib/terms/cloud.ts';

const SLIDE_EXT = /\.(pdf|pptx|docx)$/i;

export type SlideDeps = {
	/** 这节课的课名（可以是空串：没起名） */
	course: () => string;
	/** 把术语加进正在上的课，返回其中新的个数；没在上课 = null（拖放不接） */
	addTerms: () => ((terms: string[]) => number) | null;
};

export class SlideDrop {
	busy = $state(false);
	/** 「更多」里那行的说明：进度 / 结果 / 没读成的原因 */
	note = $state('');
	/** 正拖着文件悬在页面上（盖薄罩） */
	dragging = $state(false);
	#depth = 0;
	#d: SlideDeps;

	constructor(deps: SlideDeps) {
		this.#d = deps;
	}

	async add(all: File[]) {
		const files = all.filter((f) => SLIDE_EXT.test(f.name));
		if (!files.length) {
			this.note = '只认 PDF、PPTX、DOCX。';
			return;
		}
		const add = this.#d.addTerms();
		if (this.busy || !add) return;
		const course = this.#d.course();
		this.busy = true;
		this.note = '正在读课件…';
		try {
			const { termsFromFiles } = await import('#lib/prep/browser.ts');
			const r = await termsFromFiles(files, course || '这节课', (p) => (this.note = `正在从课件里挑术语（${p.done}/${p.total}）…`));
			const n = add(r.terms);
			if (course && r.terms.length && mergeTermsInto(course, r.terms.join('\n'))) void pushTerms(api, course, termsText(course)).catch(() => {});
			const bad = r.failed.map((f) => `${f.name}：${f.reason}`).join('；');
			this.note =
				(r.terms.length ? `挑出 ${r.terms.length} 个术语，${n ? `${n} 个新的从下一句翻译起用上` : '都已经在用了'}。` : '没挑出术语。') +
				(bad ? ` 没读成：${bad}` : '');
		} catch (err) {
			this.note = err instanceof ApiError ? err.message : `没读成：${err instanceof Error ? err.message : String(err)}`;
		} finally {
			this.busy = false;
		}
	}

	/** `<input type=file>` 的 onchange */
	pick = (e: Event) => {
		const input = e.currentTarget as HTMLInputElement;
		const files = [...(input.files ?? [])];
		input.value = '';
		void this.add(files);
	};

	// ---- 整页拖放（挂在 <svelte:window> 上）；只在真上课时接，拖的是文件才接 ----
	#accepts(e: DragEvent) {
		return !!e.dataTransfer?.types.includes('Files') && !!this.#d.addTerms();
	}
	dragenter = (e: DragEvent) => {
		if (!this.#accepts(e)) return;
		e.preventDefault();
		this.#depth++;
		this.dragging = true;
	};
	dragover = (e: DragEvent) => {
		if (!this.#accepts(e)) return;
		e.preventDefault();
		if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
	};
	dragleave = (e: DragEvent) => {
		this.#depth = Math.max(0, this.#depth - 1);
		// relatedTarget 为空 = 拖出窗口或 Esc 取消：计数可能没配平，直接复位，别让遮罩一直盖着
		if (!this.#depth || !e.relatedTarget) {
			this.#depth = 0;
			this.dragging = false;
		}
	};
	/** 松手：读课件；返回 true = 接了（上课页据此打开「更多」看进度） */
	drop(e: DragEvent): boolean {
		if (!this.#accepts(e)) return false;
		e.preventDefault();
		this.#depth = 0;
		this.dragging = false;
		void this.add([...(e.dataTransfer?.files ?? [])]);
		return true;
	}
}
