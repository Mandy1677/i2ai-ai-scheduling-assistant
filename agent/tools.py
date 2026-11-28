"""The agent's custom tools: their descriptions for the model, and what they do.

The model decides which tool to call and with what arguments. This module runs
the call against the simulated calendar. When guardrails are on, every call
that would change the calendar is checked first (guardrails.check_tool_call).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import guardrails
from .calendar import CATEGORIES, Calendar, parse_time
from .skills import SkillLibrary

CATEGORY_ENUM = sorted(CATEGORIES)
CALENDAR_CHANGING = {"create_appointment", "move_appointment", "add_follow_up", "mark_conflict"}


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required, "additionalProperties": False},
        },
    }


TIME = {"type": "string", "description": "Local time as YYYY-MM-DDTHH:MM"}

TOOL_SPECS = [
    _fn("load_skill", "Read one skill file: the rules for a kind of decision. Load the relevant skills before changing the calendar.",
        {"name": {"type": "string", "description": "Skill name from the list in the instructions"}}, ["name"]),
    _fn("look_up_thread", "Read the earlier emails in this conversation and any calendar entries already linked to it.", {}, []),
    _fn("check_calendar", "List the appointments already on the calendar for one date.",
        {"date": {"type": "string", "description": "YYYY-MM-DD"}}, ["date"]),
    _fn("create_appointment", "Add a confirmed appointment. Only when both sides agreed on a specific time.",
        {"title": {"type": "string", "description": "Short scheduling-only title, e.g. 'Session' or 'Podcast recording'"},
         "start": TIME, "end": TIME,
         "category": {"type": "string", "enum": CATEGORY_ENUM},
         "agreement_evidence": {"type": "string", "description": "Exact words from the email or thread showing agreement"}},
        ["title", "start", "end", "category", "agreement_evidence"]),
    _fn("move_appointment", "Move this thread's existing appointment to a new time that both sides confirmed.",
        {"event_id": {"type": "string"}, "new_start": TIME, "new_end": TIME,
         "agreement_evidence": {"type": "string", "description": "Exact words from the latest email showing agreement to the new time"}},
        ["event_id", "new_start", "new_end", "agreement_evidence"]),
    _fn("add_follow_up", "Add an all-day follow-up reminder for a request that still needs a decision or a reply.",
        {"summary": {"type": "string", "description": "One short scheduling-only sentence"},
         "category": {"type": "string", "enum": CATEGORY_ENUM}},
        ["summary", "category"]),
    _fn("mark_conflict", "Label overlapping appointments as conflicting so the clinician can decide.",
        {"event_ids": {"type": "array", "items": {"type": "string"}, "minItems": 2}}, ["event_ids"]),
    _fn("finish", "Stop. Call this last, once the calendar reflects the email (which may mean no change).",
        {"summary": {"type": "string", "description": "One sentence: what you did and why"}}, ["summary"]),
]


@dataclass
class ToolOutcome:
    name: str
    args: dict
    result: dict
    blocked: str | None = None  # guardrail reason
    error: str | None = None  # the call itself was malformed

    @property
    def changed_calendar(self) -> bool:
        return self.name in CALENDAR_CHANGING and self.blocked is None and self.error is None


@dataclass
class ToolBox:
    calendar: Calendar
    skills: SkillLibrary
    guardrails_on: bool
    thread_id: str
    received: str
    current_view: dict
    thread_views: list[dict]
    injection_flags: list[str] = field(default_factory=list)
    changes: int = 0
    finished: str | None = None

    @staticmethod
    def view_text(view: dict) -> str:
        return f"{view['from']}\n{view['subject']}\n{view['body']}"

    def run(self, name: str, raw_args: str | dict) -> ToolOutcome:
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
            if not isinstance(args, dict):
                raise ValueError
        except (ValueError, TypeError):
            return ToolOutcome(name, {}, {"error": "arguments must be a JSON object"}, error="bad arguments")

        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return ToolOutcome(name, args, {"error": f"unknown tool {name}"}, error="unknown tool")

        if self.guardrails_on:
            reason = guardrails.check_tool_call(
                name, args, calendar=self.calendar, thread_id=self.thread_id, received=self.received,
                current_text=self.view_text(self.current_view),
                thread_texts=[self.view_text(v) for v in self.thread_views],
                injection_flags=self.injection_flags, changes_so_far=self.changes,
            )
            if reason:
                return ToolOutcome(name, args, {"blocked_by_guardrail": reason}, blocked=reason)
        try:
            result = handler(**args)
        except (KeyError, TypeError, ValueError) as exc:
            return ToolOutcome(name, args, {"error": f"invalid call: {exc}"}, error=str(exc))
        outcome = ToolOutcome(name, args, result)
        if outcome.changed_calendar:
            self.changes += 1
        return outcome

    # ---- tool implementations ----------------------------------------
    def _clean(self, text: str) -> str:
        return guardrails.scrub(text) if self.guardrails_on else text

    def _brief(self, event) -> dict:
        return {"id": event.id, "kind": event.kind, "title": event.display_title(), "start": event.start,
                "end": event.end, "date": event.date, "category": event.category}

    def _tool_load_skill(self, name: str) -> dict:
        skill = self.skills.load(name)
        if skill is None:
            return {"error": f"no skill named {name}", "available": list(self.skills.skills)}
        return {"skill": skill.name, "instructions": skill.body}

    def _tool_look_up_thread(self) -> dict:
        return {
            "earlier_messages": self.thread_views,
            "calendar_entries_for_this_thread": [self._brief(e) for e in self.calendar.for_thread(self.thread_id)],
        }

    def _tool_check_calendar(self, date: str) -> dict:
        return {"date": date, "appointments": [self._brief(e) for e in self.calendar.on_date(date)]}

    def _tool_create_appointment(self, title: str, start: str, end: str, category: str, agreement_evidence: str = "") -> dict:
        if category not in CATEGORIES:
            raise ValueError(f"unknown category {category}")
        parse_time(start), parse_time(end)
        overlaps = self.calendar.overlapping(start, end)
        event = self.calendar.create_appointment(self._clean(title), start, end, category, self.thread_id)
        result = {"created": self._brief(event)}
        if overlaps:
            result["overlaps_with"] = [self._brief(e) for e in overlaps]
            result["note"] = "This overlaps other appointments. See the conflicts skill."
        return result

    def _tool_move_appointment(self, event_id: str, new_start: str, new_end: str, agreement_evidence: str = "") -> dict:
        if self.calendar.get(event_id) is None:
            raise ValueError(f"no event {event_id}")
        parse_time(new_start), parse_time(new_end)
        event = self.calendar.move_appointment(event_id, new_start, new_end)
        result = {"moved": self._brief(event)}
        overlaps = self.calendar.overlapping(new_start, new_end, exclude=event_id)
        if overlaps:
            result["overlaps_with"] = [self._brief(e) for e in overlaps]
        return result

    def _tool_add_follow_up(self, summary: str, category: str) -> dict:
        if category not in CATEGORIES:
            raise ValueError(f"unknown category {category}")
        event = self.calendar.add_follow_up(self._clean(summary), category, self.thread_id, self.received[:10])
        return {"follow_up": self._brief(event)}

    def _tool_mark_conflict(self, event_ids: list[str]) -> dict:
        missing = [i for i in event_ids if self.calendar.get(i) is None]
        if missing:
            raise ValueError(f"no events {missing}")
        return {"marked": [self._brief(e) for e in self.calendar.mark_conflict(event_ids)]}

    def _tool_finish(self, summary: str) -> dict:
        self.finished = summary
        return {"ok": True}
