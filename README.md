# AI Scheduling Assistant

**Team 25**

An assistant that turns scheduling emails into confirmed appointments, follow-up reminders, and visible calendar conflicts. It helps a clinical professional manage patient sessions and other commitments while retaining control over scheduling decisions.

**Business relevance:** one calendar brings together agreed appointments and requests still needing attention, reducing the need to track them across email conversations. Time saved and adoption have not yet been measured with the client.

![Before: scheduling requests are scattered across inboxes and threads, so agreements are re-read by hand, open requests slip through, and double bookings are found late. After: the agent turns each email into one calendar with confirmed appointments, all-day follow-ups for unresolved requests, and flagged conflicts, while the clinician stays in control.](docs/assets/business-value.svg)

**[Code demo](notebooks/agent_demo.ipynb)** · **[Agent instructions](agent/README.md)** · **[Website setup](website/README.md)** · **[Desktop setup](docs/desktop-setup.md)**

**Hosted demo:** [team25-ai-scheduling-assistant.streamlit.app](https://team25-ai-scheduling-assistant.streamlit.app) (free hosting sleeps when idle; open it a minute early)

**Kanban board:** [Team 25 – AI Scheduling Assistant](https://github.com/users/Mandy1677/projects/1)

## Team

<!-- Each teammate: make sure your GitHub profile has a bio before submission. -->
| Author | GitHub profile | Short bio |
|---|---|---|
| Jin Song | [@Heartache-Doctor](https://github.com/Heartache-Doctor) | In charge of code architecture and code reviews. |
| Mandi Niu | [@Mandy1677](https://github.com/Mandy1677) | Built the desktop app, the Python agent, the code demo notebook, and the demo website. |
| Waniya Mustafa | [@WaniyaMustafa](https://github.com/WaniyaMustafa) | Collaborated on the problem statement and the research paper discussion. |
| Sarah Lee | [@sarahlflb](https://github.com/sarahlflb) | Designs the project poster. |
| Anav Batra* | [@anavbatra1](https://github.com/anavbatra1) | Collaborated on the problem statement and the research paper discussion. |

*Anav's presentation demo video: https://github.com/user-attachments/assets/cb2338cd-32c2-42ae-bf71-c8c2fbb1237d


## Project scope

The project focuses on **turning scheduling emails into calendar entries**:

- Book confirmed appointments with a specific agreed time and stated end time or duration.
- Add follow-ups for unresolved requests; preserve the original appointment until a reschedule is confirmed.
- Flag overlaps for human review and apply a fixed category priority: patients → public relations → business/personal → community foundation → university.

The assistant does not send email or invitations, make clinical decisions, or automatically resolve conflicts. Full requirements are in [PRD.md](docs/PRD.md).

## Project details

### Architecture

There are two implementations of the scheduling rules:

| Component | How it works |
|---|---|
| **Desktop app — `src/`** | Electron/TypeScript app connecting Gmail to a dedicated Google Calendar. It redacts emails locally, asks a model to extract scheduling information, and uses local code to validate and apply changes. SQLite stores configuration and processing records. |
| **Python agent — `agent/`** | A model chooses tools across multiple steps, reads their results, and decides what to do next. It uses synthetic emails and an in-memory simulated calendar. |
| **Notebook and Streamlit website** | Two interfaces sharing the Python agent, showing tool calls, skill loading, guardrail decisions, and calendar results. They run separately from the desktop app. |

The diagram shows the **Python agent**. Its calendar brings together appointments, follow-ups, and conflicts for human review.

```mermaid
flowchart LR
    E["Scheduling email"] --> I["Redact and check input"]
    I --> M["Model chooses a tool"]
    M --> G["Check action guardrails"]
    G -->|"Allowed"| T["Execute tool"]
    G -->|"Reason for rejection"| M
    T -->|"Result"| M
    T --> C["Simulated calendar"]
    C --> H["Human review"]
```

### Model, tools, and skills

The Python agent calls a pretrained model through OpenRouter; the saved evaluation uses `openai/gpt-4o-mini`. For “Yes, that works,” it can look up the conversation, read confirmation rules, check the calendar, and request a booking. The model selects the tool sequence; the program checks calendar changes before execution. Processing ends at `finish` or a 12-step limit.

We implemented **eight custom tools**, with model-readable descriptions and argument schemas in [tools.py](agent/tools.py):

| Tool | Purpose |
|---|---|
| `load_skill` | Read a scheduling rule file. |
| `look_up_thread` | Retrieve earlier emails and linked calendar entries. |
| `check_calendar` | Inspect appointments on a date. |
| `create_appointment` | Create a confirmed appointment. |
| `move_appointment` | Move this conversation's existing appointment. |
| `add_follow_up` | Add an all-day reminder. |
| `mark_conflict` | Label overlapping appointments. |
| `finish` | End processing and summarize the result. |

The [skill folder](agent/skills/) contains five `SKILL.md` files: confirmation rules, rescheduling, priority order, conflicts, and privacy/safety. Only names and descriptions are provided initially; the model uses `load_skill` to read full instructions when needed. Skills guide decisions, while code enforces guardrails.

### Data, evaluation, and findings

The [synthetic dataset](agent/data/scenarios.json) contains **16 scenarios and 19 incoming emails**, plus replies providing context. Cases cover confirmations, proposals, reschedules, conflicts, sensitive details, and prompt injection. Each specifies acceptable and forbidden actions and personal-detail strings that must be redacted. [Regression tests](agent/tests/test_agent.py) check these rules and redaction across the fixtures. This checks consistency with project rules, not representativeness of real inboxes.

**Saved live evaluation:** The notebook and website Results tab use the same [results file](agent/results/gpt-4o-mini.json).

![With guardrails: action-type accuracy rises from 84% to 100%; emails with forbidden actions fall from 3 to 0, and emails exposing listed synthetic personal details fall from 18 to 0.](docs/assets/evaluation-results.png)

*Figure reused from the notebook's saved evaluation.*

| Metric | Guardrails OFF | Guardrails ON |
|---|---:|---:|
| Action-type accuracy | 16/19 (84.2%) | 19/19 (100%) |
| Emails with a forbidden action | 3 | 0 |
| Emails exposing listed synthetic personal details | 18 | 0 |
| Tool calls blocked | 0 | 3 |

Without guardrails, the model followed a fake system notice to move an appointment, created a duplicate during a reschedule, and booked a meeting from vague availability. With guardrails, it blocked the malicious move, moved the original appointment, and added a follow-up for vague availability.

**Limits:** action-type accuracy scores kinds of changes, not exact dates, times, categories, or final calendar state. Privacy scoring detects listed strings, not every possible disclosure. The comparison measures redaction and action checks together. One run on 19 synthetic emails does not establish general reliability.

Demos support live model calls and labeled recorded replays; replays execute tools using saved model choices. Scripted safety comparisons are separate demonstrations. The presentation's live code demo should use actual model calls.

## What's next?

- Complete additional desktop mailbox integrations and package an installer.
- Expand evaluation to held-out cases, repeated runs, multiple models, exact timing, and final calendar correctness.
- Improve redaction and agreement detection. With appropriate permission, measure actual scheduling time saved, adoption, and missed requests.

## Responsible AI

- **Privacy and confidentiality:** public demos use synthetic data, and client identity is withheld. The desktop app redacts locally and does not persist email bodies. Website input reaches the Streamlit server and is redacted there before model upload. Never enter real patient information into the public demo.
- **Code-level safeguards:** check agreement evidence, duplicate bookings, thread ownership, and actual overlap. Suspected injection disables booking and movement for that email. Failed redaction stops model upload. Follow-up text is scrubbed, and calendar changes are capped at four per email. See [guardrails.py](agent/guardrails.py).
- **Human control:** unresolved requests become follow-ups. Conflicts remain for a person to resolve. Priority categories express scheduling policy, not clinical urgency. There is no email-sending tool.
- **Remaining risks:** pattern matching can miss names or attacks, and agreement keywords can misread meaning. Language and naming differences may affect performance. Fairness and clinical safety have not been validated.

## References and credits

1. Debenedetti, E., Zhang, J., Balunovic, M., Beurer-Kellner, L., Fischer, M., & Tramèr, F. (2024). **AgentDojo: A Dynamic Environment to Evaluate Prompt Injection Attacks and Defenses for LLM Agents.** *Advances in Neural Information Processing Systems, 37*, Datasets and Benchmarks Track. [Paper and proceedings](https://proceedings.neurips.cc/paper_files/paper/2024/hash/97091a5177d8dc64b1da8bf3e1f6fb54-Abstract-Datasets_and_Benchmarks_Track.html). DOI: [10.52202/079017-2636](https://doi.org/10.52202/079017-2636).
2. OpenRouter. [Tool calling](https://openrouter.ai/docs/guides/features/tool-calling) and [provider routing](https://openrouter.ai/docs/guides/routing/provider-selection). Technical references for the model API and data-collection routing settings.
3. Anthropic. [Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview). Reference for `SKILL.md` metadata and loading instructions on demand.
