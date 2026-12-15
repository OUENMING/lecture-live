// 填槽组件的渲染原型（纯 JS + SVG，不进网页版；正式版随 P3 写成 Svelte）。
// 规矩：模型给的每个数都带原话，点数字看原话；交点、弹性等一律由这里的代码算，标「算出」。不用彩色（web/DESIGN.md）：强调 = 更亮 + 字重。
const NS = "http://www.w3.org/2000/svg";
const W = 340, H = 230, L = 34, R = 14, T = 12, B = 28;
const el = (tag, attrs = {}, kids = []) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); kids.forEach((k) => e.append(k)); return e; };
const h = (tag, attrs = {}, ...kids) => { const e = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) k === "class" ? (e.className = v) : e.setAttribute(k, v); kids.flat().forEach((k) => e.append(k)); return e; };
const fmt = (x) => (Math.abs(x - Math.round(x)) < 1e-9 ? String(Math.round(x)) : x.toFixed(Math.abs(x) < 10 ? 2 : 1));
const NAME = { demand: "需求 D", supply: "供给 S", MR: "边际收益 MR", MC: "边际成本 MC" };
const STYLE = { demand: "", supply: "4 3", MR: "1 3", MC: "7 3" };

function refList() {                                   // 每张卡片一份「原话」，去重；数字不加角标（角标在公式里像指数）
  const seen = new Map(); const box = h("ul", { class: "refs" });
  const add = (n) => { if (!seen.has(n.quote)) { const li = h("li", {}, `“${n.quote}”`); seen.set(n.quote, li); box.append(li); } return seen.get(n.quote); };
  return { add, box };
}
const numBtn = (n, refs) => { const li = refs.add(n); const s = h("span", { class: "num", title: "原话：" + n.quote, tabindex: "0" }, fmt(n.v));
  const on = () => li.classList.add("hit"), off = () => li.classList.remove("hit");
  s.addEventListener("mouseenter", on); s.addEventListener("mouseleave", off); s.addEventListener("focus", on); s.addEventListener("blur", off); return s; };
// 一条直线的公式：截距 0 不写、系数 1 不写、斜率 0 只剩截距
function eqView(l, refs, label) {
  const y = l.form === "P_of_Q" ? "P" : "Q", x = l.form === "P_of_Q" ? "Q" : "P", a = l.intercept, b = l.slope;
  const parts = [label + "：", `${y} = `];
  if (a.v !== 0 || b.v === 0) parts.push(numBtn(a, refs));
  if (b.v !== 0) { if (a.v !== 0) parts.push(b.v < 0 ? " − " : " + "); else if (b.v < 0) parts.push("−");
    if (Math.abs(b.v) !== 1) parts.push(numBtn({ ...b, v: Math.abs(b.v) }, refs)); else refs.add(b); parts.push(x); }
  return h("div", {}, ...parts);
}

function axes(svg, xmax, ymax, xl = "Q", yl = "P") {
  const sx = (q) => L + (q / xmax) * (W - L - R), sy = (p) => H - B - (p / ymax) * (H - T - B);
  svg.append(el("line", { x1: L, y1: H - B, x2: W - R, y2: H - B, class: "ax" }), el("line", { x1: L, y1: T, x2: L, y2: H - B, class: "ax" }));
  svg.append(el("text", { x: W - R, y: H - 8, class: "axl", "text-anchor": "end" }, [document.createTextNode(xl)]));
  svg.append(el("text", { x: 8, y: T + 10, class: "axl" }, [document.createTextNode(yl)]));
  return { sx, sy };
}
const txt = (svg, x, y, s, cls = "lbl", anchor = "start") => svg.append(el("text", { x, y, class: cls, "text-anchor": anchor }, [document.createTextNode(s)]));

