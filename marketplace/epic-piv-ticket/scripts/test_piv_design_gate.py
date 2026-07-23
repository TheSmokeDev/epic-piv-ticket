"""Tests for piv-design-gate.py — deterministic parts only.

No network, no live gh, no real endpoint. Each test maps one distinct code
path: verdict parsing, env-driven wire config (required URL/model, key-env
indirection), auto-manifest building, inline size guard, and main()'s exit
contract with subprocess + urllib mocked.
"""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace

_SCRIPT = Path(__file__).resolve().parent / "piv-design-gate.py"
spec = importlib.util.spec_from_file_location("piv_design_gate", _SCRIPT)
dg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dg)


def _set_wire_env(monkeypatch, url="https://example.test/v1", model="m1",
                  key="k", key_env=None):
    monkeypatch.setenv("PIV_DESIGN_GATE_BASE_URL", url)
    monkeypatch.setenv("PIV_DESIGN_GATE_MODEL", model)
    if key_env:
        monkeypatch.setenv("PIV_DESIGN_GATE_API_KEY_ENV", key_env)
        monkeypatch.setenv(key_env, key)
    else:
        monkeypatch.delenv("PIV_DESIGN_GATE_API_KEY_ENV", raising=False)
        monkeypatch.setenv("PIV_DESIGN_GATE_API_KEY", key)


# -- parse_verdict -----------------------------------------------------

def test_verdict_pass():
    assert dg.parse_verdict("...\nGATE VERDICT - issue #4 @ abc: PASS\n") == 0


def test_verdict_request_changes():
    assert dg.parse_verdict("GATE VERDICT - issue #4 @ abc: REQUEST-CHANGES\n") == 1


def test_verdict_absent_fails_closed():
    assert dg.parse_verdict("no verdict emitted") == 2
    assert dg.parse_verdict("") == 2
    assert dg.parse_verdict(None) == 2


def test_verdict_last_wins():
    text = ("GATE VERDICT - issue #4 @ abc: REQUEST-CHANGES\n"
            "...on reflection...\n"
            "GATE VERDICT - issue #4 @ abc: PASS\n")
    assert dg.parse_verdict(text) == 0


# -- load_wire_config --------------------------------------------------

def test_wire_config_complete(monkeypatch):
    _set_wire_env(monkeypatch, url="https://api.example.test/v1/", model="big", key="sk-x")
    url, model, key = dg.load_wire_config()
    assert url == "https://api.example.test/v1/chat/completions"
    assert model == "big"
    assert key == "sk-x"


def test_wire_config_missing_url_returns_none(monkeypatch):
    monkeypatch.delenv("PIV_DESIGN_GATE_BASE_URL", raising=False)
    monkeypatch.setenv("PIV_DESIGN_GATE_MODEL", "m")
    monkeypatch.setenv("PIV_DESIGN_GATE_API_KEY", "k")
    assert dg.load_wire_config() is None


def test_wire_config_missing_model_returns_none(monkeypatch):
    monkeypatch.setenv("PIV_DESIGN_GATE_BASE_URL", "https://x.test/v1")
    monkeypatch.delenv("PIV_DESIGN_GATE_MODEL", raising=False)
    monkeypatch.setenv("PIV_DESIGN_GATE_API_KEY", "k")
    assert dg.load_wire_config() is None


def test_wire_config_key_env_indirection(monkeypatch):
    _set_wire_env(monkeypatch, key="via-indirect", key_env="MY_PROVIDER_KEY")
    monkeypatch.delenv("PIV_DESIGN_GATE_API_KEY", raising=False)
    _, _, key = dg.load_wire_config()
    assert key == "via-indirect"


def test_wire_config_missing_key_returns_none(monkeypatch):
    monkeypatch.setenv("PIV_DESIGN_GATE_BASE_URL", "https://x.test/v1")
    monkeypatch.setenv("PIV_DESIGN_GATE_MODEL", "m")
    monkeypatch.delenv("PIV_DESIGN_GATE_API_KEY_ENV", raising=False)
    monkeypatch.delenv("PIV_DESIGN_GATE_API_KEY", raising=False)
    assert dg.load_wire_config() is None


# -- build_auto_manifest / inline_manifest -----------------------------

