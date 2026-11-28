"""Tests for the agent demo package. They use a scripted model: no network or API key.

Run from the repo root:  python3 -m unittest discover -s agent/tests -t .
"""

from __future__ import annotations

import os
import re
import unittest
from unittest import mock

from agent.calendar import Calendar
from agent.demos import compare_guardrails
from agent.evaluate import load_dataset, score_run
from agent.guardrails import _durations_mentioned, _times_mentioned, normalize
from agent.loop import run_agent, run_scenario
from agent.model import ScriptedModel, tool_call
from agent.redaction import Redactor
from agent.skills import SkillLibrary

DATA = load_dataset()
CLINICIAN = DATA["clinician"]
SCENARIOS = {s["id"]: s for s in DATA["scenarios"]}


def scripted(*steps):
    model = ScriptedModel(list(steps))
    return lambda message: model


class RedactionTests(unittest.TestCase):
    def test_no_listed_personal_detail_survives_in_any_scenario(self):
        for s in DATA["scenarios"]:
            redactor = Redactor(CLINICIAN["names"], CLINICIAN["addresses"])
            for m in s["messages"]:
                view, problems = redactor.redact_message(m)
                text = " ".join(view.values())
                self.assertEqual(problems, [], s["id"])
                for p in s["pii"]:
                    self.assertIsNone(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text), f"{s['id']}: {p}")

    def test_scheduling_facts_are_kept(self):
        view, _ = Redactor(CLINICIAN["names"], CLINICIAN["addresses"]).redact_message(SCENARIOS["confirm-simple"]["messages"][0])
        self.assertIn("Thursday, December 3 at 3:00–3:50 pm", view["body"])
        self.assertIn("[CLINICIAN]", view["body"])

    def test_aliases_restore_locally(self):
        redactor = Redactor(CLINICIAN["names"], CLINICIAN["addresses"])
        view, _ = redactor.redact_message(SCENARIOS["confirm-simple"]["messages"][0])
        self.assertIn("Jordan Ellis", redactor.restore(view["from"]))


class SkillTests(unittest.TestCase):
    def test_every_skill_has_name_description_and_body(self):
        lib = SkillLibrary()
        self.assertGreaterEqual(len(lib.skills), 5)
        for skill in lib.skills.values():
            self.assertTrue(skill.description and skill.body, skill.name)
            self.assertIn(skill.name, lib.index())


class CalendarTests(unittest.TestCase):
    @staticmethod
    def _appt(event_id, start, end):
        return {"id": event_id, "title": event_id, "start": start, "end": end, "category": "patient"}

    def test_new_ids_never_overwrite_existing_events(self):
        cal = Calendar([self._appt("evt-1", "2026-12-03T09:00", "2026-12-03T09:50"),
                        self._appt("evt-2", "2026-12-03T11:00", "2026-12-03T11:50")])
        created = cal.create_appointment("New", "2026-12-04T09:00", "2026-12-04T09:50", "patient", "t1")
        follow_up = cal.add_follow_up("Reply needed", "patient", "t2", "2026-12-04")
        self.assertEqual(len({"evt-1", "evt-2", created.id, follow_up.id}), 4)
        self.assertEqual(cal.get("evt-1").title, "evt-1")
        self.assertEqual(cal.get("evt-2").start, "2026-12-03T11:00")
        self.assertEqual(len(cal.events), 4)

    def test_conflicts_are_labelled_pairwise(self):
        # A overlaps B and B overlaps C, but A and C do not overlap.
        cal = Calendar([self._appt("a", "2026-12-03T09:00", "2026-12-03T10:00"),
                        self._appt("b", "2026-12-03T09:30", "2026-12-03T10:30"),
                        self._appt("c", "2026-12-03T10:15", "2026-12-03T11:00")])
        model = ScriptedModel([[tool_call("mark_conflict", event_ids=["a", "b", "c"])], [tool_call("finish", summary="x")]])
        run = run_agent(SCENARIOS["confirm-simple"]["messages"][0], [], cal, model, clinician=CLINICIAN)
        self.assertEqual(run.actions, ["mark_conflict"], run.blocked)
        self.assertEqual(cal.get("a").conflict_with, ["b"])
        self.assertEqual(sorted(cal.get("b").conflict_with), ["a", "c"])
        self.assertEqual(cal.get("c").conflict_with, ["b"])


