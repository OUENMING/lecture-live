<script lang="ts">
	// 流程图：flow.ts 分层，这里按层排格子、连线。点节点展开 detail。
	// 按实际像素排（不缩放，字号恒定）：≤5 层且横排放得下就横排，否则竖排（S7）；节点一种样式，有 detail 的带一个小展开标。
	import { layout } from '../flow.ts';
	import type { FlowSpec } from '../registry.ts';

	let { spec }: { spec: FlowSpec } = $props();
	const uid = $props.id();

	const NW = 112;
	const NH = 40;
	const GAP_L = 28; // 层间（竖排）
	const GAP_LX = 40; // 层间（横排，要放箭头和边标签）
	const GAP_N = 14; // 层内

	let width = $state(600);
	const L = $derived(layout(spec.nodes.map((n) => n.id), spec.edges));
	const rightW = $derived(L.layers.length * (NW + GAP_LX) - GAP_LX + 8);
	const dir = $derived(L.layers.length <= 5 && rightW <= width ? 'right' : 'down');
	const maxIn = $derived(Math.max(...L.layers.map((l) => l.length)));
	const pos = $derived.by(() => {
		const m: Record<string, { x: number; y: number }> = {};
		L.layers.forEach((ids, li) => {
			ids.forEach((id, ni) => {
				const off = ((maxIn - ids.length) * (dir === 'down' ? NW + GAP_N : NH + GAP_N)) / 2;
				m[id] = dir === 'down' ? { x: off + ni * (NW + GAP_N), y: li * (NH + GAP_L) } : { x: li * (NW + GAP_LX), y: off + ni * (NH + GAP_N) };
			});
		});
		return m;
	});
	const W = $derived(dir === 'down' ? maxIn * (NW + GAP_N) - GAP_N : L.layers.length * (NW + GAP_LX) - GAP_LX);
	const H = $derived(dir === 'down' ? L.layers.length * (NH + GAP_L) - GAP_L : maxIn * (NH + GAP_N) - GAP_N);
	const node = $derived(new Map(spec.nodes.map((n) => [n.id, n])));

	const edges = $derived(
		spec.edges.map((e, i) => {
			const a = pos[e.from];
			const b = pos[e.to];
			const back = L.back.has(i);
			let d: string;
			let lx: number;
			let ly: number;
			if (dir === 'down') {
				if (back) {
					const x = Math.max(a.x, b.x) + NW + 10;
					d = `M${a.x + NW},${a.y + NH / 2} C${x + 30},${a.y + NH / 2} ${x + 30},${b.y + NH / 2} ${b.x + NW + 2},${b.y + NH / 2}`;
					lx = x + 34;
					ly = (a.y + b.y + NH) / 2;
				} else {
					const x1 = a.x + NW / 2, y1 = a.y + NH, x2 = b.x + NW / 2, y2 = b.y - 2;
					d = `M${x1},${y1} C${x1},${(y1 + y2) / 2} ${x2},${(y1 + y2) / 2} ${x2},${y2}`;
					lx = (x1 + x2) / 2 + 8;
					ly = (y1 + y2) / 2 + 4;
				}
			} else if (back) {
				const y = Math.max(a.y, b.y) + NH + 10;
				d = `M${a.x + NW / 2},${a.y + NH} C${a.x + NW / 2},${y + 30} ${b.x + NW / 2},${y + 30} ${b.x + NW / 2},${b.y + NH + 2}`;
				lx = (a.x + b.x + NW) / 2;
				ly = y + 30;
			} else {
				const x1 = a.x + NW, y1 = a.y + NH / 2, x2 = b.x - 2, y2 = b.y + NH / 2;
				d = `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`;
				lx = (x1 + x2) / 2;
				ly = (y1 + y2) / 2 - 6;
			}
			return { d, label: e.label, lx, ly, back, side: dir === 'down' };
		})
	);
	const hasBack = $derived(L.back.size > 0);
	let open = $state<string | null>(null);
	const detail = $derived(open ? node.get(open) : null);
</script>

<div class="flow" bind:clientWidth={width}>
	<svg
		width={W + 8 + (hasBack && dir === 'down' ? 96 : 0)}
		height={H + 8 + (hasBack && dir === 'right' ? 50 : 0)}
		viewBox={`-4 -4 ${W + 8 + (hasBack && dir === 'down' ? 96 : 0)} ${H + 8 + (hasBack && dir === 'right' ? 50 : 0)}`}
		role="group"
		aria-label="流程图"
	>
		<defs>
			<marker id={`arrow-${uid}`} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
				<path d="M0,0 L8,4 L0,8 Z" />
			</marker>
		</defs>
		{#each edges as e, i (i)}
			<path class="edge" class:back={e.back} d={e.d} marker-end={`url(#arrow-${uid})`} />
			{#if e.label}<text class="el" x={e.lx} y={e.ly} text-anchor={e.side ? 'start' : 'middle'}>{e.label}</text>{/if}
		{/each}
		{#each spec.nodes as n (n.id)}
			{@const p = pos[n.id]}
			<foreignObject x={p.x} y={p.y} width={NW} height={NH}>
				<button
					type="button"
					class="node"
					class:has={!!n.detail}
					class:on={open === n.id}
					disabled={!n.detail}
					aria-expanded={n.detail ? open === n.id : undefined}
					onclick={() => (open = open === n.id ? null : n.id)}
					><span>{n.label}</span>{#if n.detail}<svg class="more" width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path d={open === n.id ? 'M2 6.5l3-3 3 3' : 'M2 3.5l3 3 3-3'} /></svg>{/if}</button
				>
			</foreignObject>
		{/each}
	</svg>
	{#if detail?.detail}
		<p class="detail" aria-live="polite"><b>{detail.label}</b>　{detail.detail}</p>
	{/if}
</div>

<style>
	.flow {
		display: grid;
		gap: 10px;
		min-width: 0;
		overflow-x: auto;
	}
	svg {
		display: block;
		margin-inline: auto;
		max-width: none;
	}
	.edge {
		fill: none;
		stroke: var(--on-glass-3);
		stroke-width: var(--chart-stroke-edge);
	}
	.edge.back {
		stroke-dasharray: 4 3;
	}
	marker path {
		fill: var(--on-glass-3);
	}
	.el {
		fill: var(--on-glass-2);
		font-size: var(--fs-xs);
		paint-order: stroke;
		stroke: var(--glass-ground);
		stroke-width: var(--chart-stroke-halo);
		stroke-linejoin: round;
	}
	.node {
		all: unset;
		box-sizing: border-box;
		width: 100%;
		height: 100%;
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 4px;
		text-align: center;
		padding: 2px 16px;
		font-size: var(--fs-s);
		line-height: 1.25;
		color: var(--on-glass);
		background: var(--glass-ground);
		border: 1px solid var(--glass-line);
		border-radius: var(--radius-xs);
		overflow: hidden;
	}
	.node.has {
		cursor: pointer;
	}
	.node {
		position: relative;
	}
	.more {
		position: absolute;
		right: 6px;
		top: calc(50% - 5px);
		fill: none;
		stroke: var(--on-glass-3);
		stroke-width: 1.4;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
	.node.has:hover,
	.node.on {
		background: var(--glass-raise);
	}
	.node:focus-visible {
		outline: 2px solid var(--focus-ring);
		outline-offset: 1px;
	}
	.detail {
		margin: 0;
		font-size: var(--fs-s);
		color: var(--on-glass-2);
	}
	.detail b {
		color: var(--on-glass);
		font-weight: 600;
	}
</style>
