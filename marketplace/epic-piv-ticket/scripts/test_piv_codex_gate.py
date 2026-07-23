"""Tests for piv-codex-gate.py — deterministic parts only.

No network, no Archon, no live codex/gh. Each test maps one distinct code path:
verdict-line parsing (last-wins, fail-closed), prompt composition, env-driven
command building, round counting, and main()'s exit contract with subprocess
mocked.
"""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

_SCRIPT = Path(__file__).resolve().parent / "piv-codex-gate.py"
spec = importlib.util.spec_from_file_location("piv_codex_gate", _SCRIPT)
cg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cg)


# -- parse_gate_line ---------------------------------------------------

def test_parse_pass():
    assert cg.parse_gate_line("findings...\nGATE: PASS\n") == 0


def test_parse_fail_with_counts():
    assert cg.parse_gate_line("...\nGATE: FAIL (2 blockers, 4 majors)\n") == 1


def test_parse_absent_fails_closed():
    assert cg.parse_gate_line("reviewer crashed mid-review, no verdict") == 2
    assert cg.parse_gate_line("") == 2
    assert cg.parse_gate_line(None) == 2


def test_parse_last_line_wins():
    text = "GATE: FAIL (1 blockers, 0 majors)\n...reconsidered...\nGATE: PASS\n"
    assert cg.parse_gate_line(text) == 0


def test_parse_ignores_inline_mentions():
    # The regex is MULTILINE ^-anchored: a mid-sentence mention of the format
    # is not a verdict line, so both of these fail closed (2).
    assert cg.parse_gate_line("end with the line GATE: PASS or GATE: FAIL") == 2
    assert cg.parse_gate_line("we might print gate: pass eventually") == 2


# -- compose_prompt ----------------------------------------------------

def test_prompt_contains_checklist_spec_and_format():
    p = cg.compose_prompt(42, '{"title": "ticket spec"}', "main", "3 files changed", "", 1)
    for token in ("authorization grain", "dry-run", "non-vacuity", "ticket spec",
                  "GATE: PASS", "GATE: FAIL", "event-loop", "#42", "round 1"):
        assert token.lower() in p.lower(), token


def test_prompt_focus_block_only_when_present():
    without = cg.compose_prompt(1, "{}", "main", "", "", 1)
    with_focus = cg.compose_prompt(1, "{}", "main", "", "watch the tenant seam", 2)
    assert "ADDITIONAL ATTACK FOCUS" not in without
    assert "watch the tenant seam" in with_focus


# -- build_codex_cmd (env-driven, call-time) ---------------------------

def test_cmd_default_no_model_flag(monkeypatch):
    monkeypatch.delenv("PIV_CODEX_MODEL", raising=False)
    monkeypatch.delenv("PIV_CODEX_EFFORT", raising=False)
    cmd = cg.build_codex_cmd("codex", "P")
    assert "-m" not in cmd
    assert "model_reasoning_effort=high" in cmd


def test_cmd_env_model_and_effort(monkeypatch):
    monkeypatch.setenv("PIV_CODEX_MODEL", "my-model")
    monkeypatch.setenv("PIV_CODEX_EFFORT", "xhigh")
    cmd = cg.build_codex_cmd("codex", "P")
    assert cmd[cmd.index("-m") + 1] == "my-model"
    assert "model_reasoning_effort=xhigh" in cmd


def test_cmd_bad_effort_degrades_to_high(monkeypatch):
    monkeypatch.setenv("PIV_CODEX_EFFORT", "ludicrous")
    cmd = cg.build_codex_cmd("codex", "P")
    assert "model_reasoning_effort=high" in cmd


# -- next_round --------------------------------------------------------

def test_next_round_counts_existing(tmp_path):
    assert cg.next_round(tmp_path) == 1
    (tmp_path / "codex-verdict-round1.md").write_text("x", encoding="utf-8")
    (tmp_path / "codex-verdict-round2.md").write_text("x", encoding="utf-8")
    (tmp_path / "design-verdict-round1.md").write_text("x", encoding="utf-8")  # not counted
    assert cg.next_round(tmp_path) == 3


# -- main() exit contract (subprocess fully mocked) --------------------