// 直线统一成 P = a + b·Q
function toPQ(l) {
  const a = l.intercept.v, b = l.slope.v;
  if (l.form === "P_of_Q") return { a, b };
  if (b === 0) return null;
  return { a: -a / b, b: 1 / b };
}
function market(comp, refs) {
  const lines = comp.lines.map((l) => ({ l, pq: toPQ(l) })).filter((x) => x.pq);
  const chips = h("div", { class: "eqs" }, comp.lines.map((l) => eqView(l, refs, NAME[l.name])));
  // 交点（代码算）
  const pts = [];
  const pair = (n1, n2, label) => { const A = lines.find((x) => x.l.name === n1), Bq = lines.find((x) => x.l.name === n2); if (!A || !Bq || A.pq.b === Bq.pq.b) return;
    const q = (Bq.pq.a - A.pq.a) / (A.pq.b - Bq.pq.b); if (q > 0) pts.push({ q, p: A.pq.a + A.pq.b * q, label, onDemand: label === "垄断" ? lines.find((x) => x.l.name === "demand") : null }); };
  pair("demand", "supply", "均衡"); pair("demand", "MC", "竞争"); pair("MR", "MC", "垄断");
  const down = lines.filter((x) => x.pq.b < 0);
  let qmax = Math.max(...down.map((x) => -x.pq.a / x.pq.b), ...pts.map((p) => p.q * 1.6), 1);
  qmax = Math.min(qmax, Math.max(...pts.map((p) => p.q * 2.2), qmax));
  const pAt = (x, q) => x.pq.a + x.pq.b * q;
  const pmax = Math.max(...lines.map((x) => Math.max(pAt(x, 0), pAt(x, qmax))), 1) * 1.08;
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart" }); const { sx, sy } = axes(svg, qmax, pmax);
  for (const x of lines) {
    let q0 = 0, q1 = qmax; const p0 = pAt(x, 0), p1 = pAt(x, qmax);
    if (p1 < 0) q1 = -x.pq.a / x.pq.b; if (p0 < 0) q0 = -x.pq.a / x.pq.b;
    svg.append(el("line", { x1: sx(q0), y1: sy(pAt(x, q0)), x2: sx(q1), y2: sy(pAt(x, q1)), class: "ln " + x.l.name, "stroke-dasharray": STYLE[x.l.name] }));
    const lq = x.pq.b < 0 ? q1 * 0.92 : q1 * 0.96; txt(svg, sx(lq), sy(pAt(x, lq)) - 6, x.l.name === "demand" ? "D" : x.l.name === "supply" ? "S" : x.l.name, "lbl", "end");
  }
  const out = [];
  for (const p of pts) {
    const pp = p.onDemand ? pAt(p.onDemand, p.q) : p.p;
    svg.append(el("line", { x1: sx(p.q), y1: sy(0), x2: sx(p.q), y2: sy(Math.max(pp, p.p)), class: "guide" }), el("line", { x1: sx(0), y1: sy(pp), x2: sx(p.q), y2: sy(pp), class: "guide" }), el("circle", { cx: sx(p.q), cy: sy(pp), r: 3.5, class: "pt" }));
    out.push(h("div", {}, `${p.label}：Q = ${fmt(p.q)}，P = ${fmt(pp)}`, h("span", { class: "calc" }, "算出")));
  }
  return [svg, chips, out.length ? h("div", { class: "eqs" }, out) : ""];
}
// 原话一句：引文那段加粗，太长就以引文为中心截一段
function srcLine(src, quote) {
  const i = src.toLowerCase().indexOf(quote.toLowerCase().replace(/\s+/g, " ").trim());
  if (i < 0) return h("span", {}, `“${src}”`);
  const j = i + quote.length, whole = src.length <= 150, a = whole ? 0 : Math.max(0, i - 60), z = whole ? src.length : Math.min(src.length, j + 40);
  return h("span", {}, "“", a > 0 ? "…" : "", src.slice(a, i), h("b", {}, src.slice(i, j)), src.slice(j, z), z < src.length ? "…" : "", "”");
}
// 表格：每行下面紧跟这一行数字出自的原话（整句，引文加粗）。数对、标签错时，学生一眼能对上
function table(comp, refs) {
  const cols = comp.columns || [], n = Math.max(cols.length, ...comp.rows.map((r) => r.length));
  const t = h("table", { class: "tb" }, h("thead", {}, h("tr", {}, cols.map((c) => h("th", {}, c)))));
  const tb = h("tbody");
  for (const row of comp.rows) {
    tb.append(h("tr", { class: "row" }, row.map((c) => h("td", {}, c && typeof c === "object" ? numBtn(c, refs) : (c ?? "—") || "—"))));
    const ev = new Map();
    for (const c of row) if (c && typeof c === "object" && c.src) { const k = c.src; if (!ev.has(k)) ev.set(k, []); ev.get(k).push(c); }
    if (ev.size) tb.append(h("tr", { class: "ev" }, h("td", { colspan: String(n) }, [...ev.entries()].map(([src, cs]) =>
      h("div", {}, h("span", { class: "evn" }, cs.map((c) => fmt(c.v)).join("、")), srcLine(src, cs.length === 1 ? cs[0].quote : cs.map((c) => c.quote).sort((x, y) => y.length - x.length)[0]))))));
  }
  t.append(tb); return [t];
}
function elasticityLine(comp, refs) {                   // 学生拖价格；Q、弹性由代码算：ε = dQ/dP · P/Q
  const l = comp.line, pq = toPQ({ ...l, name: "demand" }); const choke = pq.a, qmax = -pq.a / pq.b, dQdP = 1 / pq.b;
  const wrap = h("div"); const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart" }); const { sx, sy } = axes(svg, qmax * 1.05, choke * 1.08);
  svg.append(el("line", { x1: sx(0), y1: sy(choke), x2: sx(qmax), y2: sy(0), class: "ln demand" }));
  const mid = { q: qmax / 2, p: choke / 2 }; svg.append(el("circle", { cx: sx(mid.q), cy: sy(mid.p), r: 2.5, class: "mid" })); txt(svg, sx(mid.q) + 6, sy(mid.p) - 6, "|ε| = 1", "lbl dim");
  const dot = el("circle", { r: 4.5, class: "pt" }), gx = el("line", { class: "guide" }), gy = el("line", { class: "guide" }); svg.append(gx, gy, dot);
  const read = h("div", { class: "read" }); const slider = h("input", { type: "range", min: "0.5", max: String(choke - 0.5), step: "0.5" });
  slider.value = String(comp.p0 ? comp.p0.v : Math.round(choke * 0.3));
  const upd = () => { const p = +slider.value, q = (p - pq.a) / pq.b, e = dQdP * p / q;
    dot.setAttribute("cx", sx(q)); dot.setAttribute("cy", sy(p)); Object.entries({ x1: sx(q), y1: sy(0), x2: sx(q), y2: sy(p) }).forEach(([k, v]) => gx.setAttribute(k, v)); Object.entries({ x1: sx(0), y1: sy(p), x2: sx(q), y2: sy(p) }).forEach(([k, v]) => gy.setAttribute(k, v));
    read.replaceChildren(h("b", {}, `P = ${fmt(p)}`), `　Q = ${fmt(q)}　`, h("b", {}, `ε = ${fmt(e)}`), h("span", { class: "calc" }, "算出"), h("div", { class: "dim" }, Math.abs(e) > 1 ? "富有弹性：涨价 1%，需求量降得多于 1%" : Math.abs(e) < 1 ? "缺乏弹性：涨价 1%，需求量降得少于 1%" : "单位弹性")); };
  slider.addEventListener("input", upd); upd();
  const eq = h("div", { class: "eqs" }, eqView(l, refs, "需求"),
    comp.p0 ? h("div", {}, "起点价格：", numBtn(comp.p0, refs)) : h("div", { class: "dim" }, "原话没给起点价格，拖动看看"));
  wrap.append(svg, h("label", { class: "sl" }, "拖动价格 ", slider), read, eq); return [wrap];
}
function twoPoints(c, refs) {
  const e = ((c.q2.v - c.q1.v) / ((c.q1.v + c.q2.v) / 2)) / ((c.p2.v - c.p1.v) / ((c.p1.v + c.p2.v) / 2));
  return [h("div", { class: "eqs" }, h("div", {}, "P：", numBtn(c.p1, refs), " → ", numBtn(c.p2, refs), "　Q：", numBtn(c.q1, refs), " → ", numBtn(c.q2, refs)), h("div", {}, h("b", {}, `中点弧弹性 ε = ${fmt(e)}`), h("span", { class: "calc" }, "算出")))];
}
// 定性示意图：没有数，形状由代码画
function schematic(kind) {
  const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart" }); const { sx, sy } = axes(svg, 10, 10);
  const line = (q0, p0, q1, p1, cls, lab, dash = "") => { svg.append(el("line", { x1: sx(q0), y1: sy(p0), x2: sx(q1), y2: sy(p1), class: "ln " + cls, "stroke-dasharray": dash })); if (lab) txt(svg, sx(q1) + 3, sy(p1) + 4, lab); };
  const dot = (q, p, lab) => { svg.append(el("circle", { cx: sx(q), cy: sy(p), r: 3.5, class: "pt" })); if (lab) txt(svg, sx(q) + 6, sy(p) - 6, lab); };
  const guide = (q, p) => svg.append(el("line", { x1: sx(q), y1: sy(0), x2: sx(q), y2: sy(p), class: "guide" }), el("line", { x1: sx(0), y1: sy(p), x2: sx(q), y2: sy(p), class: "guide" }));
  const arrow = (q0, p0, q1, p1) => svg.append(el("line", { x1: sx(q0), y1: sy(p0), x2: sx(q1), y2: sy(p1), class: "arr", "marker-end": "url(#ah)" }));
  svg.append(el("defs", {}, [el("marker", { id: "ah", viewBox: "0 0 8 8", refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: "auto" }, [el("path", { d: "M0,0 L8,4 L0,8 z", class: "ahd" })])]));
  const X = (a, b) => { const m1 = (a[3] - a[1]) / (a[2] - a[0]), m2 = (b[3] - b[1]) / (b[2] - b[0]); const q = (b[1] - a[1] + m1 * a[0] - m2 * b[0]) / (m1 - m2); return [q, a[1] + m1 * (q - a[0])]; };
  const seg = (q0, p0, q1, p1, cls, lab, dash) => { line(q0, p0, q1, p1, cls, lab, dash); return [q0, p0, q1, p1]; };
  const poly = (pts, cls) => svg.append(el("polygon", { points: pts.map(([q, p]) => `${sx(q)},${sy(p)}`).join(" "), class: cls }));
  switch (kind) {
    case "supply_shift_right": case "supply_shift_left": { const r = kind.endsWith("right"); const D = seg(1, 9, 9, 1, "demand", "D");
      const S1 = seg(1, 1.5, 8, 8.5, "supply", r ? "S₁" : "S₂", "4 3"), S2 = seg(3, 1.5, 9.5, 8, "supply", r ? "S₂" : "S₁");
      const e1 = X(D, S1), e2 = X(D, S2); dot(...e1, r ? "E₁" : "E₂"); dot(...e2, r ? "E₂" : "E₁"); arrow(r ? 5 : 7, 7.2, r ? 6.6 : 5.4, 7.2); break; }
    case "demand_shift_right": case "demand_shift_left": { const r = kind.endsWith("right"); const S = seg(1, 1, 9, 9, "supply", "S", "4 3");
      const D1 = seg(0.5, 8, 7.5, 1, "demand", r ? "D₁" : "D₂"), D2 = seg(2.5, 9.5, 9.5, 2.5, "demand", r ? "D₂" : "D₁");
      dot(...X(S, D1), r ? "E₁" : "E₂"); dot(...X(S, D2), r ? "E₂" : "E₁"); arrow(r ? 3.4 : 5.4, 6.2, r ? 5 : 3.8, 6.2); break; }
    case "monopoly_mr_mc": { const D = seg(0, 9, 9, 0, "demand", "D"), MR = seg(0, 9, 4.5, 0, "MR", "MR", "1 3"), MC = seg(0.5, 1.5, 9, 6.5, "MC", "MC", "7 3");
      const [q, mr] = X(MR, MC), pm = 9 - q; dot(q, mr, ""); guide(q, pm); dot(q, pm, "Pm"); txt(svg, sx(q), H - 12, "Qm", "lbl", "middle"); txt(svg, sx(q) + 6, sy(mr) + 14, "MR = MC", "lbl dim"); break; }
    case "horizontal_sum": line(0, 8, 3, 0, "supply", "", "4 3"); line(0, 6, 3.5, 0, "supply", "", "4 3"); txt(svg, sx(2.4), sy(0.5), "d₁", "lbl", "end"); txt(svg, sx(3.6), sy(0.9), "d₂");
      svg.append(el("polyline", { points: [[0, 8], [0.75, 6], [6.5, 0]].map(([q, p]) => `${sx(q)},${sy(p)}`).join(" "), class: "ln demand", fill: "none" })); txt(svg, sx(6.5) + 3, sy(0.4), "D = d₁ + d₂"); txt(svg, sx(4), sy(7), "同一价格下，数量相加 →", "lbl dim"); break;
    case "vertical_sum": line(0, 3, 8, 0, "supply", "MB₁", "4 3"); line(0, 4, 8, 0, "supply", "MB₂", "4 3"); line(0, 7, 8, 0, "demand", "ΣMB"); line(0, 4.2, 9.5, 4.2, "MC", "MC", "7 3"); txt(svg, sx(1.2), sy(8.6), "同一数量下，边际收益相加 ↑", "lbl dim"); break;
    case "tax_wedge": { const D = seg(1, 9, 9, 1, "demand", "D"), S = seg(1, 1, 9, 9, "supply", "S", "4 3"), St = seg(1, 3, 8, 10, "supply", "S + 税");
      const [q, pb] = X(D, St), ps = q; guide(q, pb); dot(q, pb, "买方付"); dot(q, ps, "卖方得"); arrow(q - 0.35, ps + 0.15, q - 0.35, pb - 0.15); break; }
    case "externality_gap": { const D = seg(1, 9, 9, 1, "demand", "D"), P = seg(1, 1, 9, 7, "supply", "私人 MC", "4 3"), Sx = seg(1, 3, 8, 9, "MC", "社会 MC");
      dot(...X(D, P), "市场"); dot(...X(D, Sx), "最优"); break; }
    case "surplus_areas": { const D = [0, 9, 9, 0], S = [0, 1, 8.5, 7.8]; const [q, p] = X(D, S);
      poly([[0, 9], [q, p], [0, p]], "fill1"); poly([[0, 1], [q, p], [0, p]], "fill2"); line(...D, "demand", "D"); line(...S, "supply", "S", "4 3"); guide(q, p); dot(q, p, "E");
      txt(svg, sx(0.5), sy((9 + p) / 2 - 0.4), "消费者剩余"); txt(svg, sx(0.5), sy((1 + p) / 2 - 0.2), "生产者剩余"); break; }
  }
  return [svg, h("div", { class: "dim small" }, "示意图：只画形状，没有课上的数")];
}
export function card(item) {
  const refs = refList(); const c = h("article", { class: "card" });
  c.append(h("div", { class: "q" }, item.q), h("div", { class: "meta" }, item.tag));
  const comp = item.comp; let body;
  if (!comp) body = [h("div", { class: "fallback" }, "这题改用文字回答")];
  else if (comp.kind === "schematic") body = schematic(comp.diagram);
  else if (comp.lines) body = market(comp, refs);
  else if (comp.rows) body = table(comp, refs);
  else if (comp.kind === "elasticity_line") body = elasticityLine(comp, refs);
  else body = twoPoints(comp, refs);
  c.append(...body.filter(Boolean));
  if (item.dropped) c.append(h("div", { class: "dim small" }, item.dropped));
  if (item.note) c.append(h("p", { class: "note" }, item.note));
  if (refs.box.childNodes.length && !(comp && comp.rows)) c.append(h("div", { class: "rh" }, "原话"), refs.box);
  return c;
}
