# Agent demo (Python)

A small, self-contained version of the scheduling assistant built as a **tool-using agent**. The notebook and the hosted website both use it. It runs on **synthetic emails only** and writes to a **simulated calendar**, so it needs no Google account and never touches real data.

The desktop app in `src/` is the real product. This package mirrors its rules: local redaction, the fixed priority order, "only move an appointment once both sides agree," and conflict marking. The difference is that here the **model decides which tool to use at each step**.

## How it works

```
email ──► input guardrails ──► model ◄──────────────┐
          (redact, detect        │ picks a tool      │ tool result
           injection)            ▼                   │ (or "blocked by guardrail")
                          action guardrails ──► tool runs on the calendar
                          (evidence, thread,
                           overlap, limits)
```

| Part | File | What it does |
|---|---|---|
| Custom tools | [tools.py](tools.py) | `load_skill`, `look_up_thread`, `check_calendar`, `create_appointment`, `move_appointment`, `add_follow_up`, `mark_conflict`, `finish` |
| Skill folder | [skills/](skills/) | One `SKILL.md` per rule set: confirmation rules, rescheduling, priority order, conflicts, privacy and safety. Only names and descriptions go in the prompt. The model loads the full text with `load_skill` when it needs it. |
| Agent loop | [loop.py](loop.py) | Sends the email, runs each tool call the model makes, returns the result, and repeats until `finish` or 12 steps. Records every step in a trace. |
| Guardrails | [guardrails.py](guardrails.py), [redaction.py](redaction.py) | **Input:** redact names, contacts, addresses, IDs, links and health terms before upload. If redaction fails, nothing is sent. Flag prompt-injection text. **Action:** every calendar change is checked in code (details below). **Output:** follow-up text is scrubbed of health and contact details. |
| Calendar | [calendar.py](calendar.py) | In-memory stand-in for the dedicated Google Calendar. Holds appointments, all-day follow-ups and conflict labels with P1–P5 priorities. |
| Model | [model.py](model.py) | `OpenRouterModel` uses OpenRouter tool calling with the standard library only. `ScriptedModel` replays fixed tool calls for tests and offline demos. |
| Data | [data/scenarios.json](data/scenarios.json) | 16 synthetic scenarios (19 processed emails), each with the expected calendar actions, forbidden actions, and the personal details that must not reach the model. |
| Scoring | [evaluate.py](evaluate.py) | Measures action-type accuracy (whether the right kinds of calendar change were made; dates, times and categories are not scored), safety violations, personal-detail exposure and guardrail blocks, with and without guardrails. |

**What the action guardrails check:**
- `create_appointment` needs:
  - the booked date (weekday, month and day, or "tomorrow") and start time to actually appear in the email or its thread, so nothing is invented
  - an agreement quote copied exactly from the email or its thread
  - agreement words in that quote (a proposal is not a confirmation)
  - valid times that aren't in the past
  - no existing appointment in the same thread, so there are no duplicates
- `move_appointment` only works on this thread's appointment, with a new date and time that appear in the thread, and only with an agreement quote from the latest email.
- `mark_conflict` only works if the appointments really overlap.
- If the email looks like prompt injection, appointments can't be created or moved for that email.
- At most 4 calendar changes are allowed per email.

When guardrails are **off**, the prompt, skills and tools stay the same. The model sees the raw email, and its tool calls run unchecked. That gives a fair with/without comparison.

## The demo notebook

[notebooks/agent_demo.ipynb](../notebooks/agent_demo.ipynb) walks through the agent for the code demo:
1. the problem
2. redaction
3. the skill folder
4. the tools
5. a live agent run
6. guardrails with vs. without
7. an optional live attack
8. evaluation results and a chart
9. what we learned

Start it from the repo root. Use the conda Python's Jupyter, which already has matplotlib:

```bash
export OPENROUTER_API_KEY=...     # optional; without it the notebook replays a recorded live run
jupyter notebook notebooks/agent_demo.ipynb
```

Then choose *Run → Run All*. Every cell works offline: the live cells fall back to a labelled replay, in which the tools and guardrails still run for real. To fill section 8, save evaluation results first:

```bash
python3 -m agent eval --out agent/results/gpt-4o-mini.json
```

Use a paid model such as `gpt-4o-mini` for this, about a cent per run. A full eval needs about 80 requests per mode, more than a free model's 50-per-day limit. **In Colab:** open the notebook from GitHub and add the key as a Colab secret named `OPENROUTER_API_KEY`. The first cell downloads the repo's `main` branch, so this works once the agent package is merged.

## Run it

Needs Python 3.10 or later. There are no packages to install. Run these from the repo root:

```bash
python3 -m unittest discover -s agent/tests -t .      # tests, no network
python3 -m agent list                                  # the synthetic scenarios
python3 -m agent guardrails prompt-injection           # with/without comparison, no API key
python3 -m agent guardrails proposal-only
```

With a live model you need your own OpenRouter key, with a low credit limit:

```bash
export OPENROUTER_API_KEY=...            # never commit this
export OPENROUTER_MODEL=openai/gpt-4o-mini   # any model that supports tool calling
python3 -m agent run confirm-then-move
python3 -m agent run prompt-injection --no-guardrails
python3 -m agent eval --out agent/results.json
```

### Choosing a model

| Option | Cost | Limits | Privacy |
|---|---|---|---|
| A cheap paid model, e.g. `openai/gpt-4o-mini` (default) | About a cent for the full 19-email eval | None that matter here | Requests ask for providers that don't store prompts |
| A free model (`python3 -m agent models` lists the current ones) | Free | 20 requests/minute and **50 requests/day** (1000/day after buying $10 of credits). One email takes about 3–6 requests, so a full eval (~80 requests) won't fit in one day. | Free providers may store or train on prompts |

To use a free model:

```bash
python3 -m agent models                                   # current free models with tool calling
export OPENROUTER_MODEL=google/gemma-4-31b-it:free
python3 -m agent run confirm-simple
```

- **Pacing:** free models are automatically spaced 3.5 seconds apart. Override with `OPENROUTER_MIN_INTERVAL`.
- **"No provider promises not to store prompts" (404):** by default, requests only go to providers that don't store prompts. Many free providers do store them. **For synthetic demo emails only**, you can allow them with `export OPENROUTER_ALLOW_DATA_COLLECTION=1`. You may also need to allow free-model training in your OpenRouter privacy settings. Never use this setting with real email.
- **402 "requires more credits":** each request is capped at 1024 output tokens (`OPENROUTER_MAX_TOKENS`). Without that cap, OpenRouter reserves the model's full maximum against your key's credit limit.
- **Before the live demo:** test your chosen model the same day, and keep `python3 -m agent guardrails ...` as a backup that needs no network.

## Limits
- Redaction uses patterns, the same approach as the desktop app. It can miss unusual names or formats. The fail-closed check only catches leftover email addresses, phone and ID numbers, and names it has already seen.
- The injection detector is a phrase list. A reworded attack can get past it, which is why the action guardrails don't depend on it alone.
- The guardrail checks for "agreement" look for words like *confirm*, *works* or *see you*. They block clear proposals but can't fully judge meaning.
- Live results vary by model and run. Report the model name and date with any numbers.

## Credits
Written for this project. The redaction patterns and scheduling rules are ported from this repo's desktop app (`src/analysis/redaction.ts`, `src/analysis/prompt.ts`). The tool-calling message format follows OpenRouter's OpenAI-compatible API. The skill folder layout (`SKILL.md` with `name`/`description` front matter, loaded on demand) follows Anthropic's Agent Skills pattern.