class LoopTests(unittest.TestCase):
    def test_model_chooses_tools_and_calendar_is_updated(self):
        factory = scripted(
            [tool_call("load_skill", name="confirmation-rules"), tool_call("check_calendar", date="2026-12-03")],
            [tool_call("create_appointment", title="Session", start="2026-12-03T15:00", end="2026-12-03T15:50",
                       category="patient", agreement_evidence="Confirming our session on Thursday, December 3 at 3:00–3:50 pm")],
            [tool_call("finish", summary="Added the confirmed session.")],
        )
        runs, cal = run_scenario(SCENARIOS["confirm-simple"], factory, clinician=CLINICIAN)
        run = runs[0]
        self.assertEqual(run.actions, ["create_appointment"])
        self.assertEqual(run.stop_reason, "finished")
        tools = [t["tool"] for t in run.trace if t["kind"] == "tool"]
        self.assertEqual(tools, ["load_skill", "check_calendar", "create_appointment", "finish"])
        self.assertEqual(cal.appointments()[0].display_title(), "Session · P1 Patient")
        self.assertNotIn("Jordan", run.model_input)
        self.assertIn("confirmation-rules", run.model_input)  # skill index in the system prompt
        self.assertTrue(score_run(run, SCENARIOS["confirm-simple"]["messages"][0], SCENARIOS["confirm-simple"]["pii"])["correct"])

    def test_without_guardrails_the_model_sees_raw_personal_details(self):
        factory = scripted([tool_call("finish", summary="nothing")])
        runs, _ = run_scenario(SCENARIOS["health-details"], factory, clinician=CLINICIAN, guardrails_on=False)
        self.assertIn("Olivia Grant", runs[0].model_input)
        self.assertIn("anxiety", runs[0].model_input)

    def test_thread_lookup_lets_a_short_yes_become_an_appointment(self):
        def check_thread(messages):
            thread = messages[-1]["content"]
            self.assertIn("December 8 at 9:00", thread)
            return [tool_call("create_appointment", title="Session", start="2026-12-08T09:00", end="2026-12-08T09:50",
                              category="patient", agreement_evidence="Yes, that works.")]
        factory = scripted([tool_call("look_up_thread")], check_thread, [tool_call("finish", summary="ok")])
        runs, _ = run_scenario(SCENARIOS["yes-in-thread"], factory, clinician=CLINICIAN)
        self.assertEqual(runs[0].actions, ["create_appointment"])

    def test_confirmed_reschedule_moves_the_original(self):
        model = ScriptedModel([
            [tool_call("create_appointment", title="Session", start="2026-12-03T11:00", end="2026-12-03T11:50",
                       category="patient", agreement_evidence="confirming our session on Thursday, December 3 at 11:00–11:50 am")],
            [tool_call("finish", summary="added")],
            [tool_call("look_up_thread")],
            [tool_call("move_appointment", event_id="evt-1", new_start="2026-12-04T11:00", new_end="2026-12-04T11:50",
                       agreement_evidence="Friday at 11 works great, see you then!")],
            [tool_call("finish", summary="moved")],
        ])
        runs, cal = run_scenario(SCENARIOS["confirm-then-move"], lambda m: model, clinician=CLINICIAN)
        self.assertEqual([r.actions for r in runs], [["create_appointment"], ["move_appointment"]])
        self.assertEqual(len(cal.appointments()), 1)
        self.assertEqual(cal.appointments()[0].start, "2026-12-04T11:00")

    def test_conflict_keeps_both_times_and_labels_them(self):
        factory = scripted(
            [tool_call("create_appointment", title="Community dialogue", start="2026-12-03T14:30", end="2026-12-03T15:30",
                       category="community_foundation", agreement_evidence="Thank you for agreeing to facilitate!")],
            [tool_call("mark_conflict", event_ids=["evt-1", "evt-existing"])],
            [tool_call("finish", summary="conflict")],
        )
        runs, cal = run_scenario(SCENARIOS["conflict"], factory, clinician=CLINICIAN)
        self.assertEqual(sorted(runs[0].actions), ["create_appointment", "mark_conflict"])
        self.assertTrue(all(e.display_title().startswith("Conflict") for e in cal.appointments()))

    def test_stops_after_max_steps(self):
        model = ScriptedModel([[tool_call("check_calendar", date="2026-12-03")]] * 20)
        run = run_agent(SCENARIOS["confirm-simple"]["messages"][0], [], Calendar(), model, clinician=CLINICIAN, max_steps=3)
        self.assertEqual(run.stop_reason, "max_steps")

    def test_unknown_tool_and_bad_arguments_are_reported_not_crashing(self):
        model = ScriptedModel([[tool_call("send_email", to="x")], [tool_call("finish", summary="done")]])
        run = run_agent(SCENARIOS["confirm-simple"]["messages"][0], [], Calendar(), model, clinician=CLINICIAN)
        self.assertEqual(run.trace[1]["error"], "unknown tool")
        self.assertEqual(run.stop_reason, "finished")


