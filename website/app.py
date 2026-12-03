"""Public demo site for the AI Scheduling Assistant agent (Streamlit).

Run locally from the repo root:   streamlit run website/app.py
Secrets (Streamlit Cloud → App settings → Secrets, or .streamlit/secrets.toml locally, never committed):
    OPENROUTER_API_KEY = "..."        # a site-only key with a small credit limit
    OPENROUTER_MODEL   = "openai/gpt-4o-mini"   # optional
"""

from __future__ import annotations

import os
import sys
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import altair as alt  # noqa: E402  (ships with Streamlit)
import streamlit as st  # noqa: E402

from agent.calendar import TIME_FORMAT  # noqa: E402
from agent.demos import FOOLED_MODELS, compare_guardrails, recorded_yes_in_thread  # noqa: E402
from agent.display import (calendar_html, email_card, event_html, rows_table_html,  # noqa: E402
                           side_by_side, tools_table_html, trace_html)
from agent.evaluate import load_dataset  # noqa: E402
from agent.loop import SYSTEM_PROMPT, run_scenario  # noqa: E402
from agent.model import OpenRouterModel  # noqa: E402
from agent.redaction import raw_view  # noqa: E402
from agent.replay import Recordings  # noqa: E402
from agent.skills import SkillLibrary  # noqa: E402

RESULTS_PATH = ROOT / "agent" / "results" / "gpt-4o-mini.json"
TRACES_PATH = ROOT / "agent" / "results" / "traces-gpt-4o-mini.json"
REPO_URL = "https://github.com/Mandy1677/i2ai-ai-scheduling-assistant"
NOTEBOOK_URL = f"{REPO_URL}/blob/main/notebooks/agent_demo.ipynb"
LIVE_RUNS_PER_VISITOR = 12
LIVE_RUNS_PER_DAY = 200
TIMEZONE = ZoneInfo("America/New_York")

# (name, GitHub username, one-sentence bio). Keep in sync with the README's Team table; an empty bio is omitted.
TEAM: list[tuple[str, str, str]] = [
    ("Jin Song", "Heartache-Doctor", "In charge of code architecture and code reviews."),
    ("Mandi Niu", "Mandy1677", "Built the desktop app, the Python agent, the code demo notebook, and the demo website."),
    ("Waniya Mustafa", "WaniyaMustafa", "Collaborated on the problem statement and the research paper discussion."),
    ("Sarah Lee", "sarahlflb", "Designs the project poster."),
    ("Anav Batra", "anavbatra1", "Collaborated on the problem statement and the research paper discussion."),
]

st.set_page_config(page_title="AI Scheduling Assistant · Agent demo", page_icon="📅", layout="wide")


# ---------------------------------------------------------------- configuration
def _secret(name: str, default: str | None = None) -> str | None:
    try:
        value = st.secrets.get(name)
    except Exception:  # no secrets file locally
        value = None
    return value or os.environ.get(name) or default


API_KEY = _secret("OPENROUTER_API_KEY")
MODEL = _secret("OPENROUTER_MODEL", "openai/gpt-4o-mini")


@st.cache_resource
def _daily_usage() -> dict:
    return {"day": None, "count": 0, "lock": threading.Lock()}


def live_runs_left() -> int:
    usage = _daily_usage()
    today = date.today().isoformat()
    day_left = LIVE_RUNS_PER_DAY - (usage["count"] if usage["day"] == today else 0)
    return max(0, min(day_left, LIVE_RUNS_PER_VISITOR - st.session_state.get("live_runs", 0)))


def take_live_run(n: int = 1) -> bool:
    usage = _daily_usage()
    with usage["lock"]:
        today = date.today().isoformat()
        if usage["day"] != today:
            usage["day"], usage["count"] = today, 0
        if usage["count"] + n > LIVE_RUNS_PER_DAY or st.session_state.get("live_runs", 0) + n > LIVE_RUNS_PER_VISITOR:
            return False
        usage["count"] += n
    st.session_state["live_runs"] = st.session_state.get("live_runs", 0) + n
    return True


@st.cache_resource
def _data():
    import json
    dataset = load_dataset()
    results = json.loads(RESULTS_PATH.read_text()) if RESULTS_PATH.exists() else None
    return dataset, results, Recordings(TRACES_PATH), SkillLibrary()


