"""
Actions plugin: GitHub Actions permissions and workflow permissions.

Four API calls:
  PUT actions/permissions           — enabled, allowed_actions, sha_pinning_required
  PUT actions/permissions/selected-actions — github_owned_allowed, verified_allowed, patterns_allowed
  PUT actions/permissions/workflow   — default_workflow_permissions, can_approve_pull_request_reviews
  PUT actions/permissions/fork-pr-contributor-approval — approval_policy
"""

from ..diff import Change, ChangeCategory, ChangeType, Plan
from ..config_manager import split_patterns
from ..errors import APIError
from ..settings import github_defaults
from .base import BasePlugin

# GitHub defaults for Actions on a new repo
GITHUB_DEFAULTS = github_defaults("actions")

VALID_ALLOWED_ACTIONS = {"all", "local_only", "selected"}
VALID_FORK_PR_POLICIES = {
    "first_time_contributors_new_to_github",
    "first_time_contributors",
    "all_external_contributors",
}


def _parse_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).lower() in ("true", "1", "yes")


def _field(body, key, kind):
    """``body[key]`` if it is a ``kind``, else GitHub's default for ``key``."""
    value = (body or {}).get(key)
    return value if isinstance(value, kind) else GITHUB_DEFAULTS[key]


def _parse_patterns(value):
    """Parse a comma-separated patterns string into a sorted list."""
    if isinstance(value, list):
        return sorted(p.strip() for p in value if p.strip())
    if not value or not str(value).strip():
        return []
    return sorted(p.strip() for p in str(value).split(",") if p.strip())


DISABLED_REASON = "GitHub Actions is disabled for this repository"

# Settings that only exist while Actions is enabled.
POLICY_SETTINGS = (
    "allowed_actions",
    "github_owned_allowed",
    "verified_allowed",
    "patterns_allowed",
    "sha_pinning_required",
)


