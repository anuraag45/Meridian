"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const mod = require(path.join(__dirname, "..", "..", "scripts", "api", "live-review.js"));
const FAKE_KEY = "test-key-not-real";
const HOST = "demo.example.test";

function mockRes() {
  return {
    statusCode: 0,
    headers: {},
    body: "",
    setHeader(k, v) {
      this.headers[k.toLowerCase()] = v;
    },
    end(b) {
      this.body = b;
    },
    json() {
      return JSON.parse(this.body);
    },
  };
}

function mockReq({ method = "POST", body, headers = {} } = {}) {
  const text = body === undefined ? "" : typeof body === "string" ? body : JSON.stringify(body);
  const h = { host: HOST, origin: "https://" + HOST, "x-forwarded-for": "1.2.3.4", ...headers };
  const chunks = [Buffer.from(text)];
  return { method, headers: h, [Symbol.asyncIterator]: async function* () { yield* chunks; } };
}

const GOOD = { plan: "Plan: add feature", task: "- [x] add", walkthrough: "Added it." };

function geminiReply(obj) {
  return { status: 200, text: async () => JSON.stringify({ candidates: [{ content: { parts: [{ text: JSON.stringify(obj) }] } }] }) };
}

function setup({ env = { GEMINI_API_KEY: FAKE_KEY }, reply, now } = {}) {
  const calls = [];
  const fetch = async (url, init) => {
    calls.push({ url, init });
    return reply ? reply() : geminiReply({ status: "approved", summary: "Looks consistent.", issues: [] });
  };
  const logs = [];
  const handler = mod.createHandler({ fetch, env, now, log: (m) => logs.push(m) });
  return { handler, calls, logs };
}

async function run(handler, reqOpts) {
  const res = mockRes();
  await handler(mockReq(reqOpts), res);
  return res;
}

test("success returns normalized live_llm review", async () => {
  const { handler, calls } = setup({
    reply: () =>
      geminiReply({
        status: "changes_requested",
        summary: "Gaps found.",
        issues: [{ text: "Missing tests", severity: "moderate", reference: "task", action: "Add tests" }],
      }),
  });
  const res = await run(handler, { body: GOOD });
  assert.equal(res.statusCode, 200);
  const j = res.json();
  assert.equal(j.available, true);
  assert.equal(j.review.status, "changes_requested");
  assert.equal(j.review.overall_severity, "moderate");
  assert.equal(j.review.execution_verified, false);
  assert.equal(j.review.source, "live_llm");
  assert.equal(j.review.model, mod.MODEL_NAME);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].init.headers["x-goog-api-key"], FAKE_KEY);
  assert.ok(!calls[0].url.includes(FAKE_KEY));
  assert.ok(calls[0].url.includes(mod.MODEL_NAME));
});

test("key never appears in any response body", async () => {
  const { handler } = setup();
  for (const opts of [{ body: GOOD }, { method: "GET" }, { body: "{" }, { body: { ...GOOD, model: "x" } }]) {
    const res = await run(handler, opts);
    assert.ok(!res.body.includes(FAKE_KEY));
  }
});

test("missing key returns available false without calling upstream", async () => {
  const { handler, calls } = setup({ env: {} });
  const res = await run(handler, { body: GOOD });
  assert.equal(res.statusCode, 200);
  assert.deepEqual(res.json(), { available: false });
  assert.equal(calls.length, 0);
  const probe = await run(handler, { method: "GET" });
  assert.deepEqual(probe.json(), { available: false });
});

test("GET probe reports availability without calling upstream", async () => {
  const { handler, calls } = setup();
  const res = await run(handler, { method: "GET" });
  assert.deepEqual(res.json(), { available: true });
  assert.equal(calls.length, 0);
});

test("wrong method gets 405", async () => {
  const { handler } = setup();
  for (const method of ["PUT", "DELETE", "PATCH"]) {
    const res = await run(handler, { method });
    assert.equal(res.statusCode, 405);
  }
});

test("upstream 429 maps to quota_exhausted", async () => {
  const { handler } = setup({ reply: () => ({ status: 429, text: async () => "rate" }) });
  const res = await run(handler, { body: GOOD });
  assert.equal(res.statusCode, 200);
  assert.deepEqual(res.json(), { available: true, quota_exhausted: true });
});

test("RESOURCE_EXHAUSTED body maps to quota_exhausted", async () => {
  const { handler } = setup({ reply: () => ({ status: 400, text: async () => '{"error":{"status":"RESOURCE_EXHAUSTED"}}' }) });
  const res = await run(handler, { body: GOOD });
  assert.equal(res.json().quota_exhausted, true);
});

test("other upstream errors return generic 502 without upstream body", async () => {
  const { handler } = setup({ reply: () => ({ status: 500, text: async () => "SECRET-UPSTREAM-DETAIL" }) });
  const res = await run(handler, { body: GOOD });
  assert.equal(res.statusCode, 502);
  assert.equal(res.json().available, true);
  assert.ok(!res.body.includes("SECRET-UPSTREAM-DETAIL"));
});

