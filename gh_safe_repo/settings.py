"""
The registry of settings: each one is described here, once.

The default, tier, direction and dependency tables in config_manager.py and the
``GITHUB_DEFAULTS`` dict in each plugin are generated from these entries. The
entries only describe settings; reading and writing them stays in the plugins.

A setting's name is its config key and its Plan row key. Names are GitHub's own
unless that would be ambiguous; an entry whose name differs says why in
``name_note``.

This module imports nothing from the rest of the package.
"""

from dataclasses import dataclass, field

SECURITY = "security"
PREFERENCE = "preference"

# Config sections that describe repo state and take part in the fix/audit
# three-way merge (docs/2026-03-28-user-stories.md), with each section's
# default tier for a Plan row the registry does not list.
SECTION_TIERS = {
    "repo": PREFERENCE,
    "actions": SECURITY,
    "branch_protection": SECURITY,
    "tag_protection": SECURITY,
    "security": SECURITY,
    "releases": SECURITY,
}

# Where ``Setting.api_names`` points: label -> "METHOD path" as written in
# tools/api_drift/catalog.json.
ENDPOINTS = {
    "create": "POST /user/repos",
    "repo": "PATCH /repos/{owner}/{repo}",
    "actions": "PUT /repos/{owner}/{repo}/actions/permissions",
    "selected_actions": "PUT /repos/{owner}/{repo}/actions/permissions/selected-actions",
    "workflow": "PUT /repos/{owner}/{repo}/actions/permissions/workflow",
    "fork_pr_approval": (
        "PUT /repos/{owner}/{repo}/actions/permissions/fork-pr-contributor-approval"
    ),
    "rulesets": "POST /repos/{owner}/{repo}/rulesets",
    "classic": "PUT /repos/{owner}/{repo}/branches/{branch}/protection",
}


@dataclass(frozen=True)
class Setting:
    section: str
    name: str
    # Our default, as written in an INI file. None: no default, so the setting
    # is applied only when the user sets it.
    default: str | None = None
    # What a brand-new repository holds. None: not compared against GitHub.
    github_default: object = None
    # SECURITY or PREFERENCE. None: tool behaviour, outside the merge.
    tier: str | None = None
    # Which way is "stricter", for security-tier settings:
    #   True / False  a boolean whose strict value is this one
    #   "higher"      a number; larger is stricter
    #   "subset"      a list; fewer entries is stricter (strict subset)
    #   (a, b, c)     an enum ordered weakest -> strictest
    stricter: object = None
    # False for a Plan row that has no config key.
    config_key: bool = True
    # ENDPOINTS label -> GitHub's name there; dots separate nested fields.
    api_names: dict = field(default_factory=dict)
    # Set where the setting is its own endpoint and has no field name.
    api_path: str | None = None
    name_note: str | None = None
    # (name in the same section, value it needs) for this setting to have effect.
    depends_on: tuple | None = None
    # Values a tool setting accepts. Repo settings with a fixed set use ``stricter``.
    choices: tuple | None = None


def _repo(name, default=None, github_default=None, endpoint="repo"):
    return Setting(
        "repo",
        name,
        default=default,
        github_default=github_default,
        tier=PREFERENCE,
        api_names={endpoint: name},
    )


def _actions(name, default, github_default, endpoint, *, tier=SECURITY, api_name=None, **kw):
    return Setting(
        "actions",
        name,
        default=default,
        github_default=github_default,
        tier=tier,
        api_names={endpoint: api_name or name},
        **kw,
    )


def _branch(name, default, github_default, tier, *, rulesets=None, classic=None, **kw):
    api_names = {}
    if rulesets:
        api_names["rulesets"] = rulesets
    if classic:
        api_names["classic"] = classic
    return Setting(
        "branch_protection",
        name,
        default=default,
        github_default=github_default,
        tier=tier,
        api_names=api_names,
        **kw,
    )


def _tool(section, name, default=None, **kw):
    """A setting for how the tool runs. Never repo state, never enforced."""
    return Setting(section, name, default=default, **kw)


_SELECTED_ONLY = ("allowed_actions", "selected")

