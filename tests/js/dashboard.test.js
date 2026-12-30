"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadApp, loadFixtures, HOSTILE, settle, jsonResponse } = require("./harness");

const CID = "export-hidden-failure";

test("overview renders one row per conversation from the API", async () => {
  const app = await loadApp();
  assert.equal(app.$("#view-title").textContent, "Overview");
  assert.equal(app.$$("#content tbody tr.clickable").length, app.fx.overview.conversations.length);
  assert.match(app.content().textContent, /export-hidden-failure/);
  assert.match(app.content().textContent, /execution_verified=false/);
  assert.equal(app.$$("#conv-select option").length, app.fx.overview.conversations.length);
  assert.equal(app.$("#mode-badge").textContent, "Static precomputed demo");
});

test("hostile strings from every API surface render as text, never as elements", async () => {
  const fx = loadFixtures();
  const ov = fx.overview;
  ov.conversations[0].title = HOSTILE;
  ov.conversations[0].demo_tagline = HOSTILE;
  ov.outstanding_critical.push({ conversation_id: HOSTILE, reference: "task.md:1", text: HOSTILE });
  const r = fx.reviews[CID];
  r.summary = HOSTILE;
  r.contradictions = [HOSTILE];
  r.issues[0].text = HOSTILE;
  r.issues[0].action = HOSTILE;
  r.requirements[0].text = HOSTILE;
  r.requirements[0].explanation = HOSTILE;
  r.evidence[0].command = HOSTILE;
  r.evidence[0].excerpt = HOSTILE;
  r.artifacts["walkthrough.md"] = { present: true, content: `${HOSTILE}\n<script>alert(2)</script>` };
  fx.settings.model = HOSTILE;
  fx.histories[CID].note = HOSTILE;

  const app = await loadApp({ fixtures: fx });
  for (const view of ["overview", "workspace", "traceability", "evidence", "history", "settings"]) {
    await app.nav(view);
    assert.equal(app.$$("#content img, #content script, #content [onerror]").length, 0, `injected element in ${view}`);
    assert.ok(app.content().textContent.includes(HOSTILE), `hostile text not shown literally in ${view}`);
  }
  await app.nav("workspace");
  assert.equal(app.$$("#content img, #content script").length, 0);
  // Artifact tab: the literal script text is displayed on a code line.
  app.$$(".tab-btn").find((b) => b.textContent === "walkthrough.md").click();
  assert.ok(app.content().textContent.includes("<script>alert(2)</script>"));
  assert.equal(app.$$("#content script").length, 0);
  assert.deepEqual(app.alerts, []);
});

test("navigation buttons switch views and mark the current one", async () => {
  const app = await loadApp();
  await app.nav("traceability");
  assert.equal(app.$("#view-title").textContent, "Traceability Matrix");
  assert.equal(app.$$(".nav-item[aria-current=page]").length, 1);
  assert.equal(app.$(".nav-item[aria-current=page]").dataset.view, "traceability");
  await app.nav("lab");
  assert.equal(app.$("#view-title").textContent, "Evaluation Lab");
  assert.ok(app.$$("#content table").length > 0);
});

test("number keys switch views, but not with Ctrl/Meta/Alt or while typing in a field", async () => {
  const app = await loadApp();
  await app.key("3");
  assert.equal(app.$("#view-title").textContent, "Traceability Matrix");
  await app.key("2", { ctrlKey: true });
  await app.key("2", { metaKey: true });
  await app.key("2", { altKey: true });
  assert.equal(app.$("#view-title").textContent, "Traceability Matrix");
  app.$("#conv-select").focus();
  await app.key("2");
  assert.equal(app.$("#view-title").textContent, "Traceability Matrix");
  app.$("#conv-select").blur();
  await app.key("2");
  assert.equal(app.$("#view-title").textContent, "Review Workspace");
});

test("theme toggles via button and T key and persists", async () => {
  const app = await loadApp();
  const root = app.document.documentElement;
  assert.equal(root.getAttribute("data-theme"), "dark");
  app.$("#theme-toggle").click();
  assert.equal(root.getAttribute("data-theme"), "light");
  assert.equal(app.$("#theme-label").textContent, "Dark theme");
  assert.equal(app.window.localStorage.getItem("meridian-theme"), "light");
  await app.key("t");
  assert.equal(root.getAttribute("data-theme"), "dark");
});

test("mobile menu toggles aria-expanded and Escape closes it", async () => {
  const app = await loadApp();
  app.$("#menu-toggle").click();
  assert.ok(app.$("#sidebar").classList.contains("open"));
  assert.equal(app.$("#menu-toggle").getAttribute("aria-expanded"), "true");
  await app.key("Escape");
  assert.ok(!app.$("#sidebar").classList.contains("open"));
  assert.equal(app.$("#menu-toggle").getAttribute("aria-expanded"), "false");
});

