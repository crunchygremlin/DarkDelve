#!/usr/bin/env python3
"""Read-only dashboard for DarkDelve multi-hat playtest reviews."""
from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DB_PATH = PROJECT_ROOT / ".mosan" / "mosan.db"


def db() -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def esc(s) -> str:
    return html.escape(str(s) if s is not None else "")


def list_runs() -> list[dict]:
    con = db()
    try:
        rows = con.execute(
            "SELECT id, text, created FROM nodes WHERE project='darkdelve' "
            "AND kind='playtest-run' ORDER BY created DESC"
        ).fetchall()
        out = []
        for r in rows:
            tags = [t["tag"] for t in con.execute(
                "SELECT tag FROM tags WHERE project='darkdelve' AND node_id=?", (r["id"],)
            ).fetchall()]
            out.append({"id": r["id"], "text": r["text"] or "", "created": r["created"], "tags": tags})
        return out
    finally:
        con.close()


def _tags_for(con, node_id: str) -> list[str]:
    return [r["tag"] for r in con.execute(
        "SELECT tag FROM tags WHERE project='darkdelve' AND node_id=?", (node_id,)
    ).fetchall()]


def reviews_for_run(run: dict) -> list[dict]:
    con = db()
    try:
        rows = con.execute(
            "SELECT id, text, created FROM nodes WHERE project='darkdelve' "
            "AND kind='review' ORDER BY created ASC"
        ).fetchall()
        run_id = run["id"]
        text = run.get("text") or ""
        m = re.search(r"seed\s+(\d+)", text, re.I)
        seed = m.group(1) if m else None
        m2 = re.search(r"(post-fix-\d+|post-fix)", text, re.I)
        pf = m2.group(1).lower() if m2 else None

        out = []
        for r in rows:
            t = r["text"] or ""
            tags = _tags_for(con, r["id"])
            matched = False
            if run_id in t:
                matched = True
            if seed and seed in t:
                if pf:
                    if pf in t.lower() or any(pf in tg.lower() for tg in tags):
                        matched = True
                else:
                    matched = True
            if pf and any(pf in tg.lower() for tg in tags) and seed and seed in t:
                matched = True
            if matched:
                out.append({"id": r["id"], "text": t, "created": r["created"], "tags": tags})
        # de-dup
        seen = set()
        uniq = []
        for r in out:
            if r["id"] not in seen:
                seen.add(r["id"])
                uniq.append(r)
        return uniq
    finally:
        con.close()


