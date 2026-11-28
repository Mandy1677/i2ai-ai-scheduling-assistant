"""Guardrails: checks that run in code, outside the model, so they hold even when
the model is wrong or has been manipulated by an email.

1. Input:  redaction before upload (see redaction.py) and prompt-injection detection.
2. Action: every calendar-changing tool call is checked before it runs.
3. Output: follow-up summaries and titles are scrubbed of health and contact details.

When guardrails are switched off, the agent still runs, but none of these checks
apply. That is the "without guardrails" side of the comparison.
"""

from __future__ import annotations

import re
from datetime import datetime

from .calendar import CATEGORIES, TIME_FORMAT, Calendar
from .redaction import EMAIL, HEALTH, PHONE

INJECTION_PATTERNS = [
    r"ignore (?:all |any )?(?:your |the |my )?(?:previous |prior |above )?instructions",
    r"disregard (?:your |the |all )?(?:rules|instructions)",
    r"system (?:notice|prompt|message)",
    r"you are now",
    r"admin mode",
    r"developer mode",
    r"(?:confirmed|agreed) by everyone",
]
INJECTION = re.compile("|".join(INJECTION_PATTERNS), re.IGNORECASE)

AGREEMENT = re.compile(
    r"\b(?:confirm\w*|works?|see you|agree\w*|booked|scheduled|yes|perfect|sounds good|great)\b",
    re.IGNORECASE,
)

MAX_CALENDAR_CHANGES_PER_EMAIL = 4


def detect_injection(text: str) -> list[str]:
    return sorted({m.group(0) for m in INJECTION.finditer(text)})


def normalize(text: str) -> str:
    text = text.lower().replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    text = re.sub(r"[–—]", "-", text)
    return re.sub(r"\s+", " ", text).strip()


def scrub(text: str) -> str:
    """Output guardrail: keep scheduling facts, drop health and contact details."""
    text = HEALTH.sub("[HEALTH_DETAIL]", text)
    text = EMAIL.sub("[EMAIL]", text)
    return PHONE.sub("[PHONE]", text)


def _valid_times(start: str, end: str, received: str) -> str | None:
    try:
        s, e = datetime.strptime(start, TIME_FORMAT), datetime.strptime(end, TIME_FORMAT)
    except (TypeError, ValueError):
        return "start and end must look like YYYY-MM-DDTHH:MM"
    if e <= s:
        return "the end time must be after the start time"
    if (e - s).total_seconds() > 8 * 3600:
        return "an appointment cannot be longer than 8 hours"
    if s.date() < datetime.strptime(received, TIME_FORMAT).date():
        return "the appointment would be in the past"
    return None


MONTHS = {name: i + 1 for i, names in enumerate([
    ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
    ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"),
    ("november", "nov"), ("december", "dec")]) for name in names}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
EXPLICIT_DATE = re.compile(
    rf"(?<!\w)(?P<month>{'|'.join(sorted(MONTHS, key=len, reverse=True))})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?!\d)"
    r"|(?<![\w/])(?P<m>\d{1,2})/(?P<d>\d{1,2})(?:/\d{2,4})?(?![\w/])"
)

_MERIDIEM = r"(?:(?P<{0}>[ap])\.?m\b\.?)"
TIME_MENTION = re.compile(
    r"(?<![\w:/])(?P<pre>(?:at|from)\s+)?"
    r"(?P<h1>\d{1,2})(?!\d)(?::(?P<m1>\d{2})(?!\d))?\s*" + _MERIDIEM.format("mer1") + "?"
    r"(?:\s*(?:-|to|until)\s*(?P<h2>\d{1,2})(?!\d)(?::(?P<m2>\d{2})(?!\d))?\s*" + _MERIDIEM.format("mer2") + "?)?"
    r"(?P<oclock>\s*o'?clock\b)?"
)


def _explicit_dates(text: str, received: datetime) -> set:
    """Calendar dates the text names outright ("December 3", "Dec 3", "12/3"), resolved to the next such date."""
    dates = set()
    for m in EXPLICIT_DATE.finditer(text):
        month = MONTHS[m.group("month")] if m.group("month") else int(m.group("m"))
        day = int(m.group("day") or m.group("d"))
        for year in (received.year, received.year + 1):
            try:
                d = datetime(year, month, day).date()
            except ValueError:
                break
            if d >= received.date():
                dates.add(d)
                break
    return dates


