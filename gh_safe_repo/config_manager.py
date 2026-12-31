"""
INI config loading with safe defaults baked in.

Config lookup order (first match wins):
  1. --config PATH           (explicit override)
  2. ./gh-safe-repo.ini      (current working directory)
  3. $XDG_CONFIG_HOME/gh-safe-repo/gh-safe-repo.ini  (defaults to ~/.config)
"""

import configparser
import os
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


def _default_config_path():
    """Return the first existing config file, or the XDG path as fallback."""
    # Check current working directory first
    cwd_path = Path.cwd() / CONFIG_FILENAME
    if cwd_path.is_file():
        return cwd_path

    # XDG_CONFIG_HOME (defaults to ~/.config)
    xdg_home = os.environ.get("XDG_CONFIG_HOME", "")
    if xdg_home:
        xdg_path = Path(xdg_home) / "gh-safe-repo" / CONFIG_FILENAME
    else:
        xdg_path = Path.home() / ".config" / "gh-safe-repo" / CONFIG_FILENAME
    return xdg_path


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


class ConfigManager:
    def __init__(self, config_path=None, *, require_exists=False):
        self._require_exists = require_exists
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

        # Sections the user's own file names: explicit intent, as opposed to
        # values that fell through from SAFE_DEFAULTS. The merge policy in
        # fix/audit enforces a declared section even where a human changed
        # the repo away from GitHub's default.
        self._declared_sections = frozenset()
        self._written_keys = frozenset()
        self._unknown_entries = ()

        # Override with user config if it exists
        if self._path.exists():
            try:
                user = configparser.ConfigParser()
                user.read(self._path)
                self._declared_sections = frozenset(user.sections())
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
    def unknown_entries(self) -> tuple:
        """One message per section or key in the file that nothing reads."""
        return tuple(f"{self._path}: {entry}" for entry in self._unknown_entries)

    @property
    def declared_sections(self) -> frozenset:
        """Sections present in the user's INI file (empty with no file)."""
        return self._declared_sections

    def is_declared(self, section) -> bool:
        return section in self._declared_sections

    def is_written(self, section, key) -> bool:
        """True if the user's own file sets this key."""
        return (section, key) in self._written_keys

    def get(self, section, key, fallback=None):
        return self._config.get(section, key, fallback=fallback)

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
