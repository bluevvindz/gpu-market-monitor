"""The schedule must never keep a runner waiting (Dec 21 2026: a 3-hour sleep in heartbeat.yml
used ~41,000 runner minutes a month per repo). heartbeat.yml is the only scheduled workflow."""
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def _load(name):
    w = yaml.safe_load((WF / name).read_text())
    return w, w.get("on", w.get(True))  # PyYAML reads the key `on` as True


def test_heartbeat_never_sleeps_and_is_short():
    w, on = _load("heartbeat.yml")
    assert on.get("schedule") and "workflow_dispatch" in on
    for job in w["jobs"].values():
        assert job["timeout-minutes"] <= 5
        for step in job["steps"]:
            run = step.get("run", "")
            assert "sleep $" not in run and "sleep \"$" not in run, "never wait on a runner"


def test_pipeline_has_no_cron_and_does_not_chain_heartbeat():
    _, on = _load("pipeline.yml")
    assert "schedule" not in on
    assert "heartbeat.yml/dispatches" not in (WF / "pipeline.yml").read_text()


def test_chain_waits_in_the_environment_not_on_a_runner():
    w, on = _load("chain.yml")
    assert "workflow_dispatch" in on and "schedule" not in on
    hop = w["jobs"]["hop"]
    assert hop["environment"] == "heartbeat-wait" and hop["timeout-minutes"] <= 5
    assert w["concurrency"]["cancel-in-progress"] is True
    text = (WF / "chain.yml").read_text()
    assert "MIN_WAIT" in text  # stops instead of looping when the wait timer is missing
    for step in hop["steps"]:
        assert "sleep" not in step.get("run", "")
