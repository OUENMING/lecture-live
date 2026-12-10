// AE path 维度（2026-12-10）：/v1/web/* 按路由模板记，id 换 :id；别的前缀照旧 "other"；老四条原样。
import { test } from "node:test";
import assert from "node:assert/strict";
import { aePath } from "./src/handler.js";

test("老四条原样；非 /v1/web/ 一律 other", () => {
  for (const p of ["/v1/transcribe", "/v1/chat/completions", "/v1/jev", "/v1/soniox/key"]) assert.equal(aePath(p), p);
  for (const p of ["/", "/v1/runner/claim", "/v1/admin/list", "/favicon.ico"]) assert.equal(aePath(p), "other");
});

test("/v1/web/*：会话 / 任务 id 换 :id，模板基数有界", () => {
  assert.equal(aePath("/v1/web/sessions"), "/v1/web/sessions");
  assert.equal(aePath("/v1/web/session/s_3f9a1c2e7b40/lines"), "/v1/web/session/:id/lines");
  assert.equal(aePath("/v1/web/session/s_3f9a1c2e7b40"), "/v1/web/session/:id");
  assert.equal(aePath("/v1/web/note/j_8a01d3f2c9e5"), "/v1/web/note/:id");
});

test("怪路径（大写 / 编码 / 超长）→ other，不让任意字符串进 AE", () => {
  assert.equal(aePath("/v1/web/Session/X"), "other");
  assert.equal(aePath("/v1/web/%2e%2e/x"), "other");
  assert.equal(aePath("/v1/web/" + "a".repeat(80)), "other");
});
