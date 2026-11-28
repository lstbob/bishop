"""End-to-end smoke checks through the gateway."""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

EMAIL = "admin@townssquare.local"
PASSWORD = "ChangeMe!123"
TIMEOUT_SEC = 20
HEALTH_RETRIES = 30
HEALTH_WAIT_SEC = 2


def _check(name, method, path, auth, expect=None, max_status=None, body="", retry=False, login=False):
    return {
        "name": name, "method": method, "path": path, "auth": auth, "expect": expect,
        "max_status": max_status, "body": body, "retry": retry, "login": login,
    }


def build_checks(extra: list[dict]) -> list[dict]:
    login_body = json.dumps({"email": EMAIL, "password": PASSWORD})
    checks = [
        _check("gateway health", "GET", "/api/auth/health", False, expect=200, retry=True),
        _check("support health", "GET", "/api/support/health", False, expect=200, retry=True),
        _check("login", "POST", "/api/auth/login", False, expect=200, body=login_body, login=True),
        _check("tools list", "GET", "/api/tools", True, max_status=500),
        _check("tickets list", "GET", "/api/tickets", True, max_status=500),
        _check("apps", "GET", "/api/apps", True, max_status=500),
    ]
    for item in extra:
        method = item["method"]
        path = item["path"]
        checks.append(_check(
            item.get("why") or f"{method} {path}", method, path, bool(item.get("auth")),
            expect=int(item["expect_status"]), body=item.get("body") or "",
        ))
    return checks


def format_result(passed: bool, status: int, method: str, path: str, name: str) -> str:
    return f"{'PASS' if passed else 'FAIL'}  {status}  {method} {path}  — {name}"


def summary_line(passed: int, total: int) -> str:
    return f"e2e: {passed}/{total} checks passed"


def is_ok(check: dict, status: int) -> bool:
    if check["expect"] is not None:
        return status == check["expect"]
    return 0 < status < check["max_status"]


def request(base: str, check: dict, token: str) -> tuple[int, str]:
    data = check["body"].encode() if check["body"] else None
    req = urllib.request.Request(base + check["path"], data=data, method=check["method"])
    if data:
        req.add_header("Content-Type", "application/json")
    if check["auth"] and token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SEC) as resp:
            return resp.status, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")
    except (urllib.error.URLError, OSError):
        return 0, ""


def run_check(base: str, check: dict, token: str) -> tuple[int, str]:
    attempts = HEALTH_RETRIES if check["retry"] else 1
    status, text = 0, ""
    for i in range(attempts):
        status, text = request(base, check, token)
        if is_ok(check, status):
            break
        if i < attempts - 1:
            time.sleep(HEALTH_WAIT_SEC)
    return status, text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="bship e2e smoke checks")
    parser.add_argument("--base", required=True)
    parser.add_argument("--checks", default="")
    args = parser.parse_args(argv)

    extra: list[dict] = []
    if args.checks and Path(args.checks).is_file():
        extra = json.loads(Path(args.checks).read_text())

    checks = build_checks(extra)
    token = ""
    passed = 0
    for check in checks:
        status, text = run_check(args.base, check, token)
        ok = is_ok(check, status)
        if check["login"] and ok:
            try:
                token = json.loads(text).get("accessToken") or ""
            except (json.JSONDecodeError, AttributeError):
                token = ""
            ok = bool(token)
        passed += ok
        print(format_result(ok, status, check["method"], check["path"], check["name"]), flush=True)
    print(summary_line(passed, len(checks)))
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
