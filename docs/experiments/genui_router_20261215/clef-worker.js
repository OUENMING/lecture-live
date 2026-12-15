export default {
  async fetch(req, env) {
    const { model, body } = await req.json();
    const t = Date.now();
    try {
      const out = await env.AI.run(model, body);
      return Response.json({ ok: true, ms: Date.now() - t, out });
    } catch (e) {
      return Response.json({ ok: false, ms: Date.now() - t, err: String(e?.message ?? e) }, { status: 500 });
    }
  }
};
