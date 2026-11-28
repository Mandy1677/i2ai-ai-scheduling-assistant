"""Record live runs and replay them later without a model.

A recording keeps only the model's choices: which tools it called, in which turn,
with which arguments. On replay those choices are fed back through the real tools
and guardrails, so the calendar and any guardrail blocks are computed for real.
The website uses this when the live model is unavailable or its daily limit is used up.
"""

from __future__ import annotations

import json
from pathlib import Path

from .loop import AgentRun
from .model import ScriptedModel, tool_call


def choices(run: AgentRun) -> list[list[dict]]:
    """The model's tool calls grouped by turn."""
    turns: dict[int, list[dict]] = {}
    for event in run.trace:
        if event["kind"] == "tool":
            turns.setdefault(event["step"], []).append({"name": event["tool"], "args": event["args"]})
    return [turns[k] for k in sorted(turns)]


def recording_key(scenario_id: str, message_id: str, guardrails_on: bool) -> str:
    return f"{scenario_id}/{message_id}/{'on' if guardrails_on else 'off'}"


def save(path: Path, model: str, date: str, entries: dict[str, list[list[dict]]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"model": model, "date": date, "runs": entries}, indent=1), encoding="utf-8")


class Recordings:
    def __init__(self, path: Path):
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"runs": {}}
        self.model = data.get("model")
        self.date = data.get("date")
        self.runs: dict[str, list[list[dict]]] = data["runs"]

    def has(self, scenario_id: str, guardrails_on: bool, message_ids: list[str]) -> bool:
        return bool(message_ids) and all(recording_key(scenario_id, m, guardrails_on) in self.runs for m in message_ids)

    def factory(self, scenario_id: str, guardrails_on: bool):
        def make(message: dict) -> ScriptedModel:
            turns = self.runs[recording_key(scenario_id, message["id"], guardrails_on)]
            steps = [[tool_call(c["name"], **c["args"]) for c in turn] for turn in turns]
            return ScriptedModel(steps, name=f"replay of {self.model} run on {self.date}")
        return make
