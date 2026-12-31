"""
gh-safe-repo — Manage safe defaults for GitHub repositories.

Usage:
    gh-safe-repo new   <owner/repo>                   [--public] [--dry-run] [--yes] [--json]
    gh-safe-repo push  <path> <owner/repo>            [--public] [--dry-run] [--yes] [--json]
    gh-safe-repo copy  <src-owner/repo> <owner/repo>  [--public] [--dry-run] [--yes] [--json]
    gh-safe-repo audit <owner/repo>                   [--json]
    gh-safe-repo fix   <owner/repo>                   [--dry-run] [--yes] [--json] [--migrate-branch-protection]
    gh-safe-repo scan  [path]                         [--json]
    gh-safe-repo config                               [--diff] [--json]
"""

import argparse
import sys

from . import __version__
from .commands import audit, config, copy, create, fix, push, scan
from .commands._common import add_common_args
from .completion import SHELLS, generate


def _heading_style():
    """Return (color, reset) matching argparse's own section headings.

    Empty strings when color is unavailable (Python < 3.14) or disabled
    (NO_COLOR, non-tty), so raw description/epilog text stays plain in the
    same cases argparse itself drops color.
    """
    try:
        from _colorize import can_colorize, get_theme
    except ImportError:
        return "", ""
    if not can_colorize():
        return "", ""
    theme = get_theme(force_color=True).argparse
    return theme.heading, theme.reset


def _options_last(parser):
    """Reorder action groups so 'options' appears last in --help output."""
    # _action_groups is [positionals, optionals, ...extra]. Move optionals to end.
    groups = parser._action_groups
    for i, g in enumerate(groups):
        if g.title == "options":
            groups.append(groups.pop(i))
            break


class _CompletionAction(argparse.Action):
    """`--completion SHELL`: print the completion script and exit 0 (#60).

    Runs while parsing, like --version, so no command is needed. Hidden
    from --help and from the generated scripts themselves.
    """

    def __call__(self, parser, namespace, values, option_string=None):
        sys.stdout.write(generate(parser, values))
        parser.exit(0)


def build_parser():
    """Build the top-level parser with its seven subcommands."""
    h, r = _heading_style()
    parser = argparse.ArgumentParser(
        prog="gh-safe-repo",
        description=f"""\
gh-safe-repo {__version__} — Manage safe defaults for GitHub repositories.

{h}config file{r} (optional; without one the built-in safe defaults apply):
  Read from --config PATH, or else the first of these that exists:
    ./gh-safe-repo.ini
    $XDG_CONFIG_HOME/gh-safe-repo/gh-safe-repo.ini   (~/.config if unset)
  Only one file is read. --no-config reads none.

{h}new repo{r} (all take --public, --dry-run, --yes, --json):
  new    <owner/repo>                   Create an empty repo with safe defaults
  push   <path> <owner/repo>            Create a repo and push a local git repo into it
  copy   <src-owner/repo> <owner/repo>  Create a repo and copy an existing one into it (not a fork)

{h}existing repo:{r}
  audit  <owner/repo>                   Report settings drift; exit 3 if any, nothing changed
  fix    <owner/repo>                   Apply safe defaults (--dry-run, --yes, --json)

{h}local code:{r}
  scan   [path]                         Scan a directory for secrets (no GitHub calls)

{h}settings:{r}
  config                                Show the settings in effect (--diff, --json)""",
        epilog=f"""\
{h}examples:{r}
  gh-safe-repo new alice/app --public
  gh-safe-repo push . alice/app
  gh-safe-repo copy upstream/lib alice/lib --public
  gh-safe-repo audit alice/app --json
  gh-safe-repo fix alice/app --yes
  gh-safe-repo scan
  gh-safe-repo --no-config new alice/app --dry-run
  gh-safe-repo config --diff
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        usage="gh-safe-repo [--config PATH | --no-config] [--debug] <command> [options]",
    )
    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="Show the version and exit",
    )
    # Global: also added to every subparser, so they work on either side of
    # the command (`--debug create ...` as well as `create ... --debug`).
    add_common_args(parser, json_flag=False, global_defaults=True)
    parser.add_argument(
        "--completion",
        action=_CompletionAction,
        choices=SHELLS,
        help=argparse.SUPPRESS,
    )

    subparsers = parser.add_subparsers(dest="command", title="commands", metavar="")

    for cmd_module in (create, push, copy, audit, fix, scan, config):
        sub = subparsers.add_parser(
            cmd_module.NAME,
            help=cmd_module.HELP,
            description=cmd_module.HELP,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        cmd_module.add_arguments(sub)
        sub.set_defaults(func=cmd_module.run)
        # Move options to the end of help output (after positional args)
        _options_last(sub)

    # The grouped verb list in `description` replaces argparse's flat
    # "commands" section; drop that group from --help (parsing is unaffected).
    parser._action_groups = [g for g in parser._action_groups if g.title != "commands"]

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if not hasattr(args, "func"):
        parser.print_help()
        sys.exit(2)

    try:
        args.func(args)
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        sys.exit(130)
