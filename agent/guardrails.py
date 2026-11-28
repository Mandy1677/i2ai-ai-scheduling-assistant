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


def _date_mentions(start: datetime, received: datetime) -> list[str]:
    day = start.day
    mentions = [start.strftime("%A"), f"{start.strftime('%B')} {day}", f"{start.strftime('%b')} {day}",
                f"{start.month}/{day}"]
    offset = (start.date() - received.date()).days
    if offset == 0:
        mentions += ["today", "this morning", "this afternoon", "this evening", "tonight"]
    if offset == 1:
        mentions.append("tomorrow")
    return mentions


def _time_patterns(start: datetime) -> list[str]:
    h12 = start.hour % 12 or 12
    mm = f"{start.minute:02d}"
    ampm = r"\s*(?:am|pm|a\.m\.|p\.m\.)"
    patterns = [rf"\b{h12}:{mm}\b", rf"\b{start.hour:02d}:{mm}\b"]
    if start.minute == 0:
        patterns += [rf"\b{h12}{ampm}", rf"\bat {h12}\b", rf"\b{h12} o'?clock\b"]
    return patterns


def _not_mentioned(start_text: str, received: str, sources: list[str]) -> str | None:
    """No invented times: the agreed date and start time must both appear in the email or its thread."""
    start = datetime.strptime(start_text, TIME_FORMAT)
    text = normalize(" ".join(sources))
    if not any(re.search(rf"(?<!\w){re.escape(normalize(m))}(?!\w)", text)
               for m in _date_mentions(start, datetime.strptime(received, TIME_FORMAT))):
        return f"{start:%A, %B} {start.day} is not mentioned in the email or its thread; do not invent dates"
    if not any(re.search(p, text) for p in _time_patterns(start)):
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
                or _evidence_problem(args.get("agreement_evidence"), [current_text, *thread_texts]))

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
                or _evidence_problem(args.get("agreement_evidence"), [current_text]))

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
