"""gh-safe-repo config — show and validate the effective settings (#202).

Offline: it reads the config file and nothing else. The text output is a
config file in its own right. A key is uncommented only when the user's file
writes it, so saving the output and using it enforces nothing new.
"""

import configparser
import json
import re
import sys

from .. import settings
from ..config_manager import ConfigManager, config_lookup_paths
from ..display import safe_display
from ..errors import ConfigError
from ._common import add_common_args, error, resolve_config_arg, warn

NAME = "config"
HELP = "Show the settings in effect and check the config file (offline)"

_NO_DEFAULT = "no default; set true or false to apply"
# The plugins for these sections read a boolean as true only for true/yes/1, so
# "on" would silently mean false there. Elsewhere configparser reads it.
_STRICT_BOOL_SECTIONS = ("repo", "actions")
_STRICT_BOOLS = ("true", "false", "yes", "no", "1", "0")


def add_arguments(parser):
    parser.add_argument(
        "--diff",
        action="store_true",
        help="Show only values that differ from the built-in defaults",
    )
    add_common_args(parser, json_help="Emit the settings and any problems as JSON")


def _listed():
    """Registry entries a config file may set, in registry order."""
    return [s for s in settings.SETTINGS if s.config_key]


def _is_bool(setting):
    return setting.default in ("true", "false") or isinstance(setting.github_default, bool)


def value_problem(setting, value):
    """Why ``value`` cannot be used for this setting, or None."""
    low = value.strip().lower()
    if _is_bool(setting):
        words = (
            _STRICT_BOOLS
            if setting.section in _STRICT_BOOL_SECTIONS
            else tuple(configparser.ConfigParser.BOOLEAN_STATES)
        )
        return None if low in words else f"expected true or false, got {value!r}"
    if setting.choices:  # read case-insensitively
        choices, given = setting.choices, low
    elif isinstance(setting.stricter, tuple):  # sent to GitHub as written
        choices, given = setting.stricter, value
    else:
        choices = None
    if choices:
        return None if given in choices else f"expected one of {', '.join(choices)}, got {value!r}"
    if setting.name == "required_approving_review_count":
        if not (low.isdigit() and int(low) <= 6):
            return f"expected a whole number from 0 to 6, got {value!r}"
    elif setting.name == "max_file_size_mb":
        try:
            float(low)
        except ValueError:
            return f"expected a number, got {value!r}"
    elif setting.name == "scan_exclude_paths":
        for pattern in filter(None, (p.strip() for p in re.split(r"[\n,]", value))):
            try:
                re.compile(pattern)
            except re.error as e:
                return f"invalid regular expression {pattern!r}: {e}"
    return None


def collect(config):
    """(rows, errors) for a loaded config.

    A row is one setting: section, key, value (None if it has no default and
    is not written), default and from_file.
    """
    rows, errors = [], []
    for s in _listed():
        written = config.is_written(s.section, s.name)
        # A key that is only there for old config files.
        if s.default is None and s.tier is None and not written:
            continue
        value = config.get_raw(s.section, s.name) if written else s.default
        if written:
            problem = value_problem(s, value)
            if problem is None:
                try:
                    config.get(s.section, s.name)
                except configparser.InterpolationError:
                    problem = "a literal % must be written as %%"
            if problem:
                errors.append(f"[{s.section}] {s.name}: {problem}")
        rows.append(
            {
                "section": s.section,
                "key": s.name,
                "value": value,
                "default": s.default,
                "from_file": written,
            }
        )

    merge_keys = ("allow_squash_merge", "allow_merge_commit", "allow_rebase_merge")
    values = {r["key"]: str(r["value"]).lower() for r in rows if r["section"] == "repo"}
    if all(values.get(k) in ("false", "no", "0") for k in merge_keys):
        errors.append("[repo]: all merge strategies are disabled; GitHub requires at least one")
    return rows, errors


def _differs(row):
    if not row["from_file"]:
        return False
    if row["default"] is None:
        return True
    return row["value"].strip().lower() != row["default"].strip().lower()


def _lines(row, diff):
    """The INI lines for one setting."""
    key, value = row["key"], row["value"]
    if value is None:
        return [f"# {key} =    ({_NO_DEFAULT})"]
    mark = "" if row["from_file"] else "#"
    first, *rest = str(value).split("\n")
    lines = [f"{mark}{key} = {first}".rstrip()]
    lines += [f"{mark}    {line.strip()}" for line in rest if line.strip()]
    if diff and row["default"] is not None:
        lines.insert(0, f"# default: {row['default']}".rstrip())
    return lines


def render(rows, *, source, lookup, errors, warnings, diff):
    out = [f"# gh-safe-repo config. Loaded: {source or 'no file, built-in defaults'}"]
    out.append("# Looked for, first match wins:" if lookup else "# No file was looked for.")
    out += [f"#   {path}" for path in lookup]
    out += [f"# ERROR: {e}" for e in errors]
    out += [f"# WARNING: {w}" for w in warnings]
    if diff:
        out.append("# Only values that differ from the built-in defaults. A key your file")
        out.append("# writes with its default value is enforced too, and is not listed.")
        rows = [r for r in rows if _differs(r)]
        if not rows:
            out += ["", "# No values differ."]
    else:
        out.append("# Uncommented keys are set by the file; commented ones show the default.")
    section = None
    for row in rows:
        if row["section"] != section:
            section = row["section"]
            out += ["", f"[{section}]"]
        out += _lines(row, diff)
    return "\n".join(safe_display(line) for line in out) + "\n"


def run(args):
    # "" means --no-config; None means look for a file.
    requested = resolve_config_arg(args)
    if requested is None:
        lookup = [str(p) for p in config_lookup_paths()]
    else:
        lookup = [requested] if requested else []

    rows, warnings, source = [], [], None
    try:
        config = ConfigManager(config_path=requested, require_exists=bool(requested))
        source = config.config_path
        warnings = list(config.unknown_entries)
        rows, errors = collect(config)
    except ConfigError as e:
        errors = [str(e)]

    for message in warnings:
        warn(message)
    for message in errors:
        error(message)

    if args.json:
        shown = [r for r in rows if _differs(r)] if args.diff else rows
        print(
            json.dumps(
                {
                    "file": source,
                    "lookup": lookup,
                    "errors": errors,
                    "warnings": warnings,
                    "settings": shown,
                },
                indent=2,
            )
        )
    else:
        sys.stdout.write(
            render(
                rows,
                source=source,
                lookup=lookup,
                errors=errors,
                warnings=warnings,
                diff=args.diff,
            )
        )
    if errors:
        sys.exit(1)