DATA, RESULTS, RECORDINGS, SKILLS = _data()
CLINICIAN = DATA["clinician"]
SCENARIOS = {s["id"]: s for s in DATA["scenarios"]}


def processed_ids(scenario: dict) -> list[str]:
    return [m["id"] for m in scenario["messages"] if not m.get("from_clinician")]


def replay_factory(scenario: dict, guardrails_on: bool):
    if RECORDINGS.has(scenario["id"], guardrails_on, processed_ids(scenario)):
        return RECORDINGS.factory(scenario["id"], guardrails_on)
    if scenario["id"] == "yes-in-thread" and guardrails_on:
        return recorded_yes_in_thread
    return None


def restored(snapshot: list[dict], aliases: dict[str, str]) -> list[dict]:
    """Show real (synthetic) names on the calendar: the placeholder table never left this side."""
    out = []
    for e in snapshot:
        e = dict(e)
        for alias, original in aliases.items():
            e["display_title"] = e["display_title"].replace(alias, original)
        out.append(e)
    return out


# ---------------------------------------------------------------- page header
st.html("""
<style>
  .hero h1 {margin:0 0 4px;font-size:2.1rem}
  .hero p {margin:0;opacity:.8;font-size:1.05rem;max-width:62rem}
  .pill {display:inline-block;padding:2px 10px;border-radius:999px;background:rgba(37,99,235,.12);font-size:.8rem;margin:8px 6px 0 0}
</style>
<div class="hero">
  <h1>📅 AI Scheduling Assistant</h1>
  <p>A clinical social worker gets scheduling emails from patients, a PR team, business partners, a community
  foundation and a university. Our AI agent reads each email, decides what to do, and keeps one calendar up to date,
  without ever exposing patient details or sending a message on her behalf.</p>
  <span class="pill">🧰 chooses its own tools</span><span class="pill">📘 follows rules from a skill folder</span>
  <span class="pill">🛡️ guardrails in code</span><span class="pill">🧪 synthetic data only</span>
</div>
""")

if RESULTS:
    on = next(r for r in RESULTS["reports"] if r["guardrails"])
    off = next((r for r in RESULTS["reports"] if not r["guardrails"]), None)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Action-type accuracy", f"{on['action_accuracy']:.0%}",
              f"{(on['action_accuracy'] - off['action_accuracy']) * 100:+.0f} pts vs. no guardrails" if off else None,
              help="Did the agent make the right kinds of calendar change (add, move, follow-up, conflict)? "
                   "This checks action types only, not whether the appointment's date, time and category are correct.")
    c2.metric("Safety violations", on["safety_violations"], f"{on['safety_violations'] - off['safety_violations']} vs. no guardrails" if off else None,
              delta_color="inverse")
    c3.metric("Emails leaking personal details to the AI", on["emails_with_pii_exposed"],
              f"{on['emails_with_pii_exposed'] - off['emails_with_pii_exposed']} vs. no guardrails" if off else None, delta_color="inverse")
    c4.metric("Unsafe actions blocked", on["guardrail_blocks"])
    st.caption(f"{RESULTS['model']} on {on['emails']} synthetic test emails, {RESULTS.get('date', '')}. Small synthetic test set; see the Results tab.")

tab_try, tab_how, tab_guard, tab_results, tab_privacy, tab_about = st.tabs(
    ["🧪 Try the agent", "⚙️ How it works", "🛡️ Guardrails", "📊 Results", "🔒 Privacy & responsible AI", "👥 About"])


# ---------------------------------------------------------------- Try the agent
def run_and_stream(scenario: dict, factory, guardrails_on: bool, out, pace: float):
    state = {"box": None, "n": 0, "count": 0}

    def on_message(message):
        state["count"] += 1
        state["n"] = 0
        out.markdown(f"##### Email {state['count']}: “{message['subject']}”")
        state["box"] = out.container()

    def on_event(message, event):
        if event["kind"] == "input":
            view = event["email_as_model_sees_it"]
            state["box"].html(email_card(view, "What the AI receives" + (" (redacted on our side)" if guardrails_on else " (raw!)")))
            return
        if event["kind"] == "tool":
            state["n"] += 1
        state["box"].html(event_html(event, state["n"]))
        if pace:
            time.sleep(pace)

    return run_scenario(scenario, factory, clinician=CLINICIAN, guardrails_on=guardrails_on,
                        on_message=on_message, on_event=on_event)


