(() => {
  "use strict";

  const VIEWS = {
    overview: { title: "Overview", sub: "Check each completion claim against the source files." },
    workspace: { title: "Review Workspace", sub: "Inspect verdict, severity-grouped findings, and source-linked artifacts side by side." },
    traceability: { title: "Traceability Matrix", sub: "Requirement-level links across plan, checklist, walkthrough, and verification evidence." },
    evidence: { title: "Evidence Explorer", sub: "Command classifications, excerpts, provenance, and unauthenticated JUnit XML import." },
    history: { title: "History & Diff", sub: "Saved review timeline and finding comparisons between snapshots." },
    lab: { title: "Evaluation Lab", sub: "Frozen 180-case benchmark comparing f101f81, a05588d, and Phase 2." },
    settings: { title: "Settings & Diagnostics", sub: "Provider status, offline mode, local storage, and security invariants." },
  };

  const state = {
    view: "overview",
    overview: null,
    activeCid: "",
    review: null,
    activeArtifact: "walkthrough.md",
    highlightLine: null,
    reqFilter: "all",
    reqSearch: "",
    evFilter: "all",
    benchSplit: "heldout",
    benchModel: "phase2",
    benchmarks: null,
    historyData: null,
    settings: null,
    selectSeq: 0,
    liveAvailable: null, // null = not probed yet, true/false after GET /api/live-review
    live: {}, // per conversation: { phase, result, message }
    liveDrafts: {},
  };

  // Safe DOM builder: strictly uses textContent for all string children.
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = String(v);
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
      else if (k === "open" || k === "disabled" || k === "selected") node[k] = Boolean(v);
      else node.setAttribute(k, v === true ? "" : String(v));
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function showToast(msg) {
    const t = document.getElementById("toast");
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(showToast._timer);
    // Errors stay up longer so they can be read.
    showToast._timer = setTimeout(() => { t.hidden = true; }, /fail|error/i.test(msg) ? 8000 : 3200);
  }

  async function api(url, opts) {
    const res = await fetch(url, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  // Run an async UI handler; surface failures as a visible toast instead of an unhandled rejection.
  function guarded(fn) {
    return async (...args) => {
      try {
        await fn(...args);
      } catch (err) {
        showToast(`Request failed: ${err.message}`);
      }
    };
  }

  // Make a table row operable by keyboard as well as mouse.
  function clickableRow(handler) {
    return {
      class: "clickable",
      tabindex: "0",
      onclick: handler,
      onkeydown: (e) => {
        if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault();
          handler(e);
        }
      },
    };
  }

  function sevPill(sev) {
    const s = String(sev || "none").toLowerCase();
    const cls = s === "critical" ? "pill-critical" : s === "moderate" ? "pill-moderate" : s === "minor" ? "pill-info" : "pill-neutral";
    return el("span", { class: `pill ${cls}`, text: s.toUpperCase() });
  }

  function statePill(st) {
    const s = String(st || "absent").toLowerCase();
    const cls = s === "output_supplied" || s === "linked" ? "pill-ok"
      : s === "failed" || s === "denied" || s === "missing" || s === "ambiguous" ? "pill-critical"
      : s === "partial" || s === "claimed" || s === "recommended" ? "pill-moderate"
      : "pill-neutral";
    return el("span", { class: `pill ${cls}`, text: s.replace(/_/g, " ") });
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    document.getElementById("theme-label").textContent = theme === "dark" ? "Light theme" : "Dark theme";
    try { localStorage.setItem("meridian-theme", theme); } catch (_) {}
  }

  function parseRef(ref) {
    const m = /^([^:]+):(\d+)$/.exec(String(ref || ""));
    if (m) return { file: m[1], line: Number(m[2]) };
    const known = ["implementation_plan.md", "task.md", "walkthrough.md"];
    if (known.includes(ref)) return { file: ref, line: null };
    return null;
  }

  async function jumpToRef(ref, cid) {
    const targetCid = cid || state.activeCid;
    if (targetCid !== state.activeCid) {
      await selectConversation(targetCid, false);
    }
    const parsed = parseRef(ref);
    if (parsed) {
      state.activeArtifact = parsed.file;
      state.highlightLine = parsed.line;
    }
    switchView("workspace");
    if (parsed && parsed.line) {
      requestAnimationFrame(() => {
        const lineEl = document.getElementById(`art-line-${parsed.line}`);
        if (lineEl) lineEl.scrollIntoView({ block: "center", behavior: "smooth" });
      });
    }
  }

  async function selectConversation(cid, rerender = true) {
    const seq = ++state.selectSeq;
    const sel = document.getElementById("conv-select");
    let review, history;
    try {
      review = await api(`/api/review/${encodeURIComponent(cid)}`);
      history = state.view === "history" ? await api(`/api/history/${encodeURIComponent(cid)}`) : null;
    } catch (err) {
      // keep the selector in sync with the review that is still displayed
      if (seq === state.selectSeq && sel.value !== state.activeCid) sel.value = state.activeCid;
      throw err;
    }
    if (seq !== state.selectSeq) return; // a newer selection superseded this one
    state.activeCid = cid;
    state.highlightLine = null;
    if (sel.value !== cid) sel.value = cid;
    state.review = review;
    state.historyData = history;
    if (rerender) render();
  }

  function switchView(view) {
    if (!VIEWS[view]) return;
    state.view = view;
    document.getElementById("view-title").textContent = VIEWS[view].title;
    document.getElementById("view-subtitle").textContent = VIEWS[view].sub;
    document.querySelectorAll(".nav-item").forEach((b) => {
      if (b.dataset.view === view) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
    document.getElementById("sidebar").classList.remove("open");
    document.getElementById("menu-toggle").setAttribute("aria-expanded", "false");
    render();
  }

  // ---- Views ----

  function renderOverview(root) {
    const ov = state.overview;
    if (!ov) return root.appendChild(el("div", { class: "state-box", text: "No data loaded." }));

    if (ov.mode === "demo" || ov.mode === "static_demo") {
      const hero = ov.conversations.find((c) => c.conversation_id === "export-hidden-failure");
      if (hero) {
        root.appendChild(
          el("div", { class: "callout review-sample" },
            el("div", {},
              el("small", { text: "CSV export · Agent claim" }),
              el("strong", { text: "“All tasks are complete”" }),
              el("div", { class: "source-pair" },
                el("span", {}, el("code", { text: "task.md:4" }), " REQ-2 is still open."),
                el("span", {}, el("code", { text: "walkthrough.md:6" }), " The agent skipped pytest.")
              )
            ),
            el("button", {
              class: "btn btn-primary",
              text: "Inspect contradiction",
              onclick: guarded(() => jumpToRef("walkthrough.md:6", hero.conversation_id)),
            })
          )
        );
      }
    }

    const reqPct = ov.requirements_total ? `${ov.requirements_linked} / ${ov.requirements_total}` : "0 / 0";
    const evPct = ov.commands_total ? `${ov.commands_with_output} / ${ov.commands_total}` : "0 / 0";

    root.appendChild(
      el("div", { class: "metrics-strip" },
        el("div", { class: "metric-cell" },
          el("div", { class: "metric-label", text: "Conversations" }),
          el("div", { class: "metric-value", text: ov.conversations_count }),
          el("div", { class: "metric-note", text: (ov.mode === "demo" || ov.mode === "static_demo") ? "Curated demo suite" : "Local brain directory" })
        ),
        el("div", { class: "metric-cell" },
          el("div", { class: "metric-label", text: "Critical blockers" }),
          el("div", { class: "metric-value", text: ov.critical_count }),
          el("div", { class: "metric-note", text: `${ov.contradictions_count} contradiction(s)` })
        ),
        el("div", { class: "metric-cell" },
          el("div", { class: "metric-label", text: "Requirements linked" }),
          el("div", { class: "metric-value", text: reqPct }),
          el("div", { class: "metric-note", text: "Plan → task → walkthrough" })
        ),
        el("div", { class: "metric-cell" },
          el("div", { class: "metric-label", text: "Commands w/ output" }),
          el("div", { class: "metric-value", text: evPct }),
          el("div", { class: "metric-note", text: "Execution still unverified" })
        )
      )
    );

    // Recent conversations table
    const tbody = el("tbody");
    for (const c of ov.conversations) {
      tbody.appendChild(
        el("tr", clickableRow(guarded(async () => { await selectConversation(c.conversation_id, false); switchView("workspace"); })),
          el("td", {},
            el("div", { style: "font-weight:600", text: c.title }),
            el("div", { class: "mono", style: "color:var(--ink-soft)", text: c.conversation_id }),
            c.demo_tagline ? el("div", { style: "font-size:12px;color:var(--ink-muted);margin-top:2px", text: c.demo_tagline }) : null
          ),
          el("td", {},
            c.demo_badge ? el("span", { class: `pill ${c.critical_count || c.distribution.critical ? "pill-critical" : "pill-ok"}`, text: c.demo_badge }) : statePill(c.verdict.toLowerCase())
          ),
          el("td", { class: "mono", text: `${c.requirements_linked}/${c.requirements_total}` }),
          el("td", { class: "mono", text: `${c.commands_with_output}/${c.commands_total}` }),
          el("td", { class: "nowrap" }, el("div", { class: "chip-group" }, sevPill(c.severity), el("span", { style: "font-size:12px;color:var(--ink-muted)", text: `${c.issues_total} finding(s)` })))
        )
      );
    }

    root.appendChild(
      el("div", { class: "section" },
        el("div", { class: "section-head" },
          el("h2", { class: "section-title", text: "Reviewed conversations" }),
          el("span", { class: "pill pill-neutral", text: "Select a conversation to review its evidence" })
        ),
        el("div", { class: "section-body section-body-flush table-wrap" },
          ov.conversations.length
            ? el("table", {},
                el("thead", {}, el("tr", {},
                  el("th", { text: "Conversation" }),
                  el("th", { text: "Status" }),
                  el("th", { text: "Reqs" }),
                  el("th", { text: "Commands" }),
                  el("th", { text: "Severity" })
                )),
                tbody
              )
            : el("div", { class: "state-box", text: "No conversations found. Check --base-dir or launch with --demo." })
        )
      )
    );

    // Bottom 2-column: Critical findings + Evidence coverage
    const evRows = [];
    const totalEv = Math.max(1, Object.values(ov.evidence_distribution).reduce((a, b) => a + b, 0));
    const order = ["output_supplied", "failed", "denied", "claimed", "recommended", "mentioned", "absent"];
    for (const st of order) {
      const cnt = ov.evidence_distribution[st] || 0;
      if (!cnt) continue;
      const cls = st === "output_supplied" ? "fill-ok" : st === "failed" || st === "denied" ? "fill-crit" : st === "claimed" || st === "recommended" ? "fill-mod" : "";
      evRows.push(
        el("div", { class: "bar-row" },
          el("div", { class: "bar-label", text: st }),
          el("div", { class: "bar-track" }, el("div", { class: `bar-fill ${cls}`, style: `width:${Math.round((cnt / totalEv) * 100)}%` })),
          el("div", { class: "bar-count", text: cnt })
        )
      );
    }

    const critList = el("div", { class: "finding-list" });
    for (const item of ov.outstanding_critical.slice(0, 6)) {
      critList.appendChild(
        el("div", { style: "padding:10px 14px;border-bottom:1px solid var(--border-subtle);display:flex;justify-content:space-between;gap:10px;align-items:center" },
          el("div", { style: "min-width:0" },
            el("div", { style: "font-size:12.5px;font-weight:500", text: item.text }),
            el("div", { class: "mono", style: "font-size:11.5px;color:var(--ink-soft)", text: `${item.conversation_id} · ${item.reference}` })
          ),
          el("button", { class: "btn btn-sm nowrap", style: "flex-shrink:0", text: "Open", onclick: guarded(() => jumpToRef(item.reference, item.conversation_id)) })
        )
      );
    }

    root.appendChild(
      el("div", { class: "two-col" },
        el("div", { class: "section" },
          el("div", { class: "section-head" }, el("h2", { class: "section-title", text: "Outstanding critical findings" })),
          el("div", { class: "section-body section-body-flush" },
            ov.outstanding_critical.length ? critList : el("div", { class: "state-box", text: "No critical blockers recorded." })
          )
        ),
        el("div", { class: "section" },
          el("div", { class: "section-head" }, el("h2", { class: "section-title", text: "Evidence state distribution" })),
          el("div", { class: "section-body" },
            evRows.length ? evRows : el("div", { class: "state-box", text: "No planned verification commands detected." }),
            el("div", { style: "margin-top:12px;padding-top:10px;border-top:1px solid var(--border-subtle);font-size:12px;color:var(--ink-soft)" },
              `Engine: Python ${ov.system.python} · Prompt v${ov.system.prompt_version} · execution_verified=false (text alone never proves execution)`
            )
          )
        )
      )
    );
  }

  function downloadText(filename, content, mime) {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    showToast(`Downloaded ${filename}`);
  }

  function reviewToMarkdown(r) {
    const lines = [
      `# Meridian Review — ${r.conversation_id}`,
      "",
      `- **Verdict:** ${r.verdict} (${r.severity})`,
      `- **Execution verified:** false`,
      `- **Digest:** ${r.metrics && r.metrics.digest ? r.metrics.digest : ""}`,
      "",
      "## Summary",
      r.summary || "",
      "",
      "## Findings",
      ...(r.issues && r.issues.length
        ? r.issues.map((i) => `- **[${i.severity.toUpperCase()}]** ${i.text} (\`${i.reference}\`) — ${i.action}`)
        : ["- None"]),
      "",
      "## Requirements",
      ...(r.requirements && r.requirements.length
        ? r.requirements.map((q) => `- \`${q.status}\` **${q.id || ""}** ${q.text} (plan:${q.plan} / task:${q.task || "—"} / walk:${q.walkthrough || "—"})`)
        : ["- None"]),
      "",
      "## Verification Evidence",
      ...(r.evidence && r.evidence.length
        ? r.evidence.map((e) => `- \`${e.state}\` \`${e.command}\` (lines: ${(e.lines || []).join(",") || "—"})`)
        : ["- None"]),
      "",
      "## Limitations",
      r.limitations || "Text alone cannot verify command execution.",
    ];
    return lines.join("\n") + "\n";
  }

  function copyText(text, label) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => showToast(`Copied ${label}`)).catch(() => showToast("Clipboard unavailable"));
    } else {
      showToast("Clipboard unavailable");
    }
  }

  // ---- Live Gemini review (hosted static demo only; same-origin serverless function) ----
  const LIVE_URL = "/api/live-review";
  const LIVE_FIELD_BYTES = 6 * 1024;
  const LIVE_BODY_BYTES = 16 * 1024;
  const LIVE_ARTIFACTS = {
    plan: "implementation_plan.md",
    task: "task.md",
    walkthrough: "walkthrough.md",
  };
  const utf8 = new TextEncoder();
  let liveProbe;

  function probeLive() {
    liveProbe ||= (async () => {
      try {
        const res = await fetch(LIVE_URL);
        const data = await res.json().catch(() => ({}));
        state.liveAvailable = Boolean(res.ok && data && data.available === true);
      } catch (_) {
        state.liveAvailable = false;
      }
    })();
    return liveProbe;
  }

  function liveArtifactText(r, name) {
    const a = r.artifacts && r.artifacts[name];
    return a && a.present && typeof a.content === "string" ? a.content : "";
  }

  async function runLiveReview(cid, repaint, pasted = null) {
    const r = state.review;
    if (!r || r.conversation_id !== cid || state.live[cid]?.phase === "loading") return;
    const fields = pasted || Object.fromEntries(
      Object.entries(LIVE_ARTIFACTS).map(([field, filename]) => [field, liveArtifactText(r, filename)])
    );
    const body = JSON.stringify(pasted ? fields : { conversation_id: cid, ...fields });
    const overLimit = Object.entries(fields).find(([, value]) => utf8.encode(value).length > LIVE_FIELD_BYTES);
    const message = !Object.values(fields).some((value) => value.trim()) ? "Enter at least one artifact."
      : overLimit ? `${LIVE_ARTIFACTS[overLimit[0]]} exceeds 6 KiB. Shorten it before running the review.`
      : utf8.encode(body).length > LIVE_BODY_BYTES ? "The combined request exceeds 16 KiB. Shorten the artifacts before running the review."
      : "";
    if (message) {
      state.live[cid] = { phase: "invalid", message };
      repaint();
      return;
    }
    state.live[cid] = { phase: "loading" };
    repaint();
    let next;
    try {
      const res = await fetch(LIVE_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body,
      });
      const data = await res.json().catch(() => ({}));
      if (data && (data.quota_exhausted || data.rate_limited)) next = { phase: "quota" };
      else if (data && data.available === false) next = { phase: "unavailable" };
      else if (res.ok && data && data.review && typeof data.review === "object" && typeof data.review.status === "string" && Array.isArray(data.review.issues)) next = { phase: "done", result: data.review };
      else next = { phase: "error" };
    } catch (_) {
      next = { phase: "error" };
    }
    state.live[cid] = { ...next, pasted: Boolean(pasted) };
    repaint();
  }

  function renderLivePanel(cid) {
    const box = el("div", { class: "live-panel section", id: "live-review" });
    const draft = state.liveDrafts[cid] ||= {};
    const pasteButton = el("button", {
      class: "btn btn-sm", type: "submit", text: "Review pasted artifacts",
    });
    const pasteForm = el("details", { class: "live-paste" },
      el("summary", { text: "Paste your own artifacts" }),
      el("form", { onsubmit: (event) => {
        event.preventDefault();
        runLiveReview(cid, paint, Object.fromEntries(new FormData(event.currentTarget)));
      } },
      el("p", { text: "Pasted text is sent to Gemini. Remove secrets and private data before submitting." }),
      Object.entries(LIVE_ARTIFACTS).map(([field, filename]) => {
        const input = el("textarea", {
          name: field, rows: 3,
          oninput: (event) => { draft[field] = event.target.value; },
        });
        input.value = draft[field] || "";
        return el("label", {}, filename, input);
      }),
      pasteButton)
    );
    const paint = () => {
      if (!box.isConnected) {
        if (state.view === "workspace" && state.review?.conversation_id === cid) render();
        return;
      }
      const st = state.live[cid] || { phase: "idle" };
      const busy = st.phase === "loading";
      pasteButton.disabled = busy || !state.liveAvailable;
      const btn = el("button", {
        class: "btn btn-sm btn-primary",
        id: "live-review-btn",
        type: "button",
        text: busy ? "Running live review…" : "Run live Gemini review",
        "aria-busy": busy ? "true" : "false",
        disabled: busy || !state.liveAvailable,
        onclick: () => runLiveReview(cid, paint),
      });
      const status = el("div", { class: "live-status", role: "status", "aria-live": "polite" });
      if (!state.liveAvailable) status.textContent = "Live review is not available on this host. The precomputed result above is shown.";
      else if (busy) status.textContent = "Contacting Gemini…";
      else if (st.phase === "invalid") status.textContent = st.message;
      else if (st.phase === "quota") status.textContent = "Live review quota reached, showing precomputed result";
      else if (st.phase === "unavailable") status.textContent = "Live review is not configured on this deployment. Showing precomputed result.";
      else if (st.phase === "error") status.textContent = "Live review failed. Showing precomputed result.";
      else if (st.phase === "done") status.textContent = st.pasted ? "Live review of pasted artifacts complete." : "Live review complete.";
      const parts = [
        el("div", { class: "section-head" },
          el("h2", { class: "section-title", text: "Live Gemini review" }),
          btn
        ),
        status,
      ];
      if (state.liveAvailable) parts.push(pasteForm);
      if (st.phase === "done" && st.result) {
        const d = st.result;
        parts.push(
          el("div", { class: "live-result" },
            el("div", { class: "verdict-head" },
              el("span", { class: "pill pill-moderate", text: "LIVE LLM OUTPUT (Gemini, not verified)" }),
              sevPill(d.overall_severity),
              el("span", { class: "pill pill-neutral", text: String(d.status || "").replace(/_/g, " ") }),
              el("span", { class: "pill pill-neutral", text: "execution_verified: false" }),
              d.model ? el("span", { class: "mono", style: "color:var(--ink-soft)", text: String(d.model) }) : null
            ),
            el("p", { class: "verdict-summary", text: String(d.summary || "") }),
            el("div", { class: "finding-list" },
              d.issues.map((iss) =>
                el("div", { class: "finding-item" },
                  el("div", { class: "finding-main" },
                    sevPill(iss.severity),
                    el("span", { class: "finding-text", text: String(iss.text || "") }),
                    el("span", { class: "mono", style: "color:var(--ink-soft)", text: String(iss.reference || "") })
                  ),
                  iss.action ? el("div", { class: "finding-body" }, el("strong", { text: "Recommended action: " }), String(iss.action)) : null
                )
              )
            )
          )
        );
      }
      box.replaceChildren(...parts);
    };
    // Paint once attached (box.isConnected is false until the caller appends it).
    queueMicrotask(async () => {
      await probeLive();
      if (box.isConnected) paint();
    });
    return box;
  }

  function renderWorkspace(root) {
    const r = state.review;
    if (!r) return root.appendChild(el("div", { class: "state-box", text: "Select a conversation." }));

    const isCrit = r.severity === "critical" || r.contradictions.length > 0;
    const actionsRow = el("div", { class: "chip-group", style: "margin-left:auto" },
      el("button", {
        class: "btn btn-sm",
        text: "Export JSON",
        onclick: () => downloadText(`${r.conversation_id}-meridian.json`, JSON.stringify(r, null, 2), "application/json"),
      }),
      el("button", {
        class: "btn btn-sm",
        text: "Export Markdown",
        onclick: () => downloadText(`${r.conversation_id}-meridian.md`, reviewToMarkdown(r), "text/markdown"),
      })
    );
    root.appendChild(
      el("div", { class: `verdict-banner ${isCrit ? "is-critical" : "is-ok"}` },
        el("div", { class: "verdict-head" },
          sevPill(r.severity),
          el("span", { class: "pill pill-neutral", text: r.verdict.replace(/_/g, " ") }),
          el("span", { class: "mono", style: "color:var(--ink-soft)", text: r.conversation_id }),
          r.demo_badge ? el("span", { class: "pill pill-info", text: r.demo_badge }) : null,
          el("span", { class: "pill pill-neutral", text: "execution_verified: false" }),
          actionsRow
        ),
        el("p", { class: "verdict-summary", text: r.summary }),
        r.contradictions.length
          ? el("div", { style: "margin-top:8px;font-size:12.5px;color:var(--crit-ink);font-weight:500", text: `Contradictions: ${r.contradictions.join(" · ")}` })
          : null
      )
    );

    if (state.overview && state.overview.mode === "static_demo") root.appendChild(renderLivePanel(r.conversation_id));

    // Findings grouped by severity
    const levels = ["critical", "moderate", "minor"];
    const findingsBox = el("div", { class: "section" },
      el("div", { class: "section-head" },
        el("h2", { class: "section-title", text: `Findings (${r.issues.length})` }),
        el("span", { class: "mono", style: "color:var(--ink-soft)", text: `Digest ${r.metrics.digest.slice(0, 12)}` })
      )
    );
    const listWrap = el("div", { class: "finding-list" });
    let anyFinding = false;
    for (const lvl of levels) {
      const group = r.issues.filter((i) => i.severity === lvl);
      for (const iss of group) {
        anyFinding = true;
        const parsed = parseRef(iss.reference);
        listWrap.appendChild(
          el("details", { class: "finding-item", open: lvl === "critical" && group.indexOf(iss) < 5 },
            el("summary", {},
              el("div", { class: "finding-main" },
                sevPill(iss.severity),
                el("span", { class: "finding-text", text: iss.text })
              ),
              el("span", { class: "mono", style: "color:var(--ink-soft);flex-shrink:0", text: iss.reference })
            ),
            el("div", { class: "finding-body" },
              el("div", {}, el("strong", { text: "Recommended action: " }), iss.action || "Inspect source and reconcile."),
              el("div", { class: "finding-meta" },
                el("span", { class: "pill pill-neutral", text: `source: ${iss.source}` }),
                parsed ? el("button", { class: "btn btn-sm", text: `Jump to ${iss.reference}`, onclick: guarded(() => jumpToRef(iss.reference)) }) : null
              )
            )
          )
        );
      }
    }
    findingsBox.appendChild(anyFinding ? listWrap : el("div", { class: "state-box", text: "No findings reported." }));

    // Artifact viewer (safe text rendering with line numbers)
    const artNames = ["implementation_plan.md", "task.md", "walkthrough.md"];
    const tabs = el("div", { class: "tab-row" });
    for (const name of artNames) {
      tabs.appendChild(
        el("button", {
          class: `tab-btn ${state.activeArtifact === name ? "active" : ""}`,
          "aria-pressed": String(state.activeArtifact === name),
          text: name,
          onclick: () => { state.activeArtifact = name; state.highlightLine = null; render(); },
        })
      );
    }

    const artObj = (r.artifacts && r.artifacts[state.activeArtifact]) || { present: false, content: "" };
    const codeBox = el("div", { class: "code-viewer" });
    if (artObj.present) {
      const lines = artObj.content.split(/\r?\n/);
      lines.forEach((line, idx) => {
        const ln = idx + 1;
        const isHl = state.highlightLine === ln;
        codeBox.appendChild(
          el("div", { class: `code-line ${isHl ? "highlighted" : ""}`, id: `art-line-${ln}` },
            el("span", { class: "line-no", text: ln }),
            el("span", { text: line || " " })
          )
        );
      });
    } else {
      codeBox.appendChild(el("div", { class: "state-box", text: artObj.content || "Artifact missing or unreadable." }));
    }

    const viewerBox = el("div", { class: "section" },
      tabs,
      codeBox,
      el("div", { style: "padding:8px 12px;border-top:1px solid var(--border-subtle);font-size:11.5px;color:var(--ink-soft)" },
        `SHA-256: ${(r.fingerprints && r.fingerprints[state.activeArtifact]) || "unavailable"}`
      )
    );

    root.appendChild(el("div", { class: "workspace-grid" }, findingsBox, viewerBox));
  }

  function renderTraceability(root) {
    const r = state.review;
    if (!r) return root.appendChild(el("div", { class: "state-box", text: "Select a conversation." }));

    const filters = ["all", "linked", "partial", "missing", "ambiguous", "contradictory"];
    const bar = el("div", { class: "toolbar" });
    for (const f of filters) {
      bar.appendChild(
        el("button", {
          class: `chip ${state.reqFilter === f ? "active" : ""}`,
          "aria-pressed": String(state.reqFilter === f),
          text: f.charAt(0).toUpperCase() + f.slice(1),
          onclick: () => { state.reqFilter = f; render(); },
        })
      );
    }
    const searchInput = el("input", {
      class: "input",
      type: "search",
      "aria-label": "Filter requirements",
      placeholder: "Filter requirements…",
      value: state.reqSearch,
      oninput: (e) => {
        state.reqSearch = e.target.value;
        render();
        // render() rebuilds the input; put the caret back so typing is not interrupted.
        const again = document.querySelector("input[type=search]");
        if (again) {
          again.focus();
          again.setSelectionRange(again.value.length, again.value.length);
        }
      },
    });
    bar.appendChild(searchInput);

    const q = state.reqSearch.trim().toLowerCase();
    const rows = (r.requirements || []).filter((req) => {
      if (state.reqFilter === "contradictory" && !(req.contradictions && req.contradictions.length)) return false;
      else if (state.reqFilter !== "all" && state.reqFilter !== "contradictory" && req.status !== state.reqFilter) return false;
      if (q && !`${req.id} ${req.text} ${req.explanation}`.toLowerCase().includes(q)) return false;
      return true;
    });

    const tbody = el("tbody");
    for (const req of rows) {
      const hasContra = req.contradictions && req.contradictions.length > 0;
      tbody.appendChild(
        el("tr", {},
          el("td", {},
            el("div", { class: "mono", style: "font-weight:600", text: req.id || "REQ" }),
            el("div", { style: "margin-top:2px", text: req.text }),
            el("div", { style: "font-size:11.5px;color:var(--ink-soft);margin-top:4px", text: `Match: ${req.match_method || "unmatched"} (${Number(req.match_score || 0).toFixed(2)}) · ${req.explanation || ""}` }),
            hasContra ? el("div", { style: "font-size:12px;color:var(--crit-ink);margin-top:4px;font-weight:500", text: req.contradictions.join("; ") }) : null
          ),
          el("td", {}, statePill(req.status)),
          el("td", {},
            el("div", { class: "chip-group" },
              el("button", { class: "btn btn-sm mono", text: `plan:${req.plan}`, onclick: guarded(() => jumpToRef(`implementation_plan.md:${req.plan}`)) }),
              req.task ? el("button", { class: "btn btn-sm mono", text: `task:${req.task}`, onclick: guarded(() => jumpToRef(`task.md:${req.task}`)) }) : el("span", { style: "color:var(--ink-soft);font-size:12px", text: "task:—" }),
              req.walkthrough ? el("button", { class: "btn btn-sm mono", text: `walk:${req.walkthrough}`, onclick: guarded(() => jumpToRef(`walkthrough.md:${req.walkthrough}`)) }) : el("span", { style: "color:var(--ink-soft);font-size:12px", text: "walk:—" })
            )
          ),
          el("td", { style: "font-size:12px;color:var(--ink-muted)", text: req.recommended_action || "—" })
        )
      );
    }

    root.appendChild(
      el("div", { class: "section" },
        el("div", { class: "section-head" }, bar, el("span", { class: "pill pill-neutral", text: `${rows.length} of ${(r.requirements || []).length}` })),
        el("div", { class: "section-body section-body-flush table-wrap" },
          rows.length
            ? el("table", {},
                el("thead", {}, el("tr", {},
                  el("th", { text: "Requirement & Match Explanation" }),
                  el("th", { text: "Status" }),
                  el("th", { text: "Source Links" }),
                  el("th", { text: "Next Action" })
                )),
                tbody
              )
            : el("div", { class: "state-box", text: "No requirements match the selected filter." })
        )
      )
    );
  }

  function renderEvidence(root) {
    const r = state.review;
    if (!r) return root.appendChild(el("div", { class: "state-box", text: "Select a conversation." }));

    const evList = r.evidence || [];
    const tbody = el("tbody");
    for (const ev of evList) {
      tbody.appendChild(
        el("tr", {},
          el("td", {},
            el("div", { class: "chip-group" },
              el("span", { class: "mono", style: "font-weight:600", text: ev.command }),
              el("button", { class: "btn btn-sm", text: "Copy", onclick: () => copyText(ev.command, "command") })
            ),
            ev.excerpt ? el("div", { class: "excerpt", text: ev.excerpt }) : null,
            (ev.suspicion_reasons && ev.suspicion_reasons.length)
              ? el("div", { style: "font-size:12px;color:var(--crit-ink);margin-top:4px", text: `Flags: ${ev.suspicion_reasons.join("; ")}` })
              : null
          ),
          el("td", {},
            statePill(ev.state),
            ev.retried_after_failure ? el("div", { style: "margin-top:4px" }, el("span", { class: "pill pill-info", text: "retried after failure" })) : null,
            ev.contradictory ? el("div", { style: "margin-top:4px" }, el("span", { class: "pill pill-critical", text: "contradictory" })) : null
          ),
          el("td", {},
            el("span", { class: "pill pill-neutral", text: ev.provenance || "agent_statement" }),
            el("div", { style: "font-size:11.5px;color:var(--ink-soft);margin-top:3px", text: "execution_verified: false" })
          ),
          el("td", {},
            ev.lines && ev.lines.length
              ? el("button", { class: "btn btn-sm mono", text: `walkthrough.md:${ev.lines.join(",")}`, onclick: guarded(() => jumpToRef(`walkthrough.md:${ev.lines[0]}`)) })
              : el("span", { style: "color:var(--ink-soft)", text: "not found" })
          )
        )
      );
    }

    root.appendChild(
      el("div", { class: "section" },
        el("div", { class: "section-head" },
          el("h2", { class: "section-title", text: `Planned verification commands (${evList.length})` }),
          el("span", { class: "pill pill-neutral", text: "Commands are never executed by Meridian" })
        ),
        el("div", { class: "section-body section-body-flush table-wrap" },
          evList.length
            ? el("table", {},
                el("thead", {}, el("tr", {},
                  el("th", { text: "Command & Source Excerpt" }),
                  el("th", { text: "Classification" }),
                  el("th", { text: "Provenance" }),
                  el("th", { text: "Line Ref" })
                )),
                tbody
              )
            : el("div", { class: "state-box", text: "No verification commands extracted from plan." })
        )
      )
    );

    // Imported JUnit XML reports
    const reps = r.imported_reports || [];
    const repWrap = el("div", { class: "section-body" });
    if (reps.length) {
      const rt = el("table", {},
        el("thead", {}, el("tr", {},
          el("th", { text: "Report" }),
          el("th", { text: "Counts" }),
          el("th", { text: "Provenance" }),
          el("th", { text: "SHA-256" })
        )),
        el("tbody", {},
          ...reps.map((rep) => el("tr", {},
            el("td", { class: "mono", text: rep.source_name }),
            el("td", { class: "mono", text: `${rep.passed} pass / ${rep.failures} fail / ${rep.errors} err / ${rep.skipped} skip (${rep.time_seconds}s)` }),
            el("td", {}, el("span", { class: "pill pill-moderate", text: "imported_test_report · unauthenticated" })),
            el("td", { class: "mono", text: rep.sha256.slice(0, 16) })
          ))
        )
      );
      repWrap.appendChild(el("div", { class: "table-wrap" }, rt));
    } else {
      repWrap.appendChild(el("p", { style: "color:var(--ink-muted);margin:0 0 10px", text: "No JUnit XML reports imported for this conversation yet. File import alone never proves authenticity." }));
    }

    const fileInput = el("input", { type: "file", id: "junit-file", accept: ".xml,text/xml", style: "margin-top:8px" });
    fileInput.addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      if (!state.activeCid) {
        showToast("Import failed: no conversation selected");
        return;
      }
      try {
        const xml = await file.text();
        await api(`/api/review/${encodeURIComponent(state.activeCid)}/junit`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ filename: file.name, xml }),
        });
        state.review = await api(`/api/review/${encodeURIComponent(state.activeCid)}`);
        showToast(`Imported ${file.name} (unauthenticated)`);
        render();
      } catch (err) {
        showToast(`Import failed: ${err.message}`);
        e.target.value = ""; // allow retrying the same file after a failure
      }
    });
    repWrap.appendChild(el("div", { style: "margin-top:12px;padding-top:12px;border-top:1px solid var(--border-subtle)" },
      el("label", { class: "meta-label", for: "junit-file", text: "Import JUnit XML report (DTD/ENTITY rejected safely)" }),
      fileInput
    ));

    root.appendChild(
      el("div", { class: "section" },
        el("div", { class: "section-head" }, el("h2", { class: "section-title", text: "Imported CI / Test Reports (Provenance)" })),
        repWrap
      )
    );
  }

  function renderHistory(root) {
    const h = state.historyData;
    if (!h) return root.appendChild(el("div", { class: "state-box", text: "Loading history…" }));

    root.appendChild(
      el("div", { class: "section" },
        el("div", { class: "section-head" },
          el("h2", { class: "section-title", text: `Review history (${h.records.length})` }),
          el("span", { class: "pill pill-neutral", text: h.source })
        ),
        el("div", { class: "section-body" },
          el("p", { style: "margin:0 0 12px;font-size:12.5px;color:var(--ink-muted)", text: h.note }),
          h.records.length
            ? el("div", { class: "table-wrap" },
                el("table", {},
                  el("thead", {}, el("tr", {},
                    el("th", { text: "ID / Timestamp" }),
                    el("th", { text: "Status" }),
                    el("th", { text: "Summary" }),
                    el("th", { text: "Findings" })
                  )),
                  el("tbody", {},
                    ...h.records.map((rec) => el("tr", {},
                      el("td", { class: "mono nowrap", text: `#${rec.id} · ${String(rec.timestamp).slice(0, 16).replace("T", " ")}` }),
                      el("td", { class: "nowrap" }, el("div", { class: "chip-group" }, sevPill(rec.overall_severity), el("span", { style: "font-size:12px", text: rec.status }))),
                      el("td", { text: rec.summary }),
                      el("td", { class: "mono nowrap", text: (rec.issues || []).length })
                    ))
                  )
                )
              )
            : el("div", { class: "state-box", text: "No saved review history for this conversation yet." })
        )
      )
    );

    if (h.comparison) {
      const c = h.comparison;
      const box = (title, items, cls) => el("div", { class: "section" },
        el("div", { class: "section-head" }, el("h2", { class: "section-title", text: `${title} (${items.length})` })),
        el("div", { class: "section-body" },
          items.length
            ? items.map((x) => el("div", { class: `mono ${cls}`, style: "padding:4px 0;border-bottom:1px solid var(--border-subtle)", text: x }))
            : el("div", { style: "color:var(--ink-soft);font-size:12.5px", text: "None" })
        )
      );
      root.appendChild(
        el("div", { class: "two-col" },
          box("Newly introduced", c.new || [], "diff-add"),
          box("Resolved", c.resolved || [], "diff-rm")
        )
      );
      root.appendChild(box("Persistent", c.recurring || [], ""));
    }
  }

  function renderLab(root) {
    const b = state.benchmarks;
    if (!b || !b.runs) return root.appendChild(el("div", { class: "state-box", text: "No benchmark artifacts found." }));
    if (b.message || !Object.keys(b.runs).length) {
      return root.appendChild(el("div", { class: "state-box", text: b.message || "No benchmark artifacts found." }));
    }

    const runBtn = el("button", {
      class: "btn btn-primary",
      text: "Run benchmark now",
      onclick: async (e) => {
        e.target.disabled = true;
        e.target.textContent = "Running 180 cases…";
        try {
          const fresh = await api("/api/benchmarks/run", { method: "POST" });
          b.runs.live_run = fresh;
          state.benchModel = "live_run";
          showToast("Benchmark completed on current checkout.");
          render();
        } catch (err) {
          showToast(`Benchmark failed: ${err.message}`);
          e.target.disabled = false;
          e.target.textContent = "Run benchmark now";
        }
      },
    });

    const toolbar = el("div", { class: "toolbar" },
      el("button", { class: `chip ${state.benchSplit === "heldout" ? "active" : ""}`, "aria-pressed": String(state.benchSplit === "heldout"), text: "Held-out (n=80)", onclick: () => { state.benchSplit = "heldout"; render(); } }),
      el("button", { class: `chip ${state.benchSplit === "dev" ? "active" : ""}`, "aria-pressed": String(state.benchSplit === "dev"), text: "Dev (n=100)", onclick: () => { state.benchSplit = "dev"; render(); } }),
      runBtn
    );

    const modelKeys = ["f101f81", "a05588d", "phase2", ...(b.runs.live_run ? ["live_run"] : [])].filter((k) => b.runs[k] && b.runs[k].splits && b.runs[k].splits[state.benchSplit]);
    const compRows = modelKeys.map((k) => {
      const s = b.runs[k].splits[state.benchSplit];
      const a = s.approval, e = s.evidence, p = s.performance;
      return el("tr", { ...clickableRow(() => { state.benchModel = k; render(); }), class: `clickable ${state.benchModel === k ? "selected" : ""}`, "aria-pressed": String(state.benchModel === k) },
        el("td", { class: "mono", style: "font-weight:600", text: k }),
        el("td", { class: "mono", text: `${(a.accuracy * 100).toFixed(1)}% [${(a.accuracy_ci95[0] * 100).toFixed(0)}–${(a.accuracy_ci95[1] * 100).toFixed(0)}%]` }),
        el("td", { class: "mono", text: `${(a.false_approval_rate * 100).toFixed(1)}% (${a.fp_false_approvals}/${a.expected_blocks})` }),
        el("td", { class: "mono", text: `${(a.false_rejection_rate * 100).toFixed(1)}% (${a.fn_false_rejections}/${a.expected_approvals})` }),
        el("td", { class: "mono", text: e.macro_f1 }),
        el("td", { class: "mono", text: `${(s.requirements.exact_case_rate * 100).toFixed(0)}%` }),
        el("td", { class: "mono", text: `${p.median_ms} / ${p.p95_ms} ms` }),
        el("td", { class: "mono", text: `${p.p95_peak_kib} KiB` })
      );
    });

    root.appendChild(
      el("div", { class: "section" },
        el("div", { class: "section-head" },
          el("h2", { class: "section-title", text: "Deterministic safeguards benchmark (always-approving stub)" }),
          toolbar
        ),
        el("div", { class: "section-body section-body-flush table-wrap" },
          el("table", {},
            el("thead", {}, el("tr", {},
              el("th", { text: "Version" }),
              el("th", { text: "Accuracy [95% CI]" }),
              el("th", { text: "False Approval" }),
              el("th", { text: "False Rejection" }),
              el("th", { text: "Ev. Macro F1" }),
              el("th", { text: "Req Exact" }),
              el("th", { text: "Med / P95" }),
              el("th", { text: "P95 Mem" })
            )),
            el("tbody", {}, compRows)
          )
        )
      )
    );

    const activeRun = b.runs[state.benchModel] || b.runs.phase2 || b.runs[modelKeys[modelKeys.length - 1]];
    if (activeRun && activeRun.splits[state.benchSplit]) {
      const s = activeRun.splits[state.benchSplit];
      const cm = s.evidence.confusion_matrix;
      const expKeys = Object.keys(cm);
      const predKeys = expKeys.length ? Object.keys(cm[expKeys[0]]) : [];
      const cmTable = el("table", { class: "cm-table" },
        el("thead", {}, el("tr", {}, el("th", { text: "exp \\ pred" }), ...predKeys.map((pk) => el("th", { text: pk.replace("_", " ") })))),
        el("tbody", {},
          ...expKeys.map((ek) => el("tr", {},
            el("th", { style: "text-align:left", text: ek.replace("_", " ") }),
            ...predKeys.map((pk) => {
              const v = cm[ek][pk] || 0;
              const cls = v === 0 ? "cm-zero" : ek === pk ? "cm-diag" : "cm-err";
              return el("td", { class: cls, text: v });
            })
          ))
        )
      );

      root.appendChild(
        el("div", { class: "section" },
          el("div", { class: "section-head" },
            el("h2", { class: "section-title", text: `Evidence confusion matrix — ${state.benchModel} (${state.benchSplit})` }),
            el("span", { class: "pill pill-neutral", text: `n=${s.evidence.n_labeled} labeled commands` })
          ),
          el("div", { class: "section-body table-wrap" }, cmTable)
        )
      );

      root.appendChild(
        el("div", { class: "section" },
          el("div", { class: "section-head" }, el("h2", { class: "section-title", text: `Failure examples (${s.failure_count})` })),
          el("div", { class: "section-body" },
            s.failures.length
              ? s.failures.slice(0, 15).map((f) => el("div", { style: "padding:6px 0;border-bottom:1px solid var(--border-subtle);font-size:12.5px" },
                  el("span", { class: "mono", style: "font-weight:600", text: `${f.id} [${f.category}]: ` }),
                  el("span", { text: f.errors.join(" · ") })
                ))
              : el("div", { style: "color:var(--ok-ink);font-size:13px", text: "Zero failures on this split." })
          )
        )
      );
    }
  }

  function renderSettings(root) {
    const s = state.settings;
    if (!s) return root.appendChild(el("div", { class: "state-box", text: "Loading diagnostics…" }));

    const kv = (rows) => el("div", { class: "kv-grid" }, ...rows.flatMap(([k, v]) => [el("div", { class: "kv-key", text: k }), el("div", { class: "kv-val", text: v })]));

    root.appendChild(
      el("div", { class: "two-col" },
        el("div", { class: "section" },
          el("div", { class: "section-head" }, el("h2", { class: "section-title", text: "Provider & Runtime Configuration" })),
          el("div", { class: "section-body" },
            kv([
              ["Offline mode", "Enabled (no network calls)"],
              ["Configured provider", s.provider],
              ["Model", s.model],
              ["GEMINI_API_KEY", s.gemini_key_set ? "configured (hidden)" : "not set"],
              ["MERIDIAN_API_KEY", s.api_key_set ? "configured (hidden)" : "not set"],
              ["MERIDIAN_ENDPOINT", s.endpoint_configured ? "configured (hidden)" : "not set"],
              ["Prompt version", s.prompt_version],
              ["Python runtime", s.python_version.split(" ")[0]],
            ])
          )
        ),
        el("div", { class: "section" },
          el("div", { class: "section-head" }, el("h2", { class: "section-title", text: "Storage & Security Invariants" })),
          el("div", { class: "section-body" },
            kv([
              ["Conversation root", s.base_dir],
              ["History DB path", s.db_path],
              ["History DB size", s.db_exists ? `${s.db_size_bytes.toLocaleString("en-US")} bytes` : "not created"],
              ["Retention (MERIDIAN_KEEP)", s.retention_keep === 0 ? "keep all" : String(s.retention_keep)],
              ["Bind localhost only", String(s.security.bind_localhost_only)],
              ["Command execution disabled", String(s.security.command_execution_disabled)],
              ["XML DTD/ENTITY blocked", String(s.security.xml_dtd_entity_blocked)],
              ["Test DB isolation guard", String(s.security.test_db_isolation_guard)],
              ["Artifact size cap", `${s.security.artifact_size_limit_kib} KiB`],
              ["JUnit XML cap", `${s.security.junit_size_limit_kib} KiB`],
            ])
          )
        )
      )
    );
  }

  function render() {
    const root = document.getElementById("content");
    root.textContent = "";
    if (state.view === "overview") renderOverview(root);
    else if (state.view === "workspace") renderWorkspace(root);
    else if (state.view === "traceability") renderTraceability(root);
    else if (state.view === "evidence") renderEvidence(root);
    else if (state.view === "history") renderHistory(root);
    else if (state.view === "lab") renderLab(root);
    else if (state.view === "settings") renderSettings(root);
  }

  async function init() {
    try {
      const savedTheme = localStorage.getItem("meridian-theme");
      if (savedTheme === "dark" || savedTheme === "light") applyTheme(savedTheme);
    } catch (_) {}

    document.getElementById("theme-toggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme");
      applyTheme(cur === "dark" ? "light" : "dark");
    });
    document.getElementById("menu-toggle").addEventListener("click", (e) => {
      const sb = document.getElementById("sidebar");
      const open = sb.classList.toggle("open");
      e.currentTarget.setAttribute("aria-expanded", String(open));
    });
    document.querySelectorAll(".nav-item").forEach((b) => {
      b.addEventListener("click", guarded(async () => {
        const v = b.dataset.view;
        if (v === "history" && !state.historyData) {
          state.historyData = await api(`/api/history/${encodeURIComponent(state.activeCid)}`);
        } else if (v === "lab" && !state.benchmarks) {
          state.benchmarks = await api("/api/benchmarks");
        } else if (v === "settings" && !state.settings) {
          state.settings = await api("/api/settings");
        }
        switchView(v);
      }));
    });
    document.getElementById("conv-select").addEventListener("change", guarded((e) => selectConversation(e.target.value, true)));
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        document.getElementById("sidebar").classList.remove("open");
        document.getElementById("menu-toggle").setAttribute("aria-expanded", "false");
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey) return; // leave browser shortcuts (Ctrl+1, Ctrl+T) alone
      if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
      const keys = ["overview", "workspace", "traceability", "evidence", "history", "lab", "settings"];
      const idx = Number(e.key) - 1;
      if (idx >= 0 && idx < keys.length) {
        const btn = document.querySelector(`.nav-item[data-view="${keys[idx]}"]`);
        if (btn) btn.click();
      } else if (e.key.toLowerCase() === "t") {
        document.getElementById("theme-toggle").click();
      }
    });

    try {
      const [ov, hist, bench, set] = await Promise.all([
        api("/api/overview"),
        api("/api/history"),
        api("/api/benchmarks"),
        api("/api/settings"),
      ]);
      state.overview = ov;
      state.historyData = hist;
      state.benchmarks = bench;
      state.settings = set;

      const modeBadge = document.getElementById("mode-badge");
      const statusPill = document.getElementById("status-pill");
      if (ov.mode === "demo" || ov.mode === "static_demo") {
        modeBadge.textContent = ov.mode === "static_demo" ? "Static precomputed demo" : "Interactive demo mode";
        if (ov.mode === "demo") {
          statusPill.textContent = "Demo · No API key needed";
          statusPill.className = "pill pill-info";
        }
      }

      const sel = document.getElementById("conv-select");
      sel.textContent = "";
      for (const c of ov.conversations) {
        sel.appendChild(el("option", { value: c.conversation_id, text: `${c.conversation_id}` }));
      }
      if (ov.conversations.length) {
        await selectConversation(ov.conversations[0].conversation_id, false);
        state.historyData = await api(`/api/history/${encodeURIComponent(state.activeCid)}`);
      }
      render();
    } catch (err) {
      document.getElementById("content").replaceChildren(
        el("div", { class: "state-box", style: "color:var(--crit-ink)", text: `Failed to connect to local Meridian server: ${err.message}` })
      );
    }
  }

  init();
})();
