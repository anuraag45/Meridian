"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { loadApp, loadFixtures, HOSTILE, settle, jsonResponse } = require("./harness");

const CID = "export-hidden-failure";
const REVIEW = {
  status: "changes_requested",
  summary: "Walkthrough admits the export tests were not run.",
  issues: [{ text: "Tests not run", severity: "critical", reference: "walkthrough", action: "Run them." }],
  overall_severity: "critical",
  execution_verified: false,
  source: "live_llm",
  model: "gemini-3.1-flash-lite",
};
// Real success shape returned by scripts/api/live-review.js.
const GOOD = { available: true, review: REVIEW };

function live(post, { probe = jsonResponse({ available: true }) } = {}) {
  return (url, opts = {}) => {
    if (url !== "/api/live-review") return undefined;
    return (opts.method || "GET") === "POST" ? post(opts) : probe;
  };
}

async function openWorkspace(overrides, fixtures) {
  const app = await loadApp({ overrides, fixtures });
  await app.nav("workspace");
  await settle();
  return app;
}

const btn = (app) => app.$("#live-review-btn");
const status = (app) => app.$("#live-review .live-status");

test("sends demo artifacts above the previous character limit in full", async () => {
  const fixtures = loadFixtures();
  const text = "é".repeat(2500) + " end";
  fixtures.reviews[CID].artifacts["walkthrough.md"].content = text;
  const app = await openWorkspace(live(() => jsonResponse(GOOD)), fixtures);
  btn(app).click();
  await settle();
  const post = app.calls.find((call) => call.opts.method === "POST");
  assert.equal(JSON.parse(post.opts.body).walkthrough, text);
});

test("pasted text excludes demo artifacts and oversized UTF-8 is rejected", async () => {
  const app = await openWorkspace(live(() => jsonResponse(GOOD)));
  const input = app.$("textarea[name=plan]");
  const submit = app.$(".live-paste button");
  input.value = "🦊".repeat(1537);
  submit.click();
  assert.match(status(app).textContent, /implementation_plan.md exceeds 6 KiB/);
  assert.equal(app.calls.filter((call) => call.opts.method === "POST").length, 0);
  input.value = "Pasted plan";
  submit.click();
  await settle();
  const post = app.calls.find((call) => call.opts.method === "POST");
  assert.deepEqual(JSON.parse(post.opts.body), { plan: "Pasted plan", task: "", walkthrough: "" });
  assert.match(status(app).textContent, /pasted artifacts complete/);
});

test("button is present and enabled in static demo when the endpoint is available", async () => {
  const app = await openWorkspace(live(() => jsonResponse(GOOD)));
  assert.equal(btn(app).textContent, "Run live Gemini review");
  assert.equal(btn(app).disabled, false);
  assert.equal(status(app).getAttribute("aria-live"), "polite");
});

test("no button and no probe in non-static modes", async () => {
  const fx = loadFixtures();
  fx.overview.mode = "demo";
  const app = await openWorkspace(live(() => jsonResponse(GOOD)), fx);
  assert.equal(btn(app), null);
  assert.equal(app.calls.filter((c) => c.url === "/api/live-review").length, 0);
});

test("success renders labelled live output with execution_verified false", async () => {
  const app = await openWorkspace(live((opts) => {
    const body = JSON.parse(opts.body);
    assert.deepEqual(Object.keys(body).sort(), ["conversation_id", "plan", "task", "walkthrough"]);
    assert.equal(body.conversation_id, CID);
    assert.ok(body.walkthrough.length > 0);
    return jsonResponse(GOOD);
  }));
  btn(app).click();
  await settle();
  const text = app.$("#live-review").textContent;
  assert.match(text, /LIVE LLM OUTPUT \(Gemini, not verified\)/);
  assert.match(text, /execution_verified: false/);
  assert.match(text, /Walkthrough admits/);
  assert.match(text, /Tests not run/);
  // precomputed verdict stays visible
  assert.ok(app.$(".verdict-banner"));
});

test("hostile endpoint strings render as text only", async () => {
  const bad = { available: true, review: { ...REVIEW, summary: HOSTILE, model: HOSTILE, issues: [{ text: HOSTILE, severity: "minor", reference: HOSTILE, action: HOSTILE }] } };
  const app = await openWorkspace(live(() => jsonResponse(bad)));
  btn(app).click();
  await settle();
  assert.equal(app.$$("#content img, #content script, #content [onerror]").length, 0);
  assert.ok(app.$("#live-review").textContent.includes(HOSTILE));
});

test("loading state sets aria-busy and disables the button", async () => {
  let release;
  const gate = new Promise((r) => { release = r; });
  const app = await openWorkspace(live(async () => { await gate; return jsonResponse(GOOD); }));
  btn(app).click();
  await settle();
  assert.equal(btn(app).getAttribute("aria-busy"), "true");
  assert.equal(btn(app).disabled, true);
  assert.match(status(app).textContent, /Contacting Gemini/);
  await app.nav("overview");
  await app.nav("workspace");
  release();
  await settle();
  assert.equal(btn(app).getAttribute("aria-busy"), "false");
});

