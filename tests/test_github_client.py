"""Tests for github_client.py — all subprocess calls are mocked."""

import json
import os
import subprocess
from unittest.mock import MagicMock, call, patch

import pytest
from gh_safe_repo.errors import APIError, AuthError
from gh_safe_repo.git_transport import GitTransport
from gh_safe_repo.github_client import GitHubClient


def make_transport(protocol="https", source_dir="/tmp/test-source"):
    """Build a fully-initialized GitTransport for tests that need to invoke
    copy_repo / push_local / clone_for_scan. Defaults to HTTPS to keep URLs
    deterministic."""
    return GitTransport(
        protocol=protocol,
        source_dir=source_dir,
        ssh_command=None,
        has_credential_helper=False,
    )


def make_completed_process(stdout="", stderr="", returncode=0):
    result = MagicMock()
    result.stdout = stdout
    result.stderr = stderr
    result.returncode = returncode
    return result


class TestAuthentication:
    def test_env_var_takes_priority_over_gh_cli(self, monkeypatch):
        monkeypatch.setenv("GITHUB_TOKEN", "env_token_abc")
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_cli_token\n")
            client = GitHubClient()
            assert client._use_gh is False
            assert client._token == "env_token_abc"
            assert client.token_label == "$GITHUB_TOKEN"
            mock_run.assert_not_called()

    def test_uses_gh_cli_token_when_no_env_var(self, monkeypatch):
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.delenv("GH_TOKEN", raising=False)
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token123\n")
            client = GitHubClient()
            assert client._use_gh is True
            assert client._token == "ghp_token123"
            assert client.token_label == "The GH CLI token"

    def test_gh_token_env_is_named(self, monkeypatch):
        """#179: `gh auth token` returns GH_TOKEN when set; name the variable."""
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        monkeypatch.setenv("GH_TOKEN", "ghp_from_env")
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_from_env\n")
            client = GitHubClient()
        assert client.token_label == "$GH_TOKEN"
        assert "ghp_from_env" not in client.token_label

    def test_raises_auth_error_with_no_credentials(self, monkeypatch):
        monkeypatch.delenv("GITHUB_TOKEN", raising=False)
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(returncode=1, stdout="")
            with pytest.raises(AuthError):
                GitHubClient()


class TestCallApi:
    def _make_client(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            return GitHubClient()

    def test_get_json_returns_parsed_data(self):
        client = self._make_client()
        user_data = {"login": "testuser", "id": 12345}
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout=json.dumps(user_data), stderr="")
            result = client.get_json("/user")
        assert result["login"] == "testuser"

    def test_get_json_raises_on_4xx(self):
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="", stderr="HTTP 404 Not Found")
            with pytest.raises(APIError) as exc_info:
                client.get_json("/repos/owner/missing")
            assert exc_info.value.status_code == 404

    def test_call_json_with_body(self):
        client = self._make_client()
        response_data = {"id": 1, "name": "my-repo"}
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(
                stdout=json.dumps(response_data), stderr=""
            )
            result = client.call_json("POST", "/user/repos", {"name": "my-repo"})
        assert result["name"] == "my-repo"
        # Verify body was passed via stdin
        call_args = mock_run.call_args
        assert call_args.kwargs["input"] == json.dumps({"name": "my-repo"})

    def test_call_json_raises_on_error(self):
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(
                stdout='{"message":"Unprocessable Entity"}',
                stderr="HTTP 422",
            )
            with pytest.raises(APIError) as exc_info:
                client.call_json("POST", "/user/repos", {"name": "bad"})
            assert exc_info.value.status_code == 422


