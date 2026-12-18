<script lang="ts">
	// 对比表：真 <table>（读屏按行列读）；窄屏横向滚，第一列粘住。
	import type { CompareSpec } from '../registry.ts';

	let { spec }: { spec: CompareSpec } = $props();
</script>

<div class="wrap">
	<table>
		<thead>
			<tr>
				<td></td>
				{#each spec.columns as c, i (i)}<th scope="col">{c}</th>{/each}
			</tr>
		</thead>
		<tbody>
			{#each spec.rows as r, i (i)}
				<tr>
					<th scope="row">{r.label}</th>
					{#each r.cells as c, j (j)}<td>{c}</td>{/each}
				</tr>
			{/each}
		</tbody>
	</table>
</div>

<style>
	.wrap {
		overflow-x: auto;
		min-width: 0;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: var(--fs-s);
		line-height: 1.5;
	}
	th,
	td {
		text-align: left;
		vertical-align: top;
		padding: 8px 12px 8px 0;
		border-bottom: 1px solid var(--glass-line);
	}
	thead th {
		font-weight: 600;
		color: var(--on-glass);
		min-width: 7em;
	}
	tbody th {
		font-weight: 500;
		color: var(--on-glass-2);
		white-space: nowrap;
		position: sticky;
		left: 0;
		background: var(--glass-ground);
	}
	tbody tr:last-child > * {
		border-bottom: 0;
	}
	td {
		color: var(--on-glass);
	}
</style>
