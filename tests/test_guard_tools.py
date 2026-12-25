import subprocess
import sys

import pytest

from airouter import fileguard
from airouter.fileguard import FileRefused, check_path, read_text
from airouter.store.db import Store
from airouter.tools import approvals, delegate, sandbox
from airouter.types import Tier

mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox")


def yes(_):
    return True


@pytest.mark.parametrize("name", [".env", ".env.local", ".ssh/id_rsa", "a/.aws/credentials", ".SSH/config"])
def test_blocked_paths(tmp_path, name):
    p = tmp_path / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x")
    with pytest.raises(FileRefused):
        read_text(p, tmp_path)


def test_ordinary_names_are_not_blocked(tmp_path):
    (tmp_path / "environment.md").write_text("ok")
    assert read_text(tmp_path / "environment.md", tmp_path) == "ok"


def test_symlinks_and_parents_cannot_escape(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "out.txt").write_text("x")
    (root / "link").symlink_to(tmp_path / "out.txt")
    for p in (root / "link", root / ".." / "out.txt", tmp_path / "out.txt"):
        with pytest.raises(FileRefused):
            check_path(p, root)
    (root / ".env").write_text("x")
    (root / "innocent").symlink_to(root / ".env")
    with pytest.raises(FileRefused):
        check_path(root / "innocent", root)


def test_size_cap_and_binary(tmp_path):
    (tmp_path / "big").write_text("x" * 11)
    (tmp_path / "bin").write_bytes(b"a\0b")
    for name in ("big", "bin"):
        with pytest.raises(FileRefused):
            read_text(tmp_path / name, tmp_path, max_bytes=10)


def test_approval_is_exact_single_use_and_audited():
    store = Store()
    a = approvals.request("shell", {"argv": ["ls"]}, "", yes, store)
    with pytest.raises(approvals.NotApproved):
        a.spend("shell", {"argv": ["rm"]})
    a.spend("shell", {"argv": ["ls"]})
    with pytest.raises(approvals.NotApproved):
        a.spend("shell", {"argv": ["ls"]})
    with pytest.raises(approvals.NotApproved):
        approvals.request("shell", {}, "", lambda _: False, store)
    events = [r[0].split()[0] for r in store.db.execute("SELECT event FROM audit ORDER BY id")]
    assert events == ["approved", "denied"]


def shell(argv, cwd, **kw):
    a = approvals.request("shell", {"argv": argv, "cwd": str(cwd.resolve())}, "", yes, Store())
    return sandbox.run_shell(argv, cwd, a, **kw)


@mac
def test_sandbox_limits_writes_network_secrets_and_env(tmp_path, monkeypatch, server):
    monkeypatch.setenv("GROQ_API_KEY", "s3cret")
    work, other = tmp_path / "work", tmp_path / "other"
    work.mkdir()
    other.mkdir()
    (work / ".env").write_text("hidden-value")
    assert shell(["/usr/bin/touch", "in.txt"], work).code == 0
    assert shell(["/usr/bin/touch", str(other / "out.txt")], work).code != 0 and not list(other.iterdir())
    assert shell(["/usr/bin/curl", "-s", "-m", "3", server.url], work).code != 0
    # The same request works outside the sandbox, so the failure above is the sandbox and not the server.
    assert subprocess.run(["/usr/bin/curl", "-s", "-m", "3", server.url], check=False).returncode == 0
    assert "hidden-value" not in shell(["/bin/cat", ".env"], work).output
    assert "s3cret" not in shell(["/usr/bin/env"], work).output


@mac
def test_sandbox_blocks_secret_folders(tmp_path, monkeypatch):
    home = tmp_path.resolve() / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "key").write_text("hidden-value")
    monkeypatch.setattr(sandbox.Path, "home", lambda: home)
    r = shell(["/bin/cat", str(home / ".ssh" / "key")], tmp_path)
    assert r.code != 0 and "hidden-value" not in r.output


@mac
def test_sandbox_timeout_and_output_cap(tmp_path):
    r = shell(["/bin/sleep", "20"], tmp_path, timeout=0.5)
    assert r.timed_out
    r = shell(["/usr/bin/yes"], tmp_path, cap=1000)
    assert r.truncated and len(r.output) == 1000


@mac
def test_patch_applies_only_as_approved(tmp_path):
    (tmp_path / "a.txt").write_text("one\n")
    patch = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one\n+two\n"
    payload = {"patch": patch, "cwd": str(tmp_path.resolve())}
    a = approvals.request("file_write", payload, "", yes, Store())
    with pytest.raises(approvals.NotApproved):
        sandbox.apply_patch(patch.replace("two", "evil"), tmp_path, a)
    r = sandbox.apply_patch(patch, tmp_path, a)
    assert r.code == 0, r.output
    assert (tmp_path / "a.txt").read_text() == "two\n"


@pytest.mark.parametrize("name", ["../x", ".env", ".ssh/config"])
def test_patch_paths_are_guarded(tmp_path, name):
    patch = f"--- /dev/null\n+++ b/{name}\n@@ -0,0 +1 @@\n+x\n"
    a = approvals.request("file_write", {"patch": patch, "cwd": str(tmp_path.resolve())}, "", yes, Store())
    with pytest.raises(FileRefused):
        sandbox.apply_patch(patch, tmp_path, a)


def test_delegate_gates_and_env(monkeypatch):
    from datetime import date

    d = delegate.Delegate(name="x", argv=["x"], enabled=True, reviewed=date.today().isoformat())
    assert delegate.check_delegate(d, Tier.public, 30) is None
    assert "--public" in delegate.check_delegate(d, Tier.private, 30)
    assert "stale" in delegate.check_delegate(d.model_copy(update={"reviewed": ""}), Tier.public, 30)
    assert "disabled" in delegate.check_delegate(d.model_copy(update={"enabled": False}), Tier.public, 30)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "x")
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    assert not {"ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"} & set(delegate.delegate_env())


def test_delegate_works_in_a_separate_worktree(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=repo, check=True)
    d = delegate.Delegate(name="fake", argv=["/usr/bin/touch", "{task}"])
    a = approvals.request("external_send", delegate.payload(d, "made.txt", repo), "", yes, Store())
    r, tree, branch = delegate.run_delegate(d, "made.txt", repo, a, tmp_path / "trees")
    assert r.code == 0 and (tree / "made.txt").exists() and not (repo / "made.txt").exists()
    assert branch.startswith("hearth/")


def test_builtin_block_list_survives_empty_config(tmp_path):
    assert ".ssh" in fileguard.BLOCKED
    with pytest.raises(FileRefused):
        check_path(tmp_path / ".ssh", tmp_path, [])