test("table rows are keyboard operable (tabindex, Enter and Space)", async () => {
  const app = await loadApp();
  const rows = app.$$("#content tbody tr.clickable");
  assert.ok(rows.length >= 2);
  assert.ok(rows.every((r) => r.getAttribute("tabindex") === "0"));
  rows[1].dispatchEvent(new app.window.KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await settle();
  assert.equal(app.$("#view-title").textContent, "Review Workspace");
  assert.equal(app.$("#conv-select").value, app.fx.overview.conversations[1].conversation_id);
  await app.nav("overview");
  app.$$("#content tbody tr.clickable")[0].dispatchEvent(new app.window.KeyboardEvent("keydown", { key: " ", bubbles: true }));
  await settle();
  assert.equal(app.$("#view-title").textContent, "Review Workspace");
  assert.equal(app.$("#conv-select").value, app.fx.overview.conversations[0].conversation_id);
});

test("server error field from a failed API call is shown in a toast", async () => {
  const app = await loadApp({
    overrides: (url) => (url.startsWith("/api/review/payment") ? jsonResponse({ error: "disk on fire" }, 500) : undefined),
  });
  app.$("#conv-select").value = "payment-retry-success";
  app.$("#conv-select").dispatchEvent(new app.window.Event("change", { bubbles: true }));
  await settle();
  assert.equal(app.toast().hidden, false);
  assert.match(app.toast().textContent, /Request failed: disk on fire/);
});

test("a failed conversation switch keeps the old review and resets the selector", async () => {
  const app = await loadApp({
    overrides: (url) => (url.startsWith("/api/review/payment") ? jsonResponse({ error: "nope" }, 500) : undefined),
  });
  await app.nav("workspace");
  app.$("#conv-select").value = "payment-retry-success";
  app.$("#conv-select").dispatchEvent(new app.window.Event("change", { bubbles: true }));
  await settle();
  assert.equal(app.$("#conv-select").value, CID);
  assert.match(app.content().textContent, new RegExp(CID));
});

test("history is refetched for the new conversation when the selection changes", async () => {
  const fx = loadFixtures();
  for (const [cid, h] of Object.entries(fx.histories)) h.note = `history note for ${cid}`;
  const app = await loadApp({ fixtures: fx });
  await app.nav("history");
  assert.match(app.content().textContent, /history note for export-hidden-failure/);
  const before = app.calls.length;
  app.$("#conv-select").value = "payment-retry-success";
  app.$("#conv-select").dispatchEvent(new app.window.Event("change", { bubbles: true }));
  await settle();
  const urls = app.calls.slice(before).map((c) => c.url);
  assert.ok(urls.includes("/api/review/payment-retry-success"));
  assert.ok(urls.includes("/api/history/payment-retry-success"));
  assert.equal(app.$("#view-title").textContent, "History & Diff");
  assert.match(app.content().textContent, /history note for payment-retry-success/);
  assert.doesNotMatch(app.content().textContent, /history note for export-hidden-failure/);
});

test("connection failure at startup shows a visible error with the message", async () => {
  const app = await loadApp({
    overrides: (url) => (url === "/api/overview" ? jsonResponse({ error: "server down" }, 503) : undefined),
  });
  assert.match(app.content().textContent, /Failed to connect to local Meridian server: server down/);
});

test("requirement filter keeps focus and caret while typing", async () => {
  const app = await loadApp();
  await app.nav("traceability");
  const input = app.$("input[type=search]");
  input.focus();
  input.value = "csv";
  input.dispatchEvent(new app.window.Event("input", { bubbles: true }));
  const again = app.$("input[type=search]");
  assert.notEqual(again, input, "view is expected to re-render");
  assert.equal(app.document.activeElement, again);
  assert.equal(again.value, "csv");
  assert.equal(again.selectionStart, 3);
});

test("JUnit upload posts JSON with filename and xml, and surfaces the server error", async () => {
  const app = await loadApp();
  await app.nav("evidence");
  const input = app.$("#junit-file");
  const xml = '<testsuite><testcase classname="a" name="t"/></testsuite>';
  const file = new app.window.File([xml], "r.xml", { type: "text/xml" });
  file.text = async () => xml; // jsdom's File lacks Blob.text()
  Object.defineProperty(input, "files", { value: [file] });
  input.dispatchEvent(new app.window.Event("change", { bubbles: true }));
  await settle();
  const post = app.calls.find((c) => c.url.endsWith("/junit"));
  assert.ok(post, "no upload request made");
  assert.equal(post.url, `/api/review/${CID}/junit`);
  assert.equal(post.opts.method, "POST");
  assert.deepEqual({ ...post.opts.headers }, { "Content-Type": "application/json" });
  assert.deepEqual(JSON.parse(post.opts.body), { filename: "r.xml", xml });
  assert.match(app.toast().textContent, /Import failed: boom from server/);
});

test("lab shows the server message and no Run button when benchmarks are unavailable", async () => {
  const message = "Benchmarks are only available from a source checkout.";
  const fx = loadFixtures();
  fx.benchmarks = { manifest: null, runs: {}, challenge: null, message };
  const app = await loadApp({ fixtures: fx });
  await app.nav("lab");
  assert.ok(app.content().textContent.includes(message));
  assert.equal(app.$$("#content button").length, 0);
  assert.equal(app.$$("#content table").length, 0);
});
