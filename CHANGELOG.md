# Changelog

All notable changes to gh-safe-repo are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
This file was introduced with 0.2.0; the 0.2.0 entry backfills notable changes
since the initial release.

## [Unreleased]

### Changed
- `new`, `push`, `copy` and `fix` now turn on Dependabot alerts and security
  updates on private repos, on every plan. They were skipped on free private
  repos although GitHub offers them. `audit` reports them as drift (exit `3`)
  until they are on. To leave a repo alone, set `dependabot_alerts = false` and
  `dependabot_security_updates = false` under `[security]` (#131).

### Fixed
- Security `SKIP` reasons say what each setting needs, instead of "Requires a
  public repo or paid GitHub plan" for all of them (#131).
- Secret scanning and push protection are skipped on private repos owned by a
  user, on every plan. GitHub offers them on private repos only to organizations
  with Secret Protection (#131).
- With `dependabot_alerts = false` and alerts off, security updates are now
  skipped, because they need the alerts (#131).
- The docs say what applies to free public and free private repos. The README
  claimed every protection for every repo, and described new repos as having
  write access for Actions. It also notes that paid plans are usually not
  detected (#132).
- `patterns_allowed` is documented with an example, and as working on private
  repos.

## [0.17.0] - 2027-01-02

### Fixed
- A config value that cannot be used now stops every command (exit 1). A
  misspelling such as `sha_pinning_required = ture` was silently read as
  `false`, and `on` was read as `false` in `[repo]` and `[actions]`.
- `--no-config` now ignores config files. It was loading `./gh-safe-repo.ini`,
  or the file under `$XDG_CONFIG_HOME`, as if the flag had not been given, so
  `fix` could apply settings the flag was meant to exclude.
- `[actions] enabled` is now applied and audited; it did nothing before.
  `enabled = false` disables Actions, with an `actions_disabled` warning. `fix`
  turns a disabled repo back on only if your config file sets `enabled = true`
  or you pass `--all` (#189).
- `new`, `push` and `copy` now write every configured Actions setting. A value
  such as `default_workflow_permissions = write` was silently not applied,
  because it matched a recorded GitHub default that was wrong. The plan shows
  these settings as `ADD` rows (#211).
- The recorded GitHub defaults for `default_workflow_permissions` (`read`),
  `can_approve_pull_request_reviews` (`false`) and `fork_pr_approval_policy`
  (`first_time_contributors`) match a new repository. `fix` and `audit` now
  treat a looser value on a repo as relaxed by someone, and mark it
  `weakened from default` (#211).
- `fix` no longer removes `!` block patterns from a repo's
  `patterns_allowed`, and `audit` no longer reports them as drift. `--all`
  still replaces the list, and now warns for each block pattern it removes (#212).
- Docs name the Actions settings with the GitHub UI's own labels, and the
  README's "GitHub default" column is corrected: a new personal-account repo has
  a read-only token, cannot create or approve pull requests, and requires
  approval for first-time contributors.

### Added
- Install without a clone:
  `uv tool install git+https://github.com/AriESQ/gh-safe-repo@stable`, then
  `uv tool upgrade gh-safe-repo` for later releases. `stable` is a new branch
  that points to the latest release (#197).
- The README's Install section covers the config file.
- `gh-safe-repo config [--diff] [--json]`: shows the settings in effect, which
  file was loaded and where it looks, and checks values. Offline; its output
  can be saved as a config file (#202).
- `--help` says where the config file is read from.
- A warning on stderr for each section or key in the config file that the tool
  does not read, naming the file and the entry. The command carries on, and
  stdout (including `--json`) is unchanged (#199).

### Changed
- **Breaking:** `fix` and `audit` now enforce only the keys your config file
  writes. A section header no longer enforces every setting in the section, so
  values someone changed on a repo are preserved unless you write the key or
  pass `--all`. Security settings weakened below GitHub's default are still
  fixed (#201).
- `gh-safe-repo.ini.example` and `examples/fork-of-upstream.ini` ship with
  settings commented out, so copying one does not enforce every key. If you
  copied an earlier example, every key in your file is still written and
  enforced: delete or comment out the ones you do not mean (#201).
- `audit` and `fix` print how to keep a repo's current value when the plan has
  updates (#201).
- The `whitelist_pattern_removed` warning kind is now `allow_pattern_removed`,
  and its message reads `removes allow pattern <pattern>`, following GitHub's
  "allow or block" wording.
- **Breaking:** several config keys and plan row names now match GitHub's
  names. Old keys are ignored, with a warning (#199), so rename them in your
  config: a stricter value or a disabled feature written under an old name
  falls back to the default.

  | Old | New |
  |---|---|
  | `enable_dependabot_alerts` (config) | `dependabot_alerts` |
  | `enable_dependabot_security_updates` (config) | `dependabot_security_updates` |
  | `enable_private_vulnerability_reporting` (config) | `private_vulnerability_reporting` |
  | `enable_secret_scanning_push_protection` (config and plan row) | `secret_scanning_push_protection` |
  | `enable_dependency_graph` (plan row) | `dependency_graph` |
  | `required_approving_reviews` (config and plan row) | `required_approving_review_count` |
  | `require_conversation_resolution` (config and plan row) | `required_conversation_resolution` |
  | `immutable` in `[releases]` (config and plan row) | `immutable_releases` |
  | `protected_branch` (config) | `protected_branches` |

  Plan row names are also the `key` values in `--json` output.

## [0.16.3] - 2026-12-21

### Changed
- Source code is linted with ruff (rules `E4`, `E7`, `E9`, `F`), enforced in CI (#194).
  The fixes it needed (unused imports and variables, renames) don't change
  behaviour.

## [0.16.2] - 2026-12-21

### Changed
- Source code is formatted with Black (#190). No change in behaviour;
  this release gives the reformatted code its own version number.

## [0.16.1] - 2026-12-21

### Fixed
- `fix`/`audit` no longer mark a row `⚠ weakened from default` (`"weakened":
  true` in `--json`) when the repo's value is stricter than GitHub's default
  but weaker than the configured one, e.g. `fork_pr_approval_policy =
  first_time_contributors` (#185). The marker now means what it says: the
  current value is weaker than GitHub's default. The row is still an
  `UPDATE`.
- The closing `Done` / `Failed` box lines up when a line holds wide or
  zero-width characters, e.g. a branch name with CJK text, an emoji or a
  combining accent: it was sized by code points, not terminal columns.

## [0.16.0] - 2026-12-13

### Added
- `push`/`copy` over SSH now check which account the SSH key belongs to
  before creating the repo (#121). The credential pre-flight runs `ssh -T
  git@github.com` through the same ssh command the push uses and compares
  the `Hi <login>!` answer, case-insensitively, with the API token's
  account. A key for another account (or a deploy key) exits `1` with
  nothing created: `The SSH key for <login> cannot push to <owner/repo>.
  Nothing was created.` This replaces the SSH `git
  ls-remote` probe, so a hardware key still needs one touch, and a missed
  touch is now retried once here too. If the answer can't be read, a
  warning says so and the previous `ls-remote` check runs instead. HTTPS is
  not checked.
- `fix`/`audit` name the acting account in the header when it is not the
  repo's owner: `Auditing acme/widgets as alice...`. `--json` output is
  unchanged (the header goes to stderr there, as before).

### Changed
- Account and credential errors are one line that names the credential, its
  account and the repo, with no suggested fix (#179). The tool does not look
  up or switch to other `gh` accounts. The credential is named `The GH CLI
  token`, `$GITHUB_TOKEN` or `$GH_TOKEN` (the variable name, never its
  value):
  - `audit`/`fix` on a 404: `The GH CLI token for <user> cannot access
    <owner/repo>.` (was "does not exist, or it is private and not
    visible ...").
  - `audit`/`fix` without admin: `The GH CLI token for <user> does not have
    admin access to <owner/repo>.`
  - `new`/`push`/`copy` owner mismatch: `The GH CLI token for <user> cannot
    create <owner/repo>. Nothing was created.` (was "Owner 'X' does not
    match authenticated user 'Y'").
  - `copy` source not visible: `The GH CLI token for <user> cannot access
    <src>. Nothing was created.` (was "Source repo ... does not exist").
- README: "Which account pushes" no longer recommends one `GH_CONFIG_DIR`
  per account (`includeIf` can't set an environment variable, so nothing
  selects it per directory). It now states which credential each side uses.

### Fixed
- A `GIT_SSH_COMMAND` in the environment now wins over `core.sshCommand`,
  as it does in git. Before, the discovered `core.sshCommand` overwrote it
  for the push.
- The closing "Done" banner's top and bottom borders were 2 and 1 columns shorter than its content rows, so the right edge did not line up.

## [0.15.1] - 2026-11-27

### Fixed
- `copy <src-owner>/<src> <dest-owner>/<dest>` with two different owners
  created `<dest-owner>/<dest>` but then mirror-pushed to
  `<src-owner>/<dest>` and set the default branch there (#168). If that repo
  existed and you could write to it, `git push --mirror` overwrote and
  deleted its branches and tags to match the source: data loss in a repo you
  never named. Otherwise the push failed and the new repo was left empty. The
  push and the default-branch update now go to the destination owner, using
  the authenticated login's exact casing. Same-owner copies were not affected.
- `copy` failed on any source repo with pull requests (#171). It cloned with
  `git clone --mirror` and pushed with `git push --mirror`, which also sent
  GitHub's read-only `refs/pull/*`; GitHub rejected them (`deny updating a
  hidden ref`), so the run exited `1` after the branches and tags had
  landed, skipping branch/tag protection and verification. `copy` now
  clones with `git clone --bare` (no pull refs, and no download of their
  objects) and pushes every branch and tag in one `git push` with
  `refs/heads/*:refs/heads/*` and `refs/tags/*:refs/tags/*`, never
  `--mirror`. Pull requests are not copied. The plan row now reads
  `Copy all branches and tags from <src>` and the success line
  `Code copied successfully.`
- After a failed code push, `push` and `copy` no longer say the new repo
  "is empty": a push can land some refs before failing. The message says it
  may be empty or hold only some branches and tags. `copy`'s printed
  recovery commands (and the `code/branches`/`code/tags` remediation) are
  now the bare clone and explicit-refspec push, which work; the old
  `--mirror` commands failed the same way.

### Internal
- `.github/gh-safe-repo.ini` records where this repository is deliberately
  stricter than the defaults (`[actions] verified_allowed = false`), so
  `gh-safe-repo --config .github/gh-safe-repo.ini audit AriESQ/gh-safe-repo`
  exits `0`. See "This repository's own policy" in the README.

## [0.15.0] - 2026-11-26

### Added
- While truffleHog runs, a one-line status on stderr shows what it is doing
  and for how long, for example `truffleHog via podman: pulling image... 0:42`
  (phases: starting / starting container, pulling image, scanning,
  finishing). A first container run that pulls the image, or a large
  repository, no longer looks hung: since 0.14.0 podman draws no pull
  progress bars of its own. Shown only when stderr is a terminal, never with
  `--json`, like the file-scan progress line. truffleHog's own log lines are
  still relayed unchanged (#10).
- The regex secret patterns and banned strings now match through hidden
  characters (#157): zero-width and other invisible Unicode formatting, bidi
  controls (a right-to-left override is read reversed), the tag block, ANSI
  escape sequences, backspace and carriage-return overwrites, and stray NULs.
  Such a hit keeps its usual severity and `[redacted]` match; its rule ends
  in `(obfuscated with <characters>)`, and its `View with:` command pipes
  through `cat -v` so the hidden characters show.
- UTF-16 and UTF-32 files (with a byte order mark, or BOM-less UTF-16) are
  decoded and scanned instead of being skipped as binary, as is UTF-8 text
  with a few stray NUL bytes. Other files with NULs in the first 8 KB are
  still binary.
- Immutable releases are turned on by default (#127). New config section
  `[releases]` with `immutable = true`. `new`, `push` and `copy` plan
  `ADD releases/immutable True` and enable it with
  `PUT /repos/{owner}/{repo}/immutable-releases`; `audit` and `fix` read it
  (`GET`, which answers `200 {"enabled": false}` when off; a 404 is also
  read as off) and report `UPDATE releases/immutable False → True` when it
  is off, which `audit` counts as drift (exit 3).
  Post-apply verification re-reads it. An organization policy that already
  enforces it (`enforced_by_owner`) shows as `SKIP` and is never written.
  `immutable = false` leaves the repo's setting alone; the tool never turns
  it off. The feature is not plan-gated, so there is no plan `SKIP`. Once on,
  a published release's assets and tag are locked and the tag name can never
  be reused: publish releases as draft, attach assets, then publish (see
  "Immutable releases" in the README).
- Releases are published from CI (#129). Pushing a `vX.Y.Z` tag runs
  `.github/workflows/release.yml`, which checks the tag (annotated, on
  `master`, equal to the `pyproject.toml` and `uv.lock` version, with a dated
  `CHANGELOG.md` section), runs the CI test matrix on it, builds the sdist and
  wheel, and creates the GitHub Release with the CHANGELOG section as notes
  and the built files attached. An existing release is left alone; an
  existing draft fails the run. `tools/release_notes.py` does the checks and
  the extraction, and can preview the notes locally. `ci.yml` can now also
  be called as a reusable workflow.

### Changed
- Scanner line numbers count `\n` only, as `sed` and git do. A lone carriage
  return no longer starts a new line, so findings after one moved up, and a
  regex hit on such a line now has the same line number as truffleHog's.

### Fixed
- Immutable releases (#127) were confirmed live on a public and a Free private
  repo. Live GitHub answers `200 {"enabled": false}` when the setting is off,
  where the API description documents 404. The plugin already read it as
  off; the docs, tests and the API drift catalog now record the live shape
  (`docs/2026-11-26_immutable-releases-probe.md`).

## [0.14.0] - 2026-11-25

### Changed
- `scan --json`: the `engine` object has a new `error` key, `null` unless a
  strict `trufflehog_mode` (`native`/`docker`) could not run truffleHog, in
  which case it holds the message `scan` prints on stderr (#153).
- `push` checks its path (is a directory, is a git repository, has a commit)
  before it authenticates, so these errors no longer need a working `gh`
  login. The "not a git repository" hint and the `push --help` text for
  `PATH` now say a first commit is needed, not only `git init`.

### Fixed
- With `trufflehog_mode = native` or `docker`, a scan where truffleHog could
  not run no longer prints `Scan engine: regex (fell back ...)` and
  `No issues found.` next to an error saying it refused to fall back (#153).
  The engine line now reads `regex only (truffleHog failed: <reason>)`, an
  empty result says `No issues found by the regex scanner, but truffleHog
  failed: this scan is incomplete.`, and the error explains that a regex-only
  scan does not count as clean. The regex findings are still listed (the
  regex patterns run on every scan) and the exit code is unchanged (`1`).
- `tools/git-filter-file.sh` (and `tools/scrub-ai-context.sh`, which calls
  it) no longer fail or misbehave on a second run in the same repo (#151).
  git-filter-repo leaves `.git/filter-repo/already_ran` behind; with a marker
  older than a day it asked `Treat this run as a continuation of filtering in
  the previous run (Y/N)?`, which crashed with `EOFError` under `--yes` when
  stdin was not a terminal, and with a younger marker it silently continued
  the previous run. The script now moves an existing `.git/filter-repo/` to
  `.git/filter-file-backups/filter-repo-state-<YYYY-MM-DD>T<HHMMSS>/` just
  before the rewrite and says so; nothing is deleted, and `--dry-run` only
  lists the move. `scrub-ai-context.sh` keeps one such directory per scrub,
  with a `before-pass-N` subdirectory per pass. git-filter-repo now runs
  with stdin from `/dev/null`. When git-filter-repo fails, the script checks
  HEAD and all refs: if nothing changed it reports `git-filter-repo failed
  before rewriting anything` instead of `Your repository may be in an
  inconsistent state`.
- `push` on a git repository with no commits (`git init`, nothing committed)
  no longer creates the GitHub repo and then fails verification (#134). It
  now stops first with exit `2` and creates nothing. The check is local git
  only and runs before authentication, the scan and every API call, so
  `--dry-run` reports it too. The error prints two ways forward: make a first
  commit and run the same `push` again, or run `gh-safe-repo new <owner/repo>`
  and `gh repo clone <owner/repo>`. A repository whose commits are on a
  detached HEAD with no local branch is refused the same way, with the
  `git switch -c <branch>` command. Under `--json` stdout stays empty and the
  message is on stderr, like every other refusal before the apply.
- `copy` from a source repository with no branches stops with exit `1` before
  the scan and before the new repo is created, instead of creating an empty
  repo and printing `Code mirrored successfully`. `copy --dry-run` makes no
  API calls and so does not check this.
- The pre-flight scan no longer reports a truffleHog run that could not scan
  as clean (#134). truffleHog logs `error running scan` (for example
  `failed to read index file`) and can still exit `0` or `1`. That run now
  counts as a truffleHog failure: `trufflehog_mode = auto` falls back to the
  regex scanner and the `Scan engine:` line gives the reason, and `native` /
  `docker` exit `1` as for any other truffleHog failure. truffleHog's stderr
  is still shown as it arrives.
- `push` prints `Code pushed successfully.` only when at least one branch was
  pushed. If none was, it warns `No branch was pushed`, and the
  `code/branches` remediation says to commit first rather than to push again.
- When the checked-out branch has no commits but other branches do
  (`git switch --orphan`), the local wiring warning now reads
  `branch '<b>' has no commits, so it was not pushed and has no upstream to
  track` instead of git's `fatal: no commit on branch '<b>' yet`.
- `scan` on a git repository with no commits warns on stderr that only files
  staged with `git add` were scanned. The exit code is unchanged.
- `scan`, `push` and `copy` no longer crash with `UnicodeEncodeError` when a
  finding is in a file whose name is not valid UTF-8; the undecodable bytes
  are shown as `\xNN` (#125).

### Security
- Human-readable output escapes terminal control sequences in text that comes
  from the scanned repo or from a remote (#125). A file name or file content
  with ANSI/OSC escapes, a carriage return, a backspace, a C1 control, or an
  invisible Unicode formatting character (bidi override, zero-width, line
  separator) was written to the terminal as-is, so a repo being scanned could
  erase a `[CRITICAL]` line, forge a `No issues found.` line, set the window
  title, or emit OSC 8 links and OSC 52 clipboard writes. Each such character
  is now shown as a visible escape (`\x1b`, `\x0d`, `\u202e`). This covers
  the scan report (paths, rule names, matched text, commit data, the
  `View with:` hint, skipped directories), the scan progress line, the plan
  table and its warnings, the `Verified` section, the closing banner, every
  `Error:` / `Warning:` message (which carry git and API error text), the
  push-failure recovery commands, the `--debug` lines and truffleHog's own
  log output as it is relayed to the terminal. `--json` output is
  unchanged and still carries the exact original values (JSON escapes them
  itself). One exception: the remediation text in an AI context file
  finding's `match` now embeds the escaped path; `file_path` stays raw.

## [0.13.0] - 2026-11-11

### Added
- `-v` / `--version` print `gh-safe-repo <version>` and exit 0 (#148). The
  flag is top-level only and needs no command. The version is read from the
  installed package's metadata, so `pyproject.toml` stays the single source.
  The first line of `-h` now shows it too
  (`gh-safe-repo 0.13.0 — Manage safe defaults for GitHub repositories.`),
  and the shell completion scripts in `completions/` offer the new flags.

## [0.12.0] - 2026-11-11

### Added
- Shell completion for bash, zsh and fish (#60). A hidden top-level flag,
  `gh-safe-repo --completion {bash,zsh,fish}` (or `--completion=bash`),
  prints a script to stdout and exits 0. It completes the commands, each
  command's options, files after `--config`, directories for `push` and
  `scan`, and option values that have a fixed set of choices. The script is
  generated from the CLI's own argparse parser, so it lists exactly the
  options the installed version accepts. The flag appears in no `--help`
  output and is not itself completed. Load it with
  `source <(gh-safe-repo --completion bash)` (or `zsh`) or
  `gh-safe-repo --completion fish | source`, or copy the pre-generated
  files in `completions/` (`gh-safe-repo.bash`, `_gh-safe-repo`,
  `gh-safe-repo.fish`) into the shell's completion directory. Packagers can
  install those files or use Homebrew's `generate_completions_from_executable`
  with `shell_parameter_format: "--completion="`. `tools/gen-completions.sh`
  regenerates the files, and a test fails when they are out of date. No new
  dependencies. Long options that take a value complete in both the
  `--config x.ini` and `--config=x.ini` forms in every shell (#141). The
  bash, zsh and fish scripts are each tested by driving the real shell, and
  CI installs zsh and fish so those tests run instead of skipping (#141).

### Changed
- Developer tooling (no change to the CLI): `tools/git-filter-file.sh`
  (and so `tools/scrub-ai-context.sh`) now rewrites history with
  git-filter-repo instead of `git filter-branch`, which git's own
  documentation advises against (#52). It uses `git filter-repo` when
  installed, otherwise `uvx git-filter-repo` (no install needed with uv),
  and otherwise exits with install instructions; there is no fallback to
  `filter-branch`. Arguments, flags, prompts and safety checks are
  unchanged. git-filter-repo deletes the `origin` remote after rewriting,
  so the script now saves and restores the remote and branch-upstream
  configuration, and the post-scrub steps say to check `git remote -v`
  before force-pushing.
- Developer tooling (no change to the CLI): the `uvx` fallback in
  `tools/git-filter-file.sh` now runs a pinned release,
  `git-filter-repo==2.47.0`, instead of whatever is latest on PyPI (#136).
  Before rewriting, the script checks that git is at least 2.22.0 (that
  release's documented minimum) and exits with instructions if it is
  older; `--dry-run` shows this as a warning. `GIT_FILTER_REPO_VERSION`
  overrides the pin, and must be a plain version number. An installed
  `git filter-repo` is used as before, with no added check. The pin is
  bumped by hand; `tools/README.md` describes how.

### Fixed
- Developer tooling (no change to the CLI): after a history rewrite,
  `tools/git-filter-file.sh` told you to run
  `git push --force-with-lease --tags`, which is rejected with
  `stale info` for every rewritten tag because git keeps no
  remote-tracking refs for tags, so the remote's old tags still reached the
  removed file (#135). The script now records the remote's tags
  (`git ls-remote --tags`) before rewriting and prints one tag push with an
  explicit lease per changed tag
  (`--force-with-lease=refs/tags/<tag>:<old sha>`), also saved as
  `.git/filter-file-push-tags.sh`. A tag someone moved on the remote in the
  meantime is still rejected rather than overwritten. New local tags are
  pushed with an empty lease (must not exist yet), tags the rewrite deleted
  are deleted on the remote, and tags only on the remote are left alone and
  listed. No tags means no tag step. The branch push now names the remote
  (`git push --force-with-lease <remote> --all`), and the script's fetches
  use `--no-tags`. `tools/scrub-ai-context.sh --push` runs the same leased
  tag push after all its passes (one snapshot shared by every pass), and
  skips pushing if any target failed.

### Documentation
- New reference `docs/2026-11-01_security-settings-availability.md` maps
  each security setting (Dependabot alerts and security updates, the
  dependency graph, secret scanning, push protection, private vulnerability
  reporting) to its plan availability, its REST endpoints and dated live
  results from scratch repos on GitHub Free (#130). Findings it records:
  Dependabot alerts and security updates work on private Free repos, though
  the security plugin still skips them there; the dependency graph has no
  write endpoint of its own; secret scanning on private Free answers `422`
  and Pro does not unlock it for user-owned repos; a PVR `PUT` on a private
  repo answers `404`, not the documented `422`; `GET /user` returns
  `plan: null` with the default `gh` scopes. Section 7 covers
  organization-owned repos from GitHub's docs (#133): under an enforced
  organization security configuration, REST writes appear to succeed but
  change nothing. Docs only; no behaviour change. The findings feed #131
  (per-setting gating) and #132 (plan detection).

### Internal
- CI installs zsh and fish, and the completion tests for a shell fail
  rather than skip when `CI` is set and that shell is missing (#141).
- `GitTransport.env()` tests no longer depend on the caller's environment.
  Two of them failed on runners that export `GIT_TERMINAL_PROMPT` or
  `GCM_INTERACTIVE` (#137).

## [0.11.1] - 2026-11-01

### Added
- Developer tooling (no change to the CLI): `tools/api_drift/` tracks where
  GitHub's published REST description and GitHub's real behaviour disagree,
  for the endpoints gh-safe-repo calls (#27). `catalog.json` lists the
  tracked endpoints, a snapshot of what the spec says about each, what was
  observed live, and 18 known quirks with evidence and the workaround in
  the code. `api_drift.py check` diffs the catalog against a spec file and
  reports spec changes, quirks whose spec condition no longer holds (the
  workaround may be removable), observed behaviour the spec does not
  document, and endpoints the code calls that the catalog does not track;
  `snapshot` accepts the spec's current state; `probe OWNER/REPO` is a
  live, GET-only comparison. A weekly `API drift` workflow runs `check`
  against the latest `github/rest-api-description` and opens or updates
  one issue on drift.

### Internal
- A catalog of AI coding assistant files (instructions, settings, MCP
  configs, history) ships as package data
  (`gh_safe_repo/data/ai_assistant_files.json`, 118 entries from about 40
  tools), with a stdlib loader and strict validator in
  `gh_safe_repo/assistant_files.py` (#124, step 1). Each entry records a
  path, how it matches (exact / prefix / glob, at the repo root or any
  depth), a category, the tools that read it and dated sources. The scanner
  does not use it yet; its behaviour is unchanged.

## [0.11.0] - 2026-10-27

### Added
- The plan warns before an Actions-policy change breaks workflows (#111).
  When `fix`, `audit`, `push` or `copy` would change `allowed_actions`,
  `patterns_allowed`, `verified_allowed`, `github_owned_allowed` or
  `sha_pinning_required`, a `Warnings` block after the plan table (before
  the confirmation prompt) lists each whitelist entry the new
  `patterns_allowed` removes (`⚠ removes whitelisted action <pattern>`) and
  every `uses:` reference in the default branch's workflows that runs today
  and would be blocked (`⚠ would block N actions in M workflows`), with the
  file, line, reason, and for an unpinned reference the SHA its tag resolves
  to now. Actions allowed only through verified-creator status (no API can
  check it) are reported as unknown, not blocked. `docker://` references
  are reported as blocked under `selected`/`local_only`, where GitHub
  refuses them. Matching follows GitHub's: a pattern is compared with the
  full `owner/repo@ref`, so `owner/action` without `@*` matches nothing
  (checked against live GitHub; see
  `docs/2026-10-26_actions-whitelist-probe.md`). Workflows are read
  through the contents API (`fix`, `audit`, `copy`) or with `git` from the
  local default branch (`push`, also under
  `--dry-run`); `copy --dry-run` makes no API calls and reports
  `actions_scan_skipped` instead.
- `--json` plan documents carry a top-level `warnings` list (always
  present, often empty) with the same information as structured records:
  `whitelist_pattern_removed`, `actions_blocked`, `actions_unknown`,
  `actions_scan_skipped`. Under `--json --yes` the warnings are also printed
  on stderr.

Warnings never change what is applied or the exit code: the whitelist is
still replaced rather than merged, and `--yes` runs apply with the warning.

### Fixed
- Every GitHub API read now checks the response body, not just the status
  code (#94):
  - **Rulesets:** a branch or tag ruleset whose enforcement is `disabled`
    (or `evaluate`) no longer counts as protection. `fix` re-enables it.
  - **Tag ruleset updates:** `fix` on a repo that already has the tag
    ruleset now updates it with `PUT`. It used to always `POST`, which
    failed with `422` "Name must be unique". Branch-ruleset updates use
    `PUT` instead of `PATCH`, which GitHub answers with `404`, so `fix`
    could not update an existing branch ruleset either.
  - **Actions disabled:** `fix` no longer turns Actions back on for a repo
    where they are disabled. `allowed_actions` and `sha_pinning_required`
    are `SKIP` there. Null fields in the Actions permission responses now
    read as GitHub's defaults.
  - **Dependabot security updates:** `enabled: true, paused: true` counts
    as off, so `fix` proposes turning updates back on.
  - **Secret scanning on public repos:** read from the API instead of
    assumed on. If it is turned off, `fix` turns it back on.

## [0.10.1] - 2026-10-22

### Fixed
- Private vulnerability reporting is now `SKIP` ("Only available for public
  repositories") on every private repo. GitHub offers it for public repos
  only, but on a paid plan the plugin planned a `PUT` for private repos that
  GitHub would refuse. The plan-limits tables in the README and the agent
  skill said paid + private was supported; they now say it is not (#113).
- `push` from a linked worktree (`git worktree add`) or a submodule checkout
  no longer commits your uncommitted changes into the real repository
  (#103). Their `.git` is a file, not a directory, so the source was
  treated as a plain directory: it was copied along with that `.git` file,
  and the `git add`/`commit` run on the copy landed on your real branch. A
  clean worktree pushed nothing at all. Both now push like a main checkout
  (every local branch and tag; for a worktree that means the main
  repository's branches), and the plain-directory path never copies a
  `.git` entry.
- The pre-flight scan of a worktree or submodule now covers tracked files
  only, as in a main checkout, so gitignored files such as `.env` no longer
  produce findings. Container-mode truffleHog mounts the repository the
  `.git` file points at, so its git-history scan can read it.

## [0.10.0] - 2026-10-20

### Added
- `audit` and `fix` now resolve each setting with a three-way comparison
  (GitHub's default, the repo's current value, the desired value). A setting
  a person changed away from GitHub's default is reported as `PRESERVE` and
  left alone: always for preference-tier settings (`[repo]`, Actions
  `enabled`, `enforce_admins`, `require_conversation_resolution`,
  `use_rulesets`), and for security-tier settings when the current value is
  stricter than the desired one. A security setting that is weaker than
  GitHub's default is still an `UPDATE`, marked `⚠ weakened from default`.
  Declaring a section in the config file enforces every setting in it
  regardless. See "What `fix` leaves alone" in the README.
- `--all` on `audit` and `fix`: turn the merge policy off and treat every
  differing setting as a change, exactly as before this release.
- Plan table: the `PRESERVE` row type with its reason (`changed from
  default`, `stricter than N`), the `⚠ weakened from default` marker, and a
  separate `preserved` count on the summary line.
- `--json`: every change carries `tier`, `github_default` and `weakened`;
  `summary` gains `preserve` when present.
- `config_manager.SETTING_TIERS` / `SAFE_DIRECTIONS` (tier and "stricter"
  direction per setting) and `ConfigManager.declared_sections`.

### Changed
- `audit` exits `3` only for `ADD`/`UPDATE`/`DELETE` rows. A repo whose only
  differences are `PRESERVE` rows prints the table and exits `0`.
- `fix` verification re-applies the merge policy to the re-read, so a
  preserved setting is never reported as a mismatch. Ruleset writes (branch
  and tag protection) carry the preserved value for a kept key rather than
  resetting it to the desired one.
- `new`, `push` and `copy` are unaffected: no merge logic on a repo that
  does not exist yet.
- A sub-setting whose parent is preserved at a value where it has no effect
  is `SKIP`, not `UPDATE`. Found live: with `allowed_actions` kept at
  `local_only`, `verified_allowed` was reported as drift and `audit` exited
  `3` for a setting GitHub ignores. `config_manager.DEPENDENT_SETTINGS`
  records the dependency (the three selected-actions keys on
  `allowed_actions == "selected"`) and `apply_merge_policy` applies it.

## [0.9.0] - 2026-10-19

**Breaking.** The verbs were rewritten. `create`, `create --local`,
`create --from` and bare `--config` no longer exist; see Removed below.
There are no aliases, so scripts and the agent skill must be updated.

### Added
- `new <owner/repo>`: create an empty repo with safe defaults (what plain
  `create` did).
- `push <path> <owner/repo>`: push a local git repository into a new repo
  (what `create --local` did). Source first, destination second.
- `copy <src-owner/repo> <owner/repo>`: copy an existing repository into a
  new one (what `create --from` did). The help says plainly that the result is
  not a GitHub fork.
- `audit <owner/repo>`: read-only drift report for an existing repo. Prints
  the same table as `fix --dry-run`, or `All settings compliant.` when there
  is nothing to change, never prompts, and exits `3` when `fix` would change
  something, `0` when compliant, so it works as a CI gate. `--json` prints
  the plan document.
- `--no-config`: ignore config files and use built-in defaults. Global, like
  `--config` and `--debug`.
- `scan` with no path scans the current directory.
- `docs/2026-10-16_cli-interface-review.md`: the review of the CLI against
  the user personas that motivated these changes.

### Changed
- The options are now uniform by verb class. `new`, `push` and
  `copy` take `--public`, `--dry-run`, `--yes`, `--json`; `fix` takes
  `--dry-run`, `--yes`, `--json`, `--migrate-branch-protection`; `audit` and
  `scan` take `--json`. The top-level `--help` lists the verbs in those
  groups.
- Error messages for a bad `push` path say `Source path '...'` instead of
  `--local: '...'`.

### Removed
- The `create` verb and its `--local PATH` / `--from OWNER/REPO` flags. Use
  `new`, `push` and `copy`. Passing the old verb or flags is a usage error
  (exit `2`); there is no alias or deprecation period.
- Bare `--config` (no value) as the way to ignore config files. `--config`
  now always takes a path; use `--no-config` instead. This removes the
  `gh-safe-repo --config scan ./src` trap where `scan` was read as the path.

## [0.8.0] - 2026-10-15

### Added
- `fix` reads every changed setting back from GitHub after applying it and
  prints a `Verified` section, one `✓`/`✗`/`?` row per setting (#77).
  Settings that read wrong or cannot be read are re-read after 1s, 2s and
  4s before they are reported. A new exit code `3` means the changes were
  applied but at least one did not stick; re-running `fix --yes` once is the
  remedy. A setting that still cannot be read back is a warning, not a
  failure.
- `fix --json` (without `--dry-run`) prints its document once, at the end,
  with a top-level `verification` block: `ok`, one entry per check
  (`status` is `ok`, `mismatch` or `unknown`, with `expected`, `actual` and
  `remediation`), and an `ok`/`mismatch`/`unknown` `summary`. `--dry-run
  --json` is unchanged.
- `create` verifies its settings the same way (#77): after applying, it
  re-reads every setting it changed and prints a `Verified` section before
  the banner. It also checks what only a new repo has: the repo exists and
  has the visibility you asked for, the auto-generated README was removed,
  `--from` copied the description and topics, and branch and tag protection
  cover the default branch and tag patterns. A setting that did not stick
  exits `3`; a missing repo or wrong visibility exits `1` (a repo meant to
  be private that came out public needs attention now, and the remediation
  is the exact `gh repo edit --visibility` command). The banner turns
  yellow `Done with problems`, or red `Failed` for a fatal check.
- `scan` and the `create --local`/`--from` pre-flight print the engine that
  actually ran (`Scan engine: truffleHog v3.93.4`, or `regex (fell back from
  truffleHog: ...)`) after the scan (#77). The header shown before the scan is
  only what discovery expected; truffleHog can still fail mid-run.
- `scan --json` gains an `engine` key: `{"configured": <trufflehog_mode>,
  "used": "trufflehog-native" | "trufflehog-container" | "regex", "fell_back":
  bool}`. Existing keys are unchanged.
- `create --local` and `--from` verify the code they pushed (#77). Every
  branch and tag `--local` pushed must be on GitHub at the pushed SHA
  (`--from`: every branch and tag of the source, at the source's SHA), read
  through the REST API (`git/matching-refs`, paginated) rather than
  `git ls-remote`, so it costs no hardware-key touch. A missing ref or a
  different SHA exits `1` with the push or mirror command to re-run. The
  default branch is checked too (exit `3`, with the `gh repo edit
  --default-branch` command). New checks: `code/branches`, `code/tags`,
  `repo/default_branch`.
- `create --local` reads your repo's git config afterwards to confirm the
  wiring: `remote.origin.url` is the new repo and the current branch tracks
  `origin/<branch>` (`local/origin`, `local/tracking`). A mismatch is a
  warning that never changes the exit code, with the exact `git remote
  add`/`set-url` or `git push -u origin <b>:<b>` command. Verification
  checks gain an `advisory` field in `--json` (`true` for these).

### Changed
- The `create --local` banner's "Local repo wired up" / "Set your tracking
  branch" lines are built from the `local/*` checks (what git config
  actually says) instead of from what the push step reported (#77). Only
  advisory checks failing leaves the banner green.
- `create --from` sets the source's default branch on the new repo after the
  mirror push, and applies branch protection to it (#77). A mirror push
  carries no HEAD, so GitHub used to pick its own default.
- `create --json` (without `--dry-run`) prints its document once, at the
  end, with the `verification` block, instead of printing the plan before
  the prompt (#77). Without `--yes` the plan table goes to stderr before the
  prompt; declining prints the document without `verification`. A run that
  exits `1` before or during the apply (repo exists, blocked scan, prompt
  at end of input, credential pre-flight, failed push) prints no document.
  `--dry-run --json` is unchanged.
- `fix` builds its closing banner from the verification result: green
  `Done` only when every setting checks out, otherwise yellow `Done with
  problems` (#77).
- `trufflehog_mode = native` and `docker` are now strict (#77). If truffleHog
  cannot run (not found, wrong version, or it fails mid-scan), `scan` prints
  its findings and exits `1`, and `create --local`/`--from` exits `1` before
  the repo is created, naming the mode and the reason. Previously both
  printed a warning and fell back to regex. `auto` still falls back, and an
  unrecognised `trufflehog_mode` value is treated as strict instead of as
  `auto`.
- `create --local`/`--from` verify git credentials after the confirmation
  prompt, right before the repo is created, instead of before the scan (#79).
  A hardware security key's touch only proves the key answered at that moment,
  so the check now runs as close to the real push as possible. A credential
  failure still exits `1` before anything is created.
- `create --local` pushes every branch and tag in one `git push` instead of
  three, so a hardware security key needs one touch, not three, and a missed
  touch can no longer leave a half-pushed repo.

### Fixed
- Credential failures over SSH now name the likely cause (#100). A
  pre-flight check that times out says the security key was probably
  waiting for a touch, instead of blaming the network, and the SSH timeout
  is now 45 seconds (it was 15; HTTPS stays at 15). A `Permission denied
  (publickey)` from the pre-flight check, the `--from` scan clone or the
  push now adds which directory the SSH settings were read from and what
  `core.sshCommand` was found there, since `--from` uses the current
  directory and a per-directory key (`includeIf`) silently doesn't apply
  elsewhere. `--debug` prints the discovered `core.sshCommand`.
- `create` and `fix` run without `--yes` and with stdin closed (`< /dev/null`,
  a CI job, an agent subprocess) exited `0` at the confirmation prompt with
  nothing done, indistinguishable from success (#93). They now print
  `--yes is required for unattended runs` on stderr and exit `1`. Typing `n`
  (or an empty line, or Ctrl-C) at the prompt still exits `0`, and an answer
  piped on stdin (`echo y | gh-safe-repo fix ...`) is still honoured.
- The plan-limits tables in the README and the agent skill listed private
  vulnerability reporting as available on free plans with private repos. GitHub
  returns 404 for it there, so `create` and `fix` skip it, as the plan already
  showed; the tables now say so.
- `create --json --local`/`--from` printed the pre-flight scan report on
  stdout ahead of the JSON plan. It now goes to stderr.
- A missed security-key touch (`signing failed for ...-SK`) during the push,
  mirror, or source clone is retried once, after printing `Your SSH security
  key did not confirm. Touch it when it blinks to retry...` on stderr (#79).
  Other git failures are not retried.
- `fix` no longer reports `Repository updated successfully!` when the
  changes failed to apply; it used to print that even when every apply
  raised (#77).
- Under `--json`, `create` and `fix` keep stdout to the JSON document: the
  closing banner, the confirmation prompt and the pre-flight scan report now
  go to stderr (#77).
- `fix` no longer reads private vulnerability reporting as enabled when
  GitHub answers `200 {"enabled": false}`, so a repo with it switched off is
  now planned for an update.

## [0.7.0] - 2026-10-14

### Added
- `scan --json` emits findings as JSON on stdout (progress and warnings move to
  stderr), matching the `--json` convention already used by `create` and `fix`.
  All three severity counts are always present in `summary`.
- An agent skill at `skills/gh-safe-repo/SKILL.md` documenting the
  non-interactive contract, exit codes, plan-limit skips, and the common
  failure modes. It is not under `.claude/skills/`, so it never auto-loads
  while you work in this checkout; point a session at the file directly, or
  symlink it into `~/.claude/skills/` to invoke it from anywhere. See
  `skills/README.md`.

### Fixed
- `create --local` pushes every local branch, not just the checked-out one
  (#86). It used to push only the current branch, which then became the
  repo's default. The default branch is now `init.defaultBranch`, `main`, or
  `master` when present (else the current branch), pushed first and set via
  the API; the plan shows the branch count and default, and branch
  protection targets it.
- The pre-flight regex scan no longer walks ignored files (#84). In a git repo
  it scans only `git ls-files`, matching what is pushed and what truffleHog
  scans; a 7.4 GB working tree with 11 MB tracked used to stall for minutes.
  Files with a NUL byte in their first 8 KB are skipped as binary regardless
  of extension. Ctrl-C now prints `Interrupted.` and exits `130` instead of a
  traceback, and a TTY-only progress line shows the file being scanned.
- A failed code push on `create --local`/`--from` is now fatal (#79). It used
  to print a warning, then the green success banner, and exit `0`, leaving an
  empty repo. It now exits `1`, skips branch/tag protection (there is no
  branch yet), and prints the exact commands to finish: add `origin`, push
  with an explicit `<branch>:<branch>` refspec, then `gh-safe-repo fix`. A
  missed hardware security-key touch (`signing failed for ED25519-SK`/
  `ECDSA-SK`), which git reports as a permissions error, is now named as the
  likely cause.
- `create --local` now actually sets upstream tracking on the original repo
  (#70). The push runs from a temp clone, so the old `git branch
  --set-upstream-to` call always failed (no `origin/<branch>` ref existed) and
  the error was swallowed. The pushed SHAs are now written as
  `refs/remotes/origin/*` so tracking works with no fetch. If wiring can't be
  completed (e.g. an existing `origin` pointing elsewhere, left untouched), a
  warning says why, and the success banner prints `git push -u origin
  <branch>:<branch>` with the real branch name instead of an unusable
  `--set-upstream-to=origin/<branch>` placeholder.
- `--yes` no longer stops at the pre-flight scan prompt. Warnings are accepted
  automatically (matching the prompt's `[Y/n]` default) and critical findings
  stop the run. Previously an unattended `create --local --yes` on a repo with
  any finding printed "Aborted by user." and **exited 0** without creating
  anything, which callers could not distinguish from success. A blocked run now
  exits `1`; a user declining at a real prompt still exits `0`.

### Changed
- ANSI colour is emitted only when the output stream is a terminal and
  `NO_COLOR` is unset, so piped and captured output is plain text.

## [0.6.0] - 2026-08-20

### Changed
- `--config` and `--debug` are now global options: they are accepted before the
  command (`gh-safe-repo --debug fix owner/repo`) as well as after it, matching
  the convention used by `git`, `docker`, and `kubectl`. Previously only the
  post-command form parsed; the pre-command form failed with "unrecognized
  arguments". Existing invocations are unaffected. If both positions are used,
  the later one wins.
- Top-level `--help` lists `--config` and `--debug` under the `options:` heading
  instead of as a trailing line of the description, and colors the `usage:` and
  `examples:` headings to match argparse's own section headings.

## [0.5.0] - 2026-07-05

### Changed
- Plain `create owner/repo` no longer leaves an auto-generated `README.md` in the
  new repo by default. The repo still gets a default branch (still POSTs
  `auto_init=true`, so branch protection works at create time and GitHub assigns
  the account's preferred default-branch name), but the generated `README.md` is
  removed via the Contents API afterward. The previously-ignored `auto_init`
  config key now controls this: set `auto_init = true` to keep the initialized
  README. `--local`/`--from` are unaffected (they always push your own history and
  never create a README). (#54)

## [0.4.0] - 2026-06-13

### Changed
- `create --local PATH` now requires `PATH` to be a git repository. Plain
  directories (non-git) are rejected with a clear error message suggesting
  `git init`. This ensures SSH transport discovery (via `core.sshCommand` /
  `includeIf`) works correctly for multi-account setups. (#59)

## [0.3.0] - 2026-06-12

### Changed
- Branch protection now uses the **Rulesets API by default** (`use_rulesets =
  true`). A single `gh-safe-repo defaults` ruleset covers all configured branches
  and expresses admin bypass via a bypass actor. The classic per-branch path is
  kept for one release cycle behind `use_rulesets = false`. (#43)

### Fixed
- Rulesets read path: `fix`/`scan` now read existing branch rulesets via
  `GET /repos/{owner}/{repo}/rulesets` instead of always reading the classic
  endpoint, so a ruleset-configured repo no longer shows a false "all settings
  missing" diff. (#43)
- Idempotent upsert: `apply()` now `PATCH`es an existing `gh-safe-repo defaults`
  ruleset instead of always `POST`ing, so re-running no longer creates duplicate
  rulesets. (#43)

### Added
- `fix --migrate-branch-protection`: required to convert a repo that still has
  classic branch protection over to a ruleset. Without it, `fix` reports the
  classic protection and skips rather than silently dropping classic-only rules
  (`required_status_checks`, push `restrictions`). With it, the ruleset is created
  and the classic protection is deleted. (#43)

## [0.2.0] - 2026-06-12

### Added
- `[git_transport]` config section with `mode = auto | user_creds | token`,
  restoring a push path for CI/headless environments that have only a
  `GITHUB_TOKEN` (no SSH key, no credential helper). `auto` is the default and
  never switches SSH users to token injection; token-bearing URLs are redacted
  from all output and never written to `.git/config`. (#57)
- Pre-flight credential check (`git ls-remote`) for `--local`/`--from` now
  probes HTTPS as well as SSH, using exactly the same transport the real push
  will use, so credential problems surface before the repo is created. (#48)
- `fix` can target repos the authenticated user does not own (org repos,
  collaborator access) — requires admin permission on the target; `--debug`
  prints the resolved repo identity. (#41)
- `create` success output includes clone/set-upstream instructions for the new
  repo. (#51, #53)

### Changed
- `GITHUB_TOKEN` now takes priority over `gh auth token` for API calls,
  so a specific account can be targeted without switching the active `gh`
  session. (#50)
- `has_wiki`, `has_issues`, and `has_projects` are opt-in: omitted from config
  means the tool never touches them. (#56)
- Git push and clone use the user's own git credentials (SSH key or credential
  helper) instead of the OAuth token, avoiding the `workflow`-scope failure
  when pushing `.github/workflows/*`. (#46)
- Config disabling all three merge strategies is rejected up front instead of
  failing with a GitHub 422. (#36)
- Credential/access errors from `fix` distinguish a missing repo from a
  wrong-account or permissions mismatch. (#55)

### Fixed
- Per-directory `core.sshCommand` (set via `includeIf`) is propagated into the
  temp-dir push subprocess — fixes pushes for multi-account SSH/YubiKey
  setups. (#48)
- Repo creation retries the settings PATCH after a 404 caused by GitHub's
  eventual consistency immediately after repo creation. (#35)
- Owner casing is canonicalized for git push URLs and API calls; redirected
  pushes no longer reject workflow files. (#44)
- Pre-flight scan skips untracked AI context files instead of flagging them.

## [0.1.0] - 2026-02-27

Initial release (Phases 1–4): `create`, `fix`, and `scan` subcommands; plugin
architecture for repository settings, Actions policy, branch protection, tag
protection (Rulesets), and security features; plan/apply flow with `--dry-run`;
pre-flight secret scanning via truffleHog (native or podman/docker) with regex
fallback; GitHub plan/visibility detection with graceful skips.
