"""GitHub access through the gh CLI."""
from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass

from bishop import shell
from bishop.redact import redact
from bishop.shell import CommandError

GH = "gh"


@dataclass
class Issue:
    owner: str
    repo: str
    number: int
    title: str
    body: str
    labels: list[str]
    url: str
    state: str


_URL_RE = re.compile(r"^https://github\.com/([^/\s]+)/([^/\s]+)/issues/(\d+)/?$")
_FULL_RE = re.compile(r"^([^/\s#]+)/([^/\s#]+)#(\d+)$")
_SHORT_RE = re.compile(r"^([^/\s#]+)#(\d+)$")


def parse_ref(ref: str, default_owner: str | None) -> tuple[str, str, int]:
    ref = ref.strip()
    if m := _URL_RE.match(ref):
        return m.group(1), m.group(2), int(m.group(3))
    if m := _FULL_RE.match(ref):
        return m.group(1), m.group(2), int(m.group(3))
    if m := _SHORT_RE.match(ref):
        if not default_owner:
            raise ValueError(f"bad issue ref: {ref}")
        return default_owner, m.group(1), int(m.group(2))
    raise ValueError(f"bad issue ref: {ref}")


def _clean(body: str) -> str:
    return redact(body)


def _gh(args: list[str], **kwargs) -> str:
    return shell.run([GH, *args], **kwargs).stdout


def get_issue(owner: str, repo: str, number: int) -> Issue:
    out = _gh([
        "issue", "view", str(number), "-R", f"{owner}/{repo}",
        "--json", "number,title,body,labels,url,state",
    ])
    data = json.loads(out)
    return Issue(
        owner=owner,
        repo=repo,
        number=int(data["number"]),
        title=data["title"],
        body=data.get("body") or "",
        labels=[label["name"] for label in data.get("labels", [])],
        url=data["url"],
        state=data["state"],
    )


TRUST_QUERY = """
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    issue(number: $number) {
      author { login }
      userContentEdits(first: 100) { nodes { editor { login } } }
      timelineItems(itemTypes: [LABELED_EVENT, RENAMED_TITLE_EVENT], last: 100) {
        nodes {
          __typename
          ... on LabeledEvent { actor { login } label { name } }
          ... on RenamedTitleEvent { actor { login } }
        }
      }
    }
  }
}
"""


@dataclass
class TrustFacts:
    author: str
    editors: set[str]
    labeler: str | None


def parse_trust_facts(data: dict, trigger_label: str) -> TrustFacts:
    issue = data["data"]["repository"]["issue"]
    author = (issue.get("author") or {}).get("login") or ""
    editors = {
        (node.get("editor") or {}).get("login") or ""
        for node in issue["userContentEdits"]["nodes"]
    }
    labeler = None
    for node in issue["timelineItems"]["nodes"]:
        login = (node.get("actor") or {}).get("login") or ""
        if node["__typename"] == "RenamedTitleEvent":
            editors.add(login)
        elif node["__typename"] == "LabeledEvent" and (node.get("label") or {}).get("name") == trigger_label:
            labeler = login
    editors.discard(author)
    return TrustFacts(author, editors, labeler)


def issue_trust_facts(owner: str, repo: str, number: int, trigger_label: str) -> TrustFacts:
    out = _gh([
        "api", "graphql", "-f", f"query={TRUST_QUERY}",
        "-F", f"owner={owner}", "-F", f"repo={repo}", "-F", f"number={number}",
    ])
    return parse_trust_facts(json.loads(out), trigger_label)


def list_labeled(owner: str, repo: str, label: str) -> list[tuple[int, str]]:
    out = _gh([
        "issue", "list", "-R", f"{owner}/{repo}", "--label", label,
        "--state", "open", "--json", "number,title", "--limit", "100",
    ])
    return [(int(i["number"]), i["title"]) for i in json.loads(out)]


BISHOP_LABELS = {
    "bishop": ("5319e7", "Queue this issue for the bishop factory"),
    "bishop:in-progress": ("fbca04", "bishop is working on this issue"),
    "bishop:ready": ("0e8a16", "bishop opened a reviewed PR that waits for a human merge"),
    "bishop:merged": ("6f42c1", "bishop merged the PR and released it"),
    "bishop:needs-human": ("d93f0b", "bishop stopped and needs a human decision"),
    "bishop:failed": ("b60205", "bishop failed; see the run log"),
    "bishop:spec-review": ("c5def5", "bishop waits for a human to approve the specification"),
    "bishop:spec-approved": ("0e8a16", "A human approved the bishop specification"),
    "bishop:paused": ("fef2c0", "bishop is paused at high Claude usage or by a person"),
    "bishop:approve": ("0e8a16", "Add this label to let a paused bishop continue"),
    "bishop:improve": ("1d76db", "bishop opened this to stop a repeated failure"),
    "bishop:local": ("bfd4f2", "Run this issue only on the local bishop watcher"),
    "bishop:push-approved": ("0e8a16", "A person approved the push of files in review_paths"),
    "bishop:findings-accepted": ("0e8a16", "A person accepted the open review findings"),
    "bishop:retry": ("0e8a16", "Add this label to run a failed or stopped issue again from its last step"),
}