test("fetch rejection returns generic 502 and logs redacted text", async () => {
  const handler = mod.createHandler({
    fetch: async () => {
      throw new Error("boom " + FAKE_KEY);
    },
    env: { GEMINI_API_KEY: FAKE_KEY },
    log: (m) => logs.push(m),
  });
  const logs = [];
  const res = await run(handler, { body: GOOD });
  assert.equal(res.statusCode, 502);
  assert.ok(!res.body.includes(FAKE_KEY));
  assert.ok(logs.every((l) => !l.includes(FAKE_KEY)));
});

test("malformed model output returns 502", async () => {
  const { handler } = setup({ reply: () => geminiReply({ status: "rejected", summary: "x", issues: [] }) });
  const res = await run(handler, { body: GOOD });
  assert.equal(res.statusCode, 502);
});

test("oversize body returns 413", async () => {
  const { handler, calls } = setup();
  const res = await run(handler, { body: { plan: "a".repeat(mod.MAX_BODY_BYTES + 1) } });
  assert.equal(res.statusCode, 413);
  assert.equal(calls.length, 0);
  const res2 = await run(handler, { body: { plan: "a".repeat(mod.MAX_ARTIFACT_BYTES + 1) } });
  assert.equal(res2.statusCode, 413);
});

test("declared content-length over cap returns 413", async () => {
  const { handler } = setup();
  const res = await run(handler, { body: GOOD, headers: { "content-length": String(mod.MAX_BODY_BYTES + 1) } });
  assert.equal(res.statusCode, 413);
});

test("bad or missing origin is rejected", async () => {
  const { handler, calls } = setup();
  for (const headers of [{ origin: "https://evil.example.test" }, { origin: "http://" + HOST }, { origin: undefined }, { origin: "not a url" }]) {
    const res = await run(handler, { body: GOOD, headers });
    assert.equal(res.statusCode, 403);
  }
  assert.equal(calls.length, 0);
});

test("referer matching host is accepted and localhost http is allowed", async () => {
  const { handler } = setup();
  const ok = await run(handler, { body: GOOD, headers: { origin: undefined, referer: "https://" + HOST + "/page" } });
  assert.equal(ok.statusCode, 200);
  const local = await run(handler, { body: GOOD, headers: { host: "localhost:3000", origin: "http://localhost:3000" } });
  assert.equal(local.statusCode, 200);
});

test("bad JSON and non-object bodies return 400", async () => {
  const { handler } = setup();
  for (const body of ["{not json", "[]", '"str"', "null"]) {
    const res = await run(handler, { body });
    assert.equal(res.statusCode, 400);
  }
});

test("unknown fields and bad types return 400", async () => {
  const { handler } = setup();
  for (const body of [{ ...GOOD, extra: 1 }, { ...GOOD, plan: 5 }, { conversation_id: "x" }, { ...GOOD, conversation_id: 3 }]) {
    const res = await run(handler, { body });
    assert.equal(res.statusCode, 400);
  }
});

test("client cannot override model or system prompt", async () => {
  const { handler, calls } = setup();
  for (const extra of [{ model: "other" }, { systemInstruction: "x" }, { prompt: "x" }]) {
    const res = await run(handler, { body: { ...GOOD, ...extra } });
    assert.equal(res.statusCode, 400);
  }
  assert.equal(calls.length, 0);
  await run(handler, { body: GOOD });
  const sent = JSON.parse(calls[0].init.body);
  assert.equal(sent.systemInstruction.parts[0].text, mod.SYSTEM_PROMPT);
  assert.equal(sent.generationConfig.responseMimeType, "application/json");
});

test("per-IP rate limit returns 429 rate_limited", async () => {
  let t = 1_000_000;
  const { handler } = setup({ now: () => t });
  for (let i = 0; i < mod.LIMITS.perMinute; i++) {
    assert.equal((await run(handler, { body: GOOD })).statusCode, 200);
  }
  const res = await run(handler, { body: GOOD });
  assert.equal(res.statusCode, 429);
  assert.deepEqual(res.json(), { available: true, rate_limited: true });
  const other = await run(handler, { body: GOOD, headers: { "x-forwarded-for": "9.9.9.9, 1.1.1.1" } });
  assert.equal(other.statusCode, 200);
  t += 61_000;
  assert.equal((await run(handler, { body: GOOD })).statusCode, 200);
});

test("global daily cap returns 429 rate_limited", async () => {
  let t = 5_000_000;
  const { handler } = setup({ now: () => t });
  let n = 0;
  for (let i = 0; i < mod.LIMITS.perDay; i++) {
    const res = await run(handler, { body: GOOD, headers: { "x-forwarded-for": "10.0." + Math.floor(i / 250) + "." + (i % 250) } });
    assert.equal(res.statusCode, 200);
    n++;
  }
  assert.equal(n, mod.LIMITS.perDay);
  const res = await run(handler, { body: GOOD, headers: { "x-forwarded-for": "8.8.8.8" } });
  assert.equal(res.statusCode, 429);
});

test("redact removes env key and key-shaped tokens", () => {
  const shaped = "A" + "Q." + "x".repeat(24);
  const out = mod.redact("a " + FAKE_KEY + " b " + shaped, FAKE_KEY);
  assert.ok(!out.includes(FAKE_KEY));
  assert.ok(!out.includes(shaped));
});
