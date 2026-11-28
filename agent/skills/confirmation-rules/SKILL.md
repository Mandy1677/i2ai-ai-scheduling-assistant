---
name: confirmation-rules
description: When an email counts as a confirmed appointment and may be added to the calendar. Load before creating any appointment.
---

# Confirmation rules

An appointment goes on the calendar **only when both sides have agreed on a specific date and start time** with [CLINICIAN].

Counts as confirmed:
- "Confirming our session on Thursday, December 3 at 3:00–3:50 pm."
- [CLINICIAN] proposed a specific time earlier in the thread, and the other person now says "Yes, that works." Call `look_up_thread` to see the proposal.
- The sender thanks [CLINICIAN] for agreeing and states the date and time ("Thank you for agreeing! Confirmed: Thursday 2:30–3:30 pm").

Placeholders such as `[HEALTH_DETAIL]` or `[PERSON_1]` do not change this. An email that mentions health details and also confirms a specific time is still a confirmed appointment; just keep the health details out of the title.

Does NOT count as confirmed (add a follow-up instead):
- "Any 30 minutes works for me" or "as soon as possible this week": no specific date and time is agreed.
- A proposal or question: "How about Tuesday at 4 pm?", "Could we find a time next week?"
- A time preference: "I'm usually free afternoons."
- A lone "yes" when the thread shows no specific time was proposed.
- The sender's **own** unrelated commitment: "I have a dentist appointment Thursday at 1." That is not a meeting with [CLINICIAN].

## Times
- Resolve dates like "Thursday" or "tomorrow" from the date the email was received.
- Use local wall-clock times in the form `YYYY-MM-DDTHH:MM`.
- The end time must come from the email or its thread: either an end time ("3:00–3:50 pm") or a duration ("for 50 minutes", "a one-hour call"). Do not assume a default length. If the date and start time are agreed but no end time or duration is stated, do not create the appointment; add a follow-up asking for the length.
- Never invent a date or time that is not in the email or its thread.

## Evidence
When you call `create_appointment`, pass `agreement_evidence`: the exact words from the email or thread that show agreement, copied character for character.
