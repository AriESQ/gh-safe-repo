"""Tests for plugins — all API calls mocked."""

import json
from unittest.mock import MagicMock, patch

import pytest
from gh_safe_repo.config_manager import ConfigManager
from gh_safe_repo.diff import ChangeCategory, ChangeType
from gh_safe_repo.errors import APIError, RepoExistsError
from gh_safe_repo.plugins.actions import ActionsPlugin
from gh_safe_repo.plugins.branch_protection import BranchProtectionPlugin
from gh_safe_repo.plugins.releases import ReleasesPlugin
from gh_safe_repo.plugins.repository import RepositoryPlugin
from gh_safe_repo.plugins.security import SecurityPlugin
from gh_safe_repo.plugins.tag_protection import TagProtectionPlugin


def make_mock_client():
    client = MagicMock()
    client.repo_path.side_effect = lambda owner, repo, suffix="": (
        f"/repos/{owner}/{repo}/{suffix.lstrip('/')}" if suffix else f"/repos/{owner}/{repo}"
    )
    return client


def make_config(overrides=None):
    config = ConfigManager(config_path="/tmp/nonexistent-gh-safe-repo.ini")
    if overrides:
        config.apply_overrides(overrides)
    return config


class TestRepositoryPlugin:
    def test_plan_includes_add_for_repo(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        assert any(c.key == "repository" for c in adds)

    def test_plan_does_not_manage_has_wiki_by_default(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        assert not any(c.key == "has_wiki" for c in plan.changes)

    def test_plan_manages_has_wiki_when_opted_in(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo",
                                  make_config({("repo", "has_wiki"): "false"}))
        plan = plugin.plan()
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        wiki_change = next((c for c in updates if c.key == "has_wiki"), None)
        assert wiki_change is not None
        assert wiki_change.old is True
        assert wiki_change.new is False

    def test_plan_no_update_for_delete_branch_on_merge(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        dbom = next((c for c in updates if c.key == "delete_branch_on_merge"), None)
        assert dbom is None  # safe default matches GitHub default, no change needed

    def test_apply_posts_to_user_repos(self):
        client = make_mock_client()
        client.call_json.return_value = {"id": 1, "name": "my-repo"}
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        plugin.apply(plan)
        # First call should be POST /user/repos
        first_call = client.call_json.call_args_list[0]
        assert first_call.args[0] == "POST"
        assert first_call.args[1] == "/user/repos"
        assert first_call.args[2]["name"] == "my-repo"

    def test_apply_patches_settings(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        config = make_config({("repo", "has_wiki"): "false"})
        plugin = RepositoryPlugin(client, "alice", "my-repo", config)
        plan = plugin.plan()
        plugin.apply(plan)
        patch_calls = [
            c for c in client.call_json.call_args_list if c.args[0] == "PATCH"
        ]
        assert len(patch_calls) == 1
        patch_body = patch_calls[0].args[2]
        assert patch_body.get("has_wiki") is False
        assert "delete_branch_on_merge" not in patch_body  # matches GitHub default

    def test_apply_raises_repo_exists_on_422(self):
        client = make_mock_client()
        client.call_json.side_effect = APIError("Unprocessable Entity", status_code=422)
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        with pytest.raises(RepoExistsError):
            plugin.apply(plan)

    def test_plan_includes_description_when_source_description_set(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  source_description="A cool tool")
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        desc = next((c for c in adds if c.key == "description"), None)
        assert desc is not None
        assert desc.new == "A cool tool"

    def test_plan_no_description_change_when_source_description_empty(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  source_description="")
        plan = plugin.plan()
        assert not any(c.key == "description" for c in plan.changes)

    def test_plan_includes_topics_when_source_topics_set(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  source_topics=["go", "cli"])
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        topics = next((c for c in adds if c.key == "topics"), None)
        assert topics is not None
        assert topics.new == "go, cli"

    def test_apply_patches_description(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  source_description="My desc")
        plan = plugin.plan()
        plugin.apply(plan)
        patch_calls = [c for c in client.call_json.call_args_list if c.args[0] == "PATCH"]
        assert len(patch_calls) == 1
        assert patch_calls[0].args[2].get("description") == "My desc"

    def test_apply_puts_topics(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  source_topics=["python", "cli"])
        plan = plugin.plan()
        plugin.apply(plan)
        put_calls = [
            c for c in client.call_json.call_args_list
            if c.args[0] == "PUT" and "topics" in c.args[1]
        ]
        assert len(put_calls) == 1
        assert put_calls[0].args[2] == {"names": ["python", "cli"]}

    def test_apply_no_topics_call_when_no_topics(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  source_topics=[])
        plan = plugin.plan()
        plugin.apply(plan)
        topics_puts = [
            c for c in client.call_json.call_args_list
            if c.args[0] == "PUT" and "topics" in c.args[1]
        ]
        assert len(topics_puts) == 0

    def test_plan_includes_readme_delete_when_suppress(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  suppress_readme=True)
        plan = plugin.plan()
        readme = next(
            (c for c in plan.changes
             if c.type == ChangeType.DELETE
             and c.category == ChangeCategory.FILE
             and c.key == "readme"),
            None,
        )
        assert readme is not None
        assert readme.old == "README.md"

    def test_plan_no_readme_delete_by_default(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        assert not any(c.key == "readme" for c in plan.changes)

    def test_remove_readme_gets_sha_then_deletes(self):
        client = make_mock_client()
        client.get_json.return_value = {"sha": "abc123"}
        client.call_json.return_value = {}
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  suppress_readme=True)
        plugin.created_default_branch = "main"
        plugin.remove_readme()
        client.get_json.assert_called_once_with("/repos/alice/my-repo/contents/README.md")
        delete_calls = [c for c in client.call_json.call_args_list if c.args[0] == "DELETE"]
        assert len(delete_calls) == 1
        assert delete_calls[0].args[1] == "/repos/alice/my-repo/contents/README.md"
        body = delete_calls[0].args[2]
        assert body["sha"] == "abc123"
        assert body["branch"] == "main"

    def test_remove_readme_omits_branch_when_unknown(self):
        client = make_mock_client()
        client.get_json.return_value = {"sha": "abc123"}
        client.call_json.return_value = {}
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  suppress_readme=True)
        plugin.remove_readme()  # created_default_branch defaults to None
        delete_calls = [c for c in client.call_json.call_args_list if c.args[0] == "DELETE"]
        assert "branch" not in delete_calls[0].args[2]

    def test_remove_readme_noop_when_not_suppress(self):
        client = make_mock_client()
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plugin.remove_readme()
        client.get_json.assert_not_called()
        assert not any(
            c.args[0] == "DELETE" for c in client.call_json.call_args_list
        )

    @patch("gh_safe_repo.plugins.repository.time.sleep")
    def test_remove_readme_retries_get_on_404(self, mock_sleep):
        client = make_mock_client()
        client.get_json.side_effect = [
            APIError("not found", status_code=404),
            {"sha": "abc123"},
        ]
        client.call_json.return_value = {}
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config(),
                                  suppress_readme=True)
        plugin.remove_readme()
        assert client.get_json.call_count == 2
        delete_calls = [c for c in client.call_json.call_args_list if c.args[0] == "DELETE"]
        assert len(delete_calls) == 1

    @patch("gh_safe_repo.plugins.repository.time.sleep")
    def test_apply_retries_patch_on_404_after_create(self, mock_sleep):
        """After POST /user/repos, a 404 on PATCH should be retried."""
        client = make_mock_client()
        # POST succeeds, first PATCH 404s, second PATCH succeeds
        client.call_json.side_effect = [
            {"id": 1, "name": "my-repo"},         # POST /user/repos
            APIError("Not Found", status_code=404),  # PATCH attempt 1
            {},                                      # PATCH attempt 2
        ]
        config = make_config({("repo", "has_wiki"): "false"})
        plugin = RepositoryPlugin(client, "alice", "my-repo", config)
        plan = plugin.plan()
        plugin.apply(plan)
        patch_calls = [c for c in client.call_json.call_args_list if c.args[0] == "PATCH"]
        assert len(patch_calls) == 2
        mock_sleep.assert_called_once_with(1)

    @patch("gh_safe_repo.plugins.repository.time.sleep")
    def test_apply_raises_after_max_retries(self, mock_sleep):
        """After exhausting retries, the 404 should propagate."""
        client = make_mock_client()
        client.call_json.side_effect = [
            {"id": 1, "name": "my-repo"},
            APIError("Not Found", status_code=404),
            APIError("Not Found", status_code=404),
            APIError("Not Found", status_code=404),
            APIError("Not Found", status_code=404),
        ]
        config = make_config({("repo", "has_wiki"): "false"})
        plugin = RepositoryPlugin(client, "alice", "my-repo", config)
        plan = plugin.plan()
        with pytest.raises(APIError):
            plugin.apply(plan)


class TestActionsPlugin:
    def test_plan_includes_workflow_permissions_update(self):
        client = make_mock_client()
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        wp = next((c for c in updates if c.key == "default_workflow_permissions"), None)
        assert wp is not None
        assert wp.old == "write"
        assert wp.new == "read"

    def test_plan_includes_can_approve_update(self):
        client = make_mock_client()
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        cap = next((c for c in updates if c.key == "can_approve_pull_request_reviews"), None)
        assert cap is not None
        assert cap.old is True
        assert cap.new is False

    def test_plan_includes_sha_pinning_update(self):
        client = make_mock_client()
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        sha = next((c for c in updates if c.key == "sha_pinning_required"), None)
        assert sha is not None
        assert sha.old is False
        assert sha.new is True

    def test_apply_puts_sha_pinning_to_permissions_endpoint(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        plugin.apply(plan)
        calls = client.call_json.call_args_list
        perms_calls = [c for c in calls if c.args[1].endswith("actions/permissions")]
        assert len(perms_calls) == 1
        body = perms_calls[0].args[2]
        assert body.get("sha_pinning_required") is True
        assert body.get("enabled") is True

    def test_apply_puts_workflow_permissions(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        plugin.apply(plan)
        calls = client.call_json.call_args_list
        workflow_calls = [c for c in calls if c.args[1].endswith("actions/permissions/workflow")]
        assert len(workflow_calls) == 1
        body = workflow_calls[0].args[2]
        assert body.get("default_workflow_permissions") == "read"
        assert body.get("can_approve_pull_request_reviews") is False

    def test_plan_includes_fork_pr_approval_update(self):
        client = make_mock_client()
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        fp = next((c for c in updates if c.key == "fork_pr_approval_policy"), None)
        assert fp is not None
        assert fp.old == "first_time_contributors_new_to_github"
        assert fp.new == "all_external_contributors"

    def test_apply_puts_fork_pr_approval_policy(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        plugin.apply(plan)
        calls = client.call_json.call_args_list
        fork_calls = [c for c in calls if c.args[1].endswith("fork-pr-contributor-approval")]
        assert len(fork_calls) == 1
        body = fork_calls[0].args[2]
        assert body == {"approval_policy": "all_external_contributors"}

    def test_no_apply_when_using_github_defaults(self):
        client = make_mock_client()
        config = make_config({
            ("actions", "allowed_actions"): "all",
            ("actions", "default_workflow_permissions"): "write",
            ("actions", "can_approve_pull_request_reviews"): "true",
            ("actions", "sha_pinning_required"): "false",
            ("actions", "fork_pr_approval_policy"): "first_time_contributors_new_to_github",
        })
        plugin = ActionsPlugin(client, "alice", "my-repo", config)
        plan = plugin.plan()
        plugin.apply(plan)
        # No API calls since desired == GitHub default
        assert not client.call_json.called

    def test_plan_includes_allowed_actions_update(self):
        client = make_mock_client()
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        aa = next((c for c in updates if c.key == "allowed_actions"), None)
        assert aa is not None
        assert aa.old == "all"
        assert aa.new == "selected"

    def test_plan_selected_includes_sub_settings(self):
        client = make_mock_client()
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        keys = {c.key for c in updates}
        assert "github_owned_allowed" not in keys  # default true == desired true
        assert "verified_allowed" in keys  # default false -> desired true

    def test_plan_no_sub_settings_when_allowed_all(self):
        """When allowed_actions is 'all', selected-actions sub-settings are not planned."""
        client = make_mock_client()
        config = make_config({("actions", "allowed_actions"): "all"})
        plugin = ActionsPlugin(client, "alice", "my-repo", config)
        plan = plugin.plan()
        keys = {c.key for c in plan.changes}
        assert "github_owned_allowed" not in keys
        assert "verified_allowed" not in keys
        assert "patterns_allowed" not in keys

    def test_apply_puts_allowed_actions_to_permissions_endpoint(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        plugin.apply(plan)
        calls = client.call_json.call_args_list
        perms_calls = [c for c in calls if c.args[1].endswith("actions/permissions")]
        assert len(perms_calls) == 1
        body = perms_calls[0].args[2]
        assert body.get("allowed_actions") == "selected"

    def test_apply_puts_selected_actions_to_selected_endpoint(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        plugin.apply(plan)
        calls = client.call_json.call_args_list
        selected_calls = [c for c in calls if c.args[1].endswith("selected-actions")]
        assert len(selected_calls) == 1
        body = selected_calls[0].args[2]
        assert body.get("verified_allowed") is True

    def test_apply_patterns_allowed(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        config = make_config({("actions", "patterns_allowed"): "myorg/*, actions/setup-node@*"})
        plugin = ActionsPlugin(client, "alice", "my-repo", config)
        plan = plugin.plan()
        plugin.apply(plan)
        calls = client.call_json.call_args_list
        selected_calls = [c for c in calls if c.args[1].endswith("selected-actions")]
        assert len(selected_calls) == 1
        body = selected_calls[0].args[2]
        assert body.get("patterns_allowed") == ["actions/setup-node@*", "myorg/*"]


class TestBranchProtectionPlugin:
    # --- Private repo (default) — all changes should be SKIP ---

    def test_plan_private_repo_emits_skip(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        assert all(c.type == ChangeType.SKIP for c in plan.changes)

    def test_apply_private_repo_does_nothing(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        plugin.apply(plan)
        client.call_json.assert_not_called()

    # --- Public repo — should add protection rules ---

    def test_plan_public_repo_emits_add_changes(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        assert len(adds) > 0

    def test_plan_public_repo_includes_force_push_change(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        fp_change = next((c for c in adds if c.key == "allow_force_pushes"), None)
        assert fp_change is not None
        assert fp_change.new is False  # we disable force pushes (GH default is True)

    def test_plan_public_repo_includes_require_pr_change(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        pr_change = next((c for c in adds if c.key == "require_pull_request"), None)
        assert pr_change is not None
        assert pr_change.new is True

    def test_apply_public_repo_puts_branch_protection(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        config = make_config({("branch_protection", "use_rulesets"): "false"})
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", config, is_public=True)
        plan = plugin.plan()
        plugin.apply(plan)
        assert client.call_json.called
        call = client.call_json.call_args
        assert call.args[0] == "PUT"
        assert "branches/main/protection" in call.args[1]

    def test_apply_public_repo_body_has_correct_fields(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        config = make_config({("branch_protection", "use_rulesets"): "false"})
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", config, is_public=True)
        plan = plugin.plan()
        plugin.apply(plan)
        body = client.call_json.call_args.args[2]
        assert body["allow_force_pushes"] is False
        assert body["allow_deletions"] is False
        assert body["enforce_admins"] is False
        assert body["required_pull_request_reviews"]["dismiss_stale_reviews"] is True
        assert body["required_pull_request_reviews"]["required_approving_review_count"] == 1

    def test_apply_public_repo_uses_explicit_branches(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        config = make_config({("branch_protection", "use_rulesets"): "false"})
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", config, is_public=True, branches=["master"])
        plan = plugin.plan()
        plugin.apply(plan)
        assert "branches/master/protection" in client.call_json.call_args.args[1]

    def test_apply_multi_branch_calls_put_for_each(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        config = make_config({("branch_protection", "use_rulesets"): "false"})
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", config, is_public=True, branches=["master", "main"]
        )
        plan = plugin.plan()
        plugin.apply(plan)
        put_calls = [c for c in client.call_json.call_args_list if c.args[0] == "PUT"]
        urls = [c.args[1] for c in put_calls]
        assert any("branches/master/protection" in u for u in urls)
        assert any("branches/main/protection" in u for u in urls)

    def test_apply_404_branch_not_found_skips_gracefully(self):
        from gh_safe_repo.errors import APIError as _APIError
        client = make_mock_client()
        # master → 404, main → success
        def side_effect(method, path, body=None):
            if "master" in path:
                raise _APIError("not found", status_code=404)
            return {}
        client.call_json.side_effect = side_effect
        config = make_config({("branch_protection", "use_rulesets"): "false"})
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", config, is_public=True, branches=["master", "main"]
        )
        plan = plugin.plan()
        plugin.apply(plan)  # should not raise
        put_calls = [c for c in client.call_json.call_args_list if c.args[0] == "PUT"]
        assert len(put_calls) == 2  # both attempted

    def test_plan_public_repo_includes_protected_branches_key(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True, branches=["main"]
        )
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        pb = next((c for c in adds if c.key == "protected_branches"), None)
        assert pb is not None
        assert pb.new == "main"

    def test_plan_multi_branch_protected_branches_value(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True, branches=["master", "main"]
        )
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        pb = next((c for c in adds if c.key == "protected_branches"), None)
        assert pb is not None
        assert pb.new == "master, main"

    # --- Paid plan private repo ---

    def test_plan_private_paid_repo_emits_add_changes(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        assert len(adds) > 0

    # --- Rulesets API ---

    def test_apply_rulesets_is_default(self):
        client = make_mock_client()
        client.call_api.return_value = (200, "[]")  # no existing ruleset
        client.call_json.return_value = {}
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        plugin.apply(plan)
        call = client.call_json.call_args
        assert call.args[0] == "POST"
        assert call.args[1].endswith("/rulesets")

    def test_apply_posts_new_ruleset_when_absent(self):
        client = make_mock_client()
        client.call_api.return_value = (200, "[]")  # no existing ruleset
        client.call_json.return_value = {}
        config = make_config({("branch_protection", "use_rulesets"): "true"})
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", config, is_public=True)
        plan = plugin.plan()
        plugin.apply(plan)
        call = client.call_json.call_args
        assert call.args[0] == "POST"
        assert call.args[1].endswith("/rulesets")

    def test_apply_puts_existing_ruleset(self):
        client = make_mock_client()
        # Existing ruleset present → upsert should PUT (the documented
        # update method; there is no PATCH), not POST.
        existing = json.dumps([
            {"id": 99, "name": "gh-safe-repo defaults", "target": "branch"},
        ])
        client.call_api.return_value = (200, existing)
        client.call_json.return_value = {}
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        plugin.apply(plan)
        call = client.call_json.call_args
        assert call.args[0] == "PUT"
        assert call.args[1].endswith("/rulesets/99")

    def test_apply_uses_classic_endpoint_when_disabled(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        config = make_config({("branch_protection", "use_rulesets"): "false"})
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", config, is_public=True)
        plan = plugin.plan()
        plugin.apply(plan)
        assert client.call_json.called
        call = client.call_json.call_args
        assert call.args[0] == "PUT"
        assert "branches/main/protection" in call.args[1]

    def test_ruleset_body_includes_pr_rule(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        desired = plugin._desired()
        body = plugin._build_ruleset_body(desired)
        rule_types = [r["type"] for r in body["rules"]]
        assert "pull_request" in rule_types

    def test_ruleset_body_admin_bypass_when_enforce_admins_false(self):
        client = make_mock_client()
        # enforce_admins defaults to false in safe defaults
        plugin = BranchProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        desired = plugin._desired()
        body = plugin._build_ruleset_body(desired)
        assert len(body["bypass_actors"]) == 1
        assert body["bypass_actors"][0]["actor_id"] == 5
        assert body["bypass_actors"][0]["actor_type"] == "RepositoryRole"

    def test_ruleset_body_includes_all_branches(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True, branches=["master", "main"]
        )
        desired = plugin._desired()
        body = plugin._build_ruleset_body(desired)
        include = body["conditions"]["ref_name"]["include"]
        assert "refs/heads/master" in include
        assert "refs/heads/main" in include

    def test_ruleset_body_single_branch(self):
        client = make_mock_client()
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True, branches=["develop"]
        )
        desired = plugin._desired()
        body = plugin._build_ruleset_body(desired)
        include = body["conditions"]["ref_name"]["include"]
        assert include == ["refs/heads/develop"]


class TestSecurityPlugin:
    # --- Private repo (default) — all changes should be SKIP ---

    def test_plan_private_repo_emits_skips(self):
        client = make_mock_client()
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        assert all(c.type == ChangeType.SKIP for c in plan.changes)
        # Should have skips for all security features
        skip_keys = {c.key for c in plan.changes}
        assert "dependabot_alerts" in skip_keys
        assert "secret_scanning" in skip_keys
        assert "dependabot_security_updates" in skip_keys

    def test_apply_private_repo_does_nothing(self):
        client = make_mock_client()
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()
        plugin.apply(plan)
        client.call_json.assert_not_called()

    # --- Public repo — should enable Dependabot ---

    def test_plan_public_repo_has_dependabot_add(self):
        client = make_mock_client()
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        dep = next((c for c in adds if c.key == "dependabot_alerts"), None)
        assert dep is not None
        assert dep.new is True

    def test_plan_public_repo_secret_scanning_is_skip(self):
        # Secret scanning is automatic for public repos — no API action needed
        client = make_mock_client()
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        skips = [c for c in plan.changes if c.type == ChangeType.SKIP]
        ss = next((c for c in skips if c.key == "secret_scanning"), None)
        assert ss is not None
        assert "automatic" in ss.reason.lower()

    def test_plan_public_repo_dependency_graph_is_skip(self):
        # Dependency graph is automatic for public repos
        client = make_mock_client()
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        skips = [c for c in plan.changes if c.type == ChangeType.SKIP]
        dg = next((c for c in skips if c.key == "enable_dependency_graph"), None)
        assert dg is not None
        assert "automatic" in dg.reason.lower()

    def test_plan_private_paid_repo_dependency_graph_is_skip_no_api(self):
        # Dependency graph has no writable REST API for private repos
        client = make_mock_client()
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        plan = plugin.plan()
        skips = [c for c in plan.changes if c.type == ChangeType.SKIP]
        dg = next((c for c in skips if c.key == "enable_dependency_graph"), None)
        assert dg is not None
        assert "no rest api" in dg.reason.lower()

    def test_apply_public_repo_enables_dependabot(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        plugin.apply(plan)
        assert client.call_json.called
        put_calls = [c for c in client.call_json.call_args_list if c.args[0] == "PUT"]
        vuln_calls = [c for c in put_calls if "vulnerability-alerts" in c.args[1]]
        assert len(vuln_calls) == 1

    def test_plan_public_repo_no_dependabot_when_disabled(self):
        client = make_mock_client()
        config = make_config({("security", "enable_dependabot_alerts"): "false"})
        plugin = SecurityPlugin(client, "alice", "my-repo", config, is_public=True)
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        assert not any(c.key == "dependabot_alerts" for c in adds)

    # --- New security features: public repo ---

    def test_plan_public_repo_has_security_updates_add(self):
        client = make_mock_client()
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        dep_sec = next((c for c in adds if c.key == "dependabot_security_updates"), None)
        assert dep_sec is not None
        assert dep_sec.new is True

    def test_plan_public_repo_has_private_vuln_reporting_add(self):
        client = make_mock_client()
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        pvr = next((c for c in adds if c.key == "private_vulnerability_reporting"), None)
        assert pvr is not None
        assert pvr.new is True

    def test_plan_private_paid_repo_skips_private_vuln_reporting(self):
        # GitHub offers it for public repos only; a paid plan does not unlock it.
        client = make_mock_client()
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        pvr = [c for c in plugin.plan().changes if c.key == "private_vulnerability_reporting"]
        assert len(pvr) == 1
        assert pvr[0].type == ChangeType.SKIP
        assert "public" in pvr[0].reason

    def test_plan_public_repo_has_push_protection_add(self):
        client = make_mock_client()
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        pp = next((c for c in adds if c.key == "enable_secret_scanning_push_protection"), None)
        assert pp is not None
        assert pp.new is True

    def test_apply_public_repo_enables_all_features(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        plan = plugin.plan()
        plugin.apply(plan)

        put_calls = [c for c in client.call_json.call_args_list if c.args[0] == "PUT"]
        patch_calls = [c for c in client.call_json.call_args_list if c.args[0] == "PATCH"]

        # PUT calls: vulnerability-alerts, automated-security-fixes, private-vulnerability-reporting
        vuln = [c for c in put_calls if "vulnerability-alerts" in c.args[1]]
        auto_fix = [c for c in put_calls if "automated-security-fixes" in c.args[1]]
        pvr = [c for c in put_calls if "private-vulnerability-reporting" in c.args[1]]
        assert len(vuln) == 1
        assert len(auto_fix) == 1
        assert len(pvr) == 1

        # PATCH call: push protection must include secret_scanning alongside it
        assert len(patch_calls) == 1
        sa_body = patch_calls[0].args[2]["security_and_analysis"]
        assert sa_body["secret_scanning"] == {"status": "enabled"}
        assert sa_body["secret_scanning_push_protection"] == {"status": "enabled"}

    def test_plan_public_repo_no_security_updates_when_disabled(self):
        client = make_mock_client()
        config = make_config({("security", "enable_dependabot_security_updates"): "false"})
        plugin = SecurityPlugin(client, "alice", "my-repo", config, is_public=True)
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        assert not any(c.key == "dependabot_security_updates" for c in adds)

    # --- Private paid plan repo ---

    def test_plan_private_paid_repo_has_dependabot_add(self):
        client = make_mock_client()
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        dep = next((c for c in adds if c.key == "dependabot_alerts"), None)
        assert dep is not None
        assert dep.new is True

    def test_plan_private_paid_repo_has_secret_scanning_add(self):
        client = make_mock_client()
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        ss = next((c for c in adds if c.key == "secret_scanning"), None)
        assert ss is not None
        assert ss.new is True

    def test_plan_private_paid_repo_has_all_new_features(self):
        client = make_mock_client()
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        add_keys = {c.key for c in adds}
        assert "dependabot_security_updates" in add_keys
        assert "enable_secret_scanning_push_protection" in add_keys
        # private vulnerability reporting is public-only, even on paid plans
        assert "private_vulnerability_reporting" not in add_keys
        # dependency_graph should be SKIP (no REST API)
        skips = [c for c in plan.changes if c.type == ChangeType.SKIP]
        assert any(c.key == "enable_dependency_graph" for c in skips)

    def test_apply_private_paid_repo_batches_security_analysis(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        plan = plugin.plan()
        plugin.apply(plan)
        # PATCH call: secret_scanning + push_protection batched
        patch_calls = [
            c for c in client.call_json.call_args_list if c.args[0] == "PATCH"
        ]
        assert len(patch_calls) == 1
        sa_body = patch_calls[0].args[2]["security_and_analysis"]
        assert sa_body["secret_scanning"] == {"status": "enabled"}
        assert sa_body["secret_scanning_push_protection"] == {"status": "enabled"}

        # PUT calls: dependabot alerts, security updates; never private vuln
        # reporting, which GitHub offers for public repos only
        put_calls = [c for c in client.call_json.call_args_list if c.args[0] == "PUT"]
        assert any("vulnerability-alerts" in c.args[1] for c in put_calls)
        assert any("automated-security-fixes" in c.args[1] for c in put_calls)
        assert not any("private-vulnerability-reporting" in c.args[1] for c in put_calls)


# ── Audit mode: fetch_current_state() and plan(current_state=...) ─────────────


class TestRepositoryPluginAudit:
    def test_fetch_current_state_calls_get_repo_data(self):
        client = make_mock_client()
        client.get_repo_data.return_value = {
            "private": True,
            "has_wiki": False,
            "has_issues": True,
            "has_projects": False,
            "delete_branch_on_merge": True,
            "allow_squash_merge": True,
            "allow_merge_commit": False,
            "allow_rebase_merge": True,
        }
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        state = plugin.fetch_current_state()
        client.get_repo_data.assert_called_once_with("alice", "my-repo")
        assert state["delete_branch_on_merge"] is True

    def test_plan_audit_no_create_entry(self):
        client = make_mock_client()
        # current_state matches desired → all SKIP, no CREATE
        current_state = {
            "private": True,
            "has_wiki": False,
            "has_issues": True,
            "has_projects": False,
            "delete_branch_on_merge": False,
            "allow_squash_merge": True,
            "allow_merge_commit": True,
            "allow_rebase_merge": True,
        }
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan(current_state=current_state)
        assert not any(c.key == "repository" for c in plan.changes)

    def test_plan_audit_emits_update_for_diff(self):
        client = make_mock_client()
        # allow_merge_commit differs: current=True, desired=True (default) — use
        # allow_rebase_merge which differs from safe default (True vs True is same,
        # so use allow_merge_commit=True desired vs current=False to force UPDATE)
        current_state = {
            "private": True,
            "delete_branch_on_merge": False,
            "allow_squash_merge": True,
            "allow_merge_commit": False,  # differs from safe default (true)
            "allow_rebase_merge": True,
        }
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan(current_state=current_state)
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        change = next((c for c in updates if c.key == "allow_merge_commit"), None)
        assert change is not None
        assert change.old is False
        assert change.new is True

    def test_plan_audit_emits_skip_for_match(self):
        client = make_mock_client()
        current_state = {
            "private": True,
            "delete_branch_on_merge": False,
            "allow_squash_merge": True,
            "allow_merge_commit": True,
            "allow_rebase_merge": True,
        }
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan(current_state=current_state)
        skips = [c for c in plan.changes if c.type == ChangeType.SKIP]
        assert any(c.key == "allow_merge_commit" for c in skips)
        skip = next(c for c in skips if c.key == "allow_merge_commit")
        assert skip.reason == "Already at desired value"

    def test_apply_audit_skips_post(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        # In audit mode plan has no CREATE entry → POST should be skipped
        current_state = {
            "private": True,
            "delete_branch_on_merge": False,
            "allow_squash_merge": True,
            "allow_merge_commit": False,  # differs → UPDATE
            "allow_rebase_merge": True,
        }
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan(current_state=current_state)
        plugin.apply(plan)
        post_calls = [c for c in client.call_json.call_args_list if c.args[0] == "POST"]
        assert len(post_calls) == 0
        patch_calls = [c for c in client.call_json.call_args_list if c.args[0] == "PATCH"]
        assert len(patch_calls) == 1

    def test_apply_create_mode_still_posts(self):
        client = make_mock_client()
        client.call_json.return_value = {}
        plugin = RepositoryPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan()  # create mode
        plugin.apply(plan)
        post_calls = [c for c in client.call_json.call_args_list if c.args[0] == "POST"]
        assert len(post_calls) == 1


class TestActionsPluginAudit:
    def test_fetch_current_state_calls_get_json(self):
        client = make_mock_client()
        client.get_json.side_effect = [
            {"sha_pinning_required": True, "allowed_actions": "all"},  # /actions/permissions
            {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": False},  # /workflow
            {"approval_policy": "all_external_contributors"},  # /fork-pr-contributor-approval
        ]
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        state = plugin.fetch_current_state()
        assert client.get_json.call_count == 3
        assert state["sha_pinning_required"] is True
        assert state["allowed_actions"] == "all"
        assert state["default_workflow_permissions"] == "read"
        assert state["can_approve_pull_request_reviews"] is False
        assert state["fork_pr_approval_policy"] == "all_external_contributors"

    def test_fetch_current_state_selected_fetches_sub_settings(self):
        client = make_mock_client()
        client.get_json.side_effect = [
            {"sha_pinning_required": True, "allowed_actions": "selected"},
            {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": False},
            {"github_owned_allowed": True, "verified_allowed": True, "patterns_allowed": ["myorg/*"]},
            {"approval_policy": "first_time_contributors"},
        ]
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        state = plugin.fetch_current_state()
        assert client.get_json.call_count == 4
        assert state["allowed_actions"] == "selected"
        assert state["github_owned_allowed"] is True
        assert state["verified_allowed"] is True
        assert state["patterns_allowed"] == ["myorg/*"]
        assert state["fork_pr_approval_policy"] == "first_time_contributors"

    def test_plan_audit_emits_skip_when_already_desired(self):
        client = make_mock_client()
        # current already matches safe defaults
        current_state = {
            "allowed_actions": "selected",
            "github_owned_allowed": True,
            "verified_allowed": True,
            "patterns_allowed": [],
            "sha_pinning_required": True,
            "default_workflow_permissions": "read",
            "can_approve_pull_request_reviews": False,
            "fork_pr_approval_policy": "all_external_contributors",
        }
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan(current_state=current_state)
        skips = [c for c in plan.changes if c.type == ChangeType.SKIP]
        assert any(c.key == "allowed_actions" for c in skips)
        assert any(c.key == "sha_pinning_required" for c in skips)
        assert any(c.key == "default_workflow_permissions" for c in skips)
        assert any(c.key == "can_approve_pull_request_reviews" for c in skips)
        assert any(c.key == "github_owned_allowed" for c in skips)
        assert any(c.key == "verified_allowed" for c in skips)
        assert any(c.key == "patterns_allowed" for c in skips)
        assert any(c.key == "fork_pr_approval_policy" for c in skips)

    def test_private_repo_skips_fork_pr_approval_in_fetch(self):
        client = make_mock_client()
        client.get_json.side_effect = [
            {"sha_pinning_required": True, "allowed_actions": "all"},
            {"default_workflow_permissions": "read", "can_approve_pull_request_reviews": False},
            # No third call — fork endpoint is skipped for private repos
        ]
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config(), is_public=False)
        state = plugin.fetch_current_state()
        assert client.get_json.call_count == 2
        assert state["fork_pr_approval_policy"] is None

    def test_private_repo_skips_fork_pr_approval_in_plan(self):
        client = make_mock_client()
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config(), is_public=False)
        plan = plugin.plan()
        fork_changes = [c for c in plan.changes if c.key == "fork_pr_approval_policy"]
        assert len(fork_changes) == 0  # not shown in create plan for private repos

    def test_private_repo_audit_skips_fork_pr_approval(self):
        client = make_mock_client()
        current_state = {
            "allowed_actions": "selected",
            "github_owned_allowed": True,
            "verified_allowed": True,
            "patterns_allowed": [],
            "sha_pinning_required": True,
            "default_workflow_permissions": "read",
            "can_approve_pull_request_reviews": False,
            "fork_pr_approval_policy": None,
        }
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config(), is_public=False)
        plan = plugin.plan(current_state=current_state)
        fork_skips = [c for c in plan.changes if c.key == "fork_pr_approval_policy"]
        assert len(fork_skips) == 1
        assert fork_skips[0].type == ChangeType.SKIP
        assert "private" in fork_skips[0].reason.lower()

    def test_plan_audit_emits_update_when_differs(self):
        client = make_mock_client()
        # current is GitHub defaults, desired is our safe defaults
        current_state = {
            "allowed_actions": "all",
            "sha_pinning_required": False,
            "default_workflow_permissions": "write",
            "can_approve_pull_request_reviews": True,
        }
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan(current_state=current_state)
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        aa = next((c for c in updates if c.key == "allowed_actions"), None)
        assert aa is not None
        assert aa.old == "all"
        assert aa.new == "selected"
        sha = next((c for c in updates if c.key == "sha_pinning_required"), None)
        assert sha is not None
        assert sha.old is False
        assert sha.new is True
        wp = next((c for c in updates if c.key == "default_workflow_permissions"), None)
        assert wp is not None
        assert wp.old == "write"
        assert wp.new == "read"


class TestBranchProtectionPluginAudit:
    def test_fetch_current_state_404_returns_defaults(self):
        client = make_mock_client()
        client.call_api.return_value = (404, "")
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True
        )
        state = plugin.fetch_current_state()
        # 404 = no protection set → permissive defaults
        assert state["allow_force_pushes"] is True
        assert state["allow_deletions"] is True
        assert state["require_pull_request"] is False

    def test_fetch_current_state_200_parses_response(self):
        import json as _json
        client = make_mock_client()
        api_response = {
            "enforce_admins": {"enabled": False},
            "allow_force_pushes": {"enabled": False},
            "allow_deletions": {"enabled": False},
            "required_pull_request_reviews": {
                "required_approving_review_count": 1,
                "dismiss_stale_reviews": True,
            },
            "required_conversation_resolution": {"enabled": True},
        }
        client.call_api.return_value = (200, _json.dumps(api_response))
        config = make_config({("branch_protection", "use_rulesets"): "false"})
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", config, is_public=True
        )
        state = plugin.fetch_current_state()
        assert state["require_pull_request"] is True
        assert state["required_approving_reviews"] == 1
        assert state["dismiss_stale_reviews"] is True
        assert state["allow_force_pushes"] is False
        assert state["allow_deletions"] is False
        assert state["require_conversation_resolution"] is True

    def test_plan_audit_emits_skip_when_already_protected(self):
        client = make_mock_client()
        # current already matches safe defaults
        current_state = {
            "require_pull_request": True,
            "required_approving_reviews": 1,
            "dismiss_stale_reviews": True,
            "require_conversation_resolution": True,
            "enforce_admins": False,
            "allow_force_pushes": False,
            "allow_deletions": False,
        }
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True
        )
        plan = plugin.plan(current_state=current_state)
        assert all(c.type == ChangeType.SKIP for c in plan.changes)

    def test_plan_audit_emits_update_for_diff(self):
        client = make_mock_client()
        # force pushes still allowed → should become UPDATE
        current_state = {
            "require_pull_request": True,
            "required_approving_reviews": 1,
            "dismiss_stale_reviews": True,
            "require_conversation_resolution": True,
            "enforce_admins": False,
            "allow_force_pushes": True,  # differs from desired (False)
            "allow_deletions": False,
        }
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True
        )
        plan = plugin.plan(current_state=current_state)
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        fp = next((c for c in updates if c.key == "allow_force_pushes"), None)
        assert fp is not None
        assert fp.old is True
        assert fp.new is False

    def test_plan_audit_private_free_still_skips(self):
        client = make_mock_client()
        current_state = dict(
            require_pull_request=False,
            required_approving_reviews=0,
            dismiss_stale_reviews=False,
            require_conversation_resolution=False,
            enforce_admins=False,
            allow_force_pushes=True,
            allow_deletions=True,
        )
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=False
        )
        plan = plugin.plan(current_state=current_state)
        assert all(c.type == ChangeType.SKIP for c in plan.changes)


class TestBranchProtectionRulesetAudit:
    """Rulesets-mode read path (default) and idempotent upsert."""

    def _ruleset_detail(self):
        return json.dumps({
            "id": 7,
            "name": "gh-safe-repo defaults",
            "target": "branch",
            "enforcement": "active",
            "rules": [
                {"type": "non_fast_forward"},
                {"type": "deletion"},
                {"type": "pull_request", "parameters": {
                    "required_approving_review_count": 1,
                    "dismiss_stale_reviews_on_push": True,
                    "required_review_thread_resolution": True,
                }},
            ],
            "bypass_actors": [
                {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"},
            ],
        })

    def test_fetch_current_state_reads_ruleset(self):
        client = make_mock_client()
        ruleset_list = json.dumps([
            {"id": 7, "name": "gh-safe-repo defaults", "target": "branch"},
        ])
        # 1) classic-present probe → 404 (none), 2) find ruleset list, 3) detail
        client.call_api.side_effect = [
            (404, ""),
            (200, ruleset_list),
            (200, self._ruleset_detail()),
        ]
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True, branches=["main"],
        )
        state = plugin.fetch_current_state()
        assert state["require_pull_request"] is True
        assert state["required_approving_reviews"] == 1
        assert state["dismiss_stale_reviews"] is True
        assert state["require_conversation_resolution"] is True
        assert state["allow_force_pushes"] is False
        assert state["allow_deletions"] is False
        assert state["enforce_admins"] is False  # admin bypass present

    def test_fetch_current_state_no_ruleset_returns_defaults(self):
        client = make_mock_client()
        # classic probe → 404; ruleset list → empty
        client.call_api.side_effect = [(404, ""), (200, "[]")]
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True, branches=["main"],
        )
        state = plugin.fetch_current_state()
        assert state["require_pull_request"] is False
        assert state["allow_force_pushes"] is True
        assert state["allow_deletions"] is True

    def test_fetch_current_state_enforce_admins_true_without_bypass(self):
        client = make_mock_client()
        ruleset_list = json.dumps([
            {"id": 7, "name": "gh-safe-repo defaults", "target": "branch"},
        ])
        detail = json.dumps({
            "id": 7, "name": "gh-safe-repo defaults", "target": "branch",
            "enforcement": "active",
            "rules": [{"type": "non_fast_forward"}],
            "bypass_actors": [],
        })
        client.call_api.side_effect = [(404, ""), (200, ruleset_list), (200, detail)]
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True, branches=["main"],
        )
        state = plugin.fetch_current_state()
        assert state["enforce_admins"] is True  # no bypass actor → admins enforced

    def test_plan_gates_migration_when_classic_present(self):
        client = make_mock_client()
        # classic probe returns 200 (classic protection exists)
        client.call_api.side_effect = [(200, "{}"), (200, "[]")]
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
            branches=["main"], migrate=False,
        )
        state = plugin.fetch_current_state()
        plan = plugin.plan(current_state=state)
        # Single blocking SKIP, no actionable changes
        assert len(plan.changes) == 1
        skip = plan.changes[0]
        assert skip.type == ChangeType.SKIP
        assert "migrate-branch-protection" in skip.reason

    def test_plan_proceeds_with_migrate_flag(self):
        client = make_mock_client()
        client.call_api.side_effect = [(200, "{}"), (200, "[]")]
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
            branches=["main"], migrate=True,
        )
        state = plugin.fetch_current_state()
        plan = plugin.plan(current_state=state)
        assert any(c.type != ChangeType.SKIP for c in plan.changes)

    def test_apply_migrate_deletes_classic_protection(self):
        client = make_mock_client()
        # fetch: classic probe → 200, ruleset list → empty
        # apply: find ruleset → empty (POST), then DELETE classic
        client.call_api.side_effect = [(200, "{}"), (200, "[]"), (200, "[]")]
        client.call_json.return_value = {}
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
            branches=["main"], migrate=True,
        )
        state = plugin.fetch_current_state()
        plan = plugin.plan(current_state=state)
        plugin.apply(plan)
        methods = [(c.args[0], c.args[1]) for c in client.call_json.call_args_list]
        assert ("POST", "/repos/alice/my-repo/rulesets") in methods
        assert any(m == "DELETE" and "branches/main/protection" in u for m, u in methods)


class TestSecurityPluginAudit:
    def _full_current_state(self, **overrides):
        """Build a current_state dict with all keys defaulting to True."""
        state = {
            "dependabot_alerts": True,
            "secret_scanning": True,
            "dependabot_security_updates": True,
            "private_vulnerability_reporting": True,
            "enable_dependency_graph": True,
            "enable_secret_scanning_push_protection": True,
        }
        state.update(overrides)
        return state

    def test_fetch_current_state_dependabot_enabled(self):
        client = make_mock_client()
        # call_api: vulnerability-alerts (204), automated-security-fixes (200),
        # private-vulnerability-reporting (204)
        client.call_api.side_effect = [(204, ""), (200, ""), (204, "")]
        client.get_repo_data.return_value = {
            "security_and_analysis": {
                "secret_scanning_push_protection": {"status": "enabled"},
            }
        }
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=True
        )
        state = plugin.fetch_current_state()
        assert state["dependabot_alerts"] is True
        assert state["secret_scanning"] is True
        assert state["dependabot_security_updates"] is True
        assert state["private_vulnerability_reporting"] is True

    def test_fetch_current_state_dependabot_disabled(self):
        client = make_mock_client()
        client.call_api.side_effect = [(404, ""), (404, ""), (404, "")]
        client.get_repo_data.return_value = {"security_and_analysis": {}}
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=True
        )
        state = plugin.fetch_current_state()
        assert state["dependabot_alerts"] is False

    def test_fetch_current_state_private_secret_scanning(self):
        client = make_mock_client()
        # vulnerability-alerts (204), automated-security-fixes (200),
        # private-vulnerability-reporting (404)
        client.call_api.side_effect = [(204, ""), (200, ""), (404, "")]
        client.get_repo_data.return_value = {
            "security_and_analysis": {
                "secret_scanning": {"status": "enabled"},
                "secret_scanning_push_protection": {"status": "enabled"},
            }
        }
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        state = plugin.fetch_current_state()
        assert state["dependabot_alerts"] is True
        assert state["secret_scanning"] is True
        assert state["enable_secret_scanning_push_protection"] is True
        assert state["private_vulnerability_reporting"] is False

    def test_plan_audit_emits_skip_when_already_enabled(self):
        client = make_mock_client()
        current_state = self._full_current_state()
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=True
        )
        plan = plugin.plan(current_state=current_state)
        # dependabot should be SKIP; secret_scanning is always SKIP for public
        skips = [c for c in plan.changes if c.type == ChangeType.SKIP]
        assert any(c.key == "dependabot_alerts" for c in skips)
        assert any(c.key == "secret_scanning" for c in skips)
        assert any(c.key == "dependabot_security_updates" for c in skips)

    def test_plan_audit_emits_update_when_dependabot_disabled(self):
        client = make_mock_client()
        current_state = self._full_current_state(dependabot_alerts=False)
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=True
        )
        plan = plugin.plan(current_state=current_state)
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        dep = next((c for c in updates if c.key == "dependabot_alerts"), None)
        assert dep is not None
        assert dep.old is False
        assert dep.new is True

    def test_plan_audit_private_paid_secret_scanning_update(self):
        client = make_mock_client()
        current_state = self._full_current_state(secret_scanning=False)
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        plan = plugin.plan(current_state=current_state)
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        ss = next((c for c in updates if c.key == "secret_scanning"), None)
        assert ss is not None
        assert ss.old is False
        assert ss.new is True

    def test_plan_audit_emits_update_for_push_protection(self):
        client = make_mock_client()
        current_state = self._full_current_state(
            enable_secret_scanning_push_protection=False
        )
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=True
        )
        plan = plugin.plan(current_state=current_state)
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        pp = next((c for c in updates if c.key == "enable_secret_scanning_push_protection"), None)
        assert pp is not None
        assert pp.old is False
        assert pp.new is True

    # ── Read strictness (#77) ────────────────────────────────────────────────

    def test_pvr_200_with_enabled_false_is_disabled(self):
        """GET private-vulnerability-reporting answers 200 {"enabled": false}
        when off; a bare 2xx check used to read that as enabled."""
        client = make_mock_client()
        client.call_api.side_effect = [
            (204, ""), (200, '{"enabled": true, "paused": false}'),
            (200, '{"enabled": false}'),
        ]
        client.get_repo_data.return_value = {"security_and_analysis": {}}
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        state = plugin.fetch_current_state()
        assert state["dependabot_security_updates"] is True
        assert state["private_vulnerability_reporting"] is False

    def test_non_strict_403_still_reads_as_disabled(self):
        """Planning behaviour is unchanged: an unreadable toggle is proposed."""
        client = make_mock_client()
        client.call_api.side_effect = [(403, ""), (500, ""), (None, "")]
        client.get_repo_data.side_effect = APIError("boom", status_code=502)
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        state = plugin.fetch_current_state()
        assert state["dependabot_alerts"] is False
        assert state["dependabot_security_updates"] is False
        assert state["private_vulnerability_reporting"] is False
        assert state["enable_secret_scanning_push_protection"] is False

    @pytest.mark.parametrize("status", [403, 500, None])
    def test_strict_ambiguous_status_raises(self, status):
        client = make_mock_client()
        client.call_api.side_effect = [(status, "")]
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        with pytest.raises(APIError):
            plugin.fetch_current_state(strict=True)

    def test_strict_404_is_a_definite_disabled(self):
        client = make_mock_client()
        client.call_api.side_effect = [(404, ""), (404, ""), (404, "")]
        client.get_repo_data.return_value = {"security_and_analysis": {}}
        plugin = SecurityPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        state = plugin.fetch_current_state(strict=True)
        assert state["dependabot_alerts"] is False

    def test_strict_repo_read_failure_raises(self):
        client = make_mock_client()
        client.call_api.side_effect = [(204, ""), (200, ""), (200, "")]
        client.get_repo_data.side_effect = APIError("boom", status_code=502)
        plugin = SecurityPlugin(
            client, "alice", "my-repo", make_config(), is_public=False, is_paid_plan=True
        )
        with pytest.raises(APIError):
            plugin.fetch_current_state(strict=True)


# ── TagProtectionPlugin ──────────────────────────────────────────────────────


class TestTagProtectionPlugin:
    def test_plan_private_free_repo_emits_skip(self):
        client = make_mock_client()
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(),
            is_public=False, is_paid_plan=False,
        )
        plan = plugin.plan()
        assert all(c.type == ChangeType.SKIP for c in plan.changes)
        assert any("paid" in (c.reason or "").lower() or "public" in (c.reason or "").lower()
                    for c in plan.changes)

    def test_plan_public_repo_emits_add_changes(self):
        client = make_mock_client()
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        assert len(adds) > 0
        assert any(c.key == "protected_tags" for c in adds)
        assert any(c.key == "prevent_tag_deletion" for c in adds)
        assert any(c.key == "prevent_tag_update" for c in adds)

    def test_plan_paid_private_repo_emits_add_changes(self):
        client = make_mock_client()
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(),
            is_public=False, is_paid_plan=True,
        )
        plan = plugin.plan()
        adds = [c for c in plan.changes if c.type == ChangeType.ADD]
        assert len(adds) > 0

    def test_apply_posts_tag_ruleset(self):
        client = make_mock_client()
        client.call_api.return_value = (200, "[]")  # no existing ruleset
        client.call_json.return_value = {}
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        plan = plugin.plan()
        plugin.apply(plan)
        assert client.call_json.called
        call = client.call_json.call_args
        assert call.args[0] == "POST"
        assert call.args[1].endswith("/rulesets")
        body = call.args[2]
        assert body["target"] == "tag"
        assert body["name"] == "gh-safe-repo tag defaults"

    def test_ruleset_body_includes_deletion_and_update_rules(self):
        client = make_mock_client()
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        desired = plugin._desired()
        body = plugin._build_tag_ruleset_body(desired)
        rule_types = [r["type"] for r in body["rules"]]
        assert "deletion" in rule_types
        assert "update" in rule_types

    def test_ruleset_body_tag_pattern_from_config(self):
        client = make_mock_client()
        config = make_config({("tag_protection", "protected_tags"): "v*, release-*"})
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", config, is_public=True,
        )
        desired = plugin._desired()
        body = plugin._build_tag_ruleset_body(desired)
        includes = body["conditions"]["ref_name"]["include"]
        assert "refs/tags/v*" in includes
        assert "refs/tags/release-*" in includes

    def test_ruleset_body_admin_bypass(self):
        client = make_mock_client()
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        desired = plugin._desired()
        body = plugin._build_tag_ruleset_body(desired)
        assert len(body["bypass_actors"]) == 1
        assert body["bypass_actors"][0]["actor_id"] == 5

    def test_apply_noop_when_no_actionable_changes(self):
        client = make_mock_client()
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(),
            is_public=False, is_paid_plan=False,
        )
        plan = plugin.plan()  # All SKIP
        plugin.apply(plan)
        assert not client.call_json.called

    def test_config_disable_deletion_protection(self):
        client = make_mock_client()
        config = make_config({("tag_protection", "prevent_tag_deletion"): "false"})
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", config, is_public=True,
        )
        desired = plugin._desired()
        body = plugin._build_tag_ruleset_body(desired)
        rule_types = [r["type"] for r in body["rules"]]
        assert "deletion" not in rule_types
        assert "update" in rule_types

    def test_category_is_tag_protection(self):
        client = make_mock_client()
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        plan = plugin.plan()
        assert all(c.category == ChangeCategory.TAG_PROTECTION for c in plan.changes)