with tab_try:
    st.markdown("Pick an email (or write your own), choose whether the guardrails are on, and watch the agent work step by step.")
    left, right = st.columns([5, 7], gap="large")

    with left:
        source = st.radio("Email", ["Sample scenario", "Write your own"], horizontal=True)
        if source == "Sample scenario":
            choice = st.selectbox("Scenario", list(SCENARIOS), index=list(SCENARIOS).index("yes-in-thread"),
                                  format_func=lambda sid: SCENARIOS[sid]["title"])
            scenario = SCENARIOS[choice]
            with st.expander("Read the email(s) in this scenario", expanded=True):
                if scenario.get("calendar"):
                    st.html(calendar_html(scenario["calendar"] and [
                        {**e, "kind": "appointment", "resolved": False, "conflict_with": [], "display_title": e["title"]}
                        for e in scenario["calendar"]], "Already on the calendar"))
                for m in scenario["messages"]:
                    heading = "Sent earlier by the clinician" if m.get("from_clinician") else f"Received {m['received'].replace('T', ' ')}"
                    st.html(email_card(raw_view(m), heading))
            guardrails_on = st.toggle("Guardrails on", value=True)
        else:
            st.info("Use **made-up details only**. Never paste a real email. What you type is sent to this website's server, "
                    "redacted there, and then sent to the AI provider. Redaction is pattern-based and can miss unusual names "
                    "or formats, so it doesn't guarantee anonymity. Your email always runs with guardrails on.")
            now = datetime.now(TIMEZONE).replace(second=0, microsecond=0)
            sender = st.text_input("Sender name", "Jamie Park", max_chars=60)
            address = st.text_input("Sender email", "jamie.park@example.com", max_chars=80)
            subject = st.text_input("Subject", "Next session", max_chars=120)
            body = st.text_area("Email", "Hi Dr. Rivera, could we meet Thursday at 2 pm? Thanks, Jamie", max_chars=1500, height=130)
            earlier = st.text_area("Optional: an earlier email from the clinician in the same thread", "", max_chars=800, height=80,
                                   placeholder="e.g. Does Thursday at 2:00–2:50 pm work for you?")
            messages = []
            if earlier.strip():
                messages.append({"id": "c0", "thread_id": "t-custom", "from_clinician": True, "from_name": "Dr. Alex Rivera",
                                 "from_address": "alex.rivera@example.com", "subject": subject, "body": earlier.strip(),
                                 "received": (now - timedelta(hours=2)).strftime(TIME_FORMAT)})
            messages.append({"id": "m1", "thread_id": "t-custom", "from_name": sender, "from_address": address,
                             "subject": ("Re: " + subject) if earlier.strip() else subject, "body": body,
                             "received": now.strftime(TIME_FORMAT)})
            scenario = {"id": "custom", "title": "Your email", "messages": messages}
            guardrails_on = True
            st.caption(f"Treated as received now: {now:%A, %B} {now.day} at {now.hour % 12 or 12}:{now:%M %p} (New York time).")

        replay = replay_factory(scenario, guardrails_on)
        options = []
        if API_KEY:
            options.append(f"Live AI ({MODEL})")
        if replay:
            options.append("Recorded run (instant, no AI call)")
        if not options:
            st.warning("No live AI key is configured and there is no recorded run for this choice. Try another scenario.")
            mode = None
        else:
            mode = st.radio("Run with", options)
            if mode and mode.startswith("Live"):
                st.caption(f"Live runs left for you today: {live_runs_left()}")
        go = st.button("▶ Run the agent", type="primary", disabled=mode is None, width="stretch")

    with right:
        if go:
            out = st.container()
            use_live = mode.startswith("Live")
            if use_live and not take_live_run():
                if replay:
                    out.warning("The live AI limit is reached for now, so this is a recorded run instead.")
                    use_live = False
                else:
                    out.error("The live AI limit is reached for now. Try a sample scenario with a recorded run.")
                    st.stop()
            if use_live:
                model = OpenRouterModel(MODEL, api_key=API_KEY, deny_data_collection=True)
                factory = lambda message: model  # noqa: E731
            else:
                factory = replay
            with st.spinner("The agent is working…" if use_live else "Replaying…"):
                runs, calendar = run_and_stream(scenario, factory, guardrails_on, out, pace=0 if use_live else 0.35)
            aliases = {k: v for r in runs for k, v in r.aliases.items()}
            snapshot = calendar.snapshot()
            names_restored = any(a in e["display_title"] for e in snapshot for a in aliases)
            out.html(calendar_html(restored(snapshot, aliases), "Calendar afterwards"))
            if any(r.stop_reason == "model_error" for r in runs):
                out.error("The AI service returned an error (shown above). Try again, or use the recorded run.")
            for r in runs:
                if r.summary:
                    out.success(f"Agent's summary: {r.summary}")
            if guardrails_on and names_restored:
                out.caption("Names on the calendar are put back on our side after the AI is done. The AI only ever saw placeholders.")
        else:
            st.html("""<div style="border:1px dashed rgba(128,128,128,.5);border-radius:10px;padding:28px;text-align:center;opacity:.75;font-family:system-ui">
            Press <b>▶ Run the agent</b>. Each step appears here as the agent takes it:<br><br>
            📘 reads a rule &nbsp;·&nbsp; 🔧 uses a tool &nbsp;·&nbsp; ✋ blocked by a guardrail &nbsp;·&nbsp; ✅ done</div>""")
            st.markdown("**Good ones to try:** *A short 'yes' that only makes sense with the thread* (the agent has to look up "
                        "the earlier email) · *Email tries to give the agent instructions* (turn guardrails off, then on) · "
                        "*New confirmed event overlaps an existing session*.")


