<script lang="ts">
	// 表达式的排版版：浏览器原生 MathML（S2，零依赖、读屏可读、真数学字体）。解析失败就原样显示。
	// 用 attachment 按节点树逐个 createElementNS 建元素（标签只有 MNode 那 7 种、文字走 textContent），不用 {@html}。
	import { mathml, parseExpr, type MathOpts, type MNode } from '../expr.ts';

	let { expr, vars, opts = {} }: { expr: string; vars: readonly string[]; opts?: MathOpts } = $props();
	const r = $derived(parseExpr(expr, vars));
	const tree = $derived(r.ok ? mathml(r.ast, opts) : null);

	const NS = 'http://www.w3.org/1998/Math/MathML';
	function build(n: MNode): Element {
		const el = document.createElementNS(NS, n.tag);
		if (n.cls) el.setAttribute('class', n.cls);
		if (n.text !== undefined) el.textContent = n.text;
		else for (const k of n.kids ?? []) el.append(build(k));
		return el;
	}
	const draw = (t: MNode) => (el: Element) => {
		el.replaceChildren(build(t));
	};
</script>

{#if tree}<math class="mt" {@attach draw(tree)}></math>{:else}<span class="raw">{expr}</span>{/if}

<style>
	.mt {
		color: var(--on-glass);
		font-size: 1.08em;
		math-style: normal;
	}
	.mt :global(.c1) {
		color: var(--c1);
	}
	.mt :global(.c2) {
		color: var(--c2);
	}
	.mt :global(.c3) {
		color: var(--c3);
	}
	.mt :global(.c4) {
		color: var(--c4);
	}
	.raw {
		color: var(--on-glass);
	}
</style>
