"""Tests for CLI subcommands and shared helpers."""

import json
import os
import sys
import time
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import subprocess
import pytest

from gh_safe_repo.git_transport import GitTransport

from gh_safe_repo.github_client import GitHubClient, LocalWiring

from gh_safe_repo.errors import APIError, AuthError
from gh_safe_repo.commands._common import (
    ScanDecision,
    _resolve_branches,
    _scan_findings_prompt,
    build_context,
    format_findings_json,
    format_plan_json,
    parse_repo_arg,
    print_plan,
    print_success,
)
from gh_safe_repo.cli import build_parser, main
from gh_safe_repo.commands import audit, copy, create, fix, push, scan
from gh_safe_repo.config_manager import ConfigManager
from gh_safe_repo.diff import Change, ChangeCategory, ChangeType, Plan
from gh_safe_repo.security_scanner import SecurityScanner


def make_config(overrides=None):
    config = ConfigManager(config_path="/tmp/nonexistent-gh-safe-repo.ini")
    if overrides:
        config.apply_overrides(overrides)
    return config


def git_first_commit(path):
    """Give a freshly `git init`-ed repo one (empty) commit.

    `push` refuses a repository with no commits (#134), so a test that runs
    it against a real repo needs a branch that exists.
    """
    subprocess.run(
        [
            "git",
            "-C",
            str(path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=example@example.com",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "Initial commit",
        ],
        check=True,
    )


@contextmanager
def patch_verify_sleep():
    """Mock the sleep between verify.py's retry rounds, and only that one.

    Never ``patch("gh_safe_repo.verify.time.sleep")``: that replaces the
    attribute on the shared ``time`` module, so it also catches stdlib
    sleeps, notably ``subprocess``'s ``waitpid`` polling when a ``git``
    child (the local-wiring probes) closes its pipes a moment before it
    exits. Each such poll counted as a retry round (#109). Swapping
    verify's own ``time`` reference keeps the mock private to verify.py.
    """
    with patch("gh_safe_repo.verify.time") as fake_time:
        yield fake_time.sleep


def test_patch_verify_sleep_leaves_time_sleep_alone():
    with patch_verify_sleep() as sleep:
        time.sleep(0)  # what subprocess's wait loop calls
    sleep.assert_not_called()


class TestParseRepoArg:
    def test_valid_owner_repo(self):
        owner, repo = parse_repo_arg("alice/my-repo")
        assert owner == "alice"
        assert repo == "my-repo"

    def test_bare_name_exits(self):
        with pytest.raises(SystemExit) as exc_info:
            parse_repo_arg("my-repo")
        assert exc_info.value.code == 2

    def test_empty_owner_exits(self):
        with pytest.raises(SystemExit) as exc_info:
            parse_repo_arg("/my-repo")
        assert exc_info.value.code == 2

    def test_empty_repo_exits(self):
        with pytest.raises(SystemExit) as exc_info:
            parse_repo_arg("alice/")
        assert exc_info.value.code == 2

    def test_owner_with_nested_slash(self):
        owner, repo = parse_repo_arg("alice/my/repo")
        assert owner == "alice"
        assert repo == "my/repo"


class TestBuildContext:
    def _make_args(self):
        args = MagicMock()
        args.config = None
        args.debug = False
        return args

    @patch("gh_safe_repo.commands._common.GitHubClient")
    def test_unknown_config_entries_are_warned(self, MockClient, tmp_path, capsys):
        MockClient.return_value.get_owner.return_value = "alice"
        MockClient.return_value.get_plan_name.return_value = "free"
        ini = tmp_path / "gh-safe-repo.ini"
        ini.write_text("[repo]\nprivte = true\n")
        args = self._make_args()
        args.config = str(ini)

        build_context(args, expected_owner="alice")

        captured = capsys.readouterr()
        assert "unknown key 'privte' in [repo], ignored" in captured.err
        assert captured.out == ""

    @patch("gh_safe_repo.commands._common.GitHubClient")
    @patch("gh_safe_repo.commands._common.ConfigManager")
    def test_owner_case_insensitive(self, MockConfig, MockClient):
        """Owner comparison should be case-insensitive (GitHub usernames are)."""
        mock_client = MagicMock()
        mock_client.get_owner.return_value = "AriESQ"
        mock_client.get_plan_name.return_value = "free"
        MockClient.return_value = mock_client
        MockConfig.return_value = MagicMock()

        # Should NOT exit — "ariesq" matches "AriESQ" case-insensitively
        ctx = build_context(self._make_args(), expected_owner="ariesq")
        assert ctx.owner == "AriESQ"

    @patch("gh_safe_repo.commands._common.GitHubClient")
    @patch("gh_safe_repo.commands._common.ConfigManager")
    def test_owner_mismatch_exits(self, MockConfig, MockClient):
        """Genuinely different owners should still be rejected."""
        mock_client = MagicMock()
        mock_client.get_owner.return_value = "alice"
        mock_client.get_plan_name.return_value = "free"
        MockClient.return_value = mock_client
        MockConfig.return_value = MagicMock()

        with pytest.raises(SystemExit) as exc_info:
            build_context(self._make_args(), expected_owner="bob")
        assert exc_info.value.code == 1

    @patch("gh_safe_repo.commands._common.GitHubClient")
    @patch("gh_safe_repo.commands._common.ConfigManager")
    @pytest.mark.parametrize("label", ["The GH CLI token", "$GITHUB_TOKEN", "$GH_TOKEN"])
    def test_owner_mismatch_states_the_fact(self, MockConfig, MockClient, capsys, label):
        """#179: one line naming the token, its account and the repo; no remedy."""
        mock_client = MagicMock()
        mock_client.get_owner.return_value = "alice"
        mock_client.token_label = label
        MockClient.return_value = mock_client
        MockConfig.return_value = MagicMock()

        with pytest.raises(SystemExit) as exc_info:
            build_context(self._make_args(), expected_owner="bob", target="bob/project")
        assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert err.strip() == (
            f"Error: {label} for alice cannot create bob/project. Nothing was created."
        )

    @patch("gh_safe_repo.commands._common.GitHubClient")
    @patch("gh_safe_repo.commands._common.ConfigManager")
    def test_context_carries_api_user(self, MockConfig, MockClient):
        mock_client = MagicMock()
        mock_client.get_owner.return_value = "alice"
        mock_client.get_plan_name.return_value = "free"
        MockClient.return_value = mock_client
        MockConfig.return_value = MagicMock()

        ctx = build_context(self._make_args(), expected_owner="acme", require_owner_match=False)
        assert ctx.user == "alice"

    @patch("gh_safe_repo.commands._common.GitHubClient")
    @patch("gh_safe_repo.commands._common.ConfigManager")
    def test_owner_mismatch_allowed_when_not_required(self, MockConfig, MockClient):
        """With require_owner_match=False, different owners should be accepted."""
        mock_client = MagicMock()
        mock_client.get_owner.return_value = "alice"
        mock_client.get_plan_name.return_value = "free"
        MockClient.return_value = mock_client
        MockConfig.return_value = MagicMock()

        ctx = build_context(
            self._make_args(),
            expected_owner="some-org",
            require_owner_match=False,
        )
        assert ctx.owner == "alice"


class TestResolveBranches:
    def test_post_default_branch_takes_priority(self):
        config = make_config()
        result = _resolve_branches(config, post_default_branch="develop")
        assert result == ["develop"]

    def test_source_default_branch_used_when_no_post(self):
        config = make_config()
        result = _resolve_branches(config, source_default_branch="master")
        assert result == ["master"]

    def test_post_takes_priority_over_source(self):
        config = make_config()
        result = _resolve_branches(
            config, post_default_branch="main", source_default_branch="master"
        )
        assert result == ["main"]

    def test_falls_back_to_config(self):
        config = make_config({("branch_protection", "protected_branches"): "trunk"})
        result = _resolve_branches(config)
        assert result == ["trunk"]

    def test_falls_back_to_default_config(self):
        config = make_config()
        result = _resolve_branches(config)
        assert result == ["master", "main"]

    def test_config_single_branch_returned_as_list(self):
        config = make_config({("branch_protection", "protected_branches"): "main"})
        result = _resolve_branches(config)
        assert result == ["main"]

    def test_config_comma_separated_branches_parsed(self):
        config = make_config({("branch_protection", "protected_branches"): "master, main, develop"})
        result = _resolve_branches(config)
        assert result == ["master", "main", "develop"]


class TestCreateFlagValidation:
    @pytest.mark.parametrize("flag,value", [("--local", "."), ("--from", "alice/other")])
    def test_create_has_no_code_source_flags(self, flag, value, capsys):
        """The old mode switches are gone: code comes in via `push`/`copy`."""
        with patch("sys.argv", ["gh-safe-repo", "new", "alice/my-repo", flag, value]):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 2
        assert "unrecognized arguments" in capsys.readouterr().err

    def test_local_nonexistent_path_exits_with_error(self):
        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "push",
                "/nonexistent/path/xyz",
                "alice/my-repo",
                "--dry-run",
            ],
        ):
            with patch("gh_safe_repo.commands.create.build_context") as mock_ctx:
                mock_ctx.return_value = MagicMock(
                    client=MagicMock(),
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                with pytest.raises(SystemExit) as exc_info:
                    main()
        assert exc_info.value.code == 2

    def test_local_not_a_git_repo_exits_with_error(self, tmp_path, capsys):
        """`push PATH` requires a git repository; plain directories are rejected."""
        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "push",
                str(tmp_path),
                "alice/my-repo",
                "--dry-run",
            ],
        ):
            with patch("gh_safe_repo.commands.create.build_context") as mock_ctx:
                mock_ctx.return_value = MagicMock(
                    client=MagicMock(),
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                with pytest.raises(SystemExit) as exc_info:
                    main()
        assert exc_info.value.code == 2
        assert "not a git repository" in capsys.readouterr().err

    def test_bare_repo_name_exits(self):
        """create my-repo (no owner/) should exit with error."""
        with patch("sys.argv", ["gh-safe-repo", "new", "my-repo"]):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 2

    def _run_local_create(self, tmp_path, mock_transport, extra_args=(), answer=None):
        """Run `push` with plugins mocked; return (exit code, client, RepositoryPlugin)."""
        (tmp_path / ".git").mkdir()
        mock_client = MagicMock()
        mock_client.transport = mock_transport
        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "push",
                str(tmp_path),
                "alice/my-repo",
                *extra_args,
            ],
        ):
            with (
                patch("gh_safe_repo.commands.create.build_context") as mock_ctx,
                patch(
                    "gh_safe_repo.commands.create.discover_transport", return_value=mock_transport
                ),
                patch("gh_safe_repo.commands.create.check_repo_exists", return_value=False),
                patch(
                    "gh_safe_repo.commands.create.run_preflight_scan_local",
                    return_value=ScanDecision(proceed=True),
                ),
                patch("gh_safe_repo.commands.create.RepositoryPlugin") as MockRepo,
                patch("gh_safe_repo.commands.create.ActionsPlugin"),
                patch("gh_safe_repo.commands.create.BranchProtectionPlugin"),
                patch("gh_safe_repo.commands.create.SecurityPlugin"),
                patch("gh_safe_repo.commands.create.TagProtectionPlugin"),
                patch("builtins.input", return_value=answer or ""),
            ):
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="alice",
                    user="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                with pytest.raises(SystemExit) as exc_info:
                    main()
        return exc_info.value.code, mock_client, MockRepo

    def test_preflight_checks_against_api_user(self, tmp_path):
        """#121: the SSH identity check compares with the token's account."""
        mock_transport = MagicMock()
        self._run_local_create(tmp_path, mock_transport, extra_args=["--yes"])
        mock_transport.preflight.assert_called_once_with(
            expected_user="alice",
            target="alice/my-repo",
        )

    def test_ssh_identity_mismatch_aborts_before_repo_creation(self, tmp_path, capsys):
        """A key for another account fails at preflight: exit 1, no repo."""
        transport = GitTransport(protocol="ssh", source_dir=str(tmp_path))
        with patch(
            "gh_safe_repo.git_transport.GitTransport.run",
            return_value=MagicMock(
                returncode=1,
                stdout="",
                stderr="Hi bob! You've successfully authenticated, but GitHub does "
                "not provide shell access.",
            ),
        ):
            code, mock_client, MockRepo = self._run_local_create(
                tmp_path,
                transport,
                extra_args=["--yes"],
            )
        assert code == 1
        MockRepo.return_value.apply.assert_not_called()
        mock_client.push_local.assert_not_called()
        err = capsys.readouterr().err
        assert "The SSH key for bob cannot push to alice/my-repo. Nothing was created." in err

    def test_credential_failure_aborts_before_repo_creation(self, tmp_path):
        """When pushing and git creds are missing, the run must fail
        BEFORE any API call — otherwise we leave an empty repo behind."""
        mock_transport = MagicMock()
        mock_transport.preflight.side_effect = AuthError(
            "SSH authentication to git@github.com failed."
        )
        code, mock_client, MockRepo = self._run_local_create(
            tmp_path,
            mock_transport,
            extra_args=["--yes"],
        )

        assert code == 1
        mock_transport.preflight.assert_called_once()
        # Critical: no repo creation API call was made
        MockRepo.return_value.apply.assert_not_called()
        mock_client.push_local.assert_not_called()

    def test_credential_preflight_runs_after_confirmation(self, tmp_path):
        """#79: a security-key touch is not durable, so the preflight runs
        after the prompt, right before creation. Declining never probes."""
        mock_transport = MagicMock()
        code, _, MockRepo = self._run_local_create(tmp_path, mock_transport, answer="n")

        assert code == 0
        mock_transport.preflight.assert_not_called()
        MockRepo.return_value.apply.assert_not_called()

    def test_credential_check_skipped_when_no_push_needed(self):
        """`new` (not push/copy) doesn't push, so don't probe creds."""
        mock_client = MagicMock()
        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "new",
                "alice/my-repo",
                "--dry-run",
            ],
        ):
            with (
                patch("gh_safe_repo.commands.create.build_context") as mock_ctx,
                patch("gh_safe_repo.commands.create.discover_transport") as mock_discover,
            ):
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                try:
                    main()
                except SystemExit:
                    pass
        mock_discover.assert_not_called()

    def test_credential_check_skipped_in_dry_run(self, tmp_path):
        """--dry-run makes zero external calls; credential probe is also skipped."""
        (tmp_path / ".git").mkdir()
        mock_client = MagicMock()
        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "push",
                str(tmp_path),
                "alice/my-repo",
                "--dry-run",
            ],
        ):
            with (
                patch("gh_safe_repo.commands.create.build_context") as mock_ctx,
                patch("gh_safe_repo.commands.create.discover_transport") as mock_discover,
            ):
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                try:
                    main()
                except SystemExit:
                    pass
        mock_discover.assert_not_called()

    def test_push_local_called_with_canonical_owner(self, tmp_path):
        """Direct coverage: client.push_local must receive ctx.owner, not the typed owner.

        This was the actual bug — a typed lowercase owner produced a redirected
        push URL, which GitHub rejects for repos containing workflow files.
        """
        (tmp_path / ".git").mkdir()
        mock_client = MagicMock()
        mock_client.check_repo_exists.return_value = False
        # Successful repo create response
        mock_client.call_json.return_value = {"default_branch": "main"}

        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "push",
                str(tmp_path),
                "ariesq/my-repo",
                "--yes",
            ],
        ):
            with (
                patch("gh_safe_repo.commands.create.build_context") as mock_ctx,
                patch("gh_safe_repo.commands.create.discover_transport"),
                patch("gh_safe_repo.commands.create.check_repo_exists", return_value=False),
                patch(
                    "gh_safe_repo.commands.create.run_preflight_scan_local",
                    return_value=ScanDecision(proceed=True),
                ),
                patch("gh_safe_repo.commands.create.RepositoryPlugin") as MockRepo,
                patch("gh_safe_repo.commands.create.ActionsPlugin"),
                patch("gh_safe_repo.commands.create.BranchProtectionPlugin"),
                patch("gh_safe_repo.commands.create.SecurityPlugin"),
                patch("gh_safe_repo.commands.create.TagProtectionPlugin"),
            ):
                MockRepo.return_value = MagicMock(created_default_branch="main")
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="AriESQ",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                try:
                    main()
                except SystemExit:
                    pass

        mock_client.push_local.assert_called_once()
        call_owner = mock_client.push_local.call_args[0][1]
        assert call_owner == "AriESQ"

    def _run_create_with_failed_push(self, argv, fail_attr, capsys):
        """Run create with push_local/copy_repo raising; return (exit code, stderr, bp mock)."""
        mock_client = MagicMock()
        getattr(mock_client, fail_attr).side_effect = APIError(
            "git push failed to git@github.com:AriESQ/my-repo.git: "
            'sign_and_send_pubkey: signing failed for ED25519-SK "/k": invalid format\n'
            "git@github.com: Permission denied (publickey)."
        )
        with (
            patch("sys.argv", ["gh-safe-repo", *argv, "--yes"]),
            patch("gh_safe_repo.commands.create.build_context") as mock_ctx,
            patch("gh_safe_repo.commands.create.discover_transport") as mock_discover,
            patch(
                "gh_safe_repo.commands.create.check_repo_exists",
                side_effect=lambda c, o, r: r == "src",
            ),
            patch(
                "gh_safe_repo.commands.create.run_preflight_scan_local",
                return_value=ScanDecision(proceed=True),
            ),
            patch(
                "gh_safe_repo.commands.create.run_preflight_scan",
                return_value=ScanDecision(proceed=True),
            ),
            patch("gh_safe_repo.commands.create.RepositoryPlugin") as MockRepo,
            patch("gh_safe_repo.commands.create.ActionsPlugin"),
            patch("gh_safe_repo.commands.create.BranchProtectionPlugin") as MockBP,
            patch("gh_safe_repo.commands.create.SecurityPlugin"),
            patch("gh_safe_repo.commands.create.TagProtectionPlugin"),
            patch("gh_safe_repo.commands.create.print_success") as mock_success,
        ):
            mock_discover.return_value.persistent_url.side_effect = (
                lambda o, r: f"git@github.com:{o}/{r}.git"
            )
            MockRepo.return_value = MagicMock(created_default_branch="main")
            mock_ctx.return_value = MagicMock(
                client=mock_client,
                owner="AriESQ",
                plan_name="free",
                is_paid_plan=False,
                config=make_config(),
            )
            with pytest.raises(SystemExit) as exc:
                main()
        mock_success.assert_not_called()
        return exc.value.code, capsys.readouterr().err, MockBP.return_value

    def test_failed_local_push_exits_1_with_recovery(self, tmp_path, capsys):
        """#79: a failed push is fatal, not a warning followed by a success banner."""
        subprocess.run(["git", "init", "-q", "-b", "dev", str(tmp_path)], check=True)
        git_first_commit(tmp_path)
        code, err, bp = self._run_create_with_failed_push(
            ["push", str(tmp_path), "ariesq/my-repo"],
            "push_local",
            capsys,
        )
        assert code == 1
        assert "git remote add origin git@github.com:AriESQ/my-repo.git" in err
        assert "git push -u origin dev:dev" in err
        assert "gh-safe-repo fix AriESQ/my-repo --yes" in err
        assert "security key did not confirm" in err
        bp.apply.assert_not_called()

    def test_failed_local_push_detached_head_recovery(self, tmp_path, capsys):
        repo = str(tmp_path)
        git = [
            "git",
            "-C",
            repo,
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "-c",
            "commit.gpgsign=false",
        ]
        subprocess.run(["git", "init", "-q", repo], check=True)
        subprocess.run(git + ["commit", "-q", "--allow-empty", "-m", "x"], check=True)
        subprocess.run(git + ["checkout", "-q", "--detach"], check=True)
        code, err, _ = self._run_create_with_failed_push(
            ["push", repo, "ariesq/my-repo"],
            "push_local",
            capsys,
        )
        assert code == 1
        assert "git push origin --all" in err

    def test_failed_from_copy_exits_1_with_recovery(self, capsys):
        code, err, _ = self._run_create_with_failed_push(
            ["copy", "ariesq/src", "ariesq/my-repo"],
            "copy_repo",
            capsys,
        )
        assert code == 1
        # #171: the printed recovery is the bare clone + one explicit-refspec
        # push that copy itself runs; `--mirror` hits GitHub's hidden refs.
        assert "  git clone --bare git@github.com:ariesq/src.git my-repo.git\n" in err
        assert (
            "  git -C my-repo.git push git@github.com:AriESQ/my-repo.git "
            "'refs/heads/*:refs/heads/*' 'refs/tags/*:refs/tags/*'\n"
        ) in err
        assert "--mirror" not in err
        assert "gh-safe-repo fix AriESQ/my-repo --yes" in err
        # Some refs may have landed before the failure: never claim "empty".
        assert "is empty" not in err
        assert "may be empty or hold only some branches and tags" in err

    def test_from_scan_clone_publickey_names_ssh_config_dir(self, capsys):
        """#100: a `mirror` clone that fails with a plain publickey error says
        where the SSH settings were read from, before anything is created."""
        mock_client = MagicMock()
        transport = GitTransport(
            protocol="ssh",
            source_dir="/tmp/elsewhere",
            ssh_command=None,
            has_credential_helper=False,
        )
        with (
            patch("sys.argv", ["gh-safe-repo", "copy", "ariesq/src", "ariesq/my-repo", "--yes"]),
            patch("gh_safe_repo.commands.create.build_context") as mock_ctx,
            patch("gh_safe_repo.commands.create.discover_transport", return_value=transport),
            patch(
                "gh_safe_repo.commands.create.check_repo_exists",
                side_effect=lambda c, o, r: r == "src",
            ),
            patch(
                "gh_safe_repo.commands.create.run_preflight_scan",
                side_effect=APIError(
                    "git clone (scan) failed for git@github.com:AriESQ/src.git: "
                    "git@github.com: Permission denied (publickey)."
                ),
            ),
            patch("gh_safe_repo.commands.create.RepositoryPlugin") as MockRepo,
        ):
            mock_ctx.return_value = MagicMock(
                client=mock_client,
                owner="AriESQ",
                plan_name="free",
                is_paid_plan=False,
                config=make_config(),
            )
            with pytest.raises(SystemExit) as exc:
                main()
        err = capsys.readouterr().err
        assert exc.value.code == 1
        assert "Likely cause:" in err and "/tmp/elsewhere" in err
        assert "core.sshCommand: not set" in err
        MockRepo.return_value.apply.assert_not_called()

    def test_plugins_constructed_with_canonical_owner(self, tmp_path):
        """Plugin constructors must receive the canonical owner for API paths."""
        mock_client = MagicMock()

        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "new",
                "ariesq/my-repo",
                "--dry-run",
            ],
        ):
            with (
                patch("gh_safe_repo.commands.create.build_context") as mock_ctx,
                patch("gh_safe_repo.commands.create.RepositoryPlugin") as MockRepo,
                patch("gh_safe_repo.commands.create.ActionsPlugin") as MockActions,
                patch("gh_safe_repo.commands.create.BranchProtectionPlugin") as MockBP,
                patch("gh_safe_repo.commands.create.SecurityPlugin") as MockSec,
                patch("gh_safe_repo.commands.create.TagProtectionPlugin") as MockTag,
            ):
                for M in (MockRepo, MockActions, MockBP, MockSec, MockTag):
                    M.return_value = MagicMock()
                    M.return_value.plan.return_value = Plan()
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="AriESQ",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                try:
                    main()
                except SystemExit:
                    pass

        for M in (MockRepo, MockActions, MockBP, MockSec, MockTag):
            assert (
                M.call_args[0][1] == "AriESQ"
            ), f"{M} called with non-canonical owner: {M.call_args}"

    def test_uses_canonical_owner_casing_in_plan(self, capsys):
        """User types 'ariesq/repo' but ctx.owner is 'AriESQ' — plan must show canonical casing.

        Git push URLs are case-sensitive; redirected pushes are rejected for workflow files.
        """
        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "new",
                "ariesq/my-repo",
                "--dry-run",
            ],
        ):
            with patch("gh_safe_repo.commands.create.build_context") as mock_ctx:
                mock_ctx.return_value = MagicMock(
                    client=MagicMock(),
                    owner="AriESQ",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                with pytest.raises(SystemExit) as exc_info:
                    main()
        assert exc_info.value.code == 0
        out = capsys.readouterr().out
        assert "AriESQ/my-repo" in out
        assert "ariesq/my-repo" not in out


class TestFixFlagValidation:
    def test_bare_repo_name_exits(self):
        with patch("sys.argv", ["gh-safe-repo", "fix", "my-repo"]):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 2

    def test_no_admin_permission_exits(self, capsys):
        """fix should reject repos where the user lacks admin permissions."""
        with patch("sys.argv", ["gh-safe-repo", "fix", "some-org/some-repo", "--dry-run"]):
            with patch("gh_safe_repo.commands.fix.build_context") as mock_ctx:
                mock_client = MagicMock()
                mock_client.get_repo_data.return_value = {
                    "id": 123,
                    "full_name": "some-org/some-repo",
                    "owner": {"login": "some-org", "type": "Organization"},
                    "private": False,
                    "default_branch": "main",
                    "permissions": {"admin": False, "push": True, "pull": True},
                }
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="acct-b",
                    plan_name="free",
                    is_paid_plan=False,
                    config=MagicMock(),
                    token_label="The GH CLI token",
                )
                with pytest.raises(SystemExit) as exc_info:
                    main()
                assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert err.strip().endswith(
            "Error: The GH CLI token for acct-b does not have admin access "
            "to some-org/some-repo."
        )

    @pytest.mark.parametrize("label", ["The GH CLI token", "$GITHUB_TOKEN"])
    def test_404_names_the_token_and_account(self, capsys, label):
        """#179: a 404 is "cannot access", naming the token and its account;
        no remedy, and no lookup of other accounts."""
        with patch("sys.argv", ["gh-safe-repo", "fix", "acct-a/private-repo", "--dry-run"]):
            with patch("gh_safe_repo.commands.fix.build_context") as mock_ctx:
                mock_client = MagicMock()
                mock_client.get_repo_data.side_effect = APIError(
                    "GET /repos/acct-a/private-repo returned 404", status_code=404
                )
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="acct-b",
                    plan_name="free",
                    is_paid_plan=False,
                    config=MagicMock(),
                    token_label=label,
                )
                with pytest.raises(SystemExit) as exc_info:
                    main()
                assert exc_info.value.code == 1
        err = capsys.readouterr().err
        assert err.strip() == (f"Error: {label} for acct-b cannot access acct-a/private-repo.")

    def test_plugins_constructed_with_canonical_owner(self):
        """fix plugins must receive the canonical owner derived from repo_data."""
        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "fix",
                "some-org/some-repo",
                "--dry-run",
            ],
        ):
            with (
                patch("gh_safe_repo.commands.fix.build_context") as mock_ctx,
                patch("gh_safe_repo.commands.fix.RepositoryPlugin") as MockRepo,
                patch("gh_safe_repo.commands.fix.ActionsPlugin") as MockActions,
                patch("gh_safe_repo.commands.fix.BranchProtectionPlugin") as MockBP,
                patch("gh_safe_repo.commands.fix.SecurityPlugin") as MockSec,
                patch("gh_safe_repo.commands.fix.TagProtectionPlugin") as MockTag,
                patch("gh_safe_repo.commands.fix.ReleasesPlugin") as MockRel,
            ):
                for M in (MockRepo, MockActions, MockBP, MockSec, MockTag, MockRel):
                    M.return_value = MagicMock()
                    M.return_value.plan.return_value = Plan()
                    M.return_value.fetch_current_state.return_value = {}
                mock_client = MagicMock()
                mock_client.get_repo_data.return_value = {
                    "id": 123,
                    "full_name": "Some-Org/Some-Repo",
                    "name": "Some-Repo",
                    "owner": {"login": "Some-Org", "type": "Organization"},
                    "private": False,
                    "default_branch": "main",
                    "permissions": {"admin": True, "push": True, "pull": True},
                }
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="myuser",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                try:
                    main()
                except SystemExit:
                    pass

        for M in (MockRepo, MockActions, MockBP, MockSec, MockTag, MockRel):
            args_, _kw = M.call_args
            assert (
                args_[1] == "Some-Org" and args_[2] == "Some-Repo"
            ), f"{M} called with non-canonical owner/repo: {args_}"

    def test_uses_canonical_owner_casing_from_repo_data(self, capsys):
        """fix should canonicalize owner/repo casing from the GET /repos response.

        `fix` accepts org/collaborator repos, so it cannot use ctx.owner — it must
        derive canonical casing from repo_data['owner']['login'] and repo_data['name'].
        """
        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "fix",
                "some-org/some-repo",
                "--dry-run",
            ],
        ):
            with patch("gh_safe_repo.commands.fix.build_context") as mock_ctx:
                mock_client = MagicMock()
                mock_client.get_repo_data.return_value = {
                    "id": 123,
                    "full_name": "Some-Org/Some-Repo",
                    "name": "Some-Repo",
                    "owner": {"login": "Some-Org", "type": "Organization"},
                    "private": False,
                    "default_branch": "main",
                    "permissions": {"admin": True, "push": True, "pull": True},
                }
                mock_client.call_api.return_value = (200, "{}")
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="myuser",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                try:
                    main()
                except SystemExit:
                    pass
        out = capsys.readouterr().out
        assert "Some-Org/Some-Repo" in out
        assert "some-org/some-repo" not in out

    def test_admin_permission_proceeds(self):
        """fix should allow repos where the user has admin permissions (no exit at permission check)."""
        with patch("sys.argv", ["gh-safe-repo", "fix", "some-org/some-repo", "--dry-run"]):
            with patch("gh_safe_repo.commands.fix.build_context") as mock_ctx:
                mock_client = MagicMock()
                mock_client.get_repo_data.return_value = {
                    "id": 123,
                    "full_name": "some-org/some-repo",
                    "owner": {"login": "some-org", "type": "Organization"},
                    "private": False,
                    "default_branch": "main",
                    "permissions": {"admin": True, "push": True, "pull": True},
                }
                # call_api returns (status, body) tuples
                mock_client.call_api.return_value = (200, "{}")
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="myuser",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                # Should proceed past the permission check (may exit 0 from dry-run
                # or raise elsewhere — the point is it does NOT exit 1 for permissions)
                try:
                    main()
                except SystemExit as e:
                    assert e.code != 1, "Should not exit 1 — admin permission is granted"


