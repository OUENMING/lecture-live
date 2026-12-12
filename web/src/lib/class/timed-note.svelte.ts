// 一次性提示：显示几秒后自己收起（已接回 / 麦克风断开 / 小窗没开成 / 开不了小窗的那一句）。
// 2026-12-02：原来提示一直挂着，而横幅一次只显示一条 —— 排在前面的一直不走，后面「网断了 / 额度用完」就看不到。
export class TimedNote {
	text = $state('');
	#timer: ReturnType<typeof setTimeout> | undefined;

	/** 显示 `msg`，`ms` 毫秒后收起（中途换了别的提示就不收别人的） */
	show(msg: string, ms: number) {
		this.text = msg;
		clearTimeout(this.#timer);
		this.#timer = setTimeout(() => {
			if (this.text === msg) this.text = '';
		}, ms);
	}

	clear() {
		this.text = '';
	}

	dispose() {
		clearTimeout(this.#timer);
	}
}
