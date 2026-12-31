"""
INI config loading with safe defaults baked in.

Config lookup order (first match wins):
  1. --config PATH           (explicit override)
  2. ./gh-safe-repo.ini      (current working directory)
  3. $XDG_CONFIG_HOME/gh-safe-repo/gh-safe-repo.ini  (defaults to ~/.config)
"""

import configparser
import os
import re
from pathlib import Path

from . import settings
from .errors import ConfigError

CONFIG_FILENAME = "gh-safe-repo.ini"

# The tables below are generated from the registry in settings.py; add or
# change a setting there.

# The two tiers, importable from here alongside the tables that use them.
SECURITY = settings.SECURITY
PREFERENCE = settings.PREFERENCE

# Safe defaults that differ from GitHub's own defaults
SAFE_DEFAULTS = settings.safe_defaults()

# Three-way merge metadata for `fix` / `audit`. The policy that uses it lives
# in commands/fix.py:apply_merge_policy().

# Config sections that describe repo state and take part in the merge.
# [pre_flight_scan] and [git_transport] are tool-run behaviour and never do.
MERGE_SECTIONS = tuple(settings.SECTION_TIERS)

# (section, key) -> tier, keyed by the *plan row* a plugin emits, i.e. the
# Change.category value and Change.key, which match the config key wherever one
# exists. Keys a plugin emits that are absent here fall back to the section
# tier (`setting_tier()`).
SETTING_TIERS = settings.tiers()

# Which way is "stricter"; the shapes are described on settings.Setting.
SAFE_DIRECTIONS = settings.directions()

# (section, key) -> (parent key in the same section, parent value it needs).
# A dependent setting has no effect unless its parent holds that value; when
# the merge policy preserves the parent at anything else, the dependent rows
# are not drift and become SKIP.
DEPENDENT_SETTINGS = settings.dependencies()


def setting_tier(section, key):
    """Tier of a plan row: "security", "preference", or None outside MERGE_SECTIONS."""
    if section not in MERGE_SECTIONS:
        return None
    return SETTING_TIERS.get((section, key), settings.SECTION_TIERS[section])


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes")


def split_patterns(patterns):
    """(allow patterns, ``!`` block patterns) of an actions pattern list."""
    entries = set(patterns or ())
    blocks = {p for p in entries if p.startswith("!")}
    return entries - blocks, blocks


def is_stricter(section, key, value, than):
    """True if ``value`` is a stricter posture than ``than`` for this setting.

    False when they are equal, when ``value`` is weaker, or when the setting
    has no known direction (the policy then treats the human's value as
    not-stricter and applies ours, without the ⚠ weakened marker — see
    ``has_direction()``).
    """
    direction = SAFE_DIRECTIONS.get((section, key))
    if direction is None:
        return False
    if direction == "higher":
        try:
            return int(value) > int(than)
        except (TypeError, ValueError):
            return False
    if direction == "subset":
        # A "!" entry blocks, so for those a longer list is the stricter one.
        allows, blocks = split_patterns(value)
        than_allows, than_blocks = split_patterns(than)
        no_weaker = allows <= than_allows and blocks >= than_blocks
        return no_weaker and (allows, blocks) != (than_allows, than_blocks)
    if isinstance(direction, tuple):
        try:
            return direction.index(value) > direction.index(than)
        except ValueError:
            return False
    # boolean: the strict value is `direction`
    return _as_bool(value) == direction and _as_bool(than) != direction


def has_direction(section, key):
    return (section, key) in SAFE_DIRECTIONS


def config_lookup_paths() -> tuple:
    """Where a config file is looked for without --config, first match wins."""
    # XDG_CONFIG_HOME (defaults to ~/.config)
    xdg_home = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg_home) if xdg_home else Path.home() / ".config"
    return (Path.cwd() / CONFIG_FILENAME, base / "gh-safe-repo" / CONFIG_FILENAME)


def _default_config_path():
    """Return the first existing config file, or the XDG path as fallback."""
    cwd_path, xdg_path = config_lookup_paths()
    return cwd_path if cwd_path.is_file() else xdg_path


def _unknown_entries(user) -> tuple:
    """Describe what a parsed config file holds that is not a setting (#199)."""
    known = settings.config_keys()
    defaults = user.defaults()
    found = []
    if defaults:
        found.append("[DEFAULT] is not supported; put each key in its own section")
    for section in user.sections():
        if section not in known:
            found.append(f"unknown section [{section}], ignored")
            continue
        found.extend(
            f"unknown key '{key}' in [{section}], ignored"
            for key in user[section]
            if key not in known[section] and key not in defaults
        )
    return tuple(found)


