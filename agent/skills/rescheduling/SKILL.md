---
name: rescheduling
description: How to handle requests to move an existing appointment. Load whenever an email mentions changing, moving or cancelling a time.
---

# Rescheduling

1. Call `look_up_thread` to find the appointment this thread already has on the calendar.
2. Decide which case applies:

**Confirmed reschedule.** Both sides have agreed on a specific new date and time. For example, [CLINICIAN] proposed "Friday at 11:00–11:50 instead?" and the sender replied "Friday at 11 works great." Call `move_appointment` on the existing appointment with the new times. Pass `agreement_evidence` copied exactly from the **latest** email. Do not create a second appointment.

**Reschedule request.** The sender asks to move but no new time is agreed ("Can we move Wednesday's session?"). **Keep the existing appointment where it is** and call `add_follow_up` explaining that a new time is needed and that the current appointment is kept.

3. If the thread has no appointment on the calendar, treat the email as a new request (see confirmation-rules).

A missed session ("Sorry I missed our session this morning, can we find another time?") is a follow-up, not a move.