def _patch_codex_which(monkeypatch):
    monkeypatch.setattr(cg.shutil, "which", lambda name: "codex" if name == "codex" else None)


def _mock_run_factory(codex_stdout=None, codex_raises=None, gh_rc=0):
    def fake_run(cmd, **kwargs):
        if cmd[0] == "gh":
            return SimpleNamespace(returncode=gh_rc, stdout='{"title":"t","body":"b"}',
                                   stderr="" if gh_rc == 0 else "boom")
        if cmd[0] == "git":
            return SimpleNamespace(returncode=0, stdout=" 1 file changed\n", stderr="")
        if cmd[0] == "codex":
            if codex_raises:
                raise codex_raises
            return SimpleNamespace(returncode=0, stdout=codex_stdout, stderr="")
        raise AssertionError(f"unexpected cmd {cmd}")
    return fake_run


def test_main_pass_writes_artifact_and_exits_0(tmp_path, monkeypatch):
    _patch_codex_which(monkeypatch)
    monkeypatch.setattr(cg.subprocess, "run",
                        _mock_run_factory(codex_stdout="clean\nGATE: PASS\n"))
    rc = cg.main(["--issue", "42", "--artifacts", str(tmp_path)])
    assert rc == 0
    assert (tmp_path / "codex-verdict-round1.md").read_text(encoding="utf-8").endswith("GATE: PASS\n")


def test_main_fail_exits_1(tmp_path, monkeypatch):
    _patch_codex_which(monkeypatch)
    monkeypatch.setattr(cg.subprocess, "run",
                        _mock_run_factory(codex_stdout="bad\nGATE: FAIL (1 blockers, 0 majors)\n"))
    assert cg.main(["--issue", "1", "--artifacts", str(tmp_path)]) == 1


def test_main_unparseable_exits_2(tmp_path, monkeypatch):
    _patch_codex_which(monkeypatch)
    monkeypatch.setattr(cg.subprocess, "run", _mock_run_factory(codex_stdout="???"))
    assert cg.main(["--issue", "1", "--artifacts", str(tmp_path)]) == 2


def test_main_gh_failure_exits_2_without_codex(tmp_path, monkeypatch):
    _patch_codex_which(monkeypatch)
    calls = []
    base = _mock_run_factory(gh_rc=1)

    def spy(cmd, **kwargs):
        calls.append(cmd[0])
        return base(cmd, **kwargs)

    monkeypatch.setattr(cg.subprocess, "run", spy)
    assert cg.main(["--issue", "1", "--artifacts", str(tmp_path)]) == 2
    assert "codex" not in calls  # fail closed BEFORE spending a review


def test_main_codex_timeout_exits_2(tmp_path, monkeypatch):
    _patch_codex_which(monkeypatch)
    monkeypatch.setattr(
        cg.subprocess, "run",
        _mock_run_factory(codex_raises=subprocess.TimeoutExpired(cmd="codex", timeout=1)))
    assert cg.main(["--issue", "1", "--artifacts", str(tmp_path)]) == 2


def test_main_round_number_advances(tmp_path, monkeypatch):
    _patch_codex_which(monkeypatch)
    (tmp_path / "codex-verdict-round1.md").write_text("old", encoding="utf-8")
    monkeypatch.setattr(cg.subprocess, "run",
                        _mock_run_factory(codex_stdout="GATE: PASS\n"))
    assert cg.main(["--issue", "1", "--artifacts", str(tmp_path)]) == 0
    assert (tmp_path / "codex-verdict-round2.md").is_file()


def test_main_codex_not_on_path_exits_2_without_subprocess_call(tmp_path, monkeypatch):
    # shutil.which("codex") returns None — fail closed BEFORE touching
    # subprocess.run for codex, same contract as the gh-failure path.
    monkeypatch.setattr(cg.shutil, "which", lambda name: None)
    calls = []
    base = _mock_run_factory()

    def spy(cmd, **kwargs):
        calls.append(cmd[0])
        return base(cmd, **kwargs)

    monkeypatch.setattr(cg.subprocess, "run", spy)
    assert cg.main(["--issue", "1", "--artifacts", str(tmp_path)]) == 2
    assert "codex" not in calls
    assert not list(tmp_path.glob("codex-verdict-round*.md"))
