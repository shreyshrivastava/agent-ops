import tempfile
import unittest
from pathlib import Path

from local_agent_ops.factory import parse_checklist, report, run_factory
from local_agent_ops.progress import Progress
from local_agent_ops.tools import Workspace

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST = "import unittest\nfrom calc import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"
CHECKLIST = '[{"item": "add() returns the sum", "check": "python3 -m unittest"}]'


def _call(name, **arguments):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def _say(text):
    return {"role": "assistant", "content": text}


class FactoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        (self.root / "calc.py").write_text(BUGGY)
        (self.root / "test_calc.py").write_text(TEST)
        self.asked = []

    def tearDown(self) -> None:
        self.dir.cleanup()

    def ask(self, answers):
        def ask(prompt):
            self.asked.append(prompt)
            return answers.pop(0)
        return ask

    def run_with(self, replies, answers, **kwargs):
        return run_factory("fix add", Workspace(self.root, lambda _: True), lambda m: replies.pop(0),
                           self.ask(answers), log=lambda _: None, **kwargs)

    def test_clarifies_confirms_loops_and_verifies(self) -> None:
        replies = [_say("1. Which file?"), _say(CHECKLIST),
                   _call("edit_file", path="calc.py", old="a - b", new="a + b", reason="add, not subtract"), _say("done")]
        result = self.run_with(replies, ["calc.py", "y"])
        self.assertTrue(result["finished"])
        self.assertEqual(result["checklist"][0]["status"], "verified")
        self.assertEqual(len(self.asked), 2)  # questions answered once, checklist confirmed once, nothing during the loop
        self.assertIn("FINISHED", report(result, str(self.root)))

    def test_a_check_whose_tool_is_missing_needs_review_instead_of_looping(self) -> None:
        replies = [_say("1. ?"), _say('[{"item": "add() returns the sum", "check": "python3 -m no_such_tool_xyz"}]'),
                   _call("edit_file", path="calc.py", old="a - b", new="a + b", reason="fix"), _say("done")]
        result = self.run_with(replies, ["a", "y"])  # a gate that blocked would ask the model again: no reply left
        self.assertEqual(result["checklist"][0]["status"], "manual")
        self.assertFalse(result["finished"])

    def test_user_can_change_the_checklist_before_the_loop(self) -> None:
        replies = [_say("1. ?"), _say('[{"item": "x", "check": ""}]'), _say(CHECKLIST),
                   _call("edit_file", path="calc.py", old="a - b", new="a + b", reason="fix"), _say("done")]
        result = self.run_with(replies, ["a", "add a test check", "y"])
        self.assertEqual(result["checklist"][0]["check"], "python3 -m unittest")

    def test_items_without_a_check_are_never_reported_verified(self) -> None:
        replies = [_say("1. ?"), _say('[{"item": "write docs", "check": ""}]'), _say("done")]
        result = self.run_with(replies, ["a", "y"])
        self.assertFalse(result["finished"])
        self.assertEqual(result["checklist"][0]["status"], "manual")
        self.assertIn("need your review", result["stopped"])

    def test_stops_after_iteration_cap(self) -> None:
        replies = [_say("1. ?"), _say(CHECKLIST)] + [_say("I tried")] * 10
        result = self.run_with(replies, ["a", "y"], max_iterations=1, max_steps=2)
        self.assertIn("1 iterations", result["stopped"])

    def test_switches_approach_then_stops_and_asks(self) -> None:
        def chat(messages):
            if len(messages) == 2:
                return _say("1. ?")
            if "JSON array" in messages[-1].get("content", ""):
                return _say(CHECKLIST)
            return _say("I tried")
        result = run_factory("fix add", Workspace(self.root, lambda _: True), chat, self.ask(["a", "y"]),
                             log=lambda _: None, max_approaches=2)
        self.assertIn("failed 2 different approaches", result["stopped"])
        self.assertEqual(len(Progress(self.root).failed), 2)

    def test_resumes_without_asking_again(self) -> None:
        self.run_with([_say("1. ?"), _say(CHECKLIST)] + [_say("not yet")] * 2, ["a", "y"], max_iterations=1, max_steps=2)
        replies = [_call("edit_file", path="calc.py", old="a - b", new="a + b", reason="fix"), _say("done")]
        result = self.run_with(replies, [])
        self.assertTrue(result["finished"])

    def test_the_gate_holds_the_agent_to_the_items_check(self) -> None:
        replies = [_say("1. ?"), _say(CHECKLIST), _say("done already"),  # premature: the check still fails
                   _call("edit_file", path="calc.py", old="a - b", new="a + b", reason="fix"), _say("done")]
        result = self.run_with(replies, ["a", "y"], max_iterations=1)
        self.assertTrue(result["finished"])  # verified within one iteration because the gate sent it back

    def test_questions_are_not_a_checklist(self) -> None:
        self.assertEqual(parse_checklist("1. Which function is wrong?\n2. Which command proves it?"), [])

    def test_parse_numbered_fallback(self) -> None:
        items = parse_checklist("1. tests pass — check: python3 -m unittest\n2. docs updated")
        self.assertEqual([i["check"] for i in items], ["python3 -m unittest", ""])


if __name__ == "__main__":
    unittest.main()
