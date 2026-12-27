import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop.graph import Stop
from bishop.redact import redact
from bishop.stages import gates

PATH = "tests/App.Tests/BrokerTests.cs"
VALUE = "Zx81Qd44Lm07"
DIFF = f"""diff --git a/{PATH} b/{PATH}
--- a/{PATH}
+++ b/{PATH}
@@ -1,1 +1,2 @@
 class BrokerTests
+    password: "{VALUE}",
"""


class SecretMessageTest(unittest.TestCase):
    def test_the_posted_message_names_the_file_and_not_the_value(self):
        ctx = SimpleNamespace(base_for=lambda repo: "develop", project=SimpleNamespace(max_diff_lines=0))
        with mock.patch("bishop.guards.gitops.diff_vs_base", return_value=DIFF):
            with self.assertRaises(Stop) as caught:
                gates.check_branch(ctx, "app", Path("."))
        posted = redact(str(caught.exception))
        self.assertIn(PATH, posted)
        self.assertNotIn(VALUE, posted)


if __name__ == "__main__":
    unittest.main()
