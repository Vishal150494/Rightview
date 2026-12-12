import os
from pathlib import Path
from typing import NamedTuple

from dotenv import load_dotenv

from . import store
from .access import SettingsError


class Settings(NamedTuple):
    data_dir: Path
    embedder: str
    max_upload_bytes: int


def load_settings():
    load_dotenv(".env", override=False)
    embedder = os.environ.get("RIGHTVIEW_EMBEDDER", "ollama")
    if embedder not in ("ollama", "fake"):
        raise SettingsError("RIGHTVIEW_EMBEDDER must be ollama or fake")
    try:
        max_upload_mb = int(os.environ.get("RIGHTVIEW_MAX_UPLOAD_MB") or "25")
    except ValueError:
        max_upload_mb = 0
    if max_upload_mb < 1:
        raise SettingsError("RIGHTVIEW_MAX_UPLOAD_MB must be a positive whole number")
    return Settings(store.data_dir(), embedder, max_upload_mb * 1024 * 1024)


def session_secret():
    value = os.environ.get("RIGHTVIEW_SESSION_SECRET", "")
    if len(value) < 32:
        raise SettingsError("RIGHTVIEW_SESSION_SECRET must be at least 32 characters")
    return value