class TestHelpers:
    def _make_client(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            return GitHubClient()

    def test_repo_path_no_suffix(self):
        client = self._make_client()
        assert client.repo_path("alice", "myrepo") == "/repos/alice/myrepo"

    def test_repo_path_with_suffix(self):
        client = self._make_client()
        assert (
            client.repo_path("alice", "myrepo", "actions/permissions")
            == "/repos/alice/myrepo/actions/permissions"
        )

    def test_repo_path_with_leading_slash_suffix(self):
        client = self._make_client()
        assert (
            client.repo_path("alice", "myrepo", "/contents/SECURITY.md")
            == "/repos/alice/myrepo/contents/SECURITY.md"
        )

    def test_parse_status_from_stderr(self):
        client = self._make_client()
        assert client._parse_status("HTTP 404 Not Found") == 404
        assert client._parse_status("HTTP 200 OK") == 200
        assert client._parse_status("") is None


class TestCopyRepo:
    def _make_client(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            client = GitHubClient()
            client._token = "ghp_testtoken"
            client.transport = make_transport()
            return client

    def test_copy_repo_calls_git_clone_bare(self):
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process()
            client.copy_repo(
                source_owner="alice",
                source_repo="private-repo",
                dest_owner="alice",
                dest_repo="public-repo",
            )

        # First subprocess.run call: git clone --bare (not --mirror, which
        # also fetches GitHub's refs/pull/*, #171)
        clone_call = mock_run.call_args_list[0]
        cmd = clone_call.args[0]
        assert cmd[0] == "git"
        assert cmd[1:3] == ["clone", "--bare"]
        assert "--mirror" not in cmd
        assert any("private-repo.git" in arg for arg in cmd)
        # Never inject the OAuth token into git URLs — use the user's git creds.
        assert not any("x-access-token" in arg for arg in cmd)
        assert not any("ghp_testtoken" in arg for arg in cmd)

    def test_copy_repo_pushes_heads_and_tags_in_one_push(self):
        """#171: one push, explicit refspecs for both namespaces, no --mirror
        (a mirror push sends refs/pull/*, which GitHub rejects as hidden)."""
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process()
            client.copy_repo(
                source_owner="alice",
                source_repo="private-repo",
                dest_owner="alice",
                dest_repo="public-repo",
            )

        cmds = [c.args[0] for c in mock_run.call_args_list]
        pushes = [c for c in cmds if "push" in c]
        assert len(pushes) == 1
        assert pushes[0][-3:] == [
            "origin",
            "refs/heads/*:refs/heads/*",
            "refs/tags/*:refs/tags/*",
        ]
        assert not any("--mirror" in c for c in cmds)

    def test_copy_repo_copies_heads_and_tags_but_not_pull_refs(self, tmp_path):
        """#171 against real git: a source with refs/pull/1/{head,merge}
        lands on the destination with every branch and both tag kinds, and
        no refs/pull. Only the URLs are redirected to local paths."""
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }

        def git(*args):
            return subprocess.run(
                ["git", *args], check=True, env=env, capture_output=True, text=True
            ).stdout

        src, dest = str(tmp_path / "src"), str(tmp_path / "dest.git")
        git("init", "-q", "-b", "main", src)
        git("-C", src, "commit", "-q", "--allow-empty", "-m", "one")
        git("-C", src, "branch", "feature")
        git("-C", src, "tag", "light")
        git("-C", src, "tag", "-a", "ann", "-m", "annotated")
        # A PR commit reachable only from refs/pull, like GitHub's.
        git("-C", src, "commit", "-q", "--allow-empty", "-m", "pr")
        git("-C", src, "update-ref", "refs/pull/1/head", "HEAD")
        git("-C", src, "update-ref", "refs/pull/1/merge", "HEAD")
        git("-C", src, "reset", "-q", "--hard", "HEAD~1")
        git("init", "-q", "--bare", dest)

        def refs(path):
            out = git("-C", path, "for-each-ref", "--format=%(refname) %(objectname)")
            return dict(line.split(" ") for line in out.splitlines())

        client = self._make_client()
        urls = {("alice", "src"): src, ("alice", "dest"): dest}
        with (
            patch.object(GitTransport, "remote_url", lambda self, o, r: urls[(o, r)]),
            patch.object(GitTransport, "env", lambda self: env),
        ):
            client.copy_repo(
                source_owner="alice", source_repo="src", dest_owner="alice", dest_repo="dest"
            )

        expected = {k: v for k, v in refs(src).items() if not k.startswith("refs/pull/")}
        assert set(expected) == {
            "refs/heads/feature",
            "refs/heads/main",
            "refs/tags/ann",
            "refs/tags/light",
        }
        # Same SHAs; the annotated tag keeps its tag object.
        assert refs(dest) == expected
        assert git("-C", dest, "cat-file", "-t", "refs/tags/ann").strip() == "tag"

    def test_copy_repo_sets_push_url_to_dest(self):
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process()
            client.copy_repo(
                source_owner="alice",
                source_repo="private-repo",
                dest_owner="alice",
                dest_repo="public-repo",
            )

        # Middle call should be git remote set-url --push with dest URL
        set_url_call = mock_run.call_args_list[1]
        cmd = set_url_call.args[0]
        assert "set-url" in cmd
        assert any("public-repo.git" in arg for arg in cmd)

    def test_copy_repo_raises_api_error_on_clone_failure(self):
        client = self._make_client()
        clone_error = subprocess.CalledProcessError(128, "git", stderr="fatal: repo not found")

        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = clone_error
            with pytest.raises(APIError) as exc_info:
                client.copy_repo(
                    source_owner="alice",
                    source_repo="private-repo",
                    dest_owner="alice",
                    dest_repo="public-repo",
                )
        assert "clone" in str(exc_info.value).lower()

    def test_copy_repo_sets_source_default_branch(self):
        """#77: a mirror push carries no HEAD, so the default is set explicitly."""
        client = self._make_client()
        with (
            patch("subprocess.run", return_value=make_completed_process()),
            patch.object(client, "call_api", return_value=(200, "{}")) as mock_api,
        ):
            client.copy_repo(
                source_owner="alice",
                source_repo="src",
                dest_owner="alice",
                dest_repo="dest",
                default_branch="develop",
            )
        mock_api.assert_called_once_with(
            "PATCH", "/repos/alice/dest", {"default_branch": "develop"}
        )

    def test_copy_repo_without_default_branch_makes_no_api_call(self):
        client = self._make_client()
        with (
            patch("subprocess.run", return_value=make_completed_process()),
            patch.object(client, "call_api") as mock_api,
        ):
            client.copy_repo(
                source_owner="alice", source_repo="src", dest_owner="alice", dest_repo="dest"
            )
        mock_api.assert_not_called()

    def test_copy_repo_raises_api_error_on_push_failure(self):
        client = self._make_client()
        success = make_completed_process()
        push_error = subprocess.CalledProcessError(1, "git", stderr="error: push rejected")

        with patch("subprocess.run") as mock_run:
            # clone and set-url succeed, push fails
            mock_run.side_effect = [success, success, push_error]
            with pytest.raises(APIError) as exc_info:
                client.copy_repo(
                    source_owner="alice",
                    source_repo="private-repo",
                    dest_owner="alice",
                    dest_repo="public-repo",
                )
        assert "push" in str(exc_info.value).lower()


class TestPushLocal:
    def _make_client(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            client = GitHubClient()
            client._token = "ghp_testtoken"
            client.transport = make_transport()
            return client

    def test_push_local_git_repo_clones_then_pushes(self):
        client = self._make_client()
        with patch("os.path.isdir", return_value=True), patch("subprocess.run") as mock_run:
            mock_run.side_effect = self._wiring_run()
            client.push_local("/some/local/repo", "alice", "dest-repo")

        cmds = [call.args[0] for call in mock_run.call_args_list]
        # clone
        assert any(c[0] == "git" and "clone" in c and "/some/local/repo" in c for c in cmds)
        # remote set-url in temp clone (clone already created origin pointing at local_path)
        assert any("remote" in c and "set-url" in c and "origin" in c for c in cmds)
        # one push carrying every branch and the tags (#79)
        pushes = [c for c in cmds if "push" in c]
        assert len(pushes) == 1
        assert "refs/heads/master:refs/heads/master" in pushes[0]
        assert "refs/heads/feat:refs/heads/feat" in pushes[0]
        assert "refs/tags/*:refs/tags/*" in pushes[0]
        # remote add on original local repo
        assert any(
            "remote" in c and "add" in c and "origin" in c and "/some/local/repo" in c for c in cmds
        )
        # tracking branch set on original local repo
        assert any("branch" in c and "--set-upstream-to=origin/master" in c for c in cmds)

    def _wiring_run(self, origin_url=None, head="master\n", tags=""):
        """subprocess.run fake for push_local on a git repo (#70)."""

        def side_effect(cmd, **kwargs):
            if "for-each-ref" in cmd and "refs/tags" in cmd:
                return make_completed_process(stdout=tags)
            if "for-each-ref" in cmd:
                return make_completed_process(stdout="master abc123\nfeat def456\n")
            if "symbolic-ref" in cmd:
                return make_completed_process(stdout=head, returncode=0 if head else 1)
            if "get-url" in cmd:
                if origin_url is None:
                    return make_completed_process(returncode=2)
                return make_completed_process(stdout=origin_url + "\n")
            return make_completed_process()

        return side_effect

    def test_push_local_writes_tracking_refs_without_fetch(self):
        """#70: remote-tracking refs come from the pushed SHAs, not a fetch."""
        client = self._make_client()
        with (
            patch("os.path.isdir", return_value=True),
            patch("subprocess.run", side_effect=self._wiring_run()) as mock_run,
        ):
            wiring = client.push_local("/repo", "alice", "dest-repo")

        cmds = [call.args[0] for call in mock_run.call_args_list]
        assert ["git", "-C", "/repo", "update-ref", "refs/remotes/origin/master", "abc123"] in cmds
        assert ["git", "-C", "/repo", "update-ref", "refs/remotes/origin/feat", "def456"] in cmds
        assert not any("fetch" in c for c in cmds)
        assert wiring.tracking and wiring.origin and wiring.branch == "master"
        assert wiring.error is None

    def test_push_local_leaves_foreign_origin_alone(self):
        client = self._make_client()
        with (
            patch("os.path.isdir", return_value=True),
            patch(
                "subprocess.run", side_effect=self._wiring_run(origin_url="git@example.com:x/y.git")
            ) as mock_run,
        ):
            wiring = client.push_local("/repo", "alice", "dest-repo")

        cmds = [call.args[0] for call in mock_run.call_args_list]
        assert not any("/repo" in c and "remote" in c and "add" in c for c in cmds)
        assert not wiring.tracking
        assert "already points at git@example.com:x/y.git" in wiring.error
        assert wiring.foreign_origin == "git@example.com:x/y.git"
        # Still pushed: verification compares GitHub against these (#77).
        assert wiring.pushed == {"master": "abc123", "feat": "def456"}

    def test_push_local_records_pushed_branches_and_tags(self):
        """#77: LocalWiring carries every pushed ref for verification.

        A tag's sha is the ref's own target (`objectname`, not the peeled
        `*objectname`): the tag object for an annotated tag, which is what
        the API's matching-refs reports as object.sha.
        """
        client = self._make_client()
        tags = "v1.0 7a9000\nlight c0ffee\n"
        with (
            patch("os.path.isdir", return_value=True),
            patch("subprocess.run", side_effect=self._wiring_run(tags=tags)) as mock_run,
        ):
            wiring = client.push_local("/repo", "alice", "dest-repo")
        assert wiring.pushed == {"master": "abc123", "feat": "def456"}
        assert wiring.tags == {"v1.0": "7a9000", "light": "c0ffee"}
        listings = [c.args[0] for c in mock_run.call_args_list if "for-each-ref" in c.args[0]]
        assert {c[-1] for c in listings} == {"refs/heads", "refs/tags"}
        # lstrip=2, not :short (which renders a branch named like a tag as heads/x)
        assert all("--format=%(refname:lstrip=2) %(objectname)" in c for c in listings)

    def test_push_local_non_git_records_pushed(self):
        client = self._make_client()
        with (
            patch("os.path.isdir", return_value=False),
            patch("shutil.copytree"),
            patch("subprocess.run") as mock_run,
        ):

            def side_effect(cmd, **kwargs):
                if "diff" in cmd and "--cached" in cmd:
                    return make_completed_process(returncode=1)
                if "for-each-ref" in cmd and "refs/heads" in cmd:
                    return make_completed_process(stdout="main abc123\n")
                return make_completed_process()

            mock_run.side_effect = side_effect
            wiring = client.push_local("/plain", "alice", "dest-repo")
        assert wiring.pushed == {"main": "abc123"}
        assert wiring.tags == {}
        assert wiring.branch is None and not wiring.origin

    def test_push_local_empty_dir_records_nothing(self):
        client = self._make_client()
        with (
            patch("os.path.isdir", return_value=False),
            patch("shutil.copytree"),
            patch("subprocess.run", return_value=make_completed_process()),
        ):
            wiring = client.push_local("/empty", "alice", "dest-repo")
        assert wiring.pushed == {} and wiring.tags == {}

    def test_push_local_reuses_matching_origin(self):
        client = self._make_client()
        url = "https://github.com/alice/dest-repo.git"
        with (
            patch("os.path.isdir", return_value=True),
            patch("subprocess.run", side_effect=self._wiring_run(origin_url=url)),
        ):
            wiring = client.push_local("/repo", "alice", "dest-repo")
        assert wiring.tracking and wiring.error is None

    def test_push_local_detached_head_reports_error(self):
        client = self._make_client()
        with (
            patch("os.path.isdir", return_value=True),
            patch("subprocess.run", side_effect=self._wiring_run(head="")),
        ):
            wiring = client.push_local("/repo", "alice", "dest-repo")
        assert wiring.origin and not wiring.tracking
        assert "detached HEAD" in wiring.error

    def test_push_local_non_git_copies_and_inits(self):
        client = self._make_client()
        # isdir: first call (check for .git) returns False
        with (
            patch("os.path.isdir", return_value=False),
            patch("shutil.copytree"),
            patch("subprocess.run") as mock_run,
        ):
            # git diff --cached --quiet returns 1 (has staged changes)
            def side_effect(cmd, **kwargs):
                if "diff" in cmd and "--cached" in cmd:
                    return make_completed_process(returncode=1)
                if "for-each-ref" in cmd:
                    return make_completed_process(stdout="main abc123\n")
                return make_completed_process()

            mock_run.side_effect = side_effect
            client.push_local("/some/plain/dir", "alice", "dest-repo")

        cmds = [call.args[0] for call in mock_run.call_args_list]
        assert any("init" in c for c in cmds)
        assert any("add" in c and "-A" in c for c in cmds)
        assert any("commit" in c for c in cmds)
        assert any("push" in c and "refs/heads/main:refs/heads/main" in c for c in cmds)

    def test_push_local_non_git_empty_dir_skips_push(self):
        client = self._make_client()
        with (
            patch("os.path.isdir", return_value=False),
            patch("shutil.copytree"),
            patch("subprocess.run") as mock_run,
        ):
            # git diff --cached --quiet returns 0 (nothing staged → empty dir)
            def side_effect(cmd, **kwargs):
                if "diff" in cmd and "--cached" in cmd:
                    return make_completed_process(returncode=0)
                return make_completed_process()

            mock_run.side_effect = side_effect
            client.push_local("/empty/dir", "alice", "dest-repo")

        cmds = [call.args[0] for call in mock_run.call_args_list]
        assert not any("push" in c for c in cmds)

    def test_push_local_raises_api_error_on_clone_failure(self):
        client = self._make_client()
        clone_error = subprocess.CalledProcessError(128, "git", stderr="fatal: not a repo")
        with (
            patch("os.path.isdir", return_value=True),
            patch("subprocess.run", side_effect=clone_error),
        ):
            with pytest.raises(APIError) as exc_info:
                client.push_local("/some/repo", "alice", "dest-repo")
        assert "clone" in str(exc_info.value).lower()

    def test_push_local_raises_api_error_on_push_failure(self):
        client = self._make_client()
        push_error = subprocess.CalledProcessError(1, "git", stderr="error: push rejected")
        with patch("os.path.isdir", return_value=True), patch("subprocess.run") as mock_run:
            # clone ok, remote add ok, push --all fails
            mock_run.side_effect = [
                make_completed_process(),  # clone
                make_completed_process(),  # remote add
                push_error,  # push --all
            ]
            with pytest.raises(APIError) as exc_info:
                client.push_local("/some/repo", "alice", "dest-repo")
        assert "push" in str(exc_info.value).lower()


class TestCloneForScan:
    def _make_client(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            client = GitHubClient()
            client._token = "ghp_testtoken"
            client.transport = make_transport()
            return client

    def test_clone_for_scan_is_full_clone(self):
        # A full clone (no --depth) is required so truffleHog can walk the
        # entire git history, not just the HEAD working-tree snapshot.
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process()
            client.clone_for_scan("alice", "private-repo", "/tmp/scan_dir")
        cmd = mock_run.call_args.args[0]
        assert "--depth=1" not in cmd

    def test_clone_for_scan_includes_dest_path(self):
        client = self._make_client()
        dest = "/tmp/my_scan_dir"
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process()
            client.clone_for_scan("alice", "private-repo", dest)
        cmd = mock_run.call_args.args[0]
        assert dest in cmd

    def test_clone_for_scan_raises_api_error_on_failure(self):
        client = self._make_client()
        clone_error = subprocess.CalledProcessError(128, "git", stderr="fatal: repo not found")
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = clone_error
            with pytest.raises(APIError) as exc_info:
                client.clone_for_scan("alice", "private-repo", "/tmp/scan")
        assert "clone" in str(exc_info.value).lower()


class TestCopyRepoDistinctOwners:
    """#168: the destination owner, not the source's, gets the push and PATCH."""

    def _run(self, source_owner, dest_owner, protocol="https"):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            client = GitHubClient()
        client._token = "ghp_testtoken"
        client.transport = make_transport(protocol=protocol)
        with (
            patch("subprocess.run", return_value=make_completed_process()) as mock_run,
            patch.object(client, "call_api", return_value=(200, "{}")) as mock_api,
        ):
            client.copy_repo(
                source_owner=source_owner,
                source_repo="src",
                dest_owner=dest_owner,
                dest_repo="dst",
                default_branch="main",
            )
        cmds = [c.args[0] for c in mock_run.call_args_list]
        return cmds, mock_api

    def test_clone_from_source_push_to_dest(self):
        cmds, mock_api = self._run("some-org", "me")
        clone = next(c for c in cmds if "clone" in c)
        set_url = next(c for c in cmds if "set-url" in c)
        assert "https://github.com/some-org/src.git" in clone
        assert set_url[-1] == "https://github.com/me/dst.git"
        assert not any("some-org/dst" in str(a) for c in cmds for a in c)
        mock_api.assert_called_once_with("PATCH", "/repos/me/dst", {"default_branch": "main"})

    def test_ssh_urls_use_distinct_owners(self):
        cmds, _ = self._run("some-org", "me", protocol="ssh")
        clone = next(c for c in cmds if "clone" in c)
        set_url = next(c for c in cmds if "set-url" in c)
        assert "git@github.com:some-org/src.git" in clone
        assert set_url[-1] == "git@github.com:me/dst.git"

    def test_case_differing_owner_uses_dest_casing(self):
        cmds, mock_api = self._run("alice", "Alice")
        clone = next(c for c in cmds if "clone" in c)
        set_url = next(c for c in cmds if "set-url" in c)
        assert "https://github.com/alice/src.git" in clone
        assert set_url[-1] == "https://github.com/Alice/dst.git"
        mock_api.assert_called_once_with("PATCH", "/repos/Alice/dst", {"default_branch": "main"})

    def test_owners_are_keyword_only(self):
        client = GitHubClient.__new__(GitHubClient)
        with pytest.raises(TypeError):
            client.copy_repo("alice", "src", "dst")


class TestCopyRepoUrlConstruction:
    """SSH transport produces git@github.com URLs and never injects the token."""

    def test_copy_repo_uses_ssh_url_when_configured(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            client = GitHubClient()
        client._token = "ghp_testtoken"
        client.transport = make_transport(protocol="ssh")
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process()
            client.copy_repo(
                source_owner="alice", source_repo="src", dest_owner="alice", dest_repo="dst"
            )
        urls_in_calls = [
            str(arg)
            for call_ in mock_run.call_args_list
            for arg in call_.args[0]
            if str(arg).startswith(("git@github.com:", "https://github.com/"))
        ]
        assert urls_in_calls, "expected at least one github.com URL in subprocess calls"
        assert all(u.startswith("git@github.com:") for u in urls_in_calls)
        assert not any("x-access-token" in u for u in urls_in_calls)
        assert not any("ghp_testtoken" in u for u in urls_in_calls)


class TestGetRepoData:
    def _make_client(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            return GitHubClient()

    def test_caches_result_on_repeated_calls(self):
        client = self._make_client()
        repo_data = {"name": "my-repo", "default_branch": "main"}
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout=json.dumps(repo_data), stderr="")
            result1 = client.get_repo_data("alice", "my-repo")
            result2 = client.get_repo_data("alice", "my-repo")
        mock_run.assert_called_once()
        assert result1 is result2

    def test_separate_repos_have_independent_cache_entries(self):
        client = self._make_client()
        repo_a = {"name": "repo-a", "default_branch": "main"}
        repo_b = {"name": "repo-b", "default_branch": "master"}
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                make_completed_process(stdout=json.dumps(repo_a), stderr=""),
                make_completed_process(stdout=json.dumps(repo_b), stderr=""),
            ]
            result_a = client.get_repo_data("alice", "repo-a")
            result_b = client.get_repo_data("alice", "repo-b")
        assert mock_run.call_count == 2
        assert result_a["name"] == "repo-a"
        assert result_b["name"] == "repo-b"

    def test_raises_api_error_on_404(self):
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="", stderr="HTTP 404 Not Found")
            with pytest.raises(APIError) as exc_info:
                client.get_repo_data("alice", "missing-repo")
        assert exc_info.value.status_code == 404

    def test_refresh_refetches_and_replaces_cache(self):
        """#77: post-apply reads must not see the pre-apply cached repo."""
        client = self._make_client()
        before = {"name": "my-repo", "has_wiki": True}
        after = {"name": "my-repo", "has_wiki": False}
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                make_completed_process(stdout=json.dumps(before), stderr=""),
                make_completed_process(stdout=json.dumps(after), stderr=""),
            ]
            assert client.get_repo_data("alice", "my-repo")["has_wiki"] is True
            assert client.get_repo_data("alice", "my-repo", refresh=True)["has_wiki"] is False
            # The refreshed value is what the cache now serves.
            assert client.get_repo_data("alice", "my-repo")["has_wiki"] is False
        assert mock_run.call_count == 2

    def test_forget_repo_drops_cache_entry(self):
        client = self._make_client()
        data = {"name": "my-repo"}
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout=json.dumps(data), stderr="")
            client.get_repo_data("alice", "my-repo")
            client.forget_repo("alice", "my-repo")
            client.forget_repo("alice", "never-cached")  # no error
            client.get_repo_data("alice", "my-repo")
        assert mock_run.call_count == 2

    def test_failed_refresh_does_not_serve_stale_data(self):
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = [
                make_completed_process(stdout=json.dumps({"name": "x"}), stderr=""),
                make_completed_process(stdout="", stderr="HTTP 502 Bad Gateway", returncode=1),
                make_completed_process(stdout=json.dumps({"name": "y"}), stderr=""),
            ]
            client.get_repo_data("alice", "my-repo")
            with pytest.raises(APIError):
                client.get_repo_data("alice", "my-repo", refresh=True)
            assert client.get_repo_data("alice", "my-repo")["name"] == "y"


