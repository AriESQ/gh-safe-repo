# tools

Standalone helper scripts for the `gh-safe-repo` workflow.

## trufflehog

A transparent shell wrapper that runs truffleHog in a podman or docker container.
Use it if you want container-based truffleHog to appear as a native install for
tools other than `gh-safe-repo` (which detects and uses containers natively without
this wrapper).

```bash
# Install system-wide as "trufflehog"
cp tools/trufflehog ~/.local/bin/trufflehog
chmod +x ~/.local/bin/trufflehog
```

On first use the container runtime pulls `ghcr.io/trufflesecurity/trufflehog:latest`
automatically. The scan path is mounted read-only at the same absolute path inside
the container so JSON output paths are identical to a native run.

**Environment variables:**

| Variable | Default | Description |
|---|---|---|
| `TRUFFLEHOG_IMAGE` | `ghcr.io/trufflesecurity/trufflehog:latest` | Image to use |
| `CONTAINER_RUNTIME` | auto-detected | Override to `podman` or `docker` |

## gen-completions.sh

Regenerates the shell completion scripts in `completions/` from the CLI's own
parser (`gh-safe-repo --completion SHELL`). Run it after adding or changing a
command or option and commit the result; `tests/test_completion.py` fails
while the files are out of date.

```bash
tools/gen-completions.sh
```

## Containerfile

Builds a local truffleHog image. Use this only if you want to pin a specific
version, build an air-gapped image, or add custom detectors.

```bash
podman build -t trufflehog:local -f tools/Containerfile tools/

# Point gh-safe-repo at the local image
export TRUFFLEHOG_IMAGE=trufflehog:local
```

The default `Containerfile` is just `FROM ghcr.io/trufflesecurity/trufflehog:latest`
— edit it to pin a version tag or add layers.

## scrub-ai-context.sh

Removes AI agent context files (`CLAUDE.md`, `AGENTS.md`, `.cursorrules`,
`copilot-instructions.md`, `.cursor/`) from all git history, then re-adds any that
currently exist on disk as a single fresh commit.

`gh-safe-repo`'s pre-flight scanner links to this script in its remediation hints
when it detects AI context files in history.

```bash
# Auto-detect and scrub all known AI context files
scrub-ai-context.sh

# Preview what would be scrubbed, no changes made
scrub-ai-context.sh --dry-run

# Scrub a specific file
scrub-ai-context.sh CLAUDE.md

# Scrub and force-push in one step
scrub-ai-context.sh --push
```

**What it does:**

Thin wrapper around `git-filter-file.sh`. For each target it calls
`git-filter-file.sh --keep --force --yes . <target>`, handling confirmation
once upfront.

1. Auto-detects known AI context files with history (if no paths given)
2. Confirms once, then calls `git-filter-file.sh` for each target
3. Each pass: backs up, rewrites history, purges objects, re-adds the file
4. Optionally force-pushes with `--push`

> **After running without `--push`** you must force-push all branches and tags
> to every remote, and alert collaborators to re-clone:
> ```bash
> git push --force-with-lease --all
> bash .git/filter-file-push-tags.sh   # written by the last pass, if any tag changed
> ```
> The last pass also prints that tag push. `--push` runs both, and is skipped
> if any target failed.

See `scrub-ai-context-TESTING.md` for a manual test suite using throwaway repos.

## git-filter-file.sh

A general history-scrubbing tool: removes a file from all git history and the
working tree. With `--keep`, re-adds the current on-disk content as a fresh
commit instead of deleting it.