SETTINGS = (
    # ── [repo] ── all preference: visibility, wiki, merge strategy are choices.
    _repo("private", "true", False),
    _repo("has_wiki", github_default=True),
    _repo("has_issues", github_default=True),
    _repo("has_projects", github_default=True),
    _repo("delete_branch_on_merge", "false", False),
    _repo("allow_squash_merge", "true", True),
    _repo("allow_merge_commit", "true", True),
    _repo("allow_rebase_merge", "true", True),
    _repo("auto_init", "false", endpoint="create"),
    # ── [actions] ── enforcement is security; whether Actions runs at all is not.
    _actions("enabled", "true", True, "actions", tier=PREFERENCE),
    # local_only (only actions defined in this repo) admits less third-party
    # code than selected (GitHub-owned + verified + patterns).
    _actions(
        "allowed_actions",
        "selected",
        "all",
        "actions",
        stricter=("all", "selected", "local_only"),
    ),
    _actions(
        "github_owned_allowed",
        "true",
        True,
        "selected_actions",
        stricter=False,
        depends_on=_SELECTED_ONLY,
    ),
    _actions(
        "verified_allowed",
        "true",
        False,
        "selected_actions",
        stricter=False,
        depends_on=_SELECTED_ONLY,
    ),
    _actions(
        "patterns_allowed",
        "",
        "",
        "selected_actions",
        stricter="subset",
        depends_on=_SELECTED_ONLY,
    ),
    _actions("sha_pinning_required", "true", False, "actions", stricter=True),
    _actions(
        "default_workflow_permissions", "read", "read", "workflow", stricter=("write", "read")
    ),
    _actions("can_approve_pull_request_reviews", "false", False, "workflow", stricter=False),
    _actions(
        "fork_pr_approval_policy",
        "all_external_contributors",
        "first_time_contributors",
        "fork_pr_approval",
        api_name="approval_policy",
        stricter=(
            "first_time_contributors_new_to_github",
            "first_time_contributors",
            "all_external_contributors",
        ),
        name_note="GitHub's approval_policy does not say which approval it means",
    ),
    # ── [branch_protection] ── structural protection is security; policy knobs
    # (who it applies to, which API) are preference.
    _branch(
        "protected_branches",
        "master, main",
        None,
        PREFERENCE,
        rulesets="conditions.ref_name.include",
        name_note="GitHub's conditions.ref_name.include needs the branch context",
    ),
    _branch(
        "require_pull_request",
        "true",
        False,
        SECURITY,
        rulesets="rules.pull_request",
        classic="required_pull_request_reviews",
        stricter=True,
        name_note="GitHub expresses this by the rule or object being present",
    ),
    _branch(
        "required_approving_review_count",
        "1",
        0,
        SECURITY,
        rulesets="rules.pull_request.parameters.required_approving_review_count",
        classic="required_pull_request_reviews.required_approving_review_count",
        stricter="higher",
    ),
    _branch(
        "dismiss_stale_reviews",
        "true",
        False,
        SECURITY,
        rulesets="rules.pull_request.parameters.dismiss_stale_reviews_on_push",
        classic="required_pull_request_reviews.dismiss_stale_reviews",
        stricter=True,
        name_note="the classic name; rulesets use dismiss_stale_reviews_on_push",
    ),
    _branch(
        "required_conversation_resolution",
        "true",
        False,
        PREFERENCE,
        rulesets="rules.pull_request.parameters.required_review_thread_resolution",
        classic="required_conversation_resolution",
        name_note="the classic name; rulesets use required_review_thread_resolution",
    ),
    _branch(
        "enforce_admins",
        "false",
        False,
        PREFERENCE,
        rulesets="bypass_actors",
        classic="enforce_admins",
        name_note="the classic name; rulesets express it as an admin bypass actor",
    ),
    _branch(
        "allow_force_pushes",
        "false",
        True,
        SECURITY,
        rulesets="rules.non_fast_forward",
        classic="allow_force_pushes",
        stricter=False,
        name_note="the classic name; rulesets have the inverse non_fast_forward rule",
    ),
    _branch(
        "allow_deletions",
        "false",
        True,
        SECURITY,
        rulesets="rules.deletion",
        classic="allow_deletions",
        stricter=False,
        name_note="the classic name; rulesets have the inverse deletion rule",
    ),
    # Rulesets API is the default; false selects the legacy classic
    # branch-protection path (kept for one release cycle).
    _branch("use_rulesets", "true", None, PREFERENCE),
    # ── [tag_protection] ── all security. protected_tags is scope (which tags),
    # not strictness, and has no direction.
    Setting(
        "tag_protection",
        "protected_tags",
        default="*",
        tier=SECURITY,
        api_names={"rulesets": "conditions.ref_name.include"},
        name_note="GitHub's conditions.ref_name.include needs the tag context",
    ),
    Setting(
        "tag_protection",
        "prevent_tag_deletion",
        default="true",
        github_default=False,
        tier=SECURITY,
        stricter=True,
        api_names={"rulesets": "rules.deletion"},
        name_note="GitHub's rule type is just deletion",
    ),
    Setting(
        "tag_protection",
        "prevent_tag_update",
        default="true",
        github_default=False,
        tier=SECURITY,
        stricter=True,
        api_names={"rulesets": "rules.update"},
        name_note="GitHub's rule type is just update",
    ),
    # ── [security] ── all security.
    Setting(
        "security",
        "dependabot_alerts",
        default="true",
        github_default=False,
        tier=SECURITY,
        stricter=True,
        api_path="vulnerability-alerts",
        name_note="GitHub's UI name; the endpoint is vulnerability-alerts",
    ),
    Setting(
        "security",
        "secret_scanning",
        github_default=False,
        tier=SECURITY,
        stricter=True,
        config_key=False,
        api_names={"repo": "security_and_analysis.secret_scanning"},
    ),
    Setting(
        "security",
        "dependabot_security_updates",
        default="true",
        github_default=False,
        tier=SECURITY,
        stricter=True,
        api_path="automated-security-fixes",
        name_note="GitHub's UI name; the endpoint is automated-security-fixes",
    ),
    Setting(
        "security",
        "private_vulnerability_reporting",
        default="true",
        github_default=False,
        tier=SECURITY,
        stricter=True,
        api_path="private-vulnerability-reporting",
    ),
    Setting(
        "security",
        "secret_scanning_push_protection",
        default="true",
        github_default=False,
        tier=SECURITY,
        stricter=True,
        api_names={"repo": "security_and_analysis.secret_scanning_push_protection"},
    ),
    Setting(
        "security",
        "dependency_graph",
        github_default=False,
        tier=SECURITY,
        stricter=True,
        config_key=False,
    ),
    # ── [releases] ── immutable releases lock published assets and tags.
    Setting(
        "releases",
        "immutable_releases",
        default="true",
        github_default=False,
        tier=SECURITY,
        stricter=True,
        api_path="immutable-releases",
    ),
    # ── Tool behaviour ──
    _tool("pre_flight_scan", "scan_for_secrets", "true"),
    _tool("pre_flight_scan", "scan_for_emails", "true"),
    _tool("pre_flight_scan", "scan_for_todos", "true"),
    _tool("pre_flight_scan", "max_file_size_mb", "100"),
    _tool(
        "pre_flight_scan", "trufflehog_mode", "auto", choices=("auto", "native", "docker", "off")
    ),
    _tool("pre_flight_scan", "banned_strings", ""),
    _tool("pre_flight_scan", "scan_email_history", "true"),
    _tool("pre_flight_scan", "exclude_emails", ""),
    _tool("pre_flight_scan", "warn_ai_context_files", "true"),
    _tool("pre_flight_scan", "scan_exclude_paths", ""),
    # Legacy key, replaced by trufflehog_mode and still read.
    _tool("pre_flight_scan", "use_trufflehog"),
    _tool("git_transport", "mode", "auto", choices=("auto", "user_creds", "token")),
)


def safe_defaults() -> dict:
    """``{section: {key: default}}`` for every config key that has a default."""
    tables = {}
    for s in SETTINGS:
        if s.config_key and s.default is not None:
            tables.setdefault(s.section, {})[s.name] = s.default
    return tables


def config_keys() -> dict:
    """``{section: {key, ...}}``: everything a config file may set."""
    tables = {}
    for s in SETTINGS:
        if s.config_key:
            tables.setdefault(s.section, set()).add(s.name)
    return tables


def github_defaults(section) -> dict:
    return {
        s.name: s.github_default
        for s in SETTINGS
        if s.section == section and s.github_default is not None
    }


def tiers() -> dict:
    return {(s.section, s.name): s.tier for s in SETTINGS if s.tier is not None}


def directions() -> dict:
    return {(s.section, s.name): s.stricter for s in SETTINGS if s.stricter is not None}


def dependencies() -> dict:
    return {(s.section, s.name): s.depends_on for s in SETTINGS if s.depends_on is not None}
