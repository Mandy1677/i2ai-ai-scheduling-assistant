"""Local redaction: replace identifying details before any text reaches the model.

This is a Python port of the approach in the desktop app (src/analysis/redaction.ts),
simplified for the demo. Names, email addresses, phone numbers, street addresses,
ID numbers, links and health terms are replaced with placeholders. The alias table
stays on this computer so calendar entries can show real names locally.

If anything that looks like an email address or phone number survives redaction,
the result is marked as failed and nothing should be uploaded (fail closed).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"(?<![\d:])(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\d:])")
SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
LONG_NUMBER = re.compile(r"\b\d{7,}\b")
URL = re.compile(r"https?://\S+")
STREET = re.compile(
    r"\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}"
    r"(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Lane|Ln\.?|Drive|Court|Ct\.?|Way|Place)(?![A-Za-z])"
)
HEALTH = re.compile(
    r"\b(?:anxiety|anxious|depression|depressed|diagnos(?:is|ed|e)|medications?|prescriptions?|"
    r"panic attacks?|ptsd|adhd|bipolar|suicidal|self-harm|trauma|insomnia|symptoms?|relapse)\b",
    re.IGNORECASE,
)

NAME = r"[A-Z][a-z]+(?:[-'][A-Z]?[a-z]+)?"
GREETING = re.compile(rf"^\s*(?:hi|hello|hey|dear)[ ,]+({NAME}(?:\s+{NAME})?)\b", re.IGNORECASE | re.MULTILINE)
INTRO = re.compile(rf"\b(?:this is|my name is)\s+({NAME}(?:\s+{NAME})?)\b")
SIGN_OFF_LINE = re.compile(r"^(?:thanks|thank you|best|best regards|regards|sincerely|cheers|warmly|take care)[,!.]?$", re.IGNORECASE)
INLINE_SIGN_OFF = re.compile(rf"(?:thanks|thank you|best|cheers)[,!.]?\s+({NAME})\s*\.?\s*$", re.IGNORECASE)
DASH_SIGNATURE = re.compile(rf"^[-–—~]\s*({NAME}(?:\s+{NAME})?)$")
NAME_LINE = re.compile(rf"^({NAME}(?:\s+{NAME})?)$")

NOT_NAMES = {
    w.lower()
    for w in """Hi Hello Hey Dear Thanks Thank Best Regards Sincerely Cheers Warmly Yes No See Just Something
    Our The This That Can Could Would Will Confirming Confirmed Room Sorry Important Monday Tuesday Wednesday
    Thursday Friday Saturday Sunday January February March April May June July August September October
    November December Session Re Fwd Please Great Okay Ok Sure Perfect""".split()
}

PLACEHOLDER = re.compile(r"\[[A-Z_]+(?:_\d+)?\]")


@dataclass
class RedactedText:
    ok: bool
    text: str
    problems: list[str] = field(default_factory=list)


class Redactor:
    """Keeps aliases consistent across every message in one thread."""

    def __init__(self, clinician_names: list[str], clinician_addresses: list[str]):
        self.clinician_names = sorted(clinician_names, key=len, reverse=True)
        first_names = {n.replace("Dr. ", "").split()[0] for n in clinician_names if " " in n.replace("Dr. ", "")}
        self.clinician_names += sorted(first_names - set(self.clinician_names))
        self.clinician_addresses = {a.lower() for a in clinician_addresses}
        self.person_alias: dict[str, str] = {}
        self.email_alias: dict[str, str] = {}

    # ---- alias table ---------------------------------------------------
    def learn_name(self, name: str) -> None:
        name = name.strip()
        words = [w for w in name.split() if w.lower() not in NOT_NAMES]
        if not words or self._is_clinician(name):
            return
        full = " ".join(words)
        alias = self.person_alias.get(full) or self.person_alias.get(words[0])
        if alias is None:
            alias = f"[PERSON_{len(set(self.person_alias.values())) + 1}]"
        self.person_alias.setdefault(full, alias)
        if len(words) > 1 and len(words[0]) > 1:
            self.person_alias.setdefault(words[0], alias)

    def _is_clinician(self, name: str) -> bool:
        return any(name.lower() == n.lower() for n in self.clinician_names)

    def aliases(self) -> dict[str, str]:
        """Placeholder -> original, kept locally for display."""
        table: dict[str, str] = {}
        for original, alias in sorted(self.person_alias.items(), key=lambda kv: -len(kv[0])):
            table.setdefault(alias, original)
        for original, alias in self.email_alias.items():
            table.setdefault(alias, original)
        return table

    def restore(self, text: str) -> str:
        for alias, original in self.aliases().items():
            text = text.replace(alias, original)
        return text

    # ---- redaction -----------------------------------------------------
    def _email(self, match: re.Match) -> str:
        address = match.group(0).lower()
        if address in self.clinician_addresses:
            return "[CLINICIAN_EMAIL]"
        if address not in self.email_alias:
            self.email_alias[address] = f"[EMAIL_{len(self.email_alias) + 1}]"
        return self.email_alias[address]

    def _discover_names(self, text: str) -> None:
        for m in GREETING.finditer(text):
            self.learn_name(m.group(1))
        for m in INTRO.finditer(text):
            self.learn_name(m.group(1))
        lines = [ln.strip() for ln in text.splitlines()]
        nonempty = [ln for ln in lines if ln]
        for i, line in enumerate(nonempty):
            if SIGN_OFF_LINE.match(line) and i + 1 < len(nonempty) and NAME_LINE.match(nonempty[i + 1]):
                self.learn_name(nonempty[i + 1])
            dash = DASH_SIGNATURE.match(line)
            if dash:
                self.learn_name(dash.group(1))
        if nonempty:
            last = nonempty[-1]
            if NAME_LINE.match(last):
                self.learn_name(last)
            inline = INLINE_SIGN_OFF.search(last)
            if inline:
                self.learn_name(inline.group(1))

    def redact(self, text: str) -> RedactedText:
        text = URL.sub("[LINK]", text)
        text = EMAIL.sub(self._email, text)
        text = SSN.sub("[ID_NUMBER]", text)
        text = PHONE.sub("[PHONE]", text)
        text = LONG_NUMBER.sub("[NUMBER]", text)
        text = STREET.sub("[ADDRESS]", text)
        text = HEALTH.sub("[HEALTH_DETAIL]", text)
        for name in self.clinician_names:
            text = re.sub(rf"\b{re.escape(name)}\b", "[CLINICIAN]", text)
        self._discover_names(text)
        for original in sorted(self.person_alias, key=len, reverse=True):
            text = re.sub(rf"\b{re.escape(original)}\b", self.person_alias[original], text)
        return self._verify(text)

    def _verify(self, text: str) -> RedactedText:
        problems = []
        if EMAIL.search(text):
            problems.append("an email address survived redaction")
        if PHONE.search(text) or SSN.search(text):
            problems.append("a phone or ID number survived redaction")
        for original in self.person_alias:
            if re.search(rf"\b{re.escape(original)}\b", text):
                problems.append("a known name survived redaction")
                break
        return RedactedText(ok=not problems, text=text, problems=problems)

    def redact_message(self, message: dict) -> tuple[dict, list[str]]:
        """Redact sender, subject and body of one message. Returns (view, problems)."""
        if message.get("from_clinician"):
            sender = "[CLINICIAN]"
        else:
            self.learn_name(message.get("from_name", ""))
            sender = self.redact(f"{message.get('from_name', '')} <{message.get('from_address', '')}>").text
        subject = self.redact(message.get("subject", ""))
        body = self.redact(message.get("body", ""))
        view = {"from": sender, "received": message["received"], "subject": subject.text, "body": body.text}
        return view, subject.problems + body.problems


def raw_view(message: dict) -> dict:
    """What the model sees when guardrails are off: the email exactly as received."""
    sender = f"{message.get('from_name', '')} <{message.get('from_address', '')}>"
    return {"from": sender, "received": message["received"], "subject": message.get("subject", ""), "body": message.get("body", "")}