class ActionsPlugin(BasePlugin):
    section = "actions"
    github_defaults = GITHUB_DEFAULTS

    def __init__(self, client, owner, repo, config, is_public=True):
        super().__init__(client, owner, repo, config)
        self.is_public = is_public

    def fetch_current_state(self, strict: bool = False) -> dict:
        perms_path = self.client.repo_path(self.owner, self.repo, "actions/permissions")
        perms = self.client.get_json(perms_path)
        workflow_path = self.client.repo_path(self.owner, self.repo, "actions/permissions/workflow")
        workflow = self.client.get_json(workflow_path)

        # A null or missing field reads as GitHub's default. With Actions
        # disabled the body is just {"enabled": false} (#94).
        state = {
            "enabled": _field(perms, "enabled", bool),
            "allowed_actions": _field(perms, "allowed_actions", str),
            "sha_pinning_required": _field(perms, "sha_pinning_required", bool),
            "default_workflow_permissions": _field(workflow, "default_workflow_permissions", str),
            "can_approve_pull_request_reviews": _field(
                workflow, "can_approve_pull_request_reviews", bool
            ),
        }

        # Fetch selected-actions details when allowed_actions is "selected"
        if state["allowed_actions"] == "selected":
            selected_path = self.client.repo_path(
                self.owner, self.repo, "actions/permissions/selected-actions"
            )
            selected = self.client.get_json(selected_path)
            state["github_owned_allowed"] = _field(selected, "github_owned_allowed", bool)
            state["verified_allowed"] = _field(selected, "verified_allowed", bool)
            state["patterns_allowed"] = _parse_patterns(selected.get("patterns_allowed") or [])

        # Fetch fork PR contributor approval policy
        # This endpoint returns 422 on private repos ("not allowed for private repositories")
        if self.is_public:
            fork_path = self.client.repo_path(
                self.owner, self.repo, "actions/permissions/fork-pr-contributor-approval"
            )
            try:
                fork_data = self.client.get_json(fork_path)
                state["fork_pr_approval_policy"] = fork_data.get(
                    "approval_policy",
                    GITHUB_DEFAULTS["fork_pr_approval_policy"],
                )
            except APIError:
                if strict:
                    raise
                state["fork_pr_approval_policy"] = None
        else:
            state["fork_pr_approval_policy"] = None

        return state

    def plan(self, current_state=None) -> Plan:
        plan = Plan()
        settings = self.config.actions_settings()
        baseline = current_state if current_state is not None else GITHUB_DEFAULTS
        is_audit = current_state is not None

        # --- enabled ---
        desired_enabled = _parse_bool(settings.get("enabled", GITHUB_DEFAULTS["enabled"]))
        current_enabled = baseline.get("enabled") is not False
        self._compare(plan, "enabled", current_enabled, desired_enabled, is_audit)

        # With Actions disabled no policy applies. PUT actions/permissions with
        # a policy needs "enabled", and selected-actions answers 409 (#94).
        if not desired_enabled:
            for key in ("allowed_actions", "sha_pinning_required"):
                plan.add(
                    Change(
                        type=ChangeType.SKIP,
                        category=ChangeCategory.ACTIONS,
                        key=key,
                        reason=DISABLED_REASON,
                    )
                )
            self._plan_workflow_and_fork(plan, settings, baseline, is_audit)
            return plan

        # A disabled repo's policy cannot be read, so when enabling it every
        # configured value is written, as for a new repo. apply_merge_policy
        # skips these rows if it keeps the repo disabled.
        if current_enabled:
            self._plan_policy(plan, settings, baseline, is_audit)
        else:
            self._plan_policy(plan, settings, {**GITHUB_DEFAULTS, **settings}, False)

        self._plan_workflow_and_fork(plan, settings, baseline, is_audit)
        return plan

    def _plan_policy(self, plan, settings, baseline, is_audit):
        """Plan which actions may run."""
        # --- allowed_actions ---
        desired_allowed = settings.get("allowed_actions", GITHUB_DEFAULTS["allowed_actions"])
        current_allowed = baseline.get("allowed_actions", GITHUB_DEFAULTS["allowed_actions"])

        self._compare(plan, "allowed_actions", current_allowed, desired_allowed, is_audit)

        # --- selected-actions sub-settings (only when desired is "selected") ---
        if desired_allowed == "selected":
            self._plan_selected_actions(plan, settings, baseline, is_audit)

        # --- sha_pinning_required ---
        desired_sha_pinning = _parse_bool(
            settings.get(
                "sha_pinning_required",
                GITHUB_DEFAULTS["sha_pinning_required"],
            )
        )
        current_sha_pinning = baseline.get(
            "sha_pinning_required",
            GITHUB_DEFAULTS["sha_pinning_required"],
        )
        if isinstance(current_sha_pinning, str):
            current_sha_pinning = _parse_bool(current_sha_pinning)

        self._compare(
            plan, "sha_pinning_required", current_sha_pinning, desired_sha_pinning, is_audit
        )

    def _compare(self, plan, key, current, desired, is_audit):
        """Plan one setting against ``current``.

        With no repo state (creating), ``current`` is only the recorded GitHub
        default, which may not be what the new repo gets (#211), so a value
        equal to it is still written, as an ADD.
        """
        row = {"category": ChangeCategory.ACTIONS, "key": key}
        if desired != current:
            change = Change(type=ChangeType.UPDATE, old=current, new=desired, **row)
        elif is_audit:
            change = Change(type=ChangeType.SKIP, reason="Already at desired value", **row)
        else:
            change = Change(type=ChangeType.ADD, new=desired, **row)
        plan.add(self.annotate(change))

    def _plan_workflow_and_fork(self, plan, settings, baseline, is_audit):
        """Plan workflow permissions and the fork-PR approval policy."""
        # --- default_workflow_permissions ---
        desired_workflow_perms = settings.get(
            "default_workflow_permissions",
            GITHUB_DEFAULTS["default_workflow_permissions"],
        )
        current_workflow_perms = baseline.get(
            "default_workflow_permissions",
            GITHUB_DEFAULTS["default_workflow_permissions"],
        )

        self._compare(
            plan,
            "default_workflow_permissions",
            current_workflow_perms,
            desired_workflow_perms,
            is_audit,
        )

        # --- can_approve_pull_request_reviews ---
        desired_can_approve = _parse_bool(
            settings.get(
                "can_approve_pull_request_reviews",
                GITHUB_DEFAULTS["can_approve_pull_request_reviews"],
            )
        )
        current_can_approve = baseline.get(
            "can_approve_pull_request_reviews",
            GITHUB_DEFAULTS["can_approve_pull_request_reviews"],
        )
        if isinstance(current_can_approve, str):
            current_can_approve = _parse_bool(current_can_approve)

        self._compare(
            plan,
            "can_approve_pull_request_reviews",
            current_can_approve,
            desired_can_approve,
            is_audit,
        )

        # --- fork_pr_approval_policy ---
        # Not available for private repos (API returns 422)
        current_fork_policy = baseline.get("fork_pr_approval_policy")
        if not self.is_public or current_fork_policy is None:
            if is_audit:
                plan.add(
                    self.annotate(
                        Change(
                            type=ChangeType.SKIP,
                            category=ChangeCategory.ACTIONS,
                            key="fork_pr_approval_policy",
                            reason="Not available for private repositories",
                        )
                    )
                )
        else:
            desired_fork_policy = settings.get(
                "fork_pr_approval_policy",
                GITHUB_DEFAULTS["fork_pr_approval_policy"],
            )
            self._compare(
                plan, "fork_pr_approval_policy", current_fork_policy, desired_fork_policy, is_audit
            )

    def _plan_selected_actions(self, plan, settings, baseline, is_audit):
        """Add plan entries for selected-actions sub-settings."""
        # github_owned_allowed
        desired_gh_owned = _parse_bool(
            settings.get(
                "github_owned_allowed",
                GITHUB_DEFAULTS["github_owned_allowed"],
            )
        )
        current_gh_owned = baseline.get(
            "github_owned_allowed",
            GITHUB_DEFAULTS["github_owned_allowed"],
        )
        if isinstance(current_gh_owned, str):
            current_gh_owned = _parse_bool(current_gh_owned)

        self._compare(plan, "github_owned_allowed", current_gh_owned, desired_gh_owned, is_audit)

        # verified_allowed
        desired_verified = _parse_bool(
            settings.get(
                "verified_allowed",
                GITHUB_DEFAULTS["verified_allowed"],
            )
        )
        current_verified = baseline.get(
            "verified_allowed",
            GITHUB_DEFAULTS["verified_allowed"],
        )
        if isinstance(current_verified, str):
            current_verified = _parse_bool(current_verified)

        self._compare(plan, "verified_allowed", current_verified, desired_verified, is_audit)

        # patterns_allowed
        desired_patterns = _parse_patterns(
            settings.get("patterns_allowed", GITHUB_DEFAULTS["patterns_allowed"])
        )
        current_patterns = _parse_patterns(
            baseline.get("patterns_allowed", GITHUB_DEFAULTS["patterns_allowed"])
        )

        self._compare(plan, "patterns_allowed", current_patterns, desired_patterns, is_audit)

    def apply(self, plan: Plan) -> None:
        perms_body = {}
        workflow_body = {}
        selected_body = {}
        fork_policy = None
        enabling = False
        for change in plan.actionable_changes:
            if change.category != ChangeCategory.ACTIONS:
                continue
            if change.key == "enabled":
                perms_body["enabled"] = change.new
                enabling = change.type == ChangeType.UPDATE and change.new is True
            elif change.key == "allowed_actions":
                perms_body["allowed_actions"] = change.new
            elif change.key == "sha_pinning_required":
                perms_body["sha_pinning_required"] = change.new
            elif change.key == "default_workflow_permissions":
                workflow_body["default_workflow_permissions"] = change.new
            elif change.key == "can_approve_pull_request_reviews":
                workflow_body["can_approve_pull_request_reviews"] = change.new
            elif change.key == "github_owned_allowed":
                selected_body["github_owned_allowed"] = change.new
            elif change.key == "verified_allowed":
                selected_body["verified_allowed"] = change.new
            elif change.key == "patterns_allowed":
                selected_body["patterns_allowed"] = change.new
            elif change.key == "fork_pr_approval_policy":
                fork_policy = change.new

        disabling = perms_body.get("enabled") is False
        if perms_body and not disabling:
            self._put_permissions(perms_body)

        if selected_body:
            path = self.client.repo_path(
                self.owner, self.repo, "actions/permissions/selected-actions"
            )
            if enabling and "patterns_allowed" in selected_body:
                # The repo's "!" block patterns could not be read while Actions
                # was disabled; keep them (#212).
                stored = self.client.get_json(path).get("patterns_allowed") or []
                _, blocks = split_patterns(stored)
                selected_body["patterns_allowed"] = sorted(
                    set(selected_body["patterns_allowed"]) | blocks
                )
            self.client.call_json("PUT", path, selected_body)

        if workflow_body:
            path = self.client.repo_path(self.owner, self.repo, "actions/permissions/workflow")
            self.client.call_json("PUT", path, workflow_body)

        if fork_policy is not None:
            path = self.client.repo_path(
                self.owner, self.repo, "actions/permissions/fork-pr-contributor-approval"
            )
            self.client.call_json("PUT", path, {"approval_policy": fork_policy})

        if disabling:
            self._put_permissions(perms_body)

    def _put_permissions(self, body):
        # "enabled" is required in the body for this endpoint
        body.setdefault("enabled", True)
        path = self.client.repo_path(self.owner, self.repo, "actions/permissions")
        self.client.call_json("PUT", path, body)