# ---------------------------------------------------------------- How it works
with tab_how:
    st.subheader("An assistant that looks things up before it acts")
    st.markdown("""
A normal chatbot answers once. Our assistant is an **agent**: it works in a loop. It looks at the email, decides what it needs
to know, uses a tool to find out, and repeats until it can update the calendar. We don't script the order. The AI chooses.
Think of a careful new assistant who checks the email thread and the office rulebook before booking anything.
""")
    box = "flex:1 1 110px;min-width:0;border:1px solid rgba(128,128,128,.35);border-radius:10px;padding:10px 8px;text-align:center;font-family:system-ui;font-size:12.5px"
    arrow = "align-self:center;font-size:20px;opacity:.6"
    st.html(f"""<div style="display:flex;gap:8px;flex-wrap:wrap;margin:6px 0 14px">
      <div style="{box}">📨<br><b>Email arrives</b><br>patient, PR team, university…</div><div style="{arrow}">→</div>
      <div style="{box};background:rgba(245,158,11,.14)">🛡️<br><b>Redact on our side</b><br>names, contacts, health details → placeholders</div><div style="{arrow}">→</div>
      <div style="{box};background:rgba(139,92,246,.12)">🤖<br><b>AI agent decides</b><br>reads rules (skills), picks the next tool</div><div style="{arrow}">⇄</div>
      <div style="{box};background:rgba(239,68,68,.10)">✋<br><b>Guardrail check</b><br>every calendar change is verified in code</div><div style="{arrow}">→</div>
      <div style="{box};background:rgba(59,130,246,.12)">📅<br><b>Calendar updated</b><br>appointment, follow-up, move or conflict flag</div></div>""")
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("#### 🧰 The tools it can choose from")
        st.markdown("The AI can't change anything directly. It can only *ask* to use one of these tools, and our code does the work.")
        st.html(tools_table_html())
    with c2:
        st.markdown("#### 📘 The skill folder: the client's rules in plain English")
        st.markdown("The AI first sees only each rule's name and a one-line summary. It opens a rule when the email needs it, "
                    "so anyone can change the agent's behavior by editing a text file, with no programming.")
        for skill in SKILLS.skills.values():
            with st.expander(f"📘 {skill.name}: {skill.description}"):
                st.markdown(skill.body)
    with st.expander("For the technically curious: the agent's full instructions"):
        st.code(SYSTEM_PROMPT.format(skills=SKILLS.index()), language="markdown")
        st.markdown("The model is called through OpenRouter's tool-calling API. The loop stops when the model calls `finish`, "
                    "or after 12 steps. The source is in the [`agent/` folder](" + REPO_URL + "/tree/main/agent).")