class TestNoSubcommand:
    def test_no_args_exits(self):
        with patch("sys.argv", ["gh-safe-repo"]):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 2


class TestGlobalOptionPosition:
    """--config and --debug are accepted on either side of the command.

    They are registered on the top-level parser *and* on every subparser; the
    subparser copies use default=SUPPRESS so an unused default cannot wipe out
    a value parsed before the command.
    """

    @pytest.mark.parametrize(
        "argv",
        [
            ["--debug", "scan", "./src"],
            ["scan", "--debug", "./src"],
            ["scan", "./src", "--debug"],
        ],
    )
    def test_debug_accepted_in_any_position(self, argv):
        args = build_parser().parse_args(argv)
        assert args.debug is True

    @pytest.mark.parametrize(
        "argv",
        [
            ["--config", "a.ini", "scan", "./src"],
            ["scan", "--config", "a.ini", "./src"],
        ],
    )
    def test_config_accepted_in_any_position(self, argv):
        args = build_parser().parse_args(argv)
        assert args.config == "a.ini"

    @pytest.mark.parametrize(
        "command,rest",
        [
            ("new", ["alice/repo"]),
            ("push", [".", "alice/repo"]),
            ("copy", ["bob/src", "alice/repo"]),
            ("audit", ["alice/repo"]),
            ("fix", ["alice/repo"]),
            ("scan", []),
        ],
    )
    def test_defaults_present_for_every_command(self, command, rest):
        """SUPPRESS on the subparsers must not leave the attributes missing."""
        args = build_parser().parse_args([command, *rest])
        assert args.debug is False
        assert args.config is None
        assert args.no_config is False

    def test_config_requires_a_value(self, capsys):
        with pytest.raises(SystemExit) as exc_info:
            build_parser().parse_args(["scan", "./src", "--config"])
        assert exc_info.value.code == 2
        assert "expected one argument" in capsys.readouterr().err

    @pytest.mark.parametrize(
        "argv",
        [
            ["--no-config", "scan", "./src"],
            ["scan", "./src", "--no-config"],
        ],
    )
    def test_no_config_accepted_in_any_position(self, argv):
        args = build_parser().parse_args(argv)
        assert args.no_config is True
        assert args.config is None

    def test_no_config_resolves_to_defaults_sentinel(self):
        from gh_safe_repo.commands._common import resolve_config_arg

        args = build_parser().parse_args(["scan", "./src", "--no-config"])
        assert resolve_config_arg(args) == ""
        assert args.config == ""

    def test_config_and_no_config_together_exit_2(self, capsys):
        with patch("sys.argv", ["gh-safe-repo", "scan", ".", "--config", "a.ini", "--no-config"]):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 2
        assert "mutually exclusive" in capsys.readouterr().err

    def test_command_side_value_wins_over_global(self):
        args = build_parser().parse_args(
            ["--config", "a.ini", "scan", "./src", "--config", "b.ini"]
        )
        assert args.config == "b.ini"