# The plugins for these sections read a boolean as true only for true/yes/1, so
# "on" would silently mean false there. Elsewhere configparser reads it.
_STRICT_BOOL_SECTIONS = ("repo", "actions")
_STRICT_BOOLS = ("true", "false", "yes", "no", "1", "0")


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


class ConfigManager:
    def __init__(self, config_path=None, *, require_exists=False):
        """``config_path``: None looks for a file, "" loads none (--no-config)."""
        self._require_exists = require_exists
        if config_path == "":
            self._path = None
        else:
            self._path = Path(config_path) if config_path else _default_config_path()
        self._config = configparser.ConfigParser()
        self._load()

    @property
    def config_source(self) -> str:
        """Human-readable description of which config was loaded."""
        return self._config_source

    def _load(self):
        # Seed with safe defaults
        for section, values in SAFE_DEFAULTS.items():
            self._config[section] = values

        # Keys the user's own file sets: explicit intent, as opposed to values
        # that fell through from SAFE_DEFAULTS. The merge policy in fix/audit
        # enforces a written key even where a human changed the repo away from
        # GitHub's default. Section headers only organize the file.
        self._written_keys = frozenset()
        self._unknown_entries = ()

        # Override with user config if it exists
        if self._path is not None and self._path.exists():
            try:
                user = configparser.ConfigParser()
                user.read(self._path)
                self._written_keys = frozenset(
                    (section, key) for section in user.sections() for key in user[section]
                )
                self._unknown_entries = _unknown_entries(user)
                self._config.read(self._path)
                self._config_source = str(self._path)
            except configparser.Error as e:
                raise ConfigError(f"Failed to parse config at {self._path}: {e}")
        elif self._require_exists:
            raise ConfigError(f"Config file not found: {self._path}")
        else:
            self._config_source = "built-in defaults"

    @property
    def config_path(self):
        """The file that was loaded, or None."""
        if self._config_source == "built-in defaults":
            return None
        return self._config_source

    @property
    def unknown_entries(self) -> tuple:
        """One message per section or key in the file that nothing reads."""
        return tuple(f"{self._path}: {entry}" for entry in self._unknown_entries)

    @property
    def invalid_values(self) -> tuple:
        """One message per value in the user's file that cannot be used."""
        found = []
        for s in settings.SETTINGS:
            if not (s.config_key and self.is_written(s.section, s.name)):
                continue
            problem = value_problem(s, self.get_raw(s.section, s.name))
            if problem is None:
                try:
                    self.get(s.section, s.name)
                except configparser.InterpolationError:
                    problem = "a literal % must be written as %%"
            if problem:
                found.append(f"[{s.section}] {s.name}: {problem}")

        merge_keys = ("allow_squash_merge", "allow_merge_commit", "allow_rebase_merge")
        if all(
            self._config.get("repo", k, raw=True).lower() in ("false", "no", "0")
            for k in merge_keys
        ):
            found.append("[repo]: all merge strategies are disabled; GitHub requires at least one")
        return tuple(found)

    def is_written(self, section, key) -> bool:
        """True if the user's own file sets this key."""
        return (section, key) in self._written_keys

    def get(self, section, key, fallback=None):
        return self._config.get(section, key, fallback=fallback)

    def get_raw(self, section, key):
        """The value as written, without % interpolation."""
        return self._config.get(section, key, raw=True)

    def getbool(self, section, key, fallback=False):
        try:
            return self._config.getboolean(section, key, fallback=fallback)
        except ValueError as e:
            raise ConfigError(f"[{section}] {key}: {e}")

    def apply_overrides(self, overrides: dict):
        """Apply CLI flag overrides. overrides = {(section, key): value}."""
        for (section, key), value in overrides.items():
            if not self._config.has_section(section):
                self._config.add_section(section)
            self._config.set(section, key, str(value))

    def repo_settings(self):
        """Return the full repo settings dict."""
        section = "repo"
        if not self._config.has_section(section):
            return {}
        settings = dict(self._config[section])

        merge_keys = ("allow_squash_merge", "allow_merge_commit", "allow_rebase_merge")
        if all(settings.get(k, "true").lower() == "false" for k in merge_keys):
            raise ConfigError(
                "Config disables all merge strategies "
                "(allow_squash_merge, allow_merge_commit, allow_rebase_merge). "
                "GitHub requires at least one to be enabled."
            )

        return settings

    def actions_settings(self):
        """Return the full actions settings dict."""
        section = "actions"
        if not self._config.has_section(section):
            return {}
        return dict(self._config[section])

    def branch_protection_settings(self):
        """Return the full branch protection settings dict."""
        section = "branch_protection"
        if not self._config.has_section(section):
            return {}
        return dict(self._config[section])
