"""Build a local snapshot. No server, remote assets, API keys or model calls."""

import os
import sys
from html import escape
from pathlib import Path

from meridian.discovery.brain_locator import list_conversations
from meridian.persistence.store import compare, get_history
from meridian.report import HEAD, build, fragment
from meridian.review.inspection import scan


def history(cid, hashes):
    records = get_history(cid, limit=30)
    content = "<h2>Review history</h2>"
    if not records:
        return content + "<p>No saved reviews for this conversation.</p>"
    content += "<p>Newest first. Historical verdicts apply only to their saved inputs.</p>"
    for index, r in enumerate(records):
        content += f"<details><summary>{escape(r.timestamp[:19])} UTC / {escape(r.status)} / {len(r.issues)} findings</summary><p>{escape(r.summary)}</p>"
        match = (
            "Same artifact bytes"
            if r.fingerprints and r.fingerprints == hashes
            else "Different or unknown artifact bytes"
        )
        content += f"<small>{match} / schema {r.version}</small>"
        for issue in r.issues:
            content += "<p>" + escape(issue["text"]) + "</p>"
        if index + 1 < len(records):
            old = records[index + 1]
            content += f"<table><tr><th></th><th>Previous</th><th>Selected</th></tr><tr><td>Verdict</td><td>{escape(old.status)}</td><td>{escape(r.status)}</td></tr><tr><td>Findings</td><td>{len(old.issues)}</td><td>{len(r.issues)}</td></tr></table>"
            content += f"<h3>Changes since review #{old.id}</h3>"
            for label, items in compare(r, old).items():
                content += (
                    f"<p>{label.title()} ({len(items)}) · {escape(', '.join(items) or '—')}</p>"
                )
        content += "</details>"
    if len(records) > 1:
        content += (
            f"<h3>Finding trend across {len(records)} reviews</h3><p>Oldest to newest · "
            + " → ".join(str(len(r.issues)) for r in reversed(records))
            + "</p>"
        )
    return content


def dashboard(root: Path | None):
    buttons = []
    panels = []
    for i, conv in enumerate(list_conversations(root)):
        result = scan(conv.brain_dir)
        name = escape(conv.conversation_id)
        title = ""
        if conv.implementation_plan_path and "implementation_plan.md" in result.fingerprints:
            try:
                with conv.implementation_plan_path.open(encoding="utf-8-sig") as stream:
                    title = escape(stream.readline(96).strip("# \r\n"))
            except (OSError, UnicodeError):
                pass
        buttons.append(
            f'<button aria-controls="c{i}">{title or name}<small>{name} · {3 - len(result.missing_or_unreadable)} of 3 artifacts · {len(result.issues)} findings</small></button>'
        )
        panels.append(
            f'<article hidden id="c{i}">'
            + fragment(build(result))
            + history(conv.conversation_id, result.fingerprints)
            + "</article>"
        )
    provider = escape(os.getenv("MERIDIAN_LLM_PROVIDER", "gemini"))
    return (
        HEAD
        + f"""<h3>Meridian / Local inspection</h3>
    <main><aside><label for="filter">Conversations ({len(buttons)})</label>
    <input type="search" id="filter" placeholder="Filter by title or ID" autocomplete="off">
    {"".join(buttons)}</aside><section><p id="empty">No conversations found. Check the folder or search.</p>
    {"".join(panels)}<details><summary>Configuration</summary>
    Python {sys.version.split()[0]} · Configured provider {provider} · Snapshot only · No model requests · 512 KiB per artifact</details></section></main>
    """
        + """<script>
    const buttons=[...document.querySelectorAll('aside button')];
    const filter=document.querySelector('#filter');
    function select(active){
      for(const b of buttons){
        b.setAttribute('aria-current',b===active);
        document.getElementById(b.getAttribute('aria-controls')).hidden=b!==active;
      }
      document.querySelector('#empty').hidden=!!active;
    }
    for(const b of buttons)b.onclick=()=>select(b);
    filter.oninput=()=>{
      for(const b of buttons)b.hidden=!b.textContent.toLowerCase().includes(filter.value.toLowerCase());
      select(buttons.find(b=>!b.hidden));
    };
    select(buttons[0]);
    </script></body></html>"""
    )