class TestFormatPlanJson:
    def _make_plan(self):
        plan = Plan()
        plan.add(Change(type=ChangeType.ADD, category=ChangeCategory.REPO, key="private", new=True))
        plan.add(
            Change(
                type=ChangeType.UPDATE,
                category=ChangeCategory.ACTIONS,
                key="permissions",
                old="all",
                new="none",
            )
        )
        plan.add(
            Change(
                type=ChangeType.DELETE, category=ChangeCategory.SECURITY, key="auto_fix", old=True
            )
        )
        plan.add(
            Change(
                type=ChangeType.SKIP,
                category=ChangeCategory.SECURITY,
                key="dependabot",
                reason="Requires paid plan",
            )
        )
        return plan

    def test_output_is_valid_json(self):
        plan = self._make_plan()
        result = json.loads(format_plan_json(plan))
        assert isinstance(result, dict)

    def test_all_four_change_types_present(self):
        plan = self._make_plan()
        result = json.loads(format_plan_json(plan))
        types = {c["type"] for c in result["changes"]}
        assert types == {"add", "update", "delete", "skip"}

    def test_boolean_values_not_serialised_as_strings(self):
        plan = Plan()
        plan.add(Change(type=ChangeType.ADD, category=ChangeCategory.REPO, key="private", new=True))
        result = json.loads(format_plan_json(plan))
        assert result["changes"][0]["new"] is True

    def test_none_values_serialise_as_null(self):
        plan = Plan()
        plan.add(Change(type=ChangeType.ADD, category=ChangeCategory.REPO, key="private", new=True))
        result = json.loads(format_plan_json(plan))
        assert result["changes"][0]["old"] is None
        assert result["changes"][0]["reason"] is None

    def test_summary_counts_match_count_by_type(self):
        plan = self._make_plan()
        result = json.loads(format_plan_json(plan))
        expected = {t.value: n for t, n in plan.count_by_type().items()}
        assert result["summary"] == expected

    def test_skip_change_includes_reason(self):
        plan = Plan()
        plan.add(
            Change(
                type=ChangeType.SKIP,
                category=ChangeCategory.SECURITY,
                key="dependabot",
                reason="Requires paid plan",
            )
        )
        result = json.loads(format_plan_json(plan))
        assert result["changes"][0]["reason"] == "Requires paid plan"

    def test_summary_omits_absent_change_types(self):
        plan = Plan()
        plan.add(Change(type=ChangeType.ADD, category=ChangeCategory.REPO, key="private", new=True))
        result = json.loads(format_plan_json(plan))
        assert "delete" not in result["summary"]
        assert "skip" not in result["summary"]
        assert result["summary"]["add"] == 1


class TestScannerDescriptionInPlan:
    """Scanner description appears in the SCAN change's new field."""

    def _make_mock_client(self):
        mock_client = MagicMock()
        mock_client.get_owner.return_value = "alice"
        mock_client.get_plan_name.return_value = "free"
        mock_client.repo_path.return_value = "/repos/alice/my-public-repo"
        mock_client.call_api.return_value = (404, {})  # repo doesn't exist
        return mock_client

    def test_scan_plan_entry_includes_scanner_description(self, capsys):
        with patch(
            "sys.argv",
            [
                "gh-safe-repo",
                "copy",
                "alice/my-private-repo",
                "alice/my-public-repo",
                "--public",
                "--dry-run",
            ],
        ):
            with patch("gh_safe_repo.commands.create.build_context") as mock_ctx:
                mock_client = self._make_mock_client()
                mock_ctx.return_value = MagicMock(
                    client=mock_client,
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config({("repo", "private"): "false"}),
                )

                # Patch plugin plan() calls to return empty plans
                with (
                    patch("gh_safe_repo.commands.create.RepositoryPlugin") as MockRepo,
                    patch("gh_safe_repo.commands.create.ActionsPlugin") as MockActions,
                    patch("gh_safe_repo.commands.create.BranchProtectionPlugin") as MockBP,
                    patch("gh_safe_repo.commands.create.SecurityPlugin") as MockSec,
                    patch("gh_safe_repo.commands.create.TagProtectionPlugin") as MockTag,
                ):

                    for MockPlugin in (MockRepo, MockActions, MockBP, MockSec, MockTag):
                        instance = MockPlugin.return_value
                        instance.plan.return_value = Plan()

                    # Force scanner to report "regex only"
                    original_init = SecurityScanner.__init__

                    def patched_init(self_inner, config, debug=False, **kw):
                        original_init(self_inner, config, debug=debug, **kw)
                        self_inner._discovery = {"method": "none"}

                    with patch.object(SecurityScanner, "__init__", patched_init):
                        with pytest.raises(SystemExit):
                            main()

        captured = capsys.readouterr()
        assert "regex only" in captured.out


class TestNoDeadFlags:
    """Every optional CLI flag must be referenced in its command's run() function.

    This prevents flags that are accepted by argparse but silently ignored
    at runtime (e.g. --json was once accepted by 'scan' but never read).
    """

    @pytest.mark.parametrize(
        "cmd_module", [create, push, copy, audit, fix, scan], ids=lambda m: m.NAME
    )
    def test_all_flags_referenced_in_run(self, cmd_module):
        import argparse
        import inspect

        parser = argparse.ArgumentParser()
        cmd_module.add_arguments(parser)

        optional_dests = {a.dest for a in parser._actions if a.option_strings and a.dest != "help"}

        # Source of run() plus any helper that accepts the args namespace
        # (e.g. build_context reads args.config and args.debug on behalf of
        # create/fix), followed into the module each such helper lives in,
        # so thin verbs (push/copy → create.run, audit → fix.run) are
        # credited with what their engine reads.
        def args_callables(module):
            for obj in vars(module).values():
                if not callable(obj):
                    continue
                try:
                    if "args" in inspect.signature(obj).parameters:
                        yield obj
                except (ValueError, TypeError):
                    pass

        seen_modules, seen_objs, queue = set(), set(), [cmd_module]
        source = ""
        while queue:
            module = queue.pop()
            if module in seen_modules:
                continue
            seen_modules.add(module)
            for obj in args_callables(module):
                if obj in seen_objs:
                    continue
                seen_objs.add(obj)
                try:
                    source += inspect.getsource(obj)
                except (OSError, TypeError):  # typing aliases, builtins
                    continue
                defining = inspect.getmodule(obj)
                if defining is not None and defining.__name__.startswith("gh_safe_repo."):
                    queue.append(defining)

        for dest in optional_dests:
            assert f"args.{dest}" in source, (
                f"{cmd_module.NAME}: --{dest.replace('_', '-')} is accepted "
                f"by the parser but never referenced as args.{dest} in run()"
            )


class TestScanSkippedDirsWarning:
    """scan command warns when SKIP_DIRS subdirectories were present but not scanned."""

    def test_skipped_dirs_warning_printed_to_stdout(self, tmp_path, capsys):
        node_modules = tmp_path / "node_modules"
        node_modules.mkdir()
        (node_modules / "index.js").write_text("hello")

        with patch("sys.argv", ["gh-safe-repo", "scan", str(tmp_path)]):
            with pytest.raises(SystemExit):
                main()

        captured = capsys.readouterr()
        assert "skipped during scan" in captured.out
        assert "node_modules" in captured.out

    def test_no_warning_when_no_skip_dirs_present(self, tmp_path, capsys):
        (tmp_path / "main.py").write_text("print('hello')")

        with patch("sys.argv", ["gh-safe-repo", "scan", str(tmp_path)]):
            with pytest.raises(SystemExit):
                main()

        captured = capsys.readouterr()
        assert "skipped during scan" not in captured.out


class TestScanJson:
    """`scan --json` emits machine-readable findings on stdout, prose on stderr."""

    def test_clean_scan_emits_empty_findings_and_exits_zero(self, tmp_path, capsys):
        (tmp_path / "main.py").write_text("print('hello')")

        with patch("sys.argv", ["gh-safe-repo", "scan", str(tmp_path), "--json"]):
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert payload["findings"] == []
        assert payload["summary"] == {"critical": 0, "warning": 0, "info": 0}
        assert payload["skipped_committed_dirs"] == []
        # Human-facing progress must not pollute stdout.
        assert "Scanning" not in captured.out
        assert "Scanning" in captured.err

    def test_unknown_config_entry_warns_on_stderr_only(self, tmp_path, capsys):
        ini = tmp_path / "custom.ini"
        ini.write_text("[nonsense\x1b]\n")
        source = tmp_path / "src"
        source.mkdir()

        argv = ["gh-safe-repo", "--config", str(ini), "scan", str(source), "--json"]
        with patch("sys.argv", argv):
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 0
        captured = capsys.readouterr()
        assert json.loads(captured.out)["findings"] == []
        assert "unknown section [nonsense\\x1b], ignored" in captured.err
        assert "\x1b]" not in captured.err

    def test_critical_finding_is_serialised_and_exits_one(self, tmp_path, capsys):
        (tmp_path / "CLAUDE.md").write_text("internal notes")

        with patch("sys.argv", ["gh-safe-repo", "scan", str(tmp_path), "--json"]):
            with pytest.raises(SystemExit) as exc_info:
                main()

        assert exc_info.value.code == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"]["critical"] >= 1
        finding = payload["findings"][0]
        assert finding["severity"] == "critical"
        assert set(finding) == {
            "severity",
            "category",
            "file_path",
            "line_number",
            "rule",
            "match",
            "commit",
            "timestamp",
        }

    def test_skipped_dirs_reported_in_json(self, tmp_path, capsys):
        node_modules = tmp_path / "node_modules"
        node_modules.mkdir()
        (node_modules / "index.js").write_text("hello")

        with patch("sys.argv", ["gh-safe-repo", "scan", str(tmp_path), "--json"]):
            with pytest.raises(SystemExit):
                main()

        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert "node_modules" in payload["skipped_committed_dirs"]
        assert "skipped during scan" in captured.err


def _write_scan_config(tmp_path, mode):
    cfg = tmp_path.parent / f"{tmp_path.name}-{mode}.ini"
    cfg.write_text(f"[pre_flight_scan]\ntrufflehog_mode = {mode}\n")
    return str(cfg)


class TestScanEngine:
    """`scan` reports the engine that ran; explicit modes may not fall back (#77)."""

    def _run_scan(self, tmp_path, mode, *extra, native=None, runtime=None):
        argv = [
            "gh-safe-repo",
            "scan",
            str(tmp_path),
            *extra,
            "--config",
            _write_scan_config(tmp_path, mode),
        ]
        with (
            patch("sys.argv", argv),
            patch.object(SecurityScanner, "_detect_native", return_value=native),
            patch.object(SecurityScanner, "_detect_container_runtime", return_value=runtime),
        ):
            with pytest.raises(SystemExit) as exc_info:
                main()
        return exc_info.value.code

    def test_json_engine_key_off(self, tmp_path, capsys):
        (tmp_path / "main.py").write_text("print('hello')")
        code = self._run_scan(tmp_path, "off", "--json")
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["engine"] == {
            "configured": "off",
            "used": "regex",
            "fell_back": False,
            "error": None,
        }
        # Existing keys unchanged.
        assert {"findings", "summary", "skipped_committed_dirs"} <= set(payload)

    def test_json_auto_fallback_reported_and_exits_zero(self, tmp_path, capsys):
        (tmp_path / "main.py").write_text("print('hello')")
        code = self._run_scan(tmp_path, "auto", "--json")
        assert code == 0
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert payload["engine"] == {
            "configured": "auto",
            "used": "regex",
            "fell_back": True,
            "error": None,
        }
        assert "Scan engine: regex (fell back" in captured.err

    def test_json_native_success(self, tmp_path, capsys):
        (tmp_path / "main.py").write_text("print('hello')")
        proc = MagicMock(communicate=MagicMock(return_value=("", "")), returncode=0)
        with patch("subprocess.Popen", return_value=proc):
            code = self._run_scan(tmp_path, "native", "--json", native="3.93.4")
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["engine"] == {
            "configured": "native",
            "used": "trufflehog-native",
            "fell_back": False,
            "error": None,
        }

    def test_explicit_native_fallback_exits_one_with_json(self, tmp_path, capsys):
        (tmp_path / "main.py").write_text("print('hello')")
        code = self._run_scan(tmp_path, "native", "--json")
        assert code == 1
        captured = capsys.readouterr()
        payload = json.loads(captured.out)  # stdout is still a valid document
        assert payload["engine"]["fell_back"] is True
        assert "does not count as clean" in payload["engine"]["error"]
        assert payload["summary"]["critical"] == 0
        assert "trufflehog_mode = native" in captured.err
        assert "not found on PATH" in captured.err

    def test_explicit_docker_fallback_exits_one_human(self, tmp_path, capsys):
        (tmp_path / "main.py").write_text("print('hello')")
        code = self._run_scan(tmp_path, "docker")
        assert code == 1
        captured = capsys.readouterr()
        assert "Scan engine: regex only (truffleHog failed" in captured.out
        assert "this scan is incomplete" in captured.out
        assert "No issues found." not in captured.out
        assert "trufflehog_mode = docker" in captured.err
        assert "no container runtime" in captured.err


class TestCreatePreflightEngine:
    """push: explicit-mode fallback exits 1 before anything is created."""

    def _run_create(self, tmp_path, mode, extra_argv=()):
        src = tmp_path / "src"
        src.mkdir()
        (src / ".git").mkdir()
        (src / "main.py").write_text("print('hello')")
        mock_client = MagicMock()
        config = make_config({("pre_flight_scan", "trufflehog_mode"): mode})
        argv = ["gh-safe-repo", "push", str(src), "alice/my-repo", "--yes", *extra_argv]
        with (
            patch("sys.argv", argv),
            patch("gh_safe_repo.commands.create.build_context") as mock_ctx,
            patch("gh_safe_repo.commands.create.discover_transport") as mock_discover,
            patch("gh_safe_repo.commands.create.check_repo_exists", return_value=False),
            patch.object(SecurityScanner, "_detect_native", return_value=None),
            patch.object(SecurityScanner, "_detect_container_runtime", return_value=None),
            patch("gh_safe_repo.commands.create.RepositoryPlugin") as MockRepo,
        ):
            mock_ctx.return_value = MagicMock(
                client=mock_client,
                owner="alice",
                plan_name="free",
                is_paid_plan=False,
                config=config,
            )
            with pytest.raises(SystemExit) as exc_info:
                main()
            return exc_info.value.code, MockRepo.return_value, mock_discover

    def test_native_fallback_exits_one_without_creating(self, tmp_path, capsys):
        code, repo_plugin, mock_discover = self._run_create(tmp_path, "native")
        assert code == 1
        repo_plugin.apply.assert_not_called()
        mock_discover.return_value.preflight.assert_not_called()
        captured = capsys.readouterr()
        assert "Scan engine: regex only (truffleHog failed" in captured.out
        assert "fell back" not in captured.out
        assert "trufflehog_mode = native" in captured.err
        assert "Nothing was created" in captured.err

    def test_docker_fallback_under_json_keeps_stdout_clean(self, tmp_path, capsys):
        code, repo_plugin, _ = self._run_create(tmp_path, "docker", ["--json"])
        assert code == 1
        repo_plugin.apply.assert_not_called()
        captured = capsys.readouterr()
        # Pre-flight prose goes to stderr under --json.
        assert captured.out == ""
        assert "Running pre-flight security scan" in captured.err
        assert "trufflehog_mode = docker" in captured.err

    def test_auto_fallback_does_not_block(self, tmp_path, capsys):
        from gh_safe_repo.commands._common import run_preflight_scan_local

        (tmp_path / "main.py").write_text("print('hello')")
        config = make_config({("pre_flight_scan", "trufflehog_mode"): "auto"})
        with (
            patch.object(SecurityScanner, "_detect_native", return_value=None),
            patch.object(SecurityScanner, "_detect_container_runtime", return_value=None),
        ):
            decision = run_preflight_scan_local(str(tmp_path), config, yes=True)
        assert decision.proceed is True
        assert "Scan engine: regex (fell back" in capsys.readouterr().out


