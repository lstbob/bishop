import unittest

from bishop import review


def finding(sev, **extra):
    base = {"severity": sev, "file": "a.cs", "line": 3, "title": "t", "detail": "d", "fix": "f"}
    base.update(extra)
    return base


class ReviewTest(unittest.TestCase):
    def test_actionable_filter_and_order(self):
        items = [finding("nit"), finding("minor"), finding("blocker"), finding("major")]
        got = review.actionable(items, ["blocker", "major", "minor"])
        self.assertEqual([f["severity"] for f in got], ["blocker", "major", "minor"])

    def test_open_findings_text_names_both_labels(self):
        text = review.open_findings_text("review", 1, 3)
        self.assertIn("1 finding is still open after round 3", text)
        self.assertIn("bishop:retry", text)
        self.assertIn("bishop:findings-accepted", text)

    def test_render_escapes_cells(self):
        data = {
            "verdict": "changes_requested",
            "summary": "Needs work.",
            "findings": [finding("blocker", title="a|b", detail="line1\nline2")],
        }
        text = review.render_markdown(data, 2, "opus")
        self.assertIn("### bishop review — round 2 (opus)", text)
        self.assertIn("**Verdict:** changes_requested · 1 finding(s)", text)
        self.assertIn("| blocker | `a.cs:3` | **a\\|b** — line1 line2 |", text)

    def test_render_no_findings(self):
        text = review.render_markdown({"verdict": "approve", "summary": "Good.", "findings": []}, 1, "opus")
        self.assertIn("No findings.", text)
        self.assertNotIn("| Severity", text)

    def test_fix_list(self):
        text = review.render_fix_list([finding("major")])
        self.assertEqual(text, "1. [major] a.cs:3 — t: d. Suggested fix: f")


if __name__ == "__main__":
    unittest.main()
