"""
Security plugin — enables Dependabot alerts, secret scanning, push protection,
private vulnerability reporting, and Dependabot security updates.

Each setting has its own availability (#131); the evidence is in
docs/2026-11-01_security-settings-availability.md:

Dependabot alerts and security updates: every repo, every plan.
Dependency graph: no write of its own. Enabling Dependabot alerts turns it on.
Secret scanning and push protection: public repos (GitHub turns secret scanning
    on by itself); private repos only in an organization with GitHub Secret
    Protection. A user-owned private repo never gets them, Pro included.
Private vulnerability reporting: public repos only, on every plan.

Not available via REST API (UI-only or dependabot.yml):
    - Grouped security updates: configure via dependabot.yml groups with applies-to: security-updates
    - Automatic dependency submission: UI toggle only, no REST endpoint
"""

import json

from ..diff import Change, ChangeCategory, ChangeType, Plan
from ..errors import APIError
from ..settings import github_defaults
from .base import BasePlugin

# What a brand-new repo holds, as far as this plugin can tell. GitHub turns
# some of these on by itself (secret scanning on public repos; Dependabot
# alerts when the account opted into "enable for new repositories"), which
# the API cannot distinguish from a human turning them on, so the base is
# "off" for all of them: a disabled toggle is never reported as ⚠ weakened,
# it is simply enabled.
GITHUB_DEFAULTS = github_defaults("security")

# Settings managed via PATCH /repos with a security_and_analysis body, under
# the same name.
SECURITY_ANALYSIS_SETTINGS = ("secret_scanning_push_protection",)

# Settings managed via dedicated PUT endpoints (204 = enabled, DELETE = disable).
# Maps setting name → URL suffix.
PUT_TOGGLE_SETTINGS = {
    "dependabot_security_updates": "automated-security-fixes",
    "private_vulnerability_reporting": "private-vulnerability-reporting",
}

NEEDS_SECRET_PROTECTION = "Private repos need an organization with GitHub Secret Protection"


