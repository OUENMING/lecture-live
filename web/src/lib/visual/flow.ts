// lib/visual/flow.ts —— 流程图分层（纯函数）：每个节点放第几层、层内第几个。
// 做法：从入度为 0 的点 DFS 找回边（形成环的那条边，比如「反馈」），去掉回边后按最长路径分层。
// 回边照画，组件把它画成绕回去的弧线。

export interface Layout {
	layer: Map<string, number>;
	/** 每层的节点 id，按出现顺序 */
	layers: string[][];
	/** 指向更早层（或同层）的边的下标 */
	back: Set<number>;
}

export function layout(ids: string[], edges: { from: string; to: string }[]): Layout {
	const out = new Map<string, number[]>(ids.map((id) => [id, []]));
	edges.forEach((e, i) => out.get(e.from)?.push(i));
	const indeg = new Map(ids.map((id) => [id, 0]));
	for (const e of edges) indeg.set(e.to, (indeg.get(e.to) ?? 0) + 1);

	// 1. DFS 标回边（灰色 = 在栈上）
	const color = new Map<string, 0 | 1 | 2>(ids.map((id) => [id, 0]));
	const back = new Set<number>();
	const visit = (u: string) => {
		color.set(u, 1);
		for (const i of out.get(u) ?? []) {
			const v = edges[i].to;
			if (color.get(v) === 1) back.add(i);
			else if (color.get(v) === 0) visit(v);
		}
		color.set(u, 2);
	};
	const roots = ids.filter((id) => indeg.get(id) === 0);
	for (const r of roots.length ? roots : ids.slice(0, 1)) if (color.get(r) === 0) visit(r);
	for (const id of ids) if (color.get(id) === 0) visit(id);

	// 2. 去掉回边后最长路径分层（Kahn 拓扑序）
	const fwd = edges.map((e, i) => ({ ...e, i })).filter((e) => !back.has(e.i));
	const deg = new Map(ids.map((id) => [id, 0]));
	for (const e of fwd) deg.set(e.to, (deg.get(e.to) ?? 0) + 1);
	const layer = new Map(ids.map((id) => [id, 0]));
	const queue = ids.filter((id) => deg.get(id) === 0);
	while (queue.length) {
		const u = queue.shift()!;
		for (const e of fwd)
			if (e.from === u) {
				layer.set(e.to, Math.max(layer.get(e.to)!, layer.get(u)! + 1));
				deg.set(e.to, deg.get(e.to)! - 1);
				if (deg.get(e.to) === 0) queue.push(e.to);
			}
	}
	const n = Math.max(0, ...layer.values()) + 1;
	const layers: string[][] = Array.from({ length: n }, () => []);
	for (const id of ids) layers[layer.get(id)!].push(id);
	// 同层的边（不会出现：分层保证前向边跨层）；指向更早层的前向边也不会出现。back 只含真正的回边。
	return { layer, layers, back };
}