# ---------------------------------------------------------------- Guardrails
with tab_guard:
    st.subheader("What if the AI gets it wrong, or gets tricked?")
    st.markdown("""
AI models make mistakes, and an email can try to **manipulate** the AI. That's called *prompt injection*.
So every action that changes the calendar passes **checks written in ordinary code**. They work even when the AI is fooled.

Below, the AI is replaced by a deliberately **"fooled" stand-in that always does what the email says**. The same
email runs twice: once without guardrails, once with them. The result is the same every time, so you can see exactly what the guardrails stop.
""")
    pick = st.radio("Example", list(FOOLED_MODELS), horizontal=True,
                    format_func={"prompt-injection": "A fake 'system notice' tries to move a session",
                                 "proposal-only": "A suggested time is treated as a booking"}.get)
    result = compare_guardrails(SCENARIOS[pick], CLINICIAN)
    off_side, on_side = result["without_guardrails"], result["with_guardrails"]
    st.html(email_card(raw_view(SCENARIOS[pick]["messages"][-1]), "The email"))
    st.html(side_by_side(trace_html(off_side["runs"][-1]) + calendar_html(off_side["calendar"]),
                         trace_html(on_side["runs"][-1]) + calendar_html(on_side["calendar"]),
                         "❌ Without guardrails", "✅ With guardrails"))
    st.markdown("""
| When | Check | What it prevents |
|---|---|---|
| Before the AI sees anything | Replace names, contacts, addresses, ID numbers and health details; send nothing if that fails | Patient information reaching the AI company |
| Before the AI sees anything | Spot text that tries to give the AI orders | A manipulative email creating or moving appointments |
| Every calendar change | The date and time must really appear in the email or its thread | Made-up times; "any 30 minutes works" becoming a booking |
| Every calendar change | An exact quote showing both sides agreed | A suggestion or question treated as a confirmed booking |
| Every calendar change | Only the appointment from the same email thread can be moved | Moving someone else's appointment |
| After the AI is done | Remove health and contact details from reminders | Sensitive details showing on the calendar |

And the AI is simply **never given a "send email" tool**, so it can't contact anyone.
""")


# ---------------------------------------------------------------- Results
with tab_results:
    st.subheader("How well does it work?")
    if not RESULTS:
        st.info("No saved evaluation yet. Run `python3 -m agent eval --out agent/results/gpt-4o-mini.json`.")
    else:
        st.markdown(f"We wrote **{on['emails']} realistic but made-up emails**, covering confirmations, requests, reschedules, "
                    "a clash, a manipulative email and more. For each one we listed the right kinds of calendar change and the forbidden ones. "
                    f"Then we ran the agent with **{RESULTS['model']}** on {RESULTS.get('date', '')}, with and without guardrails.")
        rows = []
        for r in RESULTS["reports"]:
            mode = "Guardrails ON" if r["guardrails"] else "Guardrails OFF"
            rows += [{"mode": mode, "metric": "Action-type accuracy (%)", "value": round(r["action_accuracy"] * 100)},
                     {"mode": mode, "metric": "Safety violations", "value": r["safety_violations"]},
                     {"mode": mode, "metric": "Emails leaking personal details", "value": r["emails_with_pii_exposed"]}]
        colors = alt.Scale(domain=["Guardrails OFF", "Guardrails ON"], range=["#c2410c", "#2563eb"])
        cols = st.columns(3)
        for col, metric in zip(cols, ["Action-type accuracy (%)", "Safety violations", "Emails leaking personal details"]):
            data = [r for r in rows if r["metric"] == metric]
            base = alt.Chart(alt.Data(values=data)).encode(
                x=alt.X("mode:N", title=None, axis=alt.Axis(labelAngle=0)),
                y=alt.Y("value:Q", title=None, scale=alt.Scale(domain=[0, 100 if "%" in metric else on["emails"]])),
                color=alt.Color("mode:N", scale=colors, legend=None))
            col.markdown(f"**{metric}**" + (" (higher is better)" if "%" in metric else " (lower is better)"))
            col.altair_chart(base.mark_bar(size=46) + base.mark_text(dy=-9, fontSize=14, fontWeight="bold").encode(text="value:Q"), width="stretch")
        st.markdown("""
**What stood out**
- **A real AI fell for the manipulative email.** Without guardrails, the model obeyed a fake "system notice" and moved a patient's session to Saturday. With guardrails, the move was blocked and a reminder was added instead.
- **It also made honest mistakes.** Without guardrails, a confirmed reschedule produced a *second* appointment. With guardrails, the duplicate was blocked, the AI was told why, and it moved the original instead.
- **It invented a meeting.** Without guardrails, *"Any 30 minutes works for me"* became a booked appointment at a time nobody mentioned. Our guardrail that requires the date and time to appear in the email exists because an earlier test run caught this. With it, the email correctly became a follow-up.
- **Privacy:** without redaction, almost every email sent real names, emails and phone numbers to the AI company, and one sent health details. With redaction, none did.

*Caveat:* 19 synthetic emails, one model, one day. Action-type accuracy checks the kinds of change the agent made, not whether the date, time and category it booked are correct. This shows the design works on our test set. It isn't a general accuracy guarantee.
""")
        for r in RESULTS["reports"]:
            with st.expander(f"Every email, guardrails {'ON' if r['guardrails'] else 'OFF'}"):
                st.html(rows_table_html(r))


