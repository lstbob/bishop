import importlib.util
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("board", ROOT / "skills/bishop-status/scripts/board.py")
board = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(board)

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def comment(body, association="OWNER"):
    return {"body": body, "author_association": association}


def state(**fields):
    return comment(f"**bishop status**\n\n<!-- bishop:state {json.dumps(fields)} -->")


def issue(number, *labels, body=""):
    return {"number": number, "title": f"Issue {number}", "body": body, "html_url": f"https://example.test/{number}",
            "labels": [{"name": label} for label in labels]}


class FakeGitHub:
    def __init__(self, answers):
        self.answers = answers

    def __call__(self, path):
        key = path.split("?")[0]
        if key not in self.answers:
            raise RuntimeError(f"not found: {key}")
        return self.answers[key]


RUNS = "repos/o/bishop/actions/workflows/bishop-cloud.yml/runs"
ACTIVE = {"workflow_runs": [{"status": "in_progress", "conclusion": None, "html_url": "https://example.test/run",
                             "run_started_at": "2026-12-01T11:00:00Z"}]}


def show(answers):
    with mock.patch.object(board, "api", FakeGitHub({RUNS: ACTIVE, **answers})):
        data = board.collect([("o", "r")], "bishop", "o/bishop")
    return data, board.render(data, NOW)


class BoardTest(unittest.TestCase):
    def run_row(self, item, comments, **more):
        data, _ = show({"repos/o/r/issues": [item], f"repos/o/r/issues/{item['number']}/comments": comments, **more})
        self.assertEqual([], data["errors"])
        return data["runs"][0]

    def test_a_running_issue_shows_its_step(self):
        row = self.run_row(issue(1, "bishop:in-progress"), [state(node="review", stage="gated", cost_usd=1.5)])
        self.assertEqual(("Running", "step `review`, stage `gated`", 1.5), (row["group"], row["why"], row["cost"]))

    def test_a_paused_issue_shows_the_newest_pause_reason(self):
        row = self.run_row(issue(1, "bishop", "bishop:paused"), [
            comment("**bishop paused:** Claude usage is at 71%.\n\nMore"),
            comment("**bishop paused:** Claude usage is at 75%.\n\nMore")])
        self.assertEqual(("Paused", "Claude usage is at 75%"), (row["group"], row["why"]))

    def test_a_stopped_issue_shows_the_stop_text_and_the_approval(self):
        row = self.run_row(issue(1, "bishop:needs-human", "bishop:push-approved"), [state(stop_text="the diff is big")])
        self.assertEqual("Needs a person", row["group"])
        self.assertEqual("the diff is big (the push is approved; bishop did not take it yet)", row["why"])

    def test_a_ready_issue_names_the_held_files(self):
        row = self.run_row(issue(1, "bishop:ready"), [state(held_files=["a.json"])])
        self.assertEqual("a person must merge the PR; review these files: a.json", row["why"])

    def test_a_queued_issue_shows_only_open_blockers(self):
        item = issue(1, "bishop", body="Blocked by o/x#2\nBlocked by #3")
        row = self.run_row(item, [], **{"repos/o/x/issues/2": {"state": "open"},
                                        "repos/o/r/issues/3": {"state": "closed"}})
        self.assertEqual(("Queued", "blocked by x#2"), (row["group"], row["why"]))

    def test_a_state_comment_of_a_stranger_is_ignored(self):
        fake = {**state(stop_text="false"), "author_association": "NONE"}
        row = self.run_row(issue(1, "bishop:needs-human"), [state(stop_text="true reason"), fake])
        self.assertEqual("true reason", row["why"])

    def test_an_issue_without_a_bishop_label_is_not_shown(self):
        data, text = show({"repos/o/r/issues": [issue(1, "bug")]})
        self.assertEqual([], data["runs"])
        self.assertIn("## Paused (0)", text)

    def test_an_open_pr_shows_its_status_and_checks(self):
        pr = {"number": 5, "title": "A | B", "html_url": "https://example.test/5", "draft": True,
              "mergeable_state": "dirty", "head": {"sha": "abc"}, "base": {"ref": "develop"}}
        checks = {"check_runs": [{"name": "ci", "status": "completed", "conclusion": "failure"},
                                 {"name": "e2e", "status": "queued", "conclusion": None}]}
        _, text = show({"repos/o/r/issues": [{**issue(5), "pull_request": {}}], "repos/o/r/pulls/5": pr,
                        "repos/o/r/commits/abc/check-runs": checks})
        self.assertIn("| [r#5](https://example.test/5) | A / B | `develop` | draft, conflict | failed: ci |", text)

    def test_a_repository_that_cannot_be_read_is_reported(self):
        data, text = show({})
        self.assertEqual(1, len(data["errors"]))
        self.assertIn("## Not readable\n\n- r: not found", text)

    def test_the_watcher_without_an_active_run_is_reported(self):
        done = {"workflow_runs": [{"status": "completed", "conclusion": "failure", "html_url": "u"}]}
        data, text = show({RUNS: done, "repos/o/r/issues": [issue(1, "bishop")],
                           "repos/o/r/issues/1/comments": []})
        self.assertIn("not active; the last run ended with `failure`", text)
        self.assertEqual("no cloud watcher is active", data["runs"][0]["why"])

    def test_the_script_only_reads(self):
        with mock.patch.object(board.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="[]")
            board.pages("repos/o/r/issues?state=open")
        self.assertEqual(["gh", "api", "repos/o/r/issues?state=open&per_page=100&page=1"], run.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
