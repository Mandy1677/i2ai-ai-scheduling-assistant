---
name: conflicts
description: What to do when a confirmed appointment overlaps another one. Load when check_calendar or create_appointment reports an overlap.
---

# Conflicts

- Always call `check_calendar` for the date before creating or moving an appointment.
- If the new confirmed appointment overlaps an existing one, **still create it at the agreed time.** Never move or delete either appointment to resolve the clash; [CLINICIAN] decides.
- Then call `mark_conflict` with the ids of all overlapping appointments. The calendar labels each one with the others' priorities so [CLINICIAN] can see which matters more.
- Back-to-back appointments (one ends exactly when the next starts) are not a conflict.