class TestTagProtectionPluginAudit:
    def test_fetch_current_state_no_rulesets(self):
        client = make_mock_client()
        client.call_api.return_value = (200, "[]")
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        state = plugin.fetch_current_state()
        assert state["prevent_tag_deletion"] is False
        assert state["prevent_tag_update"] is False

    def test_fetch_current_state_404(self):
        client = make_mock_client()
        client.call_api.return_value = (404, "")
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        state = plugin.fetch_current_state()
        assert state["prevent_tag_deletion"] is False

    def test_fetch_current_state_with_existing_ruleset(self):
        client = make_mock_client()
        # First call: list rulesets
        list_response = json.dumps([
            {"id": 42, "name": "gh-safe-repo tag defaults", "target": "tag"},
        ])
        # Second call: ruleset detail
        detail_response = json.dumps({
            "id": 42,
            "name": "gh-safe-repo tag defaults",
            "target": "tag",
            "enforcement": "active",
            "rules": [{"type": "deletion"}, {"type": "update"}],
        })
        client.call_api.side_effect = [
            (200, list_response),
            (200, detail_response),
        ]
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        state = plugin.fetch_current_state()
        assert state["prevent_tag_deletion"] is True
        assert state["prevent_tag_update"] is True

    def test_plan_audit_emits_skip_when_already_protected(self):
        client = make_mock_client()
        current_state = {"prevent_tag_deletion": True, "prevent_tag_update": True}
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        plan = plugin.plan(current_state=current_state)
        skips = [c for c in plan.changes if c.type == ChangeType.SKIP]
        assert len(skips) == 2

    def test_plan_audit_emits_update_when_not_protected(self):
        client = make_mock_client()
        current_state = {"prevent_tag_deletion": False, "prevent_tag_update": False}
        plugin = TagProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True,
        )
        plan = plugin.plan(current_state=current_state)
        updates = [c for c in plan.changes if c.type == ChangeType.UPDATE]
        assert len(updates) == 2
        assert any(c.key == "prevent_tag_deletion" for c in updates)
        assert any(c.key == "prevent_tag_update" for c in updates)

    # ── Read strictness (#77) ────────────────────────────────────────────────

    def test_403_reads_as_unprotected_when_planning(self):
        client = make_mock_client()
        client.call_api.return_value = (403, "")
        plugin = TagProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        assert plugin.fetch_current_state()["prevent_tag_deletion"] is False

    def test_403_raises_when_strict(self):
        client = make_mock_client()
        client.call_api.return_value = (403, "")
        plugin = TagProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        with pytest.raises(APIError):
            plugin.fetch_current_state(strict=True)

    def test_detail_failure_raises_when_strict(self):
        client = make_mock_client()
        listing = json.dumps([{"id": 7, "name": "gh-safe-repo tag defaults", "target": "tag"}])
        client.call_api.side_effect = [(200, listing), (500, "")]
        plugin = TagProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        with pytest.raises(APIError):
            plugin.fetch_current_state(strict=True)

    def test_strict_404_is_definite(self):
        client = make_mock_client()
        client.call_api.return_value = (404, "")
        plugin = TagProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        assert plugin.fetch_current_state(strict=True)["prevent_tag_update"] is False