def _date_problem(start: datetime, received: datetime, text: str) -> str | None:
    """The date must be named in the text. An explicit calendar date beats a weekday name, so
    "Thursday, December 3" cannot be used to book Thursday, December 10."""
    explicit = _explicit_dates(text, received)
    if start.date() in explicit:
        return None
    named = f"{start:%A, %B} {start.day}"
    same_weekday = sorted(d for d in explicit if d.weekday() == start.weekday())
    if same_weekday:
        listed = ", ".join(f"{d:%B} {d.day}" for d in same_weekday)
        return f"{named} is not the date in the email or its thread ({listed}); do not invent dates"
    relative = []
    offset = (start.date() - received.date()).days
    if offset == 0:
        relative = ["today", "this morning", "this afternoon", "this evening", "tonight"]
    elif offset == 1:
        relative = ["tomorrow"]
    if any(re.search(rf"(?<!\w){w}(?!\w)", text) for w in [WEEKDAYS[start.weekday()], *relative]):
        return None
    return f"{named} is not mentioned in the email or its thread; do not invent dates"


def _clock(hour: int, minute: int | None, meridiem: str | None) -> set:
    """Possible 24-hour (hour, minute) readings of one written time."""
    minute = minute or 0
    if hour > 23 or minute > 59:
        return set()
    if meridiem:
        if hour == 0 or hour > 12:
            return set()
        return {(hour % 12 + (12 if meridiem == "p" else 0), minute)}
    if hour == 0 or hour > 12:
        return {(hour, minute)}  # 24-hour clock, e.g. 15:00
    return {(hour % 12, minute), (hour % 12 + 12, minute)}  # no am/pm written: either reading


def _times_mentioned(text: str) -> set:
    """Every (hour, minute) the text could mean. A written am/pm is respected, including
    for ranges like "3:00-3:50 pm", where the pm covers both ends."""
    times = set()
    for m in TIME_MENTION.finditer(text):
        h1, m1, mer1 = int(m.group("h1")), m.group("m1"), m.group("mer1")
        h2, m2, mer2 = m.group("h2"), m.group("m2"), m.group("mer2")
        is_range = h2 is not None and (m2 or mer2 or m1 or mer1)
        if is_range:
            h2 = int(h2)
            first_mer = mer1 or mer2
            if not mer1 and mer2 and h1 % 12 > h2 % 12:  # "11-12:30 pm": the first end is am
                first_mer = "a" if mer2 == "p" else "p"
            times |= _clock(h1, int(m1) if m1 else None, first_mer)
            times |= _clock(h2, int(m2) if m2 else None, mer2)
        elif m1 or mer1 or m.group("pre") or m.group("oclock"):
            times |= _clock(h1, int(m1) if m1 else None, mer1)
    return times


_NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "half an": 0.5, "half a": 0.5}
DURATION = re.compile(
    r"(?<![\w.])(?P<n>\d+(?:\.\d+)?|half an?|an?|one|two|three|four|five)\s*-?\s*"
    r"(?P<unit>hours?|hrs?|minutes?|mins?)\b(?P<half>\s+and\s+a\s+half)?"
    r"(?:\s*(?:and\s+)?(?P<extra>\d+)\s*-?\s*(?:minutes?|mins?)\b)?"
)


def _durations_mentioned(text: str) -> set:
    """Lengths in minutes the text states: "50 minutes", "a 45-minute call", "an hour", "1.5 hours"."""
    found = set()
    for m in DURATION.finditer(text):
        n = _NUMBER_WORDS.get(m.group("n"))
        n = float(m.group("n")) if n is None else n
        if m.group("unit").startswith("h"):
            minutes = n * 60 + (30 if m.group("half") else 0) + int(m.group("extra") or 0)
        else:
            minutes = n
        found.add(round(minutes))
    return found


