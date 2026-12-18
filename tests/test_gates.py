import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop.gitops import added_lines, forbidden_hits
from bishop.graph import Stop
from bishop.stages import gates as gate_stage
from bishop.state import RunState

DIFF = """diff --git a/src/A.cs b/src/A.cs
--- a/src/A.cs
+++ b/src/A.cs
@@ -1,2 +1,3 @@
 keep
+    // TODO fix
-// TODO removed
+int TODOS = 1;
diff --git a/docs/x.md b/docs/x.md
--- a/docs/x.md
+++ b/docs/x.md
@@ -1 +1,2 @@
+TODO in docs
"""


class GatesTest(unittest.TestCase):
    def test_added_lines(self):
        got = added_lines(DIFF)
        self.assertEqual(
            got,
            [
                ("src/A.cs", "    // TODO fix"),
                ("src/A.cs", "int TODOS = 1;"),
                ("docs/x.md", "TODO in docs"),
            ],
        )

    def test_forbidden_hits(self):
        hits = forbidden_hits(DIFF, ["TODO", "FIXME"])
        self.assertEqual(hits, ["src/A.cs: // TODO fix"])


class CheckBranchTest(unittest.TestCase):
    def ctx(self):
        return SimpleNamespace(
            base_for=lambda repo: "develop",
            project=SimpleNamespace(max_diff_lines=0, review_defaults=True, review_paths=[]),
            st=RunState("o", "r", 1),
        )

    def test_secret_stops_without_publishing(self):
        with mock.patch.object(gate_stage.guards, "branch_hits", return_value=["secret: a.py"]):
            with self.assertRaises(Stop) as caught:
                gate_stage.check_branch(self.ctx(), "r", Path("/wt"))
        self.assertFalse(caught.exception.publish_work)
        self.assertEqual(caught.exception.stage, "needs_human")

    def test_clean_branch_returns_none(self):
        with mock.patch.object(gate_stage.guards, "branch_hits", return_value=[]), \
                mock.patch.object(gate_stage.mergegate, "push_held", return_value=[]):
            self.assertIsNone(gate_stage.check_branch(self.ctx(), "r", Path("/wt")))


if __name__ == "__main__":
    unittest.main()