test("quota and rate limit responses show the fallback message and keep the precomputed result", async () => {
  for (const flag of ["quota_exhausted", "rate_limited"]) {
    const app = await openWorkspace(live(() => jsonResponse({ available: true, [flag]: true })));
    btn(app).click();
    await settle();
    assert.equal(status(app).textContent, "Live review quota reached, showing precomputed result");
    assert.ok(app.$(".verdict-banner"));
    assert.equal(app.$(".live-result"), null);
  }
});

test("server error and rejected fetch show a generic error", async () => {
  let app = await openWorkspace(live(() => jsonResponse({ available: true, error: "secret upstream detail" }, 502)));
  btn(app).click();
  await settle();
  assert.match(status(app).textContent, /Live review failed/);
  assert.doesNotMatch(app.$("#live-review").textContent, /secret upstream detail/);
  app = await openWorkspace(live(() => Promise.reject(new Error("network down"))));
  btn(app).click();
  await settle();
  assert.match(status(app).textContent, /Live review failed/);
  assert.ok(app.$(".verdict-banner"));
});

test("unavailable probe (404, rejection, available:false) disables the button with an explanation", async () => {
  const probes = [() => jsonResponse({ error: "nf" }, 404), () => jsonResponse({ available: false }), () => { throw new Error("x"); }];
  for (const probeFn of probes) {
    const overrides = (url, opts = {}) => {
      if (url !== "/api/live-review") return undefined;
      return (opts.method || "GET") === "POST" ? jsonResponse(GOOD) : probeFn();
    };
    const app = await openWorkspace(overrides);
    assert.equal(btn(app).disabled, true);
    assert.match(status(app).textContent, /not available on this host/);
    assert.ok(app.$(".verdict-banner"));
  }
});

test("POST returning available:false reports not configured", async () => {
  const app = await openWorkspace(live(() => jsonResponse({ available: false })));
  btn(app).click();
  await settle();
  assert.match(status(app).textContent, /not configured/);
});

test("button is a real button that activates from the keyboard", async () => {
  const app = await openWorkspace(live(() => jsonResponse(GOOD)));
  assert.equal(btn(app).tagName, "BUTTON");
  assert.equal(btn(app).type, "button");
  btn(app).focus();
  assert.equal(app.document.activeElement, btn(app));
  // Browsers turn Enter/Space on a focused button into a click; jsdom does the same via click().
  btn(app).click();
  await settle();
  assert.match(app.$("#live-review").textContent, /LIVE LLM OUTPUT/);
});

test("flat legacy shape (no review wrapper) is rejected as an error", async () => {
  const app = await openWorkspace(live(() => jsonResponse(REVIEW)));
  btn(app).click();
  await settle();
  assert.match(status(app).textContent, /Live review failed/);
  assert.equal(app.$(".live-result"), null);
});

// Client/server contract: the real serverless handler (upstream Gemini mocked) behind the UI's fetch.
function realHandlerRoute(upstreamVerdict) {
  const { createHandler } = require(path.join(__dirname, "..", "..", "scripts", "api", "live-review.js"));
  const handler = createHandler({
    env: { GEMINI_API_KEY: "test-key-not-real" },
    log: () => {},
    fetch: async () => ({
      status: 200,
      text: async () => JSON.stringify({ candidates: [{ content: { parts: [{ text: JSON.stringify(upstreamVerdict) }] } }] }),
    }),
  });
  return (url, opts = {}) => {
    if (url !== "/api/live-review") return undefined;
    const method = opts.method || "GET";
    const text = opts.body || "";
    const req = {
      method,
      headers: { host: "demo.example.test", origin: "https://demo.example.test", "x-forwarded-for": "9.9.9.9" },
      [Symbol.asyncIterator]: async function* () { if (text) yield Buffer.from(text); },
    };
    return new Promise((resolve, reject) => {
      const res = {
        statusCode: 200,
        headers: {},
        setHeader(k, v) { this.headers[k.toLowerCase()] = v; },
        end(b) { resolve({ ok: this.statusCode >= 200 && this.statusCode < 300, status: this.statusCode, json: async () => JSON.parse(b) }); },
      };
      handler(req, res).catch(reject);
    });
  };
}

test("contract: real createHandler output renders as a successful live review", async () => {
  const app = await openWorkspace(realHandlerRoute({
    status: "changes_requested",
    summary: "Contract summary from handler.",
    issues: [{ text: "Contract issue text", severity: "moderate", reference: "walkthrough", action: "Fix it." }],
  }));
  assert.equal(btn(app).disabled, false);
  btn(app).click();
  await settle(20);
  assert.doesNotMatch(status(app).textContent, /failed/);
  assert.equal(status(app).textContent, "Live review complete.");
  const text = app.$("#live-review").textContent;
  assert.match(text, /Contract summary from handler/);
  assert.match(text, /Contract issue text/);
  assert.match(text, /execution_verified: false/);
});