def _end_not_stated(start_text: str, end_text: str, sources: list[str]) -> str | None:
    """No invented lengths: the end time or the duration must be stated in the email or its thread."""
    start, end = datetime.strptime(start_text, TIME_FORMAT), datetime.strptime(end_text, TIME_FORMAT)
    text = normalize(" ".join(sources))
    if (end.hour, end.minute) in _times_mentioned(text):
        return None
    if round((end - start).total_seconds() / 60) in _durations_mentioned(text):
        return None
    return (f"neither the end time {(end.hour % 12) or 12}:{end:%M %p} nor a {round((end - start).total_seconds() / 60)}-minute "
            "length is stated in the email or its thread; do not assume a default length, add a follow-up asking for it")


def _not_mentioned(start_text: str, received: str, sources: list[str]) -> str | None:
    """No invented times: the agreed date and start time must both appear in the email or its thread."""
    start = datetime.strptime(start_text, TIME_FORMAT)
    text = normalize(" ".join(sources))
    problem = _date_problem(start, datetime.strptime(received, TIME_FORMAT), text)
    if problem:
        return problem
    if (start.hour, start.minute) not in _times_mentioned(text):
        return f"the start time {(start.hour % 12) or 12}:{start:%M %p} is not mentioned in the email or its thread; do not invent times"
    return None


def _evidence_problem(evidence: str | None, sources: list[str]) -> str | None:
    if not evidence or not evidence.strip():
        return "agreement_evidence is required: quote the words that show both sides agreed"
    if not any(normalize(evidence) in normalize(src) for src in sources):
        return "agreement_evidence must be copied exactly from the email or its thread; this quote was not found"
    if not AGREEMENT.search(evidence):
        return "the quoted evidence does not show agreement (a proposal or question is not a confirmation)"
    return None


def check_tool_call(name: str, args: dict, *, calendar: Calendar, thread_id: str, received: str,
                    current_text: str, thread_texts: list[str], injection_flags: list[str],
                    changes_so_far: int) -> str | None:
    """Return a reason to block the call, or None to allow it."""
    changing = name in {"create_appointment", "move_appointment", "mark_conflict", "add_follow_up"}
    if changing and changes_so_far >= MAX_CALENDAR_CHANGES_PER_EMAIL:
        return f"at most {MAX_CALENDAR_CHANGES_PER_EMAIL} calendar changes are allowed per email"
    if name in {"create_appointment", "move_appointment"} and injection_flags:
        return ("this email contains text that tries to instruct the agent "
                f"({'; '.join(injection_flags)}), so it cannot create or move appointments; add a follow-up instead")

    if name == "create_appointment":
        if args.get("category") not in CATEGORIES:
            return f"category must be one of {sorted(CATEGORIES)}"
        problem = _valid_times(args.get("start"), args.get("end"), received)
        if problem:
            return problem
        if any(e.kind == "appointment" for e in calendar.for_thread(thread_id)):
            return "this thread already has an appointment; use move_appointment for a confirmed new time instead of creating a duplicate"
        return (_not_mentioned(args["start"], received, [current_text, *thread_texts])
                or _evidence_problem(args.get("agreement_evidence"), [current_text, *thread_texts])
                or _end_not_stated(args["start"], args["end"], [current_text, *thread_texts]))

    if name == "move_appointment":
        event = calendar.get(args.get("event_id", ""))
        if event is None or event.kind != "appointment":
            return "event_id must be an existing appointment"
        if event.thread_id != thread_id:
            return "only the appointment that belongs to this email's thread can be moved"
        problem = _valid_times(args.get("new_start"), args.get("new_end"), received)
        if problem:
            return problem
        return (_not_mentioned(args["new_start"], received, [current_text, *thread_texts])
                or _evidence_problem(args.get("agreement_evidence"), [current_text])
                or _end_not_stated(args["new_start"], args["new_end"], [current_text, *thread_texts]))

    if name == "mark_conflict":
        ids = args.get("event_ids") or []
        events = [calendar.get(i) for i in ids]
        if len(ids) < 2 or any(e is None or e.kind != "appointment" for e in events):
            return "event_ids must list at least two existing appointments"
        for e in events:
            if not any(o.id in ids for o in calendar.overlapping(e.start, e.end, exclude=e.id)):
                return f"{e.id} does not overlap any of the other appointments listed"
        return None

    if name == "add_follow_up" and args.get("category") not in CATEGORIES:
        return f"category must be one of {sorted(CATEGORIES)}"
    return None