class TestBranchProtectionStrictReads:
    def _plugin(self, client):
        return BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(),
            is_public=True, branches=["main"],
        )

    def test_rulesets_403_planning_reads_as_unprotected(self):
        client = make_mock_client()
        client.call_api.side_effect = [(404, ""), (403, "")]  # classic probe, rulesets
        state = self._plugin(client).fetch_current_state()
        assert state["allow_deletions"] is True

    def test_rulesets_403_raises_when_strict(self):
        client = make_mock_client()
        client.call_api.side_effect = [(404, ""), (403, "")]
        plugin = self._plugin(client)
        with pytest.raises(APIError):
            plugin.fetch_current_state(strict=True)
        # Strictness does not leak into later non-strict calls (e.g. apply).
        assert plugin._strict is False

    def test_classic_probe_5xx_raises_when_strict(self):
        client = make_mock_client()
        client.call_api.side_effect = [(502, "")]
        with pytest.raises(APIError):
            self._plugin(client).fetch_current_state(strict=True)


class TestProtectionPresenceReads:
    """protected_branches() / protected_tags(): create's presence probes (#77)."""

    def _bp(self, client, **cfg):
        overrides = {("branch_protection", k): v for k, v in cfg.items()}
        return BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(overrides or None),
            is_public=True, branches=["main"],
        )

    def test_ruleset_include_list(self):
        client = make_mock_client()
        listing = json.dumps([{"id": 7, "name": "gh-safe-repo defaults", "target": "branch"}])
        detail = json.dumps({"enforcement": "active", "conditions": {"ref_name": {
            "include": ["refs/heads/main", "refs/heads/dev"], "exclude": []}}})
        client.call_api.side_effect = [(200, listing), (200, detail)]
        assert self._bp(client).protected_branches() == ["main", "dev"]

    def test_no_ruleset_is_empty(self):
        client = make_mock_client()
        client.call_api.side_effect = [(200, "[]")]
        assert self._bp(client).protected_branches() == []

    def test_ruleset_403_raises_and_resets_strict(self):
        client = make_mock_client()
        client.call_api.side_effect = [(403, "")]
        plugin = self._bp(client)
        with pytest.raises(APIError):
            plugin.protected_branches()
        assert plugin._strict is False

    def test_classic_mode(self):
        client = make_mock_client()
        client.call_api.side_effect = [(200, "{}")]
        assert self._bp(client, use_rulesets="false").protected_branches() == ["main"]
        client.call_api.side_effect = [(404, "")]
        assert self._bp(client, use_rulesets="false").protected_branches() == []
        client.call_api.side_effect = [(500, "")]
        with pytest.raises(APIError):
            self._bp(client, use_rulesets="false").protected_branches()

    def _tag(self, client):
        return TagProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)

    def test_tag_patterns(self):
        client = make_mock_client()
        listing = json.dumps([{"id": 9, "name": "gh-safe-repo tag defaults", "target": "tag"}])
        client.call_api.side_effect = [(200, listing)]
        client.get_json.return_value = {
            "enforcement": "active",
            "conditions": {"ref_name": {"include": ["refs/tags/*"]}},
        }
        assert self._tag(client).protected_tags() == ["*"]
        client.get_json.assert_called_with("/repos/alice/my-repo/rulesets/9")

    def test_tag_absent_and_unreadable(self):
        client = make_mock_client()
        client.call_api.side_effect = [(200, "[]")]
        assert self._tag(client).protected_tags() == []
        client.call_api.side_effect = [(403, "")]
        with pytest.raises(APIError):
            self._tag(client).protected_tags()


