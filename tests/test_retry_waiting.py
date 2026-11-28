import unittest
from unittest import mock

from bship import gh, state
from bship.shell import CommandError
from bship.state import RunState


class LastCheckpointTests(unittest.TestCase):
    def test_returns_the_last_graph_stage_before_the_failure(self):
        st = RunState("o", "r", 1)
        st.advance("specified")
        st.advance("gated")
        st.advance("failed", "boom")
        self.assertEqual(state.last_checkpoint(st), "gated")

    def test_new_when_no_stage_was_reached(self):
        st = RunState("o", "r", 1)
        st.advance("failed", "boom")
        self.assertEqual(state.last_checkpoint(st), "new")


class EditLabelsTests(unittest.TestCase):
    def test_creates_a_missing_bship_label_and_retries(self):
        calls = []

        def fake_gh(args):
            calls.append(args)
            if len(calls) == 1:
                raise CommandError(args, 1, "", "failed to update: 'bship:ready' not found")
            return ""

        with mock.patch.object(gh, "_gh", side_effect=fake_gh), \
                mock.patch.object(gh, "ensure_labels") as ensure:
            gh.edit_labels("o", "r", 1, ["bship:ready"], [])
        ensure.assert_called_once()
        self.assertEqual(list(ensure.call_args.args[2]), ["bship:ready"])
        self.assertEqual(len(calls), 2)

    def test_other_errors_still_raise(self):
        with mock.patch.object(gh, "_gh", side_effect=CommandError(["gh"], 1, "", "HTTP 500")):
            with self.assertRaises(CommandError):
                gh.edit_labels("o", "r", 1, ["bship:ready"], [])


if __name__ == "__main__":
    unittest.main()