class TestGetDefaultBranch:
    def _make_client(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            return GitHubClient()

    def test_returns_default_branch_on_200(self):
        client = self._make_client()
        repo_data = {"default_branch": "main", "name": "my-repo"}
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout=json.dumps(repo_data), stderr="")
            result = client.get_default_branch("alice", "my-repo")
        assert result == "main"

    def test_returns_master_when_default_branch_is_master(self):
        client = self._make_client()
        repo_data = {"default_branch": "master", "name": "old-repo"}
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout=json.dumps(repo_data), stderr="")
            result = client.get_default_branch("alice", "old-repo")
        assert result == "master"

    def test_returns_none_on_404(self):
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="", stderr="HTTP 404 Not Found")
            result = client.get_default_branch("alice", "missing-repo")
        assert result is None

    def test_returns_none_on_non_json_response(self):
        client = self._make_client()
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="not-json", stderr="")
            result = client.get_default_branch("alice", "my-repo")
        assert result is None


class TestGetPlanName:
    def _make_client(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            return GitHubClient()

    def test_returns_plan_name_from_user_endpoint(self):
        client = self._make_client()
        user_data = {"login": "alice", "plan": {"name": "pro"}}
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout=json.dumps(user_data), stderr="")
            result = client.get_plan_name()
        assert result == "pro"

    def test_returns_free_when_plan_key_missing(self):
        client = self._make_client()
        user_data = {"login": "alice"}
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout=json.dumps(user_data), stderr="")
            result = client.get_plan_name()
        assert result == "free"

    def test_returns_free_when_plan_name_missing(self):
        client = self._make_client()
        user_data = {"login": "alice", "plan": {}}
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout=json.dumps(user_data), stderr="")
            result = client.get_plan_name()
        assert result == "free"


