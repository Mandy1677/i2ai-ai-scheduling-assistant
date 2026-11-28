"""A simulated dedicated calendar, standing in for the real Google Calendar.

Appointments have a start and end time. Follow-ups are all-day reminders for
requests that still need a human decision. Every event remembers the email
thread it came from, which is how reschedules find the original appointment.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime

CATEGORIES = {
    "patient": (1, "Patient"),
    "pr_partner": (2, "PR partner"),
    "business_personal": (3, "Business / personal"),
    "community_foundation": (4, "Community foundation"),
    "university": (5, "University"),
}

TIME_FORMAT = "%Y-%m-%dT%H:%M"


def parse_time(value: str) -> datetime:
    return datetime.strptime(value, TIME_FORMAT)


def priority_label(category: str) -> str:
    number, label = CATEGORIES[category]
    return f"P{number} {label}"


def _overlap(a: "Event", b: "Event") -> bool:
    if not (a.start and a.end and b.start and b.end):
        return False
    return parse_time(a.start) < parse_time(b.end) and parse_time(b.start) < parse_time(a.end)


@dataclass
class Event:
    id: str
    kind: str  # "appointment" or "follow_up"
    title: str
    category: str
    thread_id: str | None
    start: str | None = None
    end: str | None = None
    date: str | None = None
    conflict_with: list[str] = field(default_factory=list)
    history: list[str] = field(default_factory=list)
    resolved: bool = False

    @property
    def priority(self) -> int:
        return CATEGORIES[self.category][0]

    def display_title(self) -> str:
        if self.kind == "follow_up":
            return f"Follow up · {priority_label(self.category)} · {self.title}"
        base = f"{self.title} · {priority_label(self.category)}"
        return f"Conflict · {base}" if self.conflict_with else base

    def to_dict(self) -> dict:
        data = asdict(self)
        data["priority"] = self.priority
        data["display_title"] = self.display_title()
        return data


class Calendar:
    def __init__(self, events: list[dict] | None = None):
        self.events: dict[str, Event] = {}
        self._counter = 0
        for e in events or []:
            self.events[e["id"]] = Event(
                id=e["id"], kind=e.get("kind", "appointment"), title=e["title"], category=e["category"],
                thread_id=e.get("thread_id"), start=e.get("start"), end=e.get("end"), date=e.get("date"),
            )

    def _next_id(self) -> str:
        """A fresh id that never reuses one already on the calendar (for example a loaded "evt-1")."""
        while True:
            self._counter += 1
            candidate = f"evt-{self._counter}"
            if candidate not in self.events:
                return candidate

    # ---- queries -------------------------------------------------------
    def get(self, event_id: str) -> Event | None:
        return self.events.get(event_id)

    def appointments(self) -> list[Event]:
        return sorted((e for e in self.events.values() if e.kind == "appointment"), key=lambda e: e.start or "")

    def open_follow_ups(self) -> list[Event]:
        return [e for e in self.events.values() if e.kind == "follow_up" and not e.resolved]

    def on_date(self, date: str) -> list[Event]:
        return [e for e in self.appointments() if e.start and e.start.startswith(date)]

    def for_thread(self, thread_id: str) -> list[Event]:
        return [e for e in self.events.values() if e.thread_id == thread_id and not e.resolved]

    def overlapping(self, start: str, end: str, exclude: str | None = None) -> list[Event]:
        s, f = parse_time(start), parse_time(end)
        return [
            e for e in self.appointments()
            if e.id != exclude and e.start and e.end and parse_time(e.start) < f and s < parse_time(e.end)
        ]

    # ---- changes -------------------------------------------------------
    def _resolve_follow_ups(self, thread_id: str | None) -> None:
        for e in self.open_follow_ups():
            if thread_id and e.thread_id == thread_id:
                e.resolved = True
                e.history.append("resolved: appointment confirmed in this thread")

    def create_appointment(self, title: str, start: str, end: str, category: str, thread_id: str | None) -> Event:
        event = Event(id=self._next_id(), kind="appointment", title=title, category=category,
                      thread_id=thread_id, start=start, end=end)
        event.history.append(f"created {start} to {end}")
        self.events[event.id] = event
        self._resolve_follow_ups(thread_id)
        return event

    def move_appointment(self, event_id: str, start: str, end: str) -> Event:
        event = self.events[event_id]
        event.history.append(f"moved from {event.start} to {start}")
        event.start, event.end = start, end
        still_overlapping = {e.id for e in self.overlapping(start, end, exclude=event_id)}
        for other_id in list(event.conflict_with):  # old conflicts may no longer apply
            if other_id not in still_overlapping:
                event.conflict_with.remove(other_id)
                other = self.events.get(other_id)
                if other and event.id in other.conflict_with:
                    other.conflict_with.remove(event.id)
        self._resolve_follow_ups(event.thread_id)
        return event

    def add_follow_up(self, summary: str, category: str, thread_id: str | None, date: str) -> Event:
        for e in self.open_follow_ups():  # one open follow-up per thread, updated in place
            if thread_id and e.thread_id == thread_id:
                e.title, e.category, e.date = summary, category, date
                e.history.append("updated")
                return e
        event = Event(id=self._next_id(), kind="follow_up", title=summary, category=category,
                      thread_id=thread_id, date=date)
        event.history.append("created")
        self.events[event.id] = event
        return event

    def mark_conflict(self, event_ids: list[str]) -> list[Event]:
        """Link each pair of the listed appointments that actually overlaps. If A overlaps B and
        B overlaps C, A and C are not linked unless they overlap each other too."""
        events = [self.events[i] for i in event_ids]
        for e in events:
            for other in events:
                if other.id != e.id and other.id not in e.conflict_with and _overlap(e, other):
                    e.conflict_with.append(other.id)
        return events

    def snapshot(self) -> list[dict]:
        return [e.to_dict() for e in sorted(self.events.values(), key=lambda e: (e.start or e.date or "", e.id))]
