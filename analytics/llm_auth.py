"""Credentials for the briefing's Claude call.

Two ways in, tried in this order:

1. Keyless (Workload Identity Federation). In GitHub Actions the job asks GitHub
   for a short-lived signed identity token and the Anthropic SDK exchanges it for
   a short-lived access token. Nothing secret is stored anywhere. Needs the
   ANTHROPIC_FEDERATION_RULE_ID and ANTHROPIC_ORGANIZATION_ID variables and
   `id-token: write` on the job.
2. ANTHROPIC_API_KEY, kept as the fallback.

See analytics/README.md for the one-time setup.
"""
from __future__ import annotations

import base64
import json
import os
import urllib.request
from contextlib import contextmanager

AUDIENCE = "https://api.anthropic.com"
STATIC_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
OPTIONAL_VARS = ("ANTHROPIC_SERVICE_ACCOUNT_ID", "ANTHROPIC_WORKSPACE_ID", "ANTHROPIC_SCOPE", "ANTHROPIC_PROFILE")


def _has_identity_token_source() -> bool:
    return bool(os.getenv("ANTHROPIC_IDENTITY_TOKEN") or os.getenv("ANTHROPIC_IDENTITY_TOKEN_FILE")
                or (os.getenv("ACTIONS_ID_TOKEN_REQUEST_URL") and os.getenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN")))


def keyless_configured() -> bool:
    return bool(os.getenv("ANTHROPIC_FEDERATION_RULE_ID") and os.getenv("ANTHROPIC_ORGANIZATION_ID")
                and _has_identity_token_source())


def available() -> list[str]:
    """Auth modes to try, in order."""
    modes = ["keyless"] if keyless_configured() else []
    if os.getenv("ANTHROPIC_API_KEY"):
        modes.append("api_key")
    return modes


def _github_identity_token() -> str:
    """Ask GitHub Actions for a fresh identity token (it expires after about 5 minutes)."""
    sep = "&" if "?" in os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"] else "?"
    req = urllib.request.Request(
        f"{os.environ['ACTIONS_ID_TOKEN_REQUEST_URL']}{sep}audience={AUDIENCE}",
        headers={"Authorization": f"Bearer {os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)["value"]


def token_subject(jwt: str) -> str:
    """The token's `sub` claim (not secret). It is what the federation rule matches on."""
    try:
        body = jwt.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))).get("sub", "?")
    except Exception:
        return "?"


@contextmanager
def _without(names):
    saved = {n: os.environ.pop(n) for n in names if n in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def client(mode: str):
    """An Anthropic client for one auth mode."""
    import anthropic

    if mode == "api_key":
        return anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    if not (os.getenv("ANTHROPIC_IDENTITY_TOKEN") or os.getenv("ANTHROPIC_IDENTITY_TOKEN_FILE")):
        os.environ["ANTHROPIC_IDENTITY_TOKEN"] = _github_identity_token()
        print("briefing auth: GitHub identity token subject =", token_subject(os.environ["ANTHROPIC_IDENTITY_TOKEN"]))
    # A stored key or token outranks federation in the SDK, so hide them while it resolves credentials.
    # Unset repository variables arrive as empty strings, which the token exchange rejects, so hide those too.
    empty = [n for n in OPTIONAL_VARS if os.environ.get(n) == ""]
    with _without([*STATIC_VARS, *empty]):
        return anthropic.Anthropic()


def probe(model: str) -> dict:
    """Check that sign-in works, without spending tokens (token counting is free).

    Run on every pipeline run so a broken sign-in shows up in meta.json long before
    the monthly briefing needs it. Returns the first mode that works.
    """
    tried = []
    for mode in available():
        try:
            client(mode).messages.count_tokens(model=model, messages=[{"role": "user", "content": "ping"}])
            return {"ok": True, "mode": mode, "tried": tried + [mode]}
        except Exception as e:
            print(f"claude sign-in check: {mode} failed ({type(e).__name__}: {e})")
            tried.append(mode)
    return {"ok": False, "mode": None, "tried": tried}
