import tempfile
import unittest
from pathlib import Path

from bship import prompts, state
from bship.gh import checks_summary


def c(bucket):
    return {"name": "x", "state": "", "bucket": bucket, "link": ""}


class ChecksTest(unittest.TestCase):
    def test_summary(self):
        self.assertEqual(checks_summary([]), "none")
        self.assertEqual(checks_summary([c("pass"), c("pending")]), "pending")
        self.assertEqual(checks_summary([c("pass"), c("fail"), c("pending")]), "fail")
        self.assertEqual(checks_summary([c("cancel")]), "fail")
        self.assertEqual(checks_summary([c("pass")]), "pass")
        self.assertEqual(checks_summary([c("skipping")]), "pass")


class PromptTest(unittest.TestCase):
    def test_render(self):
        values = dict(
            owner="o", repo="r", number="1", issue_title="T", issue_body="B {{x}}",
            branch="b", base="main", run_dir="/rd", context_repos="none", verify_commands="- none",
        )
        text = prompts.render("implement", **values, plan="P", acceptance="- a", files="- f",
                              test_strategy="refactor", tests_to_add="- none")
        self.assertIn("Test strategy: refactor", text)
        text = prompts.render("plan", **values)
        self.assertIn("# Plan the work for o/r#1", text)
        self.assertIn("B {{x}}", text)

    def test_missing_key(self):
        with self.assertRaises(KeyError):
            prompts.render("plan", owner="o")


class StateTest(unittest.TestCase):
    def test_advance_reached(self):
        st = state.RunState("o", "r", 1)
        self.assertFalse(st.reached("planned"))
        st.advance("implemented", "note")
        self.assertTrue(st.reached("planned"))
        self.assertTrue(st.reached("implemented"))
        self.assertFalse(st.reached("pr_open"))
        self.assertEqual(st.history[-1]["note"], "note")
        st.advance("needs_human")
        self.assertFalse(st.reached("planned"))

    def test_old_state_with_verify_loads(self):
        with tempfile.TemporaryDirectory() as d:
            rd = Path(d)
            (rd / "state.json").write_text(
                '{"owner": "o", "repo": "r", "number": 1, "verify": [{"cmd": "x", "code": 0, "tail": ""}]}'
            )
            loaded = state.load(rd)
            self.assertEqual(loaded.gates, [{"cmd": "x", "code": 0, "tail": ""}])

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            rd = state.run_dir(Path(d), "o", "r", 5)
            self.assertIsNone(state.load(rd))
            st = state.RunState("o", "r", 5, branch="bship/5-x", pr=9, cost_usd=1.5)
            st.advance("planned")
            state.save(st, rd)
            self.assertEqual(state.load(rd), st)
            self.assertEqual(state.list_all(Path(d)), [st])


if __name__ == "__main__":
    unittest.main()
