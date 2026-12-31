"""gh-safe-repo fix — Show settings diff and apply corrections to an existing repo."""

import sys
from dataclasses import replace

from .. import actions_usage
from ..config_manager import (
    DEPENDENT_SETTINGS,
    PREFERENCE,
    SECURITY,
    is_stricter,
    split_patterns,
)
from ..diff import ChangeType, Plan
from ..display import safe_display
from ..errors import APIError, SafeRepoError
from ..plugins.actions import DISABLED_REASON, POLICY_SETTINGS, ActionsPlugin
from ..plugins.branch_protection import BranchProtectionPlugin
from ..plugins.releases import ReleasesPlugin
from ..plugins.repository import RepositoryPlugin
from ..plugins.security import SecurityPlugin
from ..plugins.tag_protection import TagProtectionPlugin
from ._common import (
    _BOLD,
    _DIM,
    _GREEN,
    _RESET,
    _YELLOW,
    _c,
    _resolve_branches,
    acting_user_note,
    add_common_args,
    add_mutation_args,
    build_context,
    credential_message,
    error,
    format_plan_json,
    info,
    parse_repo_arg,
    print_plan,
    print_plan_warnings,
    confirm,
    print_success_fix,
    print_verification,
    prose_stream,
    prose_to_stderr,
    resolve_config_arg,
    warn,
)
from ..verify import Verification, verify_plugins

NAME = "fix"
HELP = "Audit an existing repo and apply safe defaults"


def add_all_arg(parser):
    """--all, identical on `audit` and `fix` (the two existing-repo verbs)."""
    parser.add_argument(
        "--all",
        action="store_true",
        help=(
            "Treat every differing setting as a change to make, including ones "
            "a person deliberately changed from GitHub's default (no PRESERVE rows)"
        ),
    )


def add_arguments(parser):
    parser.add_argument(
        "repo",
        metavar="OWNER/REPO",
        help="Existing repository (yours, an org's, or one you collaborate on); requires admin access",
    )
    add_mutation_args(parser)
    add_all_arg(parser)
    parser.add_argument(
        "--migrate-branch-protection",
        action="store_true",
        help=(
            "Migrate an existing classic branch protection to a ruleset. "
            "Classic-only rules (required_status_checks, push restrictions) have "
            "no ruleset equivalent and will be dropped; the classic protection is "
            "deleted once the ruleset is in place."
        ),
    )
    add_common_args(parser)


def apply_merge_policy(plan, config, all_=False):
    """Three-way merge for an existing repo (docs/2026-03-28-user-stories.md).

    base   = GitHub's default for the setting  (``change.github_default``)
    theirs = the repo's current value          (``change.old``)
    ours   = the desired value                 (``change.new``)

    Rows the plugins emit are two-way (ours vs theirs). This turns an UPDATE
    into PRESERVE, or flags it ``weakened``, by asking whether a human moved
    the setting away from the base:

    - theirs == base: nobody chose it → UPDATE (unchanged).
    - theirs != base ("conflict"):
        preference tier                     → PRESERVE
        security tier, theirs stricter      → PRESERVE
        security tier, otherwise            → UPDATE
      except when the user's INI file declares the section: explicit config
      wins, the row stays UPDATE. For Actions ``enabled`` the file has to set
      the key itself; while Actions stays disabled its policy rows are SKIP.

    ``weakened`` is set on a security-tier UPDATE whose current value is
    weaker than the *base* (someone relaxed a control below GitHub's
    default), not merely weaker than ours: a value between the base and ours
    was tightened, not relaxed, and is updated without the marker (#185).

    A dependent setting (``DEPENDENT_SETTINGS``, e.g. the selected-actions
    sub-settings under ``allowed_actions``) whose parent was preserved at a
    value where it has no effect becomes SKIP: it is not drift, and writing it
    would do nothing.

    The repo's ``!`` block patterns in ``patterns_allowed`` are kept: they are
    added to the desired list, and the row is SKIP if nothing else differs.

    ``all_`` skips the policy: every row is returned as the plugin emitted it.
    Rows without merge context (no ``tier``: SKIP rows, create-only rows,
    mock plans) pass through. Returns a new Plan; ``plan`` is not modified.
    """
    if all_:
        return plan
    resolved = []
    for c in plan.changes:
        base = c.github_default
        if c.type == ChangeType.UPDATE and c.key == "patterns_allowed":
            _, blocks = split_patterns(c.old)
            new = sorted(set(c.new) | blocks)
            if new == c.old:
                c = replace(
                    c, type=ChangeType.SKIP, old=None, new=None, reason="Already at desired value"
                )
            else:
                c = replace(c, new=new)
                # Judge "weakened" on the allow patterns alone.
                base = sorted(set(base or ()) | blocks)
        if c.type != ChangeType.UPDATE or c.tier is None or c.old == c.github_default:
            resolved.append(c)
            continue
        section = c.category.value
        weaker = c.tier == SECURITY and is_stricter(section, c.key, base, c.old)
        declared = config.is_declared(section)
        if (section, c.key) == ("actions", "enabled"):
            # A section header alone never switches Actions back on (#189).
            declared = config.is_written(section, c.key)
        if declared:
            resolved.append(replace(c, weakened=weaker))
        elif c.tier == PREFERENCE:
            resolved.append(replace(c, type=ChangeType.PRESERVE, reason="changed from default"))
        elif is_stricter(section, c.key, c.old, c.new):
            resolved.append(replace(c, type=ChangeType.PRESERVE, reason=f"stricter than {c.new!r}"))
        else:
            resolved.append(replace(c, weakened=weaker))

    # Dependents of a preserved parent: the parent keeps its current value
    # (c.old), so a dependent that only applies at another value is inert.
    preserved = {
        (c.category.value, c.key): c.old for c in resolved if c.type == ChangeType.PRESERVE
    }
    stays_disabled = ("actions", "enabled") in preserved
    out = Plan()
    for c in resolved:
        if (
            stays_disabled
            and c.category.value == "actions"
            and c.key in POLICY_SETTINGS
            and c.type in (ChangeType.ADD, ChangeType.UPDATE)
        ):
            c = replace(c, type=ChangeType.SKIP, old=None, new=None, reason=DISABLED_REASON)
        dep = DEPENDENT_SETTINGS.get((c.category.value, c.key))
        if dep and c.type == ChangeType.UPDATE:
            parent_key, needs = dep
            parent_value = preserved.get((c.category.value, parent_key), needs)
            if parent_value != needs:
                c = replace(
                    c,
                    type=ChangeType.SKIP,
                    old=None,
                    new=None,
                    weakened=False,
                    reason=f"Not applicable while {parent_key} is {parent_value!r} (preserved)",
                )
        out.add(c)
    return out


