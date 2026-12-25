from airouter.classify.rules import classify_task
from airouter.secrets import scrubbed_env
from airouter.types import Request


def test_classifier_rules():
    assert classify_task(Request(prompt="fix this bug in main.py")) == "code"
    assert classify_task(Request(prompt="hello")) == "chat"
    assert classify_task(Request(prompt="x", task="long")) == "long"


def test_scrubbed_env_removes_secrets(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "s3cret")
    monkeypatch.setenv("HOME_X", "ok")
    env = scrubbed_env()
    assert "GROQ_API_KEY" not in env and env["HOME_X"] == "ok"
