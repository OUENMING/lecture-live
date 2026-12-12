// lib/course/naming 的判据：stripLecture 表驱动（计划点名的七个用例钉死）+ heardCode。
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { heardCode, realCourse, stripLecture, UNNAMED_COURSE } from '../../src/lib/course/naming.ts';

test('stripLecture：表驱动（PLAN 点名的用例 + 边角）', () => {
	const cases: [string, { course: string; lecture: string | null }][] = [
		// —— 计划点名的七个 ——
		['FE L10.1', { course: 'FE', lecture: '10.1' }],
		['FE 9.2', { course: 'FE', lecture: '9.2' }],
		['IE3 9.1', { course: 'IE3', lecture: '9.1' }],
		['ECON10770 Lecture 5', { course: 'ECON10770', lecture: '5' }],
		['Week 3 Microeconomics', { course: 'Microeconomics', lecture: '3' }],
		['第3讲 金融', { course: '金融', lecture: '3' }],
		['IFRS 18', { course: 'IFRS 18', lecture: null }], // 纯整数结尾不剥——这是课名
		// —— 边角 ——
		['金融 第3讲', { course: '金融', lecture: '3' }],
		['Microeconomics Week 3', { course: 'Microeconomics', lecture: '3' }],
		['Lecture 5 Advanced Calculus', { course: 'Advanced Calculus', lecture: '5' }],
		['econ10770 lecture 5', { course: 'econ10770', lecture: '5' }], // 标记词不分大小写
		['  FE L10.1  ', { course: 'FE', lecture: '10.1' }], // 首尾空白
		['FE L10', { course: 'FE', lecture: '10' }], // L 后的整数也剥（有 L 作证）
		['第12讲 金融', { course: '金融', lecture: '12' }],
		['第3讲', { course: '', lecture: '3' }], // 整段都是讲次 → 课名为空
		['', { course: '', lecture: null }],
		['FE', { course: 'FE', lecture: null }],
		['Week 3', { course: '', lecture: '3' }],
		['Lecture 5', { course: '', lecture: '5' }],
		['IFRS18 准则', { course: 'IFRS18 准则', lecture: null }], // 数字贴着字母，不是「讲次 结尾」形态
		['FE 9.2 Part 2', { course: 'FE 9.2 Part 2', lecture: null }] // 讲次不在结尾就不剥，别猜
	];
	for (const [name, want] of cases) {
		assert.deepEqual(stripLecture(name), want, JSON.stringify(name));
	}
});

test('heardCode：课上念过的课号，ECON10770 / ECON 10770 归一成一个码', () => {
	const lines = [
		'so next term you should take ECON10770, not ECON 10769',
		'ECON10770 is the follow-up',
		'also BUSI3193 counts towards the minor'
	];
	assert.deepEqual(heardCode(lines), [
		{ code: 'ECON10770', count: 2 },
		{ code: 'BUSI3193', count: 1 }, // 平手按课号升序：B < E
		{ code: 'ECON10769', count: 1 }
	]);
});

test('heardCode：平手按课号升序；没课号给空', () => {
	assert.deepEqual(heardCode(['SOC10020 and SOC 10021 both work']), [
		{ code: 'SOC10020', count: 1 },
		{ code: 'SOC10021', count: 1 }
	]);
	assert.deepEqual(heardCode(['no codes here']), []);
});

test('heardCode：小写不认（躲开 page 10770 这类噪声），词中不算', () => {
	assert.deepEqual(heardCode(['see page 10770 for details']), []);
	assert.deepEqual(heardCode(['the XXXxECON10770 is glued']), []);
	assert.deepEqual(heardCode(['CHE002A is not digits-only']), []); // 字母后缀的码抓不到，宁可漏不可错报
});

test('realCourse：占位「未命名」和空白都归成空串，真课名只去空白', () => {
	assert.equal(realCourse(UNNAMED_COURSE), '');
	assert.equal(realCourse(`  ${UNNAMED_COURSE} `), '');
	assert.equal(realCourse(undefined), '');
	assert.equal(realCourse(null), '');
	assert.equal(realCourse(' ECON10770 '), 'ECON10770');
	assert.equal(realCourse('未命名的课'), '未命名的课');
});
