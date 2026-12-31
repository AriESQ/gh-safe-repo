"""Tests for `gh-safe-repo config` (#202)."""

import json
from unittest.mock import patch

import pytest

from gh_safe_repo import settings
from gh_safe_repo.cli import main
from gh_safe_repo.config_manager import ConfigManager, value_problem
from gh_safe_repo.git_transport import TRANSPORT_MODES
from gh_safe_repo.security_scanner import TRUFFLEHOG_MODES

USER_INI = """[repo]
has_wiki = false
private = true

[actions]
verified_allowed = false

[pre_flight_scan]
banned_strings = one,
    two
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """No config file of the machine running the tests is ever found."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))


def run(capsys, *argv):
    """(exit code, stdout, stderr). Fails the test if GitHub would be contacted."""
    code = 0
    with patch("sys.argv", ["gh-safe-repo", *argv]):
        with patch("subprocess.run", side_effect=AssertionError("config must be offline")):
            try:
                main()
            except SystemExit as e:
                code = e.code
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def written(path):
    config = ConfigManager(config_path=str(path), require_exists=True)
    return {
        (s.section, s.name): config.get_raw(s.section, s.name)
        for s in settings.SETTINGS
        if s.config_key and config.is_written(s.section, s.name)
    }


def test_without_a_file_every_setting_is_listed_and_none_is_set(tmp_path, capsys):
    code, out, err = run(capsys, "config")
    assert (code, err) == (0, "")
    assert "#allowed_actions = selected" in out
    assert "# has_wiki =    (no default; set true or false to apply)" in out
    assert str(tmp_path / "gh-safe-repo.ini") in out
    assert str(tmp_path / "xdg" / "gh-safe-repo" / "gh-safe-repo.ini") in out
    saved = tmp_path / "saved.ini"
    saved.write_text(out)
    assert written(saved) == {}


@pytest.mark.parametrize("extra", [[], ["--diff"]])
def test_saved_output_sets_no_key_the_file_did_not(extra, tmp_path, capsys):
    ini = tmp_path / "gh-safe-repo.ini"
    ini.write_text(USER_INI)
    _, out, _ = run(capsys, "config", *extra)
    saved = tmp_path / "saved.ini"
    saved.write_text(out)
    if extra:
        # private = true is the default, so --diff leaves it out.
        assert set(written(ini)) - set(written(saved)) == {("repo", "private")}
    else:
        assert written(saved) == written(ini)


def test_diff_shows_what_differs(tmp_path, capsys):
    (tmp_path / "gh-safe-repo.ini").write_text(USER_INI)
    _, out, _ = run(capsys, "config", "--diff")
    assert "has_wiki = false" in out  # no default: any written value differs
    assert "# default: true\nverified_allowed = false" in out
    assert "private =" not in out and "[branch_protection]" not in out


def test_no_config_reads_no_file(tmp_path, capsys):
    (tmp_path / "gh-safe-repo.ini").write_text(USER_INI)
    code, out, _ = run(capsys, "--no-config", "config", "--diff")
    assert code == 0
    assert "no file, built-in defaults" in out and "# No values differ." in out


def test_unknown_entries_warn_and_exit_0(tmp_path, capsys):
    (tmp_path / "gh-safe-repo.ini").write_text("[repo]\nprivte = true\n")
    code, out, err = run(capsys, "config")
    assert code == 0
    assert "unknown key 'privte'" in err and "# WARNING:" in out


@pytest.mark.parametrize(
    "ini,message",
    [
        ("[actions]\nsha_pinning_required = ture\n", "expected true or false"),
        ("[repo]\nhas_wiki = on\n", "expected true or false"),
        ("[actions]\nallowed_actions = Selected\n", "expected one of"),
        ("[git_transport]\nmode = ssh\n", "expected one of"),
        ("[branch_protection]\nrequired_approving_review_count = 7\n", "0 to 6"),
        ("[pre_flight_scan]\nscan_exclude_paths = (\n", "invalid regular expression"),
        (
            "[repo]\nallow_squash_merge = false\nallow_merge_commit = false\n"
            "allow_rebase_merge = false\n",
            "all merge strategies",
        ),
        ("no section\n", "Failed to parse"),
    ],
)
def test_invalid_file_exits_1(ini, message, tmp_path, capsys):
    (tmp_path / "gh-safe-repo.ini").write_text(ini)
    code, out, err = run(capsys, "config")
    assert code == 1
    assert message in err and "# ERROR:" in out


def test_missing_config_path_exits_1(capsys):
    code, _, err = run(capsys, "--config", "nope.ini", "config")
    assert code == 1 and "Config file not found" in err


def test_json(tmp_path, capsys):
    ini = tmp_path / "gh-safe-repo.ini"
    ini.write_text(USER_INI)
    code, out, _ = run(capsys, "config", "--json")
    doc = json.loads(out)
    assert code == 0
    assert doc["file"] == str(ini) and doc["errors"] == [] and doc["warnings"] == []
    row = next(r for r in doc["settings"] if r["key"] == "verified_allowed")
    assert row == {
        "section": "actions",
        "key": "verified_allowed",
        "value": "false",
        "default": "true",
        "from_file": True,
    }


@pytest.mark.parametrize(
    "setting",
    [s for s in settings.SETTINGS if s.config_key and s.default is not None],
    ids=lambda s: f"{s.section}.{s.name}",
)
def test_every_default_is_valid(setting):
    assert value_problem(setting, setting.default) is None


def test_tool_choices_match_the_code_that_reads_them():
    choices = {s.name: s.choices for s in settings.SETTINGS if s.choices}
    assert choices == {"trufflehog_mode": TRUFFLEHOG_MODES, "mode": TRANSPORT_MODES}


@pytest.mark.parametrize(
    "argv",
    [
        ["scan", "."],
        ["new", "alice/app", "--dry-run"],
        ["audit", "alice/app"],
        ["fix", "alice/app", "--yes"],
    ],
    ids=lambda argv: argv[0],
)
def test_other_commands_stop_on_an_invalid_value(argv, tmp_path, capsys):
    """`ture` read as false, so it silently loosened the setting."""
    (tmp_path / "gh-safe-repo.ini").write_text("[actions]\nsha_pinning_required = ture\n")
    with patch("gh_safe_repo.commands._common.GitHubClient") as client:
        code, _, err = run(capsys, *argv)
    assert code == 1
    assert "[actions] sha_pinning_required: expected true or false" in err
    client.assert_not_called()
