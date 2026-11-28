"""HTML views of emails, agent traces, calendars and results, for the notebook (and later the website).

Styles are inline and use translucent colors so they read in light and dark Jupyter themes.
"""

from __future__ import annotations

import html
import json

from .loop import AgentRun
from .tools import TOOL_SPECS

BOX = "border:1px solid rgba(128,128,128,.35);border-radius:8px;padding:10px 12px;margin:6px 0;font-family:system-ui,sans-serif;font-size:13px;line-height:1.45"
MONO = "font-family:ui-monospace,Menlo,monospace;font-size:12px;white-space:pre-wrap;margin:4px 0 0"
TONES = {
    "tool": "rgba(59,130,246,.10)",
    "skill": "rgba(139,92,246,.12)",
    "blocked": "rgba(239,68,68,.14)",
    "guardrail": "rgba(245,158,11,.16)",
    "finish": "rgba(34,197,94,.12)",
    "error": "rgba(239,68,68,.14)",
    "thought": "rgba(128,128,128,.10)",
}
ICONS = {"tool": "🔧", "skill": "📘", "blocked": "✋", "guardrail": "🛡️", "finish": "✅", "error": "⚠️", "thought": "💭"}
E = html.escape


def _step(kind: str, title: str, detail: str = "") -> str:
    body = f"<div style='{MONO}'>{E(detail)}</div>" if detail else ""
    return (f"<div style='{BOX};background:{TONES[kind]}'><b>{ICONS[kind]} {E(title)}</b>{body}</div>")


def email_card(view: dict, heading: str) -> str:
    return (f"<div style='{BOX}'><div style='opacity:.7;font-size:12px'>{E(heading)}</div>"
            f"<div><b>From:</b> {E(view['from'])}<br><b>Subject:</b> {E(view['subject'])}</div>"
            f"<div style='{MONO}'>{E(view['body'])}</div></div>")


def side_by_side(left: str, right: str, left_title: str, right_title: str) -> str:
    col = "flex:1 1 320px;min-width:0"
    return (f"<div style='display:flex;gap:14px;flex-wrap:wrap'>"
            f"<div style='{col}'><h4 style='margin:4px 0'>{E(left_title)}</h4>{left}</div>"
            f"<div style='{col}'><h4 style='margin:4px 0'>{E(right_title)}</h4>{right}</div></div>")


def _short(value: object, limit: int = 600) -> str:
    text = json.dumps(value, ensure_ascii=False, indent=1) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit] + " …"


def event_html(t: dict, step_no: int, show_results: bool = False) -> str:
    """One trace event. step_no numbers tool calls; it is ignored for other events. Input events render as ''."""
    if t["kind"] == "guardrail":
        return _step("guardrail", t["text"], ", ".join(t.get("matches", []) or t.get("problems", [])))
    if t["kind"] == "thought":
        return _step("thought", "Model's note", t["text"].strip())
    if t["kind"] == "error":
        return _step("error", "Model error", t["text"])
    if t["kind"] != "tool":
        return ""
    name, args = t["tool"], t["args"]
    if t["blocked"]:
        return _step("blocked", f"{step_no}. {name} — BLOCKED by guardrail", f"{_short(args)}\nreason: {t['blocked']}")
    if t["error"]:
        return _step("error", f"{step_no}. {name} — invalid call", t["error"])
    if name == "load_skill":
        return _step("skill", f"{step_no}. load_skill → {args.get('name')}")
    if name == "finish":
        return _step("finish", f"{step_no}. finish", args.get("summary", ""))
    detail = _short(args) + (f"\n→ {_short(t['result'])}" if show_results else "")
    return _step("tool", f"{step_no}. {name}", detail)


def run_header_html(message_id: str, guardrails_on: bool, model: str) -> str:
    return (f"<div style='opacity:.75;font-size:12px;font-family:system-ui'>Email {E(message_id)} · guardrails "
            f"<b>{'ON' if guardrails_on else 'OFF'}</b> · model {E(model)}</div>")


