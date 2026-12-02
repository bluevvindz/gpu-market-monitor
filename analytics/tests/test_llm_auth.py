import base64
import json

import pandas as pd
import pytest

from analytics import briefing, llm_auth

FED = {"ANTHROPIC_FEDERATION_RULE_ID": "fdrl_test", "ANTHROPIC_ORGANIZATION_ID": "00000000-0000-0000-0000-000000000000"}
ALL = [*FED, "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_IDENTITY_TOKEN", "ANTHROPIC_IDENTITY_TOKEN_FILE",
       "ANTHROPIC_PROFILE", "ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_ID_TOKEN_REQUEST_TOKEN"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ALL:
        monkeypatch.delenv(k, raising=False)


def jwt(sub):
    seg = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    return f"{seg({'alg': 'none'})}.{seg({'sub': sub})}.sig"


def test_modes_in_order(monkeypatch):
    assert llm_auth.available() == []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert llm_auth.available() == ["api_key"]
    for k, v in FED.items():
        monkeypatch.setenv(k, v)
    assert llm_auth.available() == ["api_key"]  # ids alone are not enough: no identity token source
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://example.invalid/token?x=1")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "t")
    assert llm_auth.available() == ["keyless", "api_key"]


def test_empty_ci_variables_do_not_enable_keyless(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_FEDERATION_RULE_ID", "")
    monkeypatch.setenv("ANTHROPIC_ORGANIZATION_ID", "")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://example.invalid/token?x=1")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "t")
    assert llm_auth.available() == []


def test_keyless_client_ignores_stored_key(monkeypatch):
    for k, v in FED.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_URL", "https://example.invalid/token?x=1")
    monkeypatch.setenv("ACTIONS_ID_TOKEN_REQUEST_TOKEN", "t")
    monkeypatch.setattr(llm_auth, "_github_identity_token", lambda: jwt("repo:o/r:ref:refs/heads/main"))
    c = llm_auth.client("keyless")
    assert c.api_key is None  # federation, not the key
    import os
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-test"  # restored for the fallback
    assert llm_auth.client("api_key").api_key == "sk-test"


def test_subject():
    assert llm_auth.token_subject(jwt("repo:o/r:ref:refs/heads/main")) == "repo:o/r:ref:refs/heads/main"
    assert llm_auth.token_subject("garbage") == "?"


def test_falls_back_to_key_when_keyless_fails(monkeypatch):
    class Msg:
        stop_reason = "end_turn"
        usage = type("U", (), {"input_tokens": 1000, "output_tokens": 500})()
        content = [type("B", (), {"type": "text", "text": '{"title": "t", "bullets": [], "body_md": ""}'})()]

    class Client:
        def __init__(self, mode):
            self.mode, self.messages = mode, self

        def create(self, **kw):
            if self.mode == "keyless":
                raise RuntimeError("Authentication failed")
            return Msg()

    monkeypatch.setattr(llm_auth, "available", lambda: ["keyless", "api_key"])
    monkeypatch.setattr(llm_auth, "client", Client)
    facts = pd.DataFrame([{"fact_id": "a", "value": 1}])
    draft = briefing.draft_with_claude(facts, [], "2026-11")
    assert draft["_auth"] == "api_key" and draft["_usage"]["output_tokens"] == 500
    monkeypatch.setattr(llm_auth, "available", lambda: ["keyless"])
    with pytest.raises(RuntimeError):
        briefing.draft_with_claude(facts, [], "2026-11")
