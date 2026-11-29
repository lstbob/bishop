import unittest

from bishop.gitops import added_lines, forbidden_hits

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


if __name__ == "__main__":
    unittest.main()
