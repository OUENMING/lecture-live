// lib/visual/samples.ts —— 图廊用的示例规格（手写，不调模型）。每个 kind 2–3 个、跨学科。
// 内容是通用教科书例子，不含任何课堂原文；refs 是虚构句号，只为显示「依据」那一行。
// tests/ai/visual-registry.test.ts 要求这里每一份都过 checkVisual —— 示例坏了图廊会静默退文字。

export const SAMPLES: { subject: string; spec: object }[] = [
	{
		subject: '经济',
		spec: {
			v: 1, kind: 'plot', title: '供给与需求', title_en: 'Supply and demand', caption: '拖动需求截距，看均衡价格怎么变', refs: [212], next: ['供给曲线移动会怎样？', '什么情况下价格不变？'],
			x: { min: 0, max: 100, label: '数量 Q' }, y: { min: 0, max: 120, label: '价格 P' },
			params: [{ name: 'a', sym: null, label: '需求截距', min: 60, max: 120, value: 100 }],
			curves: [{ expr: 'a - x', label: '需求 D' }, { expr: '20 + 0.6x', label: '供给 S' }],
			marks: [{ type: 'point', curve: 1, at: '(a - 20)/1.6', to: null, label: '均衡' }],
			play: { var: 'a', from: 70, to: 120 }
		}
	},
	{
		subject: '数学',
		spec: {
			v: 1, kind: 'plot', title: '切线与导数', title_en: 'Tangent line', caption: '切点跟着滑块走，斜率就是 f′(a)', refs: [38], next: ['斜率为 0 的点意味着什么？'],
			x: { min: -3, max: 3, label: 'x' }, y: null,
			params: [{ name: 'a', sym: null, label: '切点', min: -2.5, max: 2.5, value: 1 }],
			curves: [{ expr: 'x^3 - 3x', label: 'f(x)' }],
			marks: [{ type: 'tangent', curve: 0, at: 'a', to: null, label: null }],
			play: { var: 'a', from: -2.5, to: 2.5 }
		}
	},
	{
		subject: '统计',
		spec: {
			v: 1, kind: 'plot', title: '正态分布下的面积', title_en: 'Area under the normal curve', caption: '−1 到 1 之间约 68%', refs: [501], next: ['±2 个标准差内是多少？'],
			x: { min: -4, max: 4, label: 'z' }, y: null, params: [],
			curves: [{ expr: 'exp(-x^2/2)/sqrt(2pi)', label: 'φ(z)' }],
			marks: [{ type: 'area', curve: 0, at: '-1', to: '1', label: null }],
			play: null
		}
	},
	{
		subject: '金融',
		spec: {
			v: 1, kind: 'formula', title: '复利终值', title_en: 'Future value', caption: '本金、利率、年数怎么影响终值', refs: [88], next: ['72 法则怎么来的？'],
			expr: 'P(1+r)^n',
			vars: [
				{ name: 'P', sym: null, label: '本金', unit: '€', min: 0, max: 10000, value: 1000 },
				{ name: 'r', sym: null, label: '年利率', unit: null, min: 0, max: 0.2, value: 0.05 },
				{ name: 'n', sym: null, label: '年数', unit: '年', min: 0, max: 50, value: 10 }
			],
			result: { label: '终值', unit: '€', digits: 2 },
			play: { var: 'n', from: 0, to: 40 }
		}
	},
	{
		subject: '物理',
		spec: {
			v: 1, kind: 'formula', title: '平抛射程', title_en: 'Projectile range', caption: '忽略空气阻力，R = v² sin2θ / g', refs: [140], next: ['为什么 45° 射得最远？'],
			expr: 'v^2 sin(2theta pi/180)/9.81',
			vars: [
				{ name: 'v', sym: null, label: '初速度', unit: 'm/s', min: 0, max: 50, value: 20 },
				{ name: 'theta', sym: 'θ', label: '仰角', unit: '°', min: 0, max: 90, value: 45 }
			],
			result: { label: '射程', unit: 'm', digits: 1 },
			play: { var: 'theta', from: 10, to: 80 }
		}
	},
	{
		subject: '法律',
		spec: {
			v: 1, kind: 'flow', title: '爱尔兰立法流程', title_en: 'How a bill becomes law', caption: '两院通过后总统签署', refs: [77, 81], next: ['参议院能否决法案吗？'], direction: 'right',
			nodes: [
				{ id: 'b', label: '提出法案', detail: '多数由政府部长在众议院提出' },
				{ id: 'd', label: '众议院五读', detail: null },
				{ id: 's', label: '参议院审议', detail: '可修改，但最多拖延 90 天' },
				{ id: 'p', label: '总统签署', detail: '可先提交最高法院审查合宪性' },
				{ id: 'l', label: '成为法律', detail: null }
			],
			edges: [
				{ from: 'b', to: 'd', label: null },
				{ from: 'd', to: 's', label: null },
				{ from: 's', to: 'd', label: '有修改' },
				{ from: 's', to: 'p', label: '通过' },
				{ from: 'p', to: 'l', label: null }
			]
		}
	},
	{
		subject: '生物',
		spec: {
			v: 1, kind: 'flow', title: '血糖的负反馈', title_en: 'Blood glucose feedback', caption: '胰岛素把血糖拉回正常', refs: [320], next: ['血糖太低时靠什么调回？'], direction: 'down',
			nodes: [
				{ id: 'up', label: '血糖升高', detail: null },
				{ id: 'b', label: 'β 细胞', detail: '胰岛里分泌胰岛素的细胞' },
				{ id: 'ins', label: '分泌胰岛素', detail: null },
				{ id: 'take', label: '肝和肌肉摄取葡萄糖', detail: '合成糖原储存' },
				{ id: 'down', label: '血糖回落', detail: null }
			],
			edges: [
				{ from: 'up', to: 'b', label: '被感知' },
				{ from: 'b', to: 'ins', label: null },
				{ from: 'ins', to: 'take', label: null },
				{ from: 'take', to: 'down', label: null },
				{ from: 'down', to: 'up', label: '抑制' }
			]
		}
	},
	{
		subject: '计算机',
		spec: {
			v: 1, kind: 'compare', title: '栈与队列', title_en: 'Stack vs queue', caption: '取出顺序决定用途', refs: [12], next: ['浏览器后退用的是哪个？'],
			columns: ['栈 Stack', '队列 Queue'],
			rows: [
				{ label: '取出顺序', cells: ['后进先出 LIFO', '先进先出 FIFO'] },
				{ label: '典型操作', cells: ['push / pop', 'enqueue / dequeue'] },
				{ label: '常见用途', cells: ['函数调用、撤销', '任务排队、广度优先搜索'] }
			]
		}
	},
	{
		subject: '历史',
		spec: {
			v: 1, kind: 'compare', title: '两次工业革命', title_en: 'First vs second industrial revolution', caption: '动力、产业、地区三方面', refs: [604, 610], next: [],
			columns: ['第一次', '第二次'],
			rows: [
				{ label: '时间', cells: ['约 1760–1840', '约 1870–1914'] },
				{ label: '动力', cells: ['蒸汽机', '电力、内燃机'] },
				{ label: '代表产业', cells: ['纺织、煤铁', '钢铁、化工、电气'] },
				{ label: '中心', cells: ['英国', '美国、德国'] }
			]
		}
	},
	{
		subject: '经济',
		spec: {
			v: 1, kind: 'steps', title: '求垄断利润最大化产量', title_en: 'Monopoly output', caption: '需求 P = 100 − 2Q，MC = 20', refs: [455, 456], next: ['垄断比竞争少产多少？'],
			steps: [
				{ title: '写出总收益', body: 'TR = P·Q = 100Q − 2Q²', calc: null },
				{ title: '求边际收益', body: 'MR = dTR/dQ = 100 − 4Q', calc: null },
				{ title: '令 MR = MC', body: '100 − 4Q = 20，所以 Q = 20', calc: { expr: '(100 - 20)/4', value: 20, unit: null } },
				{ title: '代回需求求价格', body: 'P = 100 − 2 × 20', calc: { expr: '100 - 2*20', value: 60, unit: '€' } }
			]
		}
	},
	{
		subject: '统计',
		spec: {
			v: 1, kind: 'steps', title: '算样本标准差', title_en: 'Sample standard deviation', caption: '数据 2, 4, 4, 5', refs: [530], next: ['为什么除 n − 1 不除 n？'],
			steps: [
				{ title: '求均值', body: '(2 + 4 + 4 + 5) / 4', calc: { expr: '(2+4+4+5)/4', value: 3.75, unit: null } },
				{ title: '离差平方和', body: '各数减均值再平方，加起来', calc: { expr: '(2-3.75)^2+(4-3.75)^2*2+(5-3.75)^2', value: 4.75, unit: null } },
				{ title: '除以 n − 1 再开方', body: '样本用 n − 1（贝塞尔校正）', calc: { expr: 'sqrt(4.75/3)', value: 1.258, unit: null } }
			]
		}
	},
	{
		subject: '经济',
		spec: {
			v: 1, kind: 'quiz', title: '需求增加之后', title_en: 'After demand rises', caption: '先猜再看', refs: [91], next: [],
			question: '需求曲线右移、供给不变，均衡数量怎么变？',
			options: [
				{ text: '上升', correct: true, why: '沿着供给曲线往右上走，价格和数量都升' },
				{ text: '下降', correct: false, why: '把「价格上升 → 需求量减少」当成了最终结果，混了沿曲线移动和曲线移动' },
				{ text: '不变', correct: false, why: '以为价格上涨会完全抵消需求增加' }
			]
		}
	},
	{
		subject: '物理',
		spec: {
			v: 1, kind: 'quiz', title: '自由落体', title_en: 'Free fall', caption: '忽略空气阻力', refs: [150], next: ['有空气时为什么不同？'],
			question: '真空中同一高度同时放下铁球和羽毛，哪个先落地？',
			options: [
				{ text: '铁球', correct: false, why: '亚里士多德式直觉：重的落得快。没有空气阻力时加速度都是 g' },
				{ text: '同时', correct: true, why: '加速度与质量无关，都是 g' },
				{ text: '羽毛', correct: false, why: '没有依据' }
			]
		}
	}
];