# ── API read shapes (#94) ────────────────────────────────────────────────────
# Each test pins a response shape observed against the live API (2026-10-22,
# see docs/LEARNINGS.md "API read shapes") where the status code alone would
# have read a setting as on.


class TestApiReadShapes:
    def _security(self, client, **kw):
        kw.setdefault("is_public", True)
        return SecurityPlugin(client, "alice", "my-repo", make_config(), **kw)

    def test_security_updates_200_enabled_false_is_off(self):
        client = make_mock_client()
        client.call_api.side_effect = [
            (204, ""), (200, '{"enabled": false, "paused": false}'), (200, '{"enabled": true}'),
        ]
        client.get_repo_data.return_value = {"security_and_analysis": {}}
        state = self._security(client).fetch_current_state()
        assert state["dependabot_security_updates"] is False

    def test_security_updates_paused_is_off(self):
        client = make_mock_client()
        client.call_api.side_effect = [
            (204, ""), (200, '{"enabled": true, "paused": true}'), (200, '{"enabled": true}'),
        ]
        client.get_repo_data.return_value = {"security_and_analysis": {}}
        state = self._security(client).fetch_current_state()
        assert state["dependabot_security_updates"] is False
        plan = self._security(client).plan(current_state=state)
        update = next(c for c in plan.changes if c.key == "dependabot_security_updates")
        assert update.type == ChangeType.UPDATE

    def test_public_secret_scanning_disabled_is_read_and_fixed(self):
        client = make_mock_client()
        client.call_api.side_effect = [(204, ""), (200, '{"enabled": true}'), (200, '{"enabled": true}')]
        client.get_repo_data.return_value = {"security_and_analysis": {
            "secret_scanning": {"status": "disabled"},
            "secret_scanning_push_protection": {"status": "disabled"},
        }}
        plugin = self._security(client)
        state = plugin.fetch_current_state()
        assert state["secret_scanning"] is False
        plan = plugin.plan(current_state=state)
        ss = next(c for c in plan.changes if c.key == "secret_scanning")
        assert ss.type == ChangeType.UPDATE
        client.call_json.return_value = {}
        plugin.apply(plan)
        patch = next(c for c in client.call_json.call_args_list if c.args[0] == "PATCH")
        assert patch.args[2]["security_and_analysis"]["secret_scanning"] == {"status": "enabled"}

    def test_public_secret_scanning_missing_key_assumes_github_default(self):
        client = make_mock_client()
        client.call_api.side_effect = [(204, ""), (200, '{"enabled": true}'), (200, '{"enabled": true}')]
        client.get_repo_data.return_value = {"security_and_analysis": None}
        state = self._security(client).fetch_current_state()
        assert state["secret_scanning"] is True
        plan = self._security(client).plan(current_state=state)
        ss = next(c for c in plan.changes if c.key == "secret_scanning")
        assert ss.type == ChangeType.SKIP

    def test_free_private_security_and_analysis_null(self):
        """Free+private: GET /repos has "security_and_analysis": null."""
        client = make_mock_client()
        client.call_api.side_effect = [
            (404, ""), (200, '{"enabled": false, "paused": false}'), (404, ""),
        ]
        client.get_repo_data.return_value = {"private": True, "security_and_analysis": None}
        state = self._security(client, is_public=False).fetch_current_state()
        assert not any(state.values())

    # ── Actions ──

    def _actions_state(self, *bodies, is_public=True):
        client = make_mock_client()
        client.get_json.side_effect = list(bodies)
        return ActionsPlugin(
            client, "alice", "my-repo", make_config(), is_public=is_public
        ).fetch_current_state(), client

    def test_actions_disabled_body(self):
        state, _ = self._actions_state(
            {"enabled": False},
            {"default_workflow_permissions": "write", "can_approve_pull_request_reviews": True},
            {"approval_policy": "first_time_contributors"},
        )
        assert state["enabled"] is False

    def test_actions_disabled_is_not_switched_back_on(self):
        state, client = self._actions_state(
            {"enabled": False},
            {"default_workflow_permissions": "write", "can_approve_pull_request_reviews": True},
            {"approval_policy": "first_time_contributors"},
        )
        plugin = ActionsPlugin(client, "alice", "my-repo", make_config())
        plan = plugin.plan(current_state=state)
        by_key = {c.key: c for c in plan.changes}
        for key in ("allowed_actions", "sha_pinning_required"):
            assert by_key[key].type == ChangeType.SKIP
            assert "disabled" in by_key[key].reason
        assert "patterns_allowed" not in by_key
        # Workflow permissions are still fixed.
        assert by_key["default_workflow_permissions"].type == ChangeType.UPDATE
        client.call_json.return_value = {}
        client.get_json.side_effect = None
        client.get_json.return_value = {"total_count": 0, "workflows": []}
        plugin.apply(plan)
        paths = [c.args[1] for c in client.call_json.call_args_list]
        assert not any(p.endswith("/actions/permissions") for p in paths)
        assert not any("selected-actions" in p for p in paths)

    def test_actions_null_fields_read_as_github_defaults(self):
        state, _ = self._actions_state(
            {"enabled": True, "allowed_actions": "selected", "sha_pinning_required": None},
            {"default_workflow_permissions": None, "can_approve_pull_request_reviews": None},
            {"github_owned_allowed": None, "verified_allowed": None, "patterns_allowed": None},
            {"approval_policy": "first_time_contributors"},
        )
        assert state["sha_pinning_required"] is False
        assert state["default_workflow_permissions"] == "write"
        assert state["can_approve_pull_request_reviews"] is True
        assert state["github_owned_allowed"] is True
        assert state["verified_allowed"] is False
        assert state["patterns_allowed"] == []

    # ── Rulesets ──

    @pytest.mark.parametrize("enforcement", ["disabled", "evaluate", None])
    def test_inactive_branch_ruleset_is_not_protection(self, enforcement):
        client = make_mock_client()
        listing = json.dumps([{"id": 7, "name": "gh-safe-repo defaults", "target": "branch"}])
        detail = {"id": 7, "rules": [{"type": "deletion"}, {"type": "non_fast_forward"}],
                  "conditions": {"ref_name": {"include": ["refs/heads/main"]}}}
        if enforcement:
            detail["enforcement"] = enforcement
        client.call_api.side_effect = [(404, ""), (200, listing), (200, json.dumps(detail))]
        plugin = BranchProtectionPlugin(
            client, "alice", "my-repo", make_config(), is_public=True, branches=["main"],
        )
        state = plugin.fetch_current_state()
        assert state["allow_deletions"] is True
        assert state["allow_force_pushes"] is True
        client.call_api.side_effect = [(200, listing), (200, json.dumps(detail))]
        assert plugin.protected_branches() == []

    @pytest.mark.parametrize("enforcement", ["disabled", "evaluate", None])
    def test_inactive_tag_ruleset_is_not_protection(self, enforcement):
        client = make_mock_client()
        listing = json.dumps([{"id": 9, "name": "gh-safe-repo tag defaults", "target": "tag"}])
        detail = {"id": 9, "rules": [{"type": "deletion"}, {"type": "update"}],
                  "conditions": {"ref_name": {"include": ["refs/tags/*"]}}}
        if enforcement:
            detail["enforcement"] = enforcement
        client.call_api.side_effect = [(200, listing), (200, json.dumps(detail))]
        plugin = TagProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        state = plugin.fetch_current_state()
        assert state == {"prevent_tag_deletion": False, "prevent_tag_update": False}
        client.call_api.side_effect = [(200, listing)]
        client.get_json.return_value = detail
        assert plugin.protected_tags() == []

    def test_fix_on_existing_tag_ruleset_puts_instead_of_posting(self):
        client = make_mock_client()
        listing = json.dumps([{"id": 9, "name": "gh-safe-repo tag defaults", "target": "tag"}])
        client.call_api.return_value = (200, listing)
        client.call_json.return_value = {}
        plugin = TagProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        current = {"prevent_tag_deletion": False, "prevent_tag_update": False}
        plugin.apply(plugin.plan(current_state=current))
        call = client.call_json.call_args
        assert call.args[0] == "PUT"
        assert call.args[1].endswith("/rulesets/9")
        assert call.args[2]["enforcement"] == "active"

    def test_rulesets_empty_list_vs_403(self):
        """Public repo, no rulesets: 200 []. Free+private: 403 "Upgrade to GitHub Pro"."""
        client = make_mock_client()
        client.call_api.side_effect = [(200, "[]")]
        plugin = TagProtectionPlugin(client, "alice", "my-repo", make_config(), is_public=True)
        assert plugin.fetch_current_state()["prevent_tag_deletion"] is False
        client.call_api.side_effect = [(403, '{"message": "Upgrade to GitHub Pro"}')]
        with pytest.raises(APIError):
            plugin.fetch_current_state(strict=True)