class SecurityPlugin(BasePlugin):
    section = "security"
    github_defaults = GITHUB_DEFAULTS

    def __init__(
        self,
        client,
        owner,
        repo,
        config,
        is_public=False,
        is_paid_plan=False,
        is_org_owned=False,
    ):
        super().__init__(client, owner, repo, config)
        self.is_public = is_public
        self.is_paid_plan = is_paid_plan
        self.is_org_owned = is_org_owned

    def _is_enabled(self, suffix, strict=False):
        """Check a toggle endpoint: 2xx = enabled, 404 = disabled.

        Endpoints that answer 200 with a JSON ``{"enabled": bool}`` body
        (private-vulnerability-reporting and automated-security-fixes do,
        even when off) are read from the body, so "200, enabled: false" is
        not mistaken for "on". ``"paused": true`` (automated-security-fixes
        on an inactive repo) also counts as off: no update PRs are opened,
        so `fix` proposes the PUT that turns it back on (#94).

        Any other status (403, 5xx, no status at all) is ambiguous. Planning
        (strict=False) keeps treating it as disabled, so `fix` proposes the
        change; verification (strict=True) raises APIError so the setting is
        reported as unknown instead of as a mismatch (#77).
        """
        path = self.client.repo_path(self.owner, self.repo, suffix)
        status, text = self.client.call_api("GET", path)
        # gh api infers 200 when stderr has no status; actual API may return 200 or 204
        if status is not None and 200 <= status < 300:
            try:
                body = json.loads(text) if text and text.strip() else None
            except (json.JSONDecodeError, ValueError, TypeError):
                body = None
            if isinstance(body, dict) and isinstance(body.get("enabled"), bool):
                return body["enabled"] and body.get("paused") is not True
            return True
        if status == 404 or not strict:
            return False
        raise APIError(f"GET {path} returned {status}", status_code=status)

    def fetch_current_state(self, strict: bool = False) -> dict:
        result = {}

        result["dependabot_alerts"] = self._is_enabled("vulnerability-alerts", strict)
        result["dependabot_security_updates"] = self._is_enabled("automated-security-fixes", strict)
        result["private_vulnerability_reporting"] = self._is_enabled(
            "private-vulnerability-reporting", strict
        )

        # Secret scanning and push protection come from GET /repos
        # (security_and_analysis). A failed read is "disabled" when planning
        # and re-raised when verifying.
        try:
            data = self.client.get_repo_data(self.owner, self.repo)
        except Exception:
            if strict:
                raise
            data = None
        sa = (data or {}).get("security_and_analysis") or {}

        ss = sa.get("secret_scanning")
        if self.is_public:
            # GitHub turns secret scanning on for public repos, but an admin
            # can turn it off, and GET /repos then says "disabled" (#94).
            # Only a missing key falls back to GitHub's default.
            result["secret_scanning"] = (
                ss.get("status") == "enabled" if isinstance(ss, dict) else True
            )
        else:
            result["secret_scanning"] = (ss or {}).get("status") == "enabled"

        for key in SECURITY_ANALYSIS_SETTINGS:
            entry = sa.get(key) or {}
            result[key] = entry.get("status") == "enabled"

        return result

    def plan(self, current_state=None) -> Plan:
        plan = Plan()
        is_audit = current_state is not None

        # Dependabot alerts come first: security updates and the dependency
        # graph depend on them.
        self._plan_toggle(plan, is_audit, current_state, key="dependabot_alerts")

        alerts_on = self.config.getbool("security", "dependabot_alerts", fallback=True) or (
            is_audit and current_state.get("dependabot_alerts", False)
        )

        has_secret_scanning = self.is_public or (self.is_org_owned and self.is_paid_plan)

        # Secret scanning: on by default for public repos, so only an audit
        # that reads it as off proposes anything there.
        if not has_secret_scanning:
            self._skip(plan, "secret_scanning", NEEDS_SECRET_PROTECTION)
        elif self.is_public and not (is_audit and not current_state.get("secret_scanning", True)):
            self._skip(
                plan, "secret_scanning", "Automatically enabled for public repositories by GitHub"
            )
        else:
            self._plan_toggle(
                plan,
                is_audit,
                current_state,
                key="secret_scanning",  # no config key: always enabled
                always_enable=True,
            )

        if alerts_on:
            self._plan_toggle(plan, is_audit, current_state, key="dependabot_security_updates")
        else:
            self._skip(
                plan, "dependabot_security_updates", "Needs Dependabot alerts, which are off"
            )

        if self.is_public:
            self._plan_toggle(plan, is_audit, current_state, key="private_vulnerability_reporting")
        else:
            self._skip(
                plan, "private_vulnerability_reporting", "Only available for public repositories"
            )

        self._skip(
            plan,
            "dependency_graph",
            (
                "Enabled with Dependabot alerts"
                if alerts_on
                else "Needs Dependabot alerts, which are off"
            ),
        )

        # security_and_analysis settings (push protection)
        for key in SECURITY_ANALYSIS_SETTINGS:
            if has_secret_scanning:
                self._plan_toggle(plan, is_audit, current_state, key=key)
            else:
                self._skip(plan, key, NEEDS_SECRET_PROTECTION)

        return plan

    def _skip(self, plan, key, reason):
        plan.add(
            Change(type=ChangeType.SKIP, category=ChangeCategory.SECURITY, key=key, reason=reason)
        )

    def _plan_toggle(self, plan, is_audit, current_state, key, always_enable=False):
        """Helper to plan an enable/disable toggle setting."""
        desired = always_enable or self.config.getbool("security", key, fallback=True)

        if not desired:
            return  # user disabled in config, nothing to do

        if is_audit:
            current = current_state.get(key, False)
            if current:
                plan.add(
                    self.annotate(
                        Change(
                            type=ChangeType.SKIP,
                            category=ChangeCategory.SECURITY,
                            key=key,
                            reason="Already at desired value",
                        )
                    )
                )
            else:
                plan.add(
                    self.annotate(
                        Change(
                            type=ChangeType.UPDATE,
                            category=ChangeCategory.SECURITY,
                            key=key,
                            old=False,
                            new=True,
                        )
                    )
                )
        else:
            plan.add(
                Change(
                    type=ChangeType.ADD,
                    category=ChangeCategory.SECURITY,
                    key=key,
                    new=True,
                )
            )

    def apply(self, plan: Plan) -> None:
        # Collect security_and_analysis fields to batch into one PATCH
        sa_body = {}

        for change in plan.actionable_changes:
            if change.category != ChangeCategory.SECURITY:
                continue

            if change.key == "dependabot_alerts":
                path = self.client.repo_path(self.owner, self.repo, "vulnerability-alerts")
                self.client.call_json("PUT", path)

            elif change.key == "secret_scanning":
                sa_body["secret_scanning"] = {"status": "enabled"}

            elif change.key in SECURITY_ANALYSIS_SETTINGS:
                sa_body[change.key] = {"status": "enabled"}

            elif change.key in PUT_TOGGLE_SETTINGS:
                suffix = PUT_TOGGLE_SETTINGS[change.key]
                path = self.client.repo_path(self.owner, self.repo, suffix)
                self.client.call_json("PUT", path)

        # GitHub requires secret_scanning to be present alongside
        # secret_scanning_push_protection — otherwise the PATCH is silently ignored.
        if "secret_scanning_push_protection" in sa_body and "secret_scanning" not in sa_body:
            sa_body["secret_scanning"] = {"status": "enabled"}

        if sa_body:
            path = self.client.repo_path(self.owner, self.repo)
            self.client.call_json("PATCH", path, {"security_and_analysis": sa_body})