def run(args, audit=False):
    """Audit, then apply unless args.dry_run.

    `audit=True` (the `audit` verb) is a dry run that reports drift through
    its exit code: 3 when anything would change, 0 when compliant. PRESERVE
    rows (a human's deliberate choice, kept by `apply_merge_policy`) are not
    drift; `--all` turns the policy off on both verbs.
    """
    owner, repo_name = parse_repo_arg(args.repo)
    resolve_config_arg(args)

    ctx = build_context(args, owner, require_owner_match=False)
    config = ctx.config
    client = ctx.client
    is_paid_plan = ctx.is_paid_plan

    def policy(plan):
        return apply_merge_policy(plan, config, all_=args.all)

    json_mode = args.json

    def _info(msg):
        info(msg, json_mode=json_mode)

    # Verify repo exists and fetch its data
    try:
        repo_data = client.get_repo_data(owner, repo_name)
    except APIError as e:
        if e.status_code == 404:
            error(
                credential_message(
                    ctx.token_label,
                    ctx.owner,
                    "cannot access",
                    f"{owner}/{repo_name}",
                )
            )
        else:
            error(f"Failed to fetch repository info: {e}")
        sys.exit(1)

    if args.debug:
        repo_id = repo_data.get("id", "unknown")
        full_name = repo_data.get("full_name", f"{owner}/{repo_name}")
        owner_type = repo_data.get("owner", {}).get("type", "unknown")
        print(
            safe_display(f"[debug] repo: {full_name} (id={repo_id}, owner_type={owner_type})"),
            file=sys.stderr,
        )

    # Use canonical casing from the API; `fix` accepts org/collaborator repos.
    canonical_owner = repo_data.get("owner", {}).get("login")
    canonical_name = repo_data.get("name")
    if canonical_owner and canonical_name:
        owner, repo_name = canonical_owner, canonical_name

    # Name the acting account when it is not the owner (an org, or a repo the
    # active gh account collaborates on), so a wrong-account run is visible
    # without --debug (#121).
    acting = safe_display(acting_user_note(owner, ctx.user))
    _info(f"\nAuditing {_BOLD}{safe_display(f'{owner}/{repo_name}')}{_RESET}{acting}...")

    # Verify the authenticated user has admin access (required to change settings)
    if not repo_data.get("permissions", {}).get("admin", False):
        error(
            credential_message(
                ctx.token_label,
                ctx.owner,
                "does not have admin access to",
                f"{owner}/{repo_name}",
            )
        )
        sys.exit(1)

    is_public = not repo_data.get("private", True)
    audit_default_branch = repo_data.get("default_branch")

    audit_branches = [audit_default_branch] if audit_default_branch else _resolve_branches(config)

    # Build plugins and fetch current state per plugin
    plugins = [
        RepositoryPlugin(client, owner, repo_name, config),
        ActionsPlugin(client, owner, repo_name, config, is_public=is_public),
        BranchProtectionPlugin(
            client,
            owner,
            repo_name,
            config,
            is_public=is_public,
            is_paid_plan=is_paid_plan,
            branches=audit_branches,
            migrate=args.migrate_branch_protection,
        ),
        SecurityPlugin(
            client,
            owner,
            repo_name,
            config,
            is_public=is_public,
            is_paid_plan=is_paid_plan,
        ),
        TagProtectionPlugin(
            client,
            owner,
            repo_name,
            config,
            is_public=is_public,
            is_paid_plan=is_paid_plan,
        ),
        ReleasesPlugin(client, owner, repo_name, config),
    ]

    actions_plugin = plugins[1]
    full_plan = Plan()
    plugin_plans = []  # (plugin, its own plan) — verification re-audits per plugin
    for plugin in plugins:
        try:
            current_state = plugin.fetch_current_state()
            plugin_plan = policy(plugin.plan(current_state=current_state))
            full_plan.merge(plugin_plan)
            plugin_plans.append((plugin, plugin_plan))
        except SafeRepoError as e:
            error(f"Planning failed: {e}")
            sys.exit(1)
        if plugin is actions_plugin:
            # #111: an Actions-policy change that blocks actions the repo's
            # workflows use today. Warnings only (replace-and-warn): the rows
            # are applied as planned. Read-only, like the rest of the audit,
            # so it also runs under --dry-run and `audit`.
            full_plan.warnings += actions_usage.plan_warnings(
                plugin_plan,
                current_state or {},
                owner,
                source=actions_usage.ApiSource(
                    client,
                    owner,
                    repo_name,
                    audit_default_branch,
                ),
                client=client,
            )

    # Under --json, stdout carries exactly one document. --dry-run prints the
    # plan right away (unchanged); a real run prints it once at the end, with
    # the verification block (#77).
    counts = full_plan.count_by_type()
    actionable_count = len(full_plan.actionable_changes)
    skipped = counts.get(ChangeType.SKIP, 0)
    preserved = counts.get(ChangeType.PRESERVE, 0)

    if audit and not json_mode and actionable_count == 0 and preserved == 0:
        # Weekly-hygiene case: one line, not a table of SKIP rows. PRESERVE
        # rows are still shown: the user should see what was left alone.
        _info(_c(_GREEN, "All settings compliant."))
        sys.exit(0)

    if json_mode and args.dry_run:
        print(format_plan_json(full_plan))
    elif not json_mode:
        print_plan(full_plan)
    elif not args.yes and full_plan.actionable_changes:
        # Interactive --json: show the table on stderr so the prompt has context.
        with prose_to_stderr(json_mode):
            print_plan(full_plan)
    elif full_plan.warnings:
        # Unattended --json: the warnings are in the document; repeat them on
        # stderr so a CI log shows what the run may break.
        with prose_to_stderr(json_mode):
            print_plan_warnings(full_plan)

    _info(
        _c(
            _BOLD + _DIM,
            f"{actionable_count} change(s) to apply, {preserved} preserved, {skipped} skipped",
        )
    )
    if preserved and not args.all:
        # A section header is not enough for Actions "enabled" (#189).
        how = "declare the section in your config"
        if any(
            (c.category.value, c.key) == ("actions", "enabled") for c in full_plan.preserved_changes
        ):
            how += " (for Actions, set enabled = true)"
        _info(
            _c(
                _DIM,
                "PRESERVE rows were changed from GitHub's default by a person and are "
                f"left alone; {how}, or pass --all, to enforce them.",
            )
        )

    if audit:
        if actionable_count:
            _info(_c(_YELLOW, f"\nRun `gh-safe-repo fix {owner}/{repo_name}` to apply."))
        sys.exit(3 if actionable_count else 0)

    if args.dry_run:
        _info(_c(_YELLOW, "\nDry run — no changes made."))
        sys.exit(0)

    # Check if there is anything to do
    actionable = full_plan.actionable_changes
    if not actionable:
        _info(_c(_GREEN, "\nAlready at desired state — nothing to do."))
        if json_mode:
            print(format_plan_json(full_plan, verification=Verification()))
        sys.exit(0)

    # Prompt confirmation (skip with --yes)
    if not args.yes:
        if not confirm(
            f"\nApply {len(actionable)} change(s) to {owner}/{repo_name}? [y/N]: ",
            json_mode=json_mode,
        ):
            _info(_c(_YELLOW, "Aborted."))
            if json_mode:
                print(format_plan_json(full_plan))
            sys.exit(0)

    # Apply settings
    for plugin in plugins:
        try:
            plugin.apply(full_plan)
        except APIError as e:
            warn(f"Some settings failed to apply: {e}")

    # Verify: re-read every plugin that had something to change. The apply
    # loop above only proves no exception escaped; it says nothing about what
    # GitHub now holds (#77).
    _info(_c(_DIM, "\nVerifying..."))
    verification = verify_plugins(
        plugin_plans,
        remediation=(
            f"Run `gh-safe-repo fix {owner}/{repo_name} --yes` once more; if it "
            "still does not stick, an organization policy or plan limit is "
            "overriding it — check the repo settings page."
        ),
        policy=policy,
    )

    out = prose_stream(json_mode)
    print_verification(verification, file=out)
    if verification.unknowns:
        warn(
            f"{len(verification.unknowns)} setting(s) could not be read back to "
            "confirm they were applied (see above). Not retrying further."
        )
    print_success_fix(owner, repo_name, verification=verification, file=out)

    if json_mode:
        print(format_plan_json(full_plan, verification=verification))

    code = verification.exit_code()
    if code:
        sys.exit(code)