class TestPushLocalAllBranches(TestPushLocal):
    """#86: every branch is pushed and the chosen default is set."""

    def test_clones_bare_so_all_branches_are_heads(self):
        client = self._make_client()
        with (
            patch("os.path.isdir", return_value=True),
            patch("subprocess.run", side_effect=self._wiring_run()) as mock_run,
        ):
            client.push_local("/repo", "alice", "dest-repo")
        cmds = [c.args[0] for c in mock_run.call_args_list]
        assert any(c[:3] == ["git", "clone", "--bare"] for c in cmds)

    def test_default_branch_pushed_first_then_set(self):
        client = self._make_client()
        with (
            patch("os.path.isdir", return_value=True),
            patch("subprocess.run", side_effect=self._wiring_run(head="feat\n")) as mock_run,
            patch.object(client, "call_api", return_value=(200, "{}")) as mock_api,
        ):
            wiring = client.push_local("/repo", "alice", "dest-repo", default_branch="master")
        pushes = [c.args[0] for c in mock_run.call_args_list if "push" in c.args[0]]
        assert len(pushes) == 1
        refspecs = [a for a in pushes[0] if a.startswith("refs/")]
        assert refspecs[0] == "refs/heads/master:refs/heads/master"
        assert "refs/heads/feat:refs/heads/feat" in refspecs
        mock_api.assert_called_once_with(
            "PATCH", "/repos/alice/dest-repo", {"default_branch": "master"}
        )
        assert wiring.default_branch == "master"
        assert wiring.branch == "feat"

    def test_unknown_default_branch_is_ignored(self):
        client = self._make_client()
        with (
            patch("os.path.isdir", return_value=True),
            patch("subprocess.run", side_effect=self._wiring_run()) as mock_run,
            patch.object(client, "call_api") as mock_api,
        ):
            wiring = client.push_local("/repo", "alice", "dest-repo", default_branch="nope")
        pushes = [c.args[0] for c in mock_run.call_args_list if "push" in c.args[0]]
        assert not any("refs/heads/nope" in " ".join(p) for p in pushes)
        mock_api.assert_not_called()
        assert wiring.default_branch is None


