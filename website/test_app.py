"""Headless tests for the demo site. Needs Streamlit installed (see website/requirements.txt).

Run from the repo root:  python -m unittest website/test_app.py
The live AI is replaced by a stand-in, so no key or network is used.
"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

import agent.model as model_module

APP = str(Path(__file__).with_name("app.py"))


def _calls(*calls):
    """A stand-in for OpenRouterModel.complete that returns these tool calls, one per turn."""
    queue = list(calls)

    def complete(self, messages, tools):
        name, args = queue.pop(0) if queue else ("finish", {"summary": "done"})
        return {"role": "assistant", "content": None,
                "tool_calls": [{"id": "c", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
    return complete


def _app():
    """The site with a local .streamlit/secrets.toml ignored, so only the environment decides the key."""
    at = AppTest.from_file(APP, default_timeout=30)
    at.secrets["OPENROUTER_API_KEY"] = ""
    return at


def _radio(at, label):
    return next(r for r in at.radio if r.label == label)


def _run_button(at):
    return next(b for b in at.button if "Run the agent" in b.label)


class SiteTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("OPENROUTER_API_KEY", None)

    def tearDown(self):
        self.env.stop()

    def test_every_tab_renders_without_errors(self):
        at = _app().run()
        self.assertFalse(at.exception)
        self.assertEqual(len(at.tabs), 6)

    def test_without_a_key_the_recorded_run_plays(self):
        at = _app().run()
        self.assertEqual(_radio(at, "Run with").options, ["Recorded run (instant, no AI call)"])
        with mock.patch("time.sleep"):
            _run_button(at).click().run()
        self.assertFalse(at.exception)
        self.assertIn("Agent's summary", at.success[0].value)  # wording depends on which recording is replayed

    def test_own_email_runs_live_with_guardrails_and_counts_toward_the_limit(self):
        os.environ["OPENROUTER_API_KEY"] = "test-key"
        fake = _calls(("add_follow_up", {"summary": "Asked to meet Thursday at 2 pm; needs a reply", "category": "patient"}),
                      ("finish", {"summary": "Added a follow-up."}))
        with mock.patch.object(model_module.OpenRouterModel, "complete", fake):
            at = _app().run()
            _radio(at, "Email").set_value("Write your own").run()
            self.assertFalse(any(t.label == "Guardrails on" for t in at.toggle))  # always on for visitors' emails
            self.assertTrue(_radio(at, "Run with").value.startswith("Live AI"))
            _run_button(at).click().run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["live_runs"], 1)
        self.assertIn("Added a follow-up", at.success[0].value)

    def test_visitor_limit_stops_live_runs(self):
        os.environ["OPENROUTER_API_KEY"] = "test-key"
        with mock.patch.object(model_module.OpenRouterModel, "complete", _calls()) as _:
            at = _app().run()
            _radio(at, "Email").set_value("Write your own").run()
            at.session_state["live_runs"] = 12
            _run_button(at).click().run()
        self.assertIn("limit is reached", at.error[0].value)
        self.assertEqual(at.session_state["live_runs"], 12)


if __name__ == "__main__":
    unittest.main()