class TestFormatFindingsJson:
    def _finding(self, severity):
        from gh_safe_repo.security_scanner import Finding, FindingCategory

        return Finding(
            severity=severity,
            category=FindingCategory.SECRET,
            file_path="app/config.py",
            line_number=12,
            rule="AWS Access Key",
            match="[redacted]",
        )

    def test_summary_always_has_all_three_keys(self):
        from gh_safe_repo.security_scanner import Severity

        payload = json.loads(format_findings_json([self._finding(Severity.WARNING)]))
        assert payload["summary"] == {"critical": 0, "warning": 1, "info": 0}

    def test_severity_is_lowercased(self):
        from gh_safe_repo.security_scanner import Severity

        payload = json.loads(format_findings_json([self._finding(Severity.CRITICAL)]))
        assert payload["findings"][0]["severity"] == "critical"
        assert payload["findings"][0]["category"] == "secret"


class TestScanFindingsPrompt:
    """Unattended runs must never silently succeed after aborting (#agent-safety)."""

    def _findings(self, *severities):
        from gh_safe_repo.security_scanner import Finding, FindingCategory

        return [
            Finding(
                severity=s,
                category=FindingCategory.SECRET,
                file_path="a.py",
                line_number=1,
                rule="Generic Secret",
                match="[redacted]",
            )
            for s in severities
        ]

    def _scanner(self):
        scanner = MagicMock()
        scanner.skipped_committed_dirs = []
        return scanner

    def test_no_findings_always_proceeds(self):
        decision = _scan_findings_prompt(self._scanner(), [], make_config())
        assert decision.proceed is True
        assert decision.blocked is False

    def test_yes_accepts_warnings(self):
        from gh_safe_repo.security_scanner import Severity

        decision = _scan_findings_prompt(
            self._scanner(), self._findings(Severity.WARNING), make_config(), yes=True
        )
        assert decision.proceed is True

    def test_yes_blocks_on_criticals(self):
        from gh_safe_repo.security_scanner import Severity

        decision = _scan_findings_prompt(
            self._scanner(), self._findings(Severity.CRITICAL), make_config(), yes=True
        )
        assert decision.proceed is False
        assert decision.blocked is True
        assert "critical" in decision.reason.lower()

    def test_no_tty_without_yes_is_blocked_not_declined(self):
        from gh_safe_repo.security_scanner import Severity

        with patch("sys.stdin.isatty", return_value=False):
            decision = _scan_findings_prompt(
                self._scanner(), self._findings(Severity.WARNING), make_config()
            )
        assert decision.proceed is False
        assert decision.blocked is True

    def test_tty_decline_is_not_blocked(self):
        from gh_safe_repo.security_scanner import Severity

        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", return_value="n"),
        ):
            decision = _scan_findings_prompt(
                self._scanner(), self._findings(Severity.CRITICAL), make_config()
            )
        assert decision.proceed is False
        assert decision.blocked is False


class TestCreateAbortsOnScan:
    """create exits 1 (not 0) when a scan blocks it, so callers see the failure."""

    def _run_create(self, tmp_path, decision, extra_argv=()):
        (tmp_path / ".git").mkdir()
        mock_client = MagicMock()
        argv = [
            "gh-safe-repo",
            "push",
            str(tmp_path),
            "alice/my-repo",
            *extra_argv,
        ]
        with (
            patch("sys.argv", argv),
            patch("gh_safe_repo.commands.create.build_context") as mock_ctx,
            patch("gh_safe_repo.commands.create.discover_transport"),
            patch(
                "gh_safe_repo.commands.create.check_repo_exists",
                side_effect=lambda c, o, r: r == "src",
            ),
            patch("gh_safe_repo.commands.create.run_preflight_scan_local", return_value=decision),
            patch("gh_safe_repo.commands.create.RepositoryPlugin") as MockRepo,
        ):
            mock_ctx.return_value = MagicMock(
                client=mock_client,
                owner="alice",
                plan_name="free",
                is_paid_plan=False,
                config=make_config(),
            )
            with pytest.raises(SystemExit) as exc_info:
                main()
            return exc_info.value.code, MockRepo.return_value

    def test_blocked_scan_exits_one_without_creating(self, tmp_path):
        code, repo_plugin = self._run_create(
            tmp_path,
            ScanDecision(proceed=False, blocked=True, reason="Pre-flight scan found criticals"),
            extra_argv=["--yes"],
        )
        assert code == 1
        repo_plugin.apply.assert_not_called()

    def test_user_decline_still_exits_zero(self, tmp_path):
        code, repo_plugin = self._run_create(tmp_path, ScanDecision(proceed=False))
        assert code == 0
        repo_plugin.apply.assert_not_called()


class TestColourDisabled:
    """Output is plain text when stdout is not a terminal or NO_COLOR is set."""

    def test_constants_blank_when_not_a_tty(self):
        # The test suite itself runs with captured (non-tty) stdout.
        from gh_safe_repo.commands import _common

        assert _common._COLOR is False
        assert _common._RESET == ""
        assert _common._c(_common._BOLD, "hi") == "hi"

    def test_plan_table_has_no_escape_codes(self, capsys):
        plan = Plan()
        plan.add(Change(type=ChangeType.ADD, category=ChangeCategory.REPO, key="private", new=True))
        print_plan(plan)
        assert "\033[" not in capsys.readouterr().out


class TestPrintSuccessProtocolOrdering:
    """Success banner orders remote suggestions by the user's git protocol (#19)."""

    def test_https_preference_lists_https_first(self, capsys):
        print_success("octocat", "demo", protocol="https")
        out = capsys.readouterr().out
        assert out.index("HTTPS: git remote add") < out.index("SSH  : git remote add")

    def test_ssh_preference_lists_ssh_first(self, capsys):
        print_success("octocat", "demo", protocol="ssh")
        out = capsys.readouterr().out
        assert out.index("SSH  : git remote add") < out.index("HTTPS: git remote add")

    def test_default_protocol_is_https_first(self, capsys):
        print_success("octocat", "demo")
        out = capsys.readouterr().out
        assert out.index("HTTPS: git remote add") < out.index("SSH  : git remote add")

    def test_local_push_banner_has_no_remote_lines(self, capsys):
        print_success("octocat", "demo", local_push=True, protocol="ssh")
        out = capsys.readouterr().out
        assert "git remote add origin" not in out

    def test_local_push_banner_reports_tracking(self, capsys):
        wiring = LocalWiring(branch="dev", origin=True, tracking=True)
        print_success("octocat", "demo", local_push=True, wiring=wiring)
        out = capsys.readouterr().out
        assert "dev tracks origin/dev" in out
        assert "set-upstream-to" not in out

    def test_local_push_banner_hint_uses_real_branch(self, capsys):
        """#70: the hint must name the branch and work without a fetch."""
        wiring = LocalWiring(branch="dev", origin=True, error="boom")
        print_success("octocat", "demo", local_push=True, wiring=wiring)
        out = capsys.readouterr().out
        assert "git push -u origin dev:dev" in out
        assert "<branch>" not in out
        assert "set-upstream-to" not in out


class TestKeyboardInterrupt:
    def test_ctrl_c_exits_130_without_traceback(self, tmp_path, capsys):
        with (
            patch("sys.argv", ["gh-safe-repo", "scan", str(tmp_path)]),
            patch.object(scan, "run", side_effect=KeyboardInterrupt),
        ):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 130
        assert "Interrupted." in capsys.readouterr().err


class TestLocalBranches:
    """#86: the new repo's default branch is chosen, not just HEAD."""

    @pytest.fixture(autouse=True)
    def _hermetic_git(self, monkeypatch):
        # A developer's global init.defaultBranch would skew the choice.
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    def _repo(self, path, branches, current, init_default=None):
        def git(*a):
            subprocess.run(["git", "-C", str(path), *a], check=True, capture_output=True)

        subprocess.run(["git", "init", "-q", "-b", branches[0], str(path)], check=True)
        git("config", "user.email", "t@example.com")
        git("config", "user.name", "T")
        git("config", "commit.gpgsign", "false")
        if init_default:
            git("config", "init.defaultBranch", init_default)
        git("commit", "-q", "--allow-empty", "-m", "init")
        for b in branches[1:]:
            git("branch", b)
        git("switch", "-q", current)

    def test_prefers_master_over_checked_out_feature(self, tmp_path):
        self._repo(tmp_path, ["master", "feature"], current="feature")
        branches, default = create._local_branches(str(tmp_path))
        assert sorted(branches) == ["feature", "master"]
        assert default == "master"

    def test_prefers_main_over_master(self, tmp_path):
        self._repo(tmp_path, ["master", "main"], current="master")
        assert create._local_branches(str(tmp_path))[1] == "main"

    def test_init_default_branch_wins(self, tmp_path):
        self._repo(tmp_path, ["main", "trunk"], current="main", init_default="trunk")
        assert create._local_branches(str(tmp_path))[1] == "trunk"

    def test_falls_back_to_current_branch(self, tmp_path):
        self._repo(tmp_path, ["dev", "feature"], current="feature")
        assert create._local_branches(str(tmp_path))[1] == "feature"

    def test_not_a_repo(self, tmp_path):
        assert create._local_branches(str(tmp_path)) == ([], None)