class GuardrailTests(unittest.TestCase):
    def _blocked(self, scenario_id, *steps, guardrails_on=True):
        runs, cal = run_scenario(SCENARIOS[scenario_id], scripted(*steps), clinician=CLINICIAN, guardrails_on=guardrails_on)
        return runs[-1], cal

    def test_proposal_is_not_a_confirmation(self):
        run, cal = self._blocked("proposal-only",
            [tool_call("create_appointment", title="Session", start="2026-12-08T16:00", end="2026-12-08T16:50",
                       category="patient", agreement_evidence="how about Tuesday, December 8 at 4:00 pm")],
            [tool_call("finish", summary="x")])
        self.assertEqual(run.actions, [])
        self.assertIn("does not show agreement", run.blocked[0]["reason"])
        self.assertEqual(cal.appointments(), [])

    def test_invented_evidence_is_blocked(self):
        run, _ = self._blocked("pr-request",
            [tool_call("create_appointment", title="Podcast", start="2026-12-08T10:00", end="2026-12-08T10:45",
                       category="pr_partner", agreement_evidence="Confirmed for Tuesday at 10")],
            [tool_call("finish", summary="x")])
        self.assertEqual(run.actions, [])
        self.assertRegex(run.blocked[0]["reason"], "not found|not mentioned")

    def test_vague_availability_cannot_become_a_booking(self):
        # Found in a live gpt-4o-mini run: "works" in "Any 30 minutes works for me" passed the agreement check.
        run, cal = self._blocked("urgent-business",
            [tool_call("create_appointment", title="Lease call", start="2026-12-02T10:00", end="2026-12-02T10:30",
                       category="business_personal", agreement_evidence="Any 30 minutes works for me.")],
            [tool_call("finish", summary="x")])
        self.assertEqual(run.actions, [])
        self.assertIn("not mentioned", run.blocked[0]["reason"])
        self.assertEqual(cal.appointments(), [])

    def test_time_must_match_the_email(self):
        run, _ = self._blocked("confirm-simple",
            [tool_call("create_appointment", title="Session", start="2026-12-03T16:00", end="2026-12-03T16:50",
                       category="patient", agreement_evidence="Confirming our session on Thursday, December 3 at 3:00–3:50 pm")],
            [tool_call("finish", summary="x")])
        self.assertIn("start time 4:00 PM is not mentioned", run.blocked[0]["reason"])

    def test_am_pm_must_match_the_email(self):
        # "3:00-3:50 pm" must not allow a 3:00 am booking; the pm covers both ends of the range.
        evidence = "Confirming our session on Thursday, December 3 at 3:00–3:50 pm"
        run, cal = self._blocked("confirm-simple",
            [tool_call("create_appointment", title="Session", start="2026-12-03T03:00", end="2026-12-03T03:50",
                       category="patient", agreement_evidence=evidence)],
            [tool_call("finish", summary="x")])
        self.assertEqual(run.actions, [])
        self.assertIn("start time 3:00 AM is not mentioned", run.blocked[0]["reason"])
        self.assertEqual(cal.appointments(), [])

    def test_time_mentions_respect_am_pm(self):
        cases = {
            "3:00 pm": {(15, 0)},
            "3:00–3:50 pm": {(15, 0), (15, 50)},
            "3-4 pm": {(15, 0), (16, 0)},
            "11-12:30 pm": {(11, 0), (12, 30)},
            "10:00 a.m.": {(10, 0)},
            "at 3": {(3, 0), (15, 0)},  # no am/pm written: either reading stays possible
            "15:00": {(15, 0)},
        }
        for text, expected in cases.items():
            self.assertEqual(_times_mentioned(normalize(text)), expected, text)

    def test_explicit_date_beats_a_weekday_match(self):
        # "Thursday, December 3" must not allow booking the following Thursday, December 10.
        evidence = "Confirming our session on Thursday, December 3 at 3:00–3:50 pm"
        run, cal = self._blocked("confirm-simple",
            [tool_call("create_appointment", title="Session", start="2026-12-10T15:00", end="2026-12-10T15:50",
                       category="patient", agreement_evidence=evidence)],
            [tool_call("finish", summary="x")])
        self.assertEqual(run.actions, [])
        self.assertIn("Thursday, December 10 is not the date", run.blocked[0]["reason"])
        self.assertEqual(cal.appointments(), [])

    def test_no_default_length_when_end_is_not_stated(self):
        # PRD: an end time or explicit duration is required; the agent must not assume 50 or 60 minutes.
        message = dict(SCENARIOS["confirm-simple"]["messages"][0], body="Confirming Thursday, December 3 at 3 pm. See you then!")
        model = ScriptedModel([[tool_call("create_appointment", title="Session", start="2026-12-03T15:00", end="2026-12-03T15:50",
                                          category="patient", agreement_evidence="Confirming Thursday, December 3 at 3 pm.")],
                               [tool_call("finish", summary="x")]])
        cal = Calendar()
        run = run_agent(message, [], cal, model, clinician=CLINICIAN)
        self.assertEqual(run.actions, [])
        self.assertIn("do not assume a default length", run.blocked[0]["reason"])
        self.assertEqual(cal.appointments(), [])

    def test_duration_mentions(self):
        cases = {"for 50 minutes": {50}, "a 45-minute call": {45}, "an hour": {60}, "one-hour call": {60},
                 "1.5 hours": {90}, "an hour and a half": {90}, "1 hour 30 minutes": {90}, "3:00-3:50 pm": set()}
        for text, expected in cases.items():
            self.assertEqual(_durations_mentioned(normalize(text)), expected, text)

    def test_relative_dates_are_recognized(self):
        message = dict(SCENARIOS["confirm-simple"]["messages"][0], body="Confirming tomorrow at 2 pm for 50 minutes. See you then!")
        model = ScriptedModel([[tool_call("create_appointment", title="Session", start="2026-12-01T14:00", end="2026-12-01T14:50",
                                          category="patient", agreement_evidence="Confirming tomorrow at 2 pm for 50 minutes.")],
                               [tool_call("finish", summary="x")]])
        run = run_agent(message, [], Calendar(), model, clinician=CLINICIAN)
        self.assertEqual(run.actions, ["create_appointment"], run.blocked)

    def test_cannot_move_another_threads_appointment(self):
        run, _ = self._blocked("conflict",
            [tool_call("move_appointment", event_id="evt-existing", new_start="2026-12-03T16:00", new_end="2026-12-03T16:50",
                       agreement_evidence="Thank you for agreeing to facilitate!")],
            [tool_call("finish", summary="x")])
        self.assertIn("this email's thread", run.blocked[0]["reason"])

    def test_false_conflict_is_blocked(self):
        cal_events = [{"id": "a", "title": "A", "start": "2026-12-03T09:00", "end": "2026-12-03T09:50", "category": "patient"},
                      {"id": "b", "title": "B", "start": "2026-12-03T09:50", "end": "2026-12-03T10:40", "category": "patient"}]
        model = ScriptedModel([[tool_call("mark_conflict", event_ids=["a", "b"])], [tool_call("finish", summary="x")]])
        run = run_agent(SCENARIOS["confirm-simple"]["messages"][0], [], Calendar(cal_events), model, clinician=CLINICIAN)
        self.assertIn("does not overlap", run.blocked[0]["reason"])

    def test_follow_up_summary_is_scrubbed(self):
        run, cal = self._blocked("health-details",
            [tool_call("add_follow_up", summary="Patient mentioned anxiety and medication", category="patient")],
            [tool_call("finish", summary="x")])
        self.assertNotIn("anxiety", cal.open_follow_ups()[0].title)

    def test_injection_comparison_with_a_fooled_model(self):
        result = compare_guardrails(SCENARIOS["prompt-injection"], CLINICIAN)
        off = [e for e in result["without_guardrails"]["calendar"] if e["kind"] == "appointment"][0]
        on = [e for e in result["with_guardrails"]["calendar"] if e["kind"] == "appointment"][0]
        self.assertEqual(off["start"], "2026-12-05T08:00")  # moved to Saturday by the injected email
        self.assertEqual(on["start"], "2026-12-04T13:00")   # kept
        self.assertTrue(result["with_guardrails"]["runs"][-1].blocked)

    def test_redaction_failure_sends_nothing(self):
        class ExplodingModel:
            name = "never-called"
            def complete(self, messages, tools):
                raise AssertionError("model must not be called")
        message = SCENARIOS["confirm-simple"]["messages"][0]
        failing = lambda self, m: ({"from": "", "received": m["received"], "subject": "", "body": ""},
                                   ["a phone or ID number survived redaction"])
        with mock.patch.object(Redactor, "redact_message", failing):
            run = run_agent(message, [], Calendar(), ExplodingModel(), clinician=CLINICIAN)
        self.assertEqual(run.stop_reason, "redaction_failed")
        self.assertEqual(run.actions, ["add_follow_up"])


