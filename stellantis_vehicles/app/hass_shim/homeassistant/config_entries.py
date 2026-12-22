"""Replacement for homeassistant.config_entries (the client imports
ConfigEntry for type hints only)."""
from .core import ConfigEntries, ConfigEntry  # noqa: F401