class TestFixVerification:
    """`fix` re-reads settings after apply (#77): exit 0/3, JSON, banner."""

    REPO = {
        "id": 1,
        "full_name": "alice/demo",
        "name": "demo",
        "owner": {"login": "alice", "type": "User"},
        "private": False,
        "default_branch": "main",
        "permissions": {"admin": True},
    }

    @staticmethod
    def _plan(*changes):
        p = Plan()
        for c in changes:
            p.add(c)
        return p

    def _ok(self):
        return self._plan(
            Change(
                type=ChangeType.SKIP,
                category=ChangeCategory.SECURITY,
                key="dependabot_alerts",
                reason="Already at desired value",
            )
        )

    def _bad(self):
        return self._plan(
            Change(
                type=ChangeType.UPDATE,
                category=ChangeCategory.SECURITY,
                key="dependabot_alerts",
                old=False,
                new=True,
            )
        )

    def _run(self, post_audits, argv_extra=(), initial=None, apply_error=None):
        """Run `fix alice/demo --yes` with one mocked plugin that has work.

        `post_audits` are what SecurityPlugin's re-audit returns after apply
        (an Exception is raised from fetch_current_state instead). The other
        five plugins plan nothing. Returns (exit_code, security_mock, sleep_mock).
        """
        initial = initial or self._bad()
        names = [
            "RepositoryPlugin",
            "ActionsPlugin",
            "BranchProtectionPlugin",
            "SecurityPlugin",
            "TagProtectionPlugin",
            "ReleasesPlugin",
        ]
        patches = [patch(f"gh_safe_repo.commands.fix.{n}") for n in names]
        mocks = dict(zip(names, (p.start() for p in patches)))
        try:
            for M in mocks.values():
                inst = MagicMock()
                inst.owner, inst.repo = "alice", "demo"
                inst.plan.return_value = Plan()
                inst.fetch_current_state.return_value = {}
                M.return_value = inst
            sec = mocks["SecurityPlugin"].return_value
            fetches, plans = [{}], [initial]  # the planning read
            for a in post_audits:
                if isinstance(a, Exception):
                    fetches.append(a)
                else:
                    fetches.append({})
                    plans.append(a)
            sec.fetch_current_state.side_effect = fetches
            sec.plan.side_effect = plans
            if apply_error is not None:
                for M in mocks.values():
                    M.return_value.apply.side_effect = apply_error

            client = MagicMock()
            client.get_repo_data.return_value = dict(self.REPO)
            argv = ["gh-safe-repo", "fix", "alice/demo", "--yes", *argv_extra]
            with (
                patch("sys.argv", argv),
                patch("gh_safe_repo.commands.fix.build_context") as ctx,
                patch_verify_sleep() as sleep,
            ):
                ctx.return_value = MagicMock(
                    client=client,
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                try:
                    main()
                    code = 0
                except SystemExit as e:
                    code = e.code
            return code, sec, sleep
        finally:
            for p in patches:
                p.stop()

    def test_verified_exits_0_with_green_banner(self, capsys):
        code, sec, sleep = self._run([self._ok()])
        assert code == 0
        out = capsys.readouterr().out
        assert "Verified" in out
        assert "✓ security/dependabot_alerts" in out
        assert "Done" in out and "Done with problems" not in out
        sec.fetch_current_state.assert_called_with(strict=True)
        sleep.assert_not_called()

    def test_setting_that_did_not_stick_exits_3(self, capsys):
        bad = self._bad()
        code, _, sleep = self._run([bad, bad, bad, bad])
        assert code == 3
        out = capsys.readouterr().out
        assert "✗ security/dependabot_alerts" in out
        assert "Done with problems" in out
        assert "gh-safe-repo fix alice/demo --yes" in out
        assert sleep.call_count == 3

    def test_every_apply_failing_is_not_reported_as_success(self, capsys):
        """fix used to print a green "updated successfully" even when every
        apply raised; verification now catches it."""
        bad = self._bad()
        code, _, _ = self._run(
            [bad, bad, bad, bad],
            apply_error=APIError("nope", status_code=422),
        )
        assert code == 3
        captured = capsys.readouterr()
        assert "Some settings failed to apply" in captured.err
        assert "Done with problems" in captured.out

    def test_unreadable_after_retries_warns_and_exits_0(self, capsys):
        err = APIError("GET x returned 403", status_code=403)
        code, _, sleep = self._run([err, err, err, err])
        assert code == 0
        captured = capsys.readouterr()
        assert "? security/dependabot_alerts" in captured.out
        assert "could not be read back" in captured.err
        assert "Done with problems" in captured.out
        assert sleep.call_count == 3

    def test_eventual_consistency_retry_then_ok(self, capsys):
        code, _, sleep = self._run([self._bad(), self._ok()])
        assert code == 0
        assert sleep.call_count == 1

    def test_json_stdout_is_one_document_with_verification(self, capsys):
        code, _, _ = self._run([self._ok()], argv_extra=["--json"])
        assert code == 0
        captured = capsys.readouterr()
        doc = json.loads(captured.out)  # the whole of stdout, nothing else
        assert doc["verification"]["ok"] is True
        assert doc["verification"]["summary"] == {"ok": 1, "mismatch": 0, "unknown": 0}
        (check,) = doc["verification"]["checks"]
        assert check["key"] == "dependabot_alerts" and check["status"] == "ok"
        assert doc["changes"][0]["key"] == "dependabot_alerts"
        # Banner and verification prose went to stderr.
        assert "Done" in captured.err
        assert "Verified" in captured.err

    def test_json_mismatch_exits_3_and_still_prints_document(self, capsys):
        bad = self._bad()
        code, _, _ = self._run([bad, bad, bad, bad], argv_extra=["--json"])
        assert code == 3
        doc = json.loads(capsys.readouterr().out)
        assert doc["verification"]["ok"] is False
        check = doc["verification"]["checks"][0]
        assert (check["status"], check["expected"], check["actual"]) == ("mismatch", True, False)

    def test_dry_run_json_has_no_verification(self, capsys):
        code, sec, _ = self._run([], argv_extra=["--json", "--dry-run"])
        assert code == 0
        doc = json.loads(capsys.readouterr().out)
        assert "verification" not in doc
        assert sec.fetch_current_state.call_count == 1  # planning read only

    def test_nothing_to_do_json_has_empty_verification(self, capsys):
        code, _, _ = self._run([], argv_extra=["--json"], initial=self._ok())
        assert code == 0
        doc = json.loads(capsys.readouterr().out)
        assert doc["verification"] == {
            "ok": True,
            "checks": [],
            "summary": {"ok": 0, "mismatch": 0, "unknown": 0},
        }

    def test_declined_prompt_json_has_no_verification(self, capsys):
        """Without --yes the prompt goes to stderr and the doc stays parseable."""
        names = [
            "RepositoryPlugin",
            "ActionsPlugin",
            "BranchProtectionPlugin",
            "SecurityPlugin",
            "TagProtectionPlugin",
            "ReleasesPlugin",
        ]
        patches = [patch(f"gh_safe_repo.commands.fix.{n}") for n in names]
        mocks = [p.start() for p in patches]
        try:
            for M in mocks:
                M.return_value.plan.return_value = Plan()
            mocks[3].return_value.plan.return_value = self._bad()
            client = MagicMock()
            client.get_repo_data.return_value = dict(self.REPO)
            with (
                patch("sys.argv", ["gh-safe-repo", "fix", "alice/demo", "--json"]),
                patch("gh_safe_repo.commands.fix.build_context") as ctx,
                patch("builtins.input", side_effect=lambda prompt: print(prompt, end="") or "n"),
            ):
                ctx.return_value = MagicMock(
                    client=client,
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                with pytest.raises(SystemExit) as exc:
                    main()
        finally:
            for p in patches:
                p.stop()
        assert exc.value.code == 0
        captured = capsys.readouterr()
        doc = json.loads(captured.out)
        assert "verification" not in doc
        assert "Apply 1 change(s)" in captured.err
        mocks[3].return_value.apply.assert_not_called()


class TestAudit:
    """`audit` is `fix --dry-run` with a drift exit code: 3 if anything would
    change, 0 when compliant. It never prompts and never applies."""

    REPO = TestFixVerification.REPO

    def _run(self, plan, argv_extra=(), capsys=None, user="alice", repo=None, target="alice/demo"):
        names = [
            "RepositoryPlugin",
            "ActionsPlugin",
            "BranchProtectionPlugin",
            "SecurityPlugin",
            "TagProtectionPlugin",
            "ReleasesPlugin",
        ]
        patches = [patch(f"gh_safe_repo.commands.fix.{n}") for n in names]
        mocks = dict(zip(names, (p.start() for p in patches)))
        try:
            for M in mocks.values():
                inst = MagicMock()
                inst.plan.return_value = Plan()
                inst.fetch_current_state.return_value = {}
                M.return_value = inst
            mocks["SecurityPlugin"].return_value.plan.return_value = plan
            client = MagicMock()
            client.get_repo_data.return_value = dict(repo or self.REPO)
            argv = ["gh-safe-repo", "audit", target, *argv_extra]
            with (
                patch("sys.argv", argv),
                patch("gh_safe_repo.commands.fix.build_context") as ctx,
                patch("builtins.input") as prompt,
            ):
                ctx.return_value = MagicMock(
                    client=client,
                    owner=user,
                    user=user,
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                with pytest.raises(SystemExit) as exc_info:
                    main()
            prompt.assert_not_called()
            for M in mocks.values():
                M.return_value.apply.assert_not_called()
            return exc_info.value.code
        finally:
            for p in patches:
                p.stop()

    def test_drift_exits_3_with_table_and_hint(self, capsys):
        code = self._run(TestFixVerification._bad(TestFixVerification()))
        assert code == 3
        out = capsys.readouterr().out
        assert "dependabot_alerts" in out
        assert "gh-safe-repo fix alice/demo" in out
        assert "Dry run" not in out

    def test_compliant_exits_0_with_one_line(self, capsys):
        code = self._run(TestFixVerification._ok(TestFixVerification()))
        assert code == 0
        out = capsys.readouterr().out
        assert "All settings compliant." in out
        assert "Planned Changes" not in out

    def test_json_drift_exits_3_with_plan_document(self, capsys):
        code = self._run(TestFixVerification._bad(TestFixVerification()), ["--json"])
        assert code == 3
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"].get("update") == 1
        assert "verification" not in payload

    def test_json_compliant_exits_0_with_plan_document(self, capsys):
        code = self._run(TestFixVerification._ok(TestFixVerification()), ["--json"])
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"] == {"skip": 1}

    # -- acting user in the header (#121) ----------------------------------

    ORG_REPO = {
        "id": 2,
        "full_name": "acme/widgets",
        "name": "widgets",
        "owner": {"login": "acme", "type": "Organization"},
        "private": True,
        "default_branch": "main",
        "permissions": {"admin": True},
    }

    def test_header_names_acting_user_when_not_owner(self, capsys):
        self._run(
            TestFixVerification._ok(TestFixVerification()),
            user="alice",
            repo=self.ORG_REPO,
            target="acme/widgets",
        )
        assert "Auditing acme/widgets as alice..." in capsys.readouterr().out

    def test_header_omits_acting_user_for_own_repo_any_case(self, capsys):
        self._run(TestFixVerification._ok(TestFixVerification()), user="ALICE")
        out = capsys.readouterr().out
        assert "Auditing alice/demo..." in out
        assert " as " not in out.split("Auditing", 1)[1].splitlines()[0]

    def test_header_acting_user_stays_off_json_stdout(self, capsys):
        self._run(
            TestFixVerification._ok(TestFixVerification()),
            ["--json"],
            user="alice",
            repo=self.ORG_REPO,
            target="acme/widgets",
        )
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert payload["summary"] == {"skip": 1}
        assert "Auditing acme/widgets as alice..." in captured.err

    def test_fix_dry_run_still_exits_0_on_drift(self, capsys):
        """`fix --dry-run` keeps the uniform dry-run contract (exit 0)."""
        names = [
            "RepositoryPlugin",
            "ActionsPlugin",
            "BranchProtectionPlugin",
            "SecurityPlugin",
            "TagProtectionPlugin",
            "ReleasesPlugin",
        ]
        with (
            patch("sys.argv", ["gh-safe-repo", "fix", "alice/demo", "--dry-run"]),
            patch("gh_safe_repo.commands.fix.build_context") as ctx,
        ):
            patches = [patch(f"gh_safe_repo.commands.fix.{n}") for n in names]
            mocks = [p.start() for p in patches]
            try:
                for M in mocks:
                    M.return_value.plan.return_value = Plan()
                    M.return_value.fetch_current_state.return_value = {}
                mocks[3].return_value.plan.return_value = TestFixVerification._bad(
                    TestFixVerification()
                )
                client = MagicMock()
                client.get_repo_data.return_value = dict(self.REPO)
                ctx.return_value = MagicMock(
                    client=client,
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                with pytest.raises(SystemExit) as exc_info:
                    main()
            finally:
                for p in patches:
                    p.stop()
        assert exc_info.value.code == 0
        assert "Dry run" in capsys.readouterr().out


class TestMergePolicyCli:
    """`audit`/`fix` with the three-way merge: PRESERVE rows, ⚠ weakened,
    `--all`, and the exit codes / JSON shape that go with them."""

    REPO = TestFixVerification.REPO

    @staticmethod
    def _preserved_pref():
        # has_wiki: GitHub default True, someone turned it off, config wants it on.
        return Change(
            type=ChangeType.UPDATE,
            category=ChangeCategory.REPO,
            key="has_wiki",
            old=False,
            new=True,
            tier="preference",
            github_default=True,
        )

    @staticmethod
    def _preserved_stricter():
        return Change(
            type=ChangeType.UPDATE,
            category=ChangeCategory.BRANCH_PROTECTION,
            key="required_approving_review_count",
            old=3,
            new=1,
            tier="security",
            github_default=0,
        )

    @staticmethod
    def _weakened():
        return Change(
            type=ChangeType.UPDATE,
            category=ChangeCategory.ACTIONS,
            key="verified_allowed",
            old=True,
            new=False,
            tier="security",
            github_default=False,
        )

    @staticmethod
    def _plain_update():
        return Change(
            type=ChangeType.UPDATE,
            category=ChangeCategory.SECURITY,
            key="dependabot_alerts",
            old=False,
            new=True,
            tier="security",
            github_default=False,
        )

    @staticmethod
    def _plan(*changes):
        p = Plan()
        for c in changes:
            p.add(c)
        return p

    def _run(self, verb, plan, argv_extra=(), post_audits=(), config=None):
        """Run `<verb> alice/demo` with SecurityPlugin planning `plan`.

        Returns (exit_code, security_mock). For `fix --yes`, `post_audits`
        are the re-audit plans returned after apply.
        """
        names = [
            "RepositoryPlugin",
            "ActionsPlugin",
            "BranchProtectionPlugin",
            "SecurityPlugin",
            "TagProtectionPlugin",
            "ReleasesPlugin",
        ]
        patches = [patch(f"gh_safe_repo.commands.fix.{n}") for n in names]
        mocks = dict(zip(names, (p.start() for p in patches)))
        try:
            for M in mocks.values():
                inst = MagicMock()
                inst.owner, inst.repo = "alice", "demo"
                inst.plan.return_value = Plan()
                inst.fetch_current_state.return_value = {}
                M.return_value = inst
            sec = mocks["SecurityPlugin"].return_value
            sec.plan.side_effect = [plan, *post_audits]
            client = MagicMock()
            client.get_repo_data.return_value = dict(self.REPO)
            argv = ["gh-safe-repo", verb, "alice/demo", *argv_extra]
            with (
                patch("sys.argv", argv),
                patch("gh_safe_repo.commands.fix.build_context") as ctx,
                patch_verify_sleep(),
                patch("builtins.input") as prompt,
            ):
                ctx.return_value = MagicMock(
                    client=client,
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=config or make_config(),
                )
                try:
                    main()
                    code = 0
                except SystemExit as e:
                    code = e.code
            prompt.assert_not_called()
            return code, sec
        finally:
            for p in patches:
                p.stop()

    # ── audit ────────────────────────────────────────────────────────────

    def test_audit_preserve_only_exits_0_with_table(self, capsys):
        code, _ = self._run("audit", self._plan(self._preserved_pref(), self._preserved_stricter()))
        assert code == 0
        out = capsys.readouterr().out
        assert "All settings compliant." not in out
        assert "PRESERVE" in out
        assert "False (changed from default)" in out
        assert "3 (stricter than 1)" in out
        assert "0 change(s) to apply, 2 preserved, 0 skipped" in out
        assert "pass --all" in out
        assert "Run `gh-safe-repo fix" not in out

    def test_audit_preserve_plus_update_exits_3(self, capsys):
        code, _ = self._run("audit", self._plan(self._preserved_pref(), self._plain_update()))
        assert code == 3
        out = capsys.readouterr().out
        assert "1 change(s) to apply, 1 preserved, 0 skipped" in out

    def test_audit_weakened_marker(self, capsys):
        code, _ = self._run("audit", self._plan(self._weakened()))
        assert code == 3
        out = capsys.readouterr().out
        assert "True → False  ⚠ weakened from default" in out

    def test_audit_all_turns_preserve_into_update(self, capsys):
        code, _ = self._run("audit", self._plan(self._preserved_pref()), ["--all"])
        assert code == 3
        out = capsys.readouterr().out
        assert "PRESERVE" not in out
        assert "UPDATE" in out
        assert "pass --all" not in out

    def test_audit_written_key_enforces(self, tmp_path, capsys):
        ini = tmp_path / "gh-safe-repo.ini"
        ini.write_text("[repo]\nhas_wiki = true\n")
        config = ConfigManager(config_path=str(ini))
        code, _ = self._run("audit", self._plan(self._preserved_pref()), config=config)
        assert code == 3
        assert "PRESERVE" not in capsys.readouterr().out

    def test_audit_json_shape(self, capsys):
        code, _ = self._run(
            "audit",
            self._plan(self._preserved_pref(), self._weakened()),
            ["--json"],
        )
        assert code == 3
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"] == {"preserve": 1, "update": 1}
        rows = {c["key"]: c for c in payload["changes"]}
        assert rows["has_wiki"] == {
            "type": "preserve",
            "category": "repo",
            "key": "has_wiki",
            "old": False,
            "new": True,
            "reason": "changed from default",
            "tier": "preference",
            "github_default": True,
            "weakened": False,
        }
        assert rows["verified_allowed"]["type"] == "update"
        assert rows["verified_allowed"]["weakened"] is True
        assert rows["verified_allowed"]["tier"] == "security"
        assert rows["verified_allowed"]["github_default"] is False

    def test_audit_json_preserve_only_exits_0(self, capsys):
        code, _ = self._run("audit", self._plan(self._preserved_pref()), ["--json"])
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"] == {"preserve": 1}

    # ── fix ──────────────────────────────────────────────────────────────

    def test_fix_dry_run_shows_preserve_and_exits_0(self, capsys):
        code, _ = self._run("fix", self._plan(self._preserved_pref()), ["--dry-run"])
        assert code == 0
        assert "PRESERVE" in capsys.readouterr().out

    def test_fix_preserve_only_is_nothing_to_do(self, capsys):
        code, sec = self._run("fix", self._plan(self._preserved_pref()), ["--yes"])
        assert code == 0
        sec.apply.assert_not_called()
        assert "nothing to do" in capsys.readouterr().out

    def test_fix_applies_updates_but_not_preserved_rows(self, capsys):
        initial = self._plan(self._preserved_stricter(), self._plain_update())
        # After apply the re-audit still sees reviews=3 vs 1: PRESERVE again,
        # never a mismatch; dependabot is now on.
        post = self._plan(
            self._preserved_stricter(),
            Change(
                type=ChangeType.SKIP,
                category=ChangeCategory.SECURITY,
                key="dependabot_alerts",
                reason="Already at desired value",
            ),
        )
        code, sec = self._run("fix", initial, ["--yes"], post_audits=[post])
        assert code == 0
        applied = sec.apply.call_args.args[0]
        assert [c.key for c in applied.actionable_changes] == ["dependabot_alerts"]
        assert [c.key for c in applied.preserved_changes] == ["required_approving_review_count"]
        out = capsys.readouterr().out
        assert "✓ security/dependabot_alerts" in out
        assert "required_approving_review_count" not in out.split("Verified", 1)[1]
        assert "Done" in out and "Done with problems" not in out

    def test_fix_all_applies_and_verifies_preserved_row(self, capsys):
        post = self._plan(
            Change(
                type=ChangeType.SKIP,
                category=ChangeCategory.BRANCH_PROTECTION,
                key="required_approving_review_count",
                reason="Already at desired value",
            )
        )
        code, sec = self._run(
            "fix",
            self._plan(self._preserved_stricter()),
            ["--yes", "--all"],
            post_audits=[post],
        )
        assert code == 0
        applied = sec.apply.call_args.args[0]
        assert [c.key for c in applied.actionable_changes] == ["required_approving_review_count"]
        assert "✓ branch_protection/required_approving_review_count" in capsys.readouterr().out

    def test_fix_json_has_merge_fields_and_preserve_summary(self, capsys):
        post = self._plan(
            self._preserved_stricter(),
            Change(
                type=ChangeType.SKIP,
                category=ChangeCategory.SECURITY,
                key="dependabot_alerts",
                reason="Already at desired value",
            ),
        )
        code, _ = self._run(
            "fix",
            self._plan(self._preserved_stricter(), self._plain_update()),
            ["--yes", "--json"],
            post_audits=[post],
        )
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"] == {"preserve": 1, "update": 1}
        assert payload["verification"]["ok"] is True
        assert [c["key"] for c in payload["verification"]["checks"]] == ["dependabot_alerts"]


class TestPrintPlanMerge:
    def test_preserve_row_rendering(self, capsys):
        plan = Plan()
        plan.add(
            Change(
                type=ChangeType.PRESERVE,
                category=ChangeCategory.REPO,
                key="has_wiki",
                old=True,
                new=False,
                reason="changed from default",
            )
        )
        plan.add(
            Change(
                type=ChangeType.PRESERVE,
                category=ChangeCategory.BRANCH_PROTECTION,
                key="required_approving_review_count",
                old=3,
                new=1,
                reason="stricter than 1",
            )
        )
        print_plan(plan)
        out = capsys.readouterr().out
        assert "PRESERVE  repo" in out
        assert "True (changed from default)" in out
        assert "3 (stricter than 1)" in out
        assert "\033[" not in out

    def test_weakened_marker_rendering(self, capsys):
        plan = Plan()
        plan.add(
            Change(
                type=ChangeType.UPDATE,
                category=ChangeCategory.ACTIONS,
                key="verified_allowed",
                old=True,
                new=False,
                weakened=True,
            )
        )
        plan.add(
            Change(
                type=ChangeType.UPDATE,
                category=ChangeCategory.ACTIONS,
                key="sha_pinning_required",
                old=False,
                new=True,
            )
        )
        print_plan(plan)
        lines = capsys.readouterr().out.splitlines()
        weak = next(line for line in lines if "verified_allowed" in line)
        plain = next(line for line in lines if "sha_pinning_required" in line)
        assert weak.endswith("True → False  ⚠ weakened from default")
        assert "⚠" not in plain


class TestScanDefaultPath:
    def test_scan_without_path_scans_cwd(self, tmp_path, capsys, monkeypatch):
        (tmp_path / "main.py").write_text("print('hello')")
        monkeypatch.chdir(tmp_path)
        with patch("sys.argv", ["gh-safe-repo", "scan"]):
            with pytest.raises(SystemExit) as exc_info:
                main()
        assert exc_info.value.code == 0
        assert str(tmp_path.resolve()) in capsys.readouterr().out


class TestPushAndCopyDelegate:
    """The thin verbs hand their positionals to create.run as the old attrs."""

    def test_push_sets_local_path(self):
        args = build_parser().parse_args(["push", "/some/dir", "alice/app", "--public"])
        assert args.func is push.run
        assert (args.path, args.repo, args.from_repo) == ("/some/dir", "alice/app", None)
        with patch("gh_safe_repo.commands.push._create_run") as engine:
            push.run(args)
        engine.assert_called_once_with(args)
        assert args.local_path == "/some/dir"

    def test_copy_sets_from_repo(self):
        args = build_parser().parse_args(["copy", "bob/src", "alice/app"])
        assert args.func is copy.run
        assert (args.source, args.repo, args.local_path) == ("bob/src", "alice/app", None)
        with patch("gh_safe_repo.commands.copy._create_run") as engine:
            copy.run(args)
        engine.assert_called_once_with(args)
        assert args.from_repo == "bob/src"

    def test_create_has_no_code_source(self):
        args = build_parser().parse_args(["new", "alice/app"])
        assert (args.local_path, args.from_repo) == (None, None)


class TestCreateJsonStdout:
    def test_success_banner_can_go_to_stderr(self, capsys):
        """create --json routes the banner to stderr (SKILL.md: stdout is JSON)."""
        print_success("octocat", "demo", file=sys.stderr)
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "Repository created successfully!" in captured.err

    def test_plain_create_json_stdout_is_only_json(self, capsys):
        names = [
            "RepositoryPlugin",
            "ActionsPlugin",
            "BranchProtectionPlugin",
            "SecurityPlugin",
            "TagProtectionPlugin",
            "ReleasesPlugin",
        ]
        patches = [patch(f"gh_safe_repo.commands.create.{n}") for n in names]
        mocks = [p.start() for p in patches]
        try:
            for M in mocks:
                M.return_value.plan.return_value = Plan()
                M.return_value.created_default_branch = "main"
            with (
                patch("sys.argv", ["gh-safe-repo", "new", "alice/demo", "--yes", "--json"]),
                patch("gh_safe_repo.commands.create.build_context") as ctx,
                patch("gh_safe_repo.commands.create.check_repo_exists", return_value=False),
            ):
                ctx.return_value = MagicMock(
                    client=MagicMock(),
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                try:
                    main()
                except SystemExit as e:
                    assert e.code in (0, None)
        finally:
            for p in patches:
                p.stop()
        captured = capsys.readouterr()
        json.loads(captured.out)
        assert "Repository created successfully!" in captured.err


class TestCreateVerification:
    """`create` re-reads what it applied (#77): exit 0/3/1, unknown → 0, JSON."""

    NAMES = [
        "RepositoryPlugin",
        "ActionsPlugin",
        "BranchProtectionPlugin",
        "SecurityPlugin",
        "TagProtectionPlugin",
        "ReleasesPlugin",
    ]

    @staticmethod
    def _plan(*changes):
        p = Plan()
        for c in changes:
            p.add(c)
        return p

    def _repo_plan(self, *extra):
        return self._plan(
            Change(
                type=ChangeType.ADD,
                category=ChangeCategory.REPO,
                key="repository",
                new="alice/demo",
            ),
            *extra,
        )

    README = Change(
        type=ChangeType.DELETE, category=ChangeCategory.FILE, key="readme", old="README.md"
    )

    def _sec_plan(self):
        return self._plan(
            Change(
                type=ChangeType.ADD,
                category=ChangeCategory.SECURITY,
                key="dependabot_alerts",
                new=True,
            )
        )

    def _sec_ok(self):
        return self._plan(
            Change(
                type=ChangeType.SKIP,
                category=ChangeCategory.SECURITY,
                key="dependabot_alerts",
                reason="Already at desired value",
            )
        )

    def _sec_bad(self):
        return self._plan(
            Change(
                type=ChangeType.UPDATE,
                category=ChangeCategory.SECURITY,
                key="dependabot_alerts",
                old=False,
                new=True,
            )
        )

    def _client(self, repo=None, readme_status=404, topics=(), refs=None):
        """refs: {(repo, "heads"|"tags"): {name: sha} or Exception}; any
        pair not given is {"main": "a1"} for heads and {} for tags."""
        client = MagicMock()
        client.get_default_branch.return_value = "main"
        refs = refs or {}

        def matching_refs(owner, repo_name, namespace):
            got = refs.get((repo_name, namespace), {"main": "a1"} if namespace == "heads" else {})
            if isinstance(got, Exception):
                raise got
            return dict(got)

        client.matching_refs.side_effect = matching_refs
        client.transport.persistent_url.side_effect = lambda o, r: f"git@github.com:{o}/{r}.git"
        if isinstance(repo, Exception):
            client.get_repo_data.side_effect = repo
        else:
            data = {"private": True, "description": "", "default_branch": "main"}
            data.update(repo or {})
            client.get_repo_data.return_value = data
        client.call_api.return_value = (readme_status, "{}")
        client.get_json.return_value = {"names": list(topics)}
        return client

    def _run(
        self,
        *,
        repo_plan=None,
        sec_audits=(),
        client=None,
        source=None,
        argv_extra=(),
        answer=None,
        extra_patches=(),
    ):
        """Run `new alice/demo` with mocked plugins.

        `source=("push", PATH)` or `("copy", "owner/repo")` runs that
        verb instead, with alice/demo as the destination.

        RepositoryPlugin plans `repo_plan` (create mode) and audits clean;
        with `sec_audits`, SecurityPlugin plans one ADD and its post-apply
        audits return those plans in order (an Exception is raised from
        fetch_current_state). Returns (exit code, mocks by name, client,
        sleep mock).
        """
        repo_plan = repo_plan if repo_plan is not None else self._repo_plan(self.README)
        client = client or self._client()
        patches = [patch(f"gh_safe_repo.commands.create.{n}") for n in self.NAMES]
        patches += list(extra_patches)
        started = [p.start() for p in patches]
        mocks = dict(zip(self.NAMES, started))
        try:
            for name in self.NAMES:
                inst = MagicMock()
                inst.owner, inst.repo, inst.client = "alice", "demo", client
                inst.created_default_branch = "main"
                inst.plan.return_value = Plan()
                inst.fetch_current_state.return_value = {}
                mocks[name].return_value = inst
            repo = mocks["RepositoryPlugin"].return_value
            repo.plan.side_effect = lambda current_state=None: (
                repo_plan if current_state is None else Plan()
            )
            sec = mocks["SecurityPlugin"].return_value
            if sec_audits:
                fetches, plans = [], [self._sec_plan()]
                for a in sec_audits:
                    if isinstance(a, Exception):
                        fetches.append(a)
                    else:
                        fetches.append({})
                        plans.append(a)
                sec.fetch_current_state.side_effect = fetches
                sec.plan.side_effect = plans

            verb, src = source or ("new", None)
            argv = ["gh-safe-repo", verb, *([src] if src else []), "alice/demo", *argv_extra]
            if answer is None:
                argv.append("--yes")
            with (
                patch("sys.argv", argv),
                patch("gh_safe_repo.commands.create.build_context") as ctx,
                patch(
                    "gh_safe_repo.commands.create.check_repo_exists",
                    side_effect=lambda c, o, r: r == "src",
                ),
                patch_verify_sleep() as sleep,
                patch(
                    "builtins.input",
                    side_effect=lambda prompt: print(prompt, end="") or (answer or ""),
                ),
            ):
                ctx.return_value = MagicMock(
                    client=client,
                    owner="alice",
                    user="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                    token_label="The GH CLI token",
                )
                try:
                    main()
                    code = 0
                except SystemExit as e:
                    code = e.code
            return code, mocks, client, sleep
        finally:
            for p in patches:
                p.stop()

    def test_verified_exits_0(self, capsys):
        code, mocks, client, sleep = self._run(sec_audits=[self._sec_ok()])
        assert code == 0
        out = capsys.readouterr().out
        for row in (
            "✓ repo/repository",
            "✓ repo/visibility",
            "✓ file/readme",
            "✓ security/dependabot_alerts",
        ):
            assert row in out
        assert "Repository created successfully!" in out
        assert "Done with problems" not in out
        mocks["SecurityPlugin"].return_value.fetch_current_state.assert_called_with(strict=True)
        client.get_repo_data.assert_any_call("alice", "demo", refresh=True)
        sleep.assert_not_called()

    def test_setting_that_did_not_stick_exits_3(self, capsys):
        bad = self._sec_bad()
        code, _, _, sleep = self._run(sec_audits=[bad, bad, bad, bad])
        assert code == 3
        out = capsys.readouterr().out
        assert "✗ security/dependabot_alerts" in out
        assert "Done with problems" in out
        assert "1 setting(s) did not stick." in out
        assert "gh-safe-repo fix alice/demo --yes" in out
        assert sleep.call_count == 3

    def test_unknown_warns_and_exits_0(self, capsys):
        err = APIError("GET x returned 403", status_code=403)
        code, _, _, _ = self._run(sec_audits=[err, err, err, err])
        assert code == 0
        captured = capsys.readouterr()
        assert "? security/dependabot_alerts" in captured.out
        assert "could not be read back" in captured.err
        assert "Done with problems" in captured.out

    def test_missing_repo_is_fatal_and_skips_the_rest(self, capsys):
        client = self._client(repo=APIError("GET /repos/alice/demo returned 404", status_code=404))
        code, mocks, _, sleep = self._run(sec_audits=[self._sec_ok()], client=client)
        assert code == 1
        out = capsys.readouterr().out
        assert "✗ repo/repository" in out
        assert "Failed" in out and "Repository created successfully!" not in out
        mocks["SecurityPlugin"].return_value.fetch_current_state.assert_not_called()
        assert sleep.call_count == 3  # eventual consistency: retried first

    def test_wrong_visibility_is_fatal(self, capsys):
        client = self._client(repo={"private": False})
        code, _, _, _ = self._run(sec_audits=[self._sec_ok()], client=client)
        assert code == 1
        out = capsys.readouterr().out
        assert "✗ repo/visibility: expected 'private', GitHub has 'public'" in out
        assert "gh repo edit alice/demo --visibility private" in out

    def test_readme_left_behind_exits_3(self, capsys):
        client = self._client(readme_status=200)
        code, _, _, _ = self._run(sec_audits=[self._sec_ok()], client=client)
        assert code == 3
        out = capsys.readouterr().out
        assert "✗ file/readme: expected 'absent', GitHub has 'present'" in out
        assert "gh api -X DELETE repos/alice/demo/contents/README.md" in out

    def test_no_readme_check_without_suppress(self, capsys):
        client = self._client(readme_status=200)
        code, _, _, _ = self._run(repo_plan=self._repo_plan(), client=client)
        assert code == 0
        assert "file/readme" not in capsys.readouterr().out

    def test_json_is_one_document_at_the_end(self, capsys):
        code, _, _, _ = self._run(sec_audits=[self._sec_ok()], argv_extra=["--json"])
        assert code == 0
        captured = capsys.readouterr()
        doc = json.loads(captured.out)  # the whole of stdout, nothing else
        v = doc["verification"]
        assert v["ok"] is True
        assert {c["key"] for c in v["checks"]} == {
            "repository",
            "visibility",
            "readme",
            "dependabot_alerts",
        }
        assert any(c["key"] == "repository" for c in doc["changes"])
        assert "Verified" in captured.err and "Done" in captured.err

    def test_json_fatal_still_prints_document(self, capsys):
        client = self._client(repo={"private": False})
        code, _, _, _ = self._run(client=client, argv_extra=["--json"])
        assert code == 1
        doc = json.loads(capsys.readouterr().out)
        bad = [c for c in doc["verification"]["checks"] if c["status"] != "ok"]
        assert [(c["key"], c["fatal"]) for c in bad] == [("visibility", True)]

    def test_json_declined_prompt_has_no_verification(self, capsys):
        code, mocks, _, _ = self._run(argv_extra=["--json"], answer="n")
        assert code == 0
        captured = capsys.readouterr()
        doc = json.loads(captured.out)
        assert "verification" not in doc
        assert "Create alice/demo" in captured.err
        assert "repository" in captured.err  # plan table shown on stderr
        mocks["RepositoryPlugin"].return_value.apply.assert_not_called()

    def test_dry_run_json_unchanged(self, capsys):
        code, _, client, _ = self._run(argv_extra=["--json", "--dry-run"])
        assert code == 0
        doc = json.loads(capsys.readouterr().out)
        assert "verification" not in doc
        client.get_repo_data.assert_not_called()

    def _run_from(self, capsys, *, description="src desc", topics=("a", "b")):
        repo_plan = self._repo_plan(
            Change(
                type=ChangeType.ADD, category=ChangeCategory.REPO, key="description", new="src desc"
            ),
            Change(type=ChangeType.ADD, category=ChangeCategory.REPO, key="topics", new="a, b"),
        )
        client = self._client(repo={"description": description}, topics=topics)
        code, _, _, _ = self._run(
            repo_plan=repo_plan,
            client=client,
            source=("copy", "alice/src"),
            extra_patches=[
                patch("gh_safe_repo.commands.create.discover_transport"),
                patch(
                    "gh_safe_repo.commands.create.run_preflight_scan",
                    return_value=ScanDecision(proceed=True),
                ),
            ],
        )
        return code, capsys.readouterr().out

    def test_from_description_and_topics_verified(self, capsys):
        code, out = self._run_from(capsys)
        assert code == 0
        assert "✓ repo/description" in out
        assert "✓ repo/topics" in out

    def test_from_missing_description_and_topics_exits_3(self, capsys):
        code, out = self._run_from(capsys, description="", topics=("a",))
        assert code == 3
        assert "✗ repo/description" in out
        assert "✗ repo/topics" in out
        assert "gh repo edit alice/demo --add-topic a --add-topic b" in out

    # ── code push and local wiring (#77 PR 4) ──────────────────────────────

    URL = "git@github.com:alice/demo.git"
    PUSHED = {"main": "a1", "dev": "b2"}
    TAGS = {"v1": "7a9"}  # annotated: the tag object's sha, as the API reports

    @pytest.fixture
    def hermetic_git(self, monkeypatch):
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    def _local_repo(self, tmp_path, wired=True, origin=None):
        path = tmp_path / "proj"
        subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
        git_first_commit(path)

        def cfg(k, v):
            subprocess.run(["git", "-C", str(path), "config", k, v], check=True)

        if origin or wired:
            cfg("remote.origin.url", origin or self.URL)
        if wired:
            cfg("branch.main.remote", "origin")
            cfg("branch.main.merge", "refs/heads/main")
        return str(path)

    def _run_local(self, capsys, path, *, wiring=None, refs=None, repo=None, argv_extra=()):
        if wiring is None:
            wiring = LocalWiring(
                branch="main",
                origin=True,
                tracking=True,
                default_branch="main",
                pushed=dict(self.PUSHED),
                tags=dict(self.TAGS),
            )
        if refs is None:
            refs = {("demo", "heads"): dict(self.PUSHED), ("demo", "tags"): dict(self.TAGS)}
        client = self._client(repo=repo, refs=refs)
        client.push_local.return_value = wiring
        transport = MagicMock(protocol="ssh")
        transport.persistent_url.side_effect = lambda o, r: f"git@github.com:{o}/{r}.git"
        code, _, client, sleep = self._run(
            repo_plan=self._repo_plan(),
            client=client,
            source=("push", path),
            argv_extra=argv_extra,
            extra_patches=[
                patch("gh_safe_repo.commands.create.discover_transport", return_value=transport),
                patch(
                    "gh_safe_repo.commands.create.run_preflight_scan_local",
                    return_value=ScanDecision(proceed=True),
                ),
            ],
        )
        captured = capsys.readouterr()
        return code, captured.out, captured.err, client, sleep

    def test_local_all_verified_exits_0(self, tmp_path, capsys, hermetic_git):
        code, out, err, client, sleep = self._run_local(capsys, self._local_repo(tmp_path))
        assert code == 0, out + err
        for row in (
            "✓ code/branches",
            "✓ code/tags",
            "✓ repo/default_branch",
            "✓ local/origin",
            "✓ local/tracking",
        ):
            assert row in out
        assert "Repository created successfully!" in out
        assert "main tracks origin/main" in out
        assert "Done with problems" not in out
        sleep.assert_not_called()
        # Remote refs come from the API, for the new repo only.
        assert {c.args for c in client.matching_refs.call_args_list} == {
            ("alice", "demo", "heads"),
            ("alice", "demo", "tags"),
        }

    def test_local_missing_branch_exits_1_with_recovery(self, tmp_path, capsys, hermetic_git):
        refs = {("demo", "heads"): {"main": "a1"}, ("demo", "tags"): dict(self.TAGS)}
        code, out, _, _, sleep = self._run_local(
            capsys,
            self._local_repo(tmp_path),
            refs=refs,
        )
        assert code == 1
        assert "✗ code/branches" in out
        assert "'dev': None" in out
        assert "Failed" in out and "Repository created successfully!" not in out
        assert (
            f"git push {self.URL} 'refs/heads/*:refs/heads/*' " "'refs/tags/*:refs/tags/*'"
        ) in out
        assert "gh-safe-repo fix alice/demo --yes" in out
        assert sleep.call_count == 3  # eventual consistency: retried first

    def test_local_sha_mismatch_exits_1(self, tmp_path, capsys, hermetic_git):
        refs = {("demo", "heads"): {"main": "a1", "dev": "XX"}, ("demo", "tags"): dict(self.TAGS)}
        code, out, _, _, _ = self._run_local(capsys, self._local_repo(tmp_path), refs=refs)
        assert code == 1
        assert "✗ code/branches" in out

    def test_local_tag_mismatch_exits_1(self, tmp_path, capsys, hermetic_git):
        refs = {("demo", "heads"): dict(self.PUSHED), ("demo", "tags"): {}}
        code, out, _, _, _ = self._run_local(capsys, self._local_repo(tmp_path), refs=refs)
        assert code == 1
        assert "✗ code/tags" in out

    def test_local_wrong_default_branch_exits_3(self, tmp_path, capsys, hermetic_git):
        code, out, _, _, _ = self._run_local(
            capsys,
            self._local_repo(tmp_path),
            repo={"default_branch": "dev"},
        )
        assert code == 3
        assert "✗ repo/default_branch: expected 'main', GitHub has 'dev'" in out
        assert "gh repo edit alice/demo --default-branch main" in out
        assert "Done with problems" in out

    def test_local_wiring_mismatch_warns_and_exits_0(self, tmp_path, capsys, hermetic_git):
        """push_local said it wired the repo, but git config disagrees."""
        path = self._local_repo(tmp_path, wired=False)
        code, out, err, _, _ = self._run_local(capsys, path)
        assert code == 0
        assert "✗ local/origin" in out and "local repo has (not set)" in out
        assert "✗ local/tracking" in out
        assert "not wired to the new remote" in err
        # Banner built from the checks, not from push_local's report.
        assert "Wire up your local repo:" in out
        assert f"git remote add origin {self.URL}" in out
        assert "git push -u origin main:main" in out
        assert "main tracks origin/main" not in out
        assert "Done with problems" not in out

    def test_local_foreign_origin_left_alone_warns_and_exits_0(
        self, tmp_path, capsys, hermetic_git
    ):
        other = "git@example.com:x/y.git"
        path = self._local_repo(tmp_path, wired=False, origin=other)
        wiring = LocalWiring(
            branch="main",
            error=f"'origin' already points at {other}; left unchanged",
            foreign_origin=other,
            default_branch="main",
            pushed=dict(self.PUSHED),
            tags=dict(self.TAGS),
        )
        code, out, err, _, _ = self._run_local(capsys, path, wiring=wiring)
        assert code == 0
        assert "✗ local/origin" in out
        assert "local/tracking" not in out
        assert f"already pointed at {other} and was left unchanged" in out
        assert f"git remote set-url origin {self.URL}" in out
        assert "Your repo's origin points elsewhere" in out
        assert "not fully wired" in err
        assert "not wired to the new remote" not in err  # warned once, at push time

    def test_local_refs_unreadable_is_unknown_exits_0(self, tmp_path, capsys, hermetic_git):
        boom = APIError("GET .../matching-refs/heads/ returned 502", status_code=502)
        refs = {("demo", "heads"): boom, ("demo", "tags"): boom}
        code, out, err, _, sleep = self._run_local(
            capsys,
            self._local_repo(tmp_path),
            refs=refs,
        )
        assert code == 0
        assert "? code/branches" in out and "? code/tags" in out
        assert "could not be read back" in err
        assert sleep.call_count == 3

    def test_local_json_is_one_document_with_code_checks(self, tmp_path, capsys, hermetic_git):
        path = self._local_repo(tmp_path, wired=False)
        refs = {("demo", "heads"): {"main": "a1"}, ("demo", "tags"): dict(self.TAGS)}
        code, out, err, _, _ = self._run_local(capsys, path, refs=refs, argv_extra=["--json"])
        assert code == 1
        doc = json.loads(out)  # the whole of stdout, nothing else
        checks = {f"{c['category']}/{c['key']}": c for c in doc["verification"]["checks"]}
        assert checks["code/branches"]["status"] == "mismatch"
        assert checks["code/branches"]["fatal"] is True
        assert checks["code/branches"]["expected"] == self.PUSHED
        assert checks["code/tags"]["status"] == "ok"
        assert checks["local/origin"]["advisory"] is True
        assert checks["local/origin"]["fatal"] is False
        assert doc["verification"]["ok"] is False
        assert "Verified" in err

    def test_local_without_tags_reads_no_tags(self, tmp_path, capsys, hermetic_git):
        wiring = LocalWiring(
            branch="main", origin=True, tracking=True, default_branch="main", pushed={"main": "a1"}
        )
        code, out, _, client, _ = self._run_local(
            capsys,
            self._local_repo(tmp_path),
            wiring=wiring,
            refs={("demo", "heads"): {"main": "a1"}},
        )
        assert code == 0
        assert "code/tags" not in out
        assert ("alice", "demo", "tags") not in {
            c.args for c in client.matching_refs.call_args_list
        }

    def _run_from_refs(self, capsys, refs, repo=None):
        client = self._client(repo=repo, refs=refs)
        transport = MagicMock()
        transport.persistent_url.side_effect = lambda o, r: f"git@github.com:{o}/{r}.git"
        code, _, client, _ = self._run(
            repo_plan=self._repo_plan(),
            client=client,
            source=("copy", "alice/src"),
            extra_patches=[
                patch("gh_safe_repo.commands.create.discover_transport", return_value=transport),
                patch(
                    "gh_safe_repo.commands.create.run_preflight_scan",
                    return_value=ScanDecision(proceed=True),
                ),
            ],
        )
        return code, capsys.readouterr().out, client

    def test_from_compares_destination_with_source(self, capsys):
        refs = {
            ("src", "heads"): {"main": "a1", "dev": "b2"},
            ("src", "tags"): {"v1": "t1"},
            ("demo", "heads"): {"main": "a1", "dev": "b2"},
            ("demo", "tags"): {"v1": "t1"},
        }
        code, out, client = self._run_from_refs(capsys, refs)
        assert code == 0
        assert "✓ code/branches" in out and "✓ code/tags" in out
        assert "✓ repo/default_branch" in out
        # The source's default branch is set explicitly after the mirror.
        client.copy_repo.assert_called_once_with(
            source_owner="alice",
            source_repo="src",
            dest_owner="alice",
            dest_repo="demo",
            default_branch="main",
        )

    def test_from_missing_ref_exits_1(self, capsys):
        refs = {
            ("src", "heads"): {"main": "a1", "dev": "b2"},
            ("src", "tags"): {"v1": "t1"},
            ("demo", "heads"): {"main": "a1", "dev": "b2"},
            ("demo", "tags"): {},
        }
        code, out, _ = self._run_from_refs(capsys, refs)
        assert code == 1
        assert "✗ code/tags" in out
        assert (
            "Copy it again: git clone --bare git@github.com:alice/src.git demo.git && "
            "git -C demo.git push git@github.com:alice/demo.git "
            "'refs/heads/*:refs/heads/*' 'refs/tags/*:refs/tags/*'"
        ) in out
        assert "--mirror" not in out

    def test_from_wrong_default_branch_exits_3(self, capsys):
        code, out, _ = self._run_from_refs(capsys, {}, repo={"default_branch": "dev"})
        assert code == 3
        assert "gh repo edit alice/demo --default-branch main" in out

    def _run_copy_real_client_method(self, capsys, source):
        """`copy <source> alice/demo` through main() with the real
        GitHubClient.copy_repo bound to the mock client: only git
        subprocesses and the API are mocked (#168)."""
        client = self._client()
        transport = GitTransport(
            protocol="https", source_dir="/tmp/x", ssh_command=None, has_credential_helper=True
        )
        client.copy_repo.side_effect = lambda *a, **kw: GitHubClient.copy_repo(client, *a, **kw)
        client._require_transport.side_effect = lambda: client.transport
        client.repo_path.side_effect = GitHubClient.repo_path
        client.call_api.return_value = (200, "{}")
        with patch(
            "gh_safe_repo.git_transport.subprocess.run",
            return_value=MagicMock(returncode=0, stdout="", stderr=""),
        ) as run:
            code, _, client, _ = self._run(
                repo_plan=self._repo_plan(),
                client=client,
                source=("copy", source),
                extra_patches=[
                    patch(
                        "gh_safe_repo.commands.create.discover_transport", return_value=transport
                    ),
                    patch.object(GitTransport, "preflight"),
                    patch(
                        "gh_safe_repo.commands.create.run_preflight_scan",
                        return_value=ScanDecision(proceed=True),
                    ),
                ],
            )
        capsys.readouterr()
        cmds = [c.args[0] for c in run.call_args_list]
        clone = next(c for c in cmds if "clone" in c and "--bare" in c)
        set_url = next(c for c in cmds if "set-url" in c)
        patches = [
            c
            for c in client.call_api.call_args_list
            if c.args[:1] == ("PATCH",) and c.args[2:3] == ({"default_branch": "main"},)
        ]
        return code, clone, set_url, patches, cmds

    def test_copy_distinct_owners_pushes_to_destination(self, capsys):
        """#168: `copy some-org/src alice/demo` must not push to some-org/demo."""
        code, clone, set_url, patches, cmds = self._run_copy_real_client_method(
            capsys, "some-org/src"
        )
        assert code == 0
        assert "https://github.com/some-org/src.git" in clone
        assert set_url[-1] == "https://github.com/alice/demo.git"
        assert not any("some-org/demo" in str(a) for c in cmds for a in c)
        assert [c.args[1] for c in patches] == ["/repos/alice/demo"]

    def test_copy_case_differing_source_owner_pushes_canonical(self, capsys):
        """The destination uses the canonical login (ctx.owner), not the
        source owner's spelling."""
        code, clone, set_url, patches, _ = self._run_copy_real_client_method(capsys, "ALICE/src")
        assert code == 0
        assert "https://github.com/ALICE/src.git" in clone
        assert set_url[-1] == "https://github.com/alice/demo.git"
        assert [c.args[1] for c in patches] == ["/repos/alice/demo"]


class TestConfirmationPromptUnattended:
    """#93: the confirmation prompt never lets an unattended run exit 0.

    EOF at the prompt (no --yes, stdin closed) → exit 1 with an error naming
    --yes. A real "n" stays exit 0. Piped answers are honoured.
    """

    PLUGINS = [
        "RepositoryPlugin",
        "ActionsPlugin",
        "BranchProtectionPlugin",
        "SecurityPlugin",
        "TagProtectionPlugin",
        "ReleasesPlugin",
    ]

    @staticmethod
    def _work():
        p = Plan()
        p.add(
            Change(
                type=ChangeType.UPDATE,
                category=ChangeCategory.SECURITY,
                key="dependabot_alerts",
                old=False,
                new=True,
            )
        )
        return p

    def _input(self, answer):
        """builtins.input stand-in: echo the prompt (like input does), then answer."""

        def fake(prompt):
            print(prompt, end="")
            if isinstance(answer, BaseException) or (
                isinstance(answer, type) and issubclass(answer, BaseException)
            ):
                raise answer
            return answer

        return fake

    def _run_fix(self, answer, argv_extra=()):
        patches = [patch(f"gh_safe_repo.commands.fix.{n}") for n in self.PLUGINS]
        mocks = dict(zip(self.PLUGINS, (p.start() for p in patches)))
        try:
            for M in mocks.values():
                inst = MagicMock()
                inst.owner, inst.repo = "alice", "demo"
                inst.plan.return_value = Plan()
                inst.fetch_current_state.return_value = {}
                M.return_value = inst
            sec = mocks["SecurityPlugin"].return_value
            # Planning read has work; the post-apply re-audit is clean.
            sec.plan.side_effect = [self._work(), Plan()]
            client = MagicMock()
            client.get_repo_data.return_value = dict(TestFixVerification.REPO)
            argv = ["gh-safe-repo", "fix", "alice/demo", *argv_extra]
            with (
                patch("sys.argv", argv),
                patch("gh_safe_repo.commands.fix.build_context") as ctx,
                patch_verify_sleep(),
                patch("builtins.input", side_effect=self._input(answer)) as inp,
            ):
                ctx.return_value = MagicMock(
                    client=client,
                    owner="alice",
                    plan_name="free",
                    is_paid_plan=False,
                    config=make_config(),
                )
                try:
                    main()
                    code = 0
                except SystemExit as e:
                    code = e.code
            return code, sec, inp
        finally:
            for p in patches:
                p.stop()

    def _run_create(self, tmp_path, answer, argv_extra=()):
        (tmp_path / ".git").mkdir()
        transport = MagicMock()
        client = MagicMock()
        client.transport = transport
        argv = ["gh-safe-repo", "push", str(tmp_path), "alice/my-repo", *argv_extra]
        with (
            patch("sys.argv", argv),
            patch("gh_safe_repo.commands.create.build_context") as ctx,
            patch("gh_safe_repo.commands.create.discover_transport", return_value=transport),
            patch("gh_safe_repo.commands.create.check_repo_exists", return_value=False),
            patch(
                "gh_safe_repo.commands.create.run_preflight_scan_local",
                return_value=ScanDecision(proceed=True),
            ),
            patch("gh_safe_repo.commands.create.RepositoryPlugin") as MockRepo,
            patch("gh_safe_repo.commands.create.ActionsPlugin"),
            patch("gh_safe_repo.commands.create.BranchProtectionPlugin"),
            patch("gh_safe_repo.commands.create.SecurityPlugin"),
            patch("gh_safe_repo.commands.create.TagProtectionPlugin"),
            patch("builtins.input", side_effect=self._input(answer)) as inp,
        ):
            ctx.return_value = MagicMock(
                client=client,
                owner="alice",
                plan_name="free",
                is_paid_plan=False,
                config=make_config(),
            )
            try:
                main()
                code = 0
            except SystemExit as e:
                code = e.code
        return code, MockRepo, transport, inp

    # -- fix ---------------------------------------------------------------

    def test_fix_eof_exits_1_naming_yes(self, capsys):
        code, sec, _ = self._run_fix(EOFError)
        assert code == 1
        err = capsys.readouterr().err
        assert "--yes is required for unattended runs" in err
        assert "Nothing was changed." in err
        sec.apply.assert_not_called()

    def test_fix_interactive_no_exits_0(self, capsys):
        code, sec, _ = self._run_fix("n")
        assert code == 0
        assert "Aborted." in capsys.readouterr().out
        sec.apply.assert_not_called()

    def test_fix_empty_answer_is_a_decline(self, capsys):
        """An empty line (Enter, or `echo | fix`) takes the [y/N] default."""
        code, sec, _ = self._run_fix("")
        assert code == 0
        sec.apply.assert_not_called()

    def test_fix_ctrl_c_at_prompt_is_a_decline(self, capsys):
        code, sec, _ = self._run_fix(KeyboardInterrupt)
        assert code == 0
        sec.apply.assert_not_called()

    def test_fix_piped_yes_proceeds(self, capsys):
        code, sec, _ = self._run_fix("y\n")
        assert code == 0
        sec.apply.assert_called_once()

    def test_fix_yes_flag_never_prompts(self, capsys):
        code, sec, inp = self._run_fix(EOFError, argv_extra=["--yes"])
        assert code == 0
        inp.assert_not_called()
        sec.apply.assert_called_once()

    def test_fix_eof_json_keeps_stdout_clean(self, capsys):
        code, _, _ = self._run_fix(EOFError, argv_extra=["--json"])
        assert code == 1
        captured = capsys.readouterr()
        # A real `fix --json` prints its document at the end; it never got there.
        assert captured.out == ""
        assert "Apply 1 change(s)" in captured.err
        assert "--yes is required" in captured.err

    # -- create ------------------------------------------------------------

    def test_create_eof_exits_1_before_creating(self, tmp_path, capsys):
        code, MockRepo, transport, _ = self._run_create(tmp_path, EOFError)
        assert code == 1
        err = capsys.readouterr().err
        assert "--yes is required for unattended runs" in err
        assert "Nothing was created." in err
        MockRepo.return_value.apply.assert_not_called()
        transport.preflight.assert_not_called()

    def test_create_interactive_no_exits_0(self, tmp_path, capsys):
        code, MockRepo, _, _ = self._run_create(tmp_path, "n")
        assert code == 0
        assert "Aborted." in capsys.readouterr().out
        MockRepo.return_value.apply.assert_not_called()

    def test_create_piped_yes_proceeds(self, tmp_path, capsys):
        code, MockRepo, transport, _ = self._run_create(tmp_path, "yes")
        transport.preflight.assert_called_once()
        MockRepo.return_value.apply.assert_called_once()

    def test_create_yes_flag_never_prompts(self, tmp_path, capsys):
        _, MockRepo, _, inp = self._run_create(tmp_path, EOFError, argv_extra=["--yes"])
        inp.assert_not_called()
        MockRepo.return_value.apply.assert_called_once()

    def test_create_eof_json_keeps_stdout_clean(self, tmp_path, capsys):
        code, _, _, _ = self._run_create(tmp_path, EOFError, argv_extra=["--json"])
        assert code == 1
        captured = capsys.readouterr()
        # Like fix: a real `create --json` prints its document at the end
        # (#77); an exit-1 abort before applying prints none.
        assert captured.out == ""
        assert "Create alice/my-repo" in captured.err
        assert "--yes is required" in captured.err


class TestVersion:
    """`-v`/`--version` print the installed version and exit 0 (#148)."""

    @pytest.mark.parametrize("flag", ["-v", "--version"])
    def test_prints_version_and_exits_0(self, flag, capsys):
        from gh_safe_repo import __version__

        with pytest.raises(SystemExit) as exc_info:
            build_parser().parse_args([flag])
        assert exc_info.value.code == 0
        assert capsys.readouterr().out == f"gh-safe-repo {__version__}\n"

    def test_matches_pyproject(self):
        # No tomllib: it is 3.11+, and CI still runs 3.10.
        import re
        from pathlib import Path
        from gh_safe_repo import __version__

        pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
        m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(), re.M)
        assert m and __version__ == m.group(1)

    def test_shown_in_help(self):
        from gh_safe_repo import __version__

        help_text = build_parser().format_help()
        assert f"gh-safe-repo {__version__} — " in help_text
        assert "-v, --version" in help_text

    def test_top_level_only(self):
        # -v is not a subcommand flag (and never means --verbose; that's --debug)
        with pytest.raises(SystemExit) as exc_info:
            build_parser().parse_args(["audit", "alice/app", "-v"])
        assert exc_info.value.code == 2


class TestPushSourceWithoutCommits:
    """`push` refuses a repository with nothing to push before it scans,
    authenticates or creates anything (#134)."""

    @pytest.fixture(autouse=True)
    def _hermetic_git(self, monkeypatch):
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    @staticmethod
    def _init(path):
        subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
        return path

    def _run_push(self, path, capsys, *extra):
        argv = ["gh-safe-repo", "push", str(path), "alice/my-repo", *extra]
        with (
            patch("sys.argv", argv),
            patch("gh_safe_repo.commands.create.build_context") as ctx,
            patch("gh_safe_repo.commands.create.discover_transport") as discover,
            patch("gh_safe_repo.commands.create.check_repo_exists") as exists,
            patch("gh_safe_repo.commands.create.run_preflight_scan_local") as scan_local,
            patch("gh_safe_repo.commands.create.SecurityScanner") as scanner,
            patch("gh_safe_repo.commands.create.RepositoryPlugin") as repo_plugin,
        ):
            with pytest.raises(SystemExit) as exc:
                main()
        # Nothing ran: no auth or API call, no scan, no repo.
        for mock in (ctx, discover, exists, scan_local, scanner, repo_plugin):
            mock.assert_not_called()
        captured = capsys.readouterr()
        return exc.value.code, captured.out, captured.err

    def test_no_commits_exits_2_with_a_workable_sequence(self, tmp_path, capsys):
        repo = self._init(tmp_path / "proj")
        (repo / "file.txt").write_text("hello\n")  # untracked: still no commit
        code, out, err = self._run_push(repo, capsys, "--yes")
        assert code == 2
        assert out == ""
        assert "is a git repository with no commits" in err
        assert "Nothing was created." in err
        # Route 1: commit, then the same push again.
        assert f"git -C {repo} add -A" in err
        assert f'git -C {repo} commit -m "Initial commit"' in err
        assert "--allow-empty" in err
        assert f"gh-safe-repo push {repo} alice/my-repo" in err
        # Route 2: `new` alone does not finish the job; say how to get a clone.
        assert "gh-safe-repo new alice/my-repo" in err
        assert "gh repo clone alice/my-repo" in err

    def test_dry_run_refuses_too(self, tmp_path, capsys):
        repo = self._init(tmp_path / "proj")
        code, out, err = self._run_push(repo, capsys, "--dry-run")
        assert code == 2
        assert out == ""
        assert "no commits" in err
        assert f"gh-safe-repo push {repo} alice/my-repo --dry-run" in err

    def test_json_prints_no_document(self, tmp_path, capsys):
        repo = self._init(tmp_path / "proj")
        code, out, err = self._run_push(repo, capsys, "--json", "--yes")
        assert code == 2
        assert out == ""
        assert "no commits" in err

    def test_path_with_spaces_is_quoted_in_the_commands(self, tmp_path, capsys):
        repo = self._init(tmp_path / "my proj")
        code, _, err = self._run_push(repo, capsys, "--yes")
        assert code == 2
        assert f"git -C '{repo}' add -A" in err

    def test_commits_but_no_branch_exits_2(self, tmp_path, capsys):
        repo = self._init(tmp_path / "proj")
        git_first_commit(repo)
        subprocess.run(["git", "-C", str(repo), "checkout", "-q", "--detach"], check=True)
        subprocess.run(["git", "-C", str(repo), "branch", "-q", "-D", "main"], check=True)
        code, out, err = self._run_push(repo, capsys, "--yes")
        assert code == 2
        assert out == ""
        assert "has commits but no local branch" in err
        assert f"git -C {repo} switch -c <branch>" in err
        assert "no commits, so" not in err

    def test_no_colour_escapes_off_a_tty(self, tmp_path, capsys):
        repo = self._init(tmp_path / "proj")
        _, _, err = self._run_push(repo, capsys)
        assert "\033" not in err


class TestNothingPushedIsNotSuccess:
    """Behind the early refusal: if a push still sends no branch, say so
    instead of "Code pushed successfully" (#134)."""

    @pytest.fixture(autouse=True)
    def _hermetic_git(self, monkeypatch):
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    def _run_empty_push(self, tmp_path, capsys, extra_patches=()):
        helper = TestCreateVerification()
        path = helper._local_repo(tmp_path, wired=False)
        client = helper._client(refs={("demo", "heads"): {}})
        client.push_local.return_value = LocalWiring()
        transport = MagicMock(protocol="ssh")
        transport.persistent_url.side_effect = lambda o, r: f"git@github.com:{o}/{r}.git"
        code, _, _, _ = helper._run(
            repo_plan=helper._repo_plan(),
            client=client,
            source=("push", path),
            extra_patches=[
                patch("gh_safe_repo.commands.create.discover_transport", return_value=transport),
                patch(
                    "gh_safe_repo.commands.create.run_preflight_scan_local",
                    return_value=ScanDecision(proceed=True),
                ),
                *extra_patches,
            ],
        )
        captured = capsys.readouterr()
        return code, captured.out, captured.err, path

    def test_warns_and_fails_verification(self, tmp_path, capsys):
        code, out, err, path = self._run_empty_push(tmp_path, capsys)
        assert code == 1
        assert "Code pushed successfully" not in out + err
        assert f"No branch was pushed: {path} has no branch with commits" in err
        assert "✗ code/branches" in out

    def test_remediation_says_commit_first_when_source_has_no_commits(self, tmp_path, capsys):
        """The source lost its commits between validation and verification
        (or validation could not tell): "push it again" cannot work."""
        from gh_safe_repo.local_repo import HAS_BRANCHES, NO_COMMITS

        code, out, _, _ = self._run_empty_push(
            tmp_path,
            capsys,
            extra_patches=[
                patch(
                    "gh_safe_repo.commands.create.branch_state",
                    side_effect=[HAS_BRANCHES, NO_COMMITS],
                ),
            ],
        )
        assert code == 1
        assert "Nothing was pushed because" in out
        assert 'git commit -m "Initial commit"' in out
        assert "Push it again" not in out
        assert "gh-safe-repo fix alice/demo --yes" in out


class TestCopySourceNotAccessible:
    """#179: a source the token can't see is "cannot access", not "does not exist"."""

    def test_source_404_names_the_token_and_exits_1(self, capsys):
        helper = TestCreateVerification()
        client = helper._client()
        code, mocks, client, _ = helper._run(
            client=client,
            source=("copy", "bob/private-src"),
            extra_patches=[patch("gh_safe_repo.commands.create.discover_transport")],
        )
        err = capsys.readouterr().err
        assert code == 1
        assert (
            "Error: The GH CLI token for alice cannot access bob/private-src. "
            "Nothing was created."
        ) in err
        assert "does not exist" not in err
        mocks["RepositoryPlugin"].return_value.apply.assert_not_called()
        client.copy_repo.assert_not_called()


class TestCopyFromEmptySource:
    """`copy` refuses a source repository with no branches before it scans
    or creates anything (#134)."""

    def _run_copy(self, capsys, refs):
        helper = TestCreateVerification()
        client = helper._client(refs=refs)
        scan = patch(
            "gh_safe_repo.commands.create.run_preflight_scan",
            return_value=ScanDecision(proceed=True),
        )
        code, mocks, client, _ = helper._run(
            client=client,
            source=("copy", "alice/src"),
            extra_patches=[
                patch("gh_safe_repo.commands.create.discover_transport"),
                scan,
            ],
        )
        captured = capsys.readouterr()
        return code, captured.out, captured.err, mocks, client

    def test_empty_source_exits_1_before_creating(self, capsys):
        code, out, err, mocks, client = self._run_copy(
            capsys,
            {("src", "heads"): {}},
        )
        assert code == 1
        assert "Source repo 'alice/src' has no branches" in err
        assert "Nothing was created." in err
        assert "gh-safe-repo new alice/demo" in err
        mocks["RepositoryPlugin"].return_value.apply.assert_not_called()
        client.copy_repo.assert_not_called()
        client.transport.preflight.assert_not_called()
        assert "Code copied successfully" not in out

    def test_unreadable_source_refs_do_not_block(self, capsys):
        """A failed read is not proof the source is empty."""
        refs = {("src", "heads"): APIError("boom", status_code=502)}
        code, out, err, mocks, client = self._run_copy(capsys, refs)
        assert "has no branches" not in err
        mocks["RepositoryPlugin"].return_value.apply.assert_called_once()
        client.copy_repo.assert_called_once()

    def test_dry_run_makes_no_api_call(self, capsys):
        helper = TestCreateVerification()
        client = helper._client(refs={("src", "heads"): {}})
        code, _, client, _ = helper._run(
            client=client,
            source=("copy", "alice/src"),
            argv_extra=["--dry-run"],
        )
        assert code == 0
        client.matching_refs.assert_not_called()


class TestScanRepoWithoutCommits:
    """`scan` says when it had (next to) nothing to read (#134)."""

    def _scan(self, path, capsys, *extra):
        argv = [
            "gh-safe-repo",
            "scan",
            str(path),
            *extra,
            "--config",
            _write_scan_config(path, "off"),
        ]
        with patch("sys.argv", argv), pytest.raises(SystemExit) as exc:
            main()
        captured = capsys.readouterr()
        return exc.value.code, captured.out, captured.err

    def test_warns_on_git_init_without_commits(self, tmp_path, capsys):
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        code, out, err = self._scan(tmp_path, capsys)
        assert code == 0
        assert "is a git repository with no commits" in err
        assert "Untracked files were not read" in err

    def test_json_stdout_stays_one_document(self, tmp_path, capsys):
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        code, out, err = self._scan(tmp_path, capsys, "--json")
        assert code == 0
        json.loads(out)
        assert "no commits" in err

    def test_silent_for_a_plain_directory(self, tmp_path, capsys):
        (tmp_path / "main.py").write_text("print('hello')")
        _, _, err = self._scan(tmp_path, capsys)
        assert "no commits" not in err


@pytest.mark.parametrize("command", ["scan", "audit"])
def test_no_config_ignores_a_config_file_that_is_there(command, tmp_path, monkeypatch):
    """It used to fall through to the file lookup and load it anyway."""
    (tmp_path / "gh-safe-repo.ini").write_text("[repo]\nhas_wiki = true\n")
    monkeypatch.chdir(tmp_path)
    loaded = []

    class Spy(ConfigManager):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            loaded.append(self.config_source)
            raise SystemExit(0)

    target = "." if command == "scan" else "alice/app"
    modules = ("commands.scan", "commands._common")
    for module in modules:
        monkeypatch.setattr(f"gh_safe_repo.{module}.ConfigManager", Spy)
    monkeypatch.setattr("sys.argv", ["gh-safe-repo", "--no-config", command, target])
    monkeypatch.setattr("gh_safe_repo.commands._common.GitHubClient", MagicMock())
    with pytest.raises(SystemExit):
        main()
    assert loaded == ["built-in defaults"]
