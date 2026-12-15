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
    Stack: { props: z.object({ gap: z.number().nullable().optional() }), slots: ["default"], description: "Vertical layout container" },
    MarketChart: { props: z.object({ title: z.string(), lines: z.array(z.object({ name: z.enum(["demand", "supply", "MR", "MC"]), form: z.enum(["P_of_Q", "Q_of_P"]).describe("P_of_Q: P = intercept + slope*Q; Q_of_P: Q = intercept + slope*P"), intercept: z.number(), slope: z.number() })), tax: z.number().nullable().optional(), shade: z.array(z.enum(["consumer_surplus", "producer_surplus", "deadweight_loss"])).optional(), refs: z.array(Ref) }), slots: [], description: "Market chart with linear demand / supply / marginal revenue / marginal cost lines (a constant MC is slope 0). Intersections, surplus areas and tax wedges are computed by code." },
    ShiftDiagram: { props: z.object({ title: z.string(), curve: z.enum(["supply", "demand"]), direction: z.enum(["left", "right"]), refs: z.array(Ref) }), slots: [], description: "Qualitative supply/demand diagram showing one curve shifting; no numbers" },
    ElasticityCalc: { props: z.object({ p1: z.number(), p2: z.number(), q1: z.number(), q2: z.number(), refs: z.array(Ref) }), slots: [], description: "Midpoint elasticity calculator with sliders; the elasticity itself is computed by code" },
    Normal: { props: z.object({ mean: z.number(), sd: z.number(), mark: z.number().nullable().optional(), refs: z.array(Ref) }), slots: [], description: "Normal distribution curve; mark = a value to shade above" },
    Binomial: { props: z.object({ n: z.number(), p: z.number(), refs: z.array(Ref) }), slots: [], description: "Binomial distribution bar chart" },
    Table: { props: z.object({ columns: z.array(z.string()), rows: z.array(z.array(z.union([z.string(), z.number()]))), refs: z.array(Ref) }), slots: [], description: "Table of numbers stated in the lecture" },
    Note: { props: z.object({ text: z.string(), refs: z.array(Ref) }), slots: [], description: "Short text note; use it when the excerpt does not contain the numbers a chart would need" },
  },
  actions: {},
});
const RULES = [
  "The user message gives a lecture excerpt with sentence ids [s1], [s2], ... and a student's question (often in Chinese). Titles and Note text in Simplified Chinese.",
  "NEVER invent numbers. Every number in props must appear in the excerpt (a slope of 0 or 1, or a sign, may be implied by the wording). If the excerpt does not give the numbers a component needs, use ShiftDiagram (qualitative) or a Note that says what is missing.",
  "Every data component must carry refs: the sentence ids its numbers come from, with a quote copied word for word from that sentence.",
  "Do not compute results (equilibrium, elasticity, probabilities); the components compute them.",
  "Do not use the state field; put the values directly in props.",
];
const base = catalog.prompt({ mode: "standalone", customRules: RULES });
const FAB = [/^Include realistic sample data in state\..*$/m, /^\d+\. When the user asks for a UI that displays data.*$/m, /^\d+\. Always include realistic, professional-looking sample data\..*$/m];
let patched = base;
for (const re of FAB) { if (!re.test(patched)) throw new Error("pattern not found " + re); patched = patched.replace(re, ""); }
const ARMS = process.env.ARM === "B" ? { B_patched: patched } : { A_default: base, B_patched: patched };

const items = JSON.parse(readFileSync(process.env.ITEMS || D + "items.json", "utf8")).filter((x) => x.route !== "text" || ["tx1", "r09", "r14", "r24"].includes(x.id));
const user = (it) => it.excerpt.map((s, i) => `[s${i + 1}] ${s}`).join("\n") + "\n\nStudent question: " + it.q_zh;

const CC_TOK = readFileSync(process.env.HOME + "/.classlive/jev-token", "utf8").trim().split(/\s+/)[0];
async function ask(system, it) {
  const t = Date.now();
  const r = await fetch("https://api.commandcode.ai/provider/v1/chat/completions", {
    method: "POST", headers: { "content-type": "application/json", "user-agent": "ClassLive/0.0 (+https://github.com/OUENMING/lecture-live)", authorization: "Bearer " + CC_TOK },
    body: JSON.stringify({ model: "deepseek/deepseek-v4.1-flash", max_tokens: 6000, temperature: 0, stream: true,
      stream_options: { include_usage: true }, reasoning_effort: "off",
      messages: [{ role: "system", content: system }, { role: "user", content: user(it) }] }),
  });
  let text = "", usage = null, firstThink = null, firstText = null, firstEl = null, firstData = null, buf = "";
  const dec = new TextDecoder();
  for await (const chunk of r.body) {
    buf += dec.decode(chunk, { stream: true });
    let i;
    while ((i = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
      if (!line.startsWith("data:")) continue;
      const p = line.slice(5).trim(); if (p === "[DONE]") continue;
      let d; try { d = JSON.parse(p); } catch { continue; }
      if (d.usage) usage = d.usage;
      const delta = d.choices?.[0]?.delta || {};
      if ((delta.reasoning_content || delta.reasoning) && firstThink == null) firstThink = Date.now() - t;
      if (delta.content) {
        if (firstText == null) firstText = Date.now() - t;
        text += delta.content;
        if (firstEl == null && /"path":"\/elements\/[^"]+","value":\{"type":"(?!Stack)/.test(text)) firstEl = Date.now() - t;
        if (firstData == null && /"type":"(MarketChart|Table|ElasticityCalc|ShiftDiagram|Normal|Binomial)"/.test(text)) firstData = Date.now() - t;
      }
    }
  }
  return { ms: Date.now() - t, text, usage, status: r.status, firstThink, firstText, firstEl, firstData };
}

const WORDS = { one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12, fifteen: 15, twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90, hundred: 100, thousand: 1000, "sixty-eight": 68, "seventy-four": 74, "forty-five": 45, "sixty-first": 61 };
const nums = (s) => { const out = new Set((s.replace(/,(?=\d{3})/g, "").match(/\d+(?:\.\d+)?/g) || []).map(Number)); for (const [w, n] of Object.entries(WORDS)) if (new RegExp("\\b" + w + "\\b", "i").test(s)) out.add(n); out.add(0); out.add(1); return out; };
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
    for (const n of vals) if (!have.has(Math.abs(n)) && true) invented.push(`${e.type}:${n}`);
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
  writeFileSync(D + "genui-rescored-opt.json", JSON.stringify(re, null, 1));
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
    out.push({ arm, id: it.id, want: it.route, grounded: it.grounded, ms: r.ms, usage: r.usage, firstThink: r.firstThink, firstText: r.firstText, firstEl: r.firstEl, firstData: r.firstData, ...chk, raw: r.text });
    console.error(arm, it.id, chk.ok, chk.types?.join("+"), chk.invented?.length, chk.badRef?.length);
  }
}));
writeFileSync(D + (process.env.OUT || "genui-results.json"), JSON.stringify(out, null, 1));
console.log("prompt tokens est chars", base.length, patched.length, "calls", out.length);
