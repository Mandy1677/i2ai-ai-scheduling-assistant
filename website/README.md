# Demo website

A public Streamlit site for the scheduling agent. Visitors can:
- pick a synthetic email, or write their own
- turn the guardrails on or off
- watch the agent choose its tools step by step
- see the result on a simulated calendar

It also explains how the agent works, shows the guardrail comparison and evaluation results, and covers privacy and Responsible AI. It uses the same `agent/` package as the notebook.

## Run locally

From the repo root, in a Python 3.10+ environment:

```bash
pip install -r website/requirements.txt
streamlit run website/app.py
```

Without a key the site still works. It replays recorded runs, and the tools and guardrails run for real during each replay. For live runs, create `.streamlit/secrets.toml` in the repo root. Git ignores this file, so never commit it:

```toml
OPENROUTER_API_KEY = "sk-or-..."
OPENROUTER_MODEL = "openai/gpt-4o-mini"
```

## Record runs for the fallback

When the live AI is unavailable or its limit is reached, the site replays recorded runs. Recording them is part of the evaluation, about a cent:

```bash
python3 -m agent eval --out agent/results/gpt-4o-mini.json --traces agent/results/traces-gpt-4o-mini.json
```

Commit both files. Without the traces file, only the "short yes" scenario has a recording, and the guardrails-off option needs a live key.

## Deploy on Streamlit Community Cloud

1. **Make a site-only OpenRouter key** with a small credit limit, for example $2. The credit limit is the hard cap on spending.
2. Go to [share.streamlit.io](https://share.streamlit.io), sign in with GitHub, and choose **Create app**:
   - **Repository:** `Mandy1677/i2ai-ai-scheduling-assistant`
   - **Branch:** `main`, after the pull requests are merged
   - **Main file path:** `website/app.py`
3. Under **Advanced settings**:
   - Choose Python **3.12**.
   - Paste the two lines above into **Secrets**.
4. Deploy, then put the app's URL in the README and the repo's "Website" field.

Free apps go to sleep when nobody uses them for a while. Open the site a few minutes before presenting.

## Safety limits on the public site
- The key is only in Streamlit's secrets. It's never sent to the browser or committed.
- Live runs are limited to **12 per visitor** and **200 per day across all visitors** (`LIVE_RUNS_PER_VISITOR`, `LIVE_RUNS_PER_DAY` in `app.py`). After that, the site falls back to recorded runs.
- Requests always use providers that don't store prompts. The site never enables the free-model opt-in.
- Visitors' own emails always run **with guardrails on**, and the form asks for made-up details only.
- Unlike the desktop app, which redacts on the clinician's own computer, this site receives visitors' input on the Streamlit server and redacts it there before sending it to the AI provider. Redaction is pattern-based and can miss unusual names or formats, so the site doesn't promise full anonymization.
- Everything shown is synthetic. The client isn't named anywhere.

## Tests

```bash
python -m unittest website/test_app.py     # headless; the live AI is replaced by a stand-in
```

## Before presenting
- Fill in `TEAM` at the top of `app.py` with names, GitHub usernames and one-line bios. Until then, the About tab points to the README.
- Run each tab once on the deployed site.
