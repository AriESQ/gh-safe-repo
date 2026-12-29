"""Tests for the settings registry (gh_safe_repo/settings.py).

Tier and direction coverage of the generated tables is in test_merge_policy.py.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from gh_safe_repo.commands._common import _resolve_branches
from gh_safe_repo.config_manager import ConfigManager
from gh_safe_repo.plugins.actions import ActionsPlugin
from gh_safe_repo.plugins.branch_protection import BranchProtectionPlugin
from gh_safe_repo.plugins.releases import ReleasesPlugin
from gh_safe_repo.plugins.repository import RepositoryPlugin
from gh_safe_repo.plugins.security import SecurityPlugin
from gh_safe_repo.plugins.tag_protection import TagProtectionPlugin
from gh_safe_repo.settings import ENDPOINTS, SECTION_TIERS, SETTINGS

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "tools" / "api_drift" / "catalog.json"
_CATALOG_ENDPOINTS = {
    f"{e['method']} {e['path']}": e for e in json.loads(CATALOG.read_text())["endpoints"]
}


def _id(setting):
    return f"{setting.section}.{setting.name}"


def test_each_setting_is_listed_once():
    keys = [(s.section, s.name) for s in SETTINGS]
    assert len(keys) == len(set(keys))


@pytest.mark.parametrize("setting", SETTINGS, ids=_id)
def test_only_repo_state_settings_have_a_tier(setting):
    assert (setting.tier is not None) == (setting.section in SECTION_TIERS)


@pytest.mark.parametrize("setting", [s for s in SETTINGS if s.depends_on], ids=_id)
def test_dependency_names_a_setting_in_the_same_section(setting):
    parent, _ = setting.depends_on
    assert (setting.section, parent) in {(s.section, s.name) for s in SETTINGS}


@pytest.mark.parametrize("setting", SETTINGS, ids=_id)
def test_a_name_that_differs_from_githubs_says_why(setting):
    github_names = [n.split(".")[-1] for n in setting.api_names.values()]
    if setting.api_path:
        github_names.append(setting.api_path.replace("-", "_"))
    if any(n != setting.name for n in github_names):
        assert setting.name_note


_PLUGINS = {
    # auto_init=True as create.py passes it, so the config value does not count here.
    "repo": lambda *a: RepositoryPlugin(*a, auto_init=True),
    "actions": lambda *a: ActionsPlugin(*a, is_public=True),
    "branch_protection": lambda *a: BranchProtectionPlugin(*a, is_public=True),
    "tag_protection": lambda *a: TagProtectionPlugin(*a, is_public=True),
    "security": lambda *a: SecurityPlugin(*a, is_public=True),
    "releases": lambda *a: ReleasesPlugin(*a),
}

# Read by the commands rather than by a plugin; tested on their own below.
_READ_BY_COMMANDS = {("repo", "auto_init"), ("branch_protection", "protected_branches")}
# Applied when a repository is created; `audit` / `fix` never compare it.
_CREATE_ONLY = {("repo", "private")}

# A second value for each setting that is not a boolean.
_OTHER_VALUES = {
    "allowed_actions": "all",
    "patterns_allowed": "owner/action@*",
    "default_workflow_permissions": "write",
    "fork_pr_approval_policy": "first_time_contributors",
    "required_approving_review_count": "2",
    "protected_tags": "v*",
}


def _two_values(setting):
    if setting.default in (None, "true", "false"):
        return "true", "false"
    return setting.default, _OTHER_VALUES[setting.name]


def _effect(setting, value, mode):
    """The plan rows and API writes of the setting's plugin with this value."""
    config = ConfigManager(config_path="/tmp/nonexistent-gh-safe-repo.ini")
    config.apply_overrides({(setting.section, setting.name): value})
    client = MagicMock()
    client.repo_path.side_effect = lambda owner, repo, suffix="": f"/repos/{owner}/{repo}/{suffix}"
    client.call_api.return_value = (404, "")
    client.call_json.return_value = {}
    plugin = _PLUGINS[setting.section](client, "owner", "repo", config)
    current = dict(plugin.github_defaults) if mode == "audit" else None
    plan = plugin.plan(current)
    plugin.apply(plan)
    rows = [(c.type, c.key, c.old, c.new, c.reason) for c in plan.changes]
    return sorted(map(repr, rows)), sorted(map(repr, client.call_json.call_args_list))


_KNOWN_UNHANDLED = {("actions", "enabled"): "#189: never applied or audited"}


def _case(setting):
    reason = _KNOWN_UNHANDLED.get((setting.section, setting.name))
    marks = [pytest.mark.xfail(reason=reason, strict=True)] if reason else []
    return pytest.param(setting, id=_id(setting), marks=marks)


_HANDLED = [
    _case(s)
    for s in SETTINGS
    if s.config_key and s.section in SECTION_TIERS and (s.section, s.name) not in _READ_BY_COMMANDS
]


class TestEverySettingIsHandled:
    """A setting no code acts on would be accepted in a config file and do nothing."""

    @pytest.mark.parametrize("mode", ["create", "audit"])
    @pytest.mark.parametrize("setting", _HANDLED)
    def test_changing_the_value_changes_what_the_plugin_does(self, setting, mode):
        first, second = _two_values(setting)
        changed = _effect(setting, first, mode) != _effect(setting, second, mode)
        create_only = mode == "audit" and (setting.section, setting.name) in _CREATE_ONLY
        assert changed != create_only

    def test_protected_branches_reaches_the_commands(self):
        config = ConfigManager(config_path="/tmp/nonexistent-gh-safe-repo.ini")
        config.apply_overrides({("branch_protection", "protected_branches"): "release"})
        assert _resolve_branches(config) == ["release"]

    def test_auto_init_is_read_by_create(self):
        source = (ROOT / "gh_safe_repo" / "commands" / "create.py").read_text()
        assert 'config.getbool("repo", "auto_init"' in source


class TestAgainstApiCatalog:
    """GitHub names exist in the API description. The catalog records top-level
    fields only, so only the first part of a nested name is checked."""

    @pytest.mark.parametrize("label", ENDPOINTS)
    def test_endpoint_is_in_the_catalog(self, label):
        assert ENDPOINTS[label] in _CATALOG_ENDPOINTS

    @pytest.mark.parametrize("setting", [s for s in SETTINGS if s.api_names], ids=_id)
    def test_field_is_in_the_request_or_response(self, setting):
        for label, name in setting.api_names.items():
            spec = _CATALOG_ENDPOINTS[ENDPOINTS[label]]["spec"]
            fields = set(spec.get("request_fields", [])) | set(spec.get("response_fields", []))
            assert name.split(".")[0] in fields, (label, name)

    @pytest.mark.parametrize("setting", [s for s in SETTINGS if s.api_path], ids=_id)
    def test_own_endpoint_is_in_the_catalog(self, setting):
        assert f"PUT /repos/{{owner}}/{{repo}}/{setting.api_path}" in _CATALOG_ENDPOINTS