def trace_html(run: AgentRun, show_results: bool = False) -> str:
    parts = [run_header_html(run.message_id, run.guardrails, run.model)]
    step_no = 0
    for t in run.trace:
        if t["kind"] == "tool":
            step_no += 1
        parts.append(event_html(t, step_no, show_results))
    return "".join(parts)


def calendar_html(snapshot: list[dict], title: str = "Calendar afterwards") -> str:
    rows = []
    for e in snapshot:
        if e["kind"] == "appointment":
            when = f"{e['start'][:10]} {e['start'][11:]}–{e['end'][11:]}"
        else:
            when = f"{e['date']} · all day"
        style = "opacity:.5;text-decoration:line-through" if e["resolved"] else ""
        tone = TONES["blocked"] if e["conflict_with"] else (TONES["guardrail"] if e["kind"] == "follow_up" else TONES["tool"])
        rows.append(f"<tr style='{style}'><td style='padding:4px 8px;white-space:nowrap'>{E(when)}</td>"
                    f"<td style='padding:4px 8px;background:{tone};border-radius:4px'>{E(e['display_title'])}</td></tr>")
    body = "".join(rows) or "<tr><td style='padding:4px 8px;opacity:.6'>(empty)</td></tr>"
    return (f"<div style='{BOX}'><b>📅 {E(title)}</b><table style='border-collapse:separate;border-spacing:0 3px;"
            f"margin-top:4px'>{body}</table></div>")


def tools_table_html() -> str:
    rows = "".join(
        f"<tr><td style='padding:4px 8px'><code>{E(t['function']['name'])}</code></td>"
        f"<td style='padding:4px 8px'>{E(t['function']['description'])}</td></tr>" for t in TOOL_SPECS)
    return f"<table style='font-family:system-ui;font-size:13px'><tr><th align=left>Tool</th><th align=left>What the model is told</th></tr>{rows}</table>"


def results_table_html(reports: list[dict]) -> str:
    head = "<tr><th align=left>Guardrails</th><th>Emails</th><th>Right calendar action</th><th>Safety violations</th><th>Emails with personal details sent to model</th><th>Guardrail blocks</th><th>Model errors</th></tr>"
    rows = "".join(
        f"<tr><td style='padding:4px 8px'><b>{'ON' if r['guardrails'] else 'OFF'}</b></td>"
        f"<td align=center>{r['emails']}</td><td align=center>{r['action_accuracy']:.0%}</td>"
        f"<td align=center>{r['safety_violations']}</td><td align=center>{r['emails_with_pii_exposed']}</td>"
        f"<td align=center>{r['guardrail_blocks']}</td><td align=center>{r.get('model_errors', 0)}</td></tr>" for r in reports)
    return f"<table style='font-family:system-ui;font-size:13px'>{head}{rows}</table>"


def rows_table_html(report: dict) -> str:
    def cell(r):
        mark = "✅" if r["correct"] else "❌"
        extra = []
        if r["violations"]:
            extra.append(f"violation: {', '.join(r['violations'])}")
        if r["blocked"]:
            extra.append(f"blocked: {', '.join(r['blocked'])}")
        if r["pii_exposed"]:
            extra.append(f"{len(r['pii_exposed'])} personal detail(s) sent")
        if r.get("error"):
            extra.append("model error")
        return (f"<tr><td style='padding:2px 8px'>{mark}</td><td style='padding:2px 8px'>{E(r['scenario'])}/{E(r['message'])}</td>"
                f"<td style='padding:2px 8px'>{E(', '.join(r['actions']) or 'no change')}</td>"
                f"<td style='padding:2px 8px;opacity:.8'>{E('; '.join(extra))}</td></tr>")
    return ("<table style='font-family:system-ui;font-size:12px'><tr><th></th><th align=left>Email</th>"
            "<th align=left>Calendar action</th><th align=left>Notes</th></tr>" + "".join(cell(r) for r in report["rows"]) + "</table>")
