# gh-safe-repo

[![CI](https://github.com/AriESQ/gh-safe-repo/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/AriESQ/gh-safe-repo/actions/workflows/ci.yml)

Create GitHub repositories with safe defaults applied, in one command.

```
gh-safe-repo new <owner/repo>
```

What it sets up depends on who can see the repo:

- **Every repo:** locked-down Actions and immutable releases.
- **Public repos:** also branch protection, immutable tags, Dependabot,
  secret scanning with push protection, and private vulnerability reporting.

New repos are private unless you pass `--public`. For private repos on a paid
plan, see [GitHub plan limitations](#github-plan-limitations).

The same tool audits and fixes repos you already have, and scans local code
for secrets before you publish it.

> **Status:** the core workflow is stable and verified end to end, but the
> CLI is still being polished. Expect occasional breaking changes before 1.0.

## Contents

- [What you get](#what-you-get)
- [Install](#install) — and [shell completion](#shell-completion), [config file](#config-file)
- [Quick start](#quick-start)
- [Commands](#commands)
- [CLI reference](#cli-reference)
- [Output](#output) — plan table, JSON, verification, exit codes
- [Safe defaults](#safe-defaults)
- [Pushing code](#pushing-code) — `push` and `copy`
- [Pre-flight scanner](#pre-flight-scanner)
- [Configuration](#configuration)
- [GitHub plan limitations](#github-plan-limitations)
- [Using with an AI agent](#using-with-an-ai-agent)
- [How it works](#how-it-works)
- [Development](#development)

## What you get

A new GitHub repo has no branch protection and no Dependabot alerts, and its
workflows can run any action from anyone, without pinning it to a commit.
`gh-safe-repo` shows you a plan of what it will change before it touches
anything.

**Every repo**

- **Private by default.** Pass `--public` to make it public.
- **Actions locked down.** Read-only token, no self-approving PRs, SHA-pinned
  actions, GitHub-owned and verified creators only.
- **Immutable releases.** Once a release is published, its assets and tag
  are locked and the tag name can never be reused. See
  [Immutable releases](#immutable-releases) for how this changes cutting a
  release.
- **Pre-flight secret scan.** When pushing existing code, the working tree
  and git history are scanned locally first.
- **Opt-in extras.** Wiki, projects and issues are left alone unless you
  manage them in config.

**Public repos**

- **Branch protection.** PR required, one approving review, stale reviews
  dismissed, conversations resolved, no force pushes, no branch deletion.
- **Immutable tags.** Release tags cannot be rewritten or deleted.
- **Dependabot on.** Vulnerability alerts plus automatic fix PRs.
- **Secret scanning with push protection.** Commits containing supported
  secrets are blocked.
- **Private vulnerability reporting.** Researchers can reach you privately.

Every setting is configurable. See [Safe defaults](#safe-defaults) for the
exact values and [Configuration](#configuration) for how to change them.

### What it does not set up

`gh-safe-repo` changes settings on GitHub. It does not add files to your
repo, so these are yours to add:

- `.github/dependabot.yml`, which turns on Dependabot **version** updates.
  Alerts and security updates are settings and need no file.
- Workflows, including checks such as zizmor and CodeQL. An action that is
  not from GitHub or a verified creator also needs an
  [allow pattern](#allowing-other-actions).

## Install

Requirements:

- Python 3.10+
- [`gh` CLI](https://cli.github.com/) logged in (`gh auth login`), or
  `GITHUB_TOKEN` set in the environment
- [`uv`](https://docs.astral.sh/uv/) and `git` to install
- truffleHog v3 (optional) for the pre-flight scanner. It is found on `PATH`
  or run via podman/docker; without either, a regex scanner is used.

Pushing code with `push` or `copy` also needs your normal git
credentials for GitHub. See [Pushing code](#pushing-code).

```bash
uv tool install git+https://github.com/AriESQ/gh-safe-repo@stable
gh-safe-repo --help
```

`stable` is a branch that always points to the latest release. To upgrade to
a newer one:

```bash
uv tool upgrade gh-safe-repo
```

To stay on one release, install its tag instead, e.g. `@v0.16.3`; `upgrade`
then leaves it there. gh-safe-repo is not published on PyPI, so
`uv tool install gh-safe-repo` does not install this project.

`uv` does not set up shell completion; that is one more line, below. To run or
install from a checkout, see [Development](#development).

### Shell completion

Completion for bash, zsh and fish covers the commands, each command's
options, files after `--config` and directories for `push` and `scan`. The
scripts are generated from the CLI's own argument parser, so they list
exactly the options your installed version accepts. Either load them from
the installed command, which keeps them current across upgrades:

```bash
# bash: add to ~/.bashrc
source <(gh-safe-repo --completion bash)

# zsh: add to ~/.zshrc, after compinit
source <(gh-safe-repo --completion zsh)

# fish: add to ~/.config/fish/config.fish
gh-safe-repo --completion fish | source
```

or copy the pre-generated files in [`completions/`](completions/) into each
shell's standard directory (copy them again after upgrading):

```bash
# bash (needs the bash-completion package)
cp completions/gh-safe-repo.bash ~/.local/share/bash-completion/completions/gh-safe-repo

# zsh: any directory on $fpath, ahead of compinit
cp completions/_gh-safe-repo ~/.zsh/completions/_gh-safe-repo

# fish
cp completions/gh-safe-repo.fish ~/.config/fish/completions/gh-safe-repo.fish
```

Completion is registered for the installed `gh-safe-repo` command, not for
`./gh-safe-repo` in a checkout. `--completion`
is deliberately left out of `--help` and out of the completion itself.

For packagers: install the three files from `completions/` (in Homebrew,
`bash_completion.install "completions/gh-safe-repo.bash" => "gh-safe-repo"`,
`zsh_completion.install "completions/_gh-safe-repo"`,
`fish_completion.install "completions/gh-safe-repo.fish"`), or generate them
at build time with `generate_completions_from_executable(bin/"gh-safe-repo",
shell_parameter_format: "--completion=")`.

### Config file

None is needed: every setting has a safe default. To change one, create
`gh-safe-repo.ini`. The first of these that applies is used:

1. `--config PATH`
2. `./gh-safe-repo.ini`
3. `$XDG_CONFIG_HOME/gh-safe-repo/gh-safe-repo.ini` (`~/.config` if unset)

Only one file is read, and other names, such as `config.ini`, are ignored.

Start from [`gh-safe-repo.ini.example`](gh-safe-repo.ini.example). Everything
in it is commented out, so a plain copy sets nothing; uncomment only what you
want to set, because `fix` and `audit` enforce every key you write, even over
a value someone chose on the repo. `gh-safe-repo config` shows which file was
loaded and the settings in effect, and `config --diff` the differences from the
defaults: see [Show the settings in effect](#show-the-settings-in-effect). For
the details, see [Configuration](#configuration).

## Quick start

**1. Preview.** `--dry-run` makes no API calls and creates nothing.

```
$ gh-safe-repo new AriESQ/demo-repo --dry-run

Configuring AriESQ/demo-repo...

Planned Changes
Type    Category           Setting                           Value / Note
------  -----------------  --------------------------------  ----------------------------------------------------------------
ADD     repo               repository                        AriESQ/demo-repo
DELETE  file               readme                            README.md
ADD     actions            enabled                           True
UPDATE  actions            allowed_actions                   'all' → 'selected'
ADD     actions            github_owned_allowed              True
UPDATE  actions            verified_allowed                  False → True
ADD     actions            patterns_allowed                  []
UPDATE  actions            sha_pinning_required              False → True
ADD     actions            default_workflow_permissions      read
ADD     actions            can_approve_pull_request_reviews  False
SKIP    branch_protection  branch_protection                 Branch protection requires a public repo or paid GitHub plan
SKIP    security           dependabot_alerts                 Requires a public repo or paid GitHub plan
SKIP    security           secret_scanning                   Requires a public repo or paid GitHub plan
SKIP    security           dependabot_security_updates       Requires a public repo or paid GitHub plan
SKIP    security           private_vulnerability_reporting   Requires a public repo or paid GitHub plan
SKIP    security           dependency_graph                  Requires a public repo or paid GitHub plan
SKIP    security           secret_scanning_push_protection   Requires a public repo or paid GitHub plan
SKIP    tag_protection     tag_protection                    Tag protection rulesets require a public repo or paid GitHub plan
ADD     releases           immutable_releases                True

11 change(s) to apply, 8 skipped

Dry run — no changes made.
```

Every Actions setting is written to a new repo, including ones shown as `ADD`
that usually match what GitHub would have set anyway.

The `SKIP` rows are what a private repo on a free plan looks like: the tool
leaves those settings alone and says so. GitHub does offer Dependabot on these
repos, and the tool does not turn it on yet. See [GitHub plan
limitations](#github-plan-limitations).

**2. Apply.** Drop `--dry-run`. You see the same plan, then a confirmation
prompt (`--yes` skips it).

```bash
gh-safe-repo new AriESQ/demo-repo
```

**3. Start working.** On success you get a **Verified** section (every
setting read back from GitHub) and a banner with ready-to-paste commands:

```
╭─ Done ───────────────────────────────────────────────────╮
│   Repository created successfully!                       │
│   https://github.com/AriESQ/demo-repo                    │
│                                                          │
│   Add remote to existing repo:                           │
│   SSH  : git remote add origin git@github.com:AriESQ/…   │
│   HTTPS: git remote add origin https://github.com/…      │
│                                                          │
│   Clone fresh:                                           │
│   SSH  : git clone git@github.com:AriESQ/demo-repo.git   │
│   HTTPS: git clone https://github.com/AriESQ/demo-…      │
╰──────────────────────────────────────────────────────────╯
```

Your preferred protocol (`gh config get -h github.com git_protocol`) is
listed first.

## Commands

### Create an empty repo

```bash
gh-safe-repo new <owner/repo>            # private (default)
gh-safe-repo new <owner/repo> --public   # public: branch and tag protection apply
```

The repo is initialized so a default branch exists (branch protection needs
one), then the auto-generated `README.md` is deleted so you start clean. Set
`auto_init = true` in config to keep it. The owner must match your
authenticated account; this guards against mistakes on multi-account
systems. Otherwise the run stops with `The GH CLI token for <user> cannot
create <owner/repo>. Nothing was created.` (see [Which account
pushes](#which-account-pushes)).

### Push an existing local project

```bash
gh-safe-repo push ~/projects/myapp <owner/repo>
```

Scans the directory for secrets, creates the repo, pushes every branch and
tag, then sets `origin` and upstream tracking in your original directory so
`git push` works immediately. An `origin` that already points elsewhere is
left alone and the banner tells you what to run instead. Afterwards every
pushed branch and tag is checked against GitHub SHA for SHA. Details in
[Pushing code](#pushing-code).

The directory needs at least one commit. For a project you have only just
`git init`-ed, see [Starting from a directory with no commits](#starting-from-a-directory-with-no-commits).

### Copy an existing repo

```bash
gh-safe-repo copy <owner/source> <owner/repo>
gh-safe-repo copy <owner/priv> <owner/pub> --public   # scanned thoroughly first
```

Clones the source with full history, scans it, pushes every branch and tag
into the new repo, and copies the source's default branch, description and
topics. Pull requests (GitHub's read-only `refs/pull/*`) are not copied. The result
is a new repository, not a GitHub fork: it has no "forked from" link. If you
abort at the scan, no code reaches GitHub.

### Audit a repo you already have

```bash
gh-safe-repo audit <owner/repo>           # what is out of compliance? exit 3 if anything
gh-safe-repo audit <owner/repo> --json    # the same, as a plan document
```

Read-only. `audit` fetches each setting and prints `UPDATE` for what differs,
`PRESERVE` for what differs but is left alone (see [What `fix` leaves
alone](#what-fix-leaves-alone)), or one line, `All settings compliant.`, when
nothing does. It never prompts and never changes anything. The exit code
makes it a CI gate: `0` when compliant, `3` when `fix` would change
something; `PRESERVE` rows are not drift. You need admin on the repo, which
may be owned by an org or another account. When the repo's owner is not the
authenticated account, the header names the account doing the work
(`Auditing acme/widgets as alice...`), so a run under the wrong `gh`
account is visible without `--debug`.

### Fix a repo you already have

```bash
gh-safe-repo fix <owner/repo>             # apply the missing defaults
gh-safe-repo fix <owner/repo> --yes       # no prompt, for scripts
gh-safe-repo fix <owner/repo> --dry-run   # the audit, exit 0 like every dry run
```

`fix` runs the same audit, shows the plan, confirms, and only calls the API
for real changes. It is settings-only (no secret scanning). Afterwards every
changed setting is read back from GitHub.

#### What `fix` leaves alone

An existing repo has history. If a setting differs from what a brand-new
repo would have, a person (or an upstream project you `copy`'d) chose it.
`fix` and `audit` compare each setting three ways, like a merge: GitHub's
default (the base), the repo's current value (theirs) and the safe default
or your config (ours).

**A key you write in your config wins** over what is on the repo, and what is on
the repo wins over our defaults, except where it weakens security. Section
headers only organize the file. The table below is for settings you have not
written:

| Current value | Tier | `fix` does |
|---|---|---|
| Equals the desired value | any | nothing (`SKIP`, already correct) |
| Still GitHub's default | any | `UPDATE`. Nobody chose it |
| Changed from the default | preference | `PRESERVE`. Someone chose it; the value is kept |
| Changed from the default, stricter than ours | security | `PRESERVE`. Never weakens a stricter posture |
| Changed from the default, weaker than ours and than the default | security | `UPDATE`, marked `⚠ weakened from default` |
| Changed from the default, between the default and ours | security | `UPDATE`. Someone tightened it, but not as far as ours |

Security-tier settings are branch and tag protection rules, Actions
enforcement (`allowed_actions`, SHA pinning, workflow permissions, fork PR
approval), everything under `[security]` and immutable releases
(`[releases]`). Preference-tier settings are
everything under `[repo]` (wiki, merge strategies, ...), whether Actions is
enabled at all, and the branch-protection policy knobs (`enforce_admins`,
`required_conversation_resolution`, `use_rulesets`).

A setting that only takes effect under a particular parent value is tied
to that parent. The selected-actions sub-settings (`github_owned_allowed`,
`verified_allowed`, `patterns_allowed`) only apply while `allowed_actions`
is `selected`, so when the parent is preserved at `local_only` or `all` they
are reported as `SKIP` (`Not applicable while allowed_actions is
'local_only' (preserved)`) rather than as drift.

**Turning Actions on or off.** `[actions] enabled` is applied by every command.

- A repo with Actions disabled is stricter than any policy, so `fix` leaves it
  disabled (`PRESERVE`). Only `enabled = true` written in your config file, or
  `--all`, turns it back on.
- While Actions stays disabled, the policy settings (`allowed_actions`, the
  settings under it and `sha_pinning_required`) are `SKIP`. Workflow
  permissions and fork PR approval are still checked.
- `enabled = false` disables Actions, with a warning. Turning it back on later
  keeps the allow and block patterns, but resets "Allow actions created by
  GitHub", "Allow actions by Marketplace verified creators" and SHA pinning.

A ruleset counts as protection only when its enforcement is `active`. If the
gh-safe-repo branch or tag ruleset has been set to `disabled` (or
`evaluate`), `audit` reports its rules as off and `fix` re-enables the
existing ruleset. It does not create a second one.

**Block patterns are kept.** A `patterns_allowed` entry with the `!` prefix
blocks what it matches, which can be a whole organization (`!octo-org/*`) or
repository. `fix` adds the repo's block patterns to the list it writes,
and `audit` does not report them as drift. Only `--all` replaces the list with
exactly what your config says, with a
`⚠ removes block pattern <pattern>` warning. A block pattern wins over an allow
pattern, so one kept from the repo also blocks anything your config allows
that it matches.

**Actions in use.** When the plan changes which actions may run
(`allowed_actions`, `patterns_allowed`, `verified_allowed`,
`github_owned_allowed` or `sha_pinning_required`), the plan gets a
`Warnings` block before the confirmation prompt:

- `⚠ removes allow pattern <pattern>` for each entry the new
  `patterns_allowed` drops.
- `⚠ would block N actions in M workflows`: the `uses:` references in
  `.github/workflows/*.yml` / `*.yaml` on the default branch (read through the
  contents API, read-only; local composite actions are followed) that run
  today and would not under the new policy. Each one names the file and line
  and why: not GitHub-owned or matched by an allow pattern, `allowed_actions = local_only`,
  or not pinned to a full-length commit SHA. For an unpinned reference the
  SHA its tag resolves to now is printed (`→ pin: owner/action@<sha>  # v4`)
  so pinning is copy-paste.
- `? cannot confirm N actions ... will still run`: references allowed only
  if their creator is verified. GitHub has no API for verified-creator
  status, so these are reported as unknown, not blocked. Local `./`
  actions are always allowed and never reported.

`docker://` references run only under `allowed_actions = all`; GitHub
blocks them under `selected` (even with verified creators allowed) and
`local_only`, so they are reported as blocked. Allow and block patterns are
matched against the full `owner/repo@ref`: `astral-sh/setup-uv` with no
`@` part matches no version at all, so write `astral-sh/setup-uv@*`.

These are warnings only. The change is still applied as planned (allow
patterns are replaced, not merged), including under `--yes`, and the exit
code is unchanged. To keep an action, add it to `patterns_allowed` in your
config, pin it, or leave the key unwritten so a stricter or
hand-tuned value is preserved. Only the default branch is scanned;
workflows on other branches run under the same policy. `push` scans the
local default branch with `git` (also under `--dry-run`); `copy` scans the
source repo, and skips the scan under `--dry-run` (no API calls) with an
`actions_scan_skipped` warning.

Two ways to enforce a `PRESERVE` row:

- **Write the key in your config.** `has_wiki = false` under `[repo]` means "I
  want this enforced", whatever someone changed on the repo. Only that key is
  affected.
- **`--all`.** Treat every difference as a change, on `audit` and `fix`
  alike. This is "apply my whole config", not a factory reset.

Writing a key is also how you keep a value instead of having it updated: set
it to what the repo has. This includes a value that is GitHub's default, because
a default someone chose on purpose looks the same as one nobody touched.

`new`, `push` and `copy` never preserve anything: a repo that does not exist
yet has no history to respect.

### Scan local code

```bash
gh-safe-repo scan                   # the current directory
gh-safe-repo scan ./src && git push # exit 1 on critical findings
```

Local only. Nothing is sent to GitHub. See [Pre-flight scanner](#pre-flight-scanner).

### Show the settings in effect

```bash
gh-safe-repo config          # every setting, and which file was loaded
gh-safe-repo config --diff   # only values that differ from the defaults
```

`config` is offline: it reads the config file and nothing else. The output is
itself a config file. Keys your file writes are uncommented and the rest are
commented out, so saving it enforces nothing new:

```bash
gh-safe-repo config > gh-safe-repo.ini.new
```

With `--diff`, a key your file writes with its default value is not listed,
so do not use that output to replace your file.

It also checks the file. Unknown sections and keys are warnings (exit `0`). A
value that cannot be used, such as `sha_pinning_required = ture`, or a file
that cannot be parsed, is an error (exit `1`). Every other command that reads
the file stops on the same errors, before doing anything. `--json` gives `file`,
`lookup`, `errors`, `warnings` and `settings` (`section`, `key`, `value`,
`default`, `from_file`).

To see what would change on a repo, use `audit` or `fix --dry-run`.

## CLI reference

```
gh-safe-repo [--config PATH | --no-config] [--debug] <command> ...
gh-safe-repo -v | --version

new    <owner/repo>                   [--public] [--dry-run] [--yes] [--json]
push   <path> <owner/repo>            [--public] [--dry-run] [--yes] [--json]
copy   <src-owner/repo> <owner/repo>  [--public] [--dry-run] [--yes] [--json]
audit  <owner/repo>                   [--all] [--json]
fix    <owner/repo>                   [--all] [--dry-run] [--yes] [--json] [--migrate-branch-protection]
scan   [path]                         [--json]
config                                [--diff] [--json]
```

Two rules cover the options. Every command that creates a repo takes
`--public`. Every command that changes GitHub takes `--dry-run`, `--yes` and
`--json`; `audit` and `scan` are read-only and take only `--json`, and
`config` takes `--diff` and `--json`. The two
existing-repo commands, `audit` and `fix`, share `--all`. The one
command-specific flag is `fix --migrate-branch-protection`.

Where a command takes two positionals, the source comes first and the new
repo second, as with `cp`. Every GitHub-targeting command takes `owner/repo`
(for example `myuser/my-repo`). For `new`, `push` and `copy`, the
owner of the new repo must be your authenticated account.

**Global options**

`--config`, `--no-config` and `--debug` may go before or after the command;
if given twice, the later one wins.

| Option | Description |
|---|---|
| `--config PATH` | Config file to use (default: `./gh-safe-repo.ini`, then XDG; see [Configuration](#configuration)) |
| `--no-config` | Ignore config files and use built-in defaults only. Cannot be combined with `--config` |
| `--debug` | Print every API call and response. For `audit` and `fix`, also the resolved repo identity (id, full name, owner type) |
| `-v`, `--version` | Print `gh-safe-repo <version>` and exit 0. Top-level only: it goes before any command and needs none. `-h` also shows the version on its first line |

**`new <owner/repo>`, `push <path> <owner/repo>`, `copy <src-owner/repo> <owner/repo>`**

| Option | Description |
|---|---|
| `--public` | Create a public repo (default: private) |
| `--dry-run` | Print the plan and make no API calls. `push` and `copy` skip the pre-flight scan too |
| `--yes`, `-y` | Skip the confirmation prompt. Scan warnings are accepted; critical findings still stop the run (exit `1`). Required when stdin is not a terminal |
| `--json` | Emit the plan as JSON on stdout. On a real run it is printed once at the end with a `verification` block |

`push` requires `path` to be an initialized git repository and runs the
pre-flight scan on it. `copy` clones the source with full history and
scans the clone. Both work for private and public destinations.

**`audit <owner/repo>`**

| Option | Description |
|---|---|
| `--all` | Report every differing setting as `UPDATE`, including ones a person changed from GitHub's default (no `PRESERVE` rows). See [What `fix` leaves alone](#what-fix-leaves-alone) |
| `--json` | Emit the plan as JSON on stdout |

Exits `3` when anything would change, `0` when compliant. `PRESERVE` rows
are not drift: a repo with only `PRESERVE` rows prints the table and exits `0`.

**`fix <owner/repo>`**

| Option | Description |
|---|---|
| `--all` | Apply every differing setting, including ones a person changed from GitHub's default (no `PRESERVE` rows). See [What `fix` leaves alone](#what-fix-leaves-alone) |
| `--dry-run` | Show the settings diff without applying it (exit `0`) |
| `--yes`, `-y` | Skip the confirmation prompt. Required when stdin is not a terminal |
| `--migrate-branch-protection` | Convert classic branch protection to a ruleset. See [Branch protection](#branch-protection) |
| `--json` | Emit the plan as JSON on stdout. On a real run it is printed once at the end with a `verification` block |

**`scan [path]`**

| Option | Description |
|---|---|
| `--json` | Emit findings as JSON on stdout |

`path` defaults to the current directory.

**Shell completion**

`gh-safe-repo --completion {bash,zsh,fish}` (also `--completion=bash`)
prints a completion script to stdout and exits `0`; no command is needed.
It is hidden from `--help`. See [Shell completion](#shell-completion).

## Output

### Plan table

The `Type` column is colourised in a terminal. Colour is dropped when stdout
is not a terminal or `NO_COLOR` is set.

| Type | Meaning |
|---|---|
| `ADD` | New setting being applied |
| `UPDATE` | Existing setting being changed. `⚠ weakened from default` after the arrow means someone relaxed a security control below GitHub's default and `fix` is restoring it |
| `DELETE` | Setting or file being removed |
| `PRESERVE` | `audit`/`fix` only: the setting differs but a person changed it from GitHub's default, so it is kept. The note says why: `(changed from default)` or `(stricter than 1)`. See [What `fix` leaves alone](#what-fix-leaves-alone) |
| `SKIP` | Nothing to do: already correct, or unavailable on this plan/visibility |

The summary line counts them separately: `2 change(s) to apply, 3 preserved,
4 skipped`.

A `Warnings` block after the table lists what an Actions-policy change would
break (see [Actions in use](#what-fix-leaves-alone)):

```
Warnings
  ⚠ removes allow pattern astral-sh/setup-uv
  ⚠ would block 2 actions in 1 workflow (branch main):
      actions/checkout@v4  .github/workflows/ci.yml:12
        - not pinned to a full-length commit SHA
        → pin: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683  # v4
      astral-sh/setup-uv@v5  .github/workflows/ci.yml:15
        - not GitHub-owned or in patterns_allowed
        - not pinned to a full-length commit SHA
```

### JSON

With `--json`, the document is the only thing on stdout. Progress, warnings,
prompts and the banner go to stderr.

- `audit --json` and `--dry-run --json` print the plan immediately.
- A real `new`/`push`/`copy`/`fix` run prints the plan once at the end with a
  `verification` block. Without `--yes` the plan table is shown on stderr
  before the prompt. Declining the prompt prints the document without
  `verification`.
- A run that stops with exit `1` or `2` before or during the apply prints no
  document: stdout is empty and the error is on stderr.

```json
{
  "changes": [
    { "type": "update",   "category": "actions",           "key": "default_workflow_permissions", "old": "write", "new": "read", "reason": null,
      "tier": "security",   "github_default": "read",  "weakened": true },
    { "type": "preserve", "category": "repo",              "key": "has_wiki",                     "old": false,   "new": true,   "reason": "changed from default",
      "tier": "preference", "github_default": true,    "weakened": false },
    { "type": "skip",     "category": "branch_protection", "key": "branch_protection",            "old": null,    "new": null,   "reason": "Branch protection requires a public repo or paid GitHub plan",
      "tier": null,         "github_default": null,    "weakened": false }
  ],
  "summary": { "update": 1, "preserve": 1, "skip": 1 },
  "warnings": [
    { "kind": "allow_pattern_removed", "message": "removes allow pattern astral-sh/setup-uv",
      "pattern": "astral-sh/setup-uv" },
    { "kind": "actions_blocked", "message": "would block 1 action in 1 workflow",
      "branch": "main", "source": "alice/demo", "workflows_scanned": 2,
      "actions": [
        { "uses": "actions/checkout@v4", "kind": "action", "workflow": ".github/workflows/ci.yml",
          "file": ".github/workflows/ci.yml", "line": 12,
          "reasons": ["not pinned to a full-length commit SHA"],
          "pin": "actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683" }
      ] }
  ]
}
```

`warnings` is always present (often `[]`) and never changes what is applied
or the exit code. `kind` is one of `allow_pattern_removed` (`pattern`), `actions_disabled`,
`actions_blocked` and `actions_unknown` (`branch`, `source`,
`workflows_scanned`, `actions[]`: `uses`, `kind` = `action` /
`reusable_workflow` / `docker`, `workflow`, `file` (differs from `workflow`
for a step inside a local composite action), `line`, `reasons[]`, optional
`pin`), or `actions_scan_skipped` (`reason`: `copy --dry-run`, or the
workflows could not be read). Under `--json --yes` the warnings are also
printed on stderr.

`summary` only lists types present in the plan; use `.get("delete", 0)`
rather than assuming all five keys. Every change carries the merge context
from [What `fix` leaves alone](#what-fix-leaves-alone): `tier` (`security`,
`preference`, or `null` for rows that are not a per-key setting),
`github_default` (what a new repo holds; `null` when not applicable) and
`weakened` (`true` on an `UPDATE` that restores a security control someone
relaxed below GitHub's default).

`--json` documents are ASCII: control and non-ASCII characters in file names
and other values are JSON-escaped (`\u001b`), and parse back to the exact
original text.

`scan --json`:

```json
{
  "findings": [
    { "severity": "critical", "category": "secret", "file_path": "app/config.py", "line_number": 12,
      "rule": "AWS Access Key", "match": "[redacted]", "commit": "", "timestamp": "" }
  ],
  "summary": { "critical": 1, "warning": 0, "info": 0 },
  "skipped_committed_dirs": [],
  "engine": { "configured": "auto", "used": "trufflehog-native", "fell_back": false, "error": null }
}
```

All three severity keys are always present. Secret matches are `[redacted]`.
`commit` and `timestamp` are set only for findings truffleHog located in git
history. `engine` records what actually ran: `configured` is the effective
`trufflehog_mode`, `used` is `trufflehog-native`, `trufflehog-container` or
`regex`, and `fell_back` is `true` when truffleHog was attempted but could
not run. `error` is `null` unless a strict mode (`native`/`docker`) could not
run truffleHog; it then holds the same message `scan` prints on stderr, and
the findings are the regex scanner's only, so an empty list is not a clean
scan.

### Verification

After applying, the creating commands and `fix` read every changed setting back from
GitHub and print one row per setting. Only settings the run changed are
re-read; `SKIP` rows are not. GitHub is briefly inconsistent after a write,
so a wrong or unreadable value is re-read after 1s, 2s and 4s before it is
reported.

```
Verified
  ✓ security/dependabot_alerts
  ✗ repo/has_wiki: expected False, GitHub has True
  ? actions/fork_pr_approval_policy: could not read it back
  → Run `gh-safe-repo fix alice/demo --yes` once more; if it still does not stick, ...
```

| Mark | Status | Meaning | Exit |
|---|---|---|---|
| `✓` | `ok` | GitHub holds the requested value | `0` |
| `✗` | `mismatch` | GitHub holds something else | `3` |
| `?` | `unknown` | Could not be read back (permission or server error) | `0`, with a warning |

The creating commands add checks that only a new repo needs:

| Check | Passes when | On failure |
|---|---|---|
| `repo/repository` | the new repo is found | exit `1`; nothing else is checked |
| `repo/visibility` | visibility is what you asked for | exit `1`, with the `gh repo edit --visibility` command |
| `file/readme` | the auto-generated README is gone (`new` without `auto_init = true`) | exit `3`, with the `gh api` command to delete it |
| `repo/description`, `repo/topics` | `copy`: copied from the source | exit `3`, with the `gh repo edit` command |
| `branch_protection/protected_branches`, `tag_protection/protected_tags` | the ruleset covers the default branch and configured tag patterns | exit `3` |
| `code/branches`, `code/tags` | `push`: every pushed ref is on GitHub at the pushed SHA. `copy`: every branch and tag of the source is on the new repo at the source's SHA. Annotated tags compare by tag object SHA | exit `1`, with the push or copy commands to re-run |
| `repo/default_branch` | `push`/`copy`: the default branch is the one chosen | exit `3`, with the `gh repo edit --default-branch` command |
| `local/origin`, `local/tracking` | `push`: your repo's `origin` is the new repo and the current branch tracks it | warning only (`"advisory": true`), with the `git remote` or `git push -u` command. An `origin` that already pointed elsewhere is reported as left alone |

Remote refs are read through the REST API, not `git ls-remote`, so
verification costs no extra SSH connection or hardware-key touch. The banner
is green `Done` when every check is `ok` (advisory warnings aside), yellow
`Done with problems` on a mismatch, and red `Failed` on a fatal check.

With `--json`:

```json
"verification": {
  "ok": false,
  "checks": [
    { "category": "repo", "key": "has_wiki", "status": "mismatch",
      "expected": false, "actual": true, "fatal": false, "advisory": false,
      "remediation": "Run `gh-safe-repo fix alice/demo --yes` once more; ..." }
  ],
  "summary": { "ok": 3, "mismatch": 1, "unknown": 0 }
}
```

All three `summary` keys are always present. `actual` is `null` for
`unknown`. An advisory check counts as a `mismatch` and makes `ok` false but
never changes the exit code. For `code/branches` and `code/tags`, `expected`
is the `{name: sha}` map that was pushed and `actual` is GitHub's SHA for
each name (`null` when missing). The block is absent on `--dry-run` and when
you decline the prompt; when there is nothing to change it is present with
no checks and `"ok": true`.

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Success, or the user declined at an interactive prompt. For `audit`, the repo is compliant (`PRESERVE` rows do not count). For the mutating commands, success means everything applied was read back and verified |
| `1` | Operational failure: auth, permissions, API error, a pre-flight scan that blocked the run, a confirmation prompt that hit end of input without `--yes`, a credential pre-flight failure (including an SSH key that belongs to a different account than the token), or a failed code push (the repo exists but may be empty or hold only some branches and tags; recovery commands are printed). For `create`, also a fatal verification check. For `scan`, also critical findings present |
| `2` | Usage error: bad `owner/repo`, path is not a directory or not a git repo, the `push` path is a git repo with no commits (or no local branch), `--config` with `--no-config`, an unknown flag. Nothing was created |
| `3` | `audit` found settings that `fix` would change (`ADD`/`UPDATE`/`DELETE` rows; never `PRESERVE`). Or a mutating command applied the changes but at least one did not stick when read back |
| `130` | Interrupted with Ctrl-C |

An unattended run never exits `0` without doing the work. With no terminal
and no `--yes`, or with `--yes` and critical scan findings, the command
reports why and exits `1`. If stdin is closed (`< /dev/null`, a CI job, an
agent subprocess) it prints `--yes is required for unattended runs` and
exits `1`. An answer piped on stdin counts: `echo y | gh-safe-repo fix
<owner/repo>` applies, and `n`, an empty line or Ctrl-C at the prompt
declines (exit `0`).

## Safe defaults

### Repository

| Setting | GitHub default | Safe default | Notes |
|---|---|---|---|
| Visibility | Public | **Private** | `--public` to override |
| Wiki, projects, issues | Enabled | Not managed | Opt in with `has_wiki = false` etc. in `[repo]`. Free private repos have no wiki, and GitHub ignores `has_wiki = true` there |
| Delete branch on merge | Off | Off | `delete_branch_on_merge = true` for auto-cleanup |
| Merge commit / squash / rebase | On | On | At least one must stay on; GitHub rejects all-off |

### GitHub Actions

| Setting | GitHub default | Safe default |
|---|---|---|
| Actions permissions | Allow all actions and reusable workflows | **Selected**, with *Allow actions created by GitHub* and *Allow actions by Marketplace verified creators* |
| Workflow permissions | Read repository contents and packages permissions | **Read repository contents and packages permissions** |
| Allow GitHub Actions to create and approve pull requests | No | **No** |
| Require actions to be pinned to a full-length commit SHA | No | **Yes** |
| Approval for running fork pull request workflows from contributors (public repos only) | Require approval for first-time contributors | **Require approval for all external contributors** |

GitHub defaults are those of a new repository in a personal account. A repository in an organization inherits the organization's settings.

#### Allowing other actions

With these defaults, an action runs only if it is from GitHub, a verified
creator or your own account. To allow any other action, add an allow pattern for it. For example,
zizmor's action needs one:

```ini
[actions]
patterns_allowed = zizmorcore/zizmor-action@*
```

This works on public and private repos, including private repos on a free
plan. Without the pattern the whole workflow fails to start
(`startup_failure`), not only the step that uses the action. The `@*` is
required. The action must still be pinned to a full-length commit SHA in the
workflow.

### Branch protection

Public repos. For private repos, see [GitHub plan
limitations](#github-plan-limitations).

| Rule | Value |
|---|---|
| Require pull request before merge | Yes |
| Required approving reviews | 1 |
| Dismiss stale reviews on push | Yes |
| Require conversation resolution | Yes |
| Allow force pushes | No |
| Allow branch deletion | No |
| Enforce on admins | No, so owner tooling can push |

Protection is applied with the Rulesets API by default (`use_rulesets =
true`): one `gh-safe-repo defaults` ruleset covers every configured branch,
and admin bypass is expressed as a bypass actor. Set `use_rulesets = false`
for the legacy classic per-branch API, kept for one release cycle.

**Migrating from classic protection.** When `fix` finds classic branch
protection it refuses to convert it unless you pass
`--migrate-branch-protection`, because some classic rules have no equivalent
in the ruleset this tool builds and would be dropped:

- `required_status_checks` (required CI checks)
- `restrictions` (push restrictions by user or team; rulesets model this
  differently via bypass actors)
- per-branch differences, since one ruleset applies the same rules to
  `master` and `main`

With the flag, `fix` creates or updates the ruleset and then deletes the
classic protection on each branch so the two do not stack.

### Tag protection

Public repos. For private repos, see [GitHub plan
limitations](#github-plan-limitations). A ruleset targeting
`*` (configurable via `protected_tags`) enables **restrict updates** and
**restrict deletions**, so tags cannot be force-pushed or deleted. Repo
admins are on the bypass list, matching `enforce_admins = false`.

### Immutable releases

Every repo, on every plan (`[releases] immutable_releases = true`). Once a release
is **published**, GitHub locks it:

- its assets cannot be added, replaced or deleted;
- its tag cannot be moved, and cannot be deleted while the release exists;
- the tag name can never be used again, even after the release, or the whole
  repo, is deleted and recreated;
- a release attestation (tag, commit SHA, assets) is generated.

The title and release notes stay editable, and drafts are not locked. This
changes how you cut a release: a published release can no longer be fixed by
deleting it and recreating it with the same tag. Create it as a **draft**,
attach every asset, then publish. `gh release create TAG FILES...` does that
for you when you pass asset files. Immutability only applies to releases
published after it is turned on.

It complements tag protection: the tag ruleset covers every tag but lets
admins bypass it and locks no assets; immutability covers only tags that
belong to a published release, has no bypass, and locks the assets too.

When an organization policy enforces immutable releases
(`enforced_by_owner`), the row is `SKIP` and the setting is never written.
`immutable_releases = false` leaves the repo's setting as it is; gh-safe-repo never
turns immutability off.

### Security

These apply to public repos. For private repos, see [GitHub plan
limitations](#github-plan-limitations).

| Feature | On a public repo |
|---|---|
| Dependabot alerts | Enabled |
| Dependabot security updates | Enabled; opens PRs for vulnerable dependencies |
| Secret scanning | GitHub turns it on; `fix` turns it back on if it is off |
| Push protection | Enabled; blocks commits containing supported secrets |
| Private vulnerability reporting | Enabled |
| Dependency graph | Turned on by enabling Dependabot alerts; no setting of its own |

## Pushing code

`push` and `copy` both create a new repo and populate it, from a local
git repository or from an existing GitHub repo. Both work for private and
public destinations. Run `gh-safe-repo scan PATH` first if you want to
inspect findings without creating anything.

### Git credentials

Pushes use your own git credentials, not the API token: an SSH key in
`ssh-agent` when `gh config get -h github.com git_protocol` is `ssh`, or an
HTTPS credential helper (`gh auth setup-git` sets one up). This is
deliberate: the OAuth token would need the `workflow` scope to push
`.github/workflows/*`. Where neither exists (CI with only `GITHUB_TOKEN`),
the tool falls back to HTTPS with the token in the URL. See `[git_transport]
mode` in [Configuration](#configuration). Token-bearing URLs are never
written to your `.git/config` and are redacted from all output.

SSH settings such as `core.sshCommand` are read from the git config of the
`push` path, or of the **current directory** for `copy`. If you pick a
key per directory (`includeIf` plus `core.sshCommand`), run `copy` from a
directory where that applies, or ssh falls back to your default key and
fails with `Permission denied (publickey)`. The error then names the
directory and the `core.sshCommand` it found; `--debug` prints it up front.
A `GIT_SSH_COMMAND` in the environment wins over `core.sshCommand`, as it
does for git itself.

#### Which account pushes

gh-safe-repo makes GitHub API calls with the GH CLI token (or
`$GITHUB_TOKEN`). It pushes code with git, using the GH CLI's
`git_protocol` setting: over SSH with your SSH key, over HTTPS with your
git credential helper. The GH CLI's own helper uses the same token as the
API calls; other helpers use whatever account they stored. The API token
and the push credential must both belong to the account that owns the
repository. `gh` stores `git_protocol` per host, not per account, so two
accounts on one machine always share one protocol.

gh-safe-repo never switches accounts and does not look for other `gh`
accounts. When the credential in use can't do the job, the error says
which credential, for which account, and stops:

| Error | Meaning |
|---|---|
| `The GH CLI token for <user> cannot access <owner/repo>.` | `audit`/`fix` (or `copy`'s source): GitHub answered 404. The repo is missing, or private and not visible to `<user>`. |
| `The GH CLI token for <user> does not have admin access to <owner/repo>.` | `audit`/`fix` need admin even to read settings. |
| `The GH CLI token for <user> cannot create <owner/repo>. Nothing was created.` | `new`/`push`/`copy`: the owner is not `<user>`. |
| `The SSH key for <login> cannot push to <owner/repo>. Nothing was created.` | `push`/`copy` over SSH: the key belongs to another account (or is a deploy key). |

When the token comes from an environment variable, the error names it
(`$GITHUB_TOKEN` or `$GH_TOKEN`) instead of `The GH CLI token`. It prints
the variable's name, never its value.

- **SSH:** before creating the repo, the credential check runs `ssh -T
  git@github.com` with the same ssh command the push will use and reads
  which account the key belongs to (`Hi <login>!`). If that is not the
  token's account (compared case-insensitively), the run stops with exit
  `1` and nothing is created. A `Host` alias is not used: gh-safe-repo
  always connects to `git@github.com`. If the answer can't be read (a custom `GIT_SSH`
  program, an unexpected banner), a warning says the account was not
  checked and the plain access check from before runs instead.
- **HTTPS:** not checked. `gh auth git-credential` (set up by `gh auth
  setup-git`) uses the same token as the API calls, including `GH_TOKEN`.
  Other helpers (osxkeychain, Git Credential Manager) return whatever
  account they stored. The token-in-URL fallback always uses the API token.

### `push <path> <owner/repo>`

`path` must be an initialized git repository: a main checkout, a linked
worktree (`git worktree add`) or a submodule checkout. A worktree shares its
refs with the main repository, so pushing from one pushes **every branch of
the main repository**, not only the worktree's branch; the plan's branch
count shows this. Uncommitted changes are never pushed or committed, in any
of the three.

1. The [pre-flight scanner](#pre-flight-scanner) runs on the directory.
2. You review findings and confirm, or abort.
3. Your git credentials for `github.com` are checked: over SSH, `ssh -T`
   also confirms the key belongs to the authenticated account (see [Which
   account pushes](#which-account-pushes)); over HTTPS, a `git ls-remote`.
   It is one connection, so one touch on a hardware key, and a missed touch
   is retried once. This runs right before creation so the touch is close
   to the real push. The check waits up to 45 seconds over SSH and 15 over
   HTTPS; a timeout says the key was probably waiting for a touch.
4. The repo is created; Actions, security and immutable-release settings are applied.
5. Every local branch and tag is pushed in a single `git push` from a bare
   clone, so branches other than the checked-out one are included and a
   hardware key needs one touch. The default branch is pushed first and
   then set via the API. A missed key touch is retried once.
6. Branch and tag protection are applied, now that the branch exists.
7. `origin` and upstream tracking are set in your original repo.
8. [Verification](#verification): pushed refs, default branch, and local
   `origin`/tracking.

The default branch is chosen from the local branches in this order:
`init.defaultBranch` if set, then `main`, then `master`, then the checked-out
branch. The plan shows the branch count and the chosen default.

#### Starting from a directory with no commits

`push` needs something to push. A directory that is `git init`-ed but has no
commits is refused with exit `2` before the scan, before any GitHub call and
before anything is created, with `--dry-run` as well. Untracked or staged
files do not count: only a commit does. Either make a first commit and push:

```bash
git add -A
git commit -m "Initial commit"      # no files yet? add --allow-empty
gh-safe-repo push . <owner/repo>
```

or create the empty repo on GitHub and clone it:

```bash
gh-safe-repo new <owner/repo>
gh repo clone <owner/repo>
```

`new` does not touch a local directory, so the first route is the one that
leaves an existing directory wired to the new repo. A repository whose
commits are on a detached HEAD with no local branch is refused the same way:
create a branch with `git switch -c <branch>` first.

### `copy <src-owner/repo> <owner/repo>`

1. The source is cloned with full history, so truffleHog can walk every
   commit.
2. The [pre-flight scanner](#pre-flight-scanner) runs on the clone.
3. You review findings and confirm, or abort.
4. Git credentials are checked, as above.
5. The repo is created; Actions, security and immutable-release settings are applied.
6. Every branch and tag is copied (`git clone --bare`, then one `git push`
   with `refs/heads/*` and `refs/tags/*` refspecs; never `--mirror`, whose
   `refs/pull/*` GitHub rejects) and the source's default branch is set.
7. Branch and tag protection are applied.
8. [Verification](#verification): the new repo's branches and tags are
   compared with the source's, SHA for SHA.

A source repository with no branches (an empty repo) is refused with exit
`1` before step 1: there is nothing to copy. Use `new` for an empty repo.
`copy --dry-run` makes no API calls, so it does not check this.

## Pre-flight scanner

The scanner runs locally and never sends code anywhere. Use it standalone
(`gh-safe-repo scan [path]`) or let `push`/`copy` run it. The
`[pre_flight_scan]` config applies to both.

### What it detects

| Category | Severity | Examples |
|---|---|---|
| Hardcoded secrets | Critical | AWS keys (`AKIA…`), GitHub tokens (`ghp_…`, `github_pat_…`), private keys, database URLs |
| Banned strings | Critical | Literal strings you configure: usernames, internal hostnames, codenames |
| AI context files | Critical | `CLAUDE.md`, `AGENTS.md`, `.cursorrules`, `copilot-instructions.md`, `.cursor/`. Their git history may hold more than the current version |
| Email addresses | Warning | Any `user@domain.tld` in the working tree or git history |
| Large files | Warning | Over the configured threshold (default 100 MB) |
| TODO/FIXME comments | Info | `# TODO`, `# FIXME`, `# HACK`, `# XXX` |

#### Hidden characters

The regex secret patterns and banned strings also match through characters
that a terminal or GitHub's file view does not show: invisible Unicode
formatting (zero-width space and joiners, BOM, soft hyphen, word joiner, bidi
controls, the tag block), ANSI escape sequences, and stray control characters
such as NUL. Each line holding one is matched again twice: with them removed,
and as a viewer renders it (a backspace or carriage return lets the next
characters overwrite earlier ones, and a right-to-left override reverses its
text). A key that only matches that way is reported at its usual severity, at
the file's real line number, with the hidden characters named in the rule:

```
  [CRITICAL] AWS Access Key ID (obfuscated with U+200B ZERO WIDTH SPACE)
             in config.py:3
             View with: sed -n '1,7p' config.py | cat -v
```

The match stays `[redacted]`, as for every secret. `cat -v` in the `View
with:` command shows the hidden characters that `sed` alone would let the
terminal hide again. Emails and TODOs are matched on the raw text only.

Not covered: look-alike letters (Cyrillic `А`, fullwidth digits), keys built
up in code (concatenation, escapes, reversed literals, split lines), and
encodings such as URL encoding. truffleHog decodes base64.

### Interactive review

```
Pre-flight scan: my-private-project

  CRITICAL  my_private_project/config.py:12  AWS Access Key ID
            [redacted]

  WARNING   my_private_project/setup.py:3    Email address
            author_email="alice@example.com"

  1 critical finding, 1 warning.

  Critical findings detected. Continue anyway? [y/N]:
```

- Critical findings default to abort; type `y` to continue.
- Warnings only default to continue; type `n` to abort.
- No findings: the workflow continues silently.

Secrets are redacted. When banned strings or AI context files are found, the
scanner prints a ready-to-run `git filter-repo` command to remove them from
history.

File names and matched text come from the repo being scanned, so they are
never written to the terminal as-is. Control characters (ANSI and OSC escape
sequences, carriage return, backspace, C1 controls) and invisible Unicode
formatting (bidi overrides, zero-width characters, line separators) are shown
as visible escapes: a file named `evil<ESC>[2K.txt` is reported as
`evil\x1b[2K.txt`. A scanned repo cannot hide a finding, forge a
`No issues found.` line or write to your clipboard this way. The same applies
to everything else the tool prints from a repo or from GitHub: the plan
table, warnings, error messages and `--debug` output. A `View with:` command
that shows an escaped name will not paste back as the real file; use
`scan --json`, whose `file_path` is the exact name.

### Scanner engine

The engine is chosen in this order:

1. **truffleHog v3 on `PATH`.** A v2 or unrecognised version warns and falls
   through.
2. **podman or docker.** truffleHog runs in a container
   (`ghcr.io/trufflesecurity/trufflehog:latest`) with the scan path mounted
   read-only at the same absolute path, so output paths match a native run.
   `CONTAINER_RUNTIME` overrides the runtime and `TRUFFLEHOG_IMAGE` pins an
   image. A shell wrapper and `Containerfile` for a pinned local image are in
   [`tools/`](tools/README.md).
3. **Regex fallback.** Used when neither is available or truffleHog fails to
   run. The regex pass always runs alongside truffleHog for emails and
   TODOs, and catches lone key-ID patterns that truffleHog skips because it
   wants both halves of a credential pair, and keys split by
   [hidden characters](#hidden-characters), which truffleHog does not
   normalize.

The planned engine is shown in the scan header; the engine that actually ran
is printed after the scan, because truffleHog can still fail mid-run:

```
Running pre-flight security scan... (truffleHog v3.93.4)
  Scan engine: regex (fell back from truffleHog: truffleHog via podman exited with status 125)
```

truffleHog's log lines are relayed to stderr as they arrive. When stderr is a
terminal (and not with `--json`), a status line below them shows the phase
and the elapsed time, so a first container run that has to pull the image
does not look hung:

```
truffleHog via podman: pulling image... 0:42
```

The phases are `starting` (`starting container` for podman/docker),
`pulling image` (the runtime printed `Trying to pull`), `scanning`
(truffleHog logged `running source`) and `finishing`. truffleHog logs nothing
between the start and the end of the scan, so there is no file count.

A truffleHog run counts as failed when it exits with a status other than `0`
or `1`, or when it logs that the scan itself failed (`error running scan`,
for example on a repository it cannot read), whatever its exit status. A scan
that did not run is never reported as clean.

`scan` on a git repository with no commits warns that only files staged with
`git add` were scanned: in a git repository only tracked files are read, and
there is no history yet.

Set `trufflehog_mode` to pin an engine. `native` and `docker` are strict: if
truffleHog cannot run, `scan` prints the regex scanner's findings, says the
scan is incomplete (never `No issues found.`), and exits `1`, and
`push`/`copy` exits `1` before the repo is created. Only `auto`
falls back to regex; `off` uses regex by choice.

### Coverage

In a git repo only files listed by `git ls-files` are scanned, which is what
gets pushed. Ignored and untracked files are not. Non-git directories are
walked in full. Build-artifact directories (`node_modules`, `__pycache__`,
`.venv`, `venv`, `dist`, `build`) are skipped unless files inside them are
tracked, in which case they are scanned and a warning notes that more is
committed than expected. A file whose first 8 KB contains a NUL byte is
treated as binary and not content-scanned, unless those 8 KB read as text:
UTF-16 or UTF-32 with a byte order mark, UTF-16 without one (a NUL in every
other byte), or UTF-8 with a few stray NULs and no other binary control
bytes. UTF-16 and UTF-32 files are decoded before matching. Line numbers
count `\n` only, as `sed` and git do, so a lone carriage return does not
start a new line. When stderr is a terminal, a
one-line progress indicator shows the file being scanned.

### Suppressing false positives

`scan_exclude_paths` skips files or directories from every check. Values are
newline- or comma-separated regex patterns matched against the relative
path, and are also passed to truffleHog via `--exclude-paths`.

```ini
[pre_flight_scan]
scan_exclude_paths = docs/api\.github\.com\.json
    tests/fixtures/
```

`exclude_emails` suppresses email findings for addresses or whole domains.
Case-insensitive. Entries starting with `@` match a domain; others must match
the full address. Applies to the working tree and git history.

```ini
[pre_flight_scan]
exclude_emails = action@github.com, noreply@github.com, @example.com
```

## Configuration

No config file is needed; every value has a safe default. The lookup order
is:

1. `--config PATH`
2. `./gh-safe-repo.ini`
3. `$XDG_CONFIG_HOME/gh-safe-repo/gh-safe-repo.ini` (`~/.config` when unset)

Only the first file found is read. `--no-config` skips the lookup and uses
built-in defaults only. `gh-safe-repo config` shows which file was loaded.

A section or key in the file that the tool does not read (a typo, a renamed
option, or one from a newer release) is reported on stderr and ignored:

```
Warning: /path/to/gh-safe-repo.ini: unknown key 'verified_alowed' in [actions], ignored
```

Section names are case-sensitive; key names are not.

[`gh-safe-repo.ini.example`](gh-safe-repo.ini.example) is the canonical,
fully annotated reference, and a test fails if it drifts from the code. Copy
it to get started, then uncomment only the settings you want to set. Every
setting in it is commented out, because a key you write is enforced:

```bash
mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/gh-safe-repo"
cp gh-safe-repo.ini.example "${XDG_CONFIG_HOME:-$HOME/.config}/gh-safe-repo/gh-safe-repo.ini"
```

Abridged. Each setting shows its default; uncomment one to set it:

```ini
[repo]
#private = true
#delete_branch_on_merge = false
# Not managed unless set:
# has_wiki = false
# has_projects = false
# has_issues = false
# At least one must stay true:
#allow_squash_merge = true
#allow_merge_commit = true
#allow_rebase_merge = true
# Keep the auto-generated README on `new` (ignored by push/copy)
#auto_init = false

[actions]
#enabled = true
# all | local_only | selected
#allowed_actions = selected
# only when selected
#github_owned_allowed = true
#verified_allowed = true
# patterns_allowed = zizmorcore/zizmor-action@*
# read | write
#default_workflow_permissions = read
#can_approve_pull_request_reviews = false
#sha_pinning_required = true
# all_external_contributors | first_time_contributors | first_time_contributors_new_to_github
#fork_pr_approval_policy = all_external_contributors

[branch_protection]
# branches that don't exist are ignored
#protected_branches = master, main
#require_pull_request = true
#required_approving_review_count = 1
#dismiss_stale_reviews = true
#required_conversation_resolution = true
#allow_force_pushes = false
#allow_deletions = false
#enforce_admins = false
# false = classic per-branch API
#use_rulesets = true

[tag_protection]
# comma-separated globs
#protected_tags = *
#prevent_tag_deletion = true
#prevent_tag_update = true

[security]
#dependabot_alerts = true
#dependabot_security_updates = true
#private_vulnerability_reporting = true
#secret_scanning_push_protection = true

[releases]
# false = leave the repo's setting alone
#immutable_releases = true

[pre_flight_scan]
#scan_for_secrets = true
#scan_for_emails = true
#scan_for_todos = true
#scan_email_history = true
#max_file_size_mb = 100
#warn_ai_context_files = true
# auto | native | docker | off
#trufflehog_mode = auto
# banned_strings = secret, password
# scan_exclude_paths = tests/fixtures/
# exclude_emails = noreply@github.com, @example.com

[git_transport]
# auto       — your own credentials; token-in-URL only when there is no SSH
#              setup and no credential helper (e.g. CI with GITHUB_TOKEN)
# user_creds — never use the API token for git
# token      — always HTTPS with the API token in the URL
#mode = auto
```

## GitHub plan limitations

What GitHub offers:

| Feature | Free + Public | Free + Private | Pro/Team + Private |
|---|:---:|:---:|:---:|
| Actions settings (except the row below) | Yes | Yes | Yes |
| Approval for fork pull request workflows | Yes | No | No |
| Immutable releases | Yes | Yes | Yes |
| Dependabot alerts | Yes | Yes | Yes |
| Dependabot security updates | Yes | Yes | Yes |
| Dependency graph (turned on by Dependabot alerts) | Yes | Yes | Yes |
| Branch protection / Rulesets | Yes | No | Yes |
| Tag protection (Rulesets) | Yes | No | Yes |
| Secret scanning | Auto | No | Team with Secret Protection |
| Push protection | Yes | No | Team with Secret Protection |
| Private vulnerability reporting | Yes | No | No |
| Wiki | Yes | No | Yes |

The Free + Private column was checked on live repos in December 2026. The
Pro/Team column comes from GitHub's docs and has not been tested. Secret
Protection is a paid add-on for organizations; a Pro account cannot get it for
its own private repos.

What the tool does differently today:

- **Dependabot on free private repos is skipped** ([#131](https://github.com/AriESQ/gh-safe-repo/issues/131)).
  Turn on Dependabot alerts and security updates yourself, in the repo's
  settings under **Advanced Security**.
- **Paid plans are usually not detected** ([#132](https://github.com/AriESQ/gh-safe-repo/issues/132)).
  GitHub does not report the plan to a default `gh` login, so private repos
  are treated as free and branch and tag protection are skipped.

A setting the tool leaves alone appears as `SKIP` with a reason. The fork
pull request approval setting is the exception: it has no row on a private
repo.

GitHub's docs list immutable releases for every plan, so they are never
skipped by plan. Free + private was confirmed on a live repo on 2026-11-26.
If GitHub ever refuses the write, the apply warns and verification reports
the row as a mismatch (exit `3`) rather than passing silently.

## Using with an AI agent

Everything is available non-interactively, and
[`skills/gh-safe-repo/SKILL.md`](skills/gh-safe-repo/SKILL.md) teaches a
coding agent the flags, exit codes and failure modes. It does not live in
`.claude/skills/`, so it never auto-loads in this checkout. Either point a
session at the file, or install it once:

```bash
ln -s "$PWD/skills/gh-safe-repo" ~/.claude/skills/gh-safe-repo   # then /gh-safe-repo
```

The recipe it enforces is plan, show the user, then apply:

```bash
gh-safe-repo push . alice/my-repo --dry-run --json   # zero API calls
gh-safe-repo push . alice/my-repo --yes              # apply
gh-safe-repo audit alice/my-repo --json                 # existing repo: exit 3 on drift
```

## How it works

```
gh-safe-repo new <owner/repo>
      │
      ├─ Parse owner/repo; check the owner matches the authenticated user
      ├─ Load config, apply CLI overrides (--public, …)
      ├─ Authenticate (GITHUB_TOKEN, else `gh auth token`)
      ├─ GET /user → login + plan level (one cached call)
      │
      ├─ Build plan: each plugin diffs desired vs. current state
      │   ├─ RepositoryPlugin        repo creation, basic settings
      │   ├─ ActionsPlugin           allowed actions, workflow permissions, SHA pinning
      │   ├─ BranchProtectionPlugin  Rulesets API (classic if use_rulesets = false)
      │   ├─ SecurityPlugin          Dependabot, secret scanning, push protection, PVR
      │   ├─ TagProtectionPlugin     immutable tags via Rulesets API
      │   └─ ReleasesPlugin          immutable releases
      │
      ├─ Print plan; confirm
      │
      ├─ Apply (unless --dry-run)
      │   ├─ POST /user/repos, PATCH /repos/{owner}/{repo}
      │   ├─ PUT  …/actions/permissions, …/selected-actions, …/workflow, …/fork-pr-contributor-approval
      │   ├─ PUT  …/vulnerability-alerts, …/automated-security-fixes, …/private-vulnerability-reporting
      │   ├─ PATCH /repos/{owner}/{repo}  (security_and_analysis)
      │   ├─ PUT  …/immutable-releases
      │   ├─ git push (push) or git push refs/heads/* refs/tags/* (copy)
      │   └─ POST/PATCH …/rulesets  (branch and tag protection, after the push)
      │
      └─ Verify: read every changed setting back
```

Each settings category is a plugin in `gh_safe_repo/plugins/` that fetches
current state, diffs it against config, returns a plan, and applies only real
changes. The creating commands and `fix` share this code path; the only difference is
whether current state comes from an existing repo or from GitHub's defaults.
See [`gh_safe_repo/README.md`](gh_safe_repo/README.md) for the module map.

All API calls go through `gh api` in a subprocess, so authentication stays in
the `gh` CLI. The token comes from `GITHUB_TOKEN` if set (the only credential
needed in CI), otherwise `gh auth token`. It is passed to child processes as
`GH_TOKEN` and never logged.

## Development

```bash
git clone https://github.com/AriESQ/gh-safe-repo
cd gh-safe-repo
uv sync                                        # creates .venv, installs pytest, Black and ruff
uv run pytest tests/ -v
uv run black .                                 # format (settings in pyproject.toml)
uv run ruff check .                            # lint (--fix applies the safe fixes)
./gh-safe-repo new <owner/repo> --dry-run   # run from source
uv tool install .                              # install from current source
```

There are no runtime dependencies; everything is standard library. Do not
add third-party packages without discussion. The dev dependencies are
`pytest`, Black and ruff (Black needs Python 3.11+, so it isn't installed on
3.10).

Code is formatted with Black, line length 100, and linted with ruff
(pyflakes and the `E4`, `E7` and `E9` pycodestyle rules). CI fails on either.
Two optional settings, once per clone:

```bash
git config core.hooksPath .githooks                   # check staged Python with Black and ruff before each commit
git config blame.ignoreRevsFile .git-blame-ignore-revs  # skip formatting-only commits in git blame
```

GitHub's blame view reads `.git-blame-ignore-revs` on its own.

CI runs the test suite on every push to `master` and every pull request, on
Python 3.10 and 3.14, with read-only permissions and no token, so the
authenticated and live tiers skip. It sets `trufflehog_mode = off` so scan
tests use the regex engine. The 3.14 job also runs `black --check` and
`ruff check`. Every action is pinned to a commit SHA, as this repo's own
Actions policy requires. A weekly `API drift` workflow checks the
REST endpoints the tool calls against GitHub's latest published REST
description (see [`tools/README.md`](tools/README.md#api_drift)). Pushing a
release tag runs the `Release` workflow (see [Releasing](#releasing)).

```
gh-safe-repo/
├── gh-safe-repo              # Thin launcher
├── gh_safe_repo/             # Package (see gh_safe_repo/README.md)
│   ├── cli.py                # Subcommand dispatch
│   ├── completion.py         # Shell completion scripts, from the parser
│   ├── commands/             # new (create.py), push, copy, audit, fix, scan
│   └── plugins/              # One plugin per settings category
├── completions/              # Generated bash, zsh, fish completion (tools/gen-completions.sh)
├── skills/gh-safe-repo/      # Agent-facing SKILL.md
├── tools/                    # trufflehog wrapper, history scrubbing, API drift tracker, completion regeneration, releasing
├── gh-safe-repo.ini.example  # Annotated example config
└── tests/                    # See tests/README.md
```

### This repository's own policy

`.github/gh-safe-repo.ini` holds the settings where this repo is
deliberately stricter than the defaults: today only
`[actions] verified_allowed = false`, so only GitHub-owned actions run. Audit
the repo with it:

```bash
gh-safe-repo --config .github/gh-safe-repo.ini audit AriESQ/gh-safe-repo
```

It exits `0` when the repo matches. Without `--config` the same audit exits
`3` with `UPDATE actions verified_allowed False → True`, which is expected.
The file is not at `./gh-safe-repo.ini` because that path is in the config
lookup order: the test suite would read it, and it would override CI's
`trufflehog_mode = off` config.

### Releasing

The version bump and the tag stay local, so tags keep the maintainer's
signature; CI publishes the GitHub Release.

1. On a release branch, bump `version` in `pyproject.toml`, run `uv lock`,
   and rename `## [Unreleased]` in `CHANGELOG.md` to
   `## [X.Y.Z] - YYYY-MM-DD` (add a fresh empty `[Unreleased]` above it).
   Preview the release notes with
   `uv run tools/release_notes.py vX.Y.Z --repo AriESQ/gh-safe-repo`; it
   runs the same checks as CI.
2. Open the release PR.
3. Run the release script with the PR number and the version:

   ```bash
   tools/release.sh PR X.Y.Z      # --admin skips the required review
   ```

   It waits for the PR's checks, merges it, tags the merge commit (annotated;
   signed when `tag.gpgsign` is on), pushes the tag, waits for the `Release`
   workflow and checks the published release. Last, it moves the `stable`
   branch to the release. If it stops partway, fix the cause and run it again;
   finished steps are skipped.

4. The `Release` workflow (`.github/workflows/release.yml`) builds and publishes:

   - **check** (read-only): the tag is annotated (warns if GitHub cannot
     verify its signature), points at a commit on `master`, and matches the
     `pyproject.toml` and `uv.lock` version; `CHANGELOG.md` has a dated,
     non-empty section for it. Builds the sdist and wheel.
   - **test**: the CI matrix (`ci.yml`) on the tag.
   - **publish** (the only job with `contents: write`, and it runs no repo
     code): `gh release create vX.Y.Z dist/* --verify-tag --notes-file
     notes.md`. The notes are the CHANGELOG section plus a "Full changelog"
     compare link. A tag lower than the highest existing release tag is not
     marked Latest.

   If a release for the tag already exists it is left alone, so re-running
   the workflow is safe. If a **draft** for the tag exists, the run fails:
   publish or delete the draft, then re-run. If a check fails, fix it on
   `master` and tag a new patch version; with immutable releases on, never
   move a tag that already has a published release (GitHub refuses, and the
   tag name cannot be reused).

5. The README's install command and `uv tool upgrade` follow `stable`, so users
   get the release only once the script has moved it. It is skipped for a
   release that is not marked Latest. Never force-push `stable`: a rejected
   push means the tag does not build on the release it points to.

Because assets are passed to `gh release create`, gh creates the release as a
draft, uploads the files, and only then publishes it, which is the order
[immutable releases](#immutable-releases) need.

### Prior art

- [github/safe-settings](https://github.com/github/safe-settings): org-level
  GitHub App. Source of the plugin pattern (one class per category: fetch,
  diff, apply).
- [repository-settings/app](https://github.com/repository-settings/app):
  per-repo variant of the above; a cleaner reference for the base plugin.
- [nicholasgasior/gh-repo-settings](https://github.com/nicholasgasior/gh-repo-settings):
  Go `gh` extension with a plan/apply workflow. Inspiration for the `gh api`
  wrapper and the dry-run plan output.