def proposals_recent(limit: int = 20) -> list[dict]:
    con = db()
    try:
        rows = con.execute(
            "SELECT id, status, text, body, created FROM nodes "
            "WHERE project='darkdelve' AND kind='proposal' ORDER BY created DESC LIMIT ?",
            (limit,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            body = {}
            try:
                body = json.loads(r["body"] or "{}")
            except Exception:
                body = {}
            d["target"] = body.get("target") or ""
            d["reason"] = body.get("reason") or r["text"] or ""
            d["result"] = body.get("result") or ""
            d["change"] = body.get("change") or ""
            out.append(d)
        return out
    finally:
        con.close()


def closeouts_recent(limit: int = 10) -> list[dict]:
    con = db()
    try:
        rows = con.execute(
            "SELECT id, text, created FROM nodes WHERE project='darkdelve' "
            "AND kind='closeout' ORDER BY created DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def hat_name(tags: list[str], text: str) -> str:
    for t in tags:
        if t.startswith("hat:"):
            return t[4:].replace("-", " ").title()
    m = re.search(r"Persona\s+([^()]+?)\s*\(hat:([^)]+)\)", text)
    if m:
        return m.group(1).strip()
    return "Reviewer"


def clean_review_text(text: str) -> str:
    t = text
    t = re.sub(r"\s*\(run\s+n_[a-z0-9_]+\)", "", t)
    t = re.sub(r"\brun\s+n_[a-z0-9_]+\b", "this run", t)
    t = re.sub(r"\s*n_[a-z0-9_]+\s*\(([^)]+)\)", r" (\1)", t)
    t = re.sub(r"\bn_[a-z0-9_]+\b", "", t)
    # Proposal pointer ids are traceability only; hide them from the page.
    t = re.sub(r"\s*\(mosan:\s*p_[a-z0-9_]+\)", "", t)
    t = re.sub(r"\bp_[a-z0-9_]+\b", "", t)
    t = re.sub(r"playtest:[^\s,)]+", "this playtest", t)
    t = re.sub(r"\s{2,}", " ", t).strip()
    t = re.sub(r"\s+\.", ".", t)
    t = re.sub(r"\(\s*\)", "", t)
    return t


def group_summary_notes(limit: int = 5) -> list[dict]:
    """Human-friendly group summary notes (tagged summary/group)."""
    con = db()
    try:
        rows = con.execute(
            "SELECT n.id, n.text, n.created FROM nodes n "
            "JOIN tags t ON t.node_id = n.id AND t.project = n.project "
            "WHERE n.project='darkdelve' AND n.kind='note' "
            "AND t.tag IN ('summary','group') "
            "GROUP BY n.id ORDER BY n.created DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        con.close()


def format_review_body(text: str) -> str:
    t = clean_review_text(text)
    m = re.match(r"^(Persona\s+[^.]+?\.)\s*(.*)$", t, re.DOTALL)
    parts = []
    if m:
        header = m.group(1)
        header = re.sub(r"\s*review of this playtest\s*", "", header)
        parts.append(f"<p class='lead'>{esc(header)}</p>")
        body = m.group(2).strip()
    else:
        body = t

    markers = ["Good:", "Weak:", "Bad:", "Better than prior round:", "Evidence:", "To improve:",
               "P0:", "P1:", "P2:", "Scope cut:", "Small change:", "Dream-alignment", "Fun"]
    for mk in markers:
        body = body.replace(" " + mk, "\n" + mk)
        body = body.replace(". " + mk, ".\n" + mk)
    lines = [ln.strip() for ln in body.split("\n") if ln.strip()]
    if not lines:
        lines = [body]
    for ln in lines:
        formatted = esc(ln)
        for mk in markers:
            formatted = formatted.replace(esc(mk), f"<strong>{esc(mk)}</strong>")
        formatted = re.sub(r"\b(\d+/\d+)\b", r"<span class='score'>\1</span>", formatted)
        parts.append(f"<p>{formatted}</p>")
    return "".join(parts)


def render_page(run_id: str | None) -> str:
    runs = list_runs()
    if not run_id and runs:
        run_id = runs[0]["id"]
    selected = next((r for r in runs if r["id"] == run_id), None)
    revs = reviews_for_run(selected) if selected else []

    by_hat: dict[str, list[dict]] = {}
    for r in revs:
        hat = "unknown"
        for t in r["tags"]:
            if t.startswith("hat:"):
                hat = t[4:]
        by_hat.setdefault(hat, []).append(r)

    meta_reviews = by_hat.pop("review-reviewer", [])
    integrator = by_hat.pop("integration-expert", [])
    lead = by_hat.pop("playtest-lead", [])
    game_reviews = by_hat

    parts = []
    parts.append("""<!doctype html>
<html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DarkDelve Playtest Reviews</title>
<style>
:root{
  --bg:#121317; --surface:#1b1d24; --surface2:#23262f;
  --text:#e6e6e6; --muted:#a8adb8; --border:#333845;
  --accent:#7cc7ff; --good:#7ee2a8; --warn:#f2c97d; --bad:#f29a9a;
}
*{box-sizing:border-box}
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;max-width:1100px;margin:0 auto;padding:1.5rem;color:var(--text);background:var(--bg);line-height:1.5}
h1{margin:0 0 .25rem 0;font-size:1.8rem}
h2{margin:2rem 0 .75rem 0;font-size:1.25rem;color:var(--accent);border-bottom:1px solid var(--border);padding-bottom:.4rem}
h3{margin:.2rem 0 .6rem 0;font-size:1.05rem;color:#fff}
p{margin:.45rem 0}
.lead{color:var(--muted);font-size:.95rem}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:1rem 1.1rem;margin:.85rem 0}
.card.soft{background:var(--surface2)}
.row{display:flex;gap:.75rem;align-items:center;flex-wrap:wrap}
.muted{color:var(--muted);font-size:.9rem}
.pill{display:inline-block;padding:.15rem .6rem;border-radius:999px;background:#2a3140;border:1px solid #3a4358;color:#cfe3ff;font-size:.8rem;margin-right:.35rem}
.score{display:inline-block;padding:0 .35rem;border-radius:4px;background:#2f3a2f;color:var(--good);font-weight:700}
select,button{background:#232833;color:var(--text);border:1px solid #3a4252;border-radius:6px;padding:.45rem .7rem;font-size:.95rem}
button{cursor:pointer}
button:hover{background:#2c3442}
label{color:var(--muted)}
.review-body p{margin:.4rem 0}
.empty{color:var(--muted);font-style:italic}
.topbar{margin-bottom:1rem}
.status-applied{color:var(--good);font-weight:700}
.status-rejected{color:var(--bad);font-weight:700}
.status-deferred{color:var(--warn);font-weight:700}
a{color:var(--accent)}
.small{font-size:.85rem}
</style></head><body>""")

    parts.append("<div class='topbar'>")
    parts.append("<h1>DarkDelve Playtest Reviews</h1>")
    parts.append("<p class='muted'>This page reads playtest notes from Mosan and shows them in plain text. It does not change any data.</p>")
    parts.append("</div>")

    parts.append("""<div class='card soft row'>
      <label>Playtest run:
        <select name='run' onchange="location.href='?run='+encodeURIComponent(this.value)">""")
    for r in runs:
        sel = " selected" if r["id"] == run_id else ""
        txt = (r["text"] or "")
        sm = re.search(r"seed\s+(\d+)", txt, re.I)
        dm = re.search(r"depth\s+(\d+)", txt, re.I)
        tm = re.search(r"(\d+)\s+turns", txt, re.I)
        km = re.search(r"(\d+)\s+kills", txt, re.I)
        died = bool(re.search(r"\)\s*died\b", txt, re.I))
        outcome = "died" if died else "survived"
        label = f"Seed {sm.group(1) if sm else '?'} — {outcome}"
        if tm: label += f", {tm.group(1)} turns"
        if dm: label += f", depth {dm.group(1)}"
        if km: label += f", {km.group(1)} kills"
        parts.append(f"<option value='{esc(r['id'])}'{sel}>{esc(label)}</option>")
    parts.append("""</select></label>
      <button onclick="location.href='/'">Refresh (latest)</button>
      <label><input type='checkbox' id='auto' onchange='toggleAuto()'> Auto-refresh</label>
      <select id='ival' onchange='toggleAuto()'>
        <option value='10'>every 10 s</option>
        <option value='30' selected>every 30 s</option>
        <option value='60'>every 60 s</option>
      </select>
      <span id='countdown' class='muted'></span>
    </div>
    <script>
      let timer=null, remaining=0;
      function toggleAuto(){
        const cb=document.getElementById('auto');
        if(cb.checked){
          remaining=parseInt(document.getElementById('ival').value);
          if(timer) clearInterval(timer);
          document.getElementById('countdown').textContent='Next refresh in '+remaining+' s';
          timer=setInterval(()=>{remaining--;document.getElementById('countdown').textContent='Next refresh in '+remaining+' s';if(remaining<=0){clearInterval(timer);location.href='/';}},1000);
        }else{
          if(timer){clearInterval(timer);timer=null;}
          document.getElementById('countdown').textContent='';
        }
      }
    </script>""")

    if selected:
        parts.append("<h2>Playtest run</h2>")
        parts.append("<div class='card'>")
        txt = selected["text"] or ""
        sm = re.search(r"seed\s+(\d+)", txt, re.I)
        dm = re.search(r"depth\s+(\d+)", txt, re.I)
        tm = re.search(r"(\d+)\s+turns", txt, re.I)
        km = re.search(r"(\d+)\s+kills", txt, re.I)
        lm = re.search(r"level\s+(\d+)", txt, re.I)
        pm = re.search(r"power\s+(\d+)", txt, re.I)
        died = bool(re.search(r"\)\s*died\b", txt, re.I))
        outcome = "The player died." if died else "The player survived the turn limit."
        parts.append("<h3>Summary</h3>")
        parts.append(f"<p>{esc(outcome)}</p>")
        facts = []
        if sm: facts.append(("Seed", sm.group(1)))
        if tm: facts.append(("Turns", tm.group(1)))
        if dm: facts.append(("Depth reached", dm.group(1)))
        if km: facts.append(("Kills", km.group(1)))
        if lm: facts.append(("Player level", lm.group(1)))
        if pm: facts.append(("Power", pm.group(1)))
        if facts:
            parts.append("<p>" + " &nbsp;·&nbsp; ".join(f"<span class='pill'>{esc(k)}: {esc(v)}</span>" for k,v in facts) + "</p>")
        clean = clean_review_text(txt)
        parts.append(f"<p class='muted small'>{esc(clean)}</p>")

        # Playtest lead call on a new run (and why)
        lead_reviews = [r for r in revs if any(t == 'hat:playtest-lead' for t in r['tags'])]
        if lead_reviews:
            lr = lead_reviews[0]
            parts.append("<h3 style='margin-top:1rem'>Playtest lead: new run?</h3>")
            parts.append(f"<p>{esc(clean_review_text(lr['text']))}</p>")

        # Accepted proposals added at the end of this run
        accepted = [p for p in proposals_recent(50)
                    if (p.get('status') or '').lower() == 'applied']
        if accepted:
            parts.append("<h3 style='margin-top:1rem'>Accepted proposals added this run</h3>")
            parts.append("<ul>")
            for p in accepted:
                parts.append(f"<li><strong>{esc(p.get('target') or '(no target)')}</strong> — {esc(clean_review_text(p.get('result') or p.get('reason') or ''))}</li>")
            parts.append("</ul>")
        else:
            parts.append("<p class='muted small'>No accepted proposals added this run.</p>")
        parts.append("</div>")

    parts.append("<h2>Multi-hat reviews</h2>")
    if not game_reviews:
        parts.append("<p class='empty'>No persona reviews found for this run.</p>")
    else:
        order = ["newcomer", "veteran", "dreamer", "deadline-developer", "perfectionist", "ui-developer", "slop-coder", "youtuber", "inventor"]
        hats = [h for h in order if h in game_reviews] + [h for h in sorted(game_reviews) if h not in order]
        for hat in hats:
            for r in game_reviews[hat]:
                parts.append("<div class='card'>")
                title = hat_name(r["tags"], r["text"])
                parts.append(f"<h3>{esc(title)}</h3>")
                parts.append("<div class='review-body'>")
                parts.append(format_review_body(r["text"]))
                parts.append("</div>")
                parts.append(f"<p class='muted small'>Recorded: {esc(r['created'][:19].replace('T',' '))} UTC</p>")
                parts.append("</div>")

    parts.append("<h2>Reviewer review (quality check)</h2>")
    if not meta_reviews:
        parts.append("<p class='empty'>No reviewer quality check for this run.</p>")
    for r in meta_reviews:
        parts.append("<div class='card'>")
        parts.append("<h3>Review Reviewer</h3>")
        parts.append("<div class='review-body'>")
        parts.append(format_review_body(r["text"]))
        parts.append("</div>")
        parts.append(f"<p class='muted small'>Recorded: {esc(r['created'][:19].replace('T',' '))} UTC</p>")
        parts.append("</div>")

    parts.append("<h2>Integrator calls</h2>")
    if not integrator:
        parts.append("<p class='empty'>No integrator review for this run.</p>")
    for r in integrator:
        parts.append("<div class='card'>")
        parts.append("<h3>Integration Expert</h3>")
        parts.append("<div class='review-body'>")
        parts.append(format_review_body(r["text"]))
        parts.append("</div>")
        parts.append(f"<p class='muted small'>Recorded: {esc(r['created'][:19].replace('T',' '))} UTC</p>")
        parts.append("</div>")

    parts.append("<h2>Playtest lead: new run needed?</h2>")
    if not lead:
        parts.append("<p class='empty'>No playtest-lead decision for this run.</p>")
    for r in lead:
        parts.append("<div class='card'>")
        parts.append("<h3>Playtest Lead</h3>")
        parts.append("<div class='review-body'>")
        parts.append(format_review_body(r["text"]))
        parts.append("</div>")
        parts.append(f"<p class='muted small'>Recorded: {esc(r['created'][:19].replace('T',' '))} UTC</p>")
        parts.append("</div>")

    parts.append("<h2>What was added or decided</h2>")
    summaries = group_summary_notes(5)
    for s in summaries:
        parts.append("<div class='card'>")
        parts.append("<p><strong>Summary</strong></p>")
        parts.append(f"<p>{esc(clean_review_text(s.get('text') or ''))}</p>")
        parts.append(f"<p class='muted small'>Recorded: {esc((s.get('created') or '')[:19].replace('T',' '))} UTC</p>")
        parts.append("</div>")
    props = proposals_recent(25)
    if not props:
        parts.append("<p class='empty'>No proposals.</p>")
    for p in props:
        status = (p.get("status") or "").lower()
        cls = f"status-{status}" if status in ("applied", "rejected", "deferred") else ""
        parts.append("<div class='card'>")
        parts.append(f"<p><span class='{cls}'>{esc(status.upper() or 'PROPOSAL')}</span> &nbsp; <strong>{esc(p.get('target') or '(no target)')}</strong></p>")
        reason = clean_review_text(p.get("reason") or "")
        result = clean_review_text(p.get("result") or "")
        change = clean_review_text(p.get("change") or "")
        if reason:
            parts.append(f"<p>{esc(reason)}</p>")
        if change and change != reason:
            parts.append(f"<p class='muted'><strong>Change:</strong> {esc(change)}</p>")
        if result:
            parts.append(f"<p class='muted'><strong>Result:</strong> {esc(result)}</p>")
        parts.append(f"<p class='muted small'>Recorded: {esc((p.get('created') or '')[:19].replace('T',' '))} UTC</p>")
        parts.append("</div>")

    parts.append("<h2>Recent closeouts</h2>")
    for c in closeouts_recent(6):
        parts.append("<div class='card'>")
        parts.append(f"<p>{esc(clean_review_text(c.get('text') or ''))}</p>")
        parts.append(f"<p class='muted small'>Recorded: {esc((c.get('created') or '')[:19].replace('T',' '))} UTC</p>")
        parts.append("</div>")

    parts.append("<p class='muted small' style='margin-top:2rem'>Source: DarkDelve Mosan database (read only).</p>")
    parts.append("</body></html>")
    return "".join(parts)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        qs = parse_qs(urlparse(self.path).query)
        run_id = (qs.get("run") or [None])[0]
        body = render_page(run_id).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    args = ap.parse_args(argv)
    httpd = HTTPServer((args.host, args.port), Handler)
    print(f"Review dashboard on http://{args.host}:{httpd.server_address[1]}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("shutting down", flush=True)
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
