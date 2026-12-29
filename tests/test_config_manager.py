"""Tests for config_manager.py."""

import tempfile
import textwrap

import pytest
from gh_safe_repo.config_manager import ConfigManager
from gh_safe_repo.errors import ConfigError


class TestConfigManagerDefaults:
    def setup_method(self):
        # Use a non-existent path so only defaults are loaded
        self.config = ConfigManager(config_path="/tmp/nonexistent-gh-safe-repo.ini")

    def test_delete_branch_on_merge_default_false(self):
        assert self.config.getbool("repo", "delete_branch_on_merge") is False

    def test_workflow_permissions_default_read(self):
        assert self.config.get("actions", "default_workflow_permissions") == "read"

    def test_can_approve_prs_default_false(self):
        assert self.config.getbool("actions", "can_approve_pull_request_reviews") is False

    def test_private_default_true(self):
        assert self.config.getbool("repo", "private") is True


class TestConfigManagerOverrides:
    def test_apply_overrides_bool(self):
        config = ConfigManager(config_path="/tmp/nonexistent-gh-safe-repo.ini")
        assert config.getbool("repo", "delete_branch_on_merge") is False
        config.apply_overrides({("repo", "delete_branch_on_merge"): "true"})
        assert config.getbool("repo", "delete_branch_on_merge") is True

    def test_apply_overrides_string(self):
        config = ConfigManager(config_path="/tmp/nonexistent-gh-safe-repo.ini")
        config.apply_overrides({("actions", "default_workflow_permissions"): "write"})
        assert config.get("actions", "default_workflow_permissions") == "write"


class TestConfigManagerFileLoading:
    def test_user_config_overrides_defaults(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".ini", delete=False) as f:
            f.write(textwrap.dedent("""\
                [repo]
                has_wiki = true
                delete_branch_on_merge = true
            """))
            path = f.name

        config = ConfigManager(config_path=path)
        assert config.getbool("repo", "has_wiki") is True
        assert config.getbool("repo", "delete_branch_on_merge") is True

    def test_invalid_config_raises(self):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".ini", delete=False) as f:
            f.write("[invalid\n")
            path = f.name

        with pytest.raises(ConfigError):
            ConfigManager(config_path=path)


class TestConfigManagerSettings:
    def setup_method(self):
        self.config = ConfigManager(config_path="/tmp/nonexistent-gh-safe-repo.ini")

    def test_repo_settings_returns_dict(self):
        settings = self.config.repo_settings()
        assert isinstance(settings, dict)
        assert "delete_branch_on_merge" in settings

    def test_actions_settings_returns_dict(self):
        settings = self.config.actions_settings()
        assert isinstance(settings, dict)
        assert "default_workflow_permissions" in settings

    def test_repo_settings_rejects_all_merge_strategies_disabled(self, tmp_path):
        ini = tmp_path / "test.ini"
        ini.write_text(
            "[repo]\n"
            "allow_squash_merge = false\n"
            "allow_merge_commit = false\n"
            "allow_rebase_merge = false\n"
        )
        config = ConfigManager(config_path=str(ini))
        with pytest.raises(ConfigError, match="merge strateg"):
            config.repo_settings()


class TestUnknownEntries:
    """Sections and keys nothing reads are reported, not fatal (#199)."""

    def _load(self, tmp_path, text):
        path = tmp_path / "gh-safe-repo.ini"
        path.write_text(textwrap.dedent(text))
        return path, ConfigManager(config_path=str(path))

    def test_typo_and_unknown_section_are_named_with_the_file(self, tmp_path):
        path, config = self._load(
            tmp_path,
            """
            [actions]
            verified_alowed = false

            [nonsense]
            x = 1
            """,
        )
        assert config.unknown_entries == (
            f"{path}: unknown key 'verified_alowed' in [actions], ignored",
            f"{path}: unknown section [nonsense], ignored",
        )
        assert config.getbool("actions", "verified_allowed") is True

    def test_section_names_are_case_sensitive(self, tmp_path):
        _, config = self._load(tmp_path, "[Repo]\nprivate = false\n")
        assert len(config.unknown_entries) == 1

    def test_plan_row_without_a_config_key_is_reported(self, tmp_path):
        _, config = self._load(tmp_path, "[security]\nsecret_scanning = false\n")
        assert len(config.unknown_entries) == 1

    def test_keys_without_a_default_are_known(self, tmp_path):
        _, config = self._load(
            tmp_path,
            """
            [repo]
            has_wiki = false
            [pre_flight_scan]
            use_trufflehog = false
            """,
        )
        assert config.unknown_entries == ()

    def test_default_section_is_reported_once(self, tmp_path):
        _, config = self._load(tmp_path, "[DEFAULT]\nfoo = 1\n[repo]\n[actions]\n")
        assert len(config.unknown_entries) == 1
        assert "[DEFAULT]" in config.unknown_entries[0]

    def test_no_file_reports_nothing(self, tmp_path):
        config = ConfigManager(config_path=str(tmp_path / "missing.ini"))
        assert config.unknown_entries == ()
