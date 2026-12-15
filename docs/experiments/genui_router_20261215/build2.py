import json, sys
sys.path.insert(0, "/private/tmp/claude-501/s/989277198049/scratchpad/aitest/real")
from win import win
C = json.load(open("/private/tmp/claude-501/s/989277198049/scratchpad/aitest/real/cands2.json"))
def cw(j): return C[j]["course"], C[j]["lines"]
def fw(a): f, l = a.rsplit(":", 1); return f.split("_")[2].split(".")[0], win(f, l)
T, SD, EL, TB = "text", "supply_demand", "elasticity_calc", "table"
M = "2026-11-05_130534_ECON10790.md"
R = [
("n01", fw(M+":2294"), "帮我画出这个垄断厂商的需求曲线", SD, True),
("n02", fw(M+":2444"), "边际收益 90 减 Q 能画出来吗？", SD, True),
("n03", fw(M+":2694"), "需求 180 减 2P、成本 10，帮我把需求和边际成本画在一张图上", SD, True),
("n04", fw("2026-09-29_111431_ECON10770.md:1979"), "需求 120 减 2P、供给 4P，帮我画供需图", SD, True),
("n05", fw("2026-09-17_131851_ECON10790.md:824"), "2000 减 2P 这条需求怎么画？", SD, True),
("n06", fw("2026-11-03_101422_ECON10790.md:1121"), "Q=100−2P，P=15 时需求量是多少？", T, True),
("n07", cw(16), "把供给右移前后的价格和公寓数量列个表", TB, True),
("n08", cw(16), "供给右移那张图能画一下吗？", SD, True),
("n09", cw(0), "把各公司的工资和利润列成表", TB, True),
("n10", cw(1), "第二家公司的中间投入、工资、利润列个表", TB, True),
("n11", cw(2), "A 国和 B 国 30 年后的人均 GDP 列个表对比", TB, True),
("n12", cw(4), "增长率怎么算？", T, True),
("n13", cw(5), "GDP 每年增长 10%，几年翻一番？", T, True),
("n14", cw(11), "把存 100 欧、利率 10% 每年的余额列个表", TB, True),
("n15", cw(14), "美国人均 GDP 多少年翻一番？", T, True),
("n16", cw(14), "把美国人均 GDP 翻倍前后的年份和数值列出来", TB, True),
("n17", cw(17), "第一家公司的利润是多少？", T, True),
("n18", cw(18), "GDP 和 GNI 到底有什么区别？", T, False),
("n19", cw(20), "把柴油、汽油、取暖油的涨幅列个表", TB, True),
("n20", cw(20), "能源补贴一共发了多少钱？", T, True),
("n21", cw(22), "打扫一次厨房的价值和成本列个表", TB, True),
("n22", cw(33), "两人都打扫时每人的收益和成本列个表", TB, True),
("n23", cw(23), "2016 年的实际 GDP 怎么算？", T, True),
("n24", cw(23), "把 2016 年的名义 GDP 和平减指数列个表", TB, True),
("n25", cw(31), "把 1.2 亿增加值拆成工资和利润列个表", TB, True),
("n26", cw(38), "把名义增长、实际增长和平减指数列成表", TB, True),
("n27", cw(39), "平均成本和边际成本曲线能画出来吗？", SD, True),
("n28", fw(M+":2294"), "我想在 180−2P 上拖动价格看弹性怎么变", EL, True),
("n29", cw(12), "均衡价格是多少？", T, True),
("n30", cw(13), "私人物品的市场需求怎么加总？画图给我看", SD, True),
("n31", fw("2026-11-03_101422_ECON10790.md:1121"), "100−2P 在 P=15 时的弹性，我想拖着价格自己看", EL, True),
("n32", cw(20), "爱尔兰现在的通胀率是多少？", T, False),
]
items = [{"id": i, "course": c, "route": r, "grounded": g, "excerpt": ex, "q_zh": q} for i, (c, ex), q, r, g in R]
json.dump(items, open("/private/tmp/claude-501/s/989277198049/scratchpad/aitest/real/items-new.json", "w"), ensure_ascii=False, indent=1)
import collections; print(len(items), collections.Counter(i["route"] for i in items), "ungrounded", sum(not i["grounded"] for i in items))
