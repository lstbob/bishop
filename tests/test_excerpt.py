import unittest

from bishop.gates import failure_excerpt, log_excerpt

DOTNET = """Restore complete.
Build succeeded.
  Determining projects to restore...
  TSQR.E2E -> bin/TSQR.E2E.dll
  Passed The auth service is healthy [114 ms]
  Failed The admin signs in [606 ms]
  Error Message:
   Assert.Equal() Failure: Values differ
Expected: 200
Actual:   409
     at TSQR.E2E.Steps.ApiSteps.ThenTheResponseStatusIs(Int32 status) in ApiSteps.cs:line 58
  Passed A request with no sign-in does not cause a server error [44 ms]
Failed!  - Failed:     1, Passed:     4, Skipped:     0, Total:     5"""

LOGS = """autheo-1  | {"LogLevel":"Information","Message":"Request finished"}
autheo-1  | {"LogLevel":"Warning","Message":"Optimistic concurrency conflict on POST /api/auth/login"}
gateway-1 | info: ready"""


class ExcerptTests(unittest.TestCase):
    def test_excerpt_keeps_the_assertion_and_the_values(self):
        text = failure_excerpt(DOTNET)
        for needle in ("Failed The admin signs in", "Expected: 200", "Actual:   409", "ApiSteps.cs:line 58"):
            self.assertIn(needle, text)
        self.assertNotIn("Build succeeded.", text)

    def test_excerpt_of_clean_output_is_empty(self):
        self.assertEqual(failure_excerpt("all good\nnothing here"), "")

    def test_excerpt_is_capped(self):
        out = "\n".join(f"error {i}" for i in range(500))
        self.assertLessEqual(len(failure_excerpt(out, max_lines=40).splitlines()), 41)

    def test_log_excerpt_keeps_warnings_only(self):
        text = log_excerpt(LOGS)
        self.assertIn("Optimistic concurrency conflict", text)
        self.assertNotIn("Request finished", text)
        self.assertNotIn("info: ready", text)


if __name__ == "__main__":
    unittest.main()