class TestReleasesPlugin:
    """Immutable releases (#127): GET 200 {enabled, enforced_by_owner}, read
    from `enabled` (live GitHub answers 200 for off too); 404 = off (the
    spec's answer, not an error); PUT enables; never DELETE."""

    PATH = "/repos/alice/my-repo/immutable-releases"

    def _plugin(self, overrides=None):
        client = make_mock_client()
        return ReleasesPlugin(client, "alice", "my-repo", make_config(overrides)), client

    # --- create mode ---

    def test_create_plan_adds_immutable(self):
        plugin, _ = self._plugin()
        (c,) = plugin.plan().changes
        assert c.type == ChangeType.ADD
        assert c.category == ChangeCategory.RELEASES
        assert (c.key, c.new) == ("immutable", True)

    def test_create_apply_puts_endpoint(self):
        plugin, client = self._plugin()
        plugin.apply(plugin.plan())
        client.call_json.assert_called_once_with("PUT", self.PATH)

    def test_config_false_plans_nothing_and_never_deletes(self):
        plugin, client = self._plugin(overrides={("releases", "immutable"): "false"})
        assert plugin.plan().changes == []
        assert plugin.plan(current_state={"immutable": True}).changes == []
        plugin.apply(plugin.plan(current_state={"immutable": False}))
        client.call_json.assert_not_called()

    def test_no_plan_based_skip(self):
        # The docs list the feature for every plan (fpt: '*'): a private repo
        # on the free plan is planned like any other, never SKIPped.
        plugin, _ = self._plugin()
        assert [c.type for c in plugin.plan().changes] == [ChangeType.ADD]

    # --- reads ---

    def test_fetch_200_enabled(self):
        plugin, client = self._plugin()
        client.call_api.return_value = (200, '{"enabled": true, "enforced_by_owner": false}')
        assert plugin.fetch_current_state() == {"immutable": True, "enforced_by_owner": False}
        client.call_api.assert_called_once_with("GET", self.PATH)

    @pytest.mark.parametrize("strict", [False, True])
    def test_fetch_200_enabled_false_is_off(self, strict):
        """The live "off" answer (2026-11-26, public and Free private repos):
        200 {"enabled": false}, not the spec's 404."""
        plugin, client = self._plugin()
        client.call_api.return_value = (200, '{"enabled":false,"enforced_by_owner":false}')
        assert plugin.fetch_current_state(strict=strict) == {
            "immutable": False, "enforced_by_owner": False,
        }
        (c,) = plugin.plan(current_state=plugin.fetch_current_state()).changes
        assert (c.type, c.old, c.new) == (ChangeType.UPDATE, False, True)

    def test_fetch_404_is_disabled_even_when_strict(self):
        plugin, client = self._plugin()
        client.call_api.return_value = (404, '{"message": "Not Found"}')
        expected = {"immutable": False, "enforced_by_owner": False}
        assert plugin.fetch_current_state() == expected
        assert plugin.fetch_current_state(strict=True) == expected

    def test_fetch_200_enabled_false_body_is_off(self):
        plugin, client = self._plugin()
        client.call_api.return_value = (200, '{"enabled": false, "enforced_by_owner": false}')
        assert plugin.fetch_current_state()["immutable"] is False

    def test_fetch_2xx_without_body_is_on(self):
        plugin, client = self._plugin()
        client.call_api.return_value = (200, "")
        assert plugin.fetch_current_state()["immutable"] is True

    def test_fetch_enforced_by_owner(self):
        plugin, client = self._plugin()
        client.call_api.return_value = (200, '{"enabled": true, "enforced_by_owner": true}')
        assert plugin.fetch_current_state()["enforced_by_owner"] is True

    @pytest.mark.parametrize("status", [403, 500, None])
    def test_fetch_ambiguous_is_off_when_planning(self, status):
        plugin, client = self._plugin()
        client.call_api.return_value = (status, "")
        assert plugin.fetch_current_state()["immutable"] is False

    @pytest.mark.parametrize("status", [403, 500, None])
    def test_fetch_ambiguous_raises_when_strict(self, status):
        plugin, client = self._plugin()
        client.call_api.return_value = (status, "")
        with pytest.raises(APIError):
            plugin.fetch_current_state(strict=True)

    # --- audit ---

    def test_audit_off_is_annotated_update(self):
        plugin, _ = self._plugin()
        (c,) = plugin.plan(current_state={"immutable": False, "enforced_by_owner": False}).changes
        assert c.type == ChangeType.UPDATE
        assert (c.old, c.new) == (False, True)
        assert c.tier == "security"
        assert c.github_default is False

    def test_audit_on_is_skip(self):
        plugin, client = self._plugin()
        plan = plugin.plan(current_state={"immutable": True, "enforced_by_owner": False})
        assert [c.type for c in plan.changes] == [ChangeType.SKIP]
        assert not plan.has_changes()
        plugin.apply(plan)
        client.call_json.assert_not_called()

    def test_audit_enforced_by_owner_is_skip_and_never_written(self):
        plugin, client = self._plugin()
        (c,) = plugin.plan(current_state={"immutable": True, "enforced_by_owner": True}).changes
        assert c.type == ChangeType.SKIP
        assert "organization" in c.reason
        plugin.apply(plugin.plan(current_state={"immutable": False, "enforced_by_owner": True}))
        client.call_json.assert_not_called()

    def test_merge_policy_keeps_off_as_update(self):
        # Off is GitHub's default, so nobody chose it: the three-way merge
        # leaves the row an UPDATE (not PRESERVE), not flagged weakened.
        from gh_safe_repo.commands.fix import apply_merge_policy
        plugin, _ = self._plugin()
        plan = apply_merge_policy(
            plugin.plan(current_state={"immutable": False, "enforced_by_owner": False}),
            make_config(),
        )
        (c,) = plan.changes
        assert c.type == ChangeType.UPDATE and not c.weakened

    def test_apply_then_reaudit_is_ok(self):
        # Plugin contract for verification: after a successful apply, the
        # strict re-audit has only SKIP rows, so the row verifies ok.
        from gh_safe_repo.verify import verify_plugins
        plugin, client = self._plugin()
        client.call_api.side_effect = [
            (404, ""),  # planning read: off
            (200, '{"enabled": true, "enforced_by_owner": false}'),  # re-read
        ]
        plan = plugin.plan(current_state=plugin.fetch_current_state())
        plugin.apply(plan)
        v = verify_plugins([(plugin, plan)], sleep=lambda _s: None)
        assert v.ok
        assert [(c.category, c.key, c.status) for c in v.checks] == [
            ("releases", "immutable", "ok"),
        ]

    def test_reaudit_still_off_is_mismatch(self):
        from gh_safe_repo.verify import verify_plugins
        plugin, client = self._plugin()
        client.call_api.return_value = (404, "")
        plan = plugin.plan(current_state=plugin.fetch_current_state())
        plugin.apply(plan)
        v = verify_plugins([(plugin, plan)], sleep=lambda _s: None, delays=())
        assert [(c.key, c.status) for c in v.checks] == [("immutable", "mismatch")]


