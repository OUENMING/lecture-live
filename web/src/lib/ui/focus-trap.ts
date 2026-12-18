// 模态里 Tab 转圈（WAI-ARIA APG 模态对话框）：最后一个可聚焦的再按 Tab 回到第一个，Shift+Tab 反过来。
// 原生 showModal 只挡住页面，焦点还会跑到浏览器地址栏 / body；自己画的抽屉连页面都挡不住。下课卡、窄屏伴学抽屉共用这一处。

const FOCUSABLE = 'button, [href], input, textarea, select, summary, [tabindex]:not([tabindex="-1"])';

/** 在模态容器的 keydown 里调；不是 Tab 就什么都不做 */
export function trapTab(box: HTMLElement, e: KeyboardEvent): void {
	if (e.key !== 'Tab') return;
	const all = [...box.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((x) => !x.hasAttribute('disabled') && x.getClientRects().length > 0);
	const first = all[0];
	const last = all.at(-1);
	if (!first || !last) return;
	const at = document.activeElement;
	if (e.shiftKey && (at === first || !box.contains(at))) {
		e.preventDefault();
		last.focus();
	} else if (!e.shiftKey && (at === last || !box.contains(at))) {
		e.preventDefault();
		first.focus();
	}
}
