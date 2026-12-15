// json-render × DeepSeek V4.1（CommandCode 经 magpie）：课堂摘录 + 学生问题 → SpecStream → 校验。
// 臂 A：catalog.prompt() 默认提示词 + 我们的 customRules；臂 B：同上，再删掉默认里三条「编样例数据」的规则。
import { readFileSync, writeFileSync } from "node:fs";
const J = "/private/tmp/claude-501/s/989277198049/scratchpad/research/jr/node_modules/";
const { defineCatalog, createSpecStreamCompiler } = await import(J + "@json-render/core/dist/index.mjs");
const { schema } = await import(J + "@json-render/svelte/dist/schema.js");
const { z } = await import(J + "zod/index.js");
const D = "/private/tmp/claude-501/s/989277198049/scratchpad/aitest/";

const Ref = z.object({ s: z.string().describe("sentence id from the excerpt, e.g. s2"), quote: z.string().describe("exact words copied from that sentence") });
const catalog = defineCatalog(schema, {
  components: {
    Stack: { props: z.object({ gap: z.number().nullable() }), slots: ["default"], description: "Vertical layout container" },
    SupplyDemand: { props: z.object({ title: z.string(), demand: z.object({ a: z.number(), b: z.number() }).describe("Qd = a - bP"), supply: z.object({ c: z.number(), d: z.number() }).describe("Qs = c + dP"), tax: z.number().nullable(), refs: z.array(Ref) }), slots: [], description: "Linear supply/demand chart. Equilibrium and tax wedge are computed by code." },
    ShiftDiagram: { props: z.object({ title: z.string(), curve: z.enum(["supply", "demand"]), direction: z.enum(["left", "right"]), refs: z.array(Ref) }), slots: [], description: "Qualitative supply/demand diagram showing one curve shifting; no numbers" },
    ElasticityCalc: { props: z.object({ p1: z.number(), p2: z.number(), q1: z.number(), q2: z.number(), refs: z.array(Ref) }), slots: [], description: "Midpoint elasticity calculator with sliders; the elasticity itself is computed by code" },
    Normal: { props: z.object({ mean: z.number(), sd: z.number(), mark: z.number().nullable(), refs: z.array(Ref) }), slots: [], description: "Normal distribution curve; mark = a value to shade above" },
    Binomial: { props: z.object({ n: z.number(), p: z.number(), refs: z.array(Ref) }), slots: [], description: "Binomial distribution bar chart" },
    Table: { props: z.object({ columns: z.array(z.string()), rows: z.array(z.array(z.union([z.string(), z.number()]))), refs: z.array(Ref) }), slots: [], description: "Table of numbers stated in the lecture" },
    Note: { props: z.object({ text: z.string(), refs: z.array(Ref) }), slots: [], description: "Short text note; use it when the excerpt does not contain the numbers a chart would need" },
  },
  actions: {},
});
const RULES = [
  "The user message gives a lecture excerpt with sentence ids [s1], [s2], ... and a student's question (often in Chinese). Titles and Note text in Simplified Chinese.",
  "NEVER invent numbers. Every number in props must appear in the excerpt. If the excerpt does not give the numbers a component needs, use ShiftDiagram (qualitative) or a Note that says what is missing.",
  "Every data component must carry refs: the sentence ids its numbers come from, with a quote copied word for word from that sentence.",
  "Do not compute results (equilibrium, elasticity, probabilities); the components compute them.",
  "Do not use the state field; put the values directly in props.",
];
const base = catalog.prompt({ mode: "standalone", customRules: RULES });
const FAB = [/^Include realistic sample data in state\..*$/m, /^\d+\. When the user asks for a UI that displays data.*$/m, /^\d+\. Always include realistic, professional-looking sample data\..*$/m];
let patched = base;
for (const re of FAB) { if (!re.test(patched)) throw new Error("pattern not found " + re); patched = patched.replace(re, ""); }
const ARMS = { A_default: base, B_patched: patched };

const items = JSON.parse(readFileSync(D + "items.json", "utf8")).filter((x) => x.route !== "text" || x.id === "tx1");
const user = (it) => it.excerpt.map((s, i) => `[s${i + 1}] ${s}`).join("\n") + "\n\nStudent question: " + it.q_zh;