def edit_labels(owner: str, repo: str, number: int, add: list[str], remove: list[str]) -> None:
    if not add and not remove:
        return
    args = ["issue", "edit", str(number), "-R", f"{owner}/{repo}"]
    if add:
        args += ["--add-label", ",".join(add)]
    if remove:
        args += ["--remove-label", ",".join(remove)]
    try:
        _gh(args)
    except CommandError as exc:
        missing = [a for a in add if a in BISHOP_LABELS and f"'{a}' not found" in str(exc)]
        if not missing:
            raise
        ensure_labels(owner, repo, {name: BISHOP_LABELS[name] for name in missing})
        _gh(args)


def ensure_labels(owner: str, repo: str, labels: dict[str, tuple[str, str]]) -> None:
    for name, (color, description) in labels.items():
        _gh([
            "label", "create", name, "-R", f"{owner}/{repo}",
            "--color", color, "--description", description, "--force",
        ])


def comment(owner: str, repo: str, number: int, body: str) -> None:
    _gh(["issue", "comment", str(number), "-R", f"{owner}/{repo}", "--body-file", "-"], input=_clean(body))


@functools.lru_cache(maxsize=None)
def repo_visibility(owner: str, repo: str) -> str:
    return _gh(["repo", "view", f"{owner}/{repo}", "--json", "visibility", "-q", ".visibility"]).strip().upper()


def create_comment(owner: str, repo: str, number: int, body: str) -> int:
    out = _gh(
        ["api", f"repos/{owner}/{repo}/issues/{number}/comments", "--input", "-"],
        input=json.dumps({"body": _clean(body)}),
    )
    return int(json.loads(out)["id"])


def update_comment(owner: str, repo: str, comment_id: int, body: str) -> None:
    _gh(
        ["api", "-X", "PATCH", f"repos/{owner}/{repo}/issues/comments/{comment_id}", "--input", "-"],
        input=json.dumps({"body": _clean(body)}),
    )


def create_pr(
    owner: str, repo: str, head: str, base: str, title: str, body: str, draft: bool = True
) -> int:
    args = [
        "pr", "create", "-R", f"{owner}/{repo}", "--head", head, "--base", base,
        "--title", _clean(title), "--body-file", "-",
    ]
    if draft:
        args.append("--draft")
    out = _gh(args, input=_clean(body)).strip()
    return int(out.rsplit("/", 1)[-1])


def find_pr(owner: str, repo: str, head: str) -> int | None:
    out = _gh([
        "pr", "list", "-R", f"{owner}/{repo}", "--head", head,
        "--state", "open", "--json", "number",
    ])
    items = json.loads(out)
    return int(items[0]["number"]) if items else None


def pr_ready(owner: str, repo: str, pr: int) -> None:
    out = _gh(["pr", "view", str(pr), "-R", f"{owner}/{repo}", "--json", "isDraft"])
    if json.loads(out).get("isDraft"):
        _gh(["pr", "ready", str(pr), "-R", f"{owner}/{repo}"])


def pr_merge(owner: str, repo: str, pr: int, delete_branch: bool = True) -> None:
    args = ["pr", "merge", str(pr), "-R", f"{owner}/{repo}", "--merge"]
    if delete_branch:
        args.append("--delete-branch")
    _gh(args)


def close_issue(owner: str, repo: str, number: int, body: str) -> None:
    _gh(["issue", "close", str(number), "-R", f"{owner}/{repo}", "--comment", _clean(body)])


def pr_checks(owner: str, repo: str, pr: int) -> list[dict]:
    proc = shell.run(
        [GH, "pr", "checks", str(pr), "-R", f"{owner}/{repo}", "--json", "name,state,bucket,link,completedAt"],
        check=False,
    )
    try:
        data = json.loads(proc.stdout)
    except (json.JSONDecodeError, TypeError):
        data = None
    if isinstance(data, list):
        return data
    combined = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        if "no checks reported" in combined:
            return []
        raise CommandError([GH, "pr", "checks", str(pr)], proc.returncode, proc.stdout or "", proc.stderr or "")
    return []


def _failed_runs(owner: str, repo: str, branch: str) -> list[int]:
    out = _gh([
        "run", "list", "-R", f"{owner}/{repo}", "--branch", branch,
        "--json", "databaseId,conclusion,status", "--limit", "10",
    ])
    return [run["databaseId"] for run in json.loads(out) if run.get("conclusion") == "failure"]


def failed_run_logs(owner: str, repo: str, branch: str, max_lines: int = 300) -> str:
    parts: list[str] = []
    for run_id in _failed_runs(owner, repo, branch):
        proc = shell.run(
            [GH, "run", "view", str(run_id), "-R", f"{owner}/{repo}", "--log-failed"],
            check=False,
        )
        parts.append(proc.stdout or "")
    return shell.tail("\n".join(parts), max_lines)


