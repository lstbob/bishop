"""Scope check for the GitHub Packages token that gates and prepare commands can read."""
from __future__ import annotations

import os
import urllib.error
import urllib.request

ALLOWED = {"read:packages"}


def extra_scopes(header: str | None) -> list[str] | None:
    if header is None:
        return None
    scopes = {s.strip() for s in header.split(",") if s.strip()}
    return sorted(scopes - ALLOWED)


def fetch_scopes(token: str, timeout: int = 15) -> str | None:
    req = urllib.request.Request(
        "https://api.github.com/user", headers={"Authorization": f"token {token}"}, method="HEAD",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.headers.get("X-OAuth-Scopes")
    except urllib.error.HTTPError as exc:
        return exc.headers.get("X-OAuth-Scopes") if exc.headers else None
    except OSError:
        return None


def too_wide(env: dict[str, str] | None = None, fetch=fetch_scopes) -> list[str]:
    token = (env if env is not None else os.environ).get("GITHUB_PACKAGES_TOKEN", "")
    if not token:
        return []
    return extra_scopes(fetch(token)) or []


def packages_token_status(env: dict[str, str] | None = None, fetch=fetch_scopes) -> tuple[bool, str]:
    token = (env if env is not None else os.environ).get("GITHUB_PACKAGES_TOKEN", "")
    if not token:
        return True, "GITHUB_PACKAGES_TOKEN is not set"
    extra = extra_scopes(fetch(token))
    if extra is None:
        return False, "the scopes of GITHUB_PACKAGES_TOKEN are unknown; use a classic token with read:packages only"
    if extra:
        return False, "GITHUB_PACKAGES_TOKEN has more scopes than read:packages: " + ", ".join(extra)
    return True, "GITHUB_PACKAGES_TOKEN has read:packages only"
