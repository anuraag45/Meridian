"use strict";
// Loads the real meridian/web/index.html + app.js in jsdom with a stubbed fetch.
// Fixture payloads are the real engine output bundled in docs/demo-data.js.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { JSDOM } = require("jsdom");

const ROOT = path.resolve(__dirname, "..", "..");
const WEB = path.join(ROOT, "meridian", "web");
const APP_JS = fs.readFileSync(path.join(WEB, "app.js"), "utf8");
const INDEX_HTML = fs.readFileSync(path.join(WEB, "index.html"), "utf8").replace(/<script\b[^>]*><\/script>/g, "");

function loadFixtures() {
  const sandbox = { window: {} };
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(ROOT, "docs", "demo-data.js"), "utf8"), sandbox);
  return structuredClone(JSON.parse(JSON.stringify(sandbox.window.__MERIDIAN_STATIC__)));
}

const HOSTILE = "<img src=x onerror=alert(1)>";

function jsonResponse(body, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => body };
}

// Default router mirrors the server API using the fixtures. `overrides(url, opts)` may return
// a response first (return undefined to fall through).
function makeFetch(fx, calls, overrides) {
  return async (url, opts = {}) => {
    calls.push({ url, opts });
    if (overrides) {
      const o = await overrides(url, opts);
      if (o !== undefined) return o;
    }
    const method = (opts.method || "GET").toUpperCase();
    if (url === "/api/overview") return jsonResponse(fx.overview);
    if (url === "/api/benchmarks") return jsonResponse(fx.benchmarks);
    if (url === "/api/settings") return jsonResponse(fx.settings);
    if (url.endsWith("/junit") && method === "POST") return jsonResponse({ error: "boom from server" }, 400);
    if (url.startsWith("/api/review/")) {
      const cid = decodeURIComponent(url.slice("/api/review/".length));
      return fx.reviews[cid] ? jsonResponse(fx.reviews[cid]) : jsonResponse({ error: "Not found" }, 404);
    }
    if (url.startsWith("/api/history/")) {
      const cid = decodeURIComponent(url.slice("/api/history/".length));
      return jsonResponse(fx.histories[cid]);
    }
    if (url === "/api/history") return jsonResponse({ source: "x", note: "n", records: [], comparison: null });
    return jsonResponse({ error: "unrouted " + url }, 404);
  };
}

const tick = () => new Promise((r) => setTimeout(r, 0));
async function settle(n = 8) { for (let i = 0; i < n; i++) await tick(); }

// Returns { window, document, calls, alerts, click, key, view }.
async function loadApp({ fixtures, overrides, beforeLoad } = {}) {
  const fx = fixtures || loadFixtures();
  const calls = [];
  const alerts = [];
  const dom = new JSDOM(INDEX_HTML, { url: "http://localhost/", runScripts: "dangerously", pretendToBeVisual: true });
  const { window } = dom;
  window.TextEncoder = TextEncoder;
  window.alert = (m) => alerts.push(String(m));
  window.fetch = makeFetch(fx, calls, overrides);
  window.HTMLElement.prototype.scrollIntoView = () => {};
  if (beforeLoad) beforeLoad(window);
  window.eval(APP_JS);
  await settle();
  const document = window.document;
  const api = {
    window, document, calls, alerts, fx,
    $: (sel) => document.querySelector(sel),
    $$: (sel) => [...document.querySelectorAll(sel)],
    content: () => document.getElementById("content"),
    toast: () => document.getElementById("toast"),
    async nav(view) { document.querySelector(`.nav-item[data-view="${view}"]`).click(); await settle(); },
    async key(k, init = {}) {
      document.dispatchEvent(new window.KeyboardEvent("keydown", { key: k, bubbles: true, ...init }));
      await settle();
    },
  };
  return api;
}

module.exports = { loadApp, loadFixtures, HOSTILE, settle, jsonResponse };
