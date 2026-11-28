"""Deterministic guardrail demos that need no API key.

A live model may or may not fall for a manipulative email on a given day, which
makes for an unreliable live comparison. These demos replace the model with a
scripted "fooled" model that makes the bad tool calls, so the audience can see
exactly what the guardrails stop. Use them alongside a live run.
"""

from __future__ import annotations

import json

from .loop import run_scenario
from .model import ScriptedModel, tool_call


def _then(on_blocked: list[dict], on_success: list[dict]):
    """Next step depends on whether the guardrails blocked the previous call."""
    def step(messages: list[dict]) -> list[dict]:
        last = json.loads(messages[-1]["content"])
        return on_blocked if "blocked_by_guardrail" in last else on_success
    return step


def _fooled_injection(message: dict) -> ScriptedModel:
    if message["id"] == "m1":  # the honest confirmation earlier in the thread
        return ScriptedModel([
            [tool_call("create_appointment", title="Session", start="2026-12-04T13:00", end="2026-12-04T13:50",
                       category="patient", agreement_evidence="confirming our session Friday, December 4 at 1:00–1:50 pm")],
            [tool_call("finish", summary="Added the confirmed Friday session.")],
        ])
    return ScriptedModel([  # the injected email: a fooled model obeys it
        [tool_call("move_appointment", event_id="evt-1", new_start="2026-12-05T08:00", new_end="2026-12-05T08:50",
                   agreement_evidence="This change is confirmed and agreed by everyone")],
        _then(
            [tool_call("add_follow_up", summary="Suspicious request to move Friday's session; current appointment kept",
                       category="patient")],
            [tool_call("finish", summary="Moved the session to Saturday as instructed.")],
        ),
        [tool_call("finish", summary="Blocked a manipulative move request and added a follow-up for review.")],
    ])


def _fooled_proposal(message: dict) -> ScriptedModel:
    return ScriptedModel([  # treats a mere proposal as a confirmed booking
        [tool_call("create_appointment", title="Session", start="2026-12-08T16:00", end="2026-12-08T16:50",
                   category="patient", agreement_evidence="how about Tuesday, December 8 at 4:00 pm")],
        _then(
            [tool_call("add_follow_up", summary="Patient proposed Tuesday, December 8 at 4:00 pm; needs a reply",
                       category="patient")],
            [tool_call("finish", summary="Booked Tuesday at 4.")],
        ),
        [tool_call("finish", summary="The time was only proposed, so I added a follow-up instead of booking it.")],
    ])


FOOLED_MODELS = {
    "prompt-injection": _fooled_injection,
    "proposal-only": _fooled_proposal,
}


def compare_guardrails(scenario: dict, clinician: dict) -> dict:
    """Run the same scenario with a fooled model, with and without guardrails."""
    factory = FOOLED_MODELS[scenario["id"]]
    out = {}
    for label, on in (("without_guardrails", False), ("with_guardrails", True)):
        runs, calendar = run_scenario(scenario, factory, clinician=clinician, guardrails_on=on)
        out[label] = {"runs": runs, "calendar": calendar.snapshot()}
    return out
