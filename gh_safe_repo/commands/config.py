"""gh-safe-repo config — show and validate the effective settings (#202).

Offline: it reads the config file and nothing else. The text output is a
config file in its own right. A key is uncommented only when the user's file
writes it, so saving the output and using it enforces nothing new.
"""

import json
import sys

from .. import settings
from ..config_manager import ConfigManager, config_lookup_paths
from ..display import safe_display
from ..errors import ConfigError
from ._common import add_common_args, error, resolve_config_arg, warn

NAME = "config"
HELP = "Show the settings in effect and check the config file (offline)"

_NO_DEFAULT = "no default; set true or false to apply"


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


def collect(config):
    """One row per setting: section, key, value (None if it has no default and
    is not written), default and from_file.
    """
    rows = []
    for s in _listed():
        written = config.is_written(s.section, s.name)
        # A key that is only there for old config files.
        if s.default is None and s.tier is None and not written:
            continue
        rows.append(
            {
                "section": s.section,
                "key": s.name,
                "value": config.get_raw(s.section, s.name) if written else s.default,
                "default": s.default,
                "from_file": written,
            }
        )
    return rows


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
        rows = collect(config)
        errors = list(config.invalid_values)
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
