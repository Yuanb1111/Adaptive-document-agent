"""Runtime safeguards for local and publicly hosted Streamlit sessions."""

import os
import tempfile
from collections.abc import Mapping, MutableMapping
from pathlib import Path
from typing import Any

from adaptive_document_agent.utils.caching import DiskCache
from adaptive_document_agent.services.llm.config import LLMSettings, PrivacyMode

_SESSION_CACHE_KEY = "_adaptive_document_cache_tempdir"
_TRUE_VALUES = {"1", "true", "yes", "on"}


def sponsored_connection(st, defaults: LLMSettings) -> LLMSettings | None:
    """Only a dedicated, nested Streamlit secret authorizes shared spending.

    Ordinary provider keys and settings remain private to their existing modes.
    A nested secret is not automatically copied to subprocess environments.
    """
    if defaults.privacy_mode == PrivacyMode.LOCAL_ONLY:
        return None
    try:
        secrets = getattr(st, "secrets", None)
        section = secrets.get("ipo_insight") if isinstance(secrets, Mapping) else None
    except FileNotFoundError:
        return None
    if not isinstance(section, Mapping) or section.get("sponsored") is not True:
        return None
    from adaptive_document_agent.services.llm.sponsored import sponsored_settings
    return sponsored_settings(section.get("openai_api_key"))


def is_public_deployment() -> bool:
    """Return whether public-hosting safeguards should be enforced."""

    return os.getenv("PUBLIC_DEPLOYMENT", "false").strip().casefold() in _TRUE_VALUES


def cache_for_session(
    session_state: MutableMapping[str, Any],
    *,
    public_deployment: bool | None = None,
    temporary_root: str | Path | None = None,
) -> DiskCache:
    """Return a persistent local cache or an isolated temporary hosted cache."""

    public_deployment = is_public_deployment() if public_deployment is None else public_deployment
    if not public_deployment:
        return DiskCache(Path(os.getenv("CACHE_DIR", ".adaptive_document_cache")))

    temporary_directory = session_state.get(_SESSION_CACHE_KEY)
    if temporary_directory is None:
        temporary_directory = tempfile.TemporaryDirectory(
            prefix="adaptive-document-agent-",
            dir=temporary_root,
            ignore_cleanup_errors=True,
        )
        session_state[_SESSION_CACHE_KEY] = temporary_directory
    return DiskCache(Path(temporary_directory.name))