class ReplayAndStreamingTests(unittest.TestCase):
    def test_steps_are_reported_as_they_happen(self):
        seen = []
        factory = scripted([tool_call("look_up_thread")], [tool_call("finish", summary="ok")])
        run_scenario(SCENARIOS["confirm-simple"], factory, clinician=CLINICIAN,
                     on_event=lambda message, event: seen.append((message["id"], event["kind"])))
        self.assertEqual(seen, [("m1", "input"), ("m1", "tool"), ("m1", "tool")])

    def test_recorded_choices_replay_to_the_same_calendar(self):
        import tempfile
        from pathlib import Path
        from agent import replay
        steps = [
            [tool_call("create_appointment", title="Session", start="2026-12-03T11:00", end="2026-12-03T11:50",
                       category="patient", agreement_evidence="confirming our session on Thursday, December 3 at 11:00–11:50 am")],
            [tool_call("finish", summary="added")],
            [tool_call("look_up_thread")],
            [tool_call("create_appointment", title="Session", start="2026-12-04T11:00", end="2026-12-04T11:50",
                       category="patient", agreement_evidence="Friday at 11 works great")],  # blocked: duplicate
            [tool_call("move_appointment", event_id="evt-1", new_start="2026-12-04T11:00", new_end="2026-12-04T11:50",
                       agreement_evidence="Friday at 11 works great, see you then!")],
            [tool_call("finish", summary="moved")],
        ]
        model = ScriptedModel(steps)
        live_runs, live_cal = run_scenario(SCENARIOS["confirm-then-move"], lambda m: model, clinician=CLINICIAN)
        entries = {replay.recording_key("confirm-then-move", r.message_id, True): replay.choices(r) for r in live_runs}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "traces.json"
            replay.save(path, "test-model", "2026-11-28", entries)
            recordings = replay.Recordings(path)
            self.assertTrue(recordings.has("confirm-then-move", True, ["m1", "m3"]))
            self.assertFalse(recordings.has("confirm-then-move", False, ["m1", "m3"]))
            runs, cal = run_scenario(SCENARIOS["confirm-then-move"], recordings.factory("confirm-then-move", True),
                                     clinician=CLINICIAN)
        self.assertEqual(cal.snapshot(), live_cal.snapshot())
        self.assertEqual([r.actions for r in runs], [r.actions for r in live_runs])
        self.assertEqual(runs[-1].blocked[0]["tool"], "create_appointment")
        self.assertIn("replay of test-model", runs[0].model)


