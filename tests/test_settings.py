"""Tests for the settings registry (gh_safe_repo/settings.py).

Tier and direction coverage of the generated tables is in test_merge_policy.py.
"""

import json
from pathlib import Path

import pytest

from gh_safe_repo.settings import ENDPOINTS, SECTION_TIERS, SETTINGS

CATALOG = Path(__file__).resolve().parent.parent / "tools" / "api_drift" / "catalog.json"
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
