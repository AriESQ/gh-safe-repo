"""
Actions plugin: GitHub Actions permissions and workflow permissions.

Four API calls:
  PUT actions/permissions           — enabled, allowed_actions, sha_pinning_required
  PUT actions/permissions/selected-actions — github_owned_allowed, verified_allowed, patterns_allowed
  PUT actions/permissions/workflow   — default_workflow_permissions, can_approve_pull_request_reviews
  PUT actions/permissions/fork-pr-contributor-approval — approval_policy

Forks whose workflows are not enabled yet (#186): on a fresh fork GitHub does
not run upstream's workflows until someone presses "I understand my
workflows, go ahead and enable them" on the Actions tab. The API does not
report this (`GET actions/permissions` says `enabled: true`, unlike Actions
turned off in settings, which reads `enabled: false`), and
`PUT actions/permissions` enables the workflows. Detected as: `fork: true`,
workflow files on the default branch, and zero records in
`GET actions/workflows`. The Actions rows are then SKIPped with a reason
starting `fork_workflows_not_enabled:`.

Every apply also counts workflow records before and after its writes; a
rise is recorded in `activated_workflows` for the command to warn about.
"""

from ..diff import Change, ChangeCategory, ChangeType, Plan, PlanWarning
from ..errors import APIError
from .base import BasePlugin

# GitHub defaults for Actions on a new repo
GITHUB_DEFAULTS = {
    "enabled": True,
    "allowed_actions": "all",
    "sha_pinning_required": False,
    "default_workflow_permissions": "write",
    "can_approve_pull_request_reviews": True,
    # selected-actions sub-settings (only relevant when allowed_actions == "selected")
    "github_owned_allowed": True,
    "verified_allowed": False,
    "patterns_allowed": "",
    # fork PR contributor approval
    "fork_pr_approval_policy": "first_time_contributors_new_to_github",
}

VALID_ALLOWED_ACTIONS = {"all", "local_only", "selected"}
VALID_FORK_PR_POLICIES = {
    "first_time_contributors_new_to_github",
    "first_time_contributors",
    "all_external_contributors",
}


# Stable marker at the start of the SKIP reason for a fork whose workflows
# are not enabled yet (#186); agents match on it in --json. Kept as a reason
# prefix so the JSON schema is unchanged.
FORK_WORKFLOWS_NOT_ENABLED = "fork_workflows_not_enabled"
FORK_WORKFLOWS_NOT_ENABLED_REASON = (
    f"{FORK_WORKFLOWS_NOT_ENABLED}: Workflows on this fork are not enabled "
    "yet; changing the Actions policy would enable them"
)
WORKFLOW_DIR = ".github/workflows"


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


