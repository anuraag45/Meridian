"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp, loadFixtures, HOSTILE, settle, jsonResponse } = require("./harness");

const CID = "export-hidden-failure";
const GOOD = {
  available: true,
  status: "changes_requested",
  summary: "Walkthrough admits the export tests were not run.",
  issues: [{ text: "Tests not run", severity: "critical", reference: "walkthrough", action: "Run them." }],
  overall_severity: "critical",
  execution_verified: false,
  source: "live_llm",
  model: "gemini-3.1-flash-lite",
};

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
  const bad = { ...GOOD, summary: HOSTILE, model: HOSTILE, issues: [{ text: HOSTILE, severity: "minor", reference: HOSTILE, action: HOSTILE }] };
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