def _ref(name, sha, kind="commit"):
    return {"ref": name, "object": {"sha": sha, "type": kind}}


class TestMatchingRefs:
    """#77: remote refs come from the REST API, never `git ls-remote`."""

    def _make_client(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(stdout="ghp_token\n")
            return GitHubClient()

    def _call(self, client, namespace="heads", **proc):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = make_completed_process(**proc)
            refs = client.matching_refs("alice", "demo", namespace)
        return refs, mock_run.call_args.args[0]

    def test_parses_heads_and_uses_paginate(self):
        client = self._make_client()
        body = json.dumps([_ref("refs/heads/main", "a1"), _ref("refs/heads/feat/x", "b2")])
        refs, cmd = self._call(client, stdout=body)
        assert refs == {"main": "a1", "feat/x": "b2"}
        assert cmd[:2] == ["gh", "api"] and "--paginate" in cmd
        assert "/repos/alice/demo/git/matching-refs/heads/?per_page=100" in cmd
        assert not any("ls-remote" in a for a in cmd)

    def test_annotated_tag_keeps_tag_object_sha(self):
        client = self._make_client()
        body = json.dumps(
            [_ref("refs/tags/v1", "7a9000", "tag"), _ref("refs/tags/light", "c0ffee")]
        )
        refs, cmd = self._call(client, "tags", stdout=body)
        assert refs == {"v1": "7a9000", "light": "c0ffee"}
        assert any("git/matching-refs/tags/" in a for a in cmd)

    def test_empty_list(self):
        refs, _ = self._call(self._make_client(), stdout="[]")
        assert refs == {}

    def test_empty_repository_409_is_empty(self):
        refs, _ = self._call(
            self._make_client(),
            stderr="gh: Git Repository is empty. (HTTP 409)",
            returncode=1,
        )
        assert refs == {}

    def test_paginated_pages_are_concatenated(self):
        """`gh api --paginate` prints each page as its own JSON document."""
        page1 = json.dumps([_ref("refs/heads/a", "1"), _ref("refs/heads/b", "2")])
        page2 = json.dumps([_ref("refs/heads/c", "3")])
        refs, _ = self._call(self._make_client(), stdout=page1 + page2 + "\n")
        assert refs == {"a": "1", "b": "2", "c": "3"}

    def test_paginated_pages_with_whitespace_between(self):
        page1 = json.dumps([_ref("refs/heads/a", "1")], indent=2)
        page2 = json.dumps([_ref("refs/heads/b", "2")], indent=2)
        refs, _ = self._call(self._make_client(), stdout=page1 + "\n" + page2)
        assert refs == {"a": "1", "b": "2"}

    def test_other_prefix_matches_are_dropped(self):
        body = json.dumps([_ref("refs/heads/main", "a1"), _ref("refs/headsy", "zz")])
        refs, _ = self._call(self._make_client(), stdout=body)
        assert refs == {"main": "a1"}

    def test_404_raises(self):
        with pytest.raises(APIError) as e:
            self._call(self._make_client(), stderr="HTTP 404", returncode=1)
        assert e.value.status_code == 404

    def test_non_list_response_raises(self):
        with pytest.raises(APIError):
            self._call(self._make_client(), stdout=json.dumps({"ref": "refs/heads/main"}))

    def test_non_json_raises(self):
        with pytest.raises(APIError):
            self._call(self._make_client(), stdout="<html>")