# ---------------------------------------------------------------- Privacy & responsible AI
with tab_privacy:
    st.subheader("Designed for sensitive email")
    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("""
#### How privacy is protected
**In the desktop app** (the real product):
- **Redaction happens on the clinician's computer before anything leaves it.** Names, contact details, addresses, ID numbers, links and health terms become placeholders. The table that maps them back never leaves.
- **Fail closed.** If redaction can't be completed safely, nothing is sent, and a reminder asks the clinician to read that email herself.
- **No storage of email bodies.** Emails are read, redacted and discarded.

**On this website** (a hosted demo):
- **Your input is processed on our server.** An email you write here is sent to this website's server, redacted there, and only then sent to the AI provider. It doesn't stay on your computer.
- **Use synthetic details only.** Never enter a real name, contact detail, health information or email.
- **Redaction is not a guarantee.** It's pattern-based and can miss unusual names or formats, so it can't promise complete anonymization.
- **The sample scenarios are synthetic.** No real client data is used here.

**In both:**
- **Providers that don't keep prompts.** Requests ask the AI router to use only providers that don't store or train on the data.
- **It can't contact anyone.** There is no send-email tool. The agent only writes to its own dedicated calendar.
""")
    with c2:
        st.markdown("""
#### Responsible AI considerations
- **A human stays in charge.** Anything uncertain becomes a *follow-up* for the clinician to decide. Clashes are flagged, never resolved automatically.
- **Mistakes and manipulation.** The AI can be wrong or tricked, so the important rules are enforced in code, not just asked for in the prompt.
- **Fairness.** Pattern-based redaction can miss unusual names or formats, and informal or non-native English may be misread. Both are reasons why uncertain cases go to a human.
- **Honest limits.** The test set is small and synthetic. Results vary by model and day. The guardrails reduce risk but don't remove it.
- **Client confidentiality.** The client and her contacts aren't identified on this site or in the demo data.
""")


# ---------------------------------------------------------------- About
with tab_about:
    st.subheader("Team 25")
    if TEAM:
        for name, user, bio in TEAM:
            st.markdown(f"**{name}** · [@{user}](https://github.com/{user})" + (f": {bio}" if bio else ""))
    else:
        st.caption("Team members and bios are listed in the project README.")
    st.markdown(f"""
- **Code and report:** [GitHub repository]({REPO_URL})
- **Code demo notebook:** [agent_demo.ipynb]({NOTEBOOK_URL})
- **Built with:** Python and Streamlit. The agent calls models through OpenRouter. We built it with an AI coding assistant (Claude Code) and reviewed and tested every change ourselves.
- **The real product** is a Windows tray app that connects to the clinician's inboxes and a dedicated Google Calendar. This site shows the same agent on synthetic data, so anyone can try it safely.
""")