def test_auto_manifest_filters_and_appends_arch_doc(monkeypatch, tmp_path):
    diff_out = "src/mod.py\nassets/logo.png\ndocs/notes.md\n"
    monkeypatch.setattr(dg.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=0, stdout=diff_out, stderr=""))
    body = "See docs/feature.architecture.md for decisions."
    paths = dg.build_auto_manifest("main", body, tmp_path)
    assert "src/mod.py" in paths
    assert "docs/notes.md" in paths
    assert "assets/logo.png" not in paths          # non-inlineable suffix
    assert "docs/feature.architecture.md" in paths  # doc link appended


def test_inline_manifest_notes_missing_never_fatal(tmp_path):
    (tmp_path / "present.md").write_text("hello", encoding="utf-8")
    text, total = dg.inline_manifest(["present.md", "absent.md"], tmp_path)
    assert "=== present.md ===" in text and "hello" in text
    assert "(NOT PRESENT in this tree)" in text
    assert total == len(b"hello")


# -- main() exit contract (subprocess + urllib mocked) -----------------

def _mock_gh_git(monkeypatch, issue_body=""):
    def fake_run(cmd, **kwargs):
        if cmd[0] == "gh":
            return SimpleNamespace(returncode=0,
                                   stdout=json.dumps({"title": "t", "body": issue_body}),
                                   stderr="")
        if cmd[0] == "git":
            return SimpleNamespace(returncode=0, stdout="abc1234\n", stderr="")
        raise AssertionError(f"unexpected cmd {cmd}")
    monkeypatch.setattr(dg.subprocess, "run", fake_run)


def _mock_wire(monkeypatch, content):
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    payload = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
    monkeypatch.setattr(dg.urllib.request, "urlopen", lambda req, timeout: _Resp(payload))


def test_main_pass_exits_0_and_writes_artifact(tmp_path, monkeypatch):
    _set_wire_env(monkeypatch)
    _mock_gh_git(monkeypatch)
    _mock_wire(monkeypatch, "fine\nGATE VERDICT - issue #7 @ abc1234: PASS\n")
    rc = dg.main(["--issue", "7", "--artifacts", str(tmp_path)])
    assert rc == 0
    assert (tmp_path / "design-verdict-round1.md").is_file()


def test_main_request_changes_exits_1(tmp_path, monkeypatch):
    _set_wire_env(monkeypatch)
    _mock_gh_git(monkeypatch)
    _mock_wire(monkeypatch, "GATE VERDICT - issue #7 @ abc1234: REQUEST-CHANGES\n")
    assert dg.main(["--issue", "7", "--artifacts", str(tmp_path)]) == 1


def test_main_wire_failure_exits_2(tmp_path, monkeypatch):
    _set_wire_env(monkeypatch)
    _mock_gh_git(monkeypatch)

    def boom(req, timeout):
        raise OSError("connection refused")

    monkeypatch.setattr(dg.urllib.request, "urlopen", boom)
    assert dg.main(["--issue", "7", "--artifacts", str(tmp_path)]) == 2


def test_main_missing_config_exits_2_before_wire(tmp_path, monkeypatch):
    monkeypatch.delenv("PIV_DESIGN_GATE_BASE_URL", raising=False)
    called = []
    monkeypatch.setattr(dg.urllib.request, "urlopen",
                        lambda *a, **k: called.append(1))
    assert dg.main(["--issue", "7", "--artifacts", str(tmp_path)]) == 2
    assert not called


def test_main_size_guard_exits_2_before_wire(tmp_path, monkeypatch):
    _set_wire_env(monkeypatch)
    big = tmp_path / "big.md"
    big.write_text("x" * (dg.MAX_INLINE_BYTES + 1), encoding="utf-8")
    manifest = tmp_path / "manifest.txt"
    manifest.write_text("big.md\n", encoding="utf-8")
    _mock_gh_git(monkeypatch)
    called = []
    monkeypatch.setattr(dg.urllib.request, "urlopen",
                        lambda *a, **k: called.append(1))
    monkeypatch.chdir(tmp_path)
    rc = dg.main(["--issue", "7", "--artifacts", str(tmp_path / "art"),
                  "--manifest", str(manifest)])
    assert rc == 2
    assert not called