def rerun_failed(owner: str, repo: str, branch: str) -> int:
    runs = _failed_runs(owner, repo, branch)
    for run_id in runs:
        _gh(["run", "rerun", str(run_id), "-R", f"{owner}/{repo}", "--failed"])
    return len(runs)


def required_checks(owner: str, repo: str, branch: str) -> frozenset[str]:
    try:
        rules = json.loads(_gh(["api", f"repos/{owner}/{repo}/rules/branches/{branch}"]))
    except (CommandError, json.JSONDecodeError):
        return frozenset()
    if not isinstance(rules, list):
        return frozenset()
    return frozenset(
        check["context"]
        for rule in rules
        if rule.get("type") == "required_status_checks"
        for check in rule.get("parameters", {}).get("required_status_checks", [])
        if check.get("context")
    )


def checks_summary(checks: list[dict]) -> str:
    if not checks:
        return "none"
    buckets = [c.get("bucket") for c in checks]
    if any(b in ("fail", "cancel") for b in buckets):
        return "fail"
    if any(b == "pending" for b in buckets):
        return "pending"
    return "pass"


def board_set_status(
    owner_login: str, board_number: int, issue_url: str, field_name: str, option_name: str
) -> bool:
    try:
        num = str(board_number)
        project = json.loads(_gh(["project", "view", num, "--owner", owner_login, "--format", "json"]))
        fields_data = json.loads(_gh([
            "project", "field-list", num, "--owner", owner_login, "--format", "json", "--limit", "100",
        ]))
        field_id = option_id = None
        for fld in fields_data["fields"]:
            if fld.get("name") == field_name:
                field_id = fld["id"]
                for opt in fld.get("options", []):
                    if opt.get("name") == option_name:
                        option_id = opt["id"]
        items = json.loads(_gh([
            "project", "item-list", num, "--owner", owner_login, "--format", "json", "--limit", "1000",
        ]))
        item_id = None
        for item in items["items"]:
            if (item.get("content") or {}).get("url") == issue_url:
                item_id = item["id"]
                break
        if not (field_id and option_id and item_id):
            return False
        _gh([
            "project", "item-edit", "--id", item_id, "--project-id", project["id"],
            "--field-id", field_id, "--single-select-option-id", option_id,
        ])
        return True
    except Exception:
        return False


def create_issue(owner: str, repo: str, title: str, body: str, labels: list[str]) -> str:
    args = ["issue", "create", "-R", f"{owner}/{repo}", "--title", _clean(title), "--body-file", "-"]
    for label in labels:
        args += ["--label", label]
    return _gh(args, input=_clean(body)).strip()


def search_open_issue(owner: str, repo: str, title: str) -> int | None:
    out = _gh([
        "issue", "list", "-R", f"{owner}/{repo}", "--search", f"in:title {title}",
        "--state", "open", "--json", "number",
    ])
    items = json.loads(out)
    return int(items[0]["number"]) if items else None


def open_prs(owner: str, repo: str) -> list[dict]:
    out = _gh([
        "pr", "list", "-R", f"{owner}/{repo}", "--state", "open",
        "--json", "number,title,body,headRefName,author,isDraft,isCrossRepository,mergeable", "--limit", "100",
    ])
    return json.loads(out)


def issue_state(owner: str, repo: str, number: int) -> str:
    out = _gh(["issue", "view", str(number), "-R", f"{owner}/{repo}", "--json", "state"])
    return json.loads(out)["state"]


def _patch_pr(owner: str, repo: str, pr: int, fields: dict) -> None:
    """Use REST: `gh pr edit` also reads the organization teams and needs the scope read:org."""
    _gh(["api", "-X", "PATCH", f"repos/{owner}/{repo}/pulls/{pr}", "--input", "-"], input=json.dumps(fields))


def edit_pr_body(owner: str, repo: str, pr: int, body: str) -> None:
    _patch_pr(owner, repo, pr, {"body": _clean(body)})


def edit_pr(owner: str, repo: str, pr: int, title: str, body: str) -> None:
    _patch_pr(owner, repo, pr, {"title": _clean(title), "body": _clean(body)})


def issue_comments(owner: str, repo: str, number: int) -> list[dict]:
    out = _gh(["issue", "view", str(number), "-R", f"{owner}/{repo}", "--json", "comments"])
    return json.loads(out).get("comments", [])


def issue_labels(owner: str, repo: str, number: int) -> list[str]:
    out = _gh(["issue", "view", str(number), "-R", f"{owner}/{repo}", "--json", "labels"])
    return [label["name"] for label in json.loads(out).get("labels", [])]


def pr_state(owner: str, repo: str, pr: int) -> str:
    return _gh(["pr", "view", str(pr), "-R", f"{owner}/{repo}", "--json", "state", "-q", ".state"]).strip()