class TestForkWorkflowsNotEnabled:
    """#186: a fresh fork's workflows are not enabled yet, the API still says
    `enabled: true`, and PUT actions/permissions enables them."""

    WF_LIST = [{"type": "file", "path": ".github/workflows/ci.yml"},
               {"type": "file", "path": ".github/workflows/notes.md"}]

    def _client(self, *, files=None, records=([],), perms=None):
        """Dispatching client: `records` are successive GET actions/workflows
        answers (lists of paths; the last repeats, an Exception is raised)."""
        client = make_mock_client()
        answers = list(records)
        files = self.WF_LIST if files is None else files

        def get_json(endpoint):
            if "/actions/workflows?" in endpoint:
                a = answers.pop(0) if len(answers) > 1 else answers[0]
                if isinstance(a, Exception):
                    raise a
                return {"total_count": len(a), "workflows": [{"path": p} for p in a]}
            if "/contents/.github/workflows" in endpoint:
                if isinstance(files, Exception):
                    raise files
                return files
            if endpoint.endswith("/actions/permissions"):
                return perms or {"enabled": True, "allowed_actions": "all",
                                 "sha_pinning_required": False}
            if endpoint.endswith("/actions/permissions/workflow"):
                return {"default_workflow_permissions": "write",
                        "can_approve_pull_request_reviews": True}
            if endpoint.endswith("/actions/permissions/fork-pr-contributor-approval"):
                return {"approval_policy": "first_time_contributors_new_to_github"}
            raise AssertionError(endpoint)

        client.get_json.side_effect = get_json
        client.call_json.return_value = {}
        return client

    def _plugin(self, client, is_fork=True):
        return ActionsPlugin(client, "alice", "fork", make_config(),
                             is_fork=is_fork, default_branch="main")

    def _gets(self, client, part):
        return [c for c in client.get_json.call_args_list if part in c.args[0]]

    def test_detected_on_fork_with_files_and_no_records(self):
        client = self._client()
        state = self._plugin(client).fetch_current_state()
        assert state["fork_workflows_not_enabled"] is True
        assert state["enabled"] is True
        # The contents read is on the default branch.
        assert self._gets(client, "/contents/.github/workflows?ref=main")

    def test_not_a_fork_makes_no_extra_reads(self):
        client = self._client()
        state = self._plugin(client, is_fork=False).fetch_current_state()
        assert state["fork_workflows_not_enabled"] is False
        assert not self._gets(client, "/contents/")
        assert not self._gets(client, "/actions/workflows")

    def test_fork_with_records_is_enabled(self):
        client = self._client(records=([".github/workflows/ci.yml"],))
        assert self._plugin(client).fetch_current_state()["fork_workflows_not_enabled"] is False

    @pytest.mark.parametrize("files", [[], APIError("nf", status_code=404),
                                       [{"type": "file", "path": ".github/workflows/x.md"}]])
    def test_fork_without_workflow_files_is_not_flagged(self, files):
        client = self._client(files=files)
        assert self._plugin(client).fetch_current_state()["fork_workflows_not_enabled"] is False
        assert not self._gets(client, "/actions/workflows")

    def test_unreadable_records_count_as_not_enabled_unless_strict(self):
        client = self._client(records=(APIError("boom", status_code=500),))
        plugin = self._plugin(client)
        assert plugin.fork_workflows_not_enabled() is True
        with pytest.raises(APIError):
            plugin.fork_workflows_not_enabled(strict=True)

    def test_unreadable_contents_count_as_not_enabled_unless_strict(self):
        client = self._client(files=APIError("boom", status_code=500))
        plugin = self._plugin(client)
        assert plugin.fork_workflows_not_enabled() is True
        with pytest.raises(APIError):
            plugin.fork_workflows_not_enabled(strict=True)

    def test_plan_skips_every_actions_row_with_marker_and_writes_nothing(self):
        client = self._client()
        plugin = self._plugin(client)
        plan = plugin.plan(current_state=plugin.fetch_current_state())
        assert {c.key for c in plan.changes} == {
            "allowed_actions", "github_owned_allowed", "verified_allowed",
            "patterns_allowed", "sha_pinning_required",
            "default_workflow_permissions", "can_approve_pull_request_reviews",
            "fork_pr_approval_policy",
        }
        for c in plan.changes:
            assert c.type == ChangeType.SKIP
            assert c.reason.startswith("fork_workflows_not_enabled: ")
            assert "not enabled yet" in c.reason
        assert plan.actionable_changes == []
        plugin.apply(plan)
        client.call_json.assert_not_called()

    def test_local_only_policy_has_no_sub_setting_rows(self):
        client = self._client()
        config = make_config({("actions", "allowed_actions"): "local_only"})
        plugin = ActionsPlugin(client, "alice", "fork", config,
                               is_fork=True, default_branch="main")
        plan = plugin.plan(current_state=plugin.fetch_current_state())
        assert "patterns_allowed" not in {c.key for c in plan.changes}
        assert all(c.type == ChangeType.SKIP for c in plan.changes)

    def test_actions_turned_off_keeps_the_disabled_reason(self):
        """`enabled: false` (turned off in settings) is a different state."""
        client = self._client(perms={"enabled": False})
        plugin = self._plugin(client)
        plan = plugin.plan(current_state=plugin.fetch_current_state())
        by_key = {c.key: c for c in plan.changes}
        assert "disabled" in by_key["allowed_actions"].reason

    # ── post-apply guard (every repo) ──

    def test_guard_names_workflows_that_gained_a_record(self):
        client = self._client(records=([".github/workflows/a.yml"],
                                       [".github/workflows/a.yml", ".github/workflows/ci.yml"]))
        plugin = self._plugin(client, is_fork=False)
        plugin.apply(plugin.plan())
        assert plugin.activated_workflows == [".github/workflows/ci.yml"]
        # One read before the writes, one after.
        assert len(self._gets(client, "/actions/workflows?")) == 2

    def test_guard_quiet_when_count_unchanged(self):
        client = self._client(records=([".github/workflows/ci.yml"],))
        plugin = self._plugin(client, is_fork=False)
        plugin.apply(plugin.plan())
        assert plugin.activated_workflows == []

    def test_guard_skipped_when_first_read_fails(self):
        client = self._client(records=(APIError("x", status_code=500), [".github/workflows/ci.yml"]))
        plugin = self._plugin(client, is_fork=False)
        plugin.apply(plugin.plan())
        assert plugin.activated_workflows == []
        assert len(self._gets(client, "/actions/workflows?")) == 1

    def test_guard_runs_even_when_a_write_fails(self):
        client = self._client(records=([], [".github/workflows/ci.yml"]))
        client.call_json.side_effect = APIError("422", status_code=422)
        plugin = self._plugin(client, is_fork=False)
        with pytest.raises(APIError):
            plugin.apply(plugin.plan())
        assert plugin.activated_workflows == [".github/workflows/ci.yml"]

    def test_no_writes_no_guard_reads(self):
        client = self._client()
        plugin = self._plugin(client)
        plugin.apply(plugin.plan(current_state=plugin.fetch_current_state()))
        assert len(self._gets(client, "/actions/workflows?")) == 1  # detection only