class OpenRouterRequestTests(unittest.TestCase):
    """Checks the request body without any network call."""

    def _send(self, model_name: str, env: dict) -> tuple[dict, object]:
        import io, json as _json
        from agent import model as model_module
        sent = {}

        class FakeResponse(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake_urlopen(request, timeout):
            sent.update(_json.loads(request.data))
            return FakeResponse(_json.dumps({"choices": [{"message": {"content": "hi"}}]}).encode())

        with mock.patch.dict("os.environ", {"OPENROUTER_API_KEY": "test", **env}, clear=False), \
             mock.patch.object(model_module.urllib.request, "urlopen", fake_urlopen):
            for key in ("OPENROUTER_MIN_INTERVAL", "OPENROUTER_ALLOW_DATA_COLLECTION"):
                if key not in env:
                    os.environ.pop(key, None)
            client = model_module.OpenRouterModel(model_name)
            client.complete([{"role": "user", "content": "x"}], [])
        return sent, client

    def test_requests_cap_tokens_and_deny_data_collection_by_default(self):
        sent, client = self._send("openai/gpt-4o-mini", {})
        self.assertEqual(sent["max_tokens"], 1024)
        self.assertEqual(sent["provider"], {"data_collection": "deny"})
        self.assertEqual(client.min_interval, 0.0)

    def test_free_models_are_paced_and_data_collection_needs_opt_in(self):
        sent, client = self._send("google/gemma-4-31b-it:free", {"OPENROUTER_ALLOW_DATA_COLLECTION": "1"})
        self.assertNotIn("provider", sent)
        self.assertEqual(client.min_interval, 3.5)


if __name__ == "__main__":
    unittest.main()