The rewrite is done by [git-filter-repo](https://github.com/newren/git-filter-repo)
(the replacement git's own docs recommend over `git filter-branch`). The script
uses `git filter-repo` if it is installed, otherwise `uvx git-filter-repo` if
[uv](https://docs.astral.sh/uv/) is available (no install needed), and
otherwise exits with install instructions. git-filter-repo removes the
`origin` remote after rewriting; the script restores it so you can force-push
to the same place.

**Pushing rewritten tags.** `git push --force-with-lease --tags` does not
work after a rewrite: git keeps no remote-tracking refs for tags, so the
lease has nothing to compare against and every rewritten tag is rejected as
`stale info` (#135). Instead, right after its up-front fetch the script
records the tags on the remote that `git push` would use (`git ls-remote
--tags`), and when the rewrite finishes it prints, after the branch push
(`git push --force-with-lease <remote> --all`), one tag push with an
explicit lease per tag:

```bash
cd /abs/path/to/repo && git push \
    --force-with-lease=refs/tags/v1:<sha on the remote before the rewrite> \
    --force-with-lease=refs/tags/new-tag: \
    --force-with-lease=refs/tags/gone:<sha> \
    origin \
    refs/tags/v1 \
    refs/tags/new-tag \
    :refs/tags/gone
```

- A tag someone moved on the remote since the snapshot is rejected
  (`stale info`), not overwritten; the others still go through.
- Tags the rewrite did not change are not pushed. A local tag not yet on the
  remote is pushed with an empty lease (it must not exist there). A tag the
  rewrite deleted (all its commits were pruned) is deleted on the remote.
  Tags that exist only on the remote are left alone and listed.
- The command is also saved as `.git/filter-file-push-tags.sh`; above 10
  tags, the script prints `bash <that file>` instead of the command.
- With no tags, no tag step is printed. `--dry-run` lists the leases it
  would use. If you decline the fetch, the remote's tags cannot be recorded;
  the script says so and suggests `git push --force <remote> --tags` after
  checking `git ls-remote --tags`.
- Both fetches use `--no-tags`, so remote tags are not auto-followed into the
  repo (that could bring back a tag the rewrite deleted).

**Pinned version (uvx path).** The `uvx` fallback runs a fixed release,
`git-filter-repo==2.47.0`, set by `GIT_FILTER_REPO_PIN` near the top of the
script, so a new upstream release cannot change what the script runs.
Before anything is rewritten, the script checks `git --version` against that
release's minimum git (`GIT_FILTER_REPO_MIN_GIT`, 2.22.0, from the upstream
README's Prerequisites) and exits with instructions if git is older. With
`--dry-run` the problem is a warning and the plan is still printed.

- `GIT_FILTER_REPO_VERSION=<version>` runs a different release via uvx (for
  example an older one for an older git). It must be a plain version number.
  The script's git-version check is skipped for an override, because the
  minimum is only recorded for the pinned release; git-filter-repo's own
  git-version checks still run before it rewrites anything.
- An installed `git filter-repo` is used as is, with no version check: its
  release is unknown (`--version` prints a commit hash), it was packaged for
  your system, and it runs its own git-version checks.

**Re-running on the same repo (#151).** git-filter-repo leaves its state in
`.git/filter-repo/` (`already_ran`, `commit-map`, `ref-map`, ...). On a later
run it would treat the new run as a continuation of the old one, or, if
`already_ran` is older than a day, ask `Treat this run as a continuation of
filtering in the previous run (Y/N)?` on stdin, which `--yes` cannot answer
and which crashed with `EOFError` when stdin was not a terminal. Each run of
this script is a self-contained scrub, so:

- After its checks and the confirmation, and just before the rewrite, the
  script moves an existing `.git/filter-repo/` to
  `.git/filter-file-backups/filter-repo-state-<YYYY-MM-DD>T<HHMMSS>/` and
  prints both paths. Nothing is deleted; a name that already exists gets a
  `-2`, `-3`, ... suffix. `--dry-run` only lists the move. The paths are
  under the repository's real git directory (in a submodule,
  `<superproject>/.git/modules/<name>/`).
- `scrub-ai-context.sh` runs one independent pass per target. It keeps the
  moves of one scrub together: `filter-repo-state-<timestamp>/before-pass-N`
  holds the state found before pass N (for N > 1, written by pass N-1).
- git-filter-repo runs with stdin from `/dev/null`, so a question from it
  fails at once instead of waiting or reading input meant for something else.
- If git-filter-repo fails, the script compares HEAD and all refs with what
  they were before. Unchanged: `git-filter-repo failed before rewriting
  anything.` Changed: `Your repository may be in an inconsistent state.`
  Exit code 1 either way.

These backups are not cleaned up; delete
`.git/filter-file-backups/filter-repo-state-*` when you no longer need the
old commit maps.

**Bumping the git-filter-repo pin.** Dependabot cannot update a version
pinned inside a shell script, so check for a new release by hand before a
release of gh-safe-repo (see [PyPI](https://pypi.org/project/git-filter-repo/)
or `pip index versions git-filter-repo`). To bump:

1. Set `GIT_FILTER_REPO_PIN` to the new version.
2. Read the Prerequisites section of the upstream README at that tag
   (`https://github.com/newren/git-filter-repo/blob/v<version>/README.md`)
   and update `GIT_FILTER_REPO_MIN_GIT` and the source comment above it.
3. Update the version in this section, then run the happy path (11), the
   too-old-git case (18d), the override (18e) and the second-run cases (24)
   in `git-filter-file-TESTING.md`. Check that the new release still keeps
   its state in `<git dir>/filter-repo/`.

```bash
# Remove a file from all history and disk (repo-relative path)
git-filter-file.sh . secrets/api_key.txt

# Find and remove a file by name (anywhere in history)
git-filter-file.sh . api_key.txt

# Target a repo from anywhere
git-filter-file.sh ~/projects/my-app credentials.json

# Preview without making changes
git-filter-file.sh --dry-run . secret.txt

# Scrub history but keep the current file on disk
git-filter-file.sh --keep . config.json
```

The first positional argument is the repo path (`.` for cwd). The second is the
file to scrub — if it contains a `/`, it is matched as an exact repo-relative
path; a bare filename searches all of history (errors on ambiguity).

**Exit codes:** `0` success, `1` runtime failure (file not found, dirty tree),
`2` usage error (bad arguments, not a git repo).

Use `scrub-ai-context.sh` when you specifically need to scrub AI context files
(it auto-detects targets and handles `--push`). Use `git-filter-file.sh`
directly for arbitrary files.

See `git-filter-file-TESTING.md` for a manual test suite.

## release_notes.py

Checks a release tag and prints its notes, for `.github/workflows/release.yml`
(#129). Stdlib only, Python 3.10+.

```bash
uv run tools/release_notes.py v0.14.0                               # notes on stdout
uv run tools/release_notes.py v0.14.0 --repo AriESQ/gh-safe-repo -o notes.md
```

Exit `1`, with the reason on stderr, when the tag is not `vX.Y.Z`, when
`pyproject.toml`'s `[project] version` or `uv.lock`'s entry for the project
differs, or when `CHANGELOG.md` has no `## [X.Y.Z] - YYYY-MM-DD` section, has
it undated, or has it empty. The notes are the section body without its
heading; with `--repo`, a `**Full changelog**` compare link from the previous
version section is appended. Tested by `tests/test_release_notes.py`, which
also runs it on the real `CHANGELOG.md`.

## release.sh

Runs a release from a reviewed release PR: merges it, tags the merge commit,
waits for `.github/workflows/release.yml` to publish, then moves the `stable`
branch. See [Releasing](../README.md#releasing) for the whole process.

```bash
tools/release.sh 196 0.16.3            # PR number, version
tools/release.sh --admin 196 0.16.3    # skip the required review
```

Needs `uv`, `gh` (it uses the active login) and push access through your own git
credentials. It stops before merging if the PR does not target `master`, does
not set that version, or fails the `release_notes.py` checks, and moves `stable` only after the release is published
and checked. It never changes the working tree or the checked-out branch.
Finished steps are skipped, so it is safe to run again after a failure. On a
terminal it offers to retry a git step that fails.

## api_drift

Tracks where GitHub's published REST description (the OpenAPI files in
[github/rest-api-description](https://github.com/github/rest-api-description))
and GitHub's real behaviour disagree, for the endpoints `gh-safe-repo`
calls (#27). Stdlib only. Not part of the installed CLI.

- `api_drift/catalog.json` is the checked-in record. `endpoints` lists every
  tracked method and path, with `spec` (what the description said at the
  last snapshot: status codes, top-level response and request fields,
  required fields, `deprecated`) and, where it was measured, `observed`
  (status codes and fields seen live, with date and evidence). `quirks`
  lists each known gap: what the spec says, what GitHub did, the workaround
  in the code, evidence (probe doc, issue, PR, commit), the date it was
  recorded, a `kind` (`spec_gap`, `undocumented_semantics`,
  `cross_endpoint_inconsistency`, `eventual_consistency`) and a machine
  `check` describing the spec condition that makes it a gap.
- `api_drift/api_drift.py` reads both.

```bash
# The spec file gh-safe-repo talks to (gh sends no X-GitHub-Api-Version,
# so GitHub answers as 2022-11-28):
curl -fsSL -o /tmp/spec.json \
  https://raw.githubusercontent.com/github/rest-api-description/main/descriptions/api.github.com/api.github.com.2022-11-28.json

uv run tools/api_drift/api_drift.py check --spec /tmp/spec.json          # human report
uv run tools/api_drift/api_drift.py check --spec /tmp/spec.json --json   # same, as JSON
uv run tools/api_drift/api_drift.py snapshot --spec /tmp/spec.json \
  --source-ref github/rest-api-description@<sha>                         # accept the spec
uv run tools/api_drift/api_drift.py probe OWNER/REPO --spec /tmp/spec.json  # live, GET only
```

**`check`** reports, in order:

| Section | Means | Fails? |
|---|---|---|
| Spec changes since snapshot | a tracked path or method is gone or deprecated, or its status codes, required fields, request fields or response fields changed | yes |
| Notices | new response fields only (nothing breaks) | no |
| Quirks whose spec condition changed | the spec no longer says what it said when the quirk was recorded: GitHub may have fixed or documented it, so the workaround may be removable. Re-test live before removing it | yes |
| Uncataloged gaps | an `observed` status code the spec does not document has no quirk entry | yes |
| Endpoints called but not in the catalog | the `gh_safe_repo` source calls a spec path the catalog does not track | yes |
| Paths called that the spec does not have | the source builds a path no spec template matches | yes |
| Known gaps still open | every quirk whose condition still holds: the current catalog of spec-vs-behaviour gaps | no |

Exit codes: `0` nothing new, `1` drift (review needed), `2` unreadable
catalog or spec, or a malformed catalog entry.

The source scan parses `gh_safe_repo/` with `ast`: arguments to
`repo_path()`, `call_api()`, `call_json()`, `get_json()` and
`get_json_pages()`, plus any other hyphenated or slashed string literal
that matches a spec path (this catches lookup tables such as the toggle
endpoints in `plugins/security.py`). Paths compare by template, so
`contents/README.md` is `contents/{path}`. It sees paths, not methods.

**`snapshot`** rewrites every `spec` block from the given file and records
the spec version, date and `--source-ref`. Run it after reviewing a `check`
report and updating the affected quirks, not instead of reviewing.

**`probe`** sends `gh api --method GET -i` to every tracked GET endpoint on
a repo you admin (filling `{branch}` from the default branch, `{ruleset_id}`
from the first ruleset, `{path}` with `README.md`) and reports status codes
the spec does not document and fields the spec does not list or marks
required but were missing. Anything not already in the catalog's `observed`
block exits `1`. It never sends a write. The write-side probes behind the
existing quirks (rulesets PATCH, duplicate POST, Actions disabled) are
reproduced by hand with the script in the appendix of
`docs/2026-10-22_github-api-read-shapes.md`, on a throwaway repo.

**Adding a quirk:** add an entry under `quirks` with one of these `check`
types; the condition is true while the gap still exists in the spec.

| `check.type` | True while |
|---|---|
| `method_absent` | the method is not documented on the path |
| `status_undocumented` / `status_documented` | `status` is not / is in the operation's responses |
| `field_optional` / `field_required` / `field_absent` | `field` is optional / required / not a property (`where`: `response` or `request`; `descend` walks nested objects) |
| `text_lacks` | the operation's (or `field`'s) description does not match the regex `pattern` |
| `none` | always (behaviour with no spec hook) |

**CI:** `.github/workflows/api-drift.yml` runs `check` every Monday and on
manual dispatch against the latest `2022-11-28` file from
`github/rest-api-description` main (the commit SHA is in the run summary).
On drift it comments on the open issue titled "API drift: REST description
changed for endpoints gh-safe-repo uses", or opens it, and fails. It also
prints, without failing, the same diff against the newer dated version
(`2026-03-10`). Permissions: `contents: read`, `issues: write`; actions are
GitHub-owned and SHA-pinned like `ci.yml`.
