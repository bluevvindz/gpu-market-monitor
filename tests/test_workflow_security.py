"""Guard for keyless sign-in to the Claude API.

The pipeline signs in with a GitHub identity token, and Anthropic trusts any
token minted by a run on the main branch of this repository. The repository is
public, so no workflow that can mint such a token may ever run code or input
from outside it. These tests fail the build if someone adds that hole.
"""
from pathlib import Path

import yaml

WORKFLOWS = sorted((Path(__file__).parents[1] / ".github" / "workflows").glob("*.y*ml"))

# Triggers that run on main but are started by, or carry input from, anyone on the internet.
UNTRUSTED_TRIGGERS = {"pull_request_target", "issue_comment", "issues", "discussion", "discussion_comment",
                      "fork", "watch", "pull_request_review", "pull_request_review_comment"}
# Triggers a job that can mint an identity token is allowed to have.
TOKEN_SAFE_TRIGGERS = {"schedule", "workflow_dispatch", "push", "workflow_run"}
# The only places allowed to ask for an identity token: (file, job or None for the whole workflow).
TOKEN_ALLOWED = {("pipeline.yml", None), ("site.yml", "deploy")}


def _load(path):
    doc = yaml.safe_load(path.read_text())
    on = doc.get("on", doc.get(True))  # YAML reads a bare `on` as the boolean True
    triggers = {on} if isinstance(on, str) else set(on)
    return doc, triggers


def _mints_token(perms) -> bool:
    return perms == "write-all" or (isinstance(perms, dict) and perms.get("id-token") == "write")


def test_workflows_found():
    assert WORKFLOWS


def test_no_untrusted_triggers():
    for path in WORKFLOWS:
        _, triggers = _load(path)
        assert not triggers & UNTRUSTED_TRIGGERS, f"{path.name}: {triggers & UNTRUSTED_TRIGGERS} lets outsiders start a run on main"


def test_identity_token_only_where_expected():
    for path in WORKFLOWS:
        doc, triggers = _load(path)
        granted = {(path.name, None)} if _mints_token(doc.get("permissions")) else set()
        granted |= {(path.name, job) for job, spec in doc["jobs"].items() if _mints_token(spec.get("permissions"))}
        assert granted <= TOKEN_ALLOWED, f"{path.name}: id-token: write granted in an unexpected place: {granted - TOKEN_ALLOWED}"
        if granted:
            assert triggers <= TOKEN_SAFE_TRIGGERS, f"{path.name}: can mint an identity token but runs on {triggers - TOKEN_SAFE_TRIGGERS}"


def test_site_only_follows_the_pipeline():
    doc, _ = _load(next(p for p in WORKFLOWS if p.name == "site.yml"))
    on = doc.get("on", doc.get(True))
    # Built from main only: pushes to main, dispatches (pipeline.yml dispatches it after each run),
    # and, if ever restored, the pipeline's own workflow_run.
    assert set(on) <= {"push", "workflow_dispatch", "workflow_run"}
    if "workflow_run" in on:
        assert on["workflow_run"]["workflows"] == ["pipeline"]
    assert on["push"]["branches"] == ["main"]


def test_pipeline_passes_the_briefing_settings_the_owner_controls():
    """The spend ceiling and the draft/auto switch are repository variables: they do nothing unless the job gets them."""
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "pipeline.yml").read_text()
    for name in ("GMM_BRIEFING_MONTHLY_BUDGET_USD", "GMM_BRIEFING_MODE"):
        assert f"{name}: ${{{{ vars.{name} ||" in text
