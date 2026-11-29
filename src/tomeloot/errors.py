"""Errors the command line reports as a one-line message, without a traceback."""

from __future__ import annotations


class ConfigError(ValueError):
    """A setting is wrong or missing, including a missing API key (exit code 2)."""


class UserError(RuntimeError):
    """A problem with what the user passed in (file, page range ...)."""


class ProviderError(RuntimeError):
    """A provider could not do its step: an API call failed, a reply made no sense, a package is missing ..."""