async function ask(system, it) {
  const t = Date.now();
  const r = await fetch("http://127.0.0.1:3425/v1/chat/completions", {
    method: "POST", headers: { "content-type": "application/json", "user-agent": "curl/8.7.1" },
    body: JSON.stringify({ model: "commandcode/deepseek/deepseek-v4.1-flash", max_tokens: 6000, temperature: 0,
      messages: [{ role: "system", content: system }, { role: "user", content: user(it) }] }),
  });
  const d = await r.json();
  return { ms: Date.now() - t, text: d.choices?.[0]?.message?.content ?? "", usage: d.usage, status: r.status };
}

const nums = (s) => new Set((s.match(/\d+(?:\.\d+)?/g) || []).map(Number));
function check(it, text) {
  const c = createSpecStreamCompiler();
  let spec = null, parseErr = 0;
  for (const line of text.split("\n")) {
    if (!line.trim().startsWith("{")) { if (line.trim() && !line.trim().startsWith("```")) parseErr++; continue; }
    try { spec = c.push(line + "\n").result ?? spec; } catch { parseErr++; }
  }
  spec = c.getResult ? c.getResult() : spec;
  if (!spec?.root) return { ok: false, why: "no spec", parseErr };
  const v = catalog.validate(spec);
  const els = Object.values(spec.elements || {});
  const types = els.map((e) => e.type);
  const have = nums(it.excerpt.join(" "));
  const invented = [], badRef = [];
  for (const e of els) {
    const { refs = [], gap, ...rest } = e.props || {};
    const vals = [];
    const walk = (v) => { if (v == null) return; if (typeof v === "number") vals.push(v); else if (typeof v === "string") for (const m of v.replace(/\[?s\d+\]?/g, "").match(/\d+(?:\.\d+)?/g) || []) vals.push(Number(m)); else if (typeof v === "object") Object.values(v).forEach(walk); };
    walk(rest);
    for (const n of vals) if (!have.has(Math.abs(n)) && !(typeof n === "number" && Math.abs(n) === 1 && e.type === "SupplyDemand")) invented.push(`${e.type}:${n}`);
    for (const r of refs) {
      const k = Number(String(r.s).replace(/^s/, "")) - 1;
      const sent = it.excerpt[k];
      if (!sent || !sent.toLowerCase().includes(String(r.quote).toLowerCase().trim())) badRef.push(`${r.s}:${String(r.quote).slice(0, 30)}`);
    }
  }
  const dataEls = els.filter((e) => !["Stack", "Note", "ShiftDiagram"].includes(e.type));
  return { ok: v.success, why: v.success ? "" : String(v.error?.issues?.[0]?.message ?? v.error ?? "").slice(0, 160), parseErr, types,
    invented, badRef, refless: dataEls.filter((e) => !(e.props?.refs?.length)).map((e) => e.type), usedState: !!spec.state && Object.keys(spec.state).length > 0 };
}

if (process.env.RESCORE) {
  const prev = JSON.parse(readFileSync(D + "genui-results.json", "utf8"));
  const byId = Object.fromEntries(items.map((x) => [x.id, x]));
  const re = prev.map((p) => ({ ...p, ...(p.raw ? check(byId[p.id], p.raw) : {}) }));
  writeFileSync(D + "genui-rescored.json", JSON.stringify(re, null, 1));
  process.exit(0);
}
const out = [];
const jobs = [];
for (const [arm, system] of Object.entries(ARMS)) for (const it of items) jobs.push([arm, system, it]);
await Promise.all(Array.from({ length: 4 }, async () => {
  while (jobs.length) {
    const [arm, system, it] = jobs.shift();
    let r;
    try { r = await ask(system, it); } catch (e) { r = { err: String(e) }; }
    const chk = r.text ? check(it, r.text) : { ok: false, why: r.err || `status ${r.status}` };
    out.push({ arm, id: it.id, want: it.route, grounded: it.grounded, ms: r.ms, usage: r.usage, ...chk, raw: r.text });
    console.error(arm, it.id, chk.ok, chk.types?.join("+"), chk.invented?.length, chk.badRef?.length);
  }
}));
writeFileSync(D + "genui-results.json", JSON.stringify(out, null, 1));
console.log("prompt tokens est chars", base.length, patched.length, "calls", out.length);
