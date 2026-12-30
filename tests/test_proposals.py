import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bishop import cli, proposals
from bishop.config import load_config

ROOT = Path(__file__).resolve().parent.parent

PROPOSAL = """
[[project.proposal]]
title = "Add integration tests"
done_glob = "tests/integration/**"
body = "Add tests for {sln_name} to {repo}."
"""


def load(extra: str):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "bishop.toml"
        path.write_text(
            '[factory]\nworkdir = "/tmp/unused"\n[[project]]\nname = "shop"\nowner = "acme"\nrepos = ["shop-api"]\n'
            '[[project.gate]]\nname = "unit"\nrun = ["true"]\n' + extra
        )
        return load_config(path)


class ProposalConfigTest(unittest.TestCase):
    def test_search_defaults_to_the_title(self):
        proposal = load(PROPOSAL).projects[0].proposals[0]
        self.assertEqual(proposal.search, "Add integration tests")

    def test_missing_keys_are_named(self):
        with self.assertRaisesRegex(ValueError, "body, done_glob must be set"):
            load('[[project.proposal]]\ntitle = "x"\n')

    def test_unknown_key_is_refused(self):
        with self.assertRaisesRegex(ValueError, "project.proposal.glob"):
            load(PROPOSAL + 'glob = "x"\n')


class RenderTest(unittest.TestCase):
    def setUp(self):
        self.proposal = load(PROPOSAL).projects[0].proposals[0]

    def test_solution_name(self):
        body = proposals.render_body(self.proposal, "shop-api", ["Acme.Orders.slnx", "src/Acme.Other.sln"])
        self.assertEqual(body, "Add tests for Orders to shop-api.")

    def test_repo_name_without_a_solution(self):
        body = proposals.render_body(self.proposal, "shop-api", ["README.md"])
        self.assertEqual(body, "Add tests for shop-api to shop-api.")

    def test_done_glob(self):
        self.assertTrue(proposals.is_done(self.proposal, ["tests/integration/test_api.py"]))
        self.assertFalse(proposals.is_done(self.proposal, ["tests/unit/test_api.py"]))


class CommandTest(unittest.TestCase):
    def run_command(self, cfg, files="README.md", existing=None, apply=True):
        out = io.StringIO()
        with (
            mock.patch.object(cli.gitops, "ensure_mirror", return_value=Path("/tmp/unused")),
            mock.patch.object(cli, "run", return_value=SimpleNamespace(stdout=files)),
            mock.patch.object(cli.gh, "search_open_issue", return_value=existing),
            mock.patch.object(cli.gh, "create_issue", return_value="created") as create,
            redirect_stdout(out),
        ):
            cli.cmd_propose_tests(cfg, SimpleNamespace(repo=[], apply=apply))
        return out.getvalue(), create

    def test_project_without_proposals_gets_a_message_and_no_issue(self):
        out, create = self.run_command(load(""))
        self.assertIn("shop: no [[project.proposal]]", out)
        create.assert_not_called()

    def test_apply_creates_the_issue(self):
        _, create = self.run_command(load(PROPOSAL))
        create.assert_called_once_with(
            "acme", "shop-api", "Add integration tests", "Add tests for shop-api to shop-api.", ["bishop"])

    def test_no_issue_when_done_open_or_dry_run(self):
        cfg = load(PROPOSAL)
        for kwargs in ({"files": "tests/integration/a.py"}, {"existing": 7}, {"apply": False}):
            with self.subTest(kwargs):
                _, create = self.run_command(cfg, **kwargs)
                create.assert_not_called()


class TsqrProposalTest(unittest.TestCase):
    def test_body_names_the_service(self):
        proposal = load_config(ROOT / "cloud" / "config.toml").projects[0].proposals[0]
        body = proposals.render_body(proposal, "tsqr-communities", ["TSQR.Communities.slnx"])
        self.assertIn("project to `tsqr-communities` that", body)
        self.assertIn("`TSQR.Communities.IntegrationTests`", body)
        self.assertNotIn("{", body)
        self.assertTrue(proposals.is_done(
            proposal, ["tests/TSQR.X.IntegrationTests/TSQR.X.IntegrationTests.csproj"]))
        self.assertFalse(proposals.is_done(proposal, ["tests/TSQR.X.Tests/TSQR.X.Tests.csproj"]))


class NeutralCodeTest(unittest.TestCase):
    def test_the_package_does_not_name_a_project(self):
        found = [
            str(p.relative_to(ROOT)) for p in (ROOT / "bishop").rglob("*")
            if p.suffix in (".py", ".md") and "tsqr" in p.read_text().lower()
        ]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