class ActionsPlugin(BasePlugin):
    section = "actions"
    github_defaults = GITHUB_DEFAULTS

    def __init__(self, client, owner, repo, config, is_public=True,
                 is_fork=False, default_branch=None):
        super().__init__(client, owner, repo, config)
        self.is_public = is_public
        # Only `fix`/`audit` pass these (from the cached GET /repos); a repo
        # the tool creates is never a fork.
        self.is_fork = is_fork
        self.default_branch = default_branch
        # Set by apply(): workflow paths that gained a record during the
        # Actions writes (#186 post-apply guard). Empty when none did.
        self.activated_workflows = []

    # ── forks whose workflows are not enabled yet (#186) ──────────────

    def _workflow_records(self):
        """``(total_count, [path, ...])`` from GET actions/workflows, or None.

        None means unreadable. The paths come from the first 100 records only;
        ``total_count`` is the whole count.
        """
        path = self.client.repo_path(self.owner, self.repo, "actions/workflows")
        try:
            data = self.client.get_json(f"{path}?per_page=100")
        except APIError:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("total_count"), int):
            return None
        paths = []
        for w in data.get("workflows") or []:
            name = (w.get("path") or w.get("name")) if isinstance(w, dict) else None
            if isinstance(name, str):
                paths.append(name)
        return data["total_count"], paths

    def _workflow_files(self):
        """Workflow files on the default branch (``.yml``/``.yaml``)."""
        # Local import: actions_usage imports this module.
        from ..actions_usage import ApiSource
        source = ApiSource(self.client, self.owner, self.repo, self.default_branch)
        return [p for p in source.list_dir(WORKFLOW_DIR) if p.endswith((".yml", ".yaml"))]

    def fork_workflows_not_enabled(self, strict: bool = False) -> bool:
        """True when this is a fork whose workflows GitHub has not enabled yet.

        Signature: a fork, workflow files on the default branch, and no
        workflow records (enabled workflows each get one). A read that fails
        counts as not enabled: a wrong "not enabled" only skips a policy
        change, a wrong "enabled" arms upstream's workflows. ``strict``
        raises instead.
        """
        if not self.is_fork:
            return False
        try:
            files = self._workflow_files()
        except APIError:
            if strict:
                raise
            return True
        if not files:
            return False
        records = self._workflow_records()
        if records is None:
            if strict:
                raise APIError("GET actions/workflows could not be read")
            return True
        return records[0] == 0

    def fetch_current_state(self, strict: bool = False) -> dict:
        perms_path = self.client.repo_path(self.owner, self.repo, "actions/permissions")
        perms = self.client.get_json(perms_path)
        workflow_path = self.client.repo_path(
            self.owner, self.repo, "actions/permissions/workflow"
        )
        workflow = self.client.get_json(workflow_path)

        # A null or missing field reads as GitHub's default. With Actions
        # disabled the body is just {"enabled": false} (#94).
        state = {
            "enabled": _field(perms, "enabled", bool),
            "allowed_actions": _field(perms, "allowed_actions", str),
            "sha_pinning_required": _field(perms, "sha_pinning_required", bool),
            "default_workflow_permissions": _field(
                workflow, "default_workflow_permissions", str
            ),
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
            state["patterns_allowed"] = _parse_patterns(
                selected.get("patterns_allowed") or []
            )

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

        state["fork_workflows_not_enabled"] = self.fork_workflows_not_enabled(strict=strict)
        return state

    def plan(self, current_state=None) -> Plan:
        plan = Plan()
        settings = self.config.actions_settings()
        baseline = current_state if current_state is not None else GITHUB_DEFAULTS
        is_audit = current_state is not None

        # With Actions disabled no workflow runs, which is stricter than any
        # policy. PUT actions/permissions requires "enabled", so changing the
        # policy would switch Actions back on: leave it alone (#94).
        if is_audit and baseline.get("enabled") is False:
            for key in ("allowed_actions", "sha_pinning_required"):
                plan.add(Change(
                    type=ChangeType.SKIP,
                    category=ChangeCategory.ACTIONS,
                    key=key,
                    reason="GitHub Actions is disabled for this repository",
                ))
            self._plan_workflow_and_fork(plan, settings, baseline, is_audit)
            return plan

        # --- allowed_actions ---
        desired_allowed = settings.get(
            "allowed_actions", GITHUB_DEFAULTS["allowed_actions"]
        )

        # A fork whose workflows are not enabled yet runs none of them, which
        # is stricter than any policy, and PUT actions/permissions enables
        # them (#186). Every Actions row is skipped: the other three PUTs are
        # not yet shown to leave the workflows off. Seam for an opt-in: plan
        # normally (plus a visible `enabled  not enabled → enabled` row) when
        # the user asked for it.
        if is_audit and self._fork_not_enabled_blocks_writes(baseline):
            keys = ["allowed_actions"]
            if desired_allowed == "selected":
                keys += ["github_owned_allowed", "verified_allowed", "patterns_allowed"]
            keys += [
                "sha_pinning_required",
                "default_workflow_permissions",
                "can_approve_pull_request_reviews",
                "fork_pr_approval_policy",
            ]
            for key in keys:
                plan.add(Change(
                    type=ChangeType.SKIP,
                    category=ChangeCategory.ACTIONS,
                    key=key,
                    reason=FORK_WORKFLOWS_NOT_ENABLED_REASON,
                ))
            return plan
        current_allowed = baseline.get(
            "allowed_actions", GITHUB_DEFAULTS["allowed_actions"]
        )

        if desired_allowed != current_allowed:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.UPDATE,
                    category=ChangeCategory.ACTIONS,
                    key="allowed_actions",
                    old=current_allowed,
                    new=desired_allowed,
                )
            ))
        elif is_audit:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.SKIP,
                    category=ChangeCategory.ACTIONS,
                    key="allowed_actions",
                    reason="Already at desired value",
                )
            ))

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

        if desired_sha_pinning != current_sha_pinning:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.UPDATE,
                    category=ChangeCategory.ACTIONS,
                    key="sha_pinning_required",
                    old=current_sha_pinning,
                    new=desired_sha_pinning,
                )
            ))
        elif is_audit:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.SKIP,
                    category=ChangeCategory.ACTIONS,
                    key="sha_pinning_required",
                    reason="Already at desired value",
                )
            ))

        self._plan_workflow_and_fork(plan, settings, baseline, is_audit)
        return plan

    def _fork_not_enabled_blocks_writes(self, baseline) -> bool:
        """Whether a fork with workflows not enabled yet blocks every Actions write.

        Always true for such a fork today; an opt-in to enable its workflows
        (a flag or a declared config value, undecided) would return False here.
        """
        return bool(baseline.get("fork_workflows_not_enabled"))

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

        if desired_workflow_perms != current_workflow_perms:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.UPDATE,
                    category=ChangeCategory.ACTIONS,
                    key="default_workflow_permissions",
                    old=current_workflow_perms,
                    new=desired_workflow_perms,
                )
            ))
        elif is_audit:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.SKIP,
                    category=ChangeCategory.ACTIONS,
                    key="default_workflow_permissions",
                    reason="Already at desired value",
                )
            ))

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

        if desired_can_approve != current_can_approve:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.UPDATE,
                    category=ChangeCategory.ACTIONS,
                    key="can_approve_pull_request_reviews",
                    old=current_can_approve,
                    new=desired_can_approve,
                )
            ))
        elif is_audit:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.SKIP,
                    category=ChangeCategory.ACTIONS,
                    key="can_approve_pull_request_reviews",
                    reason="Already at desired value",
                )
            ))

        # --- fork_pr_approval_policy ---
        # Not available for private repos (API returns 422)
        current_fork_policy = baseline.get("fork_pr_approval_policy")
        if not self.is_public or current_fork_policy is None:
            if is_audit:
                plan.add(self.annotate(
                    Change(
                        type=ChangeType.SKIP,
                        category=ChangeCategory.ACTIONS,
                        key="fork_pr_approval_policy",
                        reason="Not available for private repositories",
                    )
                ))
        else:
            desired_fork_policy = settings.get(
                "fork_pr_approval_policy",
                GITHUB_DEFAULTS["fork_pr_approval_policy"],
            )
            if desired_fork_policy != current_fork_policy:
                plan.add(self.annotate(
                    Change(
                        type=ChangeType.UPDATE,
                        category=ChangeCategory.ACTIONS,
                        key="fork_pr_approval_policy",
                        old=current_fork_policy,
                        new=desired_fork_policy,
                    )
                ))
            elif is_audit:
                plan.add(self.annotate(
                    Change(
                        type=ChangeType.SKIP,
                        category=ChangeCategory.ACTIONS,
                        key="fork_pr_approval_policy",
                        reason="Already at desired value",
                    )
                ))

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

        if desired_gh_owned != current_gh_owned:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.UPDATE,
                    category=ChangeCategory.ACTIONS,
                    key="github_owned_allowed",
                    old=current_gh_owned,
                    new=desired_gh_owned,
                )
            ))
        elif is_audit:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.SKIP,
                    category=ChangeCategory.ACTIONS,
                    key="github_owned_allowed",
                    reason="Already at desired value",
                )
            ))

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

        if desired_verified != current_verified:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.UPDATE,
                    category=ChangeCategory.ACTIONS,
                    key="verified_allowed",
                    old=current_verified,
                    new=desired_verified,
                )
            ))
        elif is_audit:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.SKIP,
                    category=ChangeCategory.ACTIONS,
                    key="verified_allowed",
                    reason="Already at desired value",
                )
            ))

        # patterns_allowed
        desired_patterns = _parse_patterns(
            settings.get("patterns_allowed", GITHUB_DEFAULTS["patterns_allowed"])
        )
        current_patterns = _parse_patterns(
            baseline.get("patterns_allowed", GITHUB_DEFAULTS["patterns_allowed"])
        )

        if desired_patterns != current_patterns:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.UPDATE,
                    category=ChangeCategory.ACTIONS,
                    key="patterns_allowed",
                    old=current_patterns,
                    new=desired_patterns,
                )
            ))
        elif is_audit:
            plan.add(self.annotate(
                Change(
                    type=ChangeType.SKIP,
                    category=ChangeCategory.ACTIONS,
                    key="patterns_allowed",
                    reason="Already at desired value",
                )
            ))

    def apply(self, plan: Plan) -> None:
        perms_body = {}
        workflow_body = {}
        selected_body = {}
        fork_policy = None
        for change in plan.actionable_changes:
            if change.category != ChangeCategory.ACTIONS:
                continue
            if change.key == "allowed_actions":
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

        self.activated_workflows = []
        if not (perms_body or selected_body or workflow_body or fork_policy is not None):
            return

        # Post-apply guard (#186): GitHub can keep workflows from running
        # without saying so in any API field, and an Actions write can enable
        # them. Count the
        # workflow records around the writes; a rise means workflows became
        # active that were not before.
        before = self._workflow_records()
        try:
            self._put_all(perms_body, selected_body, workflow_body, fork_policy)
        finally:
            if before is not None:
                after = self._workflow_records()
                if after is not None and after[0] > before[0]:
                    new = sorted(set(after[1]) - set(before[1]))
                    self.activated_workflows = new or [
                        f"{after[0] - before[0]} workflow(s)"
                    ]

    def _put_all(self, perms_body, selected_body, workflow_body, fork_policy):
        if perms_body:
            # enabled is required in the body for this endpoint
            perms_body["enabled"] = True
            path = self.client.repo_path(self.owner, self.repo, "actions/permissions")
            self.client.call_json("PUT", path, perms_body)

        if selected_body:
            path = self.client.repo_path(
                self.owner, self.repo, "actions/permissions/selected-actions"
            )
            self.client.call_json("PUT", path, selected_body)

        if workflow_body:
            path = self.client.repo_path(
                self.owner, self.repo, "actions/permissions/workflow"
            )
            self.client.call_json("PUT", path, workflow_body)

        if fork_policy is not None:
            path = self.client.repo_path(
                self.owner, self.repo, "actions/permissions/fork-pr-contributor-approval"
            )
            self.client.call_json("PUT", path, {"approval_policy": fork_policy})


def fork_workflows_not_enabled_warning() -> PlanWarning:
    """Notice for `audit`/`fix`: the Actions rows were skipped on this fork."""
    return PlanWarning(
        kind=FORK_WORKFLOWS_NOT_ENABLED,
        message=(
            "this fork's workflows are not enabled yet, so its Actions settings "
            "were skipped: changing them would enable the workflows. Enabling "
            "them is your call, on the fork's Actions tab; then re-run."
        ),
    )


def workflows_activated_warning(paths) -> PlanWarning:
    """The post-apply guard's warning: workflows the Actions writes armed."""
    return PlanWarning(
        kind="actions_workflows_activated",
        message=(
            "Applying the Actions settings made these workflows active (they "
            "had no workflow record before, e.g. a fork's workflows that "
            "were not enabled yet): "
            + ", ".join(paths)
            + ". Disable them on the Actions tab if they should not run."
        ),
        details={"workflows": list(paths)},
    )
