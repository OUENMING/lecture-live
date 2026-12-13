<script lang="ts">
	// 上课页的四种按钮，样式只在这里定一次（原来在 +page.svelte 里，拆出组件后各处共用）：
	//   pill —— 小胶囊（「更多」里的开关、一些事儿的忽略 / 记下、回顾的收起）
	//   tool —— 控制条上的透明钮（`wide` 加宽：置顶小窗 / 更多；字号 A−/A+ 不加）
	//   soft —— 带边框的次要动作（回开课页、横幅里的「知道了」）
	//   end  —— 实心主动作（下课、横幅里的「下课了」「用本机翻译」）
	//   switch —— 胶囊开关（「更多」里的说话人 / 全屏 / 侧栏）：圆点左关右开，没有字；
	//             要 `aria-checked` + `aria-label`（或 aria-labelledby），读屏才知道开的是什么
	// 只认 class 名、不套 `button` 元素选择器：别的组件（MicMenu 也有 .tool / .soft）不受影响。
	import type { Snippet } from 'svelte';
	import type { HTMLButtonAttributes } from 'svelte/elements';

	type Props = HTMLButtonAttributes & {
		variant: 'pill' | 'tool' | 'soft' | 'end' | 'switch';
		/** 开关没有字，可不给 */
		children?: Snippet;
	};
	let { variant, class: cls, type = 'button', children, ...rest }: Props = $props();
	const base = { pill: 'pill-btn', tool: 'tool', soft: 'soft', end: 'end', switch: 'switch' };
</script>

<button class={[base[variant], cls]} {type} role={variant === 'switch' ? 'switch' : undefined} {...rest}>{@render children?.()}</button>

<style>
	button {
		font-family: inherit;
		color: inherit;
	}
	.pill-btn {
		flex: none;
		min-width: 56px;
		height: 32px;
		padding: 0 12px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		background: transparent;
		color: var(--on-glass-2);
		font-size: var(--fs-xs);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease);
	}
	.pill-btn:hover,
	.pill-btn[aria-checked='true'] {
		background: var(--glass-hover);
		color: var(--on-glass);
	}
	.pill-btn:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
	}
	.pill-btn:disabled {
		cursor: default;
		opacity: 0.6;
	}
	.pill-btn.keep {
		border-color: transparent;
		background: var(--on-glass);
		color: var(--glass-ground);
	}
	.pill-btn.keep:hover {
		background: var(--on-glass-2);
		color: var(--glass-ground);
	}

	/* 胶囊开关：关 = 浅底圆点靠左；开 = 实心底圆点靠右 */
	.switch {
		flex: none;
		position: relative;
		width: 44px;
		height: 26px;
		padding: 0;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		background: var(--glass-hover);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			border-color var(--fast) var(--ease);
	}
	.switch::after {
		content: '';
		position: absolute;
		top: 2px;
		left: 2px;
		width: 20px;
		height: 20px;
		border-radius: 50%;
		background: var(--on-glass-2);
		transition:
			transform var(--fast) var(--ease),
			background-color var(--fast) var(--ease);
	}
	.switch[aria-checked='true'] {
		border-color: transparent;
		background: var(--on-glass);
	}
	.switch[aria-checked='true']::after {
		transform: translateX(18px);
		background: var(--glass-ground);
	}
	.switch:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
	}
	.switch:disabled {
		cursor: default;
		opacity: 0.5;
	}

	.tool {
		height: 34px;
		min-width: 34px;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 7px;
		padding: 0 8px;
		border: 0;
		border-radius: var(--radius-pill);
		background: transparent;
		color: var(--on-glass-2);
		font-size: var(--fs-s);
		cursor: pointer;
		transition:
			background-color var(--fast) var(--ease),
			color var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.tool.wide {
		height: 42px;
		padding: 0 14px;
	}
	.tool:hover:not(:disabled) {
		background: var(--glass-hover);
		color: var(--on-glass);
	}
	.tool:active:not(:disabled) {
		transform: scale(0.95);
	}
	.tool:disabled {
		color: var(--on-glass-3);
		opacity: 0.5;
		cursor: default;
	}
	.tool[aria-pressed='true'] {
		color: var(--on-glass);
		background: var(--glass-hover);
	}

	.soft {
		align-self: flex-start;
		margin-top: 8px;
		height: 38px;
		padding: 0 16px;
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-pill);
		background: var(--glass-hover);
		font-size: var(--fs-s);
		cursor: pointer;
	}

	.end {
		margin-left: 6px;
		height: 42px;
		padding: 0 22px;
		border: 0;
		border-radius: var(--radius-pill);
		background: var(--on-glass);
		color: var(--glass-ground);
		font-size: var(--fs-s);
		font-weight: 600;
		white-space: nowrap;
		cursor: pointer;
		transition:
			opacity var(--fast) var(--ease),
			transform var(--fast) var(--ease);
	}
	.end:hover {
		opacity: 0.88;
	}
	.end:active {
		transform: scale(0.97);
	}

	.tool:focus-visible,
	.end:focus-visible,
	.soft:focus-visible {
		outline: 2px solid var(--on-glass);
		outline-offset: 2px;
	}

	@media (max-width: 620px) {
		.tool.wide {
			padding: 0 10px;
		}
		.end {
			padding: 0 16px;
		}
	}
	@media (max-width: 440px) {
		.tool.wide {
			padding: 0 8px;
		}
		.end {
			padding: 0 14px;
		}
	}
</style>
